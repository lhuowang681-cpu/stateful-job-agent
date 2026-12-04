# 证据约束生成与普通优化

起点0218234，回滚分支rollback/generation-20261204-0218234。基线命令：`python -m pytest -q tests/test_resume_matching.py tests/test_resume_collaboration.py tests/test_v3_execution_state.py tests/test_review_r1_evaluation_integrity.py tests/test_evidence_requirement_analyzer.py tests/test_evidence_mapping_v2.py tests/test_evidence_projections.py --basetemp=outputs/generation-20261204/baseline-tmp --junitxml=outputs/generation-20261204/baseline.xml --tb=short`。实际117通过/1跳过（31.74秒）。

计划：仅工作台启用单次LLM原子拆解，保留条件所属范围与有界AND/OR表达；复用既有原子聚合规则。统一上下文区分目标、允许事实、缺口/冲突、身份；C1可依法使用但独立真实性仍未验证。摘要仍为全句摘录，局部改写仍逐断言审核与人工接受。Gate只读原子判断，无新模型调用；原子partial不提级。普通模式不要求JD/匹配，岗位模式必须匹配当前身份且为在线语义结果。保留旧请求/Checkpoint兼容，不改旧Evidence投影策略。

## 完成的实际调用链

```mermaid
flowchart TD
  T[岗位优化：简历版本与JD] --> M{有效在线语义匹配？}
  M -->|无/过期/身份不符/仅关键词| B[重新匹配或选择普通优化]
  M -->|新匹配| A[LLM一次原子拆解，保留scope及AND/OR]
  A --> J[逐原子Judge，引用和来源等级校验]
  J --> P[Python汇总父级状态]
  P --> G[确定性GenerationContext]
  M -->|复用同身份快照| G
  N[普通优化，无需JD或新判断] --> S[合法C1原文事实，应用已知使用禁令]
  S --> G
  G --> W[Writer：完整原句摘要或单条局部改写]
  W --> R[独立Reviewer：当前候选与原文/允许事实/边界]
  R --> H[硬门与逐断言审计]
  H -->|有限修订| W
  H -->|通过| U[人工审批，候选hash绑定上下文hash]
  U --> V[重验来源/匹配/当前head，追加一个C1版本]
```

Gate没有Provider调用，不递归拆解，不让Writer重判原子支持。允许事实是上限，不要求全部写入。JD和缺口不进入个人事实证据。原有不相关内容不删除；摘要只追加已审摘录，局部改写只替换所选bullet。

## 文件及功能清单

| 文件 | 关键逻辑 |
| --- | --- |
| `evidence/contracts.py/requirements.py` | 兼容可选原子候选、scope、可靠拆解标志、OR-of-AND分支；Python分配ID并校验覆盖，仅工作台启用atomic=True |
| `evidence/mapping.py`、`resume_workspace/matching.py` | 逐原子判断与所属项目上下文；usage_policy与独立验证待确认分开；来源、覆盖、C1上限保留 |
| `evidence/aggregation.py` | semantic_status/aggregate_parents；复用原atomic实验aggregate_parent_status做AND，再计算OR；父级状态独立于C1/C2/C3 |
| `generation_context.py` | build_context/validate_context统一目标、合法事实及原文source、缺口、争议、用户/版本/JD/match身份与规范化hash |
| `match_contracts.py/match_repository.py` | 返回父级汇总、原子语义状态、材料补充提示与两类冲突 |
| `collaboration*.py` | Writer实际输入过滤；Reviewer只看当前提案正文；原路径、全句、重复、容量、预算、checkpoint和人工审批继续生效 |
| `rewrite.py/claim_audit.py` | 同一上下文用于所选bullet；Reviewer去除Writer理由；中文年限、企业级/独立核实声明硬门；接受前重验上下文、候选及版本 |
| `frontend/src/{CollaborationPanel,RewritePanel,MatchingPanel,main}.jsx`、matching.js | 普通/岗位双入口，普通默认无需JD；岗位必须复用有效语义匹配；缺口可跳过、争议与岗位未满足分开展示 |
| `tests/test_generation_context.py`、前端model.test.js | 30项新参数化功能/反例，新增冲突分类标签测试 |

