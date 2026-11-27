"""MindTrace-Agent 编排层：输入校验 → 规划 → 工具调用 → 核对 → 诊断 → 复核。

状态机（有限步骤，避免自由循环）：
  RECEIVED → VALIDATED → PLANNED → TOOL_RUNNING → VERIFIED → DIAGNOSED
           ↘ INVALID_INPUT / FAILED（工具或数据异常，直接终止，不产出诊断）

关键约束：
  * 诊断结论只能由 verify_steps 的结构化结果推导，模型文本不参与判定；
  * strict 模式下“过程与答案矛盾”一律转教师复核；
  * 任何工具异常都不允许生成“看似正常”的诊断，状态标记为 FAILED。
"""

from __future__ import annotations

import os
import time

from . import model, store
from .tools import ToolError, extract_claims, kb_search, load_problems, solve_quadratic, verify_steps

DIAGNOSIS_LIBRARY = {
    "ANSWER_CORRECT": {
        "label": "作答正确，过程完整",
        "cause": "判别式、求根公式与最终根均与程序计算一致。",
        "hint": "可以尝试用因式分解法再解一次，检验两种方法的结果是否一致。",
        "practice": ["第21章 21.2 复习题第3题（用两种方法解同一方程）"],
        "kb_query": "求根公式 判别式 验算",
        "confidence": 0.95,
    },
    "DISCRIMINANT_ERROR": {
        "label": "判别式计算错误",
        "cause": "学生写出的判别式取值与本工具计算结果不一致，说明 b²-4ac 的代算过程出错。",
        "hint": "把 b 的符号连同平方一起写出来，再逐项计算 4ac，最后相减；不要跳步心算。",
        "practice": ["只计算下列方程的 Δ：x²+3x-10=0", "2x²-5x+2=0", "x²-6x+9=0"],
        "kb_query": "判别式 b^2-4ac 实数根",
        "confidence": 0.9,
    },
    "SIGN_OR_FORMULA_ERROR": {
        "label": "求根公式符号/分母误用",
        "cause": "判别式正确，但代入求根公式后得到的两个根与正确值无任何交集，典型原因是 -b 未整体变号或分母误写成 a。",
        "hint": "先写清 x=(-b±√Δ)/(2a)，把 -b、√Δ、2a 三块分别算好再代入。",
        "practice": ["用求根公式解 2x²-3x-2=0，要求写出 -b、√Δ、2a 三块"],
        "kb_query": "求根公式 -b 2a 符号",
        "confidence": 0.85,
    },
    "ROOT_SET_MISMATCH": {
        "label": "个别根计算错误",
        "cause": "判别式正确且有一个根与程序计算一致，另一个根不符，属于单点计算或抄写错误。",
        "hint": "用两根之和 -b/a、两根之积 c/a 回代检验两个根是否成对满足。",
        "practice": ["已知一根，用 x1+x2=-b/a 求另一根并验算"],
        "kb_query": "根与系数的关系 检验",
        "confidence": 0.9,
    },
    "ANSWER_WRONG": {
        "label": "答案错误（未细分错因）",
        "cause": "仅比对了最终根，未定位到具体错误步骤。",
        "hint": "请补全判别式与代入公式的中间步骤，便于定位错因。",
        "practice": [],
        "kb_query": "一元二次方程 求根公式",
        "confidence": 0.5,
    },
    "EVIDENCE_INSUFFICIENT": {
        "label": "过程证据不足，暂不下结论",
        "cause": "学生步骤中缺少可核查的判别式或最终根，工具无法完成交叉核对。",
        "hint": "请按“判别式 → 求根公式 → 两个根”的顺序补全步骤。",
        "practice": [],
        "kb_query": "求根公式 判别式",
        "confidence": 0.2,
    },
}


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _safe_student(value: str) -> str:
    text = (value or "").strip()
    return text[:24] if text else "匿名学生"


