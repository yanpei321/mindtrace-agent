"""MindTrace-Agent 测试用例 T01–T04。

运行：python tests/run_tests.py（推荐，会同时生成 evidence/test_report.*）
或   python -m unittest tests.test_agent -v
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import run_task  # noqa: E402
from agent import store  # noqa: E402
from agent.tools import load_problems  # noqa: E402

RECORDS: list = []


def record(test_id, cond, expected, actual, passed, evidence, extra=None):
    RECORDS.append(
        {
            "id": test_id,
            "input": cond,
            "expected": expected,
            "actual": actual,
            "passed": bool(passed),
            "evidence": evidence,
            "extra": extra or {},
        }
    )


class TestMindTrace(unittest.TestCase):
    def setUp(self):
        os.environ.pop("MINDTRACE_FAIL_TOOL", None)
        os.environ.pop("MINDTRACE_LLM_BASE", None)
        self.problems = load_problems()

    # ------------------------------------------------------------------
    def test_t01_normal_case(self):
        """T01 正常输入：正确作答应得到 ANSWER_CORRECT，四类工具全部成功。"""
        p = self.problems["P1"]
        result = run_task(
            {"student": "匿名学生A", "problem_id": "P1", "steps": p["student_steps"]}, strict=True
        )
        tools_ok = all(t["ok"] for t in result["tool_calls"])
        passed = (
            result["status"] == "COMPLETED"
            and result["diagnosis"]["code"] == "ANSWER_CORRECT"
            and tools_ok
            and len(result["citations"]) >= 1
        )
        record(
            "T01",
            "P1 正确作答（Δ=1，根 3/2），严格核对",
            "COMPLETED + ANSWER_CORRECT + 工具全成功 + 命中知识条目",
            f"{result['status']} + {result['diagnosis']['code'] if result['diagnosis'] else 'None'} + "
            f"工具成功 {sum(t['ok'] for t in result['tool_calls'])}/{len(result['tool_calls'])} + "
            f"知识引用 {len(result['citations'])} 条",
            passed,
            f"data/runs/{result['task_id']}.jsonl",
            {"task_id": result["task_id"], "elapsed_ms": result["elapsed_ms"]},
        )
        self.assertTrue(passed, result)

    # ------------------------------------------------------------------
    def test_t02_tool_failure(self):
        """T02 工具不可用：必须显式失败、不产出诊断、不进入复核队列。"""
        p = self.problems["P2"]
        os.environ["MINDTRACE_FAIL_TOOL"] = "solve_quadratic"
        result = run_task(
            {"student": "匿名学生B", "problem_id": "P2", "steps": p["student_steps"]}, strict=True
        )
        os.environ.pop("MINDTRACE_FAIL_TOOL", None)

        reviews = store.list_reviews()
        no_review = all(r["task_id"] != result["task_id"] for r in reviews)
        passed = (
            result["status"] == "FAILED"
            and result["error"]["code"] == "TOOL_UNAVAILABLE"
            and result["diagnosis"] is None
            and no_review
        )
        record(
            "T02",
            "P2 作答 + 注入 solve_quadratic 不可用",
            "FAILED / TOOL_UNAVAILABLE / diagnosis=None / 复核队列无该任务",
            f"{result['status']} / {result['error']['code']} / diagnosis={result['diagnosis']} / "
            f"入队={not no_review}",
            passed,
            f"data/runs/{result['task_id']}.jsonl",
            {"task_id": result["task_id"], "elapsed_ms": result["elapsed_ms"]},
        )
        self.assertTrue(passed, result)

    # ------------------------------------------------------------------
    def test_t03_boundary_input(self):
        """T03 边界：空步骤与非数学文本都应在校验阶段拦截，且不调用任何工具。"""
        empty = run_task({"student": "匿名学生C", "problem_id": "P1", "steps": "   "}, strict=True)
        junk = run_task({"student": "匿名学生C", "problem_id": "P1", "steps": "今天天气不错，我不想写作业。"}, strict=True)
        unknown = run_task({"student": "匿名学生C", "problem_id": "P99", "steps": "x^2=1"}, strict=True)

        passed = (
            empty["status"] == "INVALID_INPUT"
            and empty["error"]["code"] == "EMPTY_STEPS"
            and junk["error"]["code"] == "NOT_MATH_STEPS"
            and unknown["error"]["code"] == "UNKNOWN_PROBLEM"
            and not empty["tool_calls"]
            and not junk["tool_calls"]
            and all(r["status"] in ("INVALID_INPUT",) for r in [empty, junk, unknown])
        )
        record(
            "T03",
            "空步骤 / 非数学文本 / 不存在的题号",
            "EMPTY_STEPS、NOT_MATH_STEPS、UNKNOWN_PROBLEM，均不调用工具",
            f"{empty['error']['code']}、{junk['error']['code']}、{unknown['error']['code']}；"
            f"工具调用数 {len(empty['tool_calls']) + len(junk['tool_calls']) + len(unknown['tool_calls'])}",
            passed,
            "evidence/test_report.json",
        )
        self.assertTrue(passed, (empty, junk, unknown))

    # ------------------------------------------------------------------
    def test_t04_before_after(self):
        """T04 改进前后对比：仅核对答案 vs 过程交叉核对，在同一批样例上的诊断一致率。"""
        hits_before = hits_after = total = 0
        detail = []
        for pid, problem in self.problems.items():
            for strict, key in ((False, "before"), (True, "after")):
                result = run_task(
                    {"student": "匿名学生D", "problem_id": pid, "steps": problem["student_steps"]},
                    strict=strict,
                )
                code = result["diagnosis"]["code"] if result["diagnosis"] else result["status"]
                ok = code == problem["expected_label"]
                if key == "before":
                    hits_before += ok
                else:
                    hits_after += ok
                total += 1
            detail.append({"problem": pid, "expected": problem["expected_label"]})
        cases = total // 2

        regression = run_task(
            {"student": "匿名学生A", "problem_id": "P1", "steps": self.problems["P1"]["student_steps"]},
            strict=True,
        )
        no_regression = regression["status"] == "COMPLETED" and regression["diagnosis"]["code"] == "ANSWER_CORRECT"

        passed = hits_after == cases and hits_after > hits_before and no_regression
        record(
            "T04",
            f"{cases} 道题分别以“仅核对答案”与“过程交叉核对”运行",
            f"改进后命中 {cases}/{cases}，且优于改进前；T01 场景无回归",
            f"改进前命中 {hits_before}/{cases}，改进后命中 {hits_after}/{cases}；回归检查={'通过' if no_regression else '失败'}",
            passed,
            "evidence/test_report.json",
            {"before": hits_before, "after": hits_after, "cases": cases, "detail": detail},
        )
        self.assertTrue(passed, detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
