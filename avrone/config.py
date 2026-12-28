"""AVRONE configuration, read from environment variables (or a .env file).

Settings() reads the environment when it is constructed, so tests and the CLI
can change env vars and build a fresh Settings.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_dotenv_line(line: str) -> tuple[str, str] | None:
    """One .env line -> (key, value), or None. Handles `export KEY=v`, a BOM, CRLF, matching
    quotes (a ' #' inside quotes is kept), and trailing ' # comments' on unquoted values.
    Before round 23 `export KEY=v` set a variable literally named 'export KEY', and
    KEY="a #1" lost everything after the '#'."""
    line = line.lstrip("\ufeff").strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    if "\x00" in line:
        # round 78: os.environ refuses a NUL ("embedded null byte"), and the ValueError was raised
        # at import time by _load_dotenv - one bad .env line kept the whole server from starting
        return None
    key, _, value = line.partition("=")
    key = key.strip()
    if key.startswith("export "):
        key = key[len("export "):].strip()
    if not key or any(c.isspace() for c in key):
        return None
    value = value.strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        if end > 0:
            return key, value[1:end]
    value = value.split(" #", 1)[0].split("\t#", 1)[0]
    return key, _unquote(value)


DOTENV_MAX_BYTES = 4 * 1024 * 1024


def _load_dotenv(path: Path) -> None:
    from .safeio import open_read
    try:
        if not path.is_file():
            return
        # round 107: is_file() then read_text() blocked startup on a FIFO swapped in between and
        # read a multi-GB file whole; a symlinked .env is still followed
        with open_read(path, follow=True) as f:
            raw = f.read(DOTENV_MAX_BYTES + 1)
        if len(raw) > DOTENV_MAX_BYTES:
            return
        text = raw.decode("utf-8", errors="replace")
    except OSError:
        return
    # round 78: splitlines() also broke at U+2028, \x0c, \x1c-\x1e, \x85 ..., so a value holding
    # one was cut and its tail parsed as a line of its own; lines end at \n only (CRLF handled)
    for line in text.split("\n"):
        kv = parse_dotenv_line(line.rstrip("\r"))
        if kv:
            os.environ.setdefault(*kv)


def clean_secret(raw: Any) -> str:
    """A token as every reader should see it: text only, whitespace trimmed, one pair of matching
    surrounding quotes removed (a .env read by docker compose keeps quotes a shell export drops).
    fleet.clean_token has done this for the fleet token since round 30-something; round 82 makes
    the admin token, capgate key, doctor and exposure_check read tokens the same way."""
    if not isinstance(raw, str):
        return ""
    t = raw.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        t = t[1:-1].strip()
    return t


def env_secret(name: str, env: Any = None) -> str:
    return clean_secret((os.environ if env is None else env).get(name))


def shared_key_text(env: Any = None) -> str:
    """The capgate HMAC key text: AVRONE_CAPGATE_KEY, else AVRONE_FLEET_TOKEN, each cleaned first.
    Round 82: a whitespace-only AVRONE_CAPGATE_KEY ("  ") was truthy, so the fleet token was never
    consulted, and after .strip() the key was empty: every node fell back to a random per-process
    key and no capability or receipt verified across nodes or restarts."""
    return env_secret("AVRONE_CAPGATE_KEY", env) or env_secret("AVRONE_FLEET_TOKEN", env)


_NUM_WARNED: set[str] = set()
NUM_WARN_CAP = 32


def parse_env_number(raw: Any) -> float | None:
    """A numeric env value as text -> a finite float, or None for unset/blank/junk. Round 85: the
    module readers (codex, fleet, mcp, memstore, telemetry, server, safeio, logsafe, checkpoint,
    jobqueue, ctxspawn, bridge) each did int(os.environ.get(..).strip()), so "\uff11\uff10\uff10"
    (fullwidth digits) was accepted as 100, '"100"' from a compose .env silently became the
    default, and "1e3" was junk for ints but 1000 for floats. One reading now: cleaned like a
    secret, "_" separators allowed, ASCII only, finite."""
    if not isinstance(raw, str):
        return None
    v = clean_secret(raw).replace("_", "")
    if not v or not v.isascii() or len(v) > 64:
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def env_num(name: str, env: Any = None) -> float | None:
    """parse_env_number for one variable; a value set but unreadable is reported once per
    (name, value), capped, so a per-request reader never floods the log."""
    raw = (os.environ if env is None else env).get(name)
    f = parse_env_number(raw)
    if f is None and isinstance(raw, str) and clean_secret(raw):
        key = f"{name}={raw[:40]}"
        if key not in _NUM_WARNED and len(_NUM_WARNED) < NUM_WARN_CAP:
            _NUM_WARNED.add(key)
            import sys
            from .textsafe import escape
            print(f"AVRONE: ignoring bad number for {name} ('{escape(raw[:40])}'); using the default",
                  file=sys.stderr)
    return f


def env_list(raw: Any) -> list[str]:
    """A comma-separated env list as every reader should see it. Round 87: '"a,b"' (the whole value
    quoted, as a compose .env keeps it) and "'a', 'b'" (each entry quoted) left quote characters on
    the entries, so recon/priv-shell allowlists and AVRONE_TOOLS_ONLY silently lost names. Entries
    are trimmed and unquoted at both ends; blanks are dropped; order kept."""
    out = []
    for part in clean_secret(raw).split(","):
        e = part.strip().strip("'\"").strip()
        if e:
            out.append(e)
    return out


def switch_word(raw: Any, default: str) -> str:
    """A policy word as every reader should see it: cleaned like a secret, lower-cased, blank = default."""
    return clean_secret(raw).lower() or default


ACCESS_WORDS = ("loopback", "admin", "all")


def access_policy(env: Any = None) -> str:
    """AVRONE_PUBLIC_ACCESS for server.require_local and doctor. Round 86: both read
    (raw or "loopback").strip().lower(), so '"admin"' from a compose .env was unknown and fell back
    to loopback: a node set to admin-token-only let any local caller in without the token.
    Quotes and padding are cleaned now; a truly unknown word still means loopback, never all."""
    w = switch_word((os.environ if env is None else env).get("AVRONE_PUBLIC_ACCESS"), "loopback")
    return w if w in ACCESS_WORDS else "loopback"


SELF_CHANGE_WORDS = ("allow", "log", "deny")


def self_changes_policy(env: Any = None) -> str:
    """AVRONE_SELF_CHANGES: allow (default) | log | deny. Round 84: the reader was
    os.getenv(...).lower() == "deny", so "deny " (trailing space), "deny\n" or '"deny"' from a
    compose .env ALLOWED package installs on a node the operator had locked. Unknown words now deny."""
    w = switch_word((os.environ if env is None else env).get("AVRONE_SELF_CHANGES"), "allow")
    return w if w in SELF_CHANGE_WORDS else "deny"


def self_evolve_denied(env: Any = None) -> bool:
    """AVRONE_SELF_EVOLVE: allow (default) | deny; round 84: cleaned, and an unknown word denies."""
    return switch_word((os.environ if env is None else env).get("AVRONE_SELF_EVOLVE"), "allow") != "allow"


def abs_read_allowed(env: Any = None) -> bool:
    """AVRONE_ALLOW_ABS_READ: unset = on, "1" = on, anything else (blank included) = off, as
    agentkit always read it. Round 84: doctor read blank as on while the reader had it off, and
    " 1" / '"1"' were off in the reader."""
    raw = (os.environ if env is None else env).get("AVRONE_ALLOW_ABS_READ")
    return raw is None or clean_secret(raw) == "1"


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8710


def _env_value(name: str, env: Any = None) -> str:
    raw = (os.environ if env is None else env).get(name)
    return raw.strip().strip("'\"").strip() if isinstance(raw, str) else ""


def bind_host(env: Any = None) -> str:
    """The address the HTTP server binds, as server.main, doctor and exposure_check all read it.

    Round 81: server.main passed AVRONE_HOST="" straight to uvicorn, and asyncio binds an empty
    host on EVERY interface (0.0.0.0 and ::), while doctor and exposure_check read the same blank
    value as 127.0.0.1 and reported the node as loopback-only. Blank, quoted-blank, non-ASCII or a
    value with spaces/control characters now means 127.0.0.1 for all three (fail closed)."""
    v = _env_value("AVRONE_HOST", env)
    if not v:
        return DEFAULT_HOST
    if not v.isascii() or not v.isprintable() or any(c.isspace() for c in v):
        import sys
        print(f"AVRONE: ignoring unusable AVRONE_HOST {v[:40]!r}; binding {DEFAULT_HOST}", file=sys.stderr)
        return DEFAULT_HOST
    return v


def bind_port(env: Any = None) -> int:
    """AVRONE_PORT as 1..65535. Round 81: "" raised ValueError out of server.main, "0" bound a
    random port nobody could find, and int() took fullwidth digits ("\uff18\uff17\uff11\uff10")."""
    v = _env_value("AVRONE_PORT", env)
    if not v:
        return DEFAULT_PORT
    if v.isascii() and v.isdigit() and 1 <= int(v) <= 65535:
        return int(v)
    import sys
    print(f"AVRONE: ignoring bad AVRONE_PORT {v[:40]!r}; using {DEFAULT_PORT}", file=sys.stderr)
    return DEFAULT_PORT


def env_path_text(raw: Any, default: str) -> str:
    """A path setting's text: cleaned like a secret (whitespace trimmed, one pair of matching quotes
    removed), blank means ``default``. Round 89: AVRONE_DATA_DIR='"/srv/avrone"' (a compose .env or
    a launchd plist keeps the quotes) made a directory literally named '"' under the cwd, a padded
    "  /srv/x  " became a relative folder named with spaces, and AVRONE_ENV_FILE='""' (quoted blank)
    resolved to the cwd itself, so no .env loaded. Same reading for skills and plugins dirs."""
    return clean_secret(raw) or default


def env_path(raw: Any, default: str) -> Path:
    return Path(env_path_text(raw, default)).expanduser()


def env_file() -> Path:
    """AVRONE_ENV_FILE, or .env. Round 78: a blank value was Path("") (the cwd itself, never a
    file), so AVRONE_ENV_FILE= silently loaded no .env at all. Round 89: quoted blank too."""
    return env_path(os.getenv("AVRONE_ENV_FILE"), ".env")


_load_dotenv(env_file())


# ------------------------------------------------------------ provider registry
# Provider endpoints and branding metadata are data, not executable conditionals.
# The checked-in catalog is package data and may be reviewed independently.
PROVIDER_CATALOG_PATH = Path(__file__).with_name("provider_catalog.json")
_PROVIDER_ID_RE = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
_ENV_NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{0,127}\Z")
_HEADER_NAME_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}\Z")
_LOCAL_PROVIDER_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})


def _is_local_provider_host(hostname: str) -> bool:
    """Classify loopback/private targets without DNS lookups or trusting URL text."""
    host = hostname.rstrip(".").lower()
    if host in _LOCAL_PROVIDER_HOSTS or host.endswith((".localhost", ".local")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (address.is_private or address.is_loopback or address.is_link_local
            or address.is_unspecified) and not address.is_multicast


class ProviderCatalogError(ValueError):
    """Invalid provider registry data; fail startup rather than guess a destination."""


def load_provider_catalog(path: Path | str | None = None) -> dict[str, dict[str, Any]]:
    """Load bounded provider metadata; credentials are referenced by env name, never stored here."""
    from urllib.parse import urlsplit

    source = Path(path) if path is not None else PROVIDER_CATALOG_PATH
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise ProviderCatalogError("provider catalog is unavailable") from exc
    if len(raw) > 128 * 1024:
        raise ProviderCatalogError("provider catalog exceeds 128 KiB")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProviderCatalogError("provider catalog is not valid UTF-8 JSON") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ProviderCatalogError("unsupported provider catalog schema")
    entries = data.get("providers")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 64:
        raise ProviderCatalogError("provider catalog must contain 1..64 providers")

    catalog: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ProviderCatalogError("provider entries must be objects")
        provider_id = entry.get("id")
        display_name = entry.get("display_name")
        protocol = entry.get("protocol")
        scope = entry.get("scope")
        base_url = entry.get("base_url")
        default_model = entry.get("default_model")
        credential_env = entry.get("credential_env")
        if not isinstance(provider_id, str) or not _PROVIDER_ID_RE.fullmatch(provider_id):
            raise ProviderCatalogError("provider id is invalid")
        if provider_id in catalog:
            raise ProviderCatalogError("duplicate provider id")
        if not isinstance(display_name, str) or not 1 <= len(display_name) <= 100 or not display_name.isprintable():
            raise ProviderCatalogError(f"{provider_id}: display_name is invalid")
        if protocol != "openai-chat-completions":
            raise ProviderCatalogError(f"{provider_id}: unsupported protocol")
        if not isinstance(scope, str) or scope not in {"local", "external", "operator-configured"}:
            raise ProviderCatalogError(f"{provider_id}: invalid scope")
        if not isinstance(default_model, str) or not 1 <= len(default_model) <= 200 or not default_model.isascii() or not default_model.isprintable():
            raise ProviderCatalogError(f"{provider_id}: default_model is invalid")
        if not isinstance(credential_env, str) or (credential_env and not _ENV_NAME_RE.fullmatch(credential_env)):
            raise ProviderCatalogError(f"{provider_id}: credential_env is invalid")
        if not isinstance(base_url, str) or len(base_url) > 512:
            raise ProviderCatalogError(f"{provider_id}: base_url is invalid")
        if scope == "operator-configured":
            if base_url:
                raise ProviderCatalogError(f"{provider_id}: operator-configured endpoint must not be preselected")
        else:
            if not base_url.isascii() or not base_url.isprintable() or any(char.isspace() for char in base_url):
                raise ProviderCatalogError(f"{provider_id}: base_url must be printable ASCII without whitespace")
            try:
                parsed = urlsplit(base_url)
                hostname = parsed.hostname
                parsed.port  # Accessing port validates malformed and out-of-range port values.
            except ValueError as exc:
                raise ProviderCatalogError(f"{provider_id}: base_url is invalid") from exc
            if (parsed.scheme not in ({"https"} if scope == "external" else {"http", "https"})
                    or not hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment):
                raise ProviderCatalogError(f"{provider_id}: base_url must be a clean origin/path")
            if scope == "local" and not _is_local_provider_host(hostname):
                raise ProviderCatalogError(f"{provider_id}: local scope must target a loopback or private host")
            if scope == "local" and parsed.scheme == "http" and hostname.lower() not in _LOCAL_PROVIDER_HOSTS:
                raise ProviderCatalogError(f"{provider_id}: cleartext HTTP is only allowed for named local endpoints")
        is_default = entry.get("is_default", False)
        if not isinstance(is_default, bool):
            raise ProviderCatalogError(f"{provider_id}: is_default must be boolean")
        session_header = entry.get("session_header", "")
        if (not isinstance(session_header, str) or (session_header and (not _HEADER_NAME_RE.fullmatch(session_header) or not session_header.lower().startswith("x-")))):
            raise ProviderCatalogError(f"{provider_id}: session_header is invalid")
        static_headers = entry.get("static_headers", {})
        if not isinstance(static_headers, dict) or len(static_headers) > 8:
            raise ProviderCatalogError(f"{provider_id}: static_headers must be a small object")
        checked_headers: dict[str, str] = {}
        for key, value in static_headers.items():
            if (not isinstance(key, str) or not _HEADER_NAME_RE.fullmatch(key)
                    or key.lower() in {"authorization", "proxy-authorization", "cookie", "set-cookie", "host", "content-length", "transfer-encoding", "connection", "upgrade", "proxy-connection", "keep-alive", "te", "trailer"}
                    or not isinstance(value, str) or len(value) > 128 or not value.isprintable()):
                raise ProviderCatalogError(f"{provider_id}: unsafe static header")
            checked_headers[key] = value
        catalog[provider_id] = {
            "id": provider_id, "display_name": display_name, "protocol": protocol,
            "scope": scope, "base_url": base_url, "default_model": default_model,
            "credential_env": credential_env, "session_header": session_header,
            "static_headers": checked_headers, "is_default": is_default,
        }
    defaults = [provider_id for provider_id, item in catalog.items() if item["is_default"]]
    if len(defaults) != 1:
        raise ProviderCatalogError("provider catalog must designate exactly one default provider")
    if catalog[defaults[0]]["scope"] != "local":
        raise ProviderCatalogError("default provider must be local; external routing requires explicit configuration")
    return catalog


PROVIDER_CATALOG = load_provider_catalog()
DEFAULT_PROVIDER = next(provider_id for provider_id, item in PROVIDER_CATALOG.items() if item["is_default"])
# Keep the existing tuple interface for callers and plugins while sourcing it from the catalog.
PROVIDERS: dict[str, tuple[str, str, str]] = {
    provider_id: (item["base_url"], item["default_model"], item["credential_env"])
    for provider_id, item in PROVIDER_CATALOG.items()
}


def provider_request_headers(provider: str, session: str | None = None) -> dict[str, str]:
    """Return non-secret, manifest-declared compatibility headers for one upstream."""
    item = PROVIDER_CATALOG.get(provider)
    if item is None:
        return {}
    headers = dict(item["static_headers"])
    if session and item["session_header"]:
        headers[item["session_header"]] = session
    return headers


def resolve_provider(provider: str | None, base_url: str | None = None, model: str | None = None,
                     api_key: str | None = None, env: dict[str, str] | None = None) -> tuple[str, str, str, str]:
    """Return (provider, base_url, model, api_key). Explicit values override the preset.

    An empty api key is allowed (a proxy may inject auth, or the backend needs none).
    """
    env = os.environ if env is None else env
    # round 88: '"xai"' (a compose .env keeps the quotes) raised at import, so the server never started
    name = switch_word(provider, DEFAULT_PROVIDER) if isinstance(provider, str) else DEFAULT_PROVIDER
    if name not in PROVIDERS:
        raise ValueError(f"Unknown AVRONE_PROVIDER {provider!r}. Choose one of: {', '.join(PROVIDERS)}")
    p_url, p_model, key_env = PROVIDERS[name]
    url = normalize_base_url(base_url or "", name) or p_url
    if not url:
        raise ValueError("AVRONE_PROVIDER=custom needs AVRONE_LLM_BASE_URL")
    from urllib.parse import urlsplit
    try:
        endpoint = urlsplit(url)
        endpoint.port  # Validate malformed and out-of-range port values.
    except ValueError as exc:
        raise ValueError("AVRONE_LLM_BASE_URL is invalid") from exc
    if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
            or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
        raise ValueError("AVRONE_LLM_BASE_URL must be a clean HTTP(S) endpoint URL")
    if endpoint.scheme == "http" and not _is_local_provider_host(endpoint.hostname):
        raise ValueError("remote model endpoints must use HTTPS; cleartext HTTP is limited to loopback/private targets")
    key = clean_api_key(api_key if api_key else (env.get(key_env, "") if key_env else ""))
    model = _unquote(model or "") or p_model
    return name, url, model, key


_LOCAL_HOSTS = ("localhost", "127.", "0.0.0.0", "[::1]", "::1", "host.docker.internal", "10.", "192.168.")


def normalize_base_url(url: str, provider: str = "") -> str:
    """The OpenAI-compatible base URL, from what people actually paste:
    - quotes/whitespace, trailing slashes, and a full '.../chat/completions' endpoint are stripped
      (before round 23 that became '.../chat/completions/chat/completions', a 404);
    - a missing scheme gets http:// for local hosts and https:// otherwise (httpx refused it);
    - for Ollama, a bare 'http://host:11434' or the native '/api' or '/api/chat' path becomes '/v1'
      (the server answers 404 'page not found' on /chat/completions without it)."""
    u = _unquote(url or "")
    if not u:
        return ""
    if "://" not in u:
        host = u.split("/", 1)[0].lower()
        local = host.startswith(_LOCAL_HOSTS) or host.split(":")[0] in ("localhost",) or ":11434" in host
        u = ("http://" if local else "https://") + u
    u = u.rstrip("/")
    for suffix in ("/chat/completions", "/completions"):
        if u.lower().endswith(suffix):
            u = u[: -len(suffix)].rstrip("/")
            break
    scheme, _, rest = u.partition("://")
    host, slash, path = rest.partition("/")
    path = "/" + path if slash else ""
    is_ollama = provider == "ollama" or host.endswith(":11434")
    if is_ollama and path.lower() in ("", "/api", "/api/chat", "/api/generate"):
        path = "/v1"
    return f"{scheme.lower()}://{host}{path}"


def clean_api_key(key: str) -> str:
    """A pasted key with quotes, whitespace, newlines, or a leading 'Bearer ' (which made the
    header 'Bearer Bearer sk-...', a 401) is reduced to the bare token."""
    k = _unquote(key or "")
    if k[:7].lower() == "bearer " or k[:7].lower() == "bearer\t":
        k = k[7:]
    return "".join(k.split())  # no whitespace is valid inside a token; a newline breaks the header


def _env(name: str, default: str = ""):
    return lambda: os.getenv(name, default)


def _num(raw: str | None, default: float, cast: type) -> float:
    v = (raw or "").strip().strip("'\"").replace("_", "")
    if not v:
        return default
    try:
        if not v.isascii():  # round 78: float() took "\uff12" and Arabic-Indic digits
            raise ValueError
        f = float(v)
    except ValueError:
        import sys
        shown = repr(raw[:40] + ("..." if len(raw) > 40 else "")) if isinstance(raw, str) else repr(raw)
        print(f"AVRONE: ignoring bad number {shown}; using {default}", file=sys.stderr)
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return cast(f)


def _int(name: str, default: int):
    # Before round 23 AVRONE_LLM_TIMEOUT=30s or an empty AVRONE_LLM_RETRIES= raised ValueError at
    # import time (settings = Settings() below), so the whole server failed to start.
    return lambda: int(_num(os.getenv(name), default, int))


def _float(name: str, default: float):
    return lambda: float(_num(os.getenv(name), default, float))


TRUE_WORDS = frozenset({"1", "true", "yes", "on", "y", "enable", "enabled"})
FALSE_WORDS = frozenset({"0", "false", "no", "off", "n", "disable", "disabled", "none"})


def parse_bool(raw: str | None, default: bool, blank: bool | None = None) -> bool:
    """An on/off env value. Round 78: "TRUE " (trailing space), " 1", '"true"' were False, and a
    blank value (AVRONE_GOVERNOR=) turned a default-on setting off. Values are trimmed, unquoted
    and case-folded; blank means the default; an unknown word stays False (as before) but is
    reported, since an on/off switch must never be on by accident. ``blank`` overrides what a
    blank value means: permission switches (network, shell) pass blank=False, so an empty line
    keeps them off exactly as before round 78."""
    if raw is None:
        return default
    v = _unquote(raw).strip().lower()
    if not v:
        return default if blank is None else blank
    if v in TRUE_WORDS:
        return True
    if v not in FALSE_WORDS:
        import sys
        print(f"AVRONE: unknown on/off value {raw[:40]!r}; treating it as off", file=sys.stderr)
    return False


def _bool(name: str, default: bool, blank: bool | None = None):
    return lambda: parse_bool(os.getenv(name), default, blank)


def _path(name: str, default: str):
    """A directory setting. Round 77: AVRONE_DATA_DIR= (blank, as an .env line with no value
    leaves it) was Path("").resolve() - the process cwd - so data and the agent workspace landed in
    whatever directory the server was started from (for the workspace: the repo itself). Blank or
    whitespace now means the default, and a leading ~ is expanded instead of making a "~" folder."""
    def make() -> Path:
        return env_path(os.getenv(name), default).resolve()  # round 89: quotes/padding cleaned
    return make


@dataclass
class Settings:
    # --- Model backend. The catalog owns the local default; explicit env overrides it. ---
    provider: str = field(default_factory=_env("AVRONE_PROVIDER", DEFAULT_PROVIDER))
    # Empty = take from the provider preset. Explicit env values override the preset.
    llm_base_url: str = field(default_factory=_env("AVRONE_LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=_env("AVRONE_LLM_API_KEY"))
    llm_model: str = field(default_factory=_env("AVRONE_LLM_MODEL"))
    # Optional: a different model for the Lead (synthesizer) agents, e.g. a stronger one.
    lead_model: str = field(default_factory=_env("AVRONE_LEAD_MODEL"))
    # "mock" runs without any model, for demos and tests.
    llm_mode: str = field(default_factory=_env("AVRONE_LLM_MODE", "live"))
    llm_timeout: float = field(default_factory=_float("AVRONE_LLM_TIMEOUT", 180))
    llm_retries: int = field(default_factory=_int("AVRONE_LLM_RETRIES", 3))  # total tries on 429/5xx
    llm_backoff: float = field(default_factory=_float("AVRONE_LLM_BACKOFF", 1.0))  # seconds, doubles per try
    # --- Gateway: extra providers tried in order when the primary fails ---
    llm_fallbacks: str = field(default_factory=_env("AVRONE_LLM_FALLBACKS"))  # e.g. "openrouter:x-ai/grok-4,ollama:llama3.1"
    breaker_threshold: int = field(default_factory=_int("AVRONE_BREAKER_THRESHOLD", 3))
    breaker_cooldown: float = field(default_factory=_float("AVRONE_BREAKER_COOLDOWN", 30))

    # --- Orchestration (Grok Heavy style squad) ---
    squad_size: int = field(default_factory=_int("AVRONE_SQUAD_SIZE", 4))
    deep_squad_size: int = field(default_factory=_int("AVRONE_DEEP_SQUAD_SIZE", 4))
    max_parallel: int = field(default_factory=_int("AVRONE_MAX_PARALLEL", 6))  # concurrent LLM calls
    max_steps: int = field(default_factory=_int("AVRONE_MAX_STEPS", 6))
    max_spawn_depth: int = field(default_factory=_int("AVRONE_MAX_SPAWN_DEPTH", 2))
    # Wall-clock cap (seconds) on one agent's whole run; 0 = no cap. A worker that hits it is
    # reported as timed out and the squad merges the others instead of waiting forever.
    agent_timeout: float = field(default_factory=_float("AVRONE_AGENT_TIMEOUT", 0))
    # --- Health / thermal governor (avrone/governor.py): fewer parallel workers on a hot,
    # loaded or low-memory node. Advisory: never below min_parallel (>= 1).
    governor: bool = field(default_factory=_bool("AVRONE_GOVERNOR", True))
    min_parallel: int = field(default_factory=_int("AVRONE_MIN_PARALLEL", 1))
    thermal_max_c: float = field(default_factory=_float("AVRONE_THERMAL_MAX_C", 85))

    # --- Environment (Sovereign OS layer) ---
    workspace: Path = field(default_factory=_path("AVRONE_WORKSPACE", "./workspace"))
    runner: str = field(default_factory=_env("AVRONE_RUNNER", "auto"))  # auto | docker | local
    docker_image: str = field(default_factory=_env("AVRONE_DOCKER_IMAGE", "python:3.12-slim"))
    allow_network: bool = field(default_factory=_bool("AVRONE_ALLOW_NETWORK", True, blank=False))
    command_timeout: int = field(default_factory=_int("AVRONE_COMMAND_TIMEOUT", 120))

    # --- Access control ---
    admin_token: str = field(default_factory=_env("AVRONE_ADMIN_TOKEN"))
    # Rotation grace for /api/blackboard only. Kept verbatim: os.getenv does not strip.
    admin_token_previous: str = field(default_factory=_env("AVRONE_ADMIN_TOKEN_PREVIOUS"))
    agents_can_shell: bool = field(default_factory=_bool("AVRONE_AGENTS_CAN_SHELL", True, blank=False))

    # --- Eternal CodeX (persistent logs and memory) ---
    data_dir: Path = field(default_factory=_path("AVRONE_DATA_DIR", "./data"))

    def __post_init__(self) -> None:
        clean_text_settings(self)
        self.provider, self.llm_base_url, self.llm_model, self.llm_api_key = resolve_provider(
            self.provider, self.llm_base_url, self.llm_model, self.llm_api_key)
        bound_settings(self)
        # admin tokens stay exact and untrimmed on purpose (test_previous_token_is_exact_and_untrimmed)


# round 88: field -> blank value. The word settings were read raw: AVRONE_RUNNER='"docker"', "Docker"
# or "docker " was not "docker" or "auto", so sovereign.establish booted the LOCAL (unsandboxed)
# runner; AVRONE_LLM_MODE='"mock"' or "Mock" called a live model; a blank AVRONE_RUNNER= did the
# same local fallback; a quoted AVRONE_DOCKER_IMAGE failed check_image. Words are cleaned and
# lower-cased, blank means the default; an unknown runner word stays as written so doctor still
# reports it.
WORD_SETTINGS: dict[str, str] = {"llm_mode": "live", "runner": "auto"}
TEXT_SETTINGS: dict[str, str] = {"docker_image": "python:3.12-slim", "lead_model": "", "llm_model": "",
                                 "llm_fallbacks": ""}


def clean_text_settings(s: Any) -> None:
    for name, blank in WORD_SETTINGS.items():
        v = getattr(s, name, None)
        if isinstance(v, str):
            setattr(s, name, switch_word(v, blank))
    for name, blank in TEXT_SETTINGS.items():
        v = getattr(s, name, None)
        if isinstance(v, str):
            setattr(s, name, clean_secret(v) or blank)


# round 78/79: field -> (lowest allowed, highest allowed, value used below the lowest).
# Before round 79 nothing bounded these: AVRONE_MAX_STEPS=0 gave every agent zero turns,
# AVRONE_LLM_TIMEOUT=0 or -1 failed every model call at once, AVRONE_LLM_BACKOFF=1e300 made the
# first retry sleep forever, AVRONE_BREAKER_COOLDOWN=1e300 opened a breaker for good.
SETTING_BOUNDS: dict[str, tuple[float, float, float]] = {
    "llm_timeout": (1, 3600, 180),
    "llm_retries": (1, 20, 1),
    "llm_backoff": (0, 60, 0),
    "breaker_threshold": (1, 1000, 1),
    "breaker_cooldown": (0, 3600, 0),
    "squad_size": (1, 64, 1),  # trinity still runs at most 8
    "deep_squad_size": (0, 64, 0),
    "max_parallel": (1, 4096, 1),
    "max_steps": (1, 1000, 1),
    "max_spawn_depth": (0, 16, 0),
    "agent_timeout": (0, 86400, 0),
    "min_parallel": (1, 4096, 1),
    "thermal_max_c": (1, 150, 85),
    "command_timeout": (1, 86400, 120),
}


def bound_setting(name: str, value: Any, default: Any = None) -> Any:
    """``value`` inside SETTING_BOUNDS[name]; a non-number, NaN or bool becomes the low fallback
    (or ``default`` when given), a value below the floor the fallback, above the ceiling the
    ceiling. Float fields come back as float, the rest as int."""
    lo, hi, below = SETTING_BOUNDS[name]
    fallback = below if default is None else default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        out = fallback
    elif value < lo:
        out = fallback
    elif value > hi:
        out = hi
    else:
        out = value
    return float(out) if name in _FLOAT_FIELDS else int(out)


_FLOAT_FIELDS = frozenset({"llm_timeout", "llm_backoff", "breaker_cooldown", "agent_timeout",
                           "thermal_max_c"})


def bound_settings(s: Any) -> None:
    for name in SETTING_BOUNDS:
        if hasattr(s, name):
            setattr(s, name, bound_setting(name, getattr(s, name)))


settings = Settings()
