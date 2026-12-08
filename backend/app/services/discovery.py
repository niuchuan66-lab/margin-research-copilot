"""Academic discovery adapters: arXiv Atom API and OpenAlex JSON API."""

from __future__ import annotations

import logging
import re
from xml.etree import ElementTree as ET

import httpx

from app.models.schemas import DiscoveryHit
from app.store import paper_store

logger = logging.getLogger(__name__)

ATOM = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}
GITHUB_RE = re.compile(r"https?://github\.com/[A-Za-z0-9_.\-/]+")


async def search(query: str, source: str = "arxiv", limit: int = 10) -> list[DiscoveryHit]:
    if source == "openalex":
        return await search_openalex(query, limit)
    return await search_arxiv(query, limit)


async def search_arxiv(
    query: str,
    limit: int = 10,
    *,
    newest: bool = False,
    title_only: bool = False,
    match_all: bool = False,
) -> list[DiscoveryHit]:
    phrase = query.replace('"', " ").strip().rstrip(".")
    terms = re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", query)[:8]
    topic = " AND ".join(f"all:{term}" for term in terms) if match_all and terms else f"all:{query}"
    params = {
        "search_query": f'ti:"{phrase}"' if title_only else topic,
        "start": 0,
        "max_results": limit,
        "sortBy": "submittedDate" if newest else "relevance",
        "sortOrder": "descending",
    }
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get("https://export.arxiv.org/api/query", params=params)
        response.raise_for_status()
    root = ET.fromstring(response.text)
    hits: list[DiscoveryHit] = []
    for entry in root.findall("a:entry", ATOM):
        title = _text(entry.find("a:title", ATOM))
        abstract = _text(entry.find("a:summary", ATOM))
        authors = [_text(author.find("a:name", ATOM)) for author in entry.findall("a:author", ATOM)]
        published = _text(entry.find("a:published", ATOM))
        year = int(published[:4]) if published[:4].isdigit() else None
        url = _text(entry.find("a:id", ATOM))
        arxiv_id = url.rsplit("/abs/", 1)[-1] if "/abs/" in url else None
        doi = _text(entry.find("arxiv:doi", ATOM)) or None
        github_match = GITHUB_RE.search(abstract)
        hits.append(
            DiscoveryHit(
                source="arxiv",
                title=title,
                authors=authors,
                year=year,
                abstract=abstract,
                url=url,
                doi=doi,
                arxiv_id=arxiv_id,
                github_url=github_match.group() if github_match else None,
                reason="arXiv 主题相关",
            )
        )
    return hits


async def search_openalex(query: str, limit: int = 10) -> list[DiscoveryHit]:
    params = {
        "search": query,
        "per-page": limit,
        "sort": "relevance_score:desc",
    }
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get("https://api.openalex.org/works", params=params)
        response.raise_for_status()
    payload = response.json()
    hits: list[DiscoveryHit] = []
    for work in payload.get("results", []):
        abstract = _reconstruct_abstract(work.get("abstract_inverted_index"))
        github_match = GITHUB_RE.search(abstract or "")
        hits.append(
            DiscoveryHit(
                source="openalex",
                title=work.get("display_name") or "Untitled",
                authors=[
                    authorship.get("author", {}).get("display_name", "")
                    for authorship in work.get("authorships", [])
                    if authorship.get("author")
                ],
                year=work.get("publication_year"),
                abstract=abstract,
                url=work.get("id"),
                doi=(work.get("doi") or "").replace("https://doi.org/", "") or None,
                github_url=github_match.group() if github_match else None,
                reason="OpenAlex 引用/主题相关",
            )
        )
    return hits


_STOPWORDS = {
    "with",
    "from",
    "that",
    "this",
    "these",
    "those",
    "using",
    "based",
    "towards",
    "into",
    "over",
    "under",
    "through",
    "their",
    "there",
    "which",
    "learning",
    "model",
    "models",
    "paper",
    "study",
    "approach",
    "method",
}


def _keywords(titles: list[str], limit: int = 6) -> list[str]:
    counts: dict[str, int] = {}
    for title in titles:
        for word in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", title.lower()):
            if word in _STOPWORDS:
                continue
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _ in ranked[:limit]]


async def recommend(
    paper_ids: list[str], limit: int = 8, user_id: str = "default"
) -> list[DiscoveryHit]:
    """Recommend arXiv papers by library keywords, GitHub repos first."""

    papers = [paper for paper_id in paper_ids if (paper := paper_store.get(paper_id)) is not None]
    titles = [paper.title or paper.filename for paper in papers]
    from app.services.research_state import state

    all_votes = state().list("feedback")
    votes = [v for v in all_votes if v["user_id"] == user_id]
    titles += [v["title"] for v in votes if v["vote"] > 0][-8:]
    keywords = _keywords(titles)
    query = " ".join(keywords) if keywords else "large language model"
    hits = await search_arxiv(query, limit + 5)
    library_titles = {title.strip().lower() for title in titles}
    hits = [hit for hit in hits if hit.title.strip().lower() not in library_titles]
    rejected = {v["title"].lower() for v in votes if v["vote"] < 0}
    hits = [hit for hit in hits if hit.title.lower() not in rejected]
    collaborative = collaborative_scores(user_id, all_votes)
    hits.sort(key=lambda hit: (hit.github_url is None, -collaborative.get(hit.title.lower(), 0)))
    for hit in hits[:limit]:
        hit.reason = ("依据书架与已保存偏好推荐" if votes else "与库中论文主题相近") + (
            "；含 GitHub 复现代码" if hit.github_url else ""
        )
        if collaborative.get(hit.title.lower(), 0):
            hit.reason += "；相似偏好的匿名用户也喜欢"
    return hits[:limit]


def collaborative_scores(user_id, votes):
    profiles = {}
    for vote in votes:
        if vote["vote"] > 0:
            profiles.setdefault(vote["user_id"], set()).add(vote["title"].lower())
    own = profiles.get(user_id, set())
    scores = {}
    for other, titles in profiles.items():
        if other == user_id or not own.intersection(titles):
            continue
        weight = len(own & titles) / len(own | titles)
        for title in titles - own:
            scores[title] = scores.get(title, 0) + weight
    return scores


def _text(element: ET.Element | None) -> str:
    return "".join(element.itertext()).strip() if element is not None else ""


def _reconstruct_abstract(index: dict[str, list[int]] | None) -> str | None:
    if not index:
        return None
    positioned: list[tuple[int, str]] = []
    for word, positions in index.items():
        for position in positions:
            positioned.append((position, word))
    positioned.sort()
    return " ".join(word for _position, word in positioned)
