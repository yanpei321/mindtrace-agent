"""模型适配层。

两种通道：
  1. offline  —— 离线策略模型（确定性规则规划器），无需网络与密钥，默认启用；
  2. openai   —— 任何 OpenAI Chat Completions 兼容服务，仅在配置
                 MINDTRACE_LLM_BASE / MINDTRACE_LLM_KEY / MINDTRACE_LLM_MODEL 后启用。

说明（对应报告 2.4/3.5 的诚实性要求）：
  * 离线通道不做自然语言“推理”，只输出结构化计划；
  * 在线通道失败时显式降级并记录原因，不伪装成“模型已执行”；
  * 密钥只从环境变量读取，绝不写入仓库或日志。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

SYSTEM_PROMPT = (
    "你是初中数学错因诊断智能体。你只能根据工具返回的结构化结果下结论，"
    "不得臆造学生步骤或工具输出。若证据不足，输出 needs_review=true。"
    "请严格输出 JSON：{\"steps\": [...], \"focus\": \"...\"}。"
)


class ModelUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _plan_template(problem: dict, mode: str) -> dict:
    common = {
        "provider": "offline-policy",
        "model": "rule-planner-v1",
        "steps": ["extract_claims", "solve_quadratic", "verify_steps", "kb_search"],
        "focus": f"{problem['title']} 的过程证据与最终根一致性",
    }
    if mode == "answer_only":
        common["steps"] = ["extract_claims", "solve_quadratic", "verify_steps"]
        common["focus"] = "仅核对最终根"
    return common


def _call_openai(problem: dict, steps_text: str) -> dict:
    base = os.environ.get("MINDTRACE_LLM_BASE", "").strip()
    key = os.environ.get("MINDTRACE_LLM_KEY", "").strip()
    model = os.environ.get("MINDTRACE_LLM_MODEL", "gpt-4o-mini")
    if not base or not key:
        raise ModelUnavailable("未配置 MINDTRACE_LLM_BASE / MINDTRACE_LLM_KEY")

    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"problem": problem["title"], "steps": steps_text}, ensure_ascii=False)},
        ],
    }
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = json.loads(body["choices"][0]["message"]["content"])
    except (urllib.error.URLError, KeyError, json.JSONDecodeError, TimeoutError) as exc:
        raise ModelUnavailable(f"在线模型调用失败：{type(exc).__name__}") from exc

    return {
        "provider": "openai-compatible",
        "model": model,
        "steps": content.get("steps") or _plan_template(problem, "full")["steps"],
        "focus": content.get("focus", ""),
    }


def plan(problem: dict, steps_text: str, mode: str = "full") -> dict:
    """返回结构化计划；在线通道不可用时降级为离线策略并标注原因。"""
    if os.environ.get("MINDTRACE_LLM_BASE"):
        try:
            result = _call_openai(problem, steps_text)
            result["fallback"] = None
            return result
        except ModelUnavailable as exc:
            result = _plan_template(problem, mode)
            result["fallback"] = exc.reason
            return result
    result = _plan_template(problem, mode)
    result["fallback"] = None
    return result
