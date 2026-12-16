"""Retry OCR only between numbered bibliography anchors. Never impute a label."""

from __future__ import annotations

import logging
from pathlib import Path

from app.models.schemas import BlockKind, ParsedPaper
from app.services.document_structure import REF_NUMBER, recover_references

logger = logging.getLogger(__name__)


def _regions(parsed: ParsedPaper):
    refs = {r.index: r for r in parsed.references if r.index and r.page and r.bbox}
    for number in parsed.metadata.get("reference_gaps", [])[:12]:
        before = max((i for i in refs if i < number), default=None)
        after = min((i for i in refs if i > number), default=None)
        if before is None or after is None:
            continue
        start, end = refs[before], refs[after]
        if not 0 <= end.page - start.page <= 1:
            continue
        for page in range(start.page, end.page + 1):
            yield (
                number,
                page,
                (start.bbox[3] if page == start.page else None),
                (end.bbox[3] if page == end.page else 0),
            )


def _continuations(parsed: ParsedPaper):
    # A full blank line between a hyphenated name and an indented continuation
    # is a candidate for a skipped OCR line, never grounds to invent its text.
    previous = None
    for block in parsed.blocks:
        if block.extraction_method == "page-image":
            continue
        if (
            previous
            and previous.kind == block.kind == BlockKind.reference
            and block.page == previous.page
            and block.bbox
            and previous.bbox
            and block.bbox_space == previous.bbox_space == "bottom-left"
            and previous.text.rstrip().endswith("-")
            and not REF_NUMBER.match(block.text)
        ):
            label = REF_NUMBER.match(previous.text)
            gap = previous.bbox[1] - block.bbox[3]
            if label and 6 <= gap <= 20:
                yield int(label[1]), block.page, previous.bbox[1] + 2, block.bbox[3] - 2
        previous = block


def _rows(image, height, high, low, engine):
    import numpy as np

    scale = 3
    gray = np.asarray(image.convert("L"))
    start = max(0, int((height - high) * scale)) if high else 0
    end = int((height - low) * scale)
    ys = np.flatnonzero((gray[start:end] < 155).sum(axis=1) > 6) + start
    if not len(ys):
        return
    for row in np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1)[:45]:
        y0, y1 = int(row[0]), int(row[-1]) + 1
        if not 10 <= y1 - y0 <= 64:
            continue
        xs = np.flatnonzero((gray[y0:y1] < 155).any(axis=0))
        x0, x1 = int(xs[0]), int(xs[-1]) + 1
        if x1 - x0 < 60:
            continue
        crop = image.crop((max(0, x0 - 8), max(0, y0 - 4), min(image.width, x1 + 8), y1 + 4))
        result, _ = engine(np.array(crop), use_det=False, use_cls=False)
        if result:
            text, confidence = result[0]
            yield (
                text.strip(),
                float(confidence),
                [x0 / scale, height - y1 / scale, x1 / scale, height - y0 / scale],
            )


def _insert(parsed, number, page, rows, *, continuation=False):
    from app.services.parsing import _block

    for text, confidence, bbox in rows:
        label = REF_NUMBER.match(text)
        if confidence < 0.93 or len(text) < 20:
            continue
        if continuation:
            if label or "[" in text or confidence < 0.96:
                continue
        elif not label or int(label[1]) != number:
            continue
        candidate = _block(page, text, kind=BlockKind.reference, bbox=bbox)
        candidate.extraction_method = "reference-ocr"
        # Leave original OCR and continuation lines intact and preserve their IDs.
        center = (bbox[1] + bbox[3]) / 2
        insertion = len(parsed.blocks)
        for i, b in enumerate(parsed.blocks):
            if b.page > page or (b.page == page and b.extraction_method == "page-image"):
                insertion = i
                break
            if b.page == page and b.bbox and (b.bbox[1] + b.bbox[3]) / 2 < center:
                insertion = i
                break
        parsed.blocks.insert(insertion, candidate)
        recover_references(parsed)
        if not any(
            r.index == number
            and (
                r.block_id == candidate.id
                or (continuation and " ".join(text.split()) in (r.raw or ""))
            )
            for r in parsed.references
        ):
            parsed.blocks.remove(candidate)
            recover_references(parsed)
            return False
        kinds = parsed.metadata.get("block_kinds")
        if isinstance(kinds, dict):
            kinds["reference"] = sum(b.kind == BlockKind.reference for b in parsed.blocks)
        parsed.metadata.setdefault("reference_repairs", []).append(
            {
                "index": number,
                "page": page,
                "block_id": candidate.id,
                "confidence": round(confidence, 4),
            }
        )
        return True
    return False


def repair_scanned_references(path: Path, parsed: ParsedPaper) -> None:
    """Best-effort second pass, bounded to three regions and 45 lines per region."""
    if not parsed.metadata.get("ocr_pages"):
        return
    regions = [(*region, False) for region in _regions(parsed)]
    regions.extend((*region, True) for region in _continuations(parsed))
    if not regions or not path.is_file():
        return
    from app.services.parsing import _PDFIUM_LOCK, _close_page, _load_ocr_engine, _page_image

    try:
        import pypdfium2 as pdfium

        with _PDFIUM_LOCK:
            loaded = _load_ocr_engine()
            if not loaded or loaded[0] != "rapidocr":
                return
            pdf = pdfium.PdfDocument(str(path))
            try:
                for number, page, high, low, continuation in regions[:3]:
                    if not continuation and number not in parsed.metadata.get("reference_gaps", []):
                        continue
                    source = pdf[page - 1]
                    try:
                        width, height = source.get_size()
                        if width * height * 9 > 16000000 or (high or height) <= low:
                            continue
                        image = _page_image(source, 3)
                    finally:
                        _close_page(source)
                    _insert(
                        parsed,
                        number,
                        page,
                        _rows(image, height, high, low, loaded[1]),
                        continuation=continuation,
                    )
            finally:
                _close_page(pdf)
    except Exception as exc:
        logger.warning("Reference OCR retry unavailable (%s)", type(exc).__name__)
