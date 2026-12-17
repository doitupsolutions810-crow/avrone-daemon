#!/usr/bin/env python3
"""Research tools: web search, web scraping, GitHub code search, semantic search bar."""
from __future__ import annotations
import json, re, time, hashlib
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen
from urllib.parse import quote_plus, urlparse

class ResearchTools:
    """Gives agents web scraping, GitHub research, and a search bar to upgrade themselves."""
    def __init__(self, github_token: str = "", user_agent: str = "AvroneResearch/1.0"):
        self.token = github_token
        self.ua = user_agent
        self.cache: Dict[str, Any] = {}

    def _get(self, url: str, headers: Dict[str, str] = None) -> str:
        h = {"User-Agent": self.ua}
        if headers: h.update(headers)
        if self.token and "api.github.com" in url:
            h["Authorization"] = f"Bearer {self.token}"
        req = Request(url, headers=h)
        with urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", errors="replace")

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

    def github_search(self, query: str, kind: str = "code", per_page: int = 5) -> List[Dict]:
        key = hashlib.md5(f"gh:{kind}:{query}".encode()).hexdigest()
        if key in self.cache: return self.cache[key]
        url = (f"https://api.github.com/search/{kind}?q={quote_plus(query)}"
               f"&per_page={per_page}&sort=stars")
        try:
            data = json.loads(self._get(url))
            items = data.get("items", [])
            self.cache[key] = items
            return items
        except Exception as e:
            return [{"error": str(e)}]

    def github_read_file(self, owner: str, repo: str, path: str, ref: str = "HEAD") -> str:
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
        try:
            return self._get(url)
        except Exception as e:
            return f"ERROR: {e}"

    def search_bar(self, query: str) -> Dict[str, Any]:
        """Unified search: web + GitHub code + GitHub repos in one call."""
        return {
            "query": query,
            "web": self.web_search(query, 3),
            "github_code": self.github_search(query, "code", 3),
            "github_repos": self.github_search(query, "repositories", 3),
        }
