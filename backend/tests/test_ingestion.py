"""Shared ingestion invariants: cleanup, idempotency, indexing and restart recovery."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.models.schemas import Block, Paper, PaperStatus, ParsedPaper
from app.services import ingestion
from app.services.jobs import JobStore
from app.store import PaperStore


@pytest.fixture
def isolated_ingestion(monkeypatch, tmp_path):
    store = PaperStore(tmp_path / "papers.db")
    jobs = JobStore(tmp_path / "jobs.db")
    monkeypatch.setattr(ingestion, "paper_store", store)
    monkeypatch.setattr(ingestion, "jobs", jobs)
    monkeypatch.setattr(ingestion, "_parse_tasks", {})
    monkeypatch.setattr(ingestion, "_parse_semaphore", asyncio.Semaphore(2))
    monkeypatch.setattr(
        ingestion,
        "settings",
        replace(
            ingestion.settings,
            data_dir=tmp_path,
            upload_dir=tmp_path / "uploads",
            max_upload_mb=1,
            parse_queue_limit=1,
        ),
    )
    yield store, jobs, tmp_path
    store.close()
    jobs.close()


@pytest.mark.asyncio
async def test_oversized_stream_stops_early_and_removes_partial_file(isolated_ingestion):
    store, _, root = isolated_ingestion
    reads = []

    async def source():
        for i in range(5):
            reads.append(i)
            yield b"%PDF-" + b"x" * (600 * 1024)

    with pytest.raises(ingestion.IngestionError) as error:
        await ingestion.ingest_pdf("large.pdf", source())
    assert error.value.status_code == 413
    assert len(reads) == 2
    assert list((root / "uploads").iterdir()) == []
    assert not store.list()


@pytest.mark.asyncio
async def test_corrupt_pdf_header_is_not_enough_to_enter_library(isolated_ingestion):
    store, _, root = isolated_ingestion

    async def source():
        yield b"%PDF-1.4\ninvalid payload"

    with pytest.raises(ingestion.IngestionError):
        await ingestion.ingest_pdf("broken.pdf", source())
    assert not store.list()
    assert not list((root / "uploads").iterdir())


@pytest.mark.asyncio
async def test_parse_is_idempotent_and_queue_is_bounded(isolated_ingestion, monkeypatch):
    store, jobs, root = isolated_ingestion
    gate = asyncio.Event()

    async def parse(*args):
        await gate.wait()

    monkeypatch.setattr(ingestion, "_parse_paper", parse)
    for pid in ["one", "two"]:
        path = root / f"{pid}.pdf"
        path.write_bytes(b"test")
        store.add(Paper(id=pid, filename=path.name, metadata={"file_path": str(path)}))
    job = ingestion.schedule_parse("one")
    assert ingestion.schedule_parse("one").id == job.id
    with pytest.raises(ingestion.IngestionError) as error:
        ingestion.schedule_parse("two")
    assert error.value.status_code == 429
    with pytest.raises(ingestion.IngestionError):
        ingestion.ensure_not_parsing("one")
    await asyncio.sleep(0)
    await ingestion.shutdown_parses()
    assert jobs.get(job.id).status == "queued"


@pytest.mark.asyncio
async def test_paper_becomes_ready_only_after_indexing(isolated_ingestion, monkeypatch):
    store, jobs, root = isolated_ingestion
    path = root / "paper.pdf"
    path.write_bytes(b"test")
    paper = Paper(
        id="p", filename="paper.pdf", status=PaperStatus.parsing, metadata={"file_path": str(path)}
    )
    store.add(paper)
    job = jobs.create("p")
    parsed = ParsedPaper(
        pages=5,
        blocks=[Block(id="b", page=1, text="valid text " * 5)],
        metadata={"ocr_skipped_pages": 2},
    )
    monkeypatch.setattr(ingestion, "parse_pdf", lambda *a: parsed)
    indexed = []

    def index(candidate):
        assert store.get("p").status == PaperStatus.parsing
        indexed.append(candidate)

    monkeypatch.setattr(ingestion, "index_paper", index)
    await ingestion._parse_paper(job.id, "p", path, paper)
    assert len(indexed) == 1
    assert store.get("p").status == PaperStatus.ready
    assert store.get("p").metadata["parse_complete"] is False
    assert store.summaries()[0].warnings
    assert jobs.get(job.id).status == "done"


@pytest.mark.asyncio
async def test_index_failure_never_publishes_ready_paper(isolated_ingestion, monkeypatch):
    store, jobs, root = isolated_ingestion
    paper = Paper(id="p", filename="p.pdf", status=PaperStatus.parsing)
    store.add(paper)
    job = jobs.create("p")
    monkeypatch.setattr(ingestion, "parse_pdf", lambda *a: ParsedPaper(pages=1))

    def fail(*a):
        raise RuntimeError("index unavailable")

    monkeypatch.setattr(ingestion, "index_paper", fail)
    monkeypatch.setattr(ingestion, "remove_paper_from_index", lambda *a: None)
    await ingestion._parse_paper(job.id, "p", root / "p.pdf", paper)
    assert store.get("p").status == PaperStatus.failed
    assert jobs.get(job.id).status == "failed"


@pytest.mark.asyncio
async def test_restart_resumes_the_same_persisted_job(isolated_ingestion, monkeypatch):
    store, jobs, root = isolated_ingestion
    path = root / "p.pdf"
    path.write_bytes(b"test")
    store.add(
        Paper(
            id="p", filename="p.pdf", status=PaperStatus.parsing, metadata={"file_path": str(path)}
        )
    )
    job = jobs.create("p")
    jobs.update(job.id, status="running")
    jobs.close()
    reloaded = JobStore(root / "jobs.db")
    monkeypatch.setattr(ingestion, "jobs", reloaded)

    async def parse(job_id, *args):
        reloaded.update(job_id, status="done")

    monkeypatch.setattr(ingestion, "_parse_paper", parse)
    ingestion.resume_pending()
    await asyncio.gather(*ingestion._parse_tasks.values())
    assert reloaded.latest_for_paper("p").id == job.id
    assert reloaded.get(job.id).status == "done"
    reloaded.close()


def test_publisher_metadata_filename_is_not_a_paper_title():
    assert not ingestion._looks_like_title("01 Editorial.qxd")
    assert ingestion._looks_like_title("Attention Is All You Need")
