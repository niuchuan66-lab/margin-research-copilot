"""Recover bibliography structure from text and OCR with source anchors."""

from __future__ import annotations

import re
import uuid

from app.models.schemas import Block, BlockKind, ParsedPaper, Reference

REF_NUMBER = re.compile(r"^\s*\[\s*(\d{1,3})\s*\]\s*")
REF_LABEL = re.compile(r"\[\s*(\d{1,3}|(?=[A-Za-z0-9+._-]*\d)[A-Za-z][A-Za-z0-9+._-]{1,24})\s*\]")
_REF_HEADING = re.compile(r"^(?:\d+\s+)?(?:references|bibliography|参考文献)\s*[:：]?$", re.I)
_DOI = re.compile(r"10\.\d{4,9}/[^\s<>]+", re.I)
_ARXIV = re.compile(r"(?:ar\s*xiv\s*:?\s*)(\d{4}\.\d{4,5})(?:v\d+)?", re.I)


def recover_metadata(parsed: ParsedPaper, filename: str = "") -> None:
    """Fill missing dates from an identifier or an explicit publication line."""
    first_page = "\n".join(b.text for b in parsed.blocks if b.page == 1)
    match = re.fullmatch(r"(\d{4}\.\d{4,5})(?:v\d+)?(?:_img)?\.pdf", filename, re.I)
    stamp = _ARXIV.search(first_page)
    identifier = match.group(1) if match else stamp.group(1) if stamp else None
    if identifier and 1 <= int(identifier[2:4]) <= 12:
        parsed.metadata.setdefault("arxiv_id", identifier)
        if not parsed.metadata.get("year"):
            parsed.metadata.update(year=2000 + int(identifier[:2]), year_source="arxiv_identifier")
    if not parsed.metadata.get("year"):
        printed = re.search(
            r"(?:Proceedings of|Copyright|©|Published)[^\n]{0,160}?\b((?:19|20)\d{2})\b",
            first_page,
            re.I,
        )
        if printed:
            parsed.metadata.update(
                year=int(printed.group(1)), year_source="printed_publication_line"
            )


def reference_from_text(text: str, block: Block, number: int | None = None) -> Reference:
    from app.services.parsing import _guess_title

    cleaned = " ".join(text.split())
    label_match = REF_LABEL.match(cleaned)
    content = cleaned[label_match.end() :] if label_match else cleaned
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
        label=label_match.group(1) if label_match else None,
        page=block.page,
        block_id=block.id,
        bbox=block.bbox,
    )


def recover_references(parsed: ParsedPaper) -> None:
    """Use the OCR result itself; a scanned PDF has no native text to reread."""
    blocks = parsed.blocks
    if recover_labelled_references(parsed):
        return
    start = next(
        (i + 1 for i, b in enumerate(blocks) if _REF_HEADING.fullmatch(b.text.strip())), None
    )
    if start is None:
        start = next((i for i, b in enumerate(blocks) if b.kind == BlockKind.reference), None)
    if start is None:
        recover_author_year_references(parsed)
        if parsed.metadata.get("reference_extraction") != "author-year-text":
            recover_named_references(parsed)
        return
    candidates = []
    for b in blocks[start:]:
        if b.kind == BlockKind.heading and not _REF_HEADING.fullmatch(b.text.strip()):
            break
        candidates.append(b)
    numbered = [b for b in candidates if REF_NUMBER.match(b.text)]
    if not numbered:
        recover_author_year_references(parsed)
        if parsed.metadata.get("reference_extraction") != "author-year-text":
            recover_named_references(parsed)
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


def recover_labelled_references(parsed: ParsedPaper) -> bool:
    start = next(
        (i + 1 for i, b in enumerate(parsed.blocks) if _REF_HEADING.fullmatch(b.text.strip())), None
    )
    if start is None:
        start = next(
            (i for i, b in enumerate(parsed.blocks) if b.kind == BlockKind.reference), None
        )
    if start is None:
        return False
    window = []
    for block in parsed.blocks[start:]:
        if block.kind == BlockKind.heading:
            if _REF_HEADING.fullmatch(block.text.strip()):
                continue
            break
        window.append(block)
    last_page = max((b.page for b in window if REF_LABEL.search(b.text)), default=0)
    groups = []
    for block in window:
        if block.page > last_page:
            break
        if block.text.strip().isdigit():
            continue
        matches = list(REF_LABEL.finditer(block.text))
        if not matches:
            if groups:
                groups[-1][1].append(block.text)
                block.kind = BlockKind.reference
            continue
        if groups and matches[0].start() > 0:
            groups[-1][1].append(block.text[: matches[0].start()])
        for offset, match in enumerate(matches):
            end = matches[offset + 1].start() if offset + 1 < len(matches) else len(block.text)
            groups.append((block, [block.text[match.start() : end]], match.group(1)))
        block.kind = BlockKind.reference
    if not groups:
        return False
    refs = []
    for block, parts, label in groups:
        raw = " ".join(parts)
        if len(raw) < 20:
            continue
        refs.append(reference_from_text(raw, block, int(label) if label.isdigit() else None))
    if not refs:
        return False
    by_label = {}
    for ref in refs:
        if ref.label not in by_label:
            by_label[ref.label] = ref
    image_ids = {b.id for b in parsed.blocks if b.extraction_method == "page-image"}
    for ref in parsed.references:
        label = ref.label or (str(ref.index) if ref.index else None)
        if label and ref.block_id in image_ids:
            by_label[label] = ref
    refs = list(by_label.values())
    parsed.references = refs
    numeric = {r.index for r in refs if r.index is not None}
    parsed.metadata["reference_gaps"] = (
        sorted(set(range(1, max(numeric) + 1)) - numeric) if numeric else []
    )
    parsed.metadata["reference_extraction"] = "anchored-labels"
    return True


