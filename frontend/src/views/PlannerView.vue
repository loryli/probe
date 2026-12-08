<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import { apiRequest, patchJson, postJson } from '../api/common'
import PlanObjectiveSources from '../components/PlanObjectiveSources.vue'
import ObjectiveProbePoints from '../components/ObjectiveProbePoints.vue'
import type { ProbeDepth, ProbePoint } from '../types'

interface PlanMemory {
  id: string
  session_id?: string | null
  topic_key: string
  statement: string
  evidence: Array<{ turn_id: string; quote: string }>
  observed_at: string
}
type TargetLevel = 'entry' | 'junior' | 'mid' | 'senior'
type Priority = 'high' | 'medium' | 'low'
interface QuestionOption { id: string; question_text: string; content_version: number; category: string; tags: string[]; difficulty: string }
interface PlanOptions { resumes: Array<{ id: string; name: string; content_version: number; is_active: boolean }>; versions: Array<{ version: number; name: string; content_sha256: string; created_at: string }>; projects: Array<{ id: string; name: string; source_version: number; tech_stack: string[]; fact_count: number }>; questions: QuestionOption[]; question_total: number; recommended_question_ids: string[]; memories: PlanMemory[]; selected_resume_id: string | null; selected_version: number | null; model: Record<string, unknown>; limits: Record<string, number> }
interface Goal {
  id: string
  topic: string
  source_preference: 'project' | 'question_bank'
  priority: Priority
  observable_evidence: string[]
  project_fact_ids: string[]
  question_ids: string[]
  time_budget_sec: number
  max_followups: number
  completion_rule: string
  probe_points?: ProbePoint[]
  switch_condition?: string
  questioning_policy?: string
  bank_queue_ids?: string[] | null
  reference_warnings?: string[]
}
interface Plan { id: string; resume_id: string | null; source_version: number | null; status: string; revision: number; provider: string; schema_version: string; inputs: { mode: 'model' | 'rule'; resume_id: string | null; source_version: number | null; project_ids: string[]; question_ids: string[]; direction: string; target_role?: string; target_level?: TargetLevel | null; target_depth?: ProbeDepth | null; project_ratio: number; duration_minutes: number; max_total_followups: number | null; memory_ids?: string[] | null }; snapshot: { resume_name: string; projects: Array<{ id: string; name: string; facts: Array<{ id: string; fact_type: string; content: string; evidence_quote: string | null }> }>; questions: Array<{ id: string; question_text: string }>; memories?: PlanMemory[] } | null; result: { schema_version: string; session_summary: string; objectives: Goal[]; excluded_objectives?: Goal[]; objective_order?: string[]; source_time_budget_sec: Record<string, number>; opening_buffer_sec: number; closing_buffer_sec: number; duration_target_sec: number; constraints: { max_total_followups: number; duration_is_soft: boolean }; limitations: string[]; notes: { system: string[]; model: string[]; policy: string[] }; coverage: { facts_used: number; facts_total: number; questions_used: number; questions_total: number; projects_used: number; projects_total: number } | null } | null; error_code: string | null; error_message: string | null; elapsed_ms: number | null; created_at: string; confirmed_at: string | null }
interface PlanSummary { id: string; status: string; resume_id: string | null; source_version: number | null; direction: string; duration_minutes: number; objective_count: number; created_at: string; confirmed_at: string | null }

const options = ref<PlanOptions | null>(null)
const route = useRoute()
const showHistory = ref(true)
const experience = ref<'voice' | 'text'>(route.query.experience === 'text' ? 'text' : 'voice')
const stepLabels = ['练习方式', '材料范围', '时间与追问']
const plans = ref<PlanSummary[]>([])
const plan = ref<Plan | null>(null)
const selectedResume = ref('')
const practiceMode = ref<'question_bank' | 'resume'>('question_bank')
const selectedVersion = ref(1)
const selectedProjects = ref<string[]>([])
const selectedQuestions = ref<string[]>([])
const questionCategory = ref('')
const questionSearch = ref('')
const selectionNotice = ref('')
const questionCategories = computed(() => {
  const counts = new Map<string, { name: string; total: number; selected: number }>()
  for (const item of options.value?.questions ?? []) {
    const category = counts.get(item.category) ?? { name: item.category, total: 0, selected: 0 }
    category.total++
    if (selectedQuestions.value.includes(item.id)) category.selected++
    counts.set(item.category, category)
  }
  return [...counts.values()].sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
})
const uncategorizedQuestions = computed(() => questionCategories.value.find((item) => !item.name)?.total ?? 0)
const filteredQuestions = computed(() => {
  const keywords = questionSearch.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return (options.value?.questions ?? []).filter((item) => {
    const categoryKey = item.category ? `category:${item.category}` : 'uncategorized'
    if (questionCategory.value && questionCategory.value !== categoryKey) return false
    const text = [item.question_text, item.category, ...item.tags].join(' ').toLocaleLowerCase()
    return keywords.every((keyword) => text.includes(keyword))
  })
})
const filteredQuestionIds = computed(() => new Set(filteredQuestions.value.map((item) => item.id)))
const selectedInRange = computed(() => selectedQuestions.value.filter((id) => filteredQuestionIds.value.has(id)).length)
watch([questionCategory, questionSearch], () => { selectionNotice.value = '' }, { flush: 'sync' })
const selectedMemoryIds = ref<string[]>([])
const memoryOptions = computed(() => options.value?.memories ?? [])
const config = ref({ mode: 'model' as 'model' | 'rule', direction: '', target_role: '', target_level: '' as TargetLevel | '', target_depth: '' as ProbeDepth | '', duration_minutes: 45, project_ratio: 0.5, max_total_followups: 6 })
const followupMode = ref<'auto' | 'disabled' | 'limited'>('auto')
const loading = ref(false)
const generating = ref(false)
const deletingPlanId = ref('')
const error = ref('')
const notice = ref('')
const step = ref(1)
const planOffset = ref(0)
const planTotal = ref(0)
const dirty = ref(false)
const modelReady = computed(() => Boolean(options.value?.model.configured))
const projectsForVersion = computed(() => options.value?.projects.filter((item) => item.source_version === selectedVersion.value) ?? [])
const maxQuestions = computed(() => options.value?.limits.max_questions ?? 40)
const sourceBalance = computed(() => Math.round(config.value.project_ratio * 100))
const pendingPlanRequest = ref<{ signature: string; id: string } | null>(null)
const levelLabels = { entry: '校招 / 入门', junior: '初级', mid: '中级', senior: '高级' }
const depthLabels = { foundation: '基础概念', practice: '实际排查', tradeoff: '架构取舍', operations: '线上治理' }
const levelDepth = { entry: 'foundation', junior: 'practice', mid: 'tradeoff', senior: 'operations' } as const
const priorities = { high: '高优先级', medium: '中优先级', low: '低优先级' }
const goalCards = computed(() => {
  const result = plan.value?.result
  if (!result) return []
  const items = [
    ...result.objectives.map((goal) => ({ goal, enabled: true })),
    ...(result.excluded_objectives ?? []).map((goal) => ({ goal, enabled: false })),
  ]
  const order = result.objective_order ?? []
  return order.length ? items.sort((a, b) => order.indexOf(a.goal.id) - order.indexOf(b.goal.id)) : items
})
let syncingOptions = false

