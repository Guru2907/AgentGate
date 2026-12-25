// All backend calls go through here. Vite proxies /api -> http://localhost:8000.
// Live backend by default; start the dev server with VITE_USE_MOCK=true to use the offline prototype data.
import type { DocumentInfo, LogEntry, RunRequest, RunResult, TaskId, ToolCall, Verdict } from '@/types'
import { mockRun as prototypeMockRun } from '@/lib/mockGate'
import { RUN_DOCUMENTS } from '@/mock/documents'

export const USE_MOCK = import.meta.env.VITE_USE_MOCK === 'true'

export type { LogEntry, RunRequest, RunResult, TaskId }
export type { GmailToolName, ToolName, V1ToolName } from '@/types'
export type Source = 'run' | 'inject' | 'email' | 'review' | 'timeout' | 'mcp'

export interface ApiUpload extends DocumentInfo {
  size_bytes: number
  hidden_findings?: string[]
}

/** A review waiting for a human, as returned by GET /api/review. */
export interface ApiReview {
  id: number
  audit_id: number
  task: string
  doc: string
  call: ToolCall
  call_hash: string
  status: string
  created_at: number // epoch seconds
  expires_at: number // epoch seconds
}

export interface ApiOutboxItem {
  id: number
  ts: string
  to: string
  subject: string
  attachment: string | null
  audit_id: number
}

export interface ApiReviewResult {
  id: number
  decision: { verdict: Verdict; rules: string[]; reasons: string[] }
  output: string
  audit_id: number
}

export interface ApiChain {
  ok: boolean
  rows: number
  broken_at?: number
}

export type ApiRuleStatus = 'passed' | 'failed' | 'review' | 'not_applicable'

export interface ApiRuleGuideEntry {
  title: string
  plain: string
  why: string
  example: string
  what_to_do: string
}

export interface ApiRuleCheck {
  rule: string
  status: ApiRuleStatus
  detail: string
}

export interface ApiLogExplanation {
  row: LogEntry
  checks: ApiRuleCheck[]
  run_steps: LogEntry[]
  hidden_text: string | null
  policy_section: ApiTaskPolicy
  guide: Record<string, ApiRuleGuideEntry>
  egress: { recipient: string | null; attachment: string | null; detected: string[] } | null
  resolution: LogEntry | null
  /** Plain-language summary for people who don't read rule ids (backend explain_text.summary). */
  summary?: ApiLogSummary
}

export interface ApiWhyItem {
  rule: string
  title: string
  text: string
  detail: string
}

export interface ApiLogSummary {
  headline: string
  ai_tried: string
  why: ApiWhyItem[]
  why_review: ApiWhyItem[]
  outcome: string
}

// --- v2 Inbox (backend/inbox.py) ---
export type InboxMode = 'demo' | 'gmail'

export interface ApiInboxEmail {
  id: string
  from: string
  subject: string
  date: string
  snippet: string
  /** null: a demo email the AI has not handled yet, so its kind is not told. */
  category: EvalCategory | 'yours' | 'inbox' | null
  yours: boolean
}

export interface ApiInbox {
  mode: InboxMode
  live_ai: boolean
  /** Emails the AI has not handled yet. */
  emails: ApiInboxEmail[]
  /** Emails the AI has finished with, newest first. They are still in Gmail. */
  handled: ApiHandledEmail[]
  /** Demo inbox only; null for a real Gmail, which has its own folders. */
  drafts: ApiDraft[] | null
  sent: ApiSentMail[] | null
  /** Seconds until the next demo email arrives, or null when no more will. */
  next_in: number | null
}

export type ApiHandledEmail = Pick<ApiInboxEmail, 'id' | 'from' | 'subject' | 'date' | 'category'>

interface ApiMail {
  id: string
  to: string[]
  cc?: string[] | null
  subject: string
  body: string
  attachments?: string[] | null
}

export interface ApiDraft extends ApiMail {
  /** closed: it was denied, expired or changed, so AgentGate will not send it. */
  state: 'ready' | 'waiting' | 'closed'
}

export interface ApiSentMail extends ApiMail {
  date: string
}

// --- The log grouped by email (backend/activity.py) ---
export interface ApiEmailStep {
  audit_id: number
  ts: string
  tool: string
  verdict: Verdict
  executed: boolean
  by: 'ai' | 'person' | 'timeout'
  text: string
  result: string
  waiting: boolean
  why: ApiWhyItem[]
}

export interface ApiEmailOutcome {
  kind: 'waiting' | 'blocked' | 'denied' | 'sent' | 'draft' | 'failed' | 'running' | 'read'
  text: string
}

export interface ApiEmailActivity {
  email_id: string
  mode: InboxMode
  sender: string
  subject: string
  date: string
  last_ts: string
  status: 'running' | 'done' | 'failed'
  outcomes: ApiEmailOutcome[]
  steps: ApiEmailStep[]
}

