#!/usr/bin/env python3
"""Research tools with a public-destination egress broker.

Research calls are made by the controller, not by an agent network namespace.
Every HTTP request is pinned to a resolved public IP, redirects are revalidated,
and the controller never forwards GitHub credentials outside api.github.com.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
import hashlib
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote, quote_plus, urljoin, urlparse


MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_REDIRECTS = 4
REQUEST_TIMEOUT_S = 12
ALLOWED_WEB_PORTS = {80, 443}
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".intranet", ".home", ".test", ".invalid")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection that connects to a pre-validated IP, not a second DNS lookup."""

    def __init__(self, host: str, port: int, address: str, timeout: int):
        super().__init__(host, port, timeout=timeout)
        self._pinned_address = address

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address
        )
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to an IP while retaining hostname TLS verification."""

    def __init__(self, host: str, port: int, address: str, timeout: int):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._pinned_address = address

    def connect(self) -> None:
        sock = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address
        )
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class ResearchTools:
    """Public web and GitHub research with scoped repository and URL policies."""

    def __init__(self, github_token: str = "", user_agent: str = "AvroneResearch/1.0",
                 allowed_repos: Optional[List[str]] = None,
                 allow_public: bool = True):
        self.token = github_token
        self.ua = user_agent
        self.cache: Dict[str, Any] = {}
        requested_repos = allowed_repos if isinstance(allowed_repos, (list, tuple, set)) else []
        self.allowed_repos: Set[str] = set()
        for item in requested_repos:
            if isinstance(item, str) and item.count("/") == 1:
                owner, repo = item.split("/", 1)
                if self._valid_repo_name(owner, repo):
                    self.allowed_repos.add(f"{owner}/{repo}")
        self.allow_public = bool(allow_public)
        self.blocked_attempts: List[Dict[str, str]] = []

    def _record_url_block(self, url: str, reason: str) -> None:
        try:
            host = urlparse(url).hostname or "(missing)"
        except Exception:
            host = "(invalid)"
        self.blocked_attempts.append({
            "host": str(host)[:255],
            "reason": str(reason)[:240],
            "ts": time.time(),
        })

    @staticmethod
    def _parse_public_target(url: str) -> tuple[str, str, int, str, str]:
        if not isinstance(url, str) or not url or len(url) > 4096:
            raise ValueError("URL must be a non-empty string no longer than 4096 characters")
        if any(ord(ch) < 0x20 or ch.isspace() for ch in url):
            raise ValueError("URL contains whitespace or control characters")
        try:
            parsed = urlparse(url)
            scheme = parsed.scheme.lower()
            raw_host = parsed.hostname
            port = parsed.port
        except ValueError as exc:
            raise ValueError("URL authority or port is malformed") from exc
        if scheme not in {"http", "https"}:
            raise ValueError("only HTTP and HTTPS destinations are supported")
        if not raw_host or parsed.username is not None or parsed.password is not None:
            raise ValueError("URL must have a hostname and may not contain credentials")
        if parsed.fragment:
            # Fragments are client-side only and are never sent.
            url = url.split("#", 1)[0]
            parsed = urlparse(url)
        if "%" in raw_host:
            raise ValueError("scoped or percent-encoded hostnames are not supported")
        try:
            host = raw_host.encode("idna").decode("ascii").lower().rstrip(".")
        except UnicodeError as exc:
            raise ValueError("hostname is not valid IDNA") from exc
        if not host or host == "localhost" or host.endswith(LOCAL_SUFFIXES):
            raise ValueError("local or internal hostnames are blocked")
        default_port = 443 if scheme == "https" else 80
        port = default_port if port is None else port
        if port not in ALLOWED_WEB_PORTS or port != default_port:
            raise ValueError("only standard HTTP (80) and HTTPS (443) ports are allowed")
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        host_header = f"[{host}]" if ":" in host else host
        if port != default_port:
            host_header += f":{port}"
        return scheme, host, port, target, host_header

    @staticmethod
    def _resolve_public_ips(host: str, port: int) -> List[str]:
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            try:
                records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError as exc:
                raise ValueError(f"public destination DNS lookup failed: {type(exc).__name__}") from exc
            addresses = sorted({record[4][0].split("%", 1)[0] for record in records})
        else:
            addresses = [str(literal)]
        if not addresses:
            raise ValueError("destination has no usable IP addresses")
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError as exc:
                raise ValueError("destination resolved to an invalid IP address") from exc
            if not address.is_global:
                raise ValueError("destination resolves to a non-public, private, reserved or special-use IP")
        return addresses

    @staticmethod
    def _request_public_once(
        scheme: str,
        host: str,
        port: int,
        target: str,
        host_header: str,
        address: str,
        headers: Dict[str, str],
    ) -> tuple[int, Dict[str, str], bytes]:
        if scheme == "https":
            connection: http.client.HTTPConnection = _PinnedHTTPSConnection(
                host, port, address, REQUEST_TIMEOUT_S
            )
        else:
            connection = _PinnedHTTPConnection(host, port, address, REQUEST_TIMEOUT_S)
        request_headers = dict(headers)
        request_headers["Host"] = host_header
        request_headers.setdefault("Connection", "close")
        try:
            connection.request("GET", target, headers=request_headers)
            response = connection.getresponse()
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError(f"response exceeded {MAX_RESPONSE_BYTES} bytes")
            return response.status, {k.lower(): v for k, v in response.getheaders()}, body
        finally:
            connection.close()

    def _get(self, url: str, headers: Dict[str, str] | None = None) -> str:
        current = url
        safe_headers = {"User-Agent": self.ua, "Accept": "text/html,application/json,*/*"}
        if headers:
            safe_headers.update(headers)
        original_host = ""
        try:
            for redirect_number in range(MAX_REDIRECTS + 1):
                scheme, host, port, target, host_header = self._parse_public_target(current)
                if not original_host:
                    original_host = host
                addresses = self._resolve_public_ips(host, port)
                # Only attach the GitHub token to the exact GitHub API host.
                request_headers = {
                    key: value for key, value in safe_headers.items()
                    if key.lower() != "authorization"
                }
                if self.token and host == "api.github.com":
                    request_headers["Authorization"] = f"Bearer {self.token}"
                status, response_headers, body = self._request_public_once(
                    scheme, host, port, target, host_header, addresses[0], request_headers
                )
                if status in {301, 302, 303, 307, 308}:
                    location = response_headers.get("location")
                    if not location:
                        raise ValueError("redirect response omitted Location")
                    if redirect_number >= MAX_REDIRECTS:
                        raise ValueError("too many redirects")
                    next_url = urljoin(current, location)
                    next_scheme = urlparse(next_url).scheme.lower()
                    if scheme == "https" and next_scheme != "https":
                        raise ValueError("HTTPS-to-HTTP downgrade redirects are blocked")
                    current = next_url
                    continue
                if 300 <= status < 400:
                    raise ValueError(f"unsupported redirect status {status}")
                if status >= 400:
                    raise ValueError(f"remote returned HTTP {status}")
                return body.decode("utf-8", errors="replace")
            raise ValueError("too many redirects")
        except (ValueError, OSError, socket.timeout, http.client.HTTPException) as exc:
            self._record_url_block(current, str(exc))
            raise

    @staticmethod
    def _valid_repo_name(owner: Any, repo: Any) -> bool:
        pattern = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
        return (
            isinstance(owner, str) and isinstance(repo, str)
            and owner not in {".", ".."} and repo not in {".", ".."}
            and bool(pattern.fullmatch(owner)) and bool(pattern.fullmatch(repo))
        )

    @staticmethod
    def _safe_repo_path(path: Any) -> str:
        if not isinstance(path, str) or not path or len(path) > 1024:
            raise ValueError("repository file path must be a non-empty string of at most 1024 characters")
        if path.startswith("/") or "\\" in path or "\x00" in path or any(ord(ch) < 0x20 for ch in path):
            raise ValueError("repository file path contains an unsafe character")
        if "?" in path or "#" in path:
            raise ValueError("repository file path may not contain URL query or fragment delimiters")
        parts = path.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("repository file path contains an unsafe segment")
        return "/".join(quote(part, safe="") for part in parts)

    def _repo_allowed(self, owner: str, repo: str) -> bool:
        if not self._valid_repo_name(owner, repo):
            return False
        key = f"{owner}/{repo}"
        if self.allowed_repos:
            return key in self.allowed_repos
        return self.allow_public

    def _block(self, owner: str, repo: str, reason: str) -> Dict[str, str]:
        entry = {"owner": owner, "repo": repo, "reason": reason, "ts": time.time()}
        self.blocked_attempts.append(entry)
        return {"blocked": True, "owner": owner, "repo": repo, "reason": reason}

    def web_search(self, query: str, limit: int = 5) -> List[Dict[str, str]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 2048:
            return [{"error": "query must be a non-empty string of at most 2048 characters"}]
        try:
            limit = max(1, min(int(limit), 10))
        except (TypeError, ValueError, OverflowError):
            return [{"error": "result limit must be an integer"}]
        key = hashlib.md5(f"ws:{query}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
        try:
            html = self._get(url)
            results = []
            for match in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html):
                results.append({"url": match.group(1), "title": re.sub('<[^>]+>', '', match.group(2))})
                if len(results) >= limit: break
            self.cache[key] = results
            return results
        except Exception as exc:
            return [{"error": f"web search failed: {type(exc).__name__}"}]

    def scrape_url(self, url: str, max_chars: int = 8000) -> Dict[str, Any]:
        if not isinstance(url, str) or not url:
            return {"url": "", "error": "URL must be a non-empty string"}
        try:
            max_chars = max(256, min(int(max_chars), 20000))
        except (TypeError, ValueError, OverflowError):
            return {"url": url[:256], "error": "max_chars must be an integer"}
        key = hashlib.md5(f"sc:{url}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        try:
            # Validate before cache or transport; the transport pins the exact
            # resolved public IP and validates every redirect independently.
            self._parse_public_target(url)
            raw = self._get(url)
            text = re.sub(r'<script[^>]*>.*?</script>', ' ', raw, flags=re.S|re.I)
            text = re.sub(r'<style[^>]*>.*?</style>', ' ', text, flags=re.S|re.I)
            text = re.sub(r'<[^>]+>', ' ', text)
            text = re.sub(r'\s+', ' ', text).strip()
            out = {"url": url, "domain": urlparse(url).netloc,
                   "content": text[:max_chars], "length": len(text)}
            self.cache[key] = out
            return out
        except Exception as exc:
            return {"url": url, "error": f"scrape blocked or failed: {type(exc).__name__}"}

    def github_search(self, query: str, kind: str = "code", per_page: int = 5,
                      scope_user: str = "") -> List[Dict]:
        if not isinstance(query, str) or not query.strip() or len(query) > 2048:
            return [{"error": "query must be a non-empty string of at most 2048 characters"}]
        if not isinstance(kind, str) or kind not in {"code", "repositories", "issues", "commits"}:
            return [{"error": "unsupported GitHub search kind"}]
        if scope_user and (
            not isinstance(scope_user, str)
            or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", scope_user)
        ):
            return [{"error": "scope_user is not a valid GitHub login"}]
        try:
            per_page = max(1, min(int(per_page), 10))
        except (TypeError, ValueError, OverflowError):
            return [{"error": "per_page must be an integer"}]
        key = hashlib.md5(f"gh:{kind}:{query}:{scope_user}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        q = query if not scope_user else f"{query} user:{scope_user}"
        url = (f"https://api.github.com/search/{kind}?q={quote_plus(q)}"
               f"&per_page={per_page}&sort=stars")
        try:
            data = json.loads(self._get(url))
            items = data.get("items", [])
            self.cache[key] = items
            return items
        except Exception as exc:
            return [{"error": f"GitHub search failed: {type(exc).__name__}"}]

    def github_read_file(self, owner: str, repo: str, path: str, ref: str = "HEAD") -> str:
        if not self._repo_allowed(owner, repo):
            b = self._block(str(owner)[:100], str(repo)[:100], "invalid repository identifier or not in allowlist")
            return f"BLOCKED: {json.dumps(b)}"
        try:
            safe_path = self._safe_repo_path(path)
            if (
                not isinstance(ref, str) or not ref or len(ref) > 255
                or any(ord(ch) < 0x20 for ch in ref)
                or any(segment in {"", ".", ".."} for segment in ref.split("/"))
            ):
                raise ValueError("repository ref is invalid")
            safe_ref = quote(ref, safe="")
        except ValueError as exc:
            self._block(owner, repo, str(exc))
            return f"BLOCKED: {str(exc)}"
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{safe_ref}/{safe_path}"
        try:
            return self._get(url)
        except Exception as exc:
            return f"ERROR: research fetch failed: {type(exc).__name__}"

    def list_allowed_repos(self) -> List[Dict[str, Any]]:
        out = []
        for key in sorted(self.allowed_repos):
            owner, repo = key.split("/", 1)
            url = f"https://api.github.com/repos/{owner}/{repo}"
            try:
                data = json.loads(self._get(url))
                out.append({"full_name": data.get("full_name"),
                            "description": data.get("description"),
                            "language": data.get("language"),
                            "stars": data.get("stargazers_count"),
                            "updated": data.get("updated_at"),
                            "default_branch": data.get("default_branch")})
            except Exception as exc:
                out.append({"full_name": key, "error": f"repository fetch failed: {type(exc).__name__}"})
        return out

    def study_repo(self, owner: str, repo: str, max_files: int = 10) -> Dict[str, Any]:
        if not self._repo_allowed(owner, repo):
            return self._block(str(owner)[:100], str(repo)[:100], "invalid repository identifier or not in allowlist")
        try:
            max_files = max(1, min(int(max_files), 50))
        except (TypeError, ValueError, OverflowError):
            return {"repo": f"{owner}/{repo}", "error": "max_files must be an integer"}
        meta_url = f"https://api.github.com/repos/{owner}/{repo}"
        try:
            meta = json.loads(self._get(meta_url))
            branch = meta.get("default_branch", "main")
            if (
                not isinstance(branch, str) or not branch or len(branch) > 255
                or any(ord(ch) < 0x20 for ch in branch)
                or any(segment in {"", ".", ".."} for segment in branch.split("/"))
            ):
                return {"repo": f"{owner}/{repo}", "error": "repository returned an invalid default branch"}
            tree_url = (f"https://api.github.com/repos/{owner}/{repo}/git/trees/"
                        f"{quote(branch, safe='')}?recursive=1")
            tree = json.loads(self._get(tree_url)).get("tree", [])
            files = [item["path"] for item in tree if item["type"] == "blob"][:max(1, min(max_files, 50))]
            readme = ""
            for candidate in ("README.md", "readme.md", "README.rst"):
                if candidate in files:
                    readme = self.github_read_file(owner, repo, candidate, branch)
                    break
            samples = []
            for path in files[:5]:
                samples.append({"path": path,
                                "content": self.github_read_file(owner, repo, path, branch)[:2000]})
            return {"repo": f"{owner}/{repo}", "branch": branch,
                    "file_count": len(files), "readme": readme[:3000],
                    "samples": samples}
        except Exception as exc:
            return {"repo": f"{owner}/{repo}", "error": f"repository study failed: {type(exc).__name__}"}

    def search_bar(self, query: str, scope_user: str = "") -> Dict[str, Any]:
        return {
            "query": query,
            "web": self.web_search(query, 3),
            "github_code": self.github_search(query, "code", 3, scope_user),
            "github_repos": self.github_search(query, "repositories", 3, scope_user),
        }

    def audit(self) -> Dict[str, Any]:
        return {"blocked_count": len(self.blocked_attempts),
                "blocked": self.blocked_attempts[-20:]}
