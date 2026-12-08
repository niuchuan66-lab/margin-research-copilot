"""Plan executor: runs tool steps in order, emits progress, composes the answer."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.agent.router import AgentPlan, replan_request
from app.agent.tools import REGISTRY
from app.agent.tools.base import ToolContext, ToolResult
from app.core.config import settings
from app.services.llm import chat, last_call

logger = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(r"^\$([A-Za-z_][\w.]*)$")
_SUMMARY_SYSTEM_PROMPT = (
    "你是 Margin 科研助手的汇总模块。仅依据下面给出的工具执行结果回答用户问题，"
    "不要编造工具没有返回的数据、数值或文献；如果工具失败，直接说明失败原因。"
    "用中文简洁作答，可用短列表。"
)

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]


class AgentRunResult(BaseModel):
    answer: str = ""
    citations: list[dict[str, Any]] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    model: str = "extractive-fallback"
    grounded: bool = False


async def run_plan(plan: AgentPlan, context: ToolContext, emit: Emit) -> AgentRunResult:
    trace = [f"plan: {plan.intent or '（未命名）'}（{len(plan.steps)} 步）"]
    citations, variables, history = [], {}, []
    pending = list(plan.steps)
    last_result = None
    seen = set()
    replans = calls = 0
    while pending and calls < 8:
        step = pending.pop(0)
        tool = REGISTRY.get(step.tool)
        if tool is None:
            message = f"未知工具：{step.tool}"
            trace.append(message)
            last_result = ToolResult(ok=False, summary=message)
            await emit("tool_result", {"tool": step.tool, "ok": False, "summary": message})
            break
        args_data = _resolve_args(step.args, variables)
        signature = (step.tool, json.dumps(args_data, sort_keys=True, ensure_ascii=False))
        if signature in seen:
            last_result = ToolResult(ok=False, summary="已停止重复工具调用，请调整目标后重试")
            history.append(last_result.summary)
            break
        seen.add(signature)
        calls += 1
        await emit("tool_start", {"tool": step.tool, "args": args_data})
        trace.append(f"tool: {step.tool} 开始")
        try:
            validated = tool.args_model.model_validate(args_data)
            task = asyncio.create_task(tool.run(validated, context))
            try:
                async with asyncio.timeout(90):
                    while not task.done():
                        await asyncio.wait({task}, timeout=3)
                        if not task.done():
                            await emit("tool_progress", {"tool": step.tool, "message": "仍在执行"})
                    result = task.result()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        except ValidationError as exc:
            result = ToolResult(ok=False, summary=f"参数校验失败：{exc.errors()[:1]}")
        except TimeoutError:
            result = ToolResult(ok=False, summary="工具执行超时")
        except Exception as exc:
            logger.exception("Tool %s crashed", step.tool)
            result = ToolResult(ok=False, summary=f"工具执行异常：{type(exc).__name__}")
        last_result = result
        summary = (result.summary or "").strip()[:240]
        await emit(
            "tool_result",
            {"tool": step.tool, "ok": result.ok, "summary": summary, "artifacts": result.artifacts},
        )
        trace.append(f"tool: {step.tool} → {summary}")
        history.append(f"[{step.tool}] {summary}")
        citations.extend(result.citations)
        variables.update(result.data)
        if not result.ok:
            if replans >= 1:
                break
            replans += 1
            updated = await replan_request(context.question, context.paper_ids, history, variables)
            if updated is None or not updated.steps:
                break
            trace.append(f"replan: {updated.intent}（{len(updated.steps)} 步）")
            await emit(
                "replan",
                {"intent": updated.intent, "steps": [s.model_dump() for s in updated.steps]},
            )
            pending = list(updated.steps)
    if pending and calls >= 8:
        last_result = ToolResult(ok=False, summary="已达到本次工具调用上限，请缩小任务范围")
        history.append(last_result.summary)
    answer, model, grounded = await _compose_answer(
        context.question, history, last_result, citations
    )
    trace.append(f"answer: {model}")
    return AgentRunResult(
        answer=answer, citations=citations, trace=trace, model=model, grounded=grounded
    )


async def _compose_answer(
    question: str,
    history: list[str],
    last_result: ToolResult | None,
    citations: list[dict[str, Any]],
) -> tuple[str, str, bool]:
    if last_result is not None and last_result.ok and "answer" in last_result.data:
        answer = str(last_result.data.get("answer") or "")
        model = str(last_result.data.get("model") or settings.llm_model)
        grounded = bool(last_result.data.get("grounded"))
        return answer, model, grounded
    if last_result is None:
        if history:
            return f"任务未完成：{history[-1]}", "extractive-fallback", False
        return "没有执行任何工具，无法完成任务。", "extractive-fallback", False
    if settings.llm_configured:
        summary = await chat(
            [
                {"role": "system", "content": _SUMMARY_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"用户问题：{question}\n\n工具执行结果：\n" + "\n".join(history[:20])
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=900,
        )
        if summary:
            # Tool citations locate sources; they do not verify a newly composed claim.
            return summary.strip(), last_call().model, False
    if not last_result.ok:
        return (
            f"任务未完成：{last_result.summary}",
            "extractive-fallback",
            False,
        )
    return (
        "已完成以下步骤：\n" + "\n".join(f"- {item}" for item in history),
        "extractive-fallback",
        False,
    )


def _resolve_args(args: dict[str, Any], variables: dict[str, Any]) -> dict[str, Any]:
    def resolve(value):
        if isinstance(value, str):
            match = _PLACEHOLDER_RE.match(value)
            return _dotted_get(variables, match.group(1)) if match else value
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, dict):
            return {key: resolve(item) for key, item in value.items()}
        return value

    return resolve(args)


def _dotted_get(variables: dict[str, Any], path: str) -> Any:
    value: Any = variables
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value
