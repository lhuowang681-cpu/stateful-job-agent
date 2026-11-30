# Job Agent V3 · 长期求职与代码面试工作台

基于 **React、FastAPI、LangGraph** 的求职工作台，串联简历导入、事实核对、JD 分析、协作改写、版本化 PDF、岗位投递管理和代码面试练习。

系统以版本化事实、可追溯证据和受控 Agent 执行为主线：每次简历修改关联输入与版本，每次检索保留来源和引用，每个工具动作记录权限、预算和执行轨迹。

## 核心功能

| 功能 | 实现内容 |
| --- | --- |
| 简历工作区 | 导入 PDF / DOCX / 文本，抽取结构化草稿，编辑字段并核对原文 |
| JD 分析与匹配 | 拆解岗位要求，关联材料与证据，生成匹配结果和行动建议 |
| Writer / Reviewer 协作 | 通过独立 Schema 组织改写与反馈，校验数字、技术和责任范围，接受后生成新版本 |
| PDF 与版本管理 | 双模板中文 PDF、Noto 字体嵌入、版本哈希、历史下载和 PDF.js 预览 |
| 项目源码知识库 | ZIP / GitHub 导入，Python AST 与 JS / TS / TSX Tree-sitter 解析，构建符号与静态引用索引 |
| 公共知识与面试 | 岗位公共题、项目源码追问、已完成场次的薄弱项练习，结合只读工具检索和引用 |
| 后台任务 | SQLite 持久化索引任务、租约与心跳、故障恢复、fencing、同键去重和用户隔离 |
| 长期求职管理 | 关联岗位、简历版本、投递状态、面试记录和复盘 |

## 快速体验

使用 Python 3.12 与 Node ≥ 22.12。在 Windows 终端执行：

```powershell
git clone https://github.com/lhuowang681-cpu/stateful-job-agent.git
cd stateful-job-agent
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[workbench,dev]"
cd frontend
npm ci --ignore-scripts
npm run build
cd ..
.venv/Scripts/python scripts/demo_resume_workbench.py --port 8019 --persistent --seed
```

Linux 使用 `.venv/bin/python`。打开 `http://127.0.0.1:8019`，使用合成演示口令 `job-agent-synthetic-demo-only-2026`；第二用户口令为 `job-agent-second-demo-user-2026`。

上传[合成简历 PDF](docs/demo/assets/synthetic-resume-source.pdf)，或点击“填入合成示例”，即可体验简历核对、岗位分析、改写、PDF 导出和面试流程。演示数据保存在 `output/demo-v3`。

操作步骤见[启动与四演示](docs/demo/EXPANSION_RUNBOOK.md)和[部署说明](docs/demo/DEPLOYMENT.md)。

## 产品链路

```mermaid
flowchart LR
  React[React工作台] --> API[FastAPI owner/版本/API]
  API --> Facts[文档抽取/结构化草稿/原文核对]
  Facts --> Version[(SQLite不可变简历版本)]
  Version --> Match[JD直读/证据内核适配]
  Match --> Writer[Writer与Reviewer有界反馈]
  Writer --> Human[人工接受/版本单独确认]
  Human --> PDF[ReportLab/Noto/PDF.js]
  API --> Source[ZIP/GitHub安全导入]
  Source --> Task[持久后台索引/租约fencing]
  Task --> Code[AST/Tree-sitter/BM25/符号静态边]
  API --> Public[公共题库/技术整理]
  Code --> Interview[Interviewer与Evaluator]
  Public --> Interview
  Interview --> Tools[原Registry/Policy/Executor受控工具]
  Tools --> Code
  Interview --> Review[完成后复盘/薄弱项练习]
  API --> Jobs[岗位/投递/版本/面试关联]
```

![源码追问](docs/demo/artifacts/f4-project-followup.png)
![工具执行轨迹](docs/demo/artifacts/f4-tool-trace.png)

## Agent、检索与存储

- **Agent Runtime**：Tool Registry、Policy、Approval、Budget、Timeout、Checkpoint 与 Trajectory 共同管理执行过程。
- **源码检索**：使用 AST、符号、静态引用和 BM25 组织候选代码，保留 commit、快照、文件、行与原文引用。
- **Career Knowledge**：提供 Qwen Embedding、FAISS、BM25、RRF、MCP 查询和持久化索引，供长期求职工作流使用。
- **Evidence Mapping**：对检索候选逐项判断支持关系，生成带来源、hash、quote 和 offset 的结构化证据。
- **存储与异步执行**：React 工作台使用 SQLite 管理版本和任务；独立持久化服务提供 PostgreSQL、Outbox、Redis Streams、租约恢复和 fencing。
- **偏好与投递状态**：维护长期 UserState、岗位偏好和投递生命周期，生成岗位相关的面试准备材料。

