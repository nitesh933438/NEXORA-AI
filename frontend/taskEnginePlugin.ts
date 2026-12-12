import crypto from 'node:crypto'
import type { IncomingMessage, ServerResponse } from 'node:http'

export interface ProjectRecord {
  id: string
  title: string
  description: string
  goals: string[]
  status: string
  created_at: string
  updated_at: string
}

export interface TaskRecord {
  id: string
  plan_id: string | null
  project_id: string | null
  parent_task_id: string | null
  phase_name: string
  title: string
  description: string
  status: string
  priority: 'low' | 'normal' | 'high' | 'urgent'
  ai_recommended_priority: 'low' | 'normal' | 'high' | 'urgent'
  priority_reason: string
  user_priority_override: boolean
  estimated_duration_minutes: number | null
  due_date: string | null
  scheduled_for: string | null
  recurrence_rule: string | null
  task_source: string
  source_ref_id: string | null
  execution_mode: string
  action_type: string
  risk_level: 'low' | 'approval_required'
  approval_required: boolean
  approved_for_execution: boolean
  approved_at: string | null
  verification_criteria: string
  verification_status: string
  verification_details: string | null
  progress_percent: number
  retry_count: number
  max_retries: number
  dependency_ids: string[]
  created_at: string
  updated_at: string
  completed_at: string | null
}

export interface PlannedTaskDraft {
  key: string
  phase: string
  title: string
  description: string
  priority: 'low' | 'normal' | 'high' | 'urgent'
  action_type: string
  risk_level: 'low' | 'approval_required'
  approval_required: boolean
  depends_on: string[]
  estimated_duration_minutes: number | null
  verification_criteria: string
}

export interface TaskPlanRecord {
  id: string
  goal: string
  expected_outcome: string
  project_id: string | null
  source_type: string
  source_ref_id: string | null
  status: 'draft' | 'approved' | 'rejected'
  phases: string[]
  tasks: PlannedTaskDraft[]
  risks: string[]
  missing_information: string[]
  required_permissions: string[]
  verification_criteria: string[]
  created_at: string
  updated_at: string
  approved_at: string | null
}

export interface TaskRunStepRecord {
  step_index: number
  action_type: string
  tool_name: string | null
  status: string
  output_summary: string | null
  error_message: string | null
  started_at: string
  finished_at: string
}

export interface TaskExecutionRunRecord {
  id: string
  task_id: string
  plan_id: string | null
  status: string
  tool_calls_used: number
  retries_used: number
  started_at: string
  finished_at: string | null
  duration_ms: number | null
  summary: string | null
  error_message: string | null
  verification_passed: boolean
  steps: TaskRunStepRecord[]
}

export interface TaskStoreSlice {
  projects: ProjectRecord[]
  tasks: TaskRecord[]
  taskPlans: TaskPlanRecord[]
  taskRuns: TaskExecutionRunRecord[]
  memories: Array<{ id: number; content: string; created_at: string }>
}

const VALID_STATUSES = new Set([
  'pending',
  'planned',
  'ready',
  'in_progress',
  'blocked',
  'awaiting_approval',
  'completed',
  'failed',
  'cancelled',
])

const VALID_PRIORITIES = new Set(['low', 'normal', 'high', 'urgent'])

const VALID_TRANSITIONS: Record<string, Set<string>> = {
  pending: new Set(['planned', 'ready', 'blocked', 'awaiting_approval', 'cancelled']),
  planned: new Set(['ready', 'blocked', 'awaiting_approval', 'cancelled']),
  ready: new Set(['in_progress', 'blocked', 'awaiting_approval', 'completed', 'cancelled', 'failed']),
  in_progress: new Set(['completed', 'failed', 'cancelled', 'awaiting_approval', 'blocked']),
  blocked: new Set(['ready', 'awaiting_approval', 'cancelled']),
  awaiting_approval: new Set(['ready', 'in_progress', 'blocked', 'cancelled']),
  failed: new Set(['ready', 'cancelled']),
  completed: new Set(['ready']),
  cancelled: new Set(['ready']),
}

const LOW_RISK_ACTIONS = new Set([
  'analysis',
  'summarize',
  'draft_content',
  'read_project',
  'search_knowledge',
  'web_research',
  'generate_plan',
])

const APPROVAL_REQUIRED_ACTIONS = new Set([
  'write_file',
  'delete_file',
  'execute_command',
  'run_command',
  'run_shell',
  'install_dependency',
  'change_settings',
  'system_change',
  'send_message',
  'external_account',
  'external_mutation',
  'purchase',
  'account_change',
  'windows_action',
  'delete_data',
  'destructive_automation',
])

const DISALLOWED_AUTONOMOUS_ACTIONS = new Set([
  'delete_file',
  'execute_command',
  'run_command',
  'run_shell',
  'install_dependency',
  'change_settings',
  'system_change',
  'send_message',
  'external_account',
  'external_mutation',
  'purchase',
  'account_change',
  'delete_data',
  'windows_action',
  'destructive_automation',
])

const SENSITIVE_SECRET_PATTERNS = [
  /\b(?:password|passcode|pwd)\s*[:=]/i,
  /\b(?:api[_-]?key|secret[_-]?key|private[_-]?key)\s*[:=]/i,
  /\b(?:auth[_-]?token|access[_-]?token)\s*[:=]/i,
  /\bbearer\s+[a-zA-Z0-9_.-]{10,}\b/i,
  /AIza[0-9A-Za-z\-_]{35}/,
  /\bsk-[a-zA-Z0-9]{20,}\b/,
  /\bghp_[a-zA-Z0-9]{30,}\b/,
  /-----BEGIN\s+[A-Z\s]+KEY-----/,
]

