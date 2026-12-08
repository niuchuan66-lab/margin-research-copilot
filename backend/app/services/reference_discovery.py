"""Resolve bibliography entries while retaining the originating citation context."""

import asyncio
import re
from difflib import SequenceMatcher

from app.models.schemas import BlockKind
from app.services.discovery import search_arxiv


def reference_evidence(paper):
    # Index citation labels once per text block, including numeric ranges.
    by_label, by_number, by_year = {}, {}, {}
    for index, reference in enumerate(paper.references):
        if reference.label:
            by_label.setdefault(reference.label, []).append(index)
        if reference.index is not None:
            by_number.setdefault(reference.index, []).append(index)
        if reference.year and reference.authors:
            names = [
                (a.split(",")[0] if "," in a else a.split()[-1]).strip(".,").lower()
                for a in reference.authors[:3]
                if a.split()
            ]
            by_year.setdefault(str(reference.year), []).append((index, names))
    mentions = [0] * len(paper.references)
    anchors = [[] for _ in paper.references]
    for block in paper.blocks:
        if block.kind == BlockKind.reference:
            continue
        found = set()
        for label in re.findall(r"\[([^\]\n]{1,80})\]", block.text):
            found.update(by_label.get(label, []))
            if not re.fullmatch(r"[\d\s,;–\-]+", label):
                continue
            for part in re.split(r"[,;]", label):
                values = [int(v) for v in re.findall(r"\d+", part)]
                if (
                    len(values) == 2
                    and re.search(r"[-–]", part)
                    and 0 <= values[1] - values[0] <= 100
                ):
                    values = range(values[0], values[1] + 1)
                for number in values:
                    found.update(by_number.get(number, []))
        lowered = block.text.lower()
        for year in set(re.findall(r"(?=(\d{4}))", block.text)):
            for index, names in by_year.get(year, []):
                if any(len(name) > 3 and name in lowered for name in names):
                    found.add(index)
        for index in found:
            mentions[index] += 1
            if len(anchors[index]) < 3:
                anchors[index].append(
                    {"page": block.page, "block_id": block.id, "text": block.text[:500]}
                )
    result = [
        {
            "index": reference.index or index + 1,
            "label": reference.label,
            "title": reference.title,
            "raw": reference.raw,
            "body_mentions": mentions[index],
            "anchors": anchors[index],
            "evidence_score": round(min(0.95, 0.55 + 0.12 * mentions[index]), 2)
            if mentions[index]
            else 0,
        }
        for index, reference in enumerate(paper.references)
    ]
    # Unknown citation styles cannot justify excluding every bibliography entry.
    if not any(mentions):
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
                hits = await search_arxiv(row["title"] or row["raw"][:200], 3, title_only=True)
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
