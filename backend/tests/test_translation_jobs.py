import asyncio

import pytest

from app.models.schemas import Block, BlockKind, Paper, TranslatedBlock
from app.services import translation_jobs as service


@pytest.fixture
def translations(monkeypatch, tmp_path):
    cache = service.TranslationStore(tmp_path / "translations.db")
    monkeypatch.setattr(service, "_store", cache)
    monkeypatch.setattr(service, "_tasks", {})
    monkeypatch.setattr(service, "_slots", asyncio.Semaphore(2))
    yield cache
    cache.close()


@pytest.mark.asyncio
async def test_translation_covers_long_blocks_preserves_math_and_reuses_cache(
    monkeypatch, translations
):
    calls = []

    async def translate(blocks, lang):
        calls.append([b.text for b in blocks])
        assert sum(len(b.text) for b in blocks) <= 3600
        return [
            TranslatedBlock(
                block_id=b.id, page=b.page, source=b.text, translation="译" + b.text, status="ok"
            )
            for b in blocks
        ]

    monkeypatch.setattr(service, "translate_blocks", translate)
    paper = Paper(
        id="p",
        filename="p.pdf",
        blocks=[
            Block(id="long", page=1, text="a" * 5000),
            Block(id="math", page=2, text="x=y", kind=BlockKind.formula),
        ],
    )
    result = await service.translate_selected(paper, paper.blocks, "zh-CN")
    assert result[0].translation.count("a") == 5000
    assert result[1].translation == "x=y"
    count = len(calls)
    await service.translate_selected(paper, paper.blocks, "zh-CN")
    assert len(calls) == count
    paper.blocks[0].text = "changed"
    await service.translate_selected(paper, paper.blocks, "zh-CN")
    assert len(calls) == count + 1


@pytest.mark.asyncio
async def test_job_idempotency_and_complete_exports(monkeypatch, translations):
    gate = asyncio.Event()

    async def translate(blocks, lang):
        await gate.wait()
        return [
            TranslatedBlock(
                block_id=b.id, page=b.page, source=b.text, translation="<译文>", status="ok"
            )
            for b in blocks
        ]

    paper = Paper(
        id="p",
        filename="p.pdf",
        title="<Paper>",
        blocks=[Block(id="b", page=1, text="<script>source</script>")],
    )
    monkeypatch.setattr(service, "translate_blocks", translate)
    monkeypatch.setattr(service.paper_store, "get", lambda pid: paper)
    job = service.start(paper, "zh-CN")
    assert service.start(paper, "zh-CN")["id"] == job["id"]
    with pytest.raises(ValueError, match="尚未完成"):
        service.export(job, paper, "html")
    gate.set()
    await service._tasks[job["id"]]
    done = translations.get(job["id"])
    assert done["status"] == "completed"
    html = service.export(done, paper, "html")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<译文>" in service.export(done, paper, "markdown")
    paper.blocks[0].text = "updated source"
    with pytest.raises(ValueError, match="已变化"):
        service.export(done, paper, "markdown")
