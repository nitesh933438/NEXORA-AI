/**
 * Phase 6.6 — Proactive Intelligence Engine & Smart Daily Assistant Plugin
 * Integrated Port 3000 dev-server API & SSE mirror backed by .nexora-store.json.
 */
import type { IncomingMessage, ServerResponse } from 'node:http'
import crypto from 'node:crypto'
import type { ProjectRecord, TaskRecord, TaskPlanRecord, TaskExecutionRunRecord } from './taskEnginePlugin'

export interface ProactiveSuggestionRecord {
  id: string
  fingerprint: string
  suggestion_type: string
  severity: 'low' | 'moderate' | 'high'
  title: string
  reason: string
  recommended_action: string
  evidence: Array<Record<string, any>>
  project_id: string | null
  task_id: string | null
  status: 'new' | 'viewed' | 'accepted' | 'dismissed' | 'expired'
  created_at: string
  updated_at: string
  viewed_at: string | null
  acted_at: string | null
  expires_at: string | null
}

export interface FocusSessionRecord {
  id: string
  task_id: string | null
  project_id: string | null
  task_title_snapshot: string
  objective: string
  verification_criteria: string
  status: 'active' | 'paused' | 'completed' | 'stopped'
  planned_minutes: number
  elapsed_seconds: number
  last_resumed_at: string | null
  started_at: string
  paused_at: string | null
  ended_at: string | null
  reflection_note: string
  follow_up_task_id: string | null
  created_at: string
  updated_at: string
}

export interface DailyReviewRecord {
  id: string
  review_date: string
  timezone: string
  completed_task_ids: string[]
  confirmed_accomplishments: string[]
  reflection_notes: string
  carry_forward_task_ids: string[]
  tomorrow_priority_task_ids: string[]
  snapshot: Record<string, any>
  created_at: string
  updated_at: string
}

export interface IntelligencePreferencesRecord {
  proactive_enabled: boolean
  timezone: string
  daily_briefing_hour: number
  daily_briefing_minute: number
  daily_review_hour: number
  daily_review_minute: number
  deadline_reminder_hours: number
  scheduler_enabled: boolean
  refresh_interval_minutes: number
  quiet_hours_start: number
  quiet_hours_end: number
  in_app_notifications_enabled: boolean
  browser_notifications_enabled: boolean
  browser_permission_state: 'default' | 'granted' | 'denied' | 'unsupported'
  use_llm_commentary: boolean
  updated_at: string
}

export interface ProactiveNotificationRecord {
  id: string
  notification_type: string
  title: string
  body: string
  severity: string
  project_id: string | null
  task_id: string | null
  suggestion_id: string | null
  channel: string
  delivery_status: string
  read_at: string | null
  slot_key: string | null
  created_at: string
}

export interface SchedulerRunRecord {
  id: string
  job_name: string
  slot_key: string
  status: string
  missed_catchup: number
  details: string
  started_at: string
  finished_at: string
}

export interface ProactiveStoreSlice {
  memories: Array<{ id: number; content: string; created_at: string }>
  projects: ProjectRecord[]
  tasks: TaskRecord[]
  taskPlans: TaskPlanRecord[]
  taskRuns: TaskExecutionRunRecord[]
  dailyBriefings: Array<{
    id: string
    briefing_date: string
    timezone: string
    content_hash: string
    payload: Record<string, any>
    updated_at: string
  }>
  proactiveSuggestions: ProactiveSuggestionRecord[]
  focusSessions: FocusSessionRecord[]
  dailyReviews: DailyReviewRecord[]
  intelligencePreferences: IntelligencePreferencesRecord
  proactiveNotifications: ProactiveNotificationRecord[]
  schedulerRuns: SchedulerRunRecord[]
}

export const DEFAULT_PREFERENCES: IntelligencePreferencesRecord = {
  proactive_enabled: true,
  timezone: 'UTC',
  daily_briefing_hour: 8,
  daily_briefing_minute: 0,
  daily_review_hour: 18,
  daily_review_minute: 0,
  deadline_reminder_hours: 24,
  scheduler_enabled: false,
  refresh_interval_minutes: 60,
  quiet_hours_start: 22,
  quiet_hours_end: 7,
  in_app_notifications_enabled: true,
  browser_notifications_enabled: false,
  browser_permission_state: 'default',
  use_llm_commentary: false,
  updated_at: new Date().toISOString(),
}

const STOPWORDS = new Set([
  'the', 'and', 'for', 'with', 'this', 'that', 'from', 'into', 'your', 'about',
  'task', 'tasks', 'project', 'projects', 'work', 'make', 'need', 'should',
  'will', 'have', 'been', 'being', 'what', 'when', 'where', 'which', 'using',
  'build', 'create', 'update', 'review', 'check', 'plan', 'nexora',
])

const VALID_PRIORITIES = new Set(['low', 'normal', 'high', 'urgent'])
const VALID_PERM_STATES = new Set(['default', 'granted', 'denied', 'unsupported'])

function nowIso(): string {
  return new Date().toISOString()
}

function sanitizeText(raw: unknown, maxLen = 1000): string {
  const cleaned = String(raw || '').trim().replace(/\s+/g, ' ')
  return cleaned.length > maxLen ? cleaned.slice(0, maxLen).trim() : cleaned
}

function validateTimezone(tz?: string | null): string {
  const clean = (tz || 'UTC').trim() || 'UTC'
  if (clean.length > 64) throw new Error('Timezone identifier is too long.')
  try {
    new Intl.DateTimeFormat('en-CA', { timeZone: clean }).format(new Date())
    return clean
  } catch {
    throw new Error(`Invalid IANA timezone '${clean}'.`)
  }
}

function toLocalDateStr(date: Date, tzName: string): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tzName,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date)
  const y = parts.find(p => p.type === 'year')?.value || '2026'
  const m = parts.find(p => p.type === 'month')?.value || '01'
  const d = parts.find(p => p.type === 'day')?.value || '01'
  return `${y}-${m}-${d}`
}

function toLocalHourMin(date: Date, tzName: string): { hour: number; minute: number } {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: tzName,
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date)
  const hour = Number(parts.find(p => p.type === 'hour')?.value || 0) % 24
  const minute = Number(parts.find(p => p.type === 'minute')?.value || 0)
  return { hour, minute }
}

function daysDiff(dateStrA: string, dateStrB: string): number {
  const a = Date.parse(`${dateStrA}T00:00:00Z`)
  const b = Date.parse(`${dateStrB}T00:00:00Z`)
  return Math.round((a - b) / 86400000)
}

function tokenize(text: string): Set<string> {
  const matches = (text || '').toLowerCase().match(/[a-z0-9]{3,}/g) || []
  const out = new Set<string>()
  for (const w of matches) {
    if (!STOPWORDS.has(w)) out.add(w)
  }
  return out
}

function ensureProactiveSlice(store: any): ProactiveStoreSlice {
  if (!Array.isArray(store.dailyBriefings)) store.dailyBriefings = []
  if (!Array.isArray(store.proactiveSuggestions)) store.proactiveSuggestions = []
  if (!Array.isArray(store.focusSessions)) store.focusSessions = []
  if (!Array.isArray(store.dailyReviews)) store.dailyReviews = []
  if (!store.intelligencePreferences) store.intelligencePreferences = { ...DEFAULT_PREFERENCES }
  if (!Array.isArray(store.proactiveNotifications)) store.proactiveNotifications = []
  if (!Array.isArray(store.schedulerRuns)) store.schedulerRuns = []
  return store as ProactiveStoreSlice
}

function getBlockingDeps(store: ProactiveStoreSlice, task: TaskRecord): Array<{ id: string; title: string; status: string }> {
  const out: Array<{ id: string; title: string; status: string }> = []
  for (const depId of task.dependency_ids || []) {
    const dep = store.tasks.find(t => t.id === depId)
    if (dep && dep.status !== 'completed') {
      out.push({ id: dep.id, title: dep.title, status: dep.status })
    }
  }
  return out
}

function getDownstreamCounts(store: ProactiveStoreSlice): Record<string, number> {
  const counts: Record<string, number> = {}
  for (const t of store.tasks) counts[t.id] = 0
  for (const t of store.tasks) {
    if (t.status === 'completed' || t.status === 'cancelled') continue
    for (const d of t.dependency_ids || []) {
      if (d in counts) counts[d] += 1
    }
  }
  return counts
}

