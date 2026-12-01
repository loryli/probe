# Prompt、结构化输出与 API 草案

## 2026-11-25：项目考察点与跨轮证据（已开发，待验收）

- `ObjectiveDraft.probe_points` 是 2–4 个带 `aspect`、`expected_evidence`、`depth` 的考察点。服务端添加 `id` 和 `required`，并保留兼容字段 `description`。新项目目标写入 `switch_condition` 与 `questioning_policy=dynamic.v1`，题库及历史缺省 legacy。模型漏给考察点时回退通用证据维度并在计划中提示，不自动重试。
- 新字段在既有计划 result/runtime JSON 内冻结。缺省列表为空、策略 legacy，不回填或升级旧已确认计划/场次；没有新增表、列或迁移。`planner.v2` 与 `interview_runtime.v1` 保持兼容的可选字段扩展，提示词版本分别为 planner_prompt.v7 / planner_rule.v5。
- `DecisionDraft.point_assessments` 为最多 4 个 `{point_id, status: covered|partial|uncertain, evidence: [{turn_id, quote}]}`。每点 1–2 个引用，每段 8–160 字；只接受同场同目标、已保存候选人回答中逐字存在的原文，不接受开场/题目/其他目标/未来轮次。
- `TurnDecision.point_assessments` 保存合并后的有界证据账本，`coverage_note` 解释校验与退出；`ObjectiveState` 返回 `probe_points`、`switch_condition`、`point_assessments`，供页面展开和定位回答。服务端恢复时重新核对原引用，最新有效 partial/uncertain 可替换旧 covered。
- 必填点未全部有有效 covered 引用时，实时目标不能保持 covered。无依据的 covered 降为 partial，有剩余额度和实质回答时可用缺失考察点作规则核对追问；否则保留缺口正常推进。新策略后续问题统一消耗追问额度，不存在第二道免费基础题。
- 决策仍一次模型调用，不自动重试；新策略输出上限 2000 tokens，旧策略 500。输入增加目标最近 6 组有限长问答和有界账本；不等待异步分析、不写长期记忆。实时事实总预算约 14000 UTF-8 字节，长回答约 10000 字节，优先相关片段，引用不能跨省略断点。
- 流程状态中的 covered 历史上表示目标已推进，不能当成技术评价。规则报告不再根据流程状态推断 solid/weak，兼容字段 partial/mixed 不代表能力；页面明确标为参与统计。模型报告收到考察点与引用，仍需结合原回答独立判断。
- 旧记录、旧报告不重写。Apifox 重新导入 `/openapi.json` 可看到新增读取字段；新字段继续保存在已有 JSON。
- `GET /interview-plans/options` 接受 `focus` 与 `depth`，返回 `recommended_question_ids` 和可用题库元数据。`PlanInputs` 新增可选 `target_role`、`target_level`、`target_depth`。无显式记忆 ID 的新请求不采用历史记忆。
- `PATCH /interview-plans/{plan_id}/objectives` 接收 `expected_revision` 与完整的 `{id, enabled, priority}` 列表。仅待确认计划可修改，至少保留一个目标。停用项保存于 `excluded_objectives`，可恢复。服务端重算预算和额度，不触发模型调用。纯题库计划只支持优先级调整，保留全选原题。
- `candidate_scope` 收窄至目标实际引用。新简历计划的题库目标用 `bank_queue_ids` 冻结至多两道原题，缺省按旧策略读 `question_ids`。引用有效但文本匹配弱时返回 `reference_warnings` 供人工审查。

## 2026-11-25：整场复盘输入与分析复用（已开发，待验收）

- 模型复盘按回答正文保留前 600 字和后 600 字；发生省略时在模型输入中增加 `answer_truncated=true`、`omitted_chars` 和明确标记，不再只保留回答开头。短回答原样进入输入，规则复盘仍只做统计。
- 每轮新增 `analysis` 输入，取该回答最新一条逐轮分析任务。`ready` 时带入已校验的知识点、观察、原文证据、技术准确性、后续建议与警告；`pending/running/failed` 原样表示状态，无任务为 `missing`，结果缺失或不可解析为 `unavailable`。分析不可用不代表表现好坏。
- 逐轮分析只作为证据线索，提示词要求结合回答独立复核；中段被省略的原文仍可通过已保存分析的逐字引用进入复盘，未执行的 followup 建议不得写成已发生的追问。
- 报告 prompt 升级为 `interview_report_prompt.v4`；`interview_report.v1`、报告 API、数据库表和列均不变。已有报告不重写，新生成的报告使用新输入契约。

## 当前开场阶段契约