未修改PG、Redis Streams、Code RAG、面试或独立实验的判分逻辑/冻结Gold。旧EvidenceProjectionService的C2/C3及supported-only策略不变，新工作台采用独立的业务使用策略。

## Partial、C1、缺口与冲突

- AND全部原子Supported才是父级Supported；OR任一原分支满足即可。结构错误拒绝，无法可靠拆解保留原条目，不进行下游二次提取。
- 父级Partial内Supported原子可通过；原子Partial不提级、不进入匹配事实。每个原子携带完整所属范围，不能把其他项目的三年当Agent三年。
- Supported是相对用户材料的语义覆盖；C1是自述可信等级。合法C1可用于优化，仍保留source_kind、C1、needs_confirmation、verification_pending、not_verified。独立验证待确认不等于业务禁用。
- 显式usage_policy=blocked/requires_confirmation会隔离事实。material_conflict表示材料间争议；requirement_unmet表示用户事实不满足岗位条件，不能因此改写或删除原文。
- Missing Source提供可跳过提示，不证明用户没有能力，不自动追问。没有可用匹配事实就不生成新事实，用户可选普通优化。
- 普通模式不运行匹配、不需要JD；但同版本已有在线结果中的材料争议和使用禁令仍适用。单纯岗位未满足、关键词预检查、Partial不会使普通模式删除原文。
- 补充/纠正经原编辑、来源校验、保存版本后重新匹配；确认版本不升级C1、不直接把旧判断改成Supported。

## 实际Writer输入与典型案例

实际函数对照：[evidence/generation-context-20261204.json](evidence/generation-context-20261204.json)。旧输入由0218234中的原OnlineRoles.materials构造，新输入由当前函数构造。都是合成来源与确定性Fake判断，不是真实模型质量评测；真实/付费模型调用0。

JD“三年以上企业级Agent开发经验”，个人Agent原型有原文，其他项目有其他领域三年经历：一次拆成Agent开发、三年以上Agent开发、Agent企业级应用，Fake固定第一项Supported，其余Missing Source，父级Partial。旧Writer收到4条原始bullet，新岗位Writer只收到1条Supported原子对应的合法完整原句，另两项仅为gaps。原文source、offset/hash及C1状态一起传递，其他领域三年事实未进入本次岗位允许集合，也没有从原简历删除。

五项AND/仅第2、4项Supported：测试断言父级Partial、两个原子的合法事实正常通过，另三项为缺口；没有修改Partial标签。原子自身Partial、拆解不可靠的Partial不会通过。OR测试保留原分支，不要求所有替代项同时满足。

普通优化：`optimization_mode=general`，不传JD，直接构造`semantic_support=not_assessed`的合法C1事实，进入同一Writer/Reviewer/审批。局部模式只暴露所选事实与所属条目上下文，避免跨项目拼接。

过期/错配：保存新版后旧match不能用于新版本，旧版本也不能新建岗位优化；错误用户、JD、引用拒绝。已有匹配或引文被篡改，即便重算数据库外层hash，审批仍会被来源/上下文/候选绑定门拒绝。可显式传match_id，未传时仅查找同用户/简历/版本/JD的已完成在线匹配，不新增模型调用；只有本地预检查时返回generation_semantic_match_required。

## 验证与复现

最终后端：**280通过、1跳过、5明确排除，43.01秒**，含30项新增实例；记录`outputs/generation-20261204/final-v3.xml`。前端**14/14与生产构建通过**。主功能套件前一轮243通过/1跳过（41.16秒）。

