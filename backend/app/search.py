"""Live web search for market research, through a provider you choose and pay for.

Providers (both verified against their current API documentation):
  * brave  – GET to https://api.search.brave.com/res/v1/web/search, header X-Subscription-Token.
  * tavily – POST to https://api.tavily.com/search, header Authorization: Bearer <key>.

Off by default. Nothing is sent to any search provider until you choose one in Settings and save a key.

Guarantees:
  * The key is stored locally and never returned by the API.
  * Each run is capped (queries and results) to control cost.
  * Results are third-party snippets. They are stored with their URL and retrieval time, and marked unverified.
    They are not used in proposals unless a reviewer copies them in.
  * Provider terms of service still apply to how results are used. The app does not republish them.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

PROVIDERS = ("off", "brave", "tavily")
MAX_QUERIES = 3
MAX_RESULTS_PER_QUERY = 5
TIMEOUT = 15.0
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
TAVILY_URL = "https://api.tavily.com/search"


class SearchError(RuntimeError):
    pass


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    query: str
    provider: str
    retrieved_at: str

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def build_queries(client_name: str, industry: str) -> list[str]:
    """Three queries: market, competitors, customers. Quotes keep the client name exact."""
    industry = (industry or "").strip() or "business"
    queries = [
        f"{industry} market size and trends",
        f'"{client_name}" competitors',
        f"{industry} customer expectations and online booking",
    ]
    return queries[:MAX_QUERIES]


def _brave(client: httpx.Client, key: str, query: str) -> list[dict]:
    resp = client.get(BRAVE_URL, params={"q": query, "count": MAX_RESULTS_PER_QUERY},
                      headers={"X-Subscription-Token": key, "Accept": "application/json"})
    _check(resp, "Brave Search")
    items = resp.json().get("web", {}).get("results", []) or []
    return [{"title": i.get("title", ""), "url": i.get("url", ""), "snippet": i.get("description", "")} for i in items]


def _tavily(client: httpx.Client, key: str, query: str) -> list[dict]:
    resp = client.post(TAVILY_URL, json={"query": query, "max_results": MAX_RESULTS_PER_QUERY, "search_depth": "basic"},
                       headers={"Authorization": f"Bearer {key}"})
    _check(resp, "Tavily")
    items = resp.json().get("results", []) or []
    return [{"title": i.get("title", ""), "url": i.get("url", ""), "snippet": i.get("content", "")} for i in items]


def _check(resp: httpx.Response, name: str) -> None:
    if resp.status_code in (401, 403):
        raise SearchError(f"{name} rejected the API key. Check it in Settings.")
    if resp.status_code == 429:
        raise SearchError(f"{name} rate limit reached. Try again later or lower the query count.")
    if resp.status_code >= 400:
        raise SearchError(f"{name} request failed ({resp.status_code}).")


def run_queries(provider: str, key: str, queries: list[str], client: httpx.Client | None = None) -> list[SearchHit]:
    if provider not in PROVIDERS or provider == "off":
        raise SearchError("Web search is off. Choose a provider in Settings to use it.")
    if not key:
        raise SearchError("Add an API key for the search provider in Settings.")
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT)
    fetch = _brave if provider == "brave" else _tavily
    now = datetime.now(timezone.utc).isoformat()
    hits: list[SearchHit] = []
    seen: set[str] = set()
    try:
        for q in queries[:MAX_QUERIES]:
            try:
                items = fetch(client, key, q)
            except httpx.HTTPError as exc:
                raise SearchError(f"Could not reach {provider}: {exc}") from exc
            for item in items[:MAX_RESULTS_PER_QUERY]:
                url = item["url"].strip()
                if not url.startswith(("http://", "https://")) or url in seen:
                    continue
                seen.add(url)
                hits.append(SearchHit(title=item["title"][:200], url=url, snippet=item["snippet"][:500],
                                      query=q, provider=provider, retrieved_at=now))
    finally:
        if own:
            client.close()
    return hits