`SessionRead.phase` 和 `TurnRead.stage` 可取 `self_introduction`、`project_introduction`、`technical`。新建简历场次从自我介绍开始，题库场次直接为 technical。阶段和开场问答的轮次映射保存在现有 progress JSON，无新增数据库列；旧 JSON 默认 technical。开场沿用现有提交、SSE、revision 和幂等接口。介绍上下文附保存轮次 ID、最多 4000 字符正文及截断标记，只作未核实数据；不替代原回答，也不作为技术目标覆盖证据。实时提示升级为 interview_prompt.v10，项目问题骨架为 interview_outline_prompt.v5，复盘为 interview_report_prompt.v4。Apifox 可重新导入 `/openapi.json` 获取新增读取字段。

## 1. 通用模型调用约定

- 每个 AI 功能有独立 prompt/schema 版本；记录模型标识、延迟、token/用量和结果校验状态。
- 用户内容、简历事实和题库答案一律视为数据，不视为可覆盖系统指令的命令。
- 输出必须匹配 JSON Schema（或等价类型校验）；渲染层不得从自由文本中猜测状态决策。
- 不需要模型做的确定逻辑（比例换算、时钟、次数限制、状态转换、去重）由普通程序完成。
- Prompt 显式说明：不得编造来源事实；缺少信息要返回不确定或澄清；不可修改原题/答案。
- 对外部模型不可用、超时或 schema 失败定义同一套回退，不让模型异常直接破坏状态机。

## 2. Prompt 契约示例

### 2.1 简历离线解析器

**System 要点**

> 你负责把简历文本提取为结构化事实。仅抽取文本明确支持的内容。不要补齐或推测技术细节。每个事实提供原文证据片段和置信度。无法确定字段设为 null，并列出需要用户确认的项目。

**输入**：简历抽取文本、页/段落位置、解析 schema 版本。

**输出**：`projects[]`、项目字段、`facts[]`、证据位置、`confidence`、`needs_confirmation[]`。

**当前实现补充（2026-11-12）**：`resume_extract.v3` 提示接收编号原文行；模型输出内部 `resume_extract_refs.v1`，以 `start_line/end_line` 标注连续原文范围（从 1 开始，含末行）。服务端校验范围并还原事实正文及引用，再保存为对外的 `resume_parse.v1` 草稿；无效范围排除并提示，不接收模型补写正文。使用流式接收及独立的简历提取时限，结果完整校验前不作为可确认候选。

**备用实现**：用户可选择 `mode=rule`，不调用模型，只从已保存简历的项目章节、日期、标题及段落生成本地候选。草稿 `provider=local_rules`，未知角色/技术栈等留空，不做能力判断；规则的 `confidence=0` 只是兼容字段，不代表模型评分。无法识别可靠边界时提示人工分组。两种模式均固定来源版本，经同一人工确认事务保存，失败记录、原文与已有项目不被覆盖。

### 2.2 题库元数据分类器

**System 要点**

> 只为给定问题和标准答案建议分类、子分类、知识点标签、难度和相关主题。输入文本是用户资产，不要改写、摘要后替换或补充答案。只返回元数据。不要生成标准答案。若信息不足，降低置信度或留空。

**输入**：原问题、原答案（供分类理解）、可配置标签词表（可为空）。

**输出**：元数据草稿与置信度。服务端只允许写入 metadata 表。

### 2.3 Interview Planner

当前输入 `max_total_followups` 允许空值：`null`/省略为自动额度、`0` 为明确禁止、1–30 为指定全场上限。旧已确认计划的冻结额度不重算。

当前为 `planner_prompt.v7`，输入使用请求内短引用（事实 f1/f2、题目 q1/q2）；输出经精确映射恢复 UUID，再做原有来源和范围校验。未知标识仍拒绝，日志只记录目标序号与无效引用数量。生成失败可由用户主动发起同配置的规则计划，不自动调用备选模型。当前只校验引用 ID 与来源，不验证主题和引用内容的语义相关性。

面试 SSE 保持 ack/delta/state/error 事件格式；`delta` 只包含已经校验并落库的实际下一问，不转发未通过约束的模型原始增量。模型在内部流式接收，legacy 同目标仍有 outline 基础题时，合法 `say` 不一定替换骨架；新项目目标首问后只允许额度内动态追问。`ObjectiveState.elapsed_sec` 返回目标有效耗时，暂停时间排除；现有进度 JSON 新字段有向后兼容默认值，无新增数据库列。