onBeforeRouteLeave(() => {
  if (deletingPlanId.value) return false
  if (dirty.value && !window.confirm('计划配置尚未生成，离开后会丢弃本页草稿。继续吗？')) return false
})

async function loadHistory() {
  const result = await apiRequest<{ items: PlanSummary[]; total: number }>(`/interview-plans?limit=20&offset=${planOffset.value}`)
  plans.value = result.items; planTotal.value = result.total
}
async function loadOptions(resumeId?: string, version?: number) {
  const params = new URLSearchParams()
  if (resumeId) params.set('resume_id', resumeId)
  if (version) params.set('source_version', String(version))
  const focus = config.value.direction.trim()
  const depth = config.value.target_depth || (config.value.target_level && levelDepth[config.value.target_level])
  if (focus) params.set('focus', focus)
  if (depth) params.set('depth', depth)
  options.value = await apiRequest<PlanOptions>(`/interview-plans/options${params.size ? `?${params}` : ''}`)
  if (!selectedResume.value) selectedResume.value = options.value.selected_resume_id ?? options.value.resumes[0]?.id ?? ''
  if (!selectedVersion.value || !resumeId) selectedVersion.value = options.value.selected_version ?? options.value.resumes.find((item) => item.id === selectedResume.value)?.content_version ?? 1
}
async function initialize(openSavedPlan = false) {
  loading.value = true; error.value = ''; syncingOptions = true
  try {
    const requestedResume = typeof route.query.resume === 'string' ? route.query.resume : ''
    practiceMode.value = requestedResume ? 'resume' : 'question_bank'
    const requestedVersion = Number(route.query.version)
    await Promise.all([loadOptions(requestedResume || undefined, Number.isInteger(requestedVersion) && requestedVersion > 0 ? requestedVersion : undefined), loadHistory()])
    selectedResume.value = options.value?.selected_resume_id ?? ''
    selectedVersion.value = options.value?.selected_version ?? 1
    selectDefaultSources()
    selectedMemoryIds.value = []
    dirty.value = false
    if (requestedResume) notice.value = `已载入所选简历 v${selectedVersion.value} 的已核对项目。`
    if (openSavedPlan && !requestedResume) {
      const saved = plans.value.find((item) => item.status === 'confirmed') ?? plans.value[0]
      if (saved) plan.value = await apiRequest<Plan>(`/interview-plans/${saved.id}`)
    }
  }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '无法读取规划资料。' }
  finally { loading.value = false; syncingOptions = false }
}
function questionOrder(ids: string[]) {
  const order = new Map((options.value?.questions ?? []).map((item, index) => [item.id, index]))
  return [...ids].sort((a, b) => (order.get(a) ?? 0) - (order.get(b) ?? 0))
}
function sampleQuestions() {
  const pool = filteredQuestions.value
  const outside = selectedQuestions.value.filter((id) => !filteredQuestionIds.value.has(id))
  const indices = pool.map((_, index) => index)
  for (let i = indices.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[indices[i], indices[j]] = [indices[j], indices[i]]
  }
  const count = Math.max(0, maxQuestions.value - outside.length)
  const sampled = indices.slice(0, count).map((index) => pool[index].id)
  chooseQuestions(questionOrder([...outside, ...sampled]))
  selectionNotice.value = `当前范围随机选取 ${sampled.length} 道，保留范围外已选 ${outside.length} 道。`
}
function selectDefaultSources() {
  selectedProjects.value = practiceMode.value === 'resume' ? projectsForVersion.value.map((item) => item.id) : []
  selectedQuestions.value = []
  questionCategory.value = ''
  questionSearch.value = ''
  selectionNotice.value = ''
}
function chooseQuestions(ids: string[]) {
  selectedQuestions.value = ids
  dirty.value = true
}
function addQuestions(ids: string[], label: string) {
  const available = new Set(options.value?.questions.map((item) => item.id) ?? [])
  const missing = [...new Set(ids)].filter((id) => available.has(id) && !selectedQuestions.value.includes(id))
  const room = Math.max(0, maxQuestions.value - selectedQuestions.value.length)
  const added = missing.slice(0, room)
  if (added.length) chooseQuestions(questionOrder([...selectedQuestions.value, ...added]))
  selectionNotice.value = `${label}：新增 ${added.length} 道，已有选择保留。`
    + (missing.length > room ? `已到 ${maxQuestions.value} 道上限，另有 ${missing.length - added.length} 道未加入。` : '')
}
function selectCurrentRange() {
  addQuestions(filteredQuestions.value.map((item) => item.id), '选择当前范围')
}
function clearCurrentRange() {
  chooseQuestions(selectedQuestions.value.filter((id) => !filteredQuestionIds.value.has(id)))
  selectionNotice.value = '已取消当前范围的选择，其他范围的已选题目保留。'
}
function clearAllQuestions() {
  chooseQuestions([])
  selectionNotice.value = '已清空全部题目选择。'
}
async function refreshQuestions() {
  if (loading.value || generating.value) return
  loading.value = true; error.value = ''; syncingOptions = true
  try {
    await loadOptions(practiceMode.value === 'resume' ? selectedResume.value : undefined,
      practiceMode.value === 'resume' ? selectedVersion.value : undefined)
    const available = new Set(options.value?.questions.map((item) => item.id) ?? [])
    const retained = selectedQuestions.value.filter((id) => available.has(id))
    const removed = selectedQuestions.value.length - retained.length
    if (removed) chooseQuestions(retained)
    if (questionCategory.value && !questionCategories.value.some((item) =>
      (item.name ? `category:${item.name}` : 'uncategorized') === questionCategory.value)) questionCategory.value = ''
    selectionNotice.value = '已刷新题目和分类，保留仍可用的已选题目。'
      + (removed ? `已移除 ${removed} 道已停用或删除的题目。` : '')
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法刷新题库分类。'
  } finally { loading.value = false; syncingOptions = false }
}
async function recommendQuestions() {
  if (loading.value) return false
  if (!config.value.direction.trim()) {
    selectionNotice.value = '请先在第一步填写训练方向，或直接按分类选择题目。'
    return false
  }
  loading.value = true; error.value = ''; syncingOptions = true
  try {
    await loadOptions(practiceMode.value === 'resume' ? selectedResume.value : undefined,
      practiceMode.value === 'resume' ? selectedVersion.value : undefined)
    const matching = (options.value?.recommended_question_ids ?? []).filter((id) => filteredQuestionIds.value.has(id))
    if (matching.length) addQuestions(matching, `当前范围匹配 ${matching.length} 道`)
    else selectionNotice.value = '当前范围没有匹配题目，已选题目保持不变。可调整训练方向、分类或搜索条件。'
    return true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法读取推荐题目。'
    return false
  } finally { loading.value = false; syncingOptions = false }
}
function toggleQuestion(id: string) {
  if (selectedQuestions.value.includes(id)) {
    selectedQuestions.value = selectedQuestions.value.filter((item) => item !== id)
  } else if (selectedQuestions.value.length >= maxQuestions.value) {
    error.value = `最多选择 ${maxQuestions.value} 道题，请先取消其他题目。`
    return
  } else {
    selectedQuestions.value = questionOrder([...selectedQuestions.value, id])
  }
  selectionNotice.value = ''
  dirty.value = true
}
watch(selectedResume, async (id) => {
  if (!id || syncingOptions) return
  syncingOptions = true
  loading.value = true
  try { await loadOptions(id); selectedVersion.value = options.value?.selected_version ?? options.value?.resumes.find((item) => item.id === id)?.content_version ?? 1; await loadOptions(id, selectedVersion.value); selectedProjects.value = projectsForVersion.value.map((item) => item.id) }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '读取简历版本失败。' }
  finally { loading.value = false; syncingOptions = false }
})
watch(selectedVersion, async (version, old) => {
  if (!selectedResume.value || version === old || syncingOptions) return
  try { await loadOptions(selectedResume.value, version); selectedProjects.value = projectsForVersion.value.map((item) => item.id) }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '读取版本候选失败。' }
})
function choosePracticeMode(mode: 'question_bank' | 'resume') {
  practiceMode.value = mode
  selectedProjects.value = mode === 'resume' ? projectsForVersion.value.map((item) => item.id) : []
  dirty.value = true
}
async function nextStep() {
  if (step.value === 1 && practiceMode.value === 'resume' && !selectedResume.value) { error.value = '请先选择简历，或改为纯题库练习。'; return }
  if (step.value === 2 && !selectedQuestions.value.length && (practiceMode.value === 'question_bank' || !selectedProjects.value.length)) { error.value = '请至少选择一道题或一个已核对项目。'; return }
  step.value = Math.min(3, step.value + 1)
}
function updateConfig<K extends keyof typeof config.value>(key: K, value: (typeof config.value)[K]) { config.value[key] = value; dirty.value = true }
function toggle(id: string, list: string[]) { return list.includes(id) ? list.filter((item) => item !== id) : [...list, id] }
function selectMemories(ids: string[]) {
  selectedMemoryIds.value = ids
  dirty.value = true
}
async function refreshMemories() {
  if (loading.value || generating.value) return
  loading.value = true; error.value = ''
  try {
    await loadOptions(selectedResume.value || undefined, selectedVersion.value)
    const available = new Set(memoryOptions.value.map((item) => item.id))
    selectMemories(selectedMemoryIds.value.filter((id) => available.has(id)))
    notice.value = '已刷新已确认记忆。新出现的条目可手动勾选。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法刷新记忆。'
  } finally { loading.value = false }
}
async function generate() {
  if (generating.value || loading.value) return
  if (practiceMode.value === 'resume' && config.value.mode === 'model' && !modelReady.value) { error.value = '请先配置模型，或选择规则规划。'; return }
  if (practiceMode.value === 'resume' && !selectedResume.value) { error.value = '请选择简历，或切换纯题库练习。'; return }
  if ((practiceMode.value === 'question_bank' || !selectedProjects.value.length) && !selectedQuestions.value.length) { error.value = '至少选择一道题目，或选择带描述的已核对项目。'; return }
  if (practiceMode.value === 'resume' && followupMode.value === 'limited' && (!Number.isInteger(config.value.max_total_followups) || config.value.max_total_followups < 1 || config.value.max_total_followups > 30)) { error.value = '指定的追问上限须为 1–30 的整数；不追问请选择禁止额外追问。'; return }
  generating.value = true; error.value = ''; notice.value = '正在生成训练目标与时间预算…'
  const inputs = {
    mode: practiceMode.value === 'question_bank' ? 'rule' : config.value.mode, resume_id: practiceMode.value === 'resume' ? selectedResume.value : null,
    source_version: practiceMode.value === 'resume' ? selectedVersion.value : null, project_ids: practiceMode.value === 'resume' ? [...selectedProjects.value] : [],
    question_ids: [...selectedQuestions.value], direction: config.value.direction,
    target_role: config.value.target_role, target_level: config.value.target_level || null,
    target_depth: config.value.target_depth || null,
    memory_ids: practiceMode.value === 'resume' && config.value.mode === 'model'
      ? memoryOptions.value.filter((item) => selectedMemoryIds.value.includes(item.id)).map((item) => item.id)
      : [],
    duration_minutes: config.value.duration_minutes, project_ratio: practiceMode.value === 'resume' ? config.value.project_ratio : 0,
    max_total_followups: practiceMode.value === 'question_bank' || followupMode.value === 'disabled' ? 0
      : followupMode.value === 'auto' ? null : config.value.max_total_followups,
  }
  const signature = JSON.stringify(inputs)
  let requestId = pendingPlanRequest.value?.signature === signature ? pendingPlanRequest.value.id : ''
  if (!requestId) {
    requestId = crypto.randomUUID()
    pendingPlanRequest.value = { signature, id: requestId }
  }
  try {
    plan.value = await apiRequest<Plan>('/interview-plans', postJson({
      request_id: requestId, ...inputs,
    }), 330_000)
    if (plan.value.status !== 'running') pendingPlanRequest.value = null
    dirty.value = false; notice.value = plan.value.status === 'failed' ? '生成失败，原配置仍保留。' : '规划结果已生成，可检查依据后确认。'
    await loadHistory()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '计划生成失败。输入仍保留；读取本次结果以核对状态。' }
  finally { generating.value = false }
}
async function readPlan(id: string) {
  if (generating.value || loading.value || deletingPlanId.value) return
  if (dirty.value && !window.confirm('当前配置尚未生成。离开会保留在本页，仍要读取旧计划吗？')) return
  loading.value = true; error.value = ''; notice.value = ''
  try { plan.value = await apiRequest<Plan>(`/interview-plans/${id}`); dirty.value = false }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '读取计划失败。' }
  finally { loading.value = false }
}
async function editGoal(goal: Goal, change: { enabled?: boolean; priority?: Priority }) {
  const current = plan.value
  if (!current || current.status !== 'ready' || loading.value || generating.value) return
  loading.value = true; error.value = ''; notice.value = ''
  try {
    plan.value = await apiRequest<Plan>(`/interview-plans/${current.id}/objectives`, patchJson({
      expected_revision: current.revision,
      objectives: goalCards.value.map(({ goal: item, enabled }) => ({
        id: item.id,
        enabled: item.id === goal.id ? change.enabled ?? enabled : enabled,
        priority: item.id === goal.id ? change.priority ?? item.priority : item.priority,
      })),
    }))
    notice.value = '已保存目标设置并重新分配预算。'
    await loadHistory()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法调整目标。'
  } finally { loading.value = false }
}
async function changeGoalPriority(goal: Goal, event: Event) {
  const select = event.target as HTMLSelectElement
  const priority = select.value as Priority
  select.value = goal.priority
  await editGoal(goal, { priority })
}
async function confirmPlan() {
  if (loading.value || generating.value) return
  if (!plan.value || plan.value.status !== 'ready' || !window.confirm('确认这份计划？确认后它将作为本场练习的固定依据。')) return
  loading.value = true; error.value = ''
  try { plan.value = await apiRequest<Plan>(`/interview-plans/${plan.value.id}/confirm`, postJson({ expected_revision: plan.value.revision })); notice.value = '计划已确认，可以开始练习。'; await loadHistory() }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '计划无法确认；检查资料是否已发生变化。' }
  finally { loading.value = false }
}
async function deletePlan(id = plan.value?.id) {
  if (!id || loading.value || generating.value || deletingPlanId.value) return
  deletingPlanId.value = id; error.value = ''; notice.value = ''
  let deleted = false
  try {
    const target = await apiRequest<Plan>(`/interview-plans/${id}`)
    if (target.status === 'running') { notice.value = '计划仍在生成，请读取结果后再删除；删除记录不会用于取消模型调用。'; return }
    if (!window.confirm(`删除计划「${target.inputs.direction || '未命名方向'}」？将从计划列表移除，已有面试记录和冻结资料仍保留。`)) return
    await apiRequest(`/interview-plans/${id}?expected_revision=${target.revision}`, { method: 'DELETE' })
    deleted = true
    if (plan.value?.id === id) plan.value = null
    if (pendingPlanRequest.value?.id === id) pendingPlanRequest.value = null
    if (plans.value.length === 1 && planOffset.value > 0) planOffset.value = Math.max(0, planOffset.value - 20)
    await loadHistory()
    notice.value = '计划已移除，已有面试记录和冻结资料保留。'
  } catch (cause) {
    error.value = deleted ? '计划已删除，但列表刷新失败；请重新读取列表。'
      : cause instanceof Error ? cause.message : '删除计划失败。'
  } finally { deletingPlanId.value = '' }
}
async function changeHistoryPage(nextOffset: number) {
  if (loading.value || generating.value || deletingPlanId.value) return
  const previous = planOffset.value
  loading.value = true; error.value = ''; planOffset.value = nextOffset
  try { await loadHistory() }
  catch (cause) { planOffset.value = previous; error.value = cause instanceof Error ? cause.message : '读取计划列表失败。' }
  finally { loading.value = false }
}
function startNew() { if (dirty.value && !window.confirm('当前配置尚未生成，清空并创建新计划？')) return; plan.value = null; dirty.value = false; step.value = 1; void initialize() }
async function adjustPlan() {
  if (!plan.value) return
  const inputs = plan.value.inputs
  // 旧计划的 0 曾表示自动额度；有已保存结果时沿用其实际额度，不误转成禁止追问。
  const frozenLimit = plan.value.result?.constraints.max_total_followups ?? 0
  const followupLimit = inputs.max_total_followups === 0 && frozenLimit > 0
    ? frozenLimit : inputs.max_total_followups
  config.value = { mode: inputs.mode, direction: inputs.direction, target_role: inputs.target_role ?? '', target_level: inputs.target_level ?? '', target_depth: inputs.target_depth ?? '', duration_minutes: inputs.duration_minutes, project_ratio: inputs.project_ratio, max_total_followups: followupLimit ?? 6 }
  followupMode.value = followupLimit == null ? 'auto' : followupLimit === 0 ? 'disabled' : 'limited'
  syncingOptions = true
  try {
    practiceMode.value = inputs.resume_id ? 'resume' : 'question_bank'
    selectedResume.value = inputs.resume_id ?? ''
    selectedVersion.value = inputs.source_version ?? 1
    await loadOptions(inputs.resume_id ?? undefined, inputs.source_version ?? undefined)
    selectedProjects.value = [...inputs.project_ids]
    selectedQuestions.value = [...inputs.question_ids]
    questionCategory.value = ''; questionSearch.value = ''; selectionNotice.value = ''
    selectedMemoryIds.value = inputs.memory_ids ?? []
    plan.value = null; dirty.value = true; step.value = 1
  } finally { syncingOptions = false }
}
function formatTime(seconds: number) { const m = Math.floor(seconds / 60); const s = seconds % 60; return s ? `${m}分${s}秒` : `${m}分钟` }
async function generateRuleFallback() {
  if (!plan.value || plan.value.status !== 'failed' || loading.value || generating.value) return
  loading.value = true; error.value = ''
  try {
    await adjustPlan()
    config.value.mode = 'rule'
    // 这是用户明确触发的新计划；原失败记录保留，不重试原模型请求。
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取原配置失败，未生成备选计划。'
    return
  } finally { loading.value = false }
  await generate()
}
onMounted(() => { void initialize(true) })
</script>

