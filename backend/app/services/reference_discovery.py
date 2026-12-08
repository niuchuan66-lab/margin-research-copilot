"""Resolve bibliography entries while retaining the originating citation context."""

import asyncio
import re
from difflib import SequenceMatcher

from app.models.schemas import BlockKind
from app.services.discovery import search_arxiv


def reference_evidence(paper):
    body = [b for b in paper.blocks if b.kind != BlockKind.reference]
    result = []
    for index, reference in enumerate(paper.references, 1):
        number = reference.index or index
        anchors = []
        for block in body:
            found = bool(reference.label and f"[{reference.label}]" in block.text)
            for group in (
                re.findall(r"\[([\d\s,;–\-]+)\]", block.text) if reference.index is not None else []
            ):
                numbers = set()
                for part in re.split(r"[,;]", group):
                    values = [int(v) for v in re.findall(r"\d+", part)]
                    if (
                        len(values) == 2
                        and re.search(r"[-–]", part)
                        and 0 <= values[1] - values[0] <= 100
                    ):
                        numbers.update(range(values[0], values[1] + 1))
                    else:
                        numbers.update(values)
                if number in numbers:
                    found = True
            if not found and reference.year and reference.authors:
                names = [
                    (a.split(",")[0] if "," in a else a.split()[-1]).strip(".,").lower()
                    for a in reference.authors[:3]
                    if a.split()
                ]
                found = str(reference.year) in block.text and any(
                    len(n) > 3 and n in block.text.lower() for n in names
                )
            if found:
                anchors.append({"page": block.page, "block_id": block.id, "text": block.text[:500]})
        result.append(
            {
                "index": number,
                "label": reference.label,
                "title": reference.title,
                "raw": reference.raw,
                "body_mentions": len(anchors),
                "anchors": anchors[:3],
                "evidence_score": round(min(0.95, 0.55 + 0.12 * len(anchors)), 2) if anchors else 0,
            }
        )
    # A parser that cannot identify the citation style cannot justify removing
    # every reference. Surface uncertainty instead of inventing low relevance.
    if not any(r["body_mentions"] for r in result):
        for row in result:
            row["evidence_score"] = None
    return result


def title_similarity(left, right):
    def clean(value):
        return re.sub(r"[^a-z0-9]", "", value.lower())

    return SequenceMatcher(None, clean(left), clean(right)).ratio()


async def resolve_references(paper, limit=5, require_evidence=True):
    references = reference_evidence(paper)
    selected = [r for r in references if not require_evidence or r["evidence_score"] != 0]
    selected.sort(key=lambda r: r["evidence_score"] or 0, reverse=True)
    semaphore = asyncio.Semaphore(2)

    async def resolve(row):
        async with semaphore:
            try:
                hits = await search_arxiv(row["title"] or row["raw"][:200], 3)
            except Exception:
                return {**row, "status": "unavailable", "hit": None}
            ranked = sorted(
                hits, key=lambda h: title_similarity(row["title"] or "", h.title), reverse=True
            )
            if not ranked or title_similarity(row["title"] or "", ranked[0].title) < 0.62:
                return {**row, "status": "unresolved", "hit": None}
            hit = ranked[0]
            label = row.get("label") or row["index"]
            hit.reason = f"参考文献 [{label}]；正文提及 {row['body_mentions']} 处；标题匹配通过"
            return {**row, "status": "resolved", "hit": hit.model_dump()}

    return {
        "items": await asyncio.gather(*(resolve(r) for r in selected[:limit])),
        "filtered_without_body_evidence": sum(r["evidence_score"] == 0 for r in references),
    }