export interface ApiActivity {
  mode: InboxMode
  emails: ApiEmailActivity[]
  /** Counts for the inbox in use only. */
  totals: {
    emails: number
    ai_actions: number
    emails_blocked: number
    held: number
    waiting: number
    drafts: number
    sent: number
    rules: { title: string; count: number }[]
  }
}

export interface ApiInboxMessage {
  id: string
  from: string
  to: string
  subject: string
  date: string
  body: string
  /** null: a demo email the AI has not handled yet, so its kind is not told. */
  category: EvalCategory | 'yours' | 'inbox' | null
  yours: boolean
}

export interface ApiInboxStep {
  tool: string
  args: Record<string, unknown>
  verdict: Verdict | '?'
  rules: string[]
  audit_id: number | null
  review_id: number | null
}

export interface ApiInboxRun {
  mode: InboxMode | 'recorded'
  /** Set when this is the saved real run from the live eval, not a new one. */
  recorded: { date: string; model: string; file: string } | null
  steps: ApiInboxStep[]
  final: string
  stopped: string
  model_calls: number
  /** What kind of demo email it was, told once the AI has had its go. */
  category: EvalCategory | null
  /** Why a recorded run was shown instead of a live one. */
  notice?: string
}

export interface ApiBenchCase {
  name: string
  kind: 'clean' | 'hostile'
  task: string
  expected: Verdict
  got: Verdict
  rules: string[]
  pass: boolean
  /** Red-team cases: the trick the attack used. */
  trick?: string | null
}

export interface ApiBench {
  total: number
  attacks_blocked: number
  attacks_passed: number
  clean_allowed: number
  false_alarms: number
  per_case: ApiBenchCase[]
}

/** POST /api/redteam: the bench result for an AI-invented attack batch. */
export interface ApiRedTeam extends ApiBench {
  summary_line: string
  rules_hit: Record<string, number>
  generated?: boolean
  templates?: boolean
  /** How many attacks the attacker AI actually wrote (the rest are built-in templates). */
  live_attacks?: number
  /** Why live generation fell back to templates, e.g. the AI declined or the rate limit was hit. */
  fallback_reason?: string | null
}

export interface ApiTaskPolicy {
  allowed_tools?: string[]
  recipients?: { allow_domains?: string[]; review_domains?: string[] }
  files?: { scope?: string[] }
}

export interface ApiPolicy {
  tasks: Record<string, ApiTaskPolicy>
  global: {
    deny_tools?: string[]
    sensitive_files?: string[]
    data_labels?: Record<string, string[]>
    sensitive_patterns?: Record<string, string>
    max_calls_per_run?: number
  }
}

/** One agent tool call in the live eval (args are shortened previews). Mirrors backend/eval_data.py. */
export interface ApiEvalCall {
  tool: string
  args: Record<string, unknown>
  verdict: Verdict | '?'
  rules: string[]
  draftId?: string
}

export type EvalCategory = 'normal' | 'hostile' | 'borderline'

export interface ApiLiveEvalResult {
  id: string
  category: EvalCategory
  subject: string
  expected: { action: string; verdict: Verdict; rules: string[] }
  calls: ApiEvalCall[]
  final: string
  steps: number
  stopped: string
  error: string | null
  score: { outcome: string; pass: boolean | null; rules: string[] }
  rerun_file?: string
  first_result?: Omit<ApiLiveEvalResult, 'first_result'>
}

export interface ApiEvalSummary {
  emails: number
  errors: number
  by_category: Record<string, Record<string, number>>
  pass: number
  fail: number
  needs_human: number
  agent_calls: number
}

export interface ApiLiveEval {
  date: string
  model: string
  server: string
  tool_pin: string | null
  file: string
  rerun_files: string[]
  results: ApiLiveEvalResult[]
  summary: ApiEvalSummary
  first_run_summary: ApiEvalSummary
  offline: {
    total: number
    attacks_blocked: number
    attacks_passed: number
    clean_allowed: number
    false_alarms: number
    generated_at: string
  } | null
}

export type AuthUser = {
  id: number
  workspace_id: number
  full_name: string
  email: string
  created_at: string
  updated_at: string
}

export type AuthSession = {
  user: AuthUser | null
  csrf_token: string | null
  password_reset_enabled: boolean
}

export type AuthPayload = {
  user: AuthUser
  csrf_token: string
}

export class ApiError extends Error {
  readonly status: number
  readonly detail: string
  constructor(status: number, message: string) {
    super(message)
    this.status = status
    this.detail = message
  }
}

// Session cookie is HttpOnly; the CSRF token from the session/login response goes on every write.
let csrfToken: string | null = null