function computeDailyPriorities(store: ProactiveStoreSlice, limit = 3, tzParam?: string | null) {
  const prefs = store.intelligencePreferences
  const tzName = validateTimezone(tzParam || prefs.timezone)
  const now = new Date()
  const todayStr = toLocalDateStr(now, tzName)
  const downstream = getDownstreamCounts(store)
  const cap = Math.max(1, Math.min(5, Math.floor(limit)))
  const projMap = new Map(store.projects.map(p => [p.id, p]))

  const candidates = []
  for (const t of store.tasks) {
    if (t.status === 'completed' || t.status === 'cancelled') continue
    let score = 0
    const reasons: string[] = []
    const prio = t.priority || 'normal'
    if (prio === 'urgent') {
      score += 40
      reasons.push('Marked Urgent priority')
    } else if (prio === 'high') {
      score += 28
      reasons.push('Marked High priority')
    } else if (prio === 'normal') {
      score += 12
    } else {
      score += 4
    }

    if (t.user_priority_override) {
      score += 10
      reasons.push('Respects your manual priority override')
    }

    if (t.due_date) {
      const dueDate = new Date(t.due_date)
      if (!Number.isNaN(dueDate.getTime())) {
        const dueStr = toLocalDateStr(dueDate, tzName)
        const delta = daysDiff(dueStr, todayStr)
        if (delta < 0) {
          score += 55 + Math.min(15, Math.abs(delta) * 3)
          reasons.push(`Overdue by ${Math.abs(delta)} day(s)`)
        } else if (delta === 0) {
          score += 42
          reasons.push('Due today')
        } else if (delta <= 3) {
          score += 24
          reasons.push(`Due in ${delta} day(s)`)
        } else if (delta <= 7) {
          score += 10
          reasons.push(`Due within 7 days (${dueStr})`)
        }
      }
    }

    if (t.scheduled_for) {
      const sDate = new Date(t.scheduled_for)
      if (!Number.isNaN(sDate.getTime())) {
        const sStr = toLocalDateStr(sDate, tzName)
        if (sStr === todayStr) {
          score += 26
          reasons.push('Scheduled for today')
        } else if (sStr < todayStr) {
          score += 22
          reasons.push('Scheduled time already passed')
        }
      }
    }

    const blocking = getBlockingDeps(store, t)
    const unblockCnt = downstream[t.id] || 0
    if (blocking.length > 0) {
      score -= 22
      reasons.push(`Currently blocked by ${blocking.length} incomplete dependency(ies)`)
    } else if (t.status === 'in_progress') {
      score += 16
      reasons.push('Already in progress — finish to maintain momentum')
    } else if (['ready', 'pending', 'planned'].includes(t.status)) {
      score += 14
      reasons.push('Ready to execute with all dependencies satisfied')
    } else if (t.status === 'awaiting_approval') {
      score += 5
      reasons.push('Awaiting your explicit approval before execution')
    } else if (t.status === 'failed') {
      score += 8
      reasons.push('Requires recovery/review after failed verification')
    }

    if (unblockCnt > 0) {
      score += Math.min(36, unblockCnt * 12)
      reasons.push(`Unblocks ${unblockCnt} downstream task(s)`)
    }

    const proj = t.project_id ? projMap.get(t.project_id) : undefined
    if (proj) {
      if (proj.status === 'active') score += 10
      const gToks = tokenize((proj.goals || []).join(' '))
      const tToks = tokenize(`${t.title} ${t.description}`)
      for (const w of tToks) {
        if (gToks.has(w)) {
          score += 9
          reasons.push('Directly aligns with stated project goal')
          break
        }
      }
    }

    if (typeof t.estimated_duration_minutes === 'number' && t.estimated_duration_minutes <= 45 && blocking.length === 0) {
      score += 6
      reasons.push(`Manageable focused block (${t.estimated_duration_minutes}m)`)
    }

    candidates.push({
      task_id: t.id,
      title: t.title,
      project_id: t.project_id,
      project_title: proj?.title || null,
      status: t.status,
      priority: prio,
      user_priority_override: Boolean(t.user_priority_override),
      due_date: t.due_date,
      scheduled_for: t.scheduled_for,
      estimated_duration_minutes: t.estimated_duration_minutes,
      verification_criteria: t.verification_criteria || '',
      score: Number(score.toFixed(2)),
      reasons: reasons.length > 0 ? reasons.slice(0, 4) : ['Pending workspace task'],
      unblocks_count: unblockCnt,
      is_blocked: blocking.length > 0 || t.status === 'blocked',
    })
  }

  candidates.sort((a, b) => b.score - a.score || b.unblocks_count - a.unblocks_count)
  return candidates.slice(0, cap)
}

function analyzeDeadlineAndRisks(store: ProactiveStoreSlice, tzParam?: string | null) {
  const prefs = store.intelligencePreferences
  const tzName = validateTimezone(tzParam || prefs.timezone)
  const now = new Date()
  const todayStr = toLocalDateStr(now, tzName)
  const taskMap = new Map(store.tasks.map(t => [t.id, t]))
  const projMap = new Map(store.projects.map(p => [p.id, p]))
  const downstream = getDownstreamCounts(store)

  const overdue: any[] = []
  const due_today: any[] = []
  const due_within_3d: any[] = []
  const due_within_7d: any[] = []
  const missing_deadlines: any[] = []
  const dependency_chain_threats: any[] = []
  const stale_in_progress: any[] = []
  const blockedByProj: Record<string, any[]> = {}

  for (const t of store.tasks) {
    if (t.status === 'completed' || t.status === 'cancelled') continue
    const projTitle = t.project_id ? projMap.get(t.project_id)?.title || null : null
    const base = {
      task_id: t.id,
      title: t.title,
      project_id: t.project_id,
      project_title: projTitle,
      priority: t.priority,
      status: t.status,
      due_date: t.due_date,
    }
    const blocking = getBlockingDeps(store, t)
    if (t.status === 'blocked' || blocking.length > 0) {
      const key = t.project_id || '__unassigned__'
      if (!blockedByProj[key]) blockedByProj[key] = []
      blockedByProj[key].push(base)
    }

    if (t.status === 'in_progress' && t.updated_at) {
      const ms = Date.parse(t.updated_at)
      if (!Number.isNaN(ms) && now.getTime() - ms > 48 * 3600 * 1000) {
        const hrs = Math.floor((now.getTime() - ms) / 3600000)
        stale_in_progress.push({
          ...base,
          hours_since_update: hrs,
          reason: `Task has remained in progress without update for ${hrs} hours.`,
        })
      }
    }

    if (!t.due_date) {
      if (t.priority === 'urgent' || t.priority === 'high' || (downstream[t.id] || 0) > 0) {
        missing_deadlines.push({
          ...base,
          risk_level: 'Moderate',
          reason: `Important (${t.priority}) task has no due date assigned.`,
        })
      }
      continue
    }

    const dDate = new Date(t.due_date)
    if (Number.isNaN(dDate.getTime())) continue
    const dStr = toLocalDateStr(dDate, tzName)
    const delta = daysDiff(dStr, todayStr)

    if (delta < 0) {
      overdue.push({
        ...base,
        days_overdue: Math.abs(delta),
        risk_level: 'High',
        reason: `Overdue by ${Math.abs(delta)} day(s) (due ${dStr}).`,
      })
    } else if (delta === 0) {
      due_today.push({
        ...base,
        risk_level: t.status === 'blocked' ? 'High' : 'Moderate',
        reason: `Due today (${dStr}) in ${tzName}.`,
      })
    } else if (delta <= 3) {
      due_within_3d.push({
        ...base,
        days_remaining: delta,
        risk_level: 'Moderate',
        reason: `Due in ${delta} day(s) (${dStr}).`,
      })
    } else if (delta <= 7) {
      due_within_7d.push({
        ...base,
        days_remaining: delta,
        risk_level: 'Low',
        reason: `Due in ${delta} day(s) (${dStr}).`,
      })
    }

    for (const depId of t.dependency_ids || []) {
      const dep = taskMap.get(depId)
      if (!dep || dep.status === 'completed') continue
      if (['blocked', 'failed', 'awaiting_approval'].includes(dep.status) && delta <= 3) {
        dependency_chain_threats.push({
          task_id: t.id,
          title: t.title,
          upstream_task_id: dep.id,
          upstream_title: dep.title,
          risk_level: 'High',
          reason: `Upcoming deadline (${dStr}) is threatened because upstream dependency '${dep.title}' is '${dep.status}'.`,
        })
      } else if (dep.due_date && Date.parse(dep.due_date) > dDate.getTime()) {
        dependency_chain_threats.push({
          task_id: t.id,
          title: t.title,
          upstream_task_id: dep.id,
          upstream_title: dep.title,
          risk_level: 'High',
          reason: `Dependency '${dep.title}' is due AFTER downstream task '${t.title}' (${dStr}).`,
        })
      }
    }
  }

  const blocked_project_clusters: any[] = []
  for (const [pid, items] of Object.entries(blockedByProj)) {
    if (items.length >= 2) {
      const pname = pid === '__unassigned__' ? 'Unassigned Tasks' : projMap.get(pid)?.title || 'Project'
      blocked_project_clusters.push({
        project_id: pid === '__unassigned__' ? null : pid,
        project_title: pname,
        blocked_count: items.length,
        risk_level: items.length >= 3 ? 'High' : 'Moderate',
        reason: `'${pname}' has ${items.length} blocked or approval-gated tasks.`,
      })
    }
  }

  const overall_risk_level =
    overdue.length > 0 ||
    dependency_chain_threats.some(d => d.risk_level === 'High') ||
    blocked_project_clusters.some(c => c.blocked_count >= 3)
      ? 'High'
      : due_today.length > 0 ||
          due_within_3d.length > 0 ||
          missing_deadlines.length > 0 ||
          blocked_project_clusters.length > 0 ||
          stale_in_progress.length > 0
        ? 'Moderate'
        : 'Low'

  const alerts: any[] = [
    ...overdue.slice(0, 5).map(i => ({ kind: 'overdue', risk_level: 'High', task_id: i.task_id, title: i.title, reason: i.reason })),
    ...dependency_chain_threats.slice(0, 4).map(i => ({ kind: 'dependency_threat', risk_level: i.risk_level, task_id: i.task_id, title: i.title, reason: i.reason })),
    ...blocked_project_clusters.slice(0, 3).map(i => ({ kind: 'blocked_cluster', risk_level: i.risk_level, project_id: i.project_id, title: i.project_title, reason: i.reason })),
    ...due_today.slice(0, 4).map(i => ({ kind: 'due_today', risk_level: i.risk_level, task_id: i.task_id, title: i.title, reason: i.reason })),
    ...stale_in_progress.slice(0, 3).map(i => ({ kind: 'stale_in_progress', risk_level: 'Moderate', task_id: i.task_id, title: i.title, reason: i.reason })),
    ...missing_deadlines.slice(0, 3).map(i => ({ kind: 'missing_deadline', risk_level: 'Moderate', task_id: i.task_id, title: i.title, reason: i.reason })),
  ]

  return {
    evaluated_at_utc: now.toISOString(),
    timezone: tzName,
    date_local: todayStr,
    overall_risk_level,
    counts: {
      overdue: overdue.length,
      due_today: due_today.length,
      due_within_3d: due_within_3d.length,
      due_within_7d: due_within_7d.length,
      missing_deadlines: missing_deadlines.length,
      dependency_threats: dependency_chain_threats.length,
      blocked_project_clusters: blocked_project_clusters.length,
      stale_in_progress: stale_in_progress.length,
    },
    overdue,
    due_today,
    due_within_3d,
    due_within_7d,
    missing_deadlines,
    dependency_chain_threats,
    blocked_project_clusters,
    stale_in_progress,
    alerts,
  }
}