def recover_named_references(parsed: ParsedPaper) -> None:
    """ACL style: full author names followed by an unparenthesized year."""
    blocks = parsed.blocks
    start = next(
        (i + 1 for i, b in enumerate(blocks) if _REF_HEADING.fullmatch(b.text.strip())), None
    )
    if start is None:
        start = next((i for i, b in enumerate(blocks) if b.kind == BlockKind.reference), None)
    if start is None:
        return
    selected = []
    for block in blocks[start:]:
        if block.kind == BlockKind.heading:
            break
        selected.append(block)
    full = " ".join(b.text for b in selected).replace("\ufffe", "")
    name = r"[A-ZÀ-ÿ][A-Za-zÀ-ÿ’'.-]+(?:\s+[A-ZÀ-ÿ][A-Za-zÀ-ÿ’'.-]+){1,5}"
    pattern = re.compile(
        r"(?:^|(?<=\.)\s+)("
        + name
        + r"(?:(?:,|\s+and\s+)[^\d]{0,500})?\.)\s*((?:19|20)\d{2}[a-z]?)\.\s+"
    )
    matches = list(pattern.finditer(full))
    if len(matches) < 2:
        return
    starts, offset = [], 0
    for block in selected:
        starts.append((offset, block))
        offset += len(block.text.replace("\ufffe", "")) + 1
    refs = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(full)
        raw = full[match.start() : end].strip()
        source = next((b for pos, b in reversed(starts) if pos <= match.start()), selected[0])
        reference = reference_from_text(raw, source)
        reference.authors = [
            s.strip(" .") for s in re.split(r",\s*|\s+and\s+", match.group(1)) if s.strip(" .")
        ]
        reference.year = int(match.group(2)[:4])
        reference.title = re.split(r"(?<=[.!?])\s+(?=[A-Z])", full[match.end() : end], maxsplit=1)[
            0
        ].rstrip(".")[:300]
        refs.append(reference)
    parsed.references = refs
    parsed.metadata["reference_extraction"] = "names-year-text"


def recover_author_year_references(parsed: ParsedPaper) -> None:
    """Books and APA papers use author/year entries instead of numeric labels."""
    heading = re.compile(r"^(?:\d+\s+)?(?:bibliography|references)(?:\s+\d+)?$", re.I)
    author = re.compile(r"^[A-ZÀ-ÿ][\wÀ-ÿ’' .-]{1,45},\s*[A-Z](?:\.|[a-z])")
    year = re.compile(r"\((?:19|20)\d{2}[a-z]?\)")
    lines = [
        (line.strip().replace("\ufffe", ""), b)
        for b in parsed.blocks
        for line in b.text.splitlines()
        if line.strip()
    ]
    start = next(
        (
            i + 1
            for i, (text, head) in enumerate(lines)
            if heading.fullmatch(text)
            and any(author.match(t) and b.page <= head.page + 1 for t, b in lines[i + 1 : i + 15])
            and year.search(
                " ".join(t for t, b in lines[i + 1 : i + 20] if b.page <= head.page + 1)
            )
        ),
        None,
    )
    if start is None:
        return
    groups, current = [], []
    for offset in range(start, len(lines)):
        text, block = lines[offset]
        if (
            heading.fullmatch(text)
            or text.isdigit()
            or text.startswith(("Draft:", "Draft version"))
        ):
            continue
        if re.fullmatch(r"(?:\d+\s+)?(?:Index|Appendix)(?:\s+\d+)?", text, re.I):
            break
        has_year = bool(year.search(" ".join(t for t, _ in current)))
        upcoming = " ".join(t for t, _ in lines[offset : offset + 8])
        if author.match(text) and (not current or has_year) and year.search(upcoming):
            if current:
                groups.append(current)
            current = []
        if current or author.match(text):
            current.append((text, block))
    if current:
        groups.append(current)
    references = []
    for group in groups:
        raw = " ".join(text for text, _ in group)
        raw = re.sub(r"(\w)[-￾]\s+(?=[a-z])", r"\1", raw)
        match = year.search(raw)
        if not match:
            continue
        block = group[0][1]
        reference = reference_from_text(raw, block)
        after = raw[match.end() :].lstrip(". ")
        reference.title = re.split(r"(?<=[.!?])\s+(?=[A-Z])", after, maxsplit=1)[0].rstrip(".")[
            :300
        ]
        names = raw[: match.start()].strip(" .&")
        reference.authors = [
            s.strip(" .&")
            for s in re.split(r",\s*(?=[A-ZÀ-ÿ][a-zÀ-ÿ’'-]+,)", names)
            if s.strip(" .&")
        ]
        reference.year = int(re.search(r"\d{4}", match.group()).group())
        references.append(reference)
        for _, source in group:
            if source.kind != BlockKind.heading:
                source.kind = BlockKind.reference
    if len(references) > len(parsed.references):
        parsed.references = references
        parsed.metadata["reference_extraction"] = "author-year-text"
