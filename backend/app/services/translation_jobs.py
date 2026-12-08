"""Persistent whole-paper translation, resumable by source block checksum."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import sqlite3
import time
import uuid
from pathlib import Path
from threading import RLock

from app.core.config import settings
from app.models.schemas import Block, BlockKind, Paper, TranslatedBlock
from app.services.translation import translate_blocks
from app.store import paper_store


def fingerprint(paper: Paper) -> str:
    return hashlib.sha256("\n".join(b.id + b.text for b in paper.blocks).encode()).hexdigest()


class TranslationStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS translations (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS translation_jobs (id TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.conn.commit()

    def cache_key(self, paper_id: str, lang: str, block: Block) -> str:
        return hashlib.sha256((paper_id + lang + block.id + block.text).encode()).hexdigest()

    def cached(self, paper_id: str, lang: str, block: Block) -> TranslatedBlock | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM translations WHERE key=?",
                (self.cache_key(paper_id, lang, block),),
            ).fetchone()
        return TranslatedBlock.model_validate_json(row[0]) if row else None

    def save_translation(self, paper_id: str, lang: str, block: Block, value: TranslatedBlock):
        if value.status != "ok":
            return
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO translations VALUES (?,?)",
                (self.cache_key(paper_id, lang, block), value.model_dump_json()),
            )
            self.conn.commit()

    def jobs(self) -> list[dict]:
        with self.lock:
            return [
                json.loads(r[0]) for r in self.conn.execute("SELECT value FROM translation_jobs")
            ]

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM translation_jobs WHERE id=?", (job_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, job: dict) -> dict:
        job = {**job, "updated_at": time.time()}
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO translation_jobs VALUES (?,?)",
                (job["id"], json.dumps(job, ensure_ascii=False)),
            )
            self.conn.commit()
        return job

    def close(self):
        with self.lock:
            self.conn.close()


_store: TranslationStore | None = None
_tasks: dict[str, asyncio.Task] = {}
_slots = asyncio.Semaphore(2)


def store() -> TranslationStore:
    global _store
    if _store is None:
        _store = TranslationStore(settings.data_dir / "translations.db")
    return _store


def cached_page(paper: Paper, language: str, page: int | None = None) -> list[TranslatedBlock]:
    return [
        value
        for block in paper.blocks
        if (page is None or block.page == page)
        and (value := store().cached(paper.id, language, block)) is not None
    ]


async def translate_selected(
    paper: Paper, blocks: list[Block], language: str, progress=None
) -> list[TranslatedBlock]:
    results = {b.id: store().cached(paper.id, language, b) for b in blocks}
    segments: list[Block] = []
    parts: dict[str, list[str]] = {}
    for block in blocks:
        if results[block.id] is not None:
            continue
        if block.kind in {BlockKind.formula, BlockKind.reference} or block.text.strip().startswith(
            "```"
        ):
            value = TranslatedBlock(
                block_id=block.id,
                page=block.page,
                bbox=block.bbox,
                source=block.text,
                translation=block.text,
                status="ok",
            )
            results[block.id] = value
            store().save_translation(paper.id, language, block, value)
            continue
        pieces = [block.text[i : i + 1600] for i in range(0, len(block.text), 1600)] or [""]
        parts[block.id] = []
        for index, text in enumerate(pieces):
            sid = f"{block.id}:segment:{index}"
            parts[block.id].append(sid)
            segments.append(block.model_copy(update={"id": sid, "text": text}))
    translated = {}
    batch: list[Block] = []
    size = 0

    async def flush():
        if not batch:
            return
        values = await translate_blocks(batch, language)
        for value in values:
            translated[value.block_id] = value
        for block in blocks:
            if results[block.id] is not None or block.id not in parts:
                continue
            ids = parts[block.id]
            if not all(sid in translated for sid in ids):
                continue
            values = [translated[sid] for sid in ids]
            good = all(v.status == "ok" and v.translation for v in values)
            value = TranslatedBlock(
                block_id=block.id,
                page=block.page,
                bbox=block.bbox,
                source=block.text,
                translation="\n".join(v.translation or "" for v in values) if good else None,
                status="ok" if good else "error",
            )
            results[block.id] = value
            store().save_translation(paper.id, language, block, value)
        if progress:
            progress(sum(v is not None and v.status == "ok" for v in results.values()))

    for segment in segments:
        if batch and (len(batch) >= 6 or size + len(segment.text) > 3600):
            await flush()
            batch, size = [], 0
        batch.append(segment)
        size += len(segment.text)
    await flush()
    if progress:
        progress(sum(v is not None and v.status == "ok" for v in results.values()))
    return [
        results[b.id]
        or TranslatedBlock(
            block_id=b.id, page=b.page, bbox=b.bbox, source=b.text, translation=None, status="error"
        )
        for b in blocks
    ]


def start(paper: Paper, language: str) -> dict:
    checksum = fingerprint(paper)
    existing = next(
        (
            j
            for j in store().jobs()
            if j["paper_id"] == paper.id
            and j["language"] == language
            and j["fingerprint"] == checksum
        ),
        None,
    )
    if existing and (existing["id"] in _tasks or existing["status"] == "completed"):
        return existing
    if len(_tasks) >= 8:
        raise ValueError("翻译队列已满，请稍后重试")
    job = existing or {
        "id": uuid.uuid4().hex[:16],
        "paper_id": paper.id,
        "language": language,
        "fingerprint": checksum,
        "completed": 0,
        "total": len(paper.blocks),
        "created_at": time.time(),
    }
    job = store().put({**job, "status": "queued", "error": None})
    task = asyncio.create_task(_run(job))
    _tasks[job["id"]] = task
    task.add_done_callback(lambda _: _tasks.pop(job["id"], None))
    return job


async def _run(job: dict):
    try:
        async with _slots:
            paper = paper_store.get(job["paper_id"])
            if paper is None or fingerprint(paper) != job["fingerprint"]:
                raise ValueError("论文内容已变化，请重新开始翻译")
            job.update(status="running")
            store().put(job)

            def progress(done):
                job["completed"] = done
                store().put(job)

            values = await translate_selected(paper, paper.blocks, job["language"], progress)
            missing = sum(v.status != "ok" for v in values)
            job.update(
                status="partial" if missing else "completed",
                failed=missing,
                completed=len(values) - missing,
            )
            store().put(job)
    except asyncio.CancelledError:
        # Cancellation is marked explicitly by cancel(); shutdown queues work.
        if store().get(job["id"])["status"] != "cancelled":
            job["status"] = "queued"
            store().put(job)
        raise
    except Exception as exc:
        store().put({**job, "status": "failed", "error": str(exc)[:200]})


def cancel(job_id: str) -> dict | None:
    job = store().get(job_id)
    if job is None:
        return None
    job = store().put({**job, "status": "cancelled"})
    if task := _tasks.get(job_id):
        task.cancel()
    return job


def resume():
    for job in store().jobs():
        if job["status"] in {"running", "queued"} and (paper := paper_store.get(job["paper_id"])):
            start(paper, job["language"])


async def shutdown():
    global _store
    tasks = list(_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _tasks.clear()
    if _store is not None:
        _store.close()
        _store = None


def export(job: dict, paper: Paper, format: str) -> str:
    if fingerprint(paper) != job["fingerprint"]:
        raise ValueError("论文内容已变化，请重新翻译后导出")
    values = cached_page(paper, job["language"])
    if len(values) != len(paper.blocks):
        raise ValueError("全文翻译尚未完成，请完成或重试失败片段后导出")
    by_id = {value.block_id: value for value in values}
    if format == "markdown":
        lines = [f"# {paper.title or paper.filename}", "", f"目标语言：{job['language']}", ""]
        for block in paper.blocks:
            lines += [
                f"<!-- page {block.page}, block {block.id} -->",
                by_id[block.id].translation or block.text,
                "",
            ]
        return "\n".join(lines)
    sections = []
    for block in paper.blocks:
        source = html.escape(block.text)
        target = html.escape(by_id[block.id].translation or block.text)
        sections.append(
            f'<section id="{html.escape(block.id)}"><small>第 {block.page} 页</small>'
            f'<div class="pair"><pre>{source}</pre><pre>{target}</pre></div></section>'
        )
    return (
        '<!doctype html><html lang="zh"><meta charset="utf-8"><title>'
        + html.escape(paper.title or paper.filename)
        + "</title><style>body{max-width:1200px;margin:40px auto;"
        "font:16px/1.7 sans-serif;padding:20px}.pair{display:grid;"
        "grid-template-columns:1fr 1fr;gap:24px}pre{white-space:pre-wrap;"
        "overflow-wrap:anywhere;font:inherit}section{border-bottom:1px solid #ddd}"
        "small{color:#666}@media(max-width:700px){.pair{grid-template-columns:1fr}}"
        "</style><body><h1>"
        + html.escape(paper.title or paper.filename)
        + "</h1>"
        + "".join(sections)
        + "</body></html>"
    )