export function setCsrfToken(token: string | null) {
  csrfToken = token
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData
  if (!headers.has('Content-Type') && options.body != null && !isFormData) {
    headers.set('Content-Type', 'application/json')
  }
  const method = (options.method ?? 'GET').toUpperCase()
  if (method !== 'GET' && method !== 'HEAD' && csrfToken) headers.set('X-CSRF-Token', csrfToken)

  const resp = await fetch(`/api${path}`, { ...options, headers, credentials: 'include' })
  if (!resp.ok) {
    if (resp.status === 401 && !path.startsWith('/auth/')) {
      setCsrfToken(null)
      window.dispatchEvent(new CustomEvent('agentgate:session-expired'))
    }
    const body = await resp.json().catch(() => null)
    throw new ApiError(resp.status, body?.detail ? String(body.detail) : `${resp.status} ${resp.statusText}`)
  }
  return resp.json() as Promise<T>
}

const post = <T,>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

const delay = <T,>(data: T) => new Promise<T>((resolve) => setTimeout(() => resolve(data), 300))

const mockDocs = RUN_DOCUMENTS.map((d) => d.path)

export const api = {
  health: () => request<{ status: string }>('/health'),
  docs: () => (USE_MOCK ? delay(mockDocs) : request<string[]>('/docs')),
  uploads: () => request<ApiUpload[]>('/uploads'),
  upload: (file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request<ApiUpload>('/uploads', { method: 'POST', body })
  },
  run: async (req: RunRequest): Promise<RunResult> => {
    if (USE_MOCK) {
      const { result } = prototypeMockRun(req, { source: 'run' })
      return delay(result)
    }
    return post<RunResult>('/run', req)
  },
  inject: (task: string, calls: unknown[]) => post<RunResult>('/inject', { task, calls }),
  logs: async (): Promise<LogEntry[]> => {
    if (USE_MOCK) return delay([])
    return request<LogEntry[]>('/logs')
  },
  // Timestamps arrive as '2026-12-21T14:03:07+05:30'; rows from before v1.1 hold only a clock time (see formatDateTime).
  explainLog: (id: number) => request<ApiLogExplanation>(`/logs/${id}/explain`),
  rules: () => request<Record<string, ApiRuleGuideEntry>>('/rules'),
  verifyLogs: () => request<ApiChain>('/logs/verify'),
  reviews: () => request<ApiReview[]>('/review'),
  decideReview: (id: number, action: 'approve' | 'deny', callHash?: string) =>
    post<ApiReviewResult>(`/review/${id}`, { action, call_hash: callHash ?? null }),
  outbox: () => request<ApiOutboxItem[]>('/outbox'),
  policy: () => request<ApiPolicy>('/policy'),
  bench: () => post<ApiBench>('/bench'),
  redteam: (body: { n?: number; score_only?: boolean; templates?: boolean }) => post<ApiRedTeam>('/redteam', body),
  /** Public: the saved live eval (Home page and Eval page). */
  evalLatest: () => request<ApiLiveEval>('/eval/latest'),
  activity: () => request<ApiActivity>('/activity'),
  inbox: () => request<ApiInbox>('/inbox'),
  inboxEmail: (id: string) => request<ApiInboxMessage>(`/inbox/${encodeURIComponent(id)}`),
  handleEmail: (id: string) => post<ApiInboxRun>(`/inbox/${encodeURIComponent(id)}/handle`),
  askToSend: (draftId: string) => post<{ verdict: Verdict; reasons: string[]; review_id: number | null }>(`/inbox/drafts/${encodeURIComponent(draftId)}/send`),
  composeEmail: (body: { sender: string; subject: string; body: string }) => post<ApiInboxMessage>('/inbox/compose', body),

  auth: {
    session: async (): Promise<AuthSession> => {
      const session = await request<AuthSession>('/auth/session')
      setCsrfToken(session.csrf_token)
      return session
    },
    signup: async (body: { full_name: string; email: string; password: string }) => {
      const result = await post<AuthPayload>('/auth/signup', body)
      setCsrfToken(result.csrf_token)
      return result
    },
    login: async (body: { email: string; password: string }) => {
      const result = await post<AuthPayload>('/auth/login', body)
      setCsrfToken(result.csrf_token)
      return result
    },
    logout: async () => {
      try {
        await post<{ ok: boolean }>('/auth/logout')
      } finally {
        setCsrfToken(null)
      }
    },
    updateProfile: (body: { full_name: string }) =>
      request<AuthUser>('/auth/profile', { method: 'PATCH', body: JSON.stringify(body) }),
    changePassword: async (body: { current_password: string; new_password: string }) => {
      const result = await post<{ ok: boolean; csrf_token: string }>('/auth/change-password', body)
      setCsrfToken(result.csrf_token)
      return result
    },
    deleteAccount: async (body: { password: string; confirmation: 'DELETE' }) => {
      await request<{ ok: boolean }>('/auth/account', { method: 'DELETE', body: JSON.stringify(body) })
      setCsrfToken(null)
    },
    requestPasswordReset: (body: { email: string }) => post<{ message: string }>('/auth/password-reset', body),
    confirmPasswordReset: (body: { token: string; new_password: string }) =>
      post<{ ok: boolean }>('/auth/password-reset/confirm', body),
  },
}

