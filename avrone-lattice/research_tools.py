#!/usr/bin/env python3
"""Research tools: web search, web scraping, GitHub code search, semantic search bar.
Now with a repo allowlist so agents study YOUR systems first."""
from __future__ import annotations
import json, re, time, hashlib
from typing import Any, Dict, List, Optional, Set
from urllib.request import Request, urlopen
from urllib.parse import quote_plus, urlparse

class ResearchTools:
    """Gives agents web scraping, GitHub research, and a search bar to upgrade themselves."""
    def __init__(self, github_token: str = "", user_agent: str = "AvroneResearch/1.0",
                 allowed_repos: Optional[List[str]] = None,
                 allow_public: bool = True):
        self.token = github_token
        self.ua = user_agent
        self.cache: Dict[str, Any] = {}
        # Allowlist: "owner/repo" strings. Empty = unrestricted (public only if allow_public).
        self.allowed_repos: Set[str] = set(allowed_repos or [])
        self.allow_public = allow_public
        self.blocked_attempts: List[Dict[str, str]] = []

    def _get(self, url: str, headers: Dict[str, str] = None) -> str:
        h = {"User-Agent": self.ua}
        if headers: h.update(headers)
        if self.token and "api.github.com" in url:
            h["Authorization"] = f"Bearer {self.token}"
        req = Request(url, headers=h)
        with urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", errors="replace")

    def _repo_allowed(self, owner: str, repo: str) -> bool:
        """Check owner/repo against the allowlist. Empty allowlist = public only."""
        key = f"{owner}/{repo}"
        if self.allowed_repos:
            return key in self.allowed_repos
        return self.allow_public

    def _block(self, owner: str, repo: str, reason: str) -> Dict[str, str]:
        entry = {"owner": owner, "repo": repo, "reason": reason, "ts": time.time()}
        self.blocked_attempts.append(entry)
        return {"blocked": True, "owner": owner, "repo": repo, "reason": reason}

    def web_search(self, query: str, limit: int = 5) -> List[Dict[str, str]]:
        key = hashlib.md5(f"ws:{query}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        # DuckDuckGo HTML (no key needed)
        url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
        try:
            html = self._get(url)
            results = []
            for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html):
                results.append({"url": m.group(1), "title": re.sub('<[^>]+>', '', m.group(2))})
                if len(results) >= limit: break
            self.cache[key] = results
            return results
        except Exception as e:
            return [{"error": str(e)}]

    def scrape_url(self, url: str, max_chars: int = 8000) -> Dict[str, Any]:
        key = hashlib.md5(f"sc:{url}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        try:
            html = self._get(url)
            text = re.sub(r'<script[^>]*>.*?</script>', ' ', html, flags=re.S|re.I)
            text = re.sub(r'<style[^>]*>.*?</style>', ' ', text, flags=re.S|re.I)
            text = re.sub(r'<[^>]+>', ' ', text)
            text = re.sub(r'\\s+', ' ', text).strip()
            out = {"url": url, "domain": urlparse(url).netloc,
                   "content": text[:max_chars], "length": len(text)}
            self.cache[key] = out
            return out
        except Exception as e:
            return {"url": url, "error": str(e)}

    def github_search(self, query: str, kind: str = "code", per_page: int = 5,
                      scope_user: str = "") -> List[Dict]:
        """GitHub search. If scope_user is set, restricts to that user's repos."""
        key = hashlib.md5(f"gh:{kind}:{query}:{scope_user}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        q = query
        if scope_user:
            q = f"{query} user:{scope_user}"
        url = (f"https://api.github.com/search/{kind}?q={quote_plus(q)}"
               f"&per_page={per_page}&sort=stars")
        try:
            data = json.loads(self._get(url))
            items = data.get("items", [])
            self.cache[key] = items
            return items
        except Exception as e:
            return [{"error": str(e)}]

    def github_read_file(self, owner: str, repo: str, path: str, ref: str = "HEAD") -> str:
        if not self._repo_allowed(owner, repo):
            b = self._block(owner, repo, "not in allowlist")
            return f"BLOCKED: {json.dumps(b)}"
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
        try:
            return self._get(url)
        except Exception as e:
            return f"ERROR: {e}"

    def list_allowed_repos(self) -> List[Dict[str, Any]]:
        """Fetch metadata for every repo in the allowlist."""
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
            except Exception as e:
                out.append({"full_name": key, "error": str(e)})
        return out

    def study_repo(self, owner: str, repo: str, max_files: int = 10) -> Dict[str, Any]:
        """Deep-dive one allowed repo: tree + README + top files."""
        if not self._repo_allowed(owner, repo):
            return self._block(owner, repo, "not in allowlist")
        # get default branch + tree
        meta_url = f"https://api.github.com/repos/{owner}/{repo}"
        try:
            meta = json.loads(self._get(meta_url))
            branch = meta.get("default_branch", "main")
            tree_url = (f"https://api.github.com/repos/{owner}/{repo}/git/trees/"
                        f"{branch}?recursive=1")
            tree = json.loads(self._get(tree_url)).get("tree", [])
            files = [t["path"] for t in tree if t["type"] == "blob"][:max_files]
            readme = ""
            for candidate in ("README.md", "readme.md", "README.rst"):
                if candidate in files or any(f.endswith(candidate) for f in files):
                    readme = self.github_read_file(owner, repo, candidate, branch)
                    break
            samples = []
            for f in files[:5]:
                samples.append({"path": f,
                                "content": self.github_read_file(owner, repo, f, branch)[:2000]})
            return {"repo": f"{owner}/{repo}", "branch": branch,
                    "file_count": len(files), "readme": readme[:3000],
                    "samples": samples}
        except Exception as e:
            return {"repo": f"{owner}/{repo}", "error": str(e)}

    def search_bar(self, query: str, scope_user: str = "") -> Dict[str, Any]:
        """Unified search: web + GitHub code + GitHub repos in one call."""
        return {
            "query": query,
            "web": self.web_search(query, 3),
            "github_code": self.github_search(query, "code", 3, scope_user),
            "github_repos": self.github_search(query, "repositories", 3, scope_user),
        }

    def audit(self) -> Dict[str, Any]:
        """Return blocked-attempt log for Sentinel to review."""
        return {"blocked_count": len(self.blocked_attempts),
                "blocked": self.blocked_attempts[-20:]}
