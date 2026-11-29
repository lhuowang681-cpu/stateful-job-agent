# Evaluator完整性有界重试（2026-11-29）

目标：只为已完成在线评分的漏项重新生成完整Evaluation，不拼接、不放宽评分与引用合同。基线main/8212d80；AGENTS.md及INDEX.md已有无关修改、其他未跟踪交付/学习资料，均保留，不混入提交。仓库当前没有配置Remote。

最小计划：检查原图/仓储/检索子类和R1测试；在PendingAnswer记录尝试与结构反馈；保留原调用派发/Checkpoint/Interviewer/route；更新预算和合成回归；核对Diff后仅提交相关文件。验收命令为pytest本报告对应新增测试和既有面试、执行状态、R1/F3回归；不调用真实模型。初次默认临时目录不可写，改用工作区outputs内独立basetemp；结果在收尾补录。

实现：interview_collaboration.py::InterviewEngine.execute/evaluator在原问题/回答/rubric上最多3次整份评分，先拒绝重复/未知ID、伪造quote和明确分区矛盾，再判断漏项。仅缺必需ID或缺point_assessment进入重试，反馈只含原因、缺失/必需ID和固定纠错指令，不带上一轮判断。合格后仍经原确定性/来源守卫，再交Interviewer，最后route一次提交Turn/revision。失败候选仅留hash与脱敏事件，pending.evaluation保持空。

恢复：尝试次数随PendingAnswer写入原Checkpoint，派发前仍持久保存model_inflight。完成的漏项结果先保存次数/反馈再重试；若在这个保存前异常退出，旧持久状态仍inflight，拒绝重放。若在保存后退出，只能消费剩余尝试；耗尽时不再调用。每次评分前后核对问题、rubric、回答与身份，仓储原owner/版本/租约token校验不变。没有新增人工恢复系统。

预算：EVALUATOR_MAX_ATTEMPTS=3；在线Evaluator总额max_turns×3，Interviewer仍max_turns，总Provider不超过max_turns×4。所有正常返回的尝试按原路径累计Token，未知Token保持未知；时间/输入/输出预算不放宽，Harness无传输重试和Schema修复。local_demo保留每角色max_turns。旧Pending字段有默认值；旧执行limits在sync时更新但不重置usage。最多6轮的事件数量仍小于原128上限。

备选：拼接分次评分会引入矛盾；宽泛异常重试会重放未知副作用。两者均未采用。Schema/JSON错误、权限、配置、上下文/时间预算及未知网络结果不在重试白名单。前端/API/仓储不需要修改：成功透明推进，耗尽沿用原failed和重新开始入口。

局限：合成Provider只验证控制流/合同，不证明真实模型质量提高。历史学习包/交付ZIP是冻结快照，此次不改写或覆盖它们。

学习顺序：PendingAnswer→evaluator校验/循环→_invoke预算与派发→sync_interview→测试。追问：为什么不拼接？为什么未知不重试？恢复如何避免次数重置？3次预算怎样与6轮共存？为什么修复成功仍不证明评分语义正确？

## 最终验证

2026-11-29最终命令：`.venv-review/Scripts/python.exe -m pytest -q tests/test_interview_evaluator_retry.py tests/test_review_r1_evaluation_integrity.py tests/test_workbench_interview.py tests/test_v3_execution_state.py tests/test_rag_f3_project_boundary.py tests/test_v3_interview_tools.py tests/test_v3_learning_project_source.py tests/test_v3_learning.py tests/test_v3_unified_trace.py --basetemp=outputs/retry-20261129-final --tb=short --junitxml=outputs/evaluator-retry-20261129-final.xml`。

结果151通过、2条件跳过，54.77秒；新增文件20个参数化案例均通过。覆盖1/2/3次成功、3次耗尽、分区遗漏、无提前Interviewer/Turn/revision、逐轮Token/24次总上限、第二次未知派发、两种完成次数后退出及派发后退出、旧Pending默认、角色独立上限与题目/模型配置变化停止。R1、来源守卫、local_demo、旧记录、检索、学习和Trace回归均通过。

运行条件：沙箱默认临时目录不可写，本机socketpair被阻塞；最终使用工作区独立basetemp，在沙箱外运行本机合成Provider测试。早期4个测试失败来自新Fixture同时带有错误quote，修正Fixture以单独测试漏项后通过，未放松引用校验。另有一次命令包含不存在的旧测试路径，未执行；最终仅列真实文件。未跑全仓、前端构建、真实模型、付费API、PG/Redis服务。两个条件跳过：torch未安装的离线Token预算用例、未提供真实PostgreSQL DSN的项目来源删除用例。

当前分支main，`git remote -v`为空，因此只创建本地提交，未配置猜测的远端、未尝试强推。提交包括代码/测试及本报告、架构/决策/索引增量；INDEX仅暂存本次新增段，已有无关修改仍留工作区，AGENTS及其他未跟踪资料不纳入。

## GitHub上传副本补查

开发目录没有Remote；后续在电脑的独立上传副本找到origin=https://github.com/lhuowang681-cpu/stateful-job-agent.git。以同步后的main/81963e7为基础仅应用本修复，保留现有发布历史与索引文档。业务代码和三份测试与本地52a679c逐字节一致；不把两套历史强行合并，不强推。