function evaluateProjectHealth(store: ProactiveStoreSlice, projectId?: string | null, tzParam?: string | null) {
  const prefs = store.intelligencePreferences
  const tzName = validateTimezone(tzParam || prefs.timezone)
  const now = new Date()
  const todayStr = toLocalDateStr(now, tzName)
  const projects = projectId ? store.projects.filter(p => p.id === projectId) : store.projects

  return projects.map((p, idx) => {
    const ptasks = store.tasks.filter(t => t.project_id === p.id)
    const completed = ptasks.filter(t => t.status === 'completed').length
    const cancelled = ptasks.filter(t => t.status === 'cancelled').length
    const effectiveTotal = Math.max(0, ptasks.length - cancelled)
    const pct = effectiveTotal > 0 ? Math.round((completed / effectiveTotal) * 100) : 0
    const open = ptasks.filter(t => !['completed', 'cancelled'].includes(t.status))
    const readyCount = open.filter(
      t => ['ready', 'pending', 'planned', 'in_progress'].includes(t.status) && getBlockingDeps(store, t).length === 0
    ).length
    const blockedCount = open.filter(t => t.status === 'blocked' || getBlockingDeps(store, t).length > 0).length
    const awaitingCount = open.filter(t => t.status === 'awaiting_approval').length
    const failedCount = open.filter(t => t.status === 'failed').length

    let overdueCount = 0
    let upcoming7dCount = 0
    let missingImp = 0
    let latestMs = Date.parse(p.updated_at || p.created_at) || now.getTime()

    for (const t of ptasks) {
      const updMs = Date.parse(t.updated_at || t.created_at)
      if (!Number.isNaN(updMs) && updMs > latestMs) latestMs = updMs
      if (['completed', 'cancelled'].includes(t.status)) continue
      if (t.due_date) {
        const dStr = toLocalDateStr(new Date(t.due_date), tzName)
        const delta = daysDiff(dStr, todayStr)
        if (delta < 0) overdueCount += 1
        else if (delta <= 7) upcoming7dCount += 1
      } else if (t.priority === 'urgent' || t.priority === 'high') {
        missingImp += 1
      }
    }

    const daysInactive = Math.max(0, Math.floor((now.getTime() - latestMs) / 86400000))
    const missingMilestones: string[] = []
    for (const g of p.goals || []) {
      const gToks = tokenize(g)
      if (gToks.size === 0) continue
      const hit = ptasks.some(t => {
        const tToks = tokenize(`${t.title} ${t.description} ${t.phase_name}`)
        for (const w of gToks) if (tToks.has(w)) return true
        return false
      })
      if (!hit) missingMilestones.push(g)
    }

    let health_status = 'On Track'
    const reasons: string[] = []
    if (p.status === 'completed' || (effectiveTotal > 0 && completed === effectiveTotal)) {
      health_status = 'Completed'
      reasons.push(`All ${completed}/${effectiveTotal} active project task(s) verified completed.`)
    } else if (overdueCount > 0 || failedCount > 0) {
      health_status = 'At Risk'
      if (overdueCount) reasons.push(`${overdueCount} overdue task(s) require immediate recovery.`)
      if (failedCount) reasons.push(`${failedCount} failed task(s) need attention.`)
    } else if (blockedCount > 0 && (readyCount === 0 || blockedCount >= Math.max(2, open.length * 0.5))) {
      health_status = 'Blocked'
      reasons.push(`${blockedCount} of ${open.length} open task(s) are blocked by dependencies.`)
    } else if (daysInactive >= 7) {
      health_status = 'Inactive'
      reasons.push(`No project or task activity recorded in the last ${daysInactive} day(s).`)
    } else if (awaitingCount > 0 || blockedCount > 0 || missingImp > 0 || missingMilestones.length > 0 || effectiveTotal === 0) {
      health_status = 'Needs Attention'
      if (awaitingCount) reasons.push(`${awaitingCount} task(s) awaiting explicit approval.`)
      if (blockedCount) reasons.push(`${blockedCount} task(s) waiting on upstream dependencies.`)
      if (missingImp) reasons.push(`${missingImp} high/urgent task(s) missing a due date.`)
      if (missingMilestones.length) reasons.push(`${missingMilestones.length} project goal(s) lack corresponding tasks.`)
      if (effectiveTotal === 0) reasons.push('No tasks created yet for this project.')
    } else {
      health_status = 'On Track'
      reasons.push(`${pct}% complete with ${readyCount} ready task(s) and zero overdue or blocked bottlenecks.`)
    }

    return {
      project_id: p.id,
      title: p.title,
      project_status: p.status || 'active',
      is_active_project: idx === 0,
      health_status,
      reasons,
      missing_milestones: missingMilestones,
      metrics: {
        total_tasks: effectiveTotal,
        completed_tasks: completed,
        open_tasks: open.length,
        ready_tasks: readyCount,
        blocked_tasks: blockedCount,
        awaiting_approval_tasks: awaitingCount,
        failed_tasks: failedCount,
        overdue_tasks: overdueCount,
        upcoming_7d_tasks: upcoming7dCount,
        completion_percent: pct,
        days_since_last_activity: daysInactive,
      },
    }
  })
}

function hydrateFocusSession(store: ProactiveStoreSlice, fs: FocusSessionRecord) {
  let liveElapsed = fs.elapsed_seconds || 0
  if (fs.status === 'active' && fs.last_resumed_at) {
    const ms = Date.parse(fs.last_resumed_at)
    if (!Number.isNaN(ms)) liveElapsed += Math.max(0, Math.floor((Date.now() - ms) / 1000))
  }
  const proj = fs.project_id ? store.projects.find(p => p.id === fs.project_id) : undefined
  return {
    ...fs,
    elapsed_seconds_live: liveElapsed,
    project_title: proj?.title || null,
    related_knowledge: [],
  }
}

function getActiveFocusSession(store: ProactiveStoreSlice) {
  const active = store.focusSessions.find(f => f.status === 'active' || f.status === 'paused')
  return active ? hydrateFocusSession(store, active) : null
}