def run_task(payload: dict, strict: bool | None = None) -> dict:
    started = time.time()
    task_id = store.new_task_id()
    trace = []

    def log(stage: str, message: str, detail: dict | None = None) -> None:
        entry = {"stage": stage, "time": _now(), "message": message}
        if detail:
            entry["detail"] = detail
        trace.append(entry)
        store.append_event(task_id, {"stage": stage, "message": message, "detail": detail or {}})

    if strict is None:
        strict = os.environ.get("MINDTRACE_STRICT", "1") != "0"
    mode = "full" if strict else "answer_only"

    result = {
        "task_id": task_id,
        "status": "RECEIVED",
        "strict": strict,
        "mode": mode,
        "student": _safe_student(payload.get("student", "")),
        "problem_id": payload.get("problem_id", ""),
        "trace": trace,
        "tool_calls": [],
        "diagnosis": None,
        "citations": [],
        "feedback": None,
        "review": {"required": False, "review_id": None},
        "error": None,
    }

    # ---------------- 1. 输入校验 ----------------
    log("RECEIVED", f"收到任务，模式={'严格核对' if strict else '仅核对答案'}")
    steps_text = payload.get("steps", "")
    try:
        problems = load_problems()
        problem = problems.get(result["problem_id"])
        if problem is None:
            raise ToolError("UNKNOWN_PROBLEM", f"题目编号 {result['problem_id']} 不在题库中")
        if not isinstance(steps_text, str) or len(steps_text.strip()) < 5:
            raise ToolError("EMPTY_STEPS", "解题步骤为空或过短（至少 5 个字符）")
        if "x" not in steps_text.lower():
            raise ToolError("NOT_MATH_STEPS", "步骤中未出现未知数 x，疑似非本题作答")
        if len(steps_text) > 2000:
            raise ToolError("STEPS_TOO_LONG", "步骤超过 2000 字符，请精简后提交")
    except ToolError as exc:
        result["status"] = "INVALID_INPUT"
        result["error"] = {"code": exc.code, "message": exc.message}
        log("INVALID_INPUT", f"输入校验未通过：{exc.message}")
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result

    result["problem"] = {"id": problem["id"], "title": problem["title"]}
    result["status"] = "VALIDATED"
    log("VALIDATED", f"校验通过：{problem['title']}", {"chars": len(steps_text)})

    # ---------------- 2. 规划 ----------------
    plan = model.plan(problem, steps_text, mode=mode)
    result["model"] = {"provider": plan["provider"], "model": plan["model"], "fallback": plan["fallback"]}
    result["plan"] = plan
    result["status"] = "PLANNED"
    log("PLANNED", f"生成执行计划：{' → '.join(plan['steps'])}", {"provider": plan["provider"]})
    if plan["fallback"]:
        log("MODEL_FALLBACK", f"在线模型不可用，已降级：{plan['fallback']}")

    def call_tool(name: str, args: dict):
        if os.environ.get("MINDTRACE_FAIL_TOOL") == name:
            raise ToolError("TOOL_UNAVAILABLE", f"工具 {name} 模拟不可用（故障注入）")
        t0 = time.time()
        try:
            if name == "extract_claims":
                out = extract_claims(**args)
            elif name == "solve_quadratic":
                out = solve_quadratic(**args)
            elif name == "kb_search":
                out = kb_search(**args)
            else:
                raise ToolError("UNKNOWN_TOOL", f"未注册的工具：{name}")
        except ToolError as exc:
            result["tool_calls"].append(
                {"name": name, "args": args, "ok": False, "error": {"code": exc.code, "message": exc.message}, "ms": int((time.time() - t0) * 1000)}
            )
            log("TOOL_FAILED", f"工具 {name} 失败：{exc.code}", {"message": exc.message})
            raise
        result["tool_calls"].append(
            {"name": name, "args": args, "ok": True, "output": out, "ms": int((time.time() - t0) * 1000)}
        )
        log("TOOL_CALLED", f"调用 {name} 成功", {"ms": result["tool_calls"][-1]["ms"]})
        return out

    # ---------------- 3. 工具链 ----------------
    try:
        claims = call_tool("extract_claims", {"steps": steps_text})
        solution = call_tool("solve_quadratic", {"a": problem["a"], "b": problem["b"], "c": problem["c"]})
    except ToolError as exc:
        result["status"] = "FAILED"
        result["error"] = {"code": exc.code, "message": exc.message}
        log("FAILED", f"流程终止：{exc.code}，不生成诊断结论")
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result

    result["status"] = "TOOL_RUNNING"
    result["evidence"] = claims
    result["solution"] = solution

    # ---------------- 4. 交叉核对 ----------------
    check = verify_steps(problem, claims, solution, strict=strict)
    result["checks"] = check
    log(
        "VERIFIED",
        "核对完成：通过" if check["passed"] else f"核对发现异常：{', '.join(check['failed_items'])}",
        {"failed": check["failed_items"], "ignored": check["ignored_items"]},
    )

    # ---------------- 5. 诊断 ----------------
    code, suspected_shortcut = "EVIDENCE_INSUFFICIENT", False
    if not strict:
        code = "ANSWER_CORRECT" if check["passed"] else "ANSWER_WRONG"
    else:
        failed = check["failed_items"]
        has_delta_claim = claims["claimed_delta"] is not None
        if "discriminant" in failed:
            code = "DISCRIMINANT_ERROR"
            suspected_shortcut = "roots" not in failed
        elif "roots" in failed:
            overlap = set(claims["claimed_roots"]) & set(solution["roots"])
            code = "ROOT_SET_MISMATCH" if overlap else "SIGN_OR_FORMULA_ERROR"
        elif "no_real_root" in failed:
            code = "EVIDENCE_INSUFFICIENT"
        elif not has_delta_claim and solution["has_real_root"]:
            code = "ANSWER_CORRECT"
        else:
            code = "ANSWER_CORRECT"

    meta = DIAGNOSIS_LIBRARY[code]
    needs_review = strict and (bool(check["failed_items"]) or (solution["has_real_root"] and claims["claimed_delta"] is None))
    result["diagnosis"] = {
        "code": code,
        "label": meta["label"],
        "cause": meta["cause"],
        "confidence": meta["confidence"],
        "needs_review": needs_review,
        "suspected_shortcut": suspected_shortcut,
    }
    result["status"] = "DIAGNOSED"
    log("DIAGNOSED", f"诊断结果：{meta['label']}", {"code": code, "needs_review": needs_review})

    # ---------------- 6. 知识检索（可追溯引用） ----------------
    if strict:
        try:
            hits = call_tool("kb_search", {"query": meta["kb_query"]})
            result["citations"] = hits
            log("CITED", f"命中 {len(hits)} 条知识条目：{hits[0]['id']}")
        except ToolError as exc:
            result["citations"] = []
            result["warnings"] = [f"知识检索失败（{exc.code}），反馈不含知识引用"]
            log("KB_WARNING", f"知识检索失败：{exc.code}，继续给出不含引用的反馈")

    result["feedback"] = {
        "summary": meta["label"],
        "hint": meta["hint"],
        "practice": meta["practice"],
        "citations": [c["id"] for c in result["citations"]],
    }

    # ---------------- 7. 教师复核闸门 ----------------
    if needs_review:
        review_item = {
            "task_id": task_id,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "student": result["student"],
            "problem_id": problem["id"],
            "problem_title": problem["title"],
            "diagnosis_code": code,
            "diagnosis_label": meta["label"],
            "claim_delta": claims["claimed_delta"],
            "computed_delta": solution["delta"],
            "claim_roots": claims["claimed_roots"],
            "computed_roots": solution["roots"],
            "reason": "过程与答案矛盾" if suspected_shortcut else ("证据不足" if code == "EVIDENCE_INSUFFICIENT" else "过程核对未通过"),
            "strict": strict,
        }
        review_id = store.save_review(review_item)
        result["review"] = {"required": True, "review_id": review_id}
        result["status"] = "REVIEW_PENDING"
        log("REVIEW_PENDING", f"已进入教师复核队列：{review_id}", {"reason": review_item["reason"]})
    else:
        log("COMPLETED", "无需复核，任务完成")

    if result["status"] == "DIAGNOSED":
        result["status"] = "COMPLETED"
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result
