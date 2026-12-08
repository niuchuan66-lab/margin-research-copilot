"""Recover bibliography structure from text and OCR with source anchors."""

from __future__ import annotations

import re
import uuid

from app.models.schemas import Block, BlockKind, ParsedPaper, Reference

REF_NUMBER = re.compile(r"^\s*\[\s*(\d{1,3})\s*\]\s*")
_REF_HEADING = re.compile(r"^(?:\d+\s+)?(?:references|bibliography|参考文献)\s*[:：]?$", re.I)
_DOI = re.compile(r"10\.\d{4,9}/[^\s<>]+", re.I)
_ARXIV = re.compile(r"(?:ar\s*xiv\s*:?\s*)(\d{4}\.\d{4,5})(?:v\d+)?", re.I)


def reference_from_text(text: str, block: Block, number: int | None = None) -> Reference:
    from app.services.parsing import _guess_title

    cleaned = " ".join(text.split())
    content = REF_NUMBER.sub("", cleaned)
    content = re.sub(r"(?<=[a-z])\.(?=[A-Z])", ". ", content)
    year = re.search(r"\b(?:19|20)\d{2}\b", content)
    doi = _DOI.search(content)
    arxiv = _ARXIV.search(content)
    # Full given names are common in this corpus. Do not fabricate author
    # metadata for ambiguous initials-only styles; retain the complete raw text.
    first = re.split(r"(?<=[a-z])\.\s*(?=[A-Z])", content, maxsplit=1)[0]
    authors = []
    if len(first) < len(content) and len(first) < 600:
        authors = [a.strip(" .") for a in re.split(r",\s*|\s+and\s+", first) if a.strip(" .")]
    return Reference(
        id=f"r_{uuid.uuid4().hex[:10]}",
        title=_guess_title(content),
        authors=authors,
        year=int(year.group()) if year else None,
        doi=doi.group().rstrip(".,;") if doi else None,
        arxiv_id=arxiv.group(1) if arxiv else None,
        raw=cleaned,
        index=number,
        page=block.page,
        block_id=block.id,
        bbox=block.bbox,
    )


def recover_references(parsed: ParsedPaper) -> None:
    """Use the OCR result itself; a scanned PDF has no native text to reread."""
    blocks = parsed.blocks
    start = next(
        (i + 1 for i, b in enumerate(blocks) if _REF_HEADING.fullmatch(b.text.strip())), None
    )
    if start is None:
        start = next((i for i, b in enumerate(blocks) if b.kind == BlockKind.reference), None)
    if start is None:
        return
    candidates = []
    for b in blocks[start:]:
        if b.kind == BlockKind.heading and not _REF_HEADING.fullmatch(b.text.strip()):
            break
        candidates.append(b)
    numbered = [b for b in candidates if REF_NUMBER.match(b.text)]
    if not numbered:
        return
    last_page = max(b.page for b in numbered)
    groups: list[list[Block]] = []
    for block in candidates:
        if block.page > last_page:
            break
        if block.text.strip().isdigit():
            continue
        if REF_NUMBER.match(block.text):
            groups.append([block])
        elif groups:
            groups[-1].append(block)
    recovered = []
    for group in groups:
        first = group[0]
        number = int(REF_NUMBER.match(first.text).group(1))
        raw = " ".join(b.text for b in group)
        recovered.append(reference_from_text(raw, first, number))
        for block in group:
            block.kind = BlockKind.reference
    if len(recovered) >= len(parsed.references):
        parsed.references = recovered
    indices = {r.index for r in recovered if r.index is not None}
    if indices:
        parsed.metadata["reference_gaps"] = sorted(set(range(1, max(indices) + 1)) - indices)
    parsed.metadata["reference_extraction"] = "anchored-text"