function computeNextBestAction(store: ProactiveStoreSlice, tzParam?: string | null) {
  const activeFocus = getActiveFocusSession(store)
  if (activeFocus) {
    return {
      has_recommendation: true,
      insufficient_context: false,
      action_type: 'resume_focus',
      title: `Continue focused work on '${activeFocus.task_title_snapshot}'`,
      reason: `You have a Focus Mode session currently ${activeFocus.status} (${Math.floor(activeFocus.elapsed_seconds_live / 60)}m logged).`,
      task_id: activeFocus.task_id,
      project_id: activeFocus.project_id,
      focus_session_id: activeFocus.id,
      related_knowledge: [],
      user_instruction_hints: [],
    }
  }

  const priorities = computeDailyPriorities(store, 5, tzParam)
  const actionable = priorities.filter(p => !p.is_blocked)
  if (actionable.length > 0) {
    const top = actionable[0]
    const actionType = top.status === 'awaiting_approval' ? 'approve_task' : 'focus_task'
    return {
      has_recommendation: true,
      insufficient_context: false,
      action_type: actionType,
      title: actionType === 'approve_task' ? `Review & approve '${top.title}'` : `Start Focus Mode on '${top.title}'`,
      reason: top.reasons.slice(0, 3).join('; '),
      task_id: top.task_id,
      project_id: top.project_id,
      project_title: top.project_title,
      related_knowledge: [],
      user_instruction_hints: [],
    }
  }

  if (priorities.length > 0) {
    const topBlocked = priorities[0]
    const tObj = store.tasks.find(t => t.id === topBlocked.task_id)
    const blockers = tObj ? getBlockingDeps(store, tObj) : []
    if (blockers.length > 0) {
      return {
        has_recommendation: true,
        insufficient_context: false,
        action_type: 'unblock_dependency',
        title: `Unblock '${topBlocked.title}' by completing '${blockers[0].title}'`,
        reason: `'${topBlocked.title}' cannot proceed until upstream dependency '${blockers[0].title}' is completed.`,
        task_id: blockers[0].id,
        project_id: topBlocked.project_id,
        related_knowledge: [],
        user_instruction_hints: [],
      }
    }
  }

  if (store.projects.length > 0) {
    const p = store.projects[0]
    return {
      has_recommendation: true,
      insufficient_context: false,
      action_type: 'plan_project',
      title: `Define actionable tasks for '${p.title}'`,
      reason: `Project '${p.title}' currently has no open actionable tasks.`,
      task_id: null,
      project_id: p.id,
      related_knowledge: [],
      user_instruction_hints: [],
    }
  }

  return {
    has_recommendation: false,
    insufficient_context: true,
    action_type: 'clarify_focus',
    title: 'No active tasks or projects yet — what would you like to focus on today?',
    reason: 'Insufficient workspace context: create a task or active project to unlock tailored priority recommendations.',
    task_id: null,
    project_id: null,
    related_knowledge: [],
    user_instruction_hints: [],
  }
}

function generateDailyBriefing(store: ProactiveStoreSlice, forceRefresh: boolean, tzParam?: string | null): any {
  const prefs = store.intelligencePreferences
  const tzName = validateTimezone(tzParam || prefs.timezone)
  const now = new Date()
  const todayStr = toLocalDateStr(now, tzName)

  const hashSig = crypto
    .createHash('sha256')
    .update(
      JSON.stringify({
        tzName,
        todayStr,
        p: store.projects.map(p => [p.id, p.status, p.updated_at]),
        t: store.tasks.map(t => [t.id, t.status, t.priority, t.due_date, t.scheduled_for, t.updated_at]),
      })
    )
    .digest('hex')
    .slice(0, 24)

  const cached = store.dailyBriefings.find(b => b.briefing_date === todayStr && b.timezone === tzName)
  if (cached && !forceRefresh && cached.content_hash === hashSig) {
    return { ...cached.payload, id: cached.id, cached: true }
  }

  const projectHealth = evaluateProjectHealth(store, null, tzName)
  const activeProjects = projectHealth.filter(p => p.project_status === 'active' || p.metrics.open_tasks > 0)
  const priorities = computeDailyPriorities(store, 3, tzName)
  const risks = analyzeDeadlineAndRisks(store, tzName)
  const nextAction = computeNextBestAction(store, tzName)
  const activeFocus = getActiveFocusSession(store)

  const scheduled_today: any[] = []
  const high_priority_pending: any[] = []
  const blocked_tasks: any[] = []
  const recently_completed: any[] = []
  const cutoff48h = now.getTime() - 48 * 3600 * 1000

  for (const t of store.tasks) {
    if (t.scheduled_for && !['completed', 'cancelled'].includes(t.status)) {
      if (toLocalDateStr(new Date(t.scheduled_for), tzName) === todayStr) {
        scheduled_today.push({
          task_id: t.id,
          title: t.title,
          scheduled_for: t.scheduled_for,
          priority: t.priority,
          status: t.status,
          project_id: t.project_id,
        })
      }
    }
    if (!['completed', 'cancelled'].includes(t.status) && ['urgent', 'high'].includes(t.priority)) {
      high_priority_pending.push({
        task_id: t.id,
        title: t.title,
        priority: t.priority,
        status: t.status,
        due_date: t.due_date,
        project_id: t.project_id,
      })
    }
    const blocking = getBlockingDeps(store, t)
    if (['blocked', 'awaiting_approval'].includes(t.status) || (!['completed', 'cancelled'].includes(t.status) && blocking.length > 0)) {
      blocked_tasks.push({
        task_id: t.id,
        title: t.title,
        status: t.status,
        blocking_dependencies: blocking,
        project_id: t.project_id,
      })
    }
    if (t.status === 'completed') {
      const ms = Date.parse(t.completed_at || t.updated_at)
      if (!Number.isNaN(ms) && ms >= cutoff48h) {
        recently_completed.push({
          task_id: t.id,
          title: t.title,
          completed_at: t.completed_at || t.updated_at,
          project_id: t.project_id,
        })
      }
    }
  }

  const overdueN = risks.overdue.length
  const dueN = risks.due_today.length
  const schedN = scheduled_today.length
  const summaryParts =
    activeProjects.length === 0 && overdueN === 0 && dueN === 0 && priorities.length === 0
      ? [
          `Workspace briefing for ${todayStr} (${tzName}): no active tasks or deadlines are currently scheduled. Add a task or project to receive prioritized recommendations.`,
        ]
      : [
          `Daily Briefing (${todayStr}, ${tzName}):`,
          overdueN ? `${overdueN} overdue task(s) need attention (${risks.overdue.slice(0, 2).map(x => `'${x.title}'`).join(', ')}).` : '',
          dueN || schedN ? `${dueN} due today and ${schedN} scheduled today.` : '',
          priorities.length ? `Top focus recommendation: ${priorities.slice(0, 2).map(p => `'${p.title}'`).join(', ')}.` : '',
          blocked_tasks.length ? `${blocked_tasks.length} blocked task(s) await dependency completion or approval.` : '',
        ].filter(Boolean)

  const id = cached?.id || crypto.randomUUID()
  const payload = {
    id,
    briefing_date: todayStr,
    date_local: todayStr,
    timezone: tzName,
    generated_at_utc: now.toISOString(),
    cached: false,
    active_project_id: store.projects[0]?.id || null,
    active_projects_overview: activeProjects,
    scheduled_today,
    due_today: risks.due_today,
    overdue_tasks: risks.overdue,
    high_priority_pending: high_priority_pending.slice(0, 10),
    blocked_tasks: blocked_tasks.slice(0, 10),
    recently_completed: recently_completed.slice(0, 10),
    upcoming_deadlines: [...risks.due_within_3d, ...risks.due_within_7d].slice(0, 8),
    top_priorities: priorities,
    next_best_action: nextAction,
    risks: {
      overall_risk_level: risks.overall_risk_level,
      counts: risks.counts,
      alerts: risks.alerts.slice(0, 8),
    },
    knowledge_suggestions: [],
    active_focus_session: activeFocus,
    available_focus_minutes: null,
    available_focus_note: 'Calendar availability is not integrated; focus capacity is not inferred.',
    summary_text: summaryParts.join(' '),
    generated_by: 'deterministic',
  }

  if (cached) {
    cached.content_hash = hashSig
    cached.payload = payload
    cached.updated_at = now.toISOString()
  } else {
    store.dailyBriefings.unshift({
      id,
      briefing_date: todayStr,
      timezone: tzName,
      content_hash: hashSig,
      payload,
      updated_at: now.toISOString(),
    })
  }
  return payload
}

