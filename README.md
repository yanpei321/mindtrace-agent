# MindTrace-Agent

面向初中数学"一元二次方程"的**错因诊断智能体**。核心主张：诊断结论必须由程序计算与可追溯证据支撑，模型只做解释与组织，教师保留最终复核权。

## 1. 能力边界

可做：
- 从学生分步作答中抽取可核查断言（判别式 Δ、最终根、无实根结论）；
- 用真实函数计算 Δ 与根，并与学生断言交叉核对；
- 按错因分类（判别式错误 / 公式符号错误 / 个别根错误）检索本地知识库并给出带来源的反馈；
- 过程与答案矛盾时自动进入教师复核队列，不直接下结论；
- 全流程按 task_id 落盘事件日志与工具调用记录。

不做：
- 不接入学生真实姓名、成绩等隐私数据；
- 不覆盖一元二次方程之外的知识点；
- 未配置模型服务时不进行任何"大模型推理"，仅使用离线规则规划器。

## 2. 目录结构

```
mindtrace-agent/
├── agent/
│   ├── tools.py     真实工具：extract_claims / solve_quadratic / verify_steps / kb_search
│   ├── model.py     模型适配层：离线策略规划器 + OpenAI 兼容通道（需配置环境变量）
│   ├── core.py      编排与状态机：校验→规划→工具→核对→诊断→复核
│   └── store.py     事件日志、复核队列持久化
├── data/
│   ├── problems.json  题目库（6 个样例）
│   ├── kb.json        知识库（人教版九年级上册第21章，6 条）
│   ├── runs/          每次任务的事件日志 JSONL
│   └── reviews/       教师复核单
├── web/index.html   单页演示界面
├── tests/
│   ├── test_agent.py  T01–T04 用例
│   └── run_tests.py   测试入口，生成 evidence/test_report.*
├── evidence/          测试与运行证据
└── server.py         标准库 HTTP 服务
```

## 3. 运行

依赖：Python 3.10+，仅标准库，无第三方包。

```powershell
cd mindtrace-agent
python server.py
# 浏览器打开 http://127.0.0.1:8765
```

测试：

```powershell
python tests/run_tests.py
```

## 4. 可选配置（全部通过环境变量，禁止写入代码）

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `MINDTRACE_STRICT` | `1` 严格核对过程，`0` 仅核对答案 | `1` |
| `MINDTRACE_LLM_BASE` | OpenAI Chat Completions 兼容服务地址 | 空（离线模式） |
| `MINDTRACE_LLM_KEY` | 对应密钥，仅从环境变量读取 | 空 |
| `MINDTRACE_LLM_MODEL` | 模型名 | `gpt-4o-mini` |
| `MINDTRACE_FAIL_TOOL` | 故障注入：指定工具名使其不可用 | 空 |
| `MINDTRACE_DATA_DIR` | 数据目录覆盖（测试隔离用） | `data/` |

在线通道不可用时会显式记录 `MODEL_FALLBACK` 事件并降级为离线策略，不会伪装成模型已执行。

## 5. 数据与隐私

- 学生字段仅接受匿名编号，服务端截断至 24 字符；
- 不采集真实姓名、学号、成绩；
- 截图与报告中不出现任何密钥、Token 或学校真实学生信息。