<template>
  <main class="work-page planner-page">
    <div class="page-heading"><div><p class="eyebrow">PREPARE YOUR INTERVIEW</p><h1>准备一场面试</h1><p class="heading-intro">展开已有计划查看内容，或新建计划选择本次训练范围。</p></div><div class="heading-actions"><button class="button button-outline" :aria-expanded="showHistory" aria-controls="saved-plans" @click="showHistory = !showHistory">{{ showHistory ? '收起已有计划' : `已有计划 · ${planTotal}` }}</button><button class="button button-primary" :disabled="loading || generating || !!deletingPlanId" @click="startNew()">＋ 新建计划</button></div></div>
    <div class="preparation-mode"><span>面试交互</span><button :class="{ active: experience === 'voice' }" :aria-pressed="experience === 'voice'" @click="experience = 'voice'">语音面试</button><button :class="{ active: experience === 'text' }" :aria-pressed="experience === 'text'" @click="experience = 'text'">文字面试</button><small>共享同一份计划与资料版本</small></div>
    <p v-if="deletingPlanId" class="inline-note" role="status">正在处理计划记录，请稍候…</p><div class="planner-layout" :class="{ 'history-collapsed': !showHistory }">
      <aside v-if="showHistory" id="saved-plans" class="plan-history" aria-label="已有计划">
        <div class="history-title"><h2>已有计划</h2><span>{{ planTotal }} 份</span></div>
        <p class="plan-history-hint">选择计划，在右侧展开完整内容。</p>
        <div v-for="item in plans" :key="item.id" class="plan-history-row" :class="{ active: plan?.id === item.id }">
          <button class="plan-history-item" :aria-current="plan?.id === item.id ? 'true' : undefined" aria-controls="plan-content" :disabled="loading || generating || !!deletingPlanId" @click="readPlan(item.id)">
            <span class="plan-state-dot" :class="`state-${item.status}`"></span>
            <span><strong>{{ item.direction || (item.resume_id ? '简历面试计划' : '题库练习计划') }}</strong><small>{{ item.resume_id ? '简历面试' : '纯题库练习' }} · {{ item.duration_minutes }} 分钟 · {{ item.objective_count }} 项目标</small><small>{{ new Date(item.created_at).toLocaleDateString('zh-CN') }}</small></span>
          </button>
          <div class="plan-history-row-footer"><span class="plan-history-status">{{ item.status === 'confirmed' ? '已确认 · 可开始' : item.status === 'ready' ? '待确认' : item.status === 'failed' ? '生成失败' : '生成中' }}</span><button class="plan-list-delete" :disabled="loading || generating || !!deletingPlanId || item.status === 'running'" :aria-label="`删除计划 ${item.direction || '未命名方向'}`" :title="item.status === 'running' ? '生成中暂不能删除，请先读取结果' : '移除计划，保留已有面试记录'" @click="deletePlan(item.id)">{{ deletingPlanId === item.id ? '删除中…' : '删除' }}</button></div>
        </div>
        <p v-if="loading && !plans.length" class="quiet-copy" role="status">正在读取已有计划…</p>
        <div v-else-if="!plans.length" class="plan-history-empty"><strong>还没有计划</strong><p>在右侧完成配置，生成后会保留在这里。</p></div>
        <div v-if="planTotal > 20" class="plan-list-pagination"><button :disabled="loading || generating || !!deletingPlanId || planOffset === 0" @click="changeHistoryPage(Math.max(0, planOffset - 20))">上页</button><span>{{ Math.floor(planOffset / 20) + 1 }} / {{ Math.max(1, Math.ceil(planTotal / 20)) }}</span><button :disabled="loading || generating || !!deletingPlanId || planOffset + 20 >= planTotal" @click="changeHistoryPage(planOffset + 20)">下页</button></div>
      </aside>
      <section id="plan-content" class="planner-main" :aria-busy="loading" :inert="loading || deletingPlanId ? true : undefined">
        <p v-if="loading" class="inline-note" role="status">正在读取计划与资料…</p>
        <div v-if="plan" class="plan-record-actions"><span>计划记录 · {{ plan.status === 'running' ? '生成中暂不可删除' : '移除后保留已有面试记录' }}</span><button class="text-action danger-action" :disabled="loading || generating || !!deletingPlanId || plan.status === 'running'" @click="deletePlan()">删除此计划</button></div>
        <template v-if="plan?.result">
          <div class="plan-result-head"><div><span class="plan-status-badge" :class="`state-${plan.status}`">{{ plan.status === 'confirmed' ? '已确认' : plan.status === 'ready' ? '待确认' : plan.status }}</span><p class="eyebrow">{{ plan.result.schema_version }} · {{ plan.provider }}</p><h2>{{ plan.inputs.direction || '模拟面试计划' }}</h2><p>{{ plan.resume_id ? `${plan.snapshot?.resume_name} · 简历 v${plan.source_version}` : '纯题库练习 · 无需简历和项目' }} · {{ plan.inputs.duration_minutes }} 分钟</p></div><div class="plan-detail-actions"><button class="text-action" @click="adjustPlan()">调整配置并生成新计划 →</button></div></div>
          <p v-if="plan.inputs.target_role || plan.inputs.target_level || plan.inputs.target_depth" class="inline-note">
            {{ [plan.inputs.target_role, plan.inputs.target_level ? levelLabels[plan.inputs.target_level] : '', plan.inputs.target_depth ? depthLabels[plan.inputs.target_depth] : ''].filter(Boolean).join(' · ') }}
          </p>
          <section v-if="plan.resume_id" class="pending-plan-note" aria-label="模拟面试流程"><strong>自我介绍 → 项目介绍 → 动态深入提问 → 复盘</strong><p>面试开始后先听你介绍，再结合介绍、简历资料和本计划的目标提问。这里规划考察方向与预算，不提前固定整场题单。</p></section><div class="plan-summary"><span class="eyebrow">PLANNING INTENT</span><p>{{ plan.result.session_summary }}</p></div>
          <div class="budget-strip"><div v-if="plan.resume_id"><span>项目经历</span><b>{{ formatTime(plan.result.source_time_budget_sec.project || 0) }}</b></div><div><span>题库问题</span><b>{{ formatTime(plan.result.source_time_budget_sec.question_bank || 0) }}</b></div><div><span>开场 / 收尾</span><b>{{ formatTime(plan.result.opening_buffer_sec) }} / {{ formatTime(plan.result.closing_buffer_sec) }}</b></div><div><span>时间属性</span><b>参考预算 · 不强制到时结束</b></div></div>
          <div class="result-subhead"><div><p class="eyebrow">WHAT THIS SESSION WILL EXPLORE</p><h3>考察目标</h3></div><span>{{ plan.result.objectives.length }} 项</span></div>
          <article v-for="({ goal: objective, enabled }, index) in goalCards" :key="objective.id" class="objective-card"><div class="objective-number">{{ String(index + 1).padStart(2, '0') }}</div><div class="objective-main"><div class="objective-title-row"><h4>{{ objective.topic }}</h4><span class="priority-tag" :class="`priority-${objective.priority}`">{{ priorities[objective.priority] }}</span></div><p>{{ objective.completion_rule || '根据回答中的可观察证据判断目标覆盖。' }}</p><div class="evidence-list"><span v-for="item in objective.observable_evidence" :key="item">{{ item }}</span></div><div class="objective-meta"><span>{{ objective.source_preference === 'project' ? '项目依据' : '题库依据' }}</span><template v-if="enabled"><span>{{ formatTime(objective.time_budget_sec) }}</span><span>最多追问 {{ objective.max_followups }} 次</span></template><span v-else>本次不考察</span></div>
            <div v-if="plan.status === 'ready' && plan.result.schema_version === 'planner.v2'" class="goal-review-controls">
              <label>优先级 <select :value="objective.priority" :disabled="loading" @change="changeGoalPriority(objective, $event)"><option v-for="(label, value) in priorities" :key="value" :value="value">{{ label }}</option></select></label>
              <button v-if="plan.resume_id" type="button" class="button button-outline" :disabled="loading || (enabled && plan.result.objectives.length <= 1)" @click="editGoal(objective, { enabled: !enabled })">{{ enabled ? '本次不考察' : '恢复考察' }}</button>
            </div>
            <p v-for="warning in objective.reference_warnings ?? []" :key="warning" class="inline-note">{{ warning }}</p>
            <ObjectiveProbePoints :key="`${plan.id}:${objective.id}:probes`" :points="objective.probe_points ?? []" :switch-condition="objective.switch_condition" />
            <p v-if="objective.questioning_policy === 'dynamic.v1'" class="inline-note">项目首问后按回答动态追问；最多追加 {{ objective.max_followups }} 问，退出不等于技术达标。</p>
            <PlanObjectiveSources :key="`${plan.id}:${objective.id}`" :fact-ids="objective.project_fact_ids" :question-ids="objective.question_ids" :queue-ids="objective.bank_queue_ids" :snapshot="plan.snapshot" :resume-version="plan.source_version" />
          </div></article>
          <section v-if="plan.result.coverage && plan.resume_id" class="coverage-strip"><div><b>{{ plan.result.coverage.facts_used }} / {{ plan.result.coverage.facts_total }}</b><span>项目事实</span></div><div><b>{{ plan.result.coverage.questions_used }} / {{ plan.result.coverage.questions_total }}</b><span>题库问题</span></div><div><b>{{ plan.result.coverage.projects_used }} / {{ plan.result.coverage.projects_total }}</b><span>项目</span></div></section>
          <details v-if="plan.snapshot?.memories?.length" class="plan-memory">
            <summary>计划快照中的记忆 · {{ plan.snapshot.memories.length }} 条</summary>
            <p class="inline-note">历史证据随计划保留。之后修改记忆状态只影响新计划。</p>
            <article v-for="item in plan.snapshot.memories" :key="item.id">
              <strong>{{ item.topic_key }}</strong>
              <p>{{ item.statement }}</p>
              <blockquote v-for="quote in item.evidence" :key="`${quote.turn_id}:${quote.quote}`">{{ quote.quote }}</blockquote>
              <RouterLink v-if="item.session_id" :to="`/interviews/${item.session_id}`">查看来源场次 →</RouterLink>
            </article>
          </details>
          <div v-if="plan.result.limitations.length || plan.result.notes?.policy?.length" class="limitations"><p class="eyebrow">需要留意</p><p v-for="item in [...plan.result.limitations, ...(plan.result.notes?.policy || [])]" :key="item">{{ item }}</p></div>
          <footer class="plan-result-footer">
            <span>确认后目标、预算和资料版本将固定。</span>
            <button v-if="plan.status === 'ready'" class="button button-primary" :disabled="loading" @click="confirmPlan()">确认计划</button>
            <template v-else-if="plan.status === 'confirmed'">
              <RouterLink class="button button-primary" :to="{ path: experience === 'voice' ? '/voice-interviews' : '/interviews', query: { plan: plan.id } }">进入{{ experience === 'voice' ? '语音' : '文字' }}面试 →</RouterLink>
            </template>
            <span v-else>当前状态不可确认</span>
          </footer>
        </template>
        <template v-else-if="plan">
          <section v-if="plan.status === 'running'" class="plan-failure" role="status"><span class="plan-status-badge">处理中</span><h2>计划正在生成。</h2><p>原配置与资料快照已保存。读取同一计划只查询结果，不会重复调用模型。</p><button class="button button-primary" :disabled="loading" @click="readPlan(plan.id)">读取原计划结果</button></section><section v-else class="plan-failure"><span class="plan-status-badge state-failed">生成未完成</span><p class="eyebrow">PLAN REQUEST · {{ plan.provider }}</p><h2>这份计划没有生成结果。</h2><p>{{ plan.error_message || plan.error_code || '原配置仍保留。你可以检查配置后重新发起一次生成。' }}</p><dl><div><dt>训练方向</dt><dd>{{ plan.inputs.direction || '未填写' }}</dd></div><div><dt>资料版本</dt><dd>{{ plan.resume_id ? `${plan.snapshot?.resume_name || '简历'} · v${plan.source_version}` : '纯题库练习' }}</dd></div></dl><button v-if="plan.status === 'failed' && plan.provider === 'qwen'" class="button button-primary" :disabled="loading || generating" @click="generateRuleFallback()">使用原配置生成规则计划（不调用模型）</button><button class="button button-outline" :disabled="loading || generating" @click="adjustPlan()">返回原配置调整 →</button></section>
        </template>
        <template v-else>
          <div v-if="pendingPlanRequest && !generating" class="pending-plan-note" role="status"><p>上一次请求结果尚未确认，先读取原计划可避免重复生成。</p><button class="text-action" :disabled="loading" @click="readPlan(pendingPlanRequest.id)">读取原计划结果 →</button></div>
          <div v-if="practiceMode === 'resume' && options && !options.resumes.length" class="pending-plan-note"><p>简历面试需要一份已保存的简历和核对过的项目。上传新简历，或在下方切换为题库练习。</p><RouterLink to="/materials">上传简历 →</RouterLink></div>
          <fieldset class="plan-config" :disabled="generating || loading">
          <div class="planner-form-head"><div><p class="eyebrow">BUILD A SESSION PLAN</p><h2>新建训练计划</h2></div><div class="planner-steps"><button v-for="n in 3" :key="n" :class="{ active: step === n, done: step > n }" :disabled="n > step" :aria-label="stepLabels[n - 1]" @click="step = n">0{{ n }}</button></div></div><p class="prepare-step-caption">{{ stepLabels[step - 1] }} <span>完成配置后预览并确认计划</span></p>
          <div v-if="step === 1" class="plan-step">
            <div class="step-intro"><span>01</span><div><h3>选择练习方式</h3></div></div>
            <div class="practice-mode-choice" role="group" aria-label="练习方式">
              <button type="button" :aria-pressed="practiceMode === 'question_bank'" :class="{ active: practiceMode === 'question_bank' }" @click="choosePracticeMode('question_bank')"><strong>纯题库练习</strong><span>只问所选题库原题，不额外生成追问。</span></button>
              <button type="button" :aria-pressed="practiceMode === 'resume'" :class="{ active: practiceMode === 'resume' }" @click="choosePracticeMode('resume')"><strong>简历面试</strong><span>自我与项目介绍后，结合资料动态提问。</span></button>
            </div>
            <div v-if="practiceMode === 'resume'" class="form-grid">
              <label>使用已有简历<select v-model="selectedResume" @change="dirty = true"><option value="" disabled>选择简历</option><option v-for="item in options?.resumes" :key="item.id" :value="item.id">{{ item.name }}{{ item.is_active ? ' · 使用中' : '' }}</option></select></label>
              <label>简历版本<select v-model.number="selectedVersion" @change="dirty = true"><option v-for="item in options?.versions" :key="item.version" :value="item.version">v{{ item.version }} · {{ item.name }}</option></select></label>
              <label>规划方式<select :value="config.mode" @change="updateConfig('mode', ($event.target as HTMLSelectElement).value as 'model' | 'rule')"><option value="model">AI 规划</option><option value="rule">规则规划</option></select></label>
              <RouterLink class="text-action" to="/materials">上传新的简历 →</RouterLink>
            </div>
            <p v-else class="inline-note">纯题库模式由程序整理计划，不调用模型。</p>
            <div class="form-grid">
              <label>目标岗位<input v-model="config.target_role" maxlength="80" placeholder="例如：大模型应用开发" @input="dirty = true" /></label>
              <label>目标层级<select v-model="config.target_level" @change="dirty = true"><option value="">不限</option><option v-for="(label, value) in levelLabels" :key="value" :value="value">{{ label }}</option></select></label>
              <label>考察深度<select v-model="config.target_depth" @change="dirty = true"><option value="">随层级或资料确定</option><option v-for="(label, value) in depthLabels" :key="value" :value="value">{{ label }}</option></select></label>
              <label class="wide-field">训练方向<input :value="config.direction" maxlength="500" placeholder="例如：RAG 可靠性、Agent 状态管理与服务交付" @input="updateConfig('direction', ($event.target as HTMLInputElement).value)"/></label>
            </div>
          </div>
          <div v-else-if="step === 2" class="plan-step">
            <div class="step-intro"><span>02</span><div><h3>材料范围</h3><p>先按分类缩小范围，再勾选本次要练习的题目。</p></div></div>
            <template v-if="practiceMode === 'resume'">
              <div class="source-heading"><b>项目经历</b><button type="button" class="text-action" @click="selectedProjects = selectedProjects.length ? [] : projectsForVersion.map((item) => item.id)">{{ selectedProjects.length ? '清空' : '全选' }}</button></div>
              <label v-for="item in projectsForVersion" :key="item.id" class="source-option"><input type="checkbox" :checked="selectedProjects.includes(item.id)" @change="selectedProjects = toggle(item.id, selectedProjects); dirty = true"/><span><strong>{{ item.name }}</strong><small>{{ item.fact_count }} 条已保存事实 · {{ item.tech_stack.join(' / ') }}</small></span><i>v{{ item.source_version }}</i></label>
              <p v-if="!projectsForVersion.length" class="inline-note">该版本尚无项目事实。可只使用题库题。</p>
            </template>
            <div class="source-heading second-source">
              <b>个人题库 · {{ options?.question_total || 0 }} 道可用题 · 已选 {{ selectedQuestions.length }} / {{ maxQuestions }}</b>
              <span class="source-actions question-category-actions">
                <button type="button" class="text-action" @click="refreshQuestions">刷新题目与分类</button>
                <RouterLink class="text-action" to="/questions" target="_blank" rel="noopener">管理分类 ↗</RouterLink>
              </span>
            </div>
            <p v-if="options && !options.question_total" class="inline-note">还没有可用题目。<RouterLink to="/questions">先去个人题库导入、创建或启用题目 →</RouterLink></p>
            <template v-else>
              <p v-if="uncategorizedQuestions" class="question-category-note">
                {{ uncategorizedQuestions }} 道可用题尚未分类，可在题库的「批量管理」中移动到分类。分类管理在新标签页打开，整理后点击「刷新题目与分类」；未分类题目仍可手动选择。
              </p>
              <div class="form-grid question-source-filters">
                <label>题库分类<select v-model="questionCategory">
                  <option value="">全部分类 · {{ options?.question_total || 0 }} 道</option>
                  <option v-for="category in questionCategories" :key="category.name"
                    :value="category.name ? `category:${category.name}` : 'uncategorized'">
                    {{ category.name || '未分类' }} · {{ category.total }} 道 · 已选 {{ category.selected }}
                  </option>
                </select></label>
                <label>搜索题目<input v-model="questionSearch" type="search" placeholder="搜索题干、分类或标签" /></label>
              </div>
              <div class="question-range-actions">
                <button type="button" class="button button-outline button-small" :disabled="!filteredQuestions.length || selectedQuestions.length >= maxQuestions" @click="selectCurrentRange">选择当前范围</button>
                <button type="button" class="text-action" :disabled="!selectedInRange" @click="clearCurrentRange">取消当前范围</button>
                <button type="button" class="text-action" :disabled="!filteredQuestions.length" @click="recommendQuestions">{{ loading ? '读取匹配题目…' : '按方向匹配' }}</button>
              </div>
              <p class="question-range-summary">当前范围 {{ filteredQuestions.length }} 道，已选 {{ selectedInRange }} 道；范围外已选 {{ selectedQuestions.length - selectedInRange }} 道。切换筛选会保留选择。</p>
              <p v-if="selectionNotice" class="question-selection-notice" role="status" aria-live="polite">{{ selectionNotice }}</p>
              <div class="question-source-list">
                <label v-for="item in filteredQuestions" :key="item.id" class="question-source">
                  <input type="checkbox" :checked="selectedQuestions.includes(item.id)"
                    :disabled="!selectedQuestions.includes(item.id) && selectedQuestions.length >= maxQuestions" @change="toggleQuestion(item.id)" />
                  <span>{{ item.question_text }}<small>{{ [item.category || '未分类', ...item.tags, item.difficulty].filter(Boolean).join(' · ') }}</small></span>
                  <small>v{{ item.content_version }}</small>
                </label>
                <p v-if="!filteredQuestions.length" class="question-range-empty">当前分类和搜索条件下没有题目。可切换分类或清除搜索；已选题目仍保留。</p>
              </div>
              <details class="question-extra-actions">
                <summary>其他选题操作</summary>
                <p>方向匹配只比较训练方向与分类、标签、题干关键词，不调用 AI；匹配题加入已选列表，未命中不补题。</p>
                <div class="source-actions">
                  <button type="button" class="text-action" :disabled="!filteredQuestions.length" @click="sampleQuestions">在当前范围随机换一组</button>
                  <button type="button" class="text-action" :disabled="!selectedQuestions.length" @click="clearAllQuestions">清空全部已选</button>
                </div>
              </details>
            </template>
          </div>
          <div v-else class="plan-step"><div class="step-intro"><span>03</span><div><h3>时间与追问</h3></div></div><div class="form-grid"><label>目标时长<select :value="config.duration_minutes" @change="updateConfig('duration_minutes', Number(($event.target as HTMLSelectElement).value))"><option v-for="minutes in [20,30,45,60,90,120]" :key="minutes" :value="minutes">{{ minutes }} 分钟</option></select></label><label v-if="practiceMode === 'resume'">追问设置<select v-model="followupMode" @change="dirty = true"><option value="auto">自动分配额度</option><option value="disabled">禁止额外追问</option><option value="limited">指定全场上限</option></select></label><label v-if="practiceMode === 'resume' && followupMode === 'limited'">追问总上限<input type="number" min="1" max="30" :value="config.max_total_followups" @input="updateConfig('max_total_followups', Number(($event.target as HTMLInputElement).value))"/></label></div><div v-if="practiceMode === 'resume'" class="ratio-control"><div><b>题源时间比例</b><small>当前项目资料 {{ projectsForVersion.length }} 组 · 题库 {{ options?.questions.length || 0 }} 道</small></div><label>项目 {{ sourceBalance }}%<input type="range" min="0" max="100" :value="sourceBalance" @input="updateConfig('project_ratio', Number(($event.target as HTMLInputElement).value) / 100)"/></label><label>题库 {{ 100 - sourceBalance }}%</label></div><p class="inline-note">目标时长仅作节奏参考，不强制结束。</p></div>
          <p v-if="step === 3 && practiceMode === 'resume' && config.mode === 'model'" class="inline-note">AI 规划会参考入选题干和少量复习笔记节选。</p>
          <details v-if="step === 3 && practiceMode === 'resume' && config.mode === 'model'" class="plan-memory">
            <summary>本次采用的记忆 · {{ memoryOptions.filter((item) => selectedMemoryIds.includes(item.id)).length }} / {{ memoryOptions.length }}</summary>
            <p class="inline-note">默认不采用历史记忆。可勾选与本次方向相关的条目，用于调整考察优先级。</p>
            <div class="source-actions">
              <button type="button" class="text-action" :disabled="loading || generating" @click="refreshMemories()">刷新记忆</button>
              <button type="button" class="text-action" :disabled="loading || generating || !memoryOptions.length" @click="selectMemories([])">全部排除</button>
              <button type="button" class="text-action" :disabled="loading || generating || !memoryOptions.length" @click="selectMemories(memoryOptions.map((item) => item.id))">全部采用</button>
            </div>
            <p v-if="!memoryOptions.length" class="inline-note">暂无已确认记忆。可在面试记录中查看和确认带证据的候选。</p>
            <article v-for="item in memoryOptions" :key="item.id">
              <label><input type="checkbox" :checked="selectedMemoryIds.includes(item.id)" :disabled="loading || generating" @change="selectMemories(toggle(item.id, selectedMemoryIds))" /> <strong>{{ item.topic_key }}</strong></label>
              <p>{{ item.statement }}</p>
              <blockquote v-for="quote in item.evidence" :key="`${quote.turn_id}:${quote.quote}`">{{ quote.quote }}</blockquote>
              <RouterLink v-if="item.session_id" :to="`/interviews/${item.session_id}`">查看来源场次 →</RouterLink>
            </article>
          </details>
          <footer class="step-footer"><button class="button button-outline" :disabled="step === 1" @click="step--">← 上一步</button><span>第 {{ step }} / 3 步</span><button v-if="step < 3" class="button button-primary" @click="nextStep()">继续 →</button><button v-else class="button button-primary" :disabled="generating || loading" @click="generate()">{{ generating ? '正在生成…' : '生成计划' }} ↗</button></footer>
          </fieldset>
        </template>
      </section>
    </div>
    <div v-if="loading || generating" class="busy-banner"><span class="spinner"></span>{{ notice || (generating ? '正在生成计划…' : '正在读取计划…') }}</div><div v-if="error || notice" class="toast" :class="{ 'toast-error': error }" role="status"><span>{{ error || notice }}</span><button @click="error = ''; notice = ''">×</button></div>
  </main>
</template>