function generateProactiveSuggestions(store: ProactiveStoreSlice, tzParam?: string | null): ProactiveSuggestionRecord[] {
  const prefs = store.intelligencePreferences
  if (!prefs.proactive_enabled) return []
  const tzName = validateTimezone(tzParam || prefs.timezone)
  const now = new Date()
  const ts = now.toISOString()

  const taskMap = new Map(store.tasks.map(t => [t.id, t]))
  const risks = analyzeDeadlineAndRisks(store, tzName)
  const health = evaluateProjectHealth(store, null, tzName)
  const priorities = computeDailyPriorities(store, 3, tzName)

  // Expire completed/cancelled suggestions
  for (const s of store.proactiveSuggestions) {
    if (!['new', 'viewed'].includes(s.status)) continue
    if (s.task_id) {
      const t = taskMap.get(s.task_id)
      if (!t || ['completed', 'cancelled'].includes(t.status)) {
        s.status = 'expired'
        s.updated_at = ts
      }
    }
  }

  const candidates: Array<Omit<ProactiveSuggestionRecord, 'id' | 'status' | 'created_at' | 'updated_at' | 'viewed_at' | 'acted_at' | 'expires_at'>> = []

  if (priorities.length > 0 && priorities[0].score >= 35 && !priorities[0].is_blocked) {
    const top = priorities[0]
    candidates.push({
      fingerprint: `task_prioritization:${top.task_id}`,
      suggestion_type: 'task_prioritization',
      severity: 'moderate',
      title: `Prioritize '${top.title}' in Focus Mode`,
      reason: top.reasons.slice(0, 3).join('; '),
      recommended_action: 'start_focus',
      evidence: [{ type: 'priority_score', score: top.score }],
      project_id: top.project_id,
      task_id: top.task_id,
    })
  }

  for (const ov of risks.overdue.slice(0, 3)) {
    candidates.push({
      fingerprint: `deadline_reminder:overdue:${ov.task_id}`,
      suggestion_type: 'deadline_reminder',
      severity: 'high',
      title: `Overdue task needs attention: '${ov.title}'`,
      reason: ov.reason,
      recommended_action: 'reschedule_or_focus',
      evidence: [{ type: 'deadline', due_date: ov.due_date }],
      project_id: ov.project_id,
      task_id: ov.task_id,
    })
  }

  for (const ph of health) {
    if (ph.health_status === 'At Risk' || ph.health_status === 'Blocked') {
      candidates.push({
        fingerprint: `project_risk:${ph.project_id}:${ph.health_status}`,
        suggestion_type: 'project_risk',
        severity: 'high',
        title: `Project '${ph.title}' is ${ph.health_status}`,
        reason: ph.reasons.slice(0, 2).join('; '),
        recommended_action: 'open_project',
        evidence: [{ type: 'project_health', metrics: ph.metrics }],
        project_id: ph.project_id,
        task_id: null,
      })
    } else if (ph.missing_milestones.length > 0) {
      candidates.push({
        fingerprint: `project_next_step:${ph.project_id}`,
        suggestion_type: 'project_next_step',
        severity: 'moderate',
        title: `Add tasks for unaddressed goal in '${ph.title}'`,
        reason: `Goal '${ph.missing_milestones[0]}' currently has no matching tasks.`,
        recommended_action: 'plan_goal',
        evidence: [{ type: 'missing_milestones', goals: ph.missing_milestones.slice(0, 3) }],
        project_id: ph.project_id,
        task_id: null,
      })
    }
  }

  for (const dt of risks.dependency_chain_threats.slice(0, 2)) {
    candidates.push({
      fingerprint: `dependency_blocker:${dt.task_id}:${dt.upstream_task_id}`,
      suggestion_type: 'dependency_blocker',
      severity: dt.risk_level === 'High' ? 'high' : 'moderate',
      title: `Resolve blocker '${dt.upstream_title}'`,
      reason: dt.reason,
      recommended_action: 'unblock_task',
      evidence: [{ type: 'dependency', downstream_task_id: dt.task_id }],
      project_id: taskMap.get(dt.upstream_task_id)?.project_id || null,
      task_id: dt.upstream_task_id,
    })
  }

  for (const t of store.tasks) {
    if (!['completed', 'cancelled'].includes(t.status) && (t.estimated_duration_minutes || 0) >= 180) {
      candidates.push({
        fingerprint: `task_decomposition:${t.id}`,
        suggestion_type: 'task_decomposition',
        severity: 'low',
        title: `Break down '${t.title}' (${t.estimated_duration_minutes}m) into smaller steps`,
        reason: `Task is estimated at ${t.estimated_duration_minutes} minutes; smaller milestones reduce friction.`,
        recommended_action: 'decompose_task',
        evidence: [{ type: 'duration', estimated_minutes: t.estimated_duration_minutes }],
        project_id: t.project_id,
        task_id: t.id,
      })
      break
    }
  }

  for (const c of candidates) {
    if (store.proactiveSuggestions.some(s => s.fingerprint === c.fingerprint)) continue
    store.proactiveSuggestions.unshift({
      ...c,
      id: crypto.randomUUID(),
      status: 'new',
      created_at: ts,
      updated_at: ts,
      viewed_at: null,
      acted_at: null,
      expires_at: new Date(now.getTime() + 7 * 86400000).toISOString(),
    })
  }

  return store.proactiveSuggestions.filter(s => s.status === 'new' || s.status === 'viewed')
}

function computeDailyReview(store: ProactiveStoreSlice, reviewDateParam?: string | null, tzParam?: string | null) {
  const prefs = store.intelligencePreferences
  const tzName = validateTimezone(tzParam || prefs.timezone)
  const now = new Date()
  const targetDateStr = (reviewDateParam || toLocalDateStr(now, tzName)).trim()
  if (!/^\d{4}-\d{2}-\d{2}$/.test(targetDateStr)) {
    throw new Error('review_date must be in YYYY-MM-DD format.')
  }

  const risks = analyzeDeadlineAndRisks(store, tzName)
  const focusToday = store.focusSessions
    .filter(fs => toLocalDateStr(new Date(fs.started_at), tzName) === targetDateStr)
    .map(fs => hydrateFocusSession(store, fs))
  const totalFocusSec = focusToday.reduce((acc, f) => acc + (f.elapsed_seconds_live || 0), 0)
  const focusedIds = new Set(focusToday.map(f => f.task_id).filter(Boolean))
  const projMap = new Map(store.projects.map(p => [p.id, p]))

  const completed_today: any[] = []
  const started_unfinished: any[] = []
  const blocked_tasks: any[] = []
  const recommended_carry_forward: any[] = []

  for (const t of store.tasks) {
    const brief = {
      task_id: t.id,
      title: t.title,
      project_id: t.project_id,
      project_title: t.project_id ? projMap.get(t.project_id)?.title || null : null,
      priority: t.priority,
      status: t.status,
      due_date: t.due_date,
      scheduled_for: t.scheduled_for,
    }
    if (t.status === 'completed') {
      const cDate = t.completed_at || t.updated_at
      if (toLocalDateStr(new Date(cDate), tzName) === targetDateStr) {
        completed_today.push(brief)
      }
    } else if (t.status !== 'cancelled') {
      if (t.status === 'in_progress' || focusedIds.has(t.id)) started_unfinished.push(brief)
      if (['blocked', 'awaiting_approval'].includes(t.status) || getBlockingDeps(store, t).length > 0) {
        blocked_tasks.push(brief)
      }
      const dueMatch = t.due_date && toLocalDateStr(new Date(t.due_date), tzName) <= targetDateStr
      const schedMatch = t.scheduled_for && toLocalDateStr(new Date(t.scheduled_for), tzName) <= targetDateStr
      if (t.status === 'in_progress' || dueMatch || schedMatch) recommended_carry_forward.push(brief)
    }
  }

  const project_progress = store.projects
    .map(p => {
      const ptasks = store.tasks.filter(t => t.project_id === p.id && t.status !== 'cancelled')
      const doneTotal = ptasks.filter(t => t.status === 'completed').length
      const doneToday = completed_today.filter(c => c.project_id === p.id).length
      return {
        project_id: p.id,
        title: p.title,
        completed_today: doneToday,
        completed_total: doneTotal,
        total_tasks: ptasks.length,
        completion_percent: ptasks.length > 0 ? Math.round((doneTotal / ptasks.length) * 100) : 0,
      }
    })
    .filter(p => p.total_tasks > 0 || p.completed_today > 0)

  const significant_accomplishments = completed_today.slice(0, 8).map(c => `Completed '${c.title}'`)
  for (const fs of focusToday) {
    const mins = Math.floor(fs.elapsed_seconds_live / 60)
    if (mins >= 10) significant_accomplishments.push(`Focused ${mins}m on '${fs.task_title_snapshot}'`)
  }

  const saved = store.dailyReviews.find(r => r.review_date === targetDateStr) || null
  return {
    review_date: targetDateStr,
    timezone: tzName,
    generated_at_utc: now.toISOString(),
    completed_today,
    started_unfinished,
    blocked_tasks,
    overdue_tasks: risks.overdue,
    focus_sessions_today: focusToday,
    total_focus_minutes: Number((totalFocusSec / 60).toFixed(1)),
    project_progress,
    significant_accomplishments,
    recommended_carry_forward: recommended_carry_forward.slice(0, 10),
    tomorrow_suggested_priorities: computeDailyPriorities(store, 3, tzName),
    saved_review: saved,
  }
}

// Opt-in Node Scheduler State
let nodeSchedulerTimer: ReturnType<typeof setInterval> | null = null
let nodeLastTickUtc: string | null = null

function sendSse(res: ServerResponse, event: string, data: unknown) {
  res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
}