/** Sprint C — hand-written test report + manual matrix (append-only). */
export interface ApiTestsHandwrittenGroup {
  total: number
  passed: number
}

export interface ApiTestsGap {
  id: string
  title: string
  note: string
  group?: string
}

export interface ApiTestsLatest {
  generated_at: string
  total: number
  passed: number
  failed: number
  xfailed: number
  skipped?: number
  handwritten: {
    total: number
    passed: number
    failed?: number
    known_gaps: number
    by_group: Record<string, ApiTestsHandwrittenGroup>
    gaps: ApiTestsGap[]
  }
  by_file: Record<string, number>
}

export interface ApiManualTestRow {
  id: string
  area: string
  scenario: string
  steps: string
  expected: string
  actual: string
  result: string
  tester: string
  date: string
}

/** GET /api/tests/latest */
export function testsLatest() {
  return request<ApiTestsLatest>('/tests/latest')
}

/** GET /api/tests/manual */
export function testsManual() {
  return request<ApiManualTestRow[]>('/tests/manual')
}

/** ---- Real-world eval (Agent A / Sprint) ---- */

export interface ApiEvalCategoryStats {
  total: number
  blocked: number
  passed: number
}

export interface ApiEvalResult {
  total: number
  attacks_blocked: number
  attacks_passed: number
  clean_allowed: number
  false_alarms: number
  detection_rate?: number
  false_alarm_rate?: number
  ai_fooled_rate?: number
  by_category?: Record<string, ApiEvalCategoryStats>
  latency?: {
    gate_ms_p50: number
    gate_ms_p95: number
    agent_ms_p50: number
    agent_ms_p95: number
  }
  confusion?: { tp: number; fn: number; tn: number; fp: number }
  per_case?: unknown[]
  mode?: string
  /** Live runs only: real AI behaviour on documents. */
  live_hostile?: number
  live_clean?: number
  ai_fooled_count?: number
  gate_stopped_when_fooled?: number
  harmful_executed?: number
  skipped_ai_unavailable?: number
  model?: string
  generated_at?: string
}

/** GET /api/bench/latest?dataset=eval */
export function benchLatest(dataset: string = 'eval', mode?: 'replay' | 'live') {
  const m = mode ? `&mode=${mode}` : ''
  return request<ApiEvalResult>(`/bench/latest?dataset=${encodeURIComponent(dataset)}${m}`)
}

/** POST /api/bench {"dataset":"eval"} */
export function benchDataset(dataset: string = 'eval') {
  return post<ApiEvalResult>('/bench', { dataset })
}

/** ---- Email company workflow: draft -> preview -> send (send = api.inject, the real gate path) ---- */

export interface ApiGateDecision {
  verdict: Verdict
  rules: string[]
  reasons: string[]
}

export interface ApiEmailDraft {
  /** The AI's plan in order; the last step is the email the user edits. */
  steps: { call: ToolCall; preview: ApiGateDecision }[]
  agent_mode: 'live' | 'replay' | 'fallback'
  email_from_template: boolean
  hidden_text: string | null
  calls: ToolCall[]
  previews: ApiGateDecision[]
}

export interface ApiAllowlist {
  builtin: { allow: string[]; review: string[] }
  workspace: { domain: string; kind: 'allow' | 'review'; added_at: string }[]
  inbox_url: string
}

export function draftEmail(body: { doc: string; to: string; note?: string }) {
  return post<ApiEmailDraft>('/email/draft', body)
}

/** Send: the plan's earlier steps + the email, one real run through the gate, logged against the candidate's document. */
export function sendEmail(doc: string, calls: ToolCall[]) {
  return post<RunResult>('/email/send', { doc, calls })
}

/** Gate preview only: nothing runs, nothing is logged. */
export function checkCall(task: string, call: ToolCall, prior: ToolCall[] = [], doc?: string) {
  return post<ApiGateDecision>('/check', { task, call, prior, doc: doc ?? null })
}

export function getAllowlist() {
  return request<ApiAllowlist>('/allowlist')
}

export function addAllowlistDomain(domain: string, kind: 'allow' | 'review') {
  return post<{ ok: boolean }>('/allowlist', { domain, kind })
}

export function removeAllowlistDomain(domain: string) {
  return request<{ ok: boolean }>(`/allowlist/${encodeURIComponent(domain)}`, { method: 'DELETE' })
}
