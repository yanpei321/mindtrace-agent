"""测试入口：执行 T01–T04，并生成 evidence/test_report.json / .md。

用法：python tests/run_tests.py
"""

from __future__ import annotations

import json
import os
import platform
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVID = ROOT / "evidence"
os.environ.setdefault("MINDTRACE_DATA_DIR", str(EVID / "data"))
sys.path.insert(0, str(ROOT))

import tests.test_agent as test_agent  # noqa: E402
from agent import run_task  # noqa: E402
from agent.tools import load_problems  # noqa: E402


def collect_metrics() -> dict:
    problems = load_problems()
    total_ms, hits, tool_total, tool_ok = 0, 0, 0, 0
    for pid, problem in problems.items():
        result = run_task(
            {"student": "匿名学生M", "problem_id": pid, "steps": problem["student_steps"]}, strict=True
        )
        total_ms += result["elapsed_ms"]
        code = result["diagnosis"]["code"] if result["diagnosis"] else result["status"]
        hits += code == problem["expected_label"]
        for call in result["tool_calls"]:
            tool_total += 1
            tool_ok += call["ok"]
    count = len(problems)
    return {
        "cases": count,
        "diagnosis_accuracy": round(hits / count, 4),
        "tool_success_rate": round(tool_ok / max(tool_total, 1), 4),
        "avg_elapsed_ms": round(total_ms / count, 1),
        "tool_calls": tool_total,
    }


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    suite = unittest.TestLoader().loadTestsFromModule(test_agent)
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stdout)
    outcome = runner.run(suite)

    metrics = collect_metrics()
    records = test_agent.RECORDS
    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "strict_default": os.environ.get("MINDTRACE_STRICT", "1") != "0",
        "summary": {
            "total": len(records),
            "passed": sum(1 for r in records if r["passed"]),
            "unittest_ok": outcome.wasSuccessful(),
        },
        "metrics": metrics,
        "records": records,
    }
    (EVID / "test_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# MindTrace-Agent 测试记录",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 运行环境：Python {report['python']} / {report['platform']}",
        f"- 用例结果：{report['summary']['passed']}/{report['summary']['total']} 通过"
        f"（unittest {'全部通过' if outcome.wasSuccessful() else '存在失败'}）",
        f"- 诊断准确率：{metrics['diagnosis_accuracy'] * 100:.0f}%（{metrics['cases']} 个样例）",
        f"- 工具执行成功率：{metrics['tool_success_rate'] * 100:.0f}%（共 {metrics['tool_calls']} 次调用）",
        f"- 平均处理时间：{metrics['avg_elapsed_ms']} ms",
        "",
        "| 测试编号 | 输入/条件 | 期望结果 | 实际结果 | 结论 | 证据 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in records:
        lines.append(
            f"| {r['id']} | {r['input']} | {r['expected']} | {r['actual']} | "
            f"{'通过' if r['passed'] else '失败'} | {r['evidence']} |"
        )
    (EVID / "test_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n==== 证据汇总 ====")
    for r in records:
        print(f"[{'PASS' if r['passed'] else 'FAIL'}] {r['id']} 期望: {r['expected']}")
        print(f"        实际: {r['actual']}")
    print(f"诊断准确率 {metrics['diagnosis_accuracy'] * 100:.0f}% | 工具成功率 {metrics['tool_success_rate'] * 100:.0f}%"
          f" | 平均耗时 {metrics['avg_elapsed_ms']} ms")
    print(f"报告已写入 {EVID / 'test_report.md'}")
    return 0 if outcome.wasSuccessful() and all(r["passed"] for r in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