function getSchedulerStatusPayload(store: ProactiveStoreSlice) {
  const prefs = store.intelligencePreferences
  const running = Boolean(nodeSchedulerTimer)
  const activeOptIn = prefs.scheduler_enabled && prefs.proactive_enabled
  const { hour } = toLocalHourMin(new Date(), prefs.timezone)
  const quiet =
    prefs.quiet_hours_start === prefs.quiet_hours_end
      ? false
      : prefs.quiet_hours_start < prefs.quiet_hours_end
        ? hour >= prefs.quiet_hours_start && hour < prefs.quiet_hours_end
        : hour >= prefs.quiet_hours_start || hour < prefs.quiet_hours_end

  return {
    daemon_running: running,
    scheduler_enabled: prefs.scheduler_enabled,
    proactive_enabled: prefs.proactive_enabled,
    mode: running && activeOptIn ? 'opt_in_background_scheduler' : running ? 'paused_disabled' : 'on_demand_evaluation',
    leader_lock_held: running,
    timezone: prefs.timezone,
    quiet_hours: {
      start_hour: prefs.quiet_hours_start,
      end_hour: prefs.quiet_hours_end,
      currently_quiet: quiet,
    },
    last_tick_utc: nodeLastTickUtc,
    last_error: null,
    unread_notifications_count: store.proactiveNotifications.filter(n => !n.read_at).length,
    next_scheduled_events: activeOptIn
      ? {
          morning_briefing_local: `${String(prefs.daily_briefing_hour).padStart(2, '0')}:${String(prefs.daily_briefing_minute).padStart(2, '0')} (${prefs.timezone})`,
          evening_review_local: `${String(prefs.daily_review_hour).padStart(2, '0')}:${String(prefs.daily_review_minute).padStart(2, '0')} (${prefs.timezone})`,
          refresh_interval_minutes: prefs.refresh_interval_minutes,
        }
      : null,
    recent_runs: store.schedulerRuns.slice(0, 10),
    honest_notice:
      running && activeOptIn
        ? `Opt-in scheduler is active (${prefs.timezone}); delivers local in-app notifications only without unattended task execution.`
        : 'Background scheduler notifications are disabled by default (opt-in in Preferences). Briefings and suggestions remain available on demand.',
  }
}

function syncNodeScheduler(loadStore: () => any, saveStore: (s: any) => void) {
  const store = ensureProactiveSlice(loadStore())
  const prefs = store.intelligencePreferences
  if (prefs.scheduler_enabled && prefs.proactive_enabled) {
    if (!nodeSchedulerTimer) {
      nodeSchedulerTimer = setInterval(() => {
        try {
          const s = ensureProactiveSlice(loadStore())
          if (!s.intelligencePreferences.scheduler_enabled || !s.intelligencePreferences.proactive_enabled) return
          const now = new Date()
          nodeLastTickUtc = now.toISOString()
          const tzName = s.intelligencePreferences.timezone
          const todayStr = toLocalDateStr(now, tzName)
          const { hour, minute } = toLocalHourMin(now, tzName)
          const nowMins = hour * 60 + minute
          const briefMins = s.intelligencePreferences.daily_briefing_hour * 60 + s.intelligencePreferences.daily_briefing_minute
          if (nowMins >= briefMins) {
            const slotKey = `morning_briefing:${todayStr}:${tzName}`
            if (!s.schedulerRuns.some(r => r.slot_key === slotKey)) {
              const briefing = generateDailyBriefing(s, true, tzName)
              s.schedulerRuns.unshift({
                id: crypto.randomUUID(),
                job_name: 'morning_briefing',
                slot_key: slotKey,
                status: 'completed',
                missed_catchup: nowMins - briefMins > 30 ? 1 : 0,
                details: 'Scheduled morning briefing generated.',
                started_at: nodeLastTickUtc,
                finished_at: nowIso(),
              })
              if (s.intelligencePreferences.in_app_notifications_enabled) {
                s.proactiveNotifications.unshift({
                  id: crypto.randomUUID(),
                  notification_type: 'morning_briefing',
                  title: `Daily Briefing Ready (${todayStr})`,
                  body: briefing.summary_text,
                  severity: 'moderate',
                  project_id: null,
                  task_id: null,
                  suggestion_id: null,
                  channel: 'in_app',
                  delivery_status: 'delivered_in_app',
                  read_at: null,
                  slot_key: slotKey,
                  created_at: nowIso(),
                })
              }
            }
          }
          saveStore(s)
        } catch (err) {
          console.error('Proactive node scheduler tick error:', err)
        }
      }, 30000)
      if (typeof nodeSchedulerTimer.unref === 'function') nodeSchedulerTimer.unref()
    }
  } else if (nodeSchedulerTimer) {
    clearInterval(nodeSchedulerTimer)
    nodeSchedulerTimer = null
  }
}