最后明确区分工作台原子分析、Judge、摘要与局部改写的Prompt/Skill版本，并将仓储改为显式同事务只读初始化选项后，针对这些调用链追加回归127通过/1跳过（23.10秒，final-identities.xml）。旧路径版本标记保留。全部检查为Fake/本地临时库，没有真实模型调用。

额外完整补跑历史核心40项时35通过、5失败：五项依赖缺失的`eval/real_career_evidence_v2/regression.json`或派生资料，git cat-file证实0218234起点也不包含此文件。未复制可能含私料的旧数据、伪造Gold或改历史断言。最终排除名称为test_regression_benchmark_has_complete_atomic_lineage、test_compound_parent_maps_atoms_and_multiple_acceptable_sources、test_named_dev_review_cases_use_same_auditable_v2_schema、test_atomic_observation_preserves_exact_quote_and_provenance、test_changed_gold_requires_a_correction_log；这些不算通过。跳过项缺torch，属于离线tokenizer预算条件。原Starlette/AnyIO弃用告警保留。

首轮曾15项兼容失败（JSON字典顺序影响上下文hash、过滤掩盖原预算上限），另一次提示字段括号错误造成3项收集错误；已修复且不放宽原断言。新测试实际检查Writer Provider输入、Reviewer隔离、普通无JD HTTP闭环、匹配复用、来源/版本/JD、Partial/AND/OR、C1、缺口/冲突、业务禁令、重哈希篡改、审批与旧Checkpoint；历史测试继续核对并发、预算、未知调用不重放和版本血缘。未跑全仓或真实模型语义准确率实验。

```powershell
python -m pytest -q tests/test_generation_context.py tests/test_resume_matching.py tests/test_resume_collaboration.py tests/test_v3_rewrite.py tests/test_v3_claim_audit.py tests/test_v3_execution_state.py tests/test_review_r1_evaluation_integrity.py tests/test_evidence_requirement_analyzer.py tests/test_evidence_mapping_v2.py tests/test_evidence_projections.py tests/test_resume_workspace.py tests/test_resume_import.py --basetemp=outputs/generation-replay --tb=short
cd frontend
npm ci --ignore-scripts
npm test
npm run build
```

最终扩展回归在以上后端命令加入test_atomic_evidence_v2.py、test_evidence_source_store.py、test_evidence_artifact_repository.py、test_requirement_evidence.py，并以-k明确排除上述5个缺失数据项。测试临时库、日志和构建产物不提交。

## 边界、兼容与回滚

AND/OR用最多8原子/8分支的有界形式，无递归。更复杂或不可靠拆解保留原条目；scope与语义覆盖来自LLM，Python不冒充语义真值。Mock仅验证数据流和边界，不能证明模型总能正确识别其他领域年限。

当前岗位投影保守要求引文覆盖完整ResumeFact，仅局部引文不会把其余未经判断文字带进全句摘要/整条bullet改写，标记whole_fact_evidence_required。用户可通过原编辑机制整理成更独立的事实后重匹配。普通优化限完整原句摘要和单条改写，不是全文自由生成。硬规则覆盖有限，复杂语义仍需Reviewer及人工核对。

旧API/Checkpoint缺字段时兼容为legacy自述整理，不冒称新岗位模式；新前端明确发送general/targeted。新候选hash绑定上下文hash，读取/恢复/审批重验来源及匹配身份。普通模式已有争议也不能靠切换入口绕过。

只写测试临时库，未修改用户业务数据库、求职简历、旧实验记录或旧源码包。无新业务库迁移，字段为JSON兼容新增。回滚点：rollback/generation-20261204-0218234。旧代码不保证能读取新版JSON；上线前保留业务库快照，回滚应先在独立环境配套旧库备份验证并保留新记录，不直接覆盖当前业务库。GitHub正常提交/推送，不强推。

阅读顺序：generation_context.py→matching/aggregation→collaboration/rewrite→test_generation_context。简短面试说明见[GENERATION-INTERVIEW-NOTES](GENERATION-INTERVIEW-NOTES-20261204.md)。
