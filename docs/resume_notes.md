# 项目介绍与简历表述

## 三条版

- 基于 React、FastAPI 与 LangGraph 实现长期求职工作台，串联简历解析与事实核对、JD 分析、协作改写、不可变版本、中文 PDF 和投递记录，保存原文来源与版本血缘。
- 实现公共技术题库与项目 Code-aware 检索，支持 ZIP / GitHub 固定版本导入、Python AST 与 JS / TS Tree-sitter 解析、符号与静态引用索引，将文件行号引用和只读检索工具接入面试流程。
- 设计 Writer / Reviewer 与 Interviewer / Evaluator 反馈流程，实现工具权限、调用预算、重复调用控制、SQLite 后台索引、租约心跳、fencing 和幂等恢复，并完成独立 Worker 故障恢复验证。

## 五条版

- 构建 React + FastAPI 求职工作台，实现 PDF / DOCX / 文本导入、结构化草稿、字段原文核对、人工编辑和不可变简历版本。
- 使用 LangGraph 与 Pydantic Schema 编排 Writer / Reviewer 局部改写，通过数字、技术和职责校验组织修订，用户接受后生成新版本。
- 建立公共知识与项目源码两类检索入口，使用 Python AST、Tree-sitter、BM25、符号与静态引用完成源码索引，保留 commit、快照、hash 和原文引用。
- 将受权限与预算管理的只读工具接入面试反馈，支持岗位公共题、项目源码追问与薄弱项练习，关联问题、回答、检索轨迹和复盘。
- 实现 SQLite 持久化索引任务、请求幂等、租约恢复、事务 fencing 和用户隔离，通过独立 Worker 故障注入验证恢复过程。

## 60 秒介绍

我做了一个长期求职与代码面试工作台。用户可以导入简历、核对事实、分析岗位要求，经过 Writer 和 Reviewer 协作生成改写版本，再导出中文 PDF 并跟踪投递。面试模块结合公共知识和项目源码检索，支持代码追问、工具调用与复盘。工程上重点实现了不可变版本、来源引用、工具权限和预算，以及后台索引任务的幂等、租约和故障恢复。

## 核心代码

| 能力 | 代码入口 |
| --- | --- |
| 工作台与 API | `frontend/src/main.jsx`、`src/job_agent/resume_workspace/api.py` |
| 来源与版本 | `src/job_agent/resume_workspace/repository.py` |
| 岗位匹配与证据 | `matching.py`、`src/job_agent/evidence/` |
| 协作改写与 PDF | `rewrite.py`、`pdf_export.py` |
| 源码索引与导入 | `code_parser.py`、`code_rag.py`、`github_import.py` |
| 面试与检索工具 | `retrieval_interview.py`、`interview_tools.py`、`interview_collaboration.py` |
| 后台任务与岗位状态 | `tasks.py`、`long_term.py` |

表内短文件名均位于 `src/job_agent/resume_workspace/`。实现与调用链见[源码指南](INTERVIEW_SOURCE_GUIDE.md)，实验数据见[评测结果](evaluation/RESULTS.md)，演示步骤见[运行手册](demo/EXPANSION_RUNBOOK.md)。