## 验证与实验

| 实验 | 数据与结果 | 记录 |
| --- | --- | --- |
| S0—S8 相关回归 | 612 项通过、4 项条件跳过 | [阶段交付](docs/devlog/EXPAND-S8.md) |
| S0—S8 离线回归 | 583 项通过、33 项依赖跳过 | [阶段交付](docs/devlog/EXPAND-S8.md) |
| 本地检索与重放 | dev / test 各 630 次调用无错误；新目录、新进程恢复同一索引与引用排序，文档编码次数为 0 | [演示与验证](docs/demo/EXPANSION_RUNBOOK.md) |
| F0 代码检索 | 40 道冻结代码题；flat / code_aware 文件 Recall@5 均为 1.00，MRR 分别为 0.75 / 1.00，跨文件完整命中均为 20 / 20 | [评测结果](docs/evaluation/RESULTS.md) |
| Career 检索对照 | 20 条 query，其中 18 条有 gold evidence；Qwen Dense 的 Recall@5 为 1.0000、MRR 为 0.9167 | [评测与基线](docs/evaluation/BASELINES.md) |

### Career 检索方案对照

同一 Career corpus 上对比 Dense、BM25 和 RRF：

| Retriever | Recall@1 | Recall@3 | Recall@5 | MRR |
| --- | ---: | ---: | ---: | ---: |
| Qwen Dense | 0.8241 | 0.8889 | 1.0000 | 0.9167 |
| BM25 | 0.5463 | 0.6481 | 0.8889 | 0.6769 |
| Dense + BM25 RRF | 0.7130 | 0.8889 | 1.0000 | 0.8583 |

基于该组结果，Career 工作流选择 Dense 作为默认检索方案，保留 BM25 和 RRF 的实现与实验记录。

### 结构化生成与证据校验

在 8 个 synthetic JD 场景和脱敏项目材料上，使用 Qwen2.5-7B-Instruct 与 Qwen3-Embedding-0.6B 验证长期求职工作流：

| 检查项 | 结果 |
| --- | ---: |
| Requirement Analysis | 8 / 8 |
| Evidence Schema | 10 / 10 |
| Positive Source Correctness | 6 / 6 |
| Gap Detection | 3 / 3 |
| Provenance Validity | 6 / 6 |
| Preference Correctness | 8 / 8 |

实验记录见[评测说明](docs/evaluation.md)、[基线](docs/evaluation/BASELINES.md)与[阶段日志](docs/devlog/INDEX.md)。

## 源码导航

| 位置 | 内容 |
| --- | --- |
| `frontend/` | React 工作台、简历编辑、源码项目与面试界面 |
| `src/job_agent/resume_workspace/` | 简历导入、事实核对、版本、PDF 与工作台 API |
| `src/job_agent/agent_runtime/` | 工具注册、策略、执行预算、Checkpoint 与轨迹 |
| `src/job_agent/knowledge/` | Dense / BM25 / RRF、FAISS、知识导入和 MCP 服务 |
| `src/job_agent/evidence/` | 岗位要求、来源快照与证据映射 |
| `src/job_agent/memory/` | 长期状态与偏好 |
| `src/job_agent/domain_agents/` | 投递记录与生命周期 |
| `src/job_agent/interview/` | 岗位面试准备与反馈 |
| `tests/fixtures/` | 合成样本、冻结数据和演示结果 |

当前实现见[CURRENT_SPEC](docs/tech-specs/CURRENT_SPEC.md)，架构见[architecture.md](docs/architecture.md)。学习可从[端到端调用链](docs/learning/01_END_TO_END.md)、[多 Agent 协作](docs/learning/02_MULTI_AGENT.md)、[项目源码 RAG](docs/learning/04_CODE_AWARE_RAG.md)和[面试问答](docs/learning/INTERVIEW_QA.md)开始。

相关项目：[Agent Eval · 轨迹评测与故障归因](https://github.com/lhuowang681-cpu/agent-eval-project)。