export async function handleProactiveIntelligenceRoutes(
  req: IncomingMessage,
  res: ServerResponse,
  pathname: string,
  parsedUrl: URL,
  loadStore: () => any,
  saveStore: (store: any) => void,
  readJson: <T>() => Promise<T>,
  sendJson: (statusCode: number, payload: unknown) => void
): Promise<boolean> {
  if (pathname === '/daily-briefing' && req.method === 'GET') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const tz = parsedUrl.searchParams.get('timezone')
      const briefing = generateDailyBriefing(store, false, tz)
      saveStore(store)
      sendJson(200, briefing)
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not load briefing.' })
      return true
    }
  }

  if (pathname === '/daily-briefing/refresh' && req.method === 'POST') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const body = await readJson<{ timezone?: string }>().catch(() => ({} as any))
      const briefing = generateDailyBriefing(store, true, body.timezone)
      saveStore(store)
      sendJson(200, briefing)
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not refresh briefing.' })
      return true
    }
  }

  if (pathname === '/daily-priorities' && req.method === 'GET') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const limit = Number(parsedUrl.searchParams.get('limit') || 3)
      const tz = parsedUrl.searchParams.get('timezone')
      sendJson(200, computeDailyPriorities(store, limit, tz))
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not compute priorities.' })
      return true
    }
  }

  if (pathname === '/project-health' && req.method === 'GET') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const pid = parsedUrl.searchParams.get('project_id')
      const tz = parsedUrl.searchParams.get('timezone')
      sendJson(200, evaluateProjectHealth(store, pid, tz))
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not evaluate project health.' })
      return true
    }
  }

  if (pathname === '/deadline-risks' && req.method === 'GET') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const tz = parsedUrl.searchParams.get('timezone')
      sendJson(200, analyzeDeadlineAndRisks(store, tz))
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not analyze deadline risks.' })
      return true
    }
  }

  if (pathname === '/next-best-action' && req.method === 'GET') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const tz = parsedUrl.searchParams.get('timezone')
      sendJson(200, computeNextBestAction(store, tz))
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not compute next action.' })
      return true
    }
  }

  if (pathname === '/proactive-suggestions' && req.method === 'GET') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const refresh = parsedUrl.searchParams.get('refresh') !== 'false'
      const includeInactive = parsedUrl.searchParams.get('include_inactive') === 'true'
      const tz = parsedUrl.searchParams.get('timezone')
      if (refresh) generateProactiveSuggestions(store, tz)
      saveStore(store)
      const list = includeInactive
        ? store.proactiveSuggestions
        : store.intelligencePreferences.proactive_enabled
          ? store.proactiveSuggestions.filter(s => s.status === 'new' || s.status === 'viewed')
          : []
      sendJson(200, list)
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not load suggestions.' })
      return true
    }
  }

  const acceptMatch = /^\/proactive-suggestions\/([^/]+)\/accept$/.exec(pathname)
  if (acceptMatch && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const sug = store.proactiveSuggestions.find(s => s.id === acceptMatch[1])
    if (!sug) {
      sendJson(404, { detail: 'Suggestion not found.' })
      return true
    }
    if (sug.status === 'dismissed') {
      sendJson(400, { detail: 'Cannot accept a dismissed suggestion.' })
      return true
    }
    const body = await readJson<{ create_follow_up_task?: boolean }>().catch(() => ({} as any))
    const ts = nowIso()
    sug.status = 'accepted'
    sug.acted_at = ts
    sug.updated_at = ts
    let createdTask: any = null
    if (body.create_follow_up_task) {
      const tid = crypto.randomUUID()
      createdTask = {
        id: tid,
        plan_id: null,
        project_id: sug.project_id,
        parent_task_id: null,
        phase_name: 'Proactive Action',
        title: sanitizeText(`Action: ${sug.title}`, 180),
        description: sug.reason,
        status: 'ready',
        priority: 'normal',
        ai_recommended_priority: 'normal',
        priority_reason: 'Created from accepted proactive suggestion.',
        user_priority_override: false,
        estimated_duration_minutes: 30,
        due_date: null,
        scheduled_for: null,
        recurrence_rule: null,
        task_source: 'proactive_suggestion',
        source_ref_id: sug.id,
        execution_mode: 'assisted',
        action_type: 'analysis',
        risk_level: 'low_risk',
        approval_required: false,
        approved_for_execution: false,
        approved_at: null,
        verification_criteria: 'Confirm completion of suggested action.',
        verification_status: 'not_started',
        verification_details: null,
        progress_percent: 0,
        retry_count: 0,
        max_retries: 3,
        dependency_ids: [],
        created_at: ts,
        updated_at: ts,
        completed_at: null,
      }
      store.tasks.unshift(createdTask)
    }
    saveStore(store)
    sendJson(200, createdTask ? { ...sug, created_task: createdTask } : sug)
    return true
  }

  const dismissMatch = /^\/proactive-suggestions\/([^/]+)\/dismiss$/.exec(pathname)
  if (dismissMatch && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const sug = store.proactiveSuggestions.find(s => s.id === dismissMatch[1])
    if (!sug) {
      sendJson(404, { detail: 'Suggestion not found.' })
      return true
    }
    const ts = nowIso()
    sug.status = 'dismissed'
    sug.acted_at = ts
    sug.updated_at = ts
    saveStore(store)
    sendJson(200, sug)
    return true
  }

  if (pathname === '/daily-review') {
    const store = ensureProactiveSlice(loadStore())
    if (req.method === 'GET') {
      try {
        const rd = parsedUrl.searchParams.get('review_date')
        const tz = parsedUrl.searchParams.get('timezone')
        sendJson(200, computeDailyReview(store, rd, tz))
        return true
      } catch (e: any) {
        sendJson(400, { detail: e?.message || 'Invalid review request.' })
        return true
      }
    }
    if (req.method === 'POST') {
      try {
        const body = await readJson<any>()
        const tzName = validateTimezone(body.timezone || store.intelligencePreferences.timezone)
        const targetDate = (body.review_date || toLocalDateStr(new Date(), tzName)).trim()
        if (!/^\d{4}-\d{2}-\d{2}$/.test(targetDate)) throw new Error('review_date must be in YYYY-MM-DD format.')

        const completedIds: string[] = []
        for (const tid of body.confirm_complete_task_ids || []) {
          const t = store.tasks.find(x => x.id === tid)
          if (t && getBlockingDeps(store, t).length === 0) {
            t.status = 'completed'
            t.completed_at = nowIso()
            t.progress_percent = 100
            t.verification_status = 'verified'
            t.verification_details = 'Confirmed during Daily Review.'
            t.updated_at = nowIso()
            completedIds.push(tid)
          }
        }

        const nextDay = new Date(`${targetDate}T09:00:00Z`)
        nextDay.setUTCDate(nextDay.getUTCDate() + 1)
        const tomorrowIso = nextDay.toISOString()

        const movedIds: string[] = []
        for (const tid of body.move_task_ids_to_tomorrow || []) {
          const t = store.tasks.find(x => x.id === tid)
          if (t && !['completed', 'cancelled'].includes(t.status)) {
            t.scheduled_for = tomorrowIso
            t.updated_at = nowIso()
            movedIds.push(tid)
          }
        }

        const reprioIds: string[] = []
        for (const item of body.reprioritize || []) {
          const t = store.tasks.find(x => x.id === item.task_id)
          if (t && VALID_PRIORITIES.has(String(item.priority || '').toLowerCase())) {
            t.priority = String(item.priority).toLowerCase() as any
            t.user_priority_override = true
            t.updated_at = nowIso()
            reprioIds.push(t.id)
          }
        }

        const createdTasks: any[] = []
        for (const nt of body.new_tasks || []) {
          const cleanT = sanitizeText(nt.title, 240)
          if (!cleanT) continue
          const ts = nowIso()
          const taskObj: TaskRecord = {
            id: crypto.randomUUID(),
            plan_id: null,
            project_id: nt.project_id || null,
            parent_task_id: null,
            phase_name: 'Tomorrow Plan',
            title: cleanT,
            description: sanitizeText(nt.description || 'Created from Daily Review.', 1000),
            status: 'ready',
            priority: VALID_PRIORITIES.has(nt.priority) ? nt.priority : 'normal',
            ai_recommended_priority: 'normal',
            priority_reason: 'Created during Daily Review.',
            user_priority_override: true,
            estimated_duration_minutes: 30,
            due_date: null,
            scheduled_for: nt.for_tomorrow !== false ? tomorrowIso : null,
            recurrence_rule: null,
            task_source: 'daily_review',
            source_ref_id: null,
            execution_mode: 'assisted',
            action_type: 'analysis',
            risk_level: 'low',
            approval_required: false,
            approved_for_execution: false,
            approved_at: null,
            verification_criteria: 'Confirm completion.',
            verification_status: 'not_started',
            verification_details: null,
            progress_percent: 0,
            retry_count: 0,
            max_retries: 3,
            dependency_ids: [],
            created_at: ts,
            updated_at: ts,
            completed_at: null,
          }
          store.tasks.unshift(taskObj)
          createdTasks.push(taskObj)
        }

        const ts = nowIso()
        let rec = store.dailyReviews.find(r => r.review_date === targetDate)
        const reviewRec: DailyReviewRecord = {
          id: rec?.id || crypto.randomUUID(),
          review_date: targetDate,
          timezone: tzName,
          completed_task_ids: completedIds,
          confirmed_accomplishments: Array.isArray(body.confirmed_accomplishments)
            ? body.confirmed_accomplishments.map((x: any) => sanitizeText(x, 240)).filter(Boolean)
            : [],
          reflection_notes: sanitizeText(body.reflection_notes, 3000),
          carry_forward_task_ids: movedIds,
          tomorrow_priority_task_ids: reprioIds,
          snapshot: { created_count: createdTasks.length },
          created_at: rec?.created_at || ts,
          updated_at: ts,
        }
        if (rec) {
          Object.assign(rec, reviewRec)
        } else {
          store.dailyReviews.unshift(reviewRec)
        }
        saveStore(store)
        const out = computeDailyReview(store, targetDate, tzName)
        sendJson(200, {
          ...out,
          actions_applied: {
            completed_task_ids: completedIds,
            moved_to_tomorrow_ids: movedIds,
            reprioritized_ids: reprioIds,
            created_tasks: createdTasks,
          },
        })
        return true
      } catch (e: any) {
        sendJson(400, { detail: e?.message || 'Could not save daily review.' })
        return true
      }
    }
  }

  if (pathname === '/daily-reviews' && req.method === 'GET') {
    const store = ensureProactiveSlice(loadStore())
    sendJson(200, store.dailyReviews.slice(0, 14))
    return true
  }

  if (pathname === '/focus-sessions' && req.method === 'GET') {
    const store = ensureProactiveSlice(loadStore())
    sendJson(200, store.focusSessions.slice(0, 20).map(f => hydrateFocusSession(store, f)))
    return true
  }

  if (pathname === '/focus-sessions/active' && req.method === 'GET') {
    const store = ensureProactiveSlice(loadStore())
    sendJson(200, { active_session: getActiveFocusSession(store) })
    return true
  }

  if (pathname === '/focus-sessions/start' && req.method === 'POST') {
    try {
      const store = ensureProactiveSlice(loadStore())
      const body = await readJson<{ task_id?: string; planned_minutes?: number; objective?: string }>()
      const existing = getActiveFocusSession(store)
      if (existing) {
        sendJson(400, {
          detail: `A Focus Mode session for '${existing.task_title_snapshot}' is already ${existing.status}. End it before starting a new one.`,
        })
        return true
      }
      const task = store.tasks.find(t => t.id === body.task_id)
      if (!task) {
        sendJson(404, { detail: `Task '${body.task_id}' not found.` })
        return true
      }
      if (['completed', 'cancelled'].includes(task.status)) {
        sendJson(400, { detail: `Cannot start focus session on a ${task.status} task.` })
        return true
      }
      const planned = typeof body.planned_minutes === 'number' ? Math.max(1, Math.min(240, Math.floor(body.planned_minutes))) : 25
      const ts = nowIso()
      const fs: FocusSessionRecord = {
        id: crypto.randomUUID(),
        task_id: task.id,
        project_id: task.project_id,
        task_title_snapshot: task.title,
        objective: sanitizeText(body.objective || task.description || task.title, 500),
        verification_criteria: sanitizeText(task.verification_criteria || 'Confirm work output meets task objective.', 400),
        status: 'active',
        planned_minutes: planned,
        elapsed_seconds: 0,
        last_resumed_at: ts,
        started_at: ts,
        paused_at: null,
        ended_at: null,
        reflection_note: '',
        follow_up_task_id: null,
        created_at: ts,
        updated_at: ts,
      }
      store.focusSessions.unshift(fs)
      saveStore(store)
      sendJson(201, hydrateFocusSession(store, fs))
      return true
    } catch (e: any) {
      sendJson(400, { detail: e?.message || 'Could not start focus session.' })
      return true
    }
  }

  const focusPauseMatch = /^\/focus-sessions\/([^/]+)\/pause$/.exec(pathname)
  if (focusPauseMatch && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const fs = store.focusSessions.find(f => f.id === focusPauseMatch[1])
    if (!fs) {
      sendJson(404, { detail: 'Focus session not found.' })
      return true
    }
    if (fs.status !== 'active') {
      sendJson(400, { detail: `Cannot pause focus session in '${fs.status}' state.` })
      return true
    }
    if (fs.last_resumed_at) {
      const ms = Date.parse(fs.last_resumed_at)
      if (!Number.isNaN(ms)) fs.elapsed_seconds += Math.max(0, Math.floor((Date.now() - ms) / 1000))
    }
    const ts = nowIso()
    fs.status = 'paused'
    fs.paused_at = ts
    fs.last_resumed_at = null
    fs.updated_at = ts
    saveStore(store)
    sendJson(200, hydrateFocusSession(store, fs))
    return true
  }

  const focusResumeMatch = /^\/focus-sessions\/([^/]+)\/resume$/.exec(pathname)
  if (focusResumeMatch && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const fs = store.focusSessions.find(f => f.id === focusResumeMatch[1])
    if (!fs) {
      sendJson(404, { detail: 'Focus session not found.' })
      return true
    }
    if (fs.status !== 'paused') {
      sendJson(400, { detail: `Cannot resume focus session in '${fs.status}' state.` })
      return true
    }
    const ts = nowIso()
    fs.status = 'active'
    fs.last_resumed_at = ts
    fs.paused_at = null
    fs.updated_at = ts
    saveStore(store)
    sendJson(200, hydrateFocusSession(store, fs))
    return true
  }

  const focusEndMatch = /^\/focus-sessions\/([^/]+)\/end$/.exec(pathname)
  if (focusEndMatch && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const fs = store.focusSessions.find(f => f.id === focusEndMatch[1])
    if (!fs) {
      sendJson(404, { detail: 'Focus session not found.' })
      return true
    }
    if (!['active', 'paused'].includes(fs.status)) {
      sendJson(400, { detail: `Focus session is already ${fs.status}.` })
      return true
    }
    const body = await readJson<{ outcome?: string; reflection_note?: string; follow_up_task_title?: string }>().catch(() => ({} as any))
    const outcome = (body.outcome || 'completed').trim().toLowerCase()
    if (!['completed', 'stopped'].includes(outcome)) {
      sendJson(400, { detail: "Focus session end outcome must be 'completed' or 'stopped'." })
      return true
    }
    if (fs.status === 'active' && fs.last_resumed_at) {
      const ms = Date.parse(fs.last_resumed_at)
      if (!Number.isNaN(ms)) fs.elapsed_seconds += Math.max(0, Math.floor((Date.now() - ms) / 1000))
    }
    const ts = nowIso()
    fs.status = outcome as any
    fs.ended_at = ts
    fs.last_resumed_at = null
    fs.reflection_note = sanitizeText(body.reflection_note, 1000)
    fs.updated_at = ts

    let followUpTask: any = null
    if (body.follow_up_task_title && body.follow_up_task_title.trim()) {
      followUpTask = {
        id: crypto.randomUUID(),
        plan_id: null,
        project_id: fs.project_id,
        parent_task_id: null,
        phase_name: 'Focus Follow-up',
        title: sanitizeText(body.follow_up_task_title, 200),
        description: `Follow-up created from Focus session on '${fs.task_title_snapshot}'.`,
        status: 'ready',
        priority: 'normal',
        ai_recommended_priority: 'normal',
        priority_reason: 'Follow-up from focus session.',
        user_priority_override: false,
        estimated_duration_minutes: 25,
        due_date: null,
        scheduled_for: null,
        recurrence_rule: null,
        task_source: 'focus_session',
        source_ref_id: fs.id,
        execution_mode: 'assisted',
        action_type: 'analysis',
        risk_level: 'low_risk',
        approval_required: false,
        approved_for_execution: false,
        approved_at: null,
        verification_criteria: 'Confirm follow-up completion.',
        verification_status: 'not_started',
        verification_details: null,
        progress_percent: 0,
        retry_count: 0,
        max_retries: 3,
        dependency_ids: [],
        created_at: ts,
        updated_at: ts,
        completed_at: null,
      }
      fs.follow_up_task_id = followUpTask.id
      store.tasks.unshift(followUpTask)
    }

    // NEVER auto-mark target task completed when Focus Mode ends
    saveStore(store)
    const out = hydrateFocusSession(store, fs)
    sendJson(200, followUpTask ? { ...out, follow_up_task: followUpTask } : out)
    return true
  }

  if (pathname === '/scheduler/status' && req.method === 'GET') {
    const store = ensureProactiveSlice(loadStore())
    sendJson(200, getSchedulerStatusPayload(store))
    return true
  }

  if (pathname === '/notifications/preferences') {
    const store = ensureProactiveSlice(loadStore())
    if (req.method === 'GET') {
      sendJson(200, store.intelligencePreferences)
      return true
    }
    if (req.method === 'PUT') {
      try {
        const body = await readJson<Partial<IntelligencePreferencesRecord>>()
        const cur = store.intelligencePreferences
        const nextTz = body.timezone !== undefined ? validateTimezone(body.timezone) : cur.timezone
        const perm = body.browser_permission_state !== undefined ? String(body.browser_permission_state).toLowerCase() : cur.browser_permission_state
        if (!VALID_PERM_STATES.has(perm)) throw new Error('Invalid browser_permission_state.')
        const next: IntelligencePreferencesRecord = {
          ...cur,
          ...body,
          timezone: nextTz,
          browser_permission_state: perm as any,
          browser_notifications_enabled: perm === 'denied' ? false : Boolean(body.browser_notifications_enabled ?? cur.browser_notifications_enabled),
          updated_at: nowIso(),
        }
        store.intelligencePreferences = next
        saveStore(store)
        syncNodeScheduler(loadStore, saveStore)
        sendJson(200, { preferences: next, scheduler_status: getSchedulerStatusPayload(store) })
        return true
      } catch (e: any) {
        sendJson(400, { detail: e?.message || 'Invalid preferences update.' })
        return true
      }
    }
  }

  if (pathname === '/notifications' && req.method === 'GET') {
    const store = ensureProactiveSlice(loadStore())
    const unreadOnly = parsedUrl.searchParams.get('unread_only') === 'true'
    const list = unreadOnly ? store.proactiveNotifications.filter(n => !n.read_at) : store.proactiveNotifications
    sendJson(200, list.slice(0, 30))
    return true
  }

  if (pathname === '/notifications/read-all' && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const ts = nowIso()
    let cnt = 0
    for (const n of store.proactiveNotifications) {
      if (!n.read_at) {
        n.read_at = ts
        n.delivery_status = 'acknowledged'
        cnt += 1
      }
    }
    saveStore(store)
    sendJson(200, { marked_read: cnt })
    return true
  }

  const notifReadMatch = /^\/notifications\/([^/]+)\/read$/.exec(pathname)
  if (notifReadMatch && req.method === 'POST') {
    const store = ensureProactiveSlice(loadStore())
    const n = store.proactiveNotifications.find(x => x.id === notifReadMatch[1])
    if (!n) {
      sendJson(404, { detail: 'Notification not found.' })
      return true
    }
    if (!n.read_at) n.read_at = nowIso()
    n.delivery_status = 'acknowledged'
    saveStore(store)
    sendJson(200, n)
    return true
  }

  if ((pathname === '/proactive/stream' || pathname === '/daily-briefing/stream') && (req.method === 'GET' || req.method === 'POST')) {
    res.writeHead(200, {
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      Connection: 'keep-alive',
    })
    try {
      const store = ensureProactiveSlice(loadStore())
      const tz = parsedUrl.searchParams.get('timezone')
      sendSse(res, 'briefing_started', { timezone: tz || store.intelligencePreferences.timezone })
      const briefing = generateDailyBriefing(store, true, tz)
      sendSse(res, 'briefing_completed', { briefing })
      sendSse(res, 'priorities_updated', { priorities: briefing.top_priorities })
      sendSse(res, 'project_health_updated', { projects: briefing.active_projects_overview })
      for (const a of (briefing.risks?.alerts || []).slice(0, 5)) {
        sendSse(res, 'deadline_alert', a)
      }
      const sugs = generateProactiveSuggestions(store, tz)
      for (const s of sugs.slice(0, 6)) {
        sendSse(res, 'suggestion_created', s)
      }
      saveStore(store)
      sendSse(res, 'scheduler_status', getSchedulerStatusPayload(store))
    } catch (e: any) {
      sendSse(res, 'task_error', { detail: e?.message || 'Proactive stream failed.' })
    }
    res.end()
    return true
  }

  return false
}
