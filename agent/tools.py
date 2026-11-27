"""真实工具层：所有结论必须来自这里返回的结构化结果，而不是模型文字。

工具清单
  extract_claims    —— 从学生步骤中抽取“判别式取值/最终根”等可核查证据
  solve_quadratic   —— 用程序真实求解 ax^2+bx+c=0
  verify_steps      —— 交叉核对证据与工具计算结果
  kb_search         —— 在本地知识库中检索并返回可追溯来源

所有工具均为纯函数，便于单元测试；失败通过 ToolError 抛出，由编排层捕获。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB_PATH = ROOT / "data" / "kb.json"
PROBLEMS_PATH = ROOT / "data" / "problems.json"


class ToolError(Exception):
    """工具执行失败：带稳定错误码，便于日志与测试断言。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------------------
# 数据读取
# --------------------------------------------------------------------------
def load_problems() -> dict:
    try:
        data = json.loads(PROBLEMS_PATH.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ToolError("DATA_MISSING", f"题目库文件缺失：{PROBLEMS_PATH.name}") from exc
    except json.JSONDecodeError as exc:
        raise ToolError("DATA_CORRUPT", f"题目库 JSON 解析失败：{exc.msg}") from exc
    return {item["id"]: item for item in data.get("problems", [])}


def load_kb() -> list:
    try:
        data = json.loads(KB_PATH.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ToolError("KB_MISSING", f"知识库文件缺失：{KB_PATH.name}") from exc
    except json.JSONDecodeError as exc:
        raise ToolError("KB_CORRUPT", f"知识库 JSON 解析失败：{exc.msg}") from exc
    return data.get("entries", [])


# --------------------------------------------------------------------------
# 工具 1：证据抽取
# --------------------------------------------------------------------------
NUM = r"(-?\d+(?:\.\d+)?)"


def _to_number(text: str):
    value = float(text)
    return int(value) if abs(value - round(value)) < 1e-9 else value


def extract_claims(steps: str) -> dict:
    """抽取学生步骤里的可核查断言。抽不到就返回 None，绝不猜测。"""
    if not isinstance(steps, str) or not steps.strip():
        raise ToolError("EMPTY_STEPS", "学生步骤为空，无法抽取证据")

    lines = [ln.strip() for ln in steps.replace("；", "\n").split("\n") if ln.strip()]

    claimed_delta = None
    for ln in lines:
        if "Δ" in ln or "判别式" in ln:
            nums = re.findall(NUM, ln.split("=")[-1])
            if nums:
                claimed_delta = _to_number(nums[-1])
            break

    claimed_roots = []
    for ln in lines:
        for num in re.findall(r"x\s*[₁₂12]?\s*=\s*" + NUM, ln):
            value = _to_number(num)
            if value not in claimed_roots:
                claimed_roots.append(value)
    claimed_roots = claimed_roots[:2]

    says_no_real_root = bool(re.search(r"(没有|无)\s*(实数)?\s*根", steps))

    return {
        "claimed_delta": claimed_delta,
        "claimed_roots": claimed_roots,
        "says_no_real_root": says_no_real_root,
        "line_count": len(lines),
    }


# --------------------------------------------------------------------------
# 工具 2：程序真实求解
# --------------------------------------------------------------------------
def solve_quadratic(a: float, b: float, c: float) -> dict:
    try:
        a, b, c = float(a), float(b), float(c)
    except (TypeError, ValueError) as exc:
        raise ToolError("BAD_ARGUMENT", f"系数必须为数值：{exc}") from exc
    if a == 0:
        raise ToolError("NOT_QUADRATIC", "二次项系数 a=0，不是一元二次方程")

    delta = b * b - 4 * a * c
    result = {"a": a, "b": b, "c": c, "delta": delta, "has_real_root": delta >= 0, "roots": []}
    if delta > 0:
        sqrt_delta = math.sqrt(delta)
        result["roots"] = sorted([(-b - sqrt_delta) / (2 * a), (-b + sqrt_delta) / (2 * a)])
    elif delta == 0:
        result["roots"] = [-b / (2 * a)]
    return result


# --------------------------------------------------------------------------
# 工具 3：交叉核对
# --------------------------------------------------------------------------
def _same_set(left, right, tol=1e-6) -> bool:
    if len(left) != len(right):
        return False
    return all(abs(x - y) <= tol for x, y in zip(sorted(left), sorted(right)))


def verify_steps(problem: dict, claims: dict, solution: dict, strict: bool = True) -> dict:
    """把学生断言与工具计算逐项比对。

    strict=False（基线模式）只核对最终根，模拟“只看答案”的旧做法；
    strict=True 额外核对判别式与结论一致性。
    """
    checks = []

    if claims["claimed_delta"] is not None:
        delta_ok = abs(claims["claimed_delta"] - solution["delta"]) < 1e-6
        checks.append(
            {
                "item": "discriminant",
                "claimed": claims["claimed_delta"],
                "computed": solution["delta"],
                "ok": delta_ok,
                "enforced": strict,
            }
        )

    if solution["has_real_root"]:
        roots_ok = _same_set(claims["claimed_roots"], solution["roots"])
        checks.append(
            {
                "item": "roots",
                "claimed": claims["claimed_roots"],
                "computed": solution["roots"],
                "ok": roots_ok,
                "enforced": True,
            }
        )
    else:
        no_root_ok = claims["says_no_real_root"] and not claims["claimed_roots"]
        checks.append(
            {
                "item": "no_real_root",
                "claimed": claims["says_no_real_root"],
                "computed": True,
                "ok": no_root_ok,
                "enforced": True,
            }
        )

    enforced = [c for c in checks if c["enforced"]]
    failed = [c for c in enforced if not c["ok"]]
    return {
        "checks": checks,
        "failed_items": [c["item"] for c in failed],
        "passed": len(failed) == 0,
        "ignored_items": [c["item"] for c in checks if not c["enforced"]],
    }


# --------------------------------------------------------------------------
# 工具 4：知识检索（字 bigram 重叠 + 关键词命中，纯本地可追溯）
# --------------------------------------------------------------------------
def _bigrams(text: str) -> set:
    text = re.sub(r"\s+", "", text)
    return {text[i : i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}


def kb_search(query: str, top_k: int = 2) -> list:
    entries = load_kb()
    if not entries:
        raise ToolError("KB_EMPTY", "知识库为空，无法检索")
    q_grams = _bigrams(query)
    scored = []
    for entry in entries:
        hit_keywords = [kw for kw in entry["keywords"] if kw in query]
        haystack = entry["topic"] + entry["content"] + " ".join(entry["keywords"])
        overlap = len(q_grams & _bigrams(haystack)) / max(len(q_grams), 1)
        score = round(overlap + 0.15 * len(hit_keywords), 4)
        scored.append((score, hit_keywords, entry))
    scored.sort(key=lambda x: (-x[0], x[2]["id"]))
    results = []
    for score, hits, entry in scored[:top_k]:
        if score <= 0:
            continue
        results.append(
            {
                "id": entry["id"],
                "topic": entry["topic"],
                "content": entry["content"],
                "source": entry["source"],
                "score": score,
                "matched_keywords": hits,
            }
        )
    if not results:
        raise ToolError("KB_NO_MATCH", f"知识库中未检索到与“{query}”相关条目")
    return results


# --------------------------------------------------------------------------
# 工具注册表：给模型/策略看的结构化 Schema + 真实分派
# --------------------------------------------------------------------------
TOOL_SCHEMA = [
    {
        "name": "extract_claims",
        "description": "从学生解题步骤中抽取判别式取值、最终根等可核查证据",
        "parameters": {"type": "object", "properties": {"steps": {"type": "string"}}, "required": ["steps"]},
    },
    {
        "name": "solve_quadratic",
        "description": "计算 ax^2+bx+c=0 的判别式与实数根",
        "parameters": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}, "c": {"type": "number"}},
            "required": ["a", "b", "c"],
        },
    },
    {
        "name": "verify_steps",
        "description": "交叉核对学生的断言与工具计算结果",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "kb_search",
        "description": "检索本地知识库并返回带来源的知识条目",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
]

_REGISTRY = {
    "extract_claims": extract_claims,
    "solve_quadratic": solve_quadratic,
    "kb_search": kb_search,
}


def dispatch(name: str, **kwargs):
    """函数调用分派入口：未知工具或参数错误都显式报错，不做静默兜底。"""
    func = _REGISTRY.get(name)
    if func is None:
        raise ToolError("UNKNOWN_TOOL", f"未注册的工具：{name}")
    try:
        return func(**kwargs)
    except ToolError:
        raise
    except TypeError as exc:
        raise ToolError("BAD_ARGUMENT", f"工具 {name} 参数不匹配：{exc}") from exc
