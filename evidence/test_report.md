# MindTrace-Agent 测试记录

- 生成时间：2026-11-27 19:21:08
- 运行环境：Python 3.12.7 / Windows-11-10.0.26300-SP0
- 用例结果：4/4 通过（unittest 全部通过）
- 诊断准确率：100%（6 个样例）
- 工具执行成功率：100%（共 18 次调用）
- 平均处理时间：52.5 ms

| 测试编号 | 输入/条件 | 期望结果 | 实际结果 | 结论 | 证据 |
| --- | --- | --- | --- | --- | --- |
| T01 | P1 正确作答（Δ=1，根 3/2），严格核对 | COMPLETED + ANSWER_CORRECT + 工具全成功 + 命中知识条目 | COMPLETED + ANSWER_CORRECT + 工具成功 3/3 + 知识引用 2 条 | 通过 | data/runs/20261127-192107-d38b48.jsonl |
| T02 | P2 作答 + 注入 solve_quadratic 不可用 | FAILED / TOOL_UNAVAILABLE / diagnosis=None / 复核队列无该任务 | FAILED / TOOL_UNAVAILABLE / diagnosis=None / 入队=False | 通过 | data/runs/20261127-192107-32b0d5.jsonl |
| T03 | 空步骤 / 非数学文本 / 不存在的题号 | EMPTY_STEPS、NOT_MATH_STEPS、UNKNOWN_PROBLEM，均不调用工具 | EMPTY_STEPS、NOT_MATH_STEPS、UNKNOWN_PROBLEM；工具调用数 0 | 通过 | evidence/test_report.json |
| T04 | 6 道题分别以“仅核对答案”与“过程交叉核对”运行 | 改进后命中 6/6，且优于改进前；T01 场景无回归 | 改进前命中 3/6，改进后命中 6/6；回归检查=通过 | 通过 | evidence/test_report.json |