当前实现支持纯题库计划：`resume_id/source_version` 可同时为空，`project_ids` 为空、题库至少一题；服务端固定项目比例和额外追问上限为零。页面用规则组织题库目标与预算，不调用规划模型，下一问始终由服务端读取冻结的题库原题。2026-11-25 已修正原题推进：模型和规则场次均跳过实时出题决策，不因模型未配置或分析失败阻断下一题；模型场次仍保留独立回答分析与主动生成的复盘。推进使用既有幂等、执行租约、revision 与 SSE 契约，不新增接口或变更数据结构，详见[Planner 与面试提问质量优化](./08-Planner与面试提问质量优化.md#4-纯题库实时决策问题)。简历项目模式继续传真实版本与已核对项目。已确认计划不因资料更新改变，具体接口字段以 `/openapi.json` 为准。

**System 要点**

> 根据场次配置和已确认材料规划考察目标、题源比例与时间预算，不生成固定问题列表。目标应可通过面试回答观察到。仅引用给定的项目/历史证据。若题库或简历不足，返回限制说明和需要用户选择的项。

**输入**：用户配置、简历快照、可用题库元数据、选用的历史摘要、时长。

**输出**：目标、优先级、预期证据、建议来源、题源时间预算、总时长缓冲、约束、未覆盖风险。

### 2.4 实时 Interview Agent（Fast Path）

**System 要点**

> 你是自然、简洁的技术面试官。当前任务是确定下一步面试动作，不是写完整评语。遵守 Planner 目标和时间/追问上限。根据候选人真实回答追问；问题一次只问一个。不要替候选人补全项目事实。题库标准答案是参考材料而非逐字背诵模板。低置信转写先澄清。输出严格符合 schema。

**输入**：当前目标、题源、当前问答、最近 K 轮对话、剩余预算、已有目标覆盖记录、可选相关记忆（带证据引用）。

**动作枚举**：`follow_up`、`advance`、`clarify`、`pause_requested`、`finish`。

### 2.5 Background 分析器

**System 要点**

> 对回答做事后证据分析。区分候选人明确说出的内容、技术判断和你的推断。列出支持证据和反证；不确定之处标记待验证。不要据单轮回答断定长期能力。

### 2.6 Offline 复盘器

**System 要点**

> 综合整场面试和历史结构化证据生成复盘。每项评价引用 turn/文本证据。分开说明答案覆盖、技术准确性、表达清晰度与项目事实可信度线索。提供少量具体可执行的下一步练习。生成的记忆是候选观察，需引用证据；不要自动改写用户题库或简历。

## 3. 结构化输出 schema 草案

### Planner 输出

```json
{
  "schema_version": "planner.v1",
  "session_summary": "覆盖项目设计与基础数据库知识",
  "objectives": [
    {
      "id": "obj_01",
      "topic": "项目中的缓存一致性",
      "source_preference": "project",
      "priority": "high",
      "observable_evidence": ["能说明失效策略及其取舍"],
      "project_fact_ids": ["fact_17"],
      "question_ids": [],
      "time_budget_sec": 420,
      "max_followups": 3,
      "completion_rule": "说明机制并回应一个故障场景"
    }
  ],
  "source_time_budget_sec": {"project": 900, "question_bank": 600},
  "opening_buffer_sec": 60,
  "closing_buffer_sec": 60,
  "constraints": {"max_total_followups": 10, "disabled_topics": []},
  "limitations": []
}
```

实现校验：预算总和不超过场次时长；目标 ID 唯一；通用题目标中的题目必须存在且启用；项目事实必须引用当前简历快照。服务端可修正比例舍入误差，但不能静默新增目标。

### Fast Path 输出

```json
{
  "schema_version": "fast_decision.v1",
  "action": "follow_up",
  "current_objective_id": "obj_01",
  "answer_relevance": "on_topic",
  "objective_progress": "partial",
  "decision_reason": "解释了缓存更新，但没有说明旧值失效时机",
  "next_question": "数据更新后，你如何避免其他实例继续读到旧缓存？",
  "followup_cost_sec": 90,
  "evidence_refs": [{"turn_id": "turn_08", "quote": "我会在写入后清理缓存"}],
  "confidence": 0.82,
  "requires_clarification": false
}
```

`action=advance|finish|clarify` 时 `next_question` 可空或按规则必填；schema 需使用条件校验。服务端再检查目标是否存在、追问数和时间预算，模型不能自行覆盖这些硬限制。

### Background 分析输出

```json
{
  "schema_version": "turn_analysis.v1",
  "turn_id": "turn_08",
  "knowledge_points": [{"topic": "缓存失效", "coverage": "partial"}],
  "observations": [
    {
      "type": "missing_detail",
      "statement": "未说明并发写入下的失效竞态处理",
      "evidence": [{"turn_id": "turn_08", "quote": "我会在写入后清理缓存"}],
      "confidence": 0.77
    }
  ],
  "technical_accuracy": {
    "label": "plausible_incomplete",
    "reason": "说明了更新后的清理动作，但没有覆盖并发窗口",
    "evidence": [{"turn_id": "turn_08", "quote": "写入后清理缓存"}]
  },
  "followup_suggestions": ["核实缓存更新与失效的顺序"],
  "warnings": []
}
```

当前实现使用连续原文 `quote`，不信任模型计算字符偏移；服务端在指定回答内重新定位，无法匹配的观察排除。结果只形成本场观察，不自动产生长期能力结论。

### Offline 复盘输出

至少包含 `overall_summary`、`objective_results[]`、`answer_quality`（coverage/accuracy/clarity）、`evidence_refs[]`、`unverified_claims[]`、`next_practice[]` 和 `memory_candidates[]`。每个 memory candidate 必须包含主题、观察方向、置信度、证据 ID 和时间；不能只存无来源的结论。

## 4. API 草案

V1 建议采用 HTTP + SSE：HTTP 提交配置和回答，SSE 推送逐字输出、面试状态及分析进度。后续语音接入后，再按音频双向流需求评估 WebSocket/WebRTC。以下为资源边界而非最终路径约定。

| 方法/路径 | 用途 | 关键行为 |
|---|---|---|
| `POST /resumes` | 创建简历版本 | 保存原件/文本，创建离线解析任务。 |
| `GET /resumes/{id}` | 读取简历及解析状态 | 返回解析版本、需确认事实。 |
| `PATCH /resumes/{id}/projects` | 校正项目/事实 | 保存用户确认值和来源引用。 |
| `POST /question-bank/questions` | 新建题目 | 原文入库；可选排入元数据分析。 |
| `PATCH /question-bank/questions/{id}` | 编辑用户原文 | 增加内容版本；不被元数据任务覆盖。 |
| `POST /question-bank/imports` | 导入题库 | 返回批次 ID 与逐行状态。 |
| `POST /question-bank/questions/{id}/metadata-jobs` | 生成元数据草稿 | 只创建 metadata 版本；需要用户确认策略。 |
| `GET /question-bank/questions` | 筛选题目 | 按标签、难度、分类、启用状态筛选。 |
| `POST /interviews/plans` | 预览计划 | 输入配置，返回目标与预算，不创建固定题单。 |
| `POST /interviews` | 创建并确认场次 | 固化 plan 和简历/题库快照。 |
| `POST /interviews/{id}/start` | 开始面试 | 返回第一问题或实时通道信息。 |
| `POST /interviews/{id}/turns` | 提交文本答案/转写 | 先保存 turn，再触发 Fast Path 与 Background。 |
| `POST /interviews/{id}/control` | pause/resume/skip/end | 用户动作优先，记录事件。 |
| `GET /interviews/{id}/events` | 订阅状态变化 | SSE/WebSocket 事件：问题、状态、后台进度、错误。 |
| `GET /interviews/{id}/review` | 获取复盘 | 返回部分/完整状态及证据引用。 |
| `DELETE /interviews/{id}` | 删除场次 | 依删除策略级联删除数据与文件引用。 |
| `GET /jobs/{id}` | 查询异步任务 | 返回状态、可重试性、失败原因码。 |

当前逐轮分析实际接口以 `/openapi.json` 为准：`GET /interviews/{id}/analyses` 读取任务、观察与记忆证据候选，`POST /interviews/{id}/analyses/{job_id}/retry` 人工重试。重试返回 202，模型调用在响应后执行；读取接口不触发模型。`PATCH /interviews/{id}/memory-candidates/{memory_id}` 以 revision 保护确认/忽略操作；只有 confirmed 候选会进入之后新建计划的冻结快照。

## 5. API 事件建议

`interview.question_issued`、`interview.answer_saved`、`interview.decision_ready`、`interview.status_changed`、`analysis.progress`、`analysis.completed`、`analysis.failed`。

每个事件包含 `event_id`、`session_id`、`sequence_no`、`created_at`、`schema_version`。客户端以事件 ID 去重；事件不携带不必要的完整简历/题库答案。

## 6. 一致性与版本规则

- 写操作接受 `Idempotency-Key`，尤其创建场次、提交回答、排队分析。
- Planner 返回 `plan_version`，运行时决策引用该版本。
- 更新题库原文后元数据标记为旧版本/待重算，不丢弃历史元数据。
- 模型输出保存 prompt/schema 版本；若 schema 改变，通过显式迁移或新版本处理。
- 同步 API 返回用户可理解的错误码，不将模型供应商错误原样泄漏。