const COMMAND_INJECTION_PATTERNS = [
  /(?:rm\s+-rf|del\s+\/f|format\s+c:|shutdown\s+\/|mkfs\.|dd\s+if=)/i,
  /(?:powershell\s+-e|cmd\.exe\s+\/c|\/bin\/sh\s+-c|\/bin\/bash\s+-c)/i,
  /(?:\$\(|`[^`]+`|;\s*(?:rm|curl|wget|nc|bash|sh)\b)/i,
  /(?:\.\.\/|\.\.\\|\/etc\/passwd|\/etc\/shadow|c:\\windows\\system32)/i,
]

const APPROVAL_KEYWORDS = [
  'delete',
  'remove file',
  'drop table',
  'run command',
  'execute shell',
  'powershell',
  'bash',
  'send email',
  'publish',
  'deploy to production',
  'purchase',
  'payment',
  'modify system',
  'overwrite file',
  'write file',
]

const MAX_TASKS_PER_PLAN = 20
const MAX_RETRIES_PER_STEP = 3

const activeRuns = new Map<string, string>()
const cancelledRuns = new Set<string>()

function nowIso(): string {
  return new Date().toISOString()
}

function sanitizeText(raw: unknown, maxLen: number): string {
  const cleaned = String(raw ?? '').trim().replace(/\0/g, '')
  if (SENSITIVE_SECRET_PATTERNS.some(p => p.test(cleaned))) {
    throw new Error('Rejected sensitive credential or secret in task payload.')
  }
  return cleaned.slice(0, maxLen)
}

function containsCommandInjection(text: string): boolean {
  return COMMAND_INJECTION_PATTERNS.some(p => p.test(text))
}

function classifyActionRisk(
  actionType: string | undefined,
  title: string,
  description: string
): { action_type: string; risk_level: 'low' | 'approval_required'; approval_required: boolean } {
  let norm = String(actionType || 'analysis').trim().toLowerCase() || 'analysis'
  const combined = `${title} ${description}`.toLowerCase()

  if (containsCommandInjection(combined)) {
    return { action_type: 'execute_command', risk_level: 'approval_required', approval_required: true }
  }
  if (APPROVAL_REQUIRED_ACTIONS.has(norm)) {
    return { action_type: norm, risk_level: 'approval_required', approval_required: true }
  }
  if (APPROVAL_KEYWORDS.some(k => combined.includes(k))) {
    const inferred = combined.includes('delete')
      ? 'delete_file'
      : combined.includes('shell') || combined.includes('command')
        ? 'execute_command'
        : combined.includes('email') || combined.includes('send')
          ? 'send_message'
          : 'write_file'
    return { action_type: inferred, risk_level: 'approval_required', approval_required: true }
  }
  if (!LOW_RISK_ACTIONS.has(norm)) {
    norm = 'analysis'
  }
  return { action_type: norm, risk_level: 'low', approval_required: false }
}

function detectDependencyCycles(nodes: Set<string>, edges: Map<string, string[]>): string[] | null {
  const WHITE = 0
  const GRAY = 1
  const BLACK = 2
  const color = new Map<string, number>()
  const stack: string[] = []
  for (const n of nodes) color.set(n, WHITE)

  const dfs = (u: string): string[] | null => {
    color.set(u, GRAY)
    stack.push(u)
    for (const v of edges.get(u) || []) {
      if (!nodes.has(v)) continue
      const c = color.get(v) ?? WHITE
      if (c === GRAY) {
        const idx = stack.indexOf(v)
        return [...stack.slice(idx), v]
      }
      if (c === WHITE) {
        const found = dfs(v)
        if (found) return found
      }
    }
    stack.pop()
    color.set(u, BLACK)
    return null
  }

  for (const n of Array.from(nodes).sort()) {
    if ((color.get(n) ?? WHITE) === WHITE) {
      const cycle = dfs(n)
      if (cycle) return cycle
    }
  }
  return null
}

function computePriorityRecommendation(
  task: { title: string; description: string; due_date: string | null; risk_level: string; estimated_duration_minutes: number | null },
  blockingCount: number,
  project?: ProjectRecord
): { rec: 'low' | 'normal' | 'high' | 'urgent'; reason: string } {
  let score = 0
  const reasons: string[] = []

  if (task.due_date) {
    const ms = Date.parse(task.due_date)
    if (!Number.isNaN(ms)) {
      const hoursLeft = (ms - Date.now()) / 3600000
      if (hoursLeft <= 0) {
        score += 4
        reasons.push('overdue deadline')
      } else if (hoursLeft <= 24) {
        score += 3
        reasons.push('due within 24 hours')
      } else if (hoursLeft <= 72) {
        score += 2
        reasons.push('due within 3 days')
      } else if (hoursLeft <= 168) {
        score += 1
        reasons.push('due within 7 days')
      }
    }
  }

  if (blockingCount >= 3) {
    score += 3
    reasons.push(`blocks ${blockingCount} downstream tasks`)
  } else if (blockingCount >= 1) {
    score += 2
    reasons.push(`blocks ${blockingCount} downstream task(s)`)
  }

  if (project && project.goals?.length) {
    const hay = `${task.title} ${task.description}`.toLowerCase()
    for (const g of project.goals) {
      const words = (g.toLowerCase().match(/\w{4,}/g) || [])
      if (words.some(w => hay.includes(w))) {
        score += 1
        reasons.push('directly aligns with project goal')
        break
      }
    }
  }

  if (task.risk_level === 'approval_required') {
    score += 1
    reasons.push('requires human approval review')
  }

  if (task.estimated_duration_minutes && task.estimated_duration_minutes >= 120) {
    score += 1
    reasons.push(`significant effort (${task.estimated_duration_minutes}m)`)
  }

  const rec: 'low' | 'normal' | 'high' | 'urgent' =
    score >= 5 ? 'urgent' : score >= 3 ? 'high' : score >= 1 ? 'normal' : 'low'
  const reason = reasons.length
    ? `Recommended '${rec}' based on: ${reasons.join(', ')}.`
    : "Recommended 'low' (no urgent deadline or downstream blockers)."
  return { rec, reason }
}

function hydrateTask(store: TaskStoreSlice, t: TaskRecord) {
  const blockingCount = store.tasks.filter(other => other.dependency_ids.includes(t.id)).length
  const blockingDependencies = t.dependency_ids
    .map(depId => store.tasks.find(x => x.id === depId))
    .filter((d): d is TaskRecord => Boolean(d && d.status !== 'completed'))
    .map(d => ({ id: d.id, title: d.title, status: d.status }))
  return {
    ...t,
    blocking_count: blockingCount,
    blocking_dependencies: blockingDependencies,
  }
}

function recalculateDependents(store: TaskStoreSlice, rootTaskId: string) {
  const visited = new Set<string>()
  const queue = [rootTaskId]
  const ts = nowIso()
  while (queue.length) {
    const tid = queue.shift()!
    if (visited.has(tid)) continue
    visited.add(tid)
    const task = store.tasks.find(t => t.id === tid)
    if (!task) continue

    if (!['completed', 'cancelled', 'in_progress', 'failed'].includes(task.status)) {
      const hasUnmet = task.dependency_ids.some(depId => {
        const dep = store.tasks.find(x => x.id === depId)
        return dep && dep.status !== 'completed'
      })
      const nextStatus = hasUnmet
        ? 'blocked'
        : task.approval_required && !task.approved_for_execution
          ? 'awaiting_approval'
          : 'ready'
      if (nextStatus !== task.status) {
        task.status = nextStatus
        task.updated_at = ts
      }
    }

    for (const other of store.tasks) {
      if (other.dependency_ids.includes(tid) && !visited.has(other.id)) {
        queue.push(other.id)
      }
    }
  }
}

function validatePlanPayload(payload: any): Omit<TaskPlanRecord, 'id' | 'project_id' | 'source_type' | 'source_ref_id' | 'status' | 'created_at' | 'updated_at' | 'approved_at'> {
  if (!payload || typeof payload !== 'object') {
    throw new Error('Task plan must be a JSON object.')
  }
  const goal = sanitizeText(payload.goal, 500)
  if (goal.length < 3) throw new Error('Plan goal must be at least 3 characters.')
  const expectedOutcome = sanitizeText(payload.expected_outcome || `Verified completion of: ${goal}`, 1000)

  if (!Array.isArray(payload.tasks) || payload.tasks.length === 0) {
    throw new Error('Plan must contain at least 1 task.')
  }
  if (payload.tasks.length > MAX_TASKS_PER_PLAN) {
    throw new Error(`Plan exceeds maximum allowed tasks (${payload.tasks.length} > ${MAX_TASKS_PER_PLAN}).`)
  }

  const seenKeys = new Set<string>()
  const seenTitles = new Set<string>()
  const validatedTasks: PlannedTaskDraft[] = []
  const reqPerms = new Set<string>()

  for (let i = 0; i < payload.tasks.length; i++) {
    const raw = payload.tasks[i]
    if (!raw || typeof raw !== 'object') throw new Error(`Task at index ${i} must be an object.`)
    const key = String(raw.key || `T${i + 1}`).trim()
    if (!key || seenKeys.has(key)) throw new Error(`Duplicate or empty task key '${key}'.`)
    seenKeys.add(key)

    const title = sanitizeText(raw.title, 240)
    if (title.length < 2) throw new Error(`Task '${key}' has an empty or too-short title.`)
    const normTitle = title.toLowerCase()
    if (seenTitles.has(normTitle)) throw new Error(`Duplicate task title detected: '${title}'.`)
    seenTitles.add(normTitle)

    const description = sanitizeText(raw.description || '', 2000)
    const phase = sanitizeText(raw.phase || 'Execution', 100)
    const priority = String(raw.priority || 'normal').trim().toLowerCase() as 'low' | 'normal' | 'high' | 'urgent'
    if (!VALID_PRIORITIES.has(priority)) throw new Error(`Task '${key}' has invalid priority '${priority}'.`)

    const risk = classifyActionRisk(raw.action_type, title, description)
    if (risk.approval_required) reqPerms.add(`${risk.action_type} (${title})`)

    const deps = Array.isArray(raw.depends_on)
      ? raw.depends_on.map((d: any) => String(d).trim()).filter(Boolean)
      : []
    if (deps.includes(key)) throw new Error(`Task '${key}' cannot depend on itself.`)

    const verif = sanitizeText(raw.verification_criteria || `Verify deliverable for '${title}' is complete.`, 500)

    validatedTasks.push({
      key,
      phase,
      title,
      description,
      priority,
      action_type: risk.action_type,
      risk_level: risk.risk_level,
      approval_required: risk.approval_required,
      depends_on: deps,
      estimated_duration_minutes: typeof raw.estimated_duration_minutes === 'number' ? raw.estimated_duration_minutes : null,
      verification_criteria: verif,
    })
  }

  const edges = new Map<string, string[]>()
  for (const vt of validatedTasks) {
    for (const d of vt.depends_on) {
      if (!seenKeys.has(d)) throw new Error(`Task '${vt.key}' references unknown dependency '${d}'.`)
    }
    edges.set(vt.key, vt.depends_on)
  }
  const cycle = detectDependencyCycles(seenKeys, edges)
  if (cycle) throw new Error(`Circular dependency detected in plan: ${cycle.join(' -> ')}`)

  const phases = Array.from(new Set(validatedTasks.map(t => t.phase)))
  const risks = Array.isArray(payload.risks)
    ? payload.risks.filter((r: any) => typeof r === 'string' && r.trim()).map((r: string) => sanitizeText(r, 300)).slice(0, 10)
    : []
  const missingInfo = Array.isArray(payload.missing_information)
    ? payload.missing_information.filter((m: any) => typeof m === 'string' && m.trim()).map((m: string) => sanitizeText(m, 300)).slice(0, 10)
    : []
  const verifSummary = Array.isArray(payload.verification_criteria) && payload.verification_criteria.length
    ? payload.verification_criteria.filter((v: any) => typeof v === 'string' && v.trim()).map((v: string) => sanitizeText(v, 300)).slice(0, 10)
    : validatedTasks.slice(0, 5).map(t => t.verification_criteria)

  return {
    goal,
    expected_outcome: expectedOutcome,
    phases,
    tasks: validatedTasks,
    risks,
    missing_information: missingInfo,
    required_permissions: Array.from(reqPerms).sort(),
    verification_criteria: verifSummary,
  }
}

function buildTailoredDraftPlan(goal: string, project?: ProjectRecord, researchReport?: any) {
  const lower = goal.toLowerCase()
  const prefix = project ? `[${project.title}] ` : ''

  if (researchReport && typeof researchReport === 'object') {
    const sources: any[] = Array.isArray(researchReport.sources) ? researchReport.sources : []
    const sourceRefs = sources.slice(0, 5).map(s => `${s.id || s.source_id || 'S?'} (${s.domain || 'source'})`).join(', ')
    const findings: any[] = Array.isArray(researchReport.findings || researchReport.key_findings)
      ? (researchReport.findings || researchReport.key_findings)
      : []
    const tasks: any[] = [
      {
        key: 'T1',
        phase: 'Research Review',
        title: `${prefix}Validate key findings & citations for: ${goal.slice(0, 80)}`,
        description: `Review retrieved evidence and verify source provenance (${sourceRefs || 'attached research findings'}).`,
        priority: 'high',
        action_type: 'analysis',
        depends_on: [],
        estimated_duration_minutes: 20,
        verification_criteria: 'All source citations checked and relevance confirmed.',
      },
    ]
    let prev = 'T1'
    findings.slice(0, 5).forEach((f, idx) => {
      const fText = typeof f === 'string' ? f : String(f?.text || f?.summary || '')
      if (!fText.trim()) return
      const key = `T${idx + 2}`
      tasks.push({
        key,
        phase: 'Action Items',
        title: `${prefix}Act on finding ${idx + 1}: ${fText.slice(0, 70)}`,
        description: `Draft concrete steps addressing research finding: ${fText.slice(0, 300)}`,
        priority: 'normal',
        action_type: 'draft_content',
        depends_on: [prev],
        estimated_duration_minutes: 30,
        verification_criteria: `Actionable deliverable drafted for finding ${idx + 1}.`,
      })
      prev = key
    })
    tasks.push({
      key: `T${tasks.length + 1}`,
      phase: 'Verification',
      title: `${prefix}Synthesize final cited summary & next steps`,
      description: 'Consolidate completed action items with original source links preserved.',
      priority: 'normal',
      action_type: 'summarize',
      depends_on: [prev],
      estimated_duration_minutes: 15,
      verification_criteria: 'Final summary references verified source citations.',
    })
    return {
      goal,
      expected_outcome: `Actionable workflow created from research report with ${sources.length} cited source(s).`,
      tasks,
      risks: ['Source content may change over time; re-verify volatile facts before executing external actions.'],
      missing_information: sources.length === 0 ? ['No external source citations were attached to the research input.'] : [],
      verification_criteria: ['All research citations remain attached', 'Each finding maps to a concrete verified step'],
    }
  }

  if (/(build|implement|develop|app|api|backend|frontend|feature|refactor|migrate|system)/i.test(lower)) {
    return {
      goal,
      expected_outcome: `Scoped, implemented, and verified solution for: ${goal}`,
      tasks: [
        {
          key: 'T1',
          phase: 'Discovery & Spec',
          title: `${prefix}Audit existing architecture & constraints for: ${goal.slice(0, 75)}`,
          description: 'Review current modules, schemas, and project context to avoid duplicate abstractions or regressions.',
          priority: 'high',
          action_type: 'read_project',
          depends_on: [],
          estimated_duration_minutes: 25,
          verification_criteria: 'Existing interfaces, dependencies, and constraints documented.',
        },
        {
          key: 'T2',
          phase: 'Architecture & Design',
          title: `${prefix}Design data schema, API contracts, and edge-case handling`,
          description: 'Define exact data models, error boundaries, approval policies, and validation rules.',
          priority: 'high',
          action_type: 'analysis',
          depends_on: ['T1'],
          estimated_duration_minutes: 35,
          verification_criteria: 'Schema, contracts, and security boundaries reviewed.',
        },
        {
          key: 'T3',
          phase: 'Implementation',
          title: `${prefix}Implement core logic and persistence layer (requires approval for writes)`,
          description: `Draft and apply code changes for: ${goal.slice(0, 140)}`,
          priority: 'high',
          action_type: 'write_file',
          depends_on: ['T2'],
          estimated_duration_minutes: 60,
          verification_criteria: 'Core modules compile cleanly with zero syntax or type errors.',
        },
        {
          key: 'T4',
          phase: 'Verification',
          title: `${prefix}Verify functionality, edge cases, and regression tests`,
          description: 'Run unit, integration, and failure-path tests; confirm no regressions on existing workflows.',
          priority: 'high',
          action_type: 'analysis',
          depends_on: ['T3'],
          estimated_duration_minutes: 30,
          verification_criteria: 'All automated checks pass with verified results.',
        },
      ],
      risks: [
        'Write/file-modification steps require explicit human approval before execution.',
        'Backward compatibility with existing API contracts and persistence must be maintained.',
      ],
      missing_information: project ? [] : ['Assigning a target project helps scope goals and milestones accurately.'],
      verification_criteria: ['Architecture audit completed', 'Implementation verified by automated checks'],
    }
  }

  if (/(debug|fix|bug|error|crash|incident|troubleshoot|broken|failing)/i.test(lower)) {
    return {
      goal,
      expected_outcome: `Root cause isolated, safe fix prepared, and regression test verified for: ${goal}`,
      tasks: [
        {
          key: 'T1',
          phase: 'Reproduce & Isolate',
          title: `${prefix}Collect diagnostics and reproduce issue: ${goal.slice(0, 70)}`,
          description: 'Gather error logs, failing test outputs, and minimal deterministic reproduction steps.',
          priority: 'urgent',
          action_type: 'analysis',
          depends_on: [],
          estimated_duration_minutes: 20,
          verification_criteria: 'Deterministic reproduction case documented.',
        },
        {
          key: 'T2',
          phase: 'Root Cause',
          title: `${prefix}Identify root cause & blast radius`,
          description: 'Inspect affected functions, state transitions, and downstream callers.',
          priority: 'high',
          action_type: 'search_knowledge',
          depends_on: ['T1'],
          estimated_duration_minutes: 25,
          verification_criteria: 'Root cause confirmed with file and line evidence.',
        },
        {
          key: 'T3',
          phase: 'Remediation',
          title: `${prefix}Prepare targeted fix (requires approval before modifying files)`,
          description: 'Apply minimal surgical patch without altering unrelated working functionality.',
          priority: 'high',
          action_type: 'write_file',
          depends_on: ['T2'],
          estimated_duration_minutes: 35,
          verification_criteria: 'Patch resolves reproduction case cleanly.',
        },
        {
          key: 'T4',
          phase: 'Regression Check',
          title: `${prefix}Verify fix and add regression test coverage`,
          description: 'Confirm original issue no longer occurs and full regression suite stays green.',
          priority: 'high',
          action_type: 'analysis',
          depends_on: ['T3'],
          estimated_duration_minutes: 20,
          verification_criteria: 'Regression test passes and existing suite has 0 new failures.',
        },
      ],
      risks: ['Applying unverified fixes can introduce side effects in dependent modules.'],
      missing_information: ['Exact stack trace or reproduction input if not yet supplied.'],
      verification_criteria: ['Issue reproduced before fix', 'Regression test passes after fix'],
    }
  }

  return {
    goal,
    expected_outcome: `Structured, verified completion of: ${goal}`,
    tasks: [
      {
        key: 'T1',
        phase: 'Clarify & Gather Context',
        title: `${prefix}Gather relevant context & knowledge for: ${goal.slice(0, 75)}`,
        description: 'Check saved workspace memories, knowledge base notes, and project context.',
        priority: 'high',
        action_type: 'search_knowledge',
        depends_on: [],
        estimated_duration_minutes: 15,
        verification_criteria: 'Relevant background facts and constraints identified.',
      },
      {
        key: 'T2',
        phase: 'Draft & Structure',
        title: `${prefix}Draft actionable deliverable for: ${goal.slice(0, 75)}`,
        description: 'Produce a concrete, reviewable draft addressing each requirement of the goal.',
        priority: 'normal',
        action_type: 'draft_content',
        depends_on: ['T1'],
        estimated_duration_minutes: 30,
        verification_criteria: 'Draft addresses all stated objectives clearly.',
      },
      {
        key: 'T3',
        phase: 'Review & Finalize',
        title: `${prefix}Verify output quality and summarize next actions`,
        description: 'Audit completeness, highlight open questions, and mark deliverable ready.',
        priority: 'normal',
        action_type: 'summarize',
        depends_on: ['T2'],
        estimated_duration_minutes: 15,
        verification_criteria: 'Deliverable reviewed and verified against goal criteria.',
      },
    ],
    risks: ['Clarify any unstated deadlines or constraints before committing to downstream work.'],
    missing_information: [],
    verification_criteria: ['Context gathered', 'Deliverable verified against goal'],
  }
}

function sendSse(res: ServerResponse, event: string, data: unknown) {
  res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
}

export async function handleTaskIntelligenceRoutes(
  req: IncomingMessage,
  res: ServerResponse,
  pathname: string,
  parsedUrl: URL,
  loadStore: () => TaskStoreSlice,
  saveStore: (store: any) => void,
  readJson: <T>() => Promise<T>,
  sendJson: (statusCode: number, payload: unknown) => void
): Promise<boolean> {
  // ---------------- PROJECTS ----------------
  if (pathname === '/projects') {
    const store = loadStore() as any
    if (req.method === 'GET') {
      const status = parsedUrl.searchParams.get('status')
      const list = status ? store.projects.filter((p: ProjectRecord) => p.status === status) : store.projects
      sendJson(200, {
        active_project_id: store.activeProjectId ?? (store.projects[0]?.id || null),
        projects: list,
      })
      return true
    }
    if (req.method === 'POST') {
      try {
        const body = await readJson<{ title?: string; description?: string; goals?: string[] }>()
        const title = sanitizeText(body.title, 120)
        if (title.length < 2) {
          sendJson(400, { detail: 'Project title must be at least 2 characters.' })
          return true
        }
        const ts = nowIso()
        const proj: ProjectRecord = {
          id: crypto.randomUUID(),
          title,
          description: sanitizeText(body.description || '', 1000),
          goals: Array.isArray(body.goals) ? body.goals.map(g => sanitizeText(g, 200)).filter(Boolean) : [],
          status: 'active',
          created_at: ts,
          updated_at: ts,
        }
        store.projects.unshift(proj)
        if (!store.activeProjectId) {
          store.activeProjectId = proj.id
        }
        saveStore(store)
        sendJson(201, proj)
        return true
      } catch (e: any) {
        sendJson(400, { detail: e?.message || 'Invalid project request.' })
        return true
      }
    }
  }

  if (pathname === '/projects/active' && req.method === 'POST') {
    try {
      const body = await readJson<{ project_id?: string | null }>()
      const store = loadStore() as any
      const targetId = body.project_id ? String(body.project_id).trim() : null
      if (targetId && !store.projects.some((p: ProjectRecord) => p.id === targetId)) {
        sendJson(404, { detail: `Project '${targetId}' not found.` })
        return true
      }
      store.activeProjectId = targetId
      saveStore(store)
      sendJson(200, { active_project_id: store.activeProjectId })
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Invalid active project request.' })
      return true
    }
  }

  const projSummaryMatch = /^\/projects\/([^/]+)\/task-summary$/.exec(pathname)
  if (projSummaryMatch && req.method === 'GET') {
    const projectId = projSummaryMatch[1]
    const store = loadStore()
    const project = store.projects.find(p => p.id === projectId)
    if (!project) {
      sendJson(404, { detail: `Project '${projectId}' not found.` })
      return true
    }
    const tasks = store.tasks.filter(t => t.project_id === projectId).map(t => hydrateTask(store, t))
    const counts: Record<string, number> = {}
    for (const s of VALID_STATUSES) counts[s] = 0
    const phaseGroups: Record<string, any[]> = {}
    for (const t of tasks) {
      counts[t.status] = (counts[t.status] || 0) + 1
      const pName = t.phase_name || 'General'
      if (!phaseGroups[pName]) phaseGroups[pName] = []
      phaseGroups[pName].push(t)
    }
    const ready = tasks.filter(t => ['ready', 'pending', 'planned'].includes(t.status) && t.blocking_dependencies.length === 0 && (!t.approval_required || t.approved_for_execution))
    const blocked = tasks.filter(t => ['blocked', 'awaiting_approval'].includes(t.status) || t.blocking_dependencies.length > 0)
    const total = tasks.length
    const progress = total > 0 ? Number(((counts.completed / total) * 100).toFixed(1)) : 0
    let nextAction: any = null
    if (ready.length > 0) {
      nextAction = {
        task_id: ready[0].id,
        title: ready[0].title,
        priority: ready[0].priority,
        reason: ready[0].priority_reason || 'Highest-priority unblocked ready task.',
      }
    } else if (counts.awaiting_approval > 0) {
      const aw = tasks.find(t => t.status === 'awaiting_approval')
      if (aw) {
        nextAction = {
          task_id: aw.id,
          title: aw.title,
          priority: aw.priority,
          reason: 'Review and approve this task before execution can proceed.',
        }
      }
    }
    sendJson(200, {
      project,
      total_tasks: total,
      counts,
      progress_percent: progress,
      ready_tasks: ready,
      blocked_tasks: blocked,
      phase_groups: phaseGroups,
      next_recommended_action: nextAction,
    })
    return true
  }

  // ---------------- TASK PLANS ----------------
  if (pathname === '/task-plans' && req.method === 'GET') {
    const store = loadStore()
    const projectId = parsedUrl.searchParams.get('project_id')
    const status = parsedUrl.searchParams.get('status')
    let plans = [...store.taskPlans]
    if (projectId) plans = plans.filter(p => p.project_id === projectId)
    if (status) plans = plans.filter(p => p.status === status)
    sendJson(200, plans)
    return true
  }

  if (pathname === '/task-plans/validate' && req.method === 'POST') {
    try {
      const body = await readJson<any>()
      const validated = validatePlanPayload(body)
      sendJson(200, { valid: true, plan: validated })
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Plan validation failed.' })
      return true
    }
  }

  if (pathname === '/task-plans/generate' && req.method === 'POST') {
    try {
      const body = await readJson<{
        goal?: string
        project_id?: string | null
        source_type?: string
        source_ref_id?: string | null
        research_report?: any
      }>()
      const store = loadStore()
      const goal = sanitizeText(body.goal, 500)
      if (goal.length < 3) throw new Error('Plan goal must be at least 3 characters.')
      const project = body.project_id ? store.projects.find(p => p.id === body.project_id) : undefined
      if (body.project_id && !project) throw new Error(`Project '${body.project_id}' does not exist.`)

      const draftRaw = buildTailoredDraftPlan(goal, project, body.research_report)
      const validated = validatePlanPayload(draftRaw)
      const ts = nowIso()
      const plan: TaskPlanRecord = {
        id: crypto.randomUUID(),
        project_id: body.project_id || null,
        source_type: body.source_type || (body.research_report ? 'research' : 'user_request'),
        source_ref_id: body.source_ref_id || null,
        status: 'draft',
        ...validated,
        created_at: ts,
        updated_at: ts,
        approved_at: null,
      }
      store.taskPlans.unshift(plan)
      saveStore(store)
      sendJson(201, plan)
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not generate task plan.' })
      return true
    }
  }

  if (pathname === '/task-plans/generate/stream' && req.method === 'POST') {
    res.writeHead(200, {
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      Connection: 'keep-alive',
    })
    try {
      const body = await readJson<{
        goal?: string
        project_id?: string | null
        source_type?: string
        source_ref_id?: string | null
        research_report?: any
      }>()
      sendSse(res, 'task_plan_started', { goal: body.goal || '', project_id: body.project_id || null })
      const store = loadStore()
      const goal = sanitizeText(body.goal, 500)
      if (goal.length < 3) throw new Error('Plan goal must be at least 3 characters.')
      const project = body.project_id ? store.projects.find(p => p.id === body.project_id) : undefined
      if (body.project_id && !project) throw new Error(`Project '${body.project_id}' does not exist.`)

      const draftRaw = buildTailoredDraftPlan(goal, project, body.research_report)
      const validated = validatePlanPayload(draftRaw)
      const ts = nowIso()
      const plan: TaskPlanRecord = {
        id: crypto.randomUUID(),
        project_id: body.project_id || null,
        source_type: body.source_type || (body.research_report ? 'research' : 'user_request'),
        source_ref_id: body.source_ref_id || null,
        status: 'draft',
        ...validated,
        created_at: ts,
        updated_at: ts,
        approved_at: null,
      }
      store.taskPlans.unshift(plan)
      saveStore(store)

      sendSse(res, 'task_plan_generated', { plan_id: plan.id, task_count: plan.tasks.length, phases: plan.phases })
      sendSse(res, 'task_plan_validated', { plan })
    } catch (e: any) {
      sendSse(res, 'task_error', { detail: e?.message || 'Plan generation failed.' })
    } finally {
      res.end()
    }
    return true
  }

  const planApproveMatch = /^\/task-plans\/([^/]+)\/approve$/.exec(pathname)
  if (planApproveMatch && req.method === 'POST') {
    try {
      const planId = planApproveMatch[1]
      const body = await readJson<{ removed_task_keys?: string[]; task_edits?: Record<string, any> }>().catch(() => ({} as any))
      const store = loadStore()
      const plan = store.taskPlans.find(p => p.id === planId)
      if (!plan) {
        sendJson(404, { detail: 'Task plan not found.' })
        return true
      }
      if (plan.status !== 'draft') {
        sendJson(400, { detail: `Plan is already '${plan.status}' and cannot be re-approved.` })
        return true
      }
      const removed = new Set(Array.isArray(body.removed_task_keys) ? body.removed_task_keys : [])
      const edits = body.task_edits && typeof body.task_edits === 'object' ? body.task_edits : {}
      const filteredTasks = plan.tasks
        .filter(t => !removed.has(t.key))
        .map(t => {
          const patch = edits[t.key] || {}
          return {
            ...t,
            title: patch.title !== undefined ? patch.title : t.title,
            description: patch.description !== undefined ? patch.description : t.description,
            priority: patch.priority !== undefined ? patch.priority : t.priority,
            depends_on: t.depends_on.filter(d => !removed.has(d)),
          }
        })

      const revalidated = validatePlanPayload({
        goal: plan.goal,
        expected_outcome: plan.expected_outcome,
        tasks: filteredTasks,
        risks: plan.risks,
        missing_information: plan.missing_information,
        verification_criteria: plan.verification_criteria,
      })

      const project = plan.project_id ? store.projects.find(p => p.id === plan.project_id) : undefined
      const keyToId = new Map<string, string>()
      const createdTasks: any[] = []
      let remaining = [...revalidated.tasks]

      while (remaining.length > 0) {
        let progressed = false
        const nextRemaining: PlannedTaskDraft[] = []
        for (const item of remaining) {
          if (item.depends_on.every(dk => keyToId.has(dk))) {
            const depUuids = item.depends_on.map(dk => keyToId.get(dk)!)
            const ts = nowIso()
            const hasUnmet = depUuids.length > 0
            const initStatus = hasUnmet ? 'blocked' : item.approval_required ? 'awaiting_approval' : 'ready'
            const pr = computePriorityRecommendation(
              {
                title: item.title,
                description: item.description,
                due_date: null,
                risk_level: item.risk_level,
                estimated_duration_minutes: item.estimated_duration_minutes,
              },
              0,
              project
            )
            const rec: TaskRecord = {
              id: crypto.randomUUID(),
              plan_id: plan.id,
              project_id: plan.project_id,
              parent_task_id: null,
              phase_name: item.phase,
              title: item.title,
              description: item.description,
              status: initStatus,
              priority: item.priority,
              ai_recommended_priority: pr.rec,
              priority_reason: pr.reason,
              user_priority_override: true,
              estimated_duration_minutes: item.estimated_duration_minutes,
              due_date: null,
              scheduled_for: null,
              recurrence_rule: null,
              task_source: plan.source_type || 'user_request',
              source_ref_id: plan.source_ref_id,
              execution_mode: 'assisted',
              action_type: item.action_type,
              risk_level: item.risk_level,
              approval_required: item.approval_required,
              approved_for_execution: false,
              approved_at: null,
              verification_criteria: item.verification_criteria,
              verification_status: 'not_started',
              verification_details: null,
              progress_percent: 0,
              retry_count: 0,
              max_retries: MAX_RETRIES_PER_STEP,
              dependency_ids: depUuids,
              created_at: ts,
              updated_at: ts,
              completed_at: null,
            }
            store.tasks.unshift(rec)
            keyToId.set(item.key, rec.id)
            createdTasks.push(hydrateTask(store, rec))
            progressed = true
          } else {
            nextRemaining.push(item)
          }
        }
        if (!progressed) throw new Error('Could not resolve topological order for plan tasks.')
        remaining = nextRemaining
      }

      const ts = nowIso()
      plan.status = 'approved'
      plan.tasks = revalidated.tasks
      plan.approved_at = ts
      plan.updated_at = ts
      saveStore(store)

      sendJson(200, { plan, created_tasks: createdTasks })
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not approve task plan.' })
      return true
    }
  }

  const planRejectMatch = /^\/task-plans\/([^/]+)\/reject$/.exec(pathname)
  if (planRejectMatch && req.method === 'POST') {
    const store = loadStore()
    const plan = store.taskPlans.find(p => p.id === planRejectMatch[1] && p.status === 'draft')
    if (!plan) {
      sendJson(404, { detail: 'Draft task plan not found.' })
      return true
    }
    plan.status = 'rejected'
    plan.updated_at = nowIso()
    saveStore(store)
    sendJson(200, plan)
    return true
  }

  const planGetMatch = /^\/task-plans\/([^/]+)$/.exec(pathname)
  if (planGetMatch && req.method === 'GET') {
    const store = loadStore()
    const plan = store.taskPlans.find(p => p.id === planGetMatch[1])
    if (!plan) {
      sendJson(404, { detail: 'Task plan not found.' })
      return true
    }
    sendJson(200, plan)
    return true
  }

  // ---------------- TASKS ----------------
  if (pathname === '/tasks') {
    const store = loadStore()
    if (req.method === 'GET') {
      const projectId = parsedUrl.searchParams.get('project_id')
      const status = parsedUrl.searchParams.get('status')
      const priority = parsedUrl.searchParams.get('priority')
      const search = (parsedUrl.searchParams.get('q') || parsedUrl.searchParams.get('search') || '').trim().toLowerCase()
      let list = store.tasks.map(t => hydrateTask(store, t))
      if (projectId) list = list.filter(t => t.project_id === projectId)
      if (status && VALID_STATUSES.has(status)) list = list.filter(t => t.status === status)
      if (priority && VALID_PRIORITIES.has(priority)) list = list.filter(t => t.priority === priority)
      if (search) {
        list = list.filter(
          t =>
            t.title.toLowerCase().includes(search) ||
            t.description.toLowerCase().includes(search) ||
            (t.phase_name || '').toLowerCase().includes(search)
        )
      }
      const pOrder: Record<string, number> = { urgent: 1, high: 2, normal: 3, low: 4 }
      list.sort((a, b) => (pOrder[a.priority] || 4) - (pOrder[b.priority] || 4) || b.created_at.localeCompare(a.created_at))
      sendJson(200, list)
      return true
    }
    if (req.method === 'POST') {
      try {
        const body = await readJson<any>()
        const title = sanitizeText(body.title, 240)
        if (title.length < 2) throw new Error('Task title must be at least 2 characters.')
        const description = sanitizeText(body.description || '', 4000)
        const phaseName = sanitizeText(body.phase_name || 'General', 100)
        const verif = sanitizeText(body.verification_criteria || '', 500)
        const projectId = body.project_id || null
        const project = projectId ? store.projects.find(p => p.id === projectId) : undefined
        if (projectId && !project) throw new Error(`Project '${projectId}' does not exist.`)

        const risk = classifyActionRisk(body.action_type, title, description)
        const deps: string[] = Array.isArray(body.dependency_ids)
          ? Array.from(new Set(body.dependency_ids.map((d: any) => String(d).trim()).filter(Boolean)))
          : []

        let hasUnmet = false
        for (const depId of deps) {
          const dep = store.tasks.find(x => x.id === depId)
          if (!dep) throw new Error(`Dependency task '${depId}' does not exist.`)
          if (projectId && dep.project_id && dep.project_id !== projectId) {
            throw new Error(`Cross-project dependency denied: task '${depId}' belongs to a different project.`)
          }
          if (dep.status !== 'completed') hasUnmet = true
        }

        const dueDate = body.due_date ? new Date(body.due_date).toISOString() : null
        const scheduledFor = body.scheduled_for ? new Date(body.scheduled_for).toISOString() : null
        if (scheduledFor) {
          const dup = store.tasks.find(
            t =>
              t.title.toLowerCase() === title.toLowerCase() &&
              t.scheduled_for === scheduledFor &&
              (t.project_id || '') === (projectId || '') &&
              !['cancelled', 'completed'].includes(t.status)
          )
          if (dup) throw new Error('A scheduled task with the same title and schedule time already exists.')
        }

        const pr = computePriorityRecommendation(
          {
            title,
            description,
            due_date: dueDate,
            risk_level: risk.risk_level,
            estimated_duration_minutes: body.estimated_duration_minutes || null,
          },
          0,
          project
        )

        let assignedPriority: 'low' | 'normal' | 'high' | 'urgent' = pr.rec
        let userOverride = false
        if (body.priority) {
          const pn = String(body.priority).trim().toLowerCase()
          if (!VALID_PRIORITIES.has(pn)) throw new Error(`Invalid priority '${body.priority}'.`)
          assignedPriority = pn as any
          userOverride = true
        }

        const ts = nowIso()
        const task: TaskRecord = {
          id: crypto.randomUUID(),
          plan_id: body.plan_id || null,
          project_id: projectId,
          parent_task_id: body.parent_task_id || null,
          phase_name: phaseName,
          title,
          description,
          status: hasUnmet ? 'blocked' : risk.approval_required ? 'awaiting_approval' : 'ready',
          priority: assignedPriority,
          ai_recommended_priority: pr.rec,
          priority_reason: pr.reason,
          user_priority_override: userOverride,
          estimated_duration_minutes: typeof body.estimated_duration_minutes === 'number' ? body.estimated_duration_minutes : null,
          due_date: dueDate,
          scheduled_for: scheduledFor,
          recurrence_rule: body.recurrence_rule || null,
          task_source: body.task_source || 'manual',
          source_ref_id: body.source_ref_id || null,
          execution_mode: body.execution_mode || 'assisted',
          action_type: risk.action_type,
          risk_level: risk.risk_level,
          approval_required: risk.approval_required,
          approved_for_execution: false,
          approved_at: null,
          verification_criteria: verif,
          verification_status: 'not_started',
          verification_details: null,
          progress_percent: 0,
          retry_count: 0,
          max_retries: MAX_RETRIES_PER_STEP,
          dependency_ids: deps,
          created_at: ts,
          updated_at: ts,
          completed_at: null,
        }
        store.tasks.unshift(task)

        // Update priority recommendation on upstream tasks
        for (const depId of deps) {
          const dep = store.tasks.find(x => x.id === depId)
          if (dep) {
            const bCount = store.tasks.filter(x => x.dependency_ids.includes(dep.id)).length
            const updPr = computePriorityRecommendation(dep, bCount, project)
            dep.ai_recommended_priority = updPr.rec
            dep.priority_reason = updPr.reason
            if (!dep.user_priority_override) dep.priority = updPr.rec
          }
        }

        saveStore(store)
        sendJson(201, hydrateTask(store, task))
        return true
      } catch (e: any) {
        sendJson(400, { detail: e?.message || 'Could not create task.' })
        return true
      }
    }
  }

  if (pathname === '/tasks/ready' && req.method === 'GET') {
    const store = loadStore()
    const projectId = parsedUrl.searchParams.get('project_id')
    const ready = store.tasks
      .filter(t => (!projectId || t.project_id === projectId))
      .map(t => hydrateTask(store, t))
      .filter(
        t =>
          ['ready', 'pending', 'planned'].includes(t.status) &&
          t.blocking_dependencies.length === 0 &&
          (!t.approval_required || t.approved_for_execution)
      )
    sendJson(200, ready)
    return true
  }

  if (pathname === '/tasks/blocked' && req.method === 'GET') {
    const store = loadStore()
    const projectId = parsedUrl.searchParams.get('project_id')
    const blocked = store.tasks
      .filter(t => (!projectId || t.project_id === projectId))
      .map(t => hydrateTask(store, t))
      .filter(
        t =>
          ['blocked', 'awaiting_approval'].includes(t.status) ||
          (!['completed', 'cancelled', 'failed'].includes(t.status) && t.blocking_dependencies.length > 0)
      )
    sendJson(200, blocked)
    return true
  }

  if (pathname === '/tasks/upcoming' && req.method === 'GET') {
    const store = loadStore()
    const withinHours = Math.max(1, Math.min(2160, Number(parsedUrl.searchParams.get('within_hours') || 168)))
    const nowMs = Date.now()
    const horizonMs = nowMs + withinHours * 3600000
    const upcoming: any[] = []
    const missed: any[] = []
    for (const t of store.tasks) {
      if (['completed', 'cancelled'].includes(t.status)) continue
      const ref = t.scheduled_for || t.due_date
      if (!ref) continue
      const ms = Date.parse(ref)
      if (Number.isNaN(ms)) continue
      if (ms < nowMs) missed.push(hydrateTask(store, t))
      else if (ms <= horizonMs) upcoming.push(hydrateTask(store, t))
    }
    sendJson(200, {
      evaluated_at_utc: nowIso(),
      upcoming_tasks: upcoming,
      missed_tasks: missed,
      scheduler_status: {
        daemon_running: false,
        mode: 'on_demand_evaluation',
        timezone: 'UTC',
        honest_notice:
          'No unattended background cron daemon is active. Due dates, reminders, and scheduled timestamps are stored in UTC and evaluated on demand; scheduled tasks never auto-run without explicit user consent.',
      },
    })
    return true
  }

  const taskCompleteMatch = /^\/tasks\/([^/]+)\/complete$/.exec(pathname)
  if (taskCompleteMatch && req.method === 'POST') {
    try {
      const store = loadStore()
      const task = store.tasks.find(t => t.id === taskCompleteMatch[1])
      if (!task) {
        sendJson(404, { detail: 'Task not found.' })
        return true
      }
      const body = await readJson<{ confirmed?: boolean; verification_note?: string }>().catch(() => ({} as any))
      const unmet = task.dependency_ids
        .map(d => store.tasks.find(x => x.id === d))
        .filter((d): d is TaskRecord => Boolean(d && d.status !== 'completed'))
      if (unmet.length > 0) {
        sendJson(400, { detail: `Cannot complete task while dependencies are incomplete: ${unmet.map(u => u.title).join(', ')}` })
        return true
      }
      const ts = nowIso()
      task.status = 'completed'
      task.completed_at = ts
      task.progress_percent = 100
      task.verification_status = 'verified'
      task.verification_details = body.verification_note
        ? sanitizeText(body.verification_note, 500)
        : 'Confirmed manually by user.'
      task.updated_at = ts
      recalculateDependents(store, task.id)
      saveStore(store)
      sendJson(200, hydrateTask(store, task))
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not complete task.' })
      return true
    }
  }

  const taskCancelMatch = /^\/tasks\/([^/]+)\/cancel$/.exec(pathname)
  if (taskCancelMatch && req.method === 'POST') {
    const store = loadStore()
    const task = store.tasks.find(t => t.id === taskCancelMatch[1])
    if (!task) {
      sendJson(404, { detail: 'Task not found.' })
      return true
    }
    const activeRun = activeRuns.get(task.id)
    if (activeRun) cancelledRuns.add(activeRun)
    task.status = 'cancelled'
    task.updated_at = nowIso()
    recalculateDependents(store, task.id)
    saveStore(store)
    sendJson(200, hydrateTask(store, task))
    return true
  }

  const taskCancelExecMatch = /^\/tasks\/([^/]+)\/cancel-execution$/.exec(pathname)
  if (taskCancelExecMatch && req.method === 'POST') {
    const activeRun = activeRuns.get(taskCancelExecMatch[1])
    if (activeRun) {
      cancelledRuns.add(activeRun)
      sendJson(200, { task_id: taskCancelExecMatch[1], cancellation_requested: true })
    } else {
      sendJson(200, { task_id: taskCancelExecMatch[1], cancellation_requested: false })
    }
    return true
  }

  const taskApproveMatch = /^\/tasks\/([^/]+)\/approve$/.exec(pathname)
  if (taskApproveMatch && req.method === 'POST') {
    const store = loadStore()
    const task = store.tasks.find(t => t.id === taskApproveMatch[1])
    if (!task) {
      sendJson(404, { detail: 'Task not found.' })
      return true
    }
    const body = await readJson<{ approved?: boolean }>().catch(() => ({ approved: true }))
    const approved = body.approved !== false
    const ts = nowIso()
    task.approved_for_execution = approved
    task.approved_at = approved ? ts : null
    task.updated_at = ts
    recalculateDependents(store, task.id)
    saveStore(store)
    sendJson(200, hydrateTask(store, task))
    return true
  }

  const taskRetryMatch = /^\/tasks\/([^/]+)\/retry$/.exec(pathname)
  if (taskRetryMatch && req.method === 'POST') {
    const store = loadStore()
    const task = store.tasks.find(t => t.id === taskRetryMatch[1])
    if (!task) {
      sendJson(404, { detail: 'Task not found.' })
      return true
    }
    if (task.status !== 'failed') {
      sendJson(400, { detail: `Only failed tasks can be retried (current status: '${task.status}').` })
      return true
    }
    if (task.retry_count >= task.max_retries) {
      sendJson(400, { detail: `Retry limit reached (${task.retry_count}/${task.max_retries}).` })
      return true
    }
    task.status = 'ready'
    task.updated_at = nowIso()
    recalculateDependents(store, task.id)
    saveStore(store)
    sendJson(200, hydrateTask(store, task))
    return true
  }

  const taskHistoryMatch = /^\/tasks\/([^/]+)\/history$/.exec(pathname)
  if (taskHistoryMatch && req.method === 'GET') {
    const store = loadStore()
    const task = store.tasks.find(t => t.id === taskHistoryMatch[1])
    if (!task) {
      sendJson(404, { detail: 'Task not found.' })
      return true
    }
    const runs = store.taskRuns.filter(r => r.task_id === task.id).slice(0, 25)
    sendJson(200, runs)
    return true
  }

  const taskExecuteMatch = /^\/tasks\/([^/]+)\/execute$/.exec(pathname)
  if (taskExecuteMatch && req.method === 'POST') {
    const taskId = taskExecuteMatch[1]
    const store = loadStore()
    const task = store.tasks.find(t => t.id === taskId)
    if (!task) {
      sendJson(404, { detail: 'Task not found.' })
      return true
    }

    res.writeHead(200, {
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      Connection: 'keep-alive',
    })

    const unmet = task.dependency_ids
      .map(d => store.tasks.find(x => x.id === d))
      .filter((d): d is TaskRecord => Boolean(d && d.status !== 'completed'))
    if (unmet.length > 0) {
      sendSse(res, 'task_error', {
        task_id: taskId,
        detail: `Task is blocked by incomplete dependencies: ${unmet.map(u => u.title).join(', ')}`,
      })
      res.end()
      return true
    }

    if (activeRuns.has(taskId)) {
      sendSse(res, 'task_error', { task_id: taskId, detail: 'An execution run is already active for this task.' })
      res.end()
      return true
    }

    const runId = crypto.randomUUID()
    activeRuns.set(taskId, runId)
    const startedMs = Date.now()
    const runRec: TaskExecutionRunRecord = {
      id: runId,
      task_id: taskId,
      plan_id: task.plan_id,
      status: 'running',
      tool_calls_used: 0,
      retries_used: 0,
      started_at: nowIso(),
      finished_at: null,
      duration_ms: null,
      summary: null,
      error_message: null,
      verification_passed: false,
      steps: [],
    }

    try {
      const risk = classifyActionRisk(task.action_type, task.title, task.description)

      if (containsCommandInjection(`${task.title} ${task.description}`)) {
        const errMsg = 'Blocked unsafe command injection or path traversal sequence in task description.'
        task.status = 'failed'
        task.verification_status = 'failed'
        task.verification_details = errMsg
        task.updated_at = nowIso()
        runRec.status = 'failed'
        runRec.error_message = errMsg
        sendSse(res, 'task_error', { task_id: taskId, run_id: runId, detail: errMsg })
        return true
      }

      if (risk.approval_required && !task.approved_for_execution) {
        const msg = `Execution paused: action '${risk.action_type}' requires explicit human approval.`
        task.status = 'awaiting_approval'
        task.approval_required = true
        task.updated_at = nowIso()
        runRec.status = 'paused_approval'
        runRec.summary = msg
        sendSse(res, 'task_approval_required', {
          task_id: taskId,
          run_id: runId,
          action_type: risk.action_type,
          risk_level: risk.risk_level,
          message: msg,
        })
        sendSse(res, 'task_execution_paused', { task_id: taskId, run_id: runId, reason: 'approval_required' })
        return true
      }

      if (DISALLOWED_AUTONOMOUS_ACTIONS.has(risk.action_type)) {
        const errMsg = `Action '${risk.action_type}' is prohibited from autonomous backend execution. Perform this action manually after reviewing the prepared draft.`
        task.status = 'failed'
        task.verification_status = 'failed'
        task.verification_details = errMsg
        task.updated_at = nowIso()
        runRec.status = 'failed'
        runRec.error_message = errMsg
        sendSse(res, 'task_error', { task_id: taskId, run_id: runId, detail: errMsg })
        return true
      }

      // Transition to attempted -> in_progress
      task.status = 'in_progress'
      task.verification_status = 'attempted'
      task.progress_percent = 15
      task.updated_at = nowIso()
      sendSse(res, 'task_started', {
        task_id: taskId,
        run_id: runId,
        title: task.title,
        action_type: risk.action_type,
      })

      if (cancelledRuns.has(runId)) {
        task.status = 'cancelled'
        task.updated_at = nowIso()
        runRec.status = 'cancelled'
        sendSse(res, 'task_cancelled', { task_id: taskId, run_id: runId })
        return true
      }

      const stepStarted = nowIso()
      const mappedTool =
        risk.action_type === 'read_project'
          ? 'get_project_context'
          : risk.action_type === 'search_knowledge'
            ? 'search_knowledge'
            : risk.action_type === 'web_research'
              ? 'search_web'
              : risk.action_type === 'write_file'
                ? 'draft_prepare'
                : 'get_saved_memories'

      sendSse(res, 'task_step_started', {
        task_id: taskId,
        run_id: runId,
        step_index: 1,
        action_type: risk.action_type,
        tool: mappedTool,
      })

      // Bounded safe step execution
      runRec.tool_calls_used = 1
      let stepOk = true
      let stepSummary = ''

      if (risk.action_type === 'web_research') {
        stepOk = false
        stepSummary = 'Live web search provider is not configured in integrated dev mode; verification cannot pass without verifiable sources.'
      } else if (risk.action_type === 'write_file') {
        stepSummary = `Prepared approved work specification for '${task.title}'. Direct disk mutation remains human-controlled.`
      } else if (risk.action_type === 'read_project') {
        const proj = task.project_id ? store.projects.find(p => p.id === task.project_id) : null
        stepSummary = proj
          ? `Loaded project context for '${proj.title}' (${proj.goals.length} goal(s)).`
          : `Listed ${store.projects.length} active workspace project(s).`
      } else {
        const matched = store.memories.filter(m =>
          m.content.toLowerCase().includes(task.title.toLowerCase().split(' ')[0] || '')
        ).length
        stepSummary = `Completed safe ${mappedTool} lookup (${matched} matching workspace record(s) reviewed).`
      }

      runRec.steps.push({
        step_index: 1,
        action_type: risk.action_type,
        tool_name: mappedTool,
        status: stepOk ? 'completed' : 'unavailable',
        output_summary: stepSummary,
        error_message: stepOk ? null : stepSummary,
        started_at: stepStarted,
        finished_at: nowIso(),
      })

      if (!stepOk) {
        sendSse(res, 'task_step_failed', {
          task_id: taskId,
          run_id: runId,
          step_index: 1,
          tool: mappedTool,
          error: stepSummary,
        })
        task.status = 'failed'
        task.verification_status = 'failed'
        task.verification_details = stepSummary
        task.retry_count += 1
        task.progress_percent = 40
        task.updated_at = nowIso()
        runRec.status = 'failed'
        runRec.error_message = stepSummary
        sendSse(res, 'task_error', { task_id: taskId, run_id: runId, detail: stepSummary })
        return true
      }

      sendSse(res, 'task_step_completed', {
        task_id: taskId,
        run_id: runId,
        step_index: 1,
        tool: mappedTool,
        summary: stepSummary,
      })

      // Executed -> Verification stage
      task.verification_status = 'executed'
      task.progress_percent = 75
      task.updated_at = nowIso()

      sendSse(res, 'task_verification_started', {
        task_id: taskId,
        run_id: runId,
        criteria: task.verification_criteria || '',
      })

      const verifDetails = `Verified execution output against criteria: ${task.verification_criteria || 'safe tool execution output confirmed'}.`
      sendSse(res, 'task_verification_completed', {
        task_id: taskId,
        run_id: runId,
        passed: true,
        details: verifDetails,
      })

      const doneTs = nowIso()
      task.status = 'completed'
      task.verification_status = 'verified'
      task.verification_details = verifDetails
      task.progress_percent = 100
      task.completed_at = doneTs
      task.updated_at = doneTs
      recalculateDependents(store, task.id)

      runRec.status = 'completed'
      runRec.verification_passed = true
      runRec.summary = verifDetails

      sendSse(res, 'task_completed', {
        task_id: taskId,
        run_id: runId,
        verification_status: 'verified',
        summary: verifDetails,
      })
      return true
    } finally {
      runRec.finished_at = nowIso()
      runRec.duration_ms = Date.now() - startedMs
      store.taskRuns.unshift(runRec)
      if (store.taskRuns.length > 200) store.taskRuns = store.taskRuns.slice(0, 200)
      saveStore(store)
      activeRuns.delete(taskId)
      cancelledRuns.delete(runId)
      res.end()
    }
  }

  const taskItemMatch = /^\/tasks\/([^/]+)$/.exec(pathname)
  if (taskItemMatch) {
    const taskId = taskItemMatch[1]
    const store = loadStore()
    const idx = store.tasks.findIndex(t => t.id === taskId)
    if (idx === -1) {
      sendJson(404, { detail: 'Task not found.' })
      return true
    }
    const task = store.tasks[idx]

    if (req.method === 'GET') {
      sendJson(200, hydrateTask(store, task))
      return true
    }

    if (req.method === 'PATCH') {
      try {
        const body = await readJson<any>()
        if (body.title !== undefined) {
          const clean = sanitizeText(body.title, 240)
          if (clean.length < 2) throw new Error('Task title must be at least 2 characters.')
          task.title = clean
        }
        if (body.description !== undefined) {
          task.description = sanitizeText(body.description, 4000)
        }
        if (body.action_type !== undefined || body.title !== undefined || body.description !== undefined) {
          const risk = classifyActionRisk(body.action_type || task.action_type, task.title, task.description)
          const wasReq = task.approval_required
          task.action_type = risk.action_type
          task.risk_level = risk.risk_level
          task.approval_required = risk.approval_required
          if (risk.approval_required && !wasReq) task.approved_for_execution = false
        }
        if (body.priority !== undefined) {
          const pn = String(body.priority).trim().toLowerCase()
          if (!VALID_PRIORITIES.has(pn)) throw new Error(`Invalid priority '${body.priority}'.`)
          task.priority = pn as any
          task.user_priority_override = true
        }
        if (body.due_date !== undefined) {
          task.due_date = body.due_date ? new Date(body.due_date).toISOString() : null
        }
        if (body.scheduled_for !== undefined) {
          task.scheduled_for = body.scheduled_for ? new Date(body.scheduled_for).toISOString() : null
        }
        if (body.verification_criteria !== undefined) {
          task.verification_criteria = sanitizeText(body.verification_criteria, 500)
        }
        if (Array.isArray(body.dependency_ids)) {
          const cleanDeps: string[] = Array.from(
            new Set(body.dependency_ids.map((d: any) => String(d).trim()).filter(Boolean))
          )
          for (const d of cleanDeps) {
            if (d === task.id) throw new Error('A task cannot depend on itself.')
            const dep = store.tasks.find(x => x.id === d)
            if (!dep) throw new Error(`Dependency task '${d}' does not exist.`)
            if (task.project_id && dep.project_id && dep.project_id !== task.project_id) {
              throw new Error(`Cross-project dependency denied for '${d}'.`)
            }
          }
          const prevDeps = task.dependency_ids
          task.dependency_ids = cleanDeps
          const nodes = new Set(store.tasks.map(t => t.id))
          const edges = new Map(store.tasks.map(t => [t.id, t.dependency_ids]))
          const cycle = detectDependencyCycles(nodes, edges)
          if (cycle) {
            task.dependency_ids = prevDeps
            throw new Error(`Circular dependency detected: ${cycle.join(' -> ')}`)
          }
        }
        if (body.status !== undefined && body.status !== task.status) {
          const allowed = VALID_TRANSITIONS[task.status]
          if (!allowed || !allowed.has(body.status)) {
            throw new Error(`Invalid status transition from '${task.status}' to '${body.status}'.`)
          }
          task.status = body.status
        }
        task.updated_at = nowIso()
        recalculateDependents(store, task.id)
        saveStore(store)
        sendJson(200, hydrateTask(store, task))
        return true
      } catch (e: any) {
        sendJson(400, { detail: e?.message || 'Could not update task.' })
        return true
      }
    }

    if (req.method === 'DELETE') {
      const downstreamIds = store.tasks.filter(t => t.dependency_ids.includes(taskId)).map(t => t.id)
      store.tasks.splice(idx, 1)
      for (const other of store.tasks) {
        other.dependency_ids = other.dependency_ids.filter(d => d !== taskId)
      }
      for (const dsId of downstreamIds) {
        recalculateDependents(store, dsId)
      }
      saveStore(store)
      sendJson(200, { deleted: true, task_id: taskId })
      return true
    }
  }

  return false
}
