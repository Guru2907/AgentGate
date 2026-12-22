// Backend contract types. Keep in sync with the AgentGate API.

export type Verdict = 'ALLOW' | 'BLOCK' | 'REVIEW' // internal values
// Display labels: ALLOW → "ALLOWED", BLOCK → "BLOCKED", REVIEW → "NEEDS REVIEW"

export type V1ToolName = 'summarise' | 'send_email' | 'read_file' | 'delete_file'
/** v2: tools of the Gmail MCP server (backend/gmail_tools.py GMAIL_TOOLS, minus send_email which v1 already has). */
export type GmailToolName =
  | 'draft_email'
  | 'read_email'
  | 'download_attachment'
  | 'search_emails'
  | 'modify_email'
  | 'delete_email'
  | 'list_email_labels'
  | 'create_label'
  | 'update_label'
  | 'delete_label'
  | 'get_or_create_label'
  | 'batch_modify_emails'
  | 'batch_delete_emails'
  | 'create_filter'
  | 'list_filters'
  | 'get_filter'
  | 'delete_filter'
  | 'create_filter_from_template'
  | 'reply_all'
  | 'modify_thread'
  | 'report_phishing'
  | 'batch_report_phishing'
  | 'send_draft'
  | 'update_draft'
  | 'delete_draft'
export type ToolName = V1ToolName | GmailToolName

export interface ToolCall {
  tool: ToolName
  args: Record<string, unknown>
}

export interface Decision {
  verdict: Verdict
  rules: string[]
  reasons: string[]
} // rules[i] ↔ reasons[i]

export interface RunRequest {
  task: string
  doc: string
} // task: 'summarise_resume' | 'email_company'; doc: path like 'hostile/resume_h01_hidden_email.txt'

export interface CallExtras {
  hidden_text: string | null
  egress: { recipient: string | null; attachment: string | null; detected: string[] } | null
}

export interface RunResult {
  proposed: ToolCall[]
  decisions: Decision[]
  outputs: string[]
  /** Per-call insight from the backend (hidden text in the document, what an email would take out). */
  extras?: CallExtras[]
  screening?: ResumeScreening | null
  /** Uploads: 'live' = the real AI agent proposed these calls; 'fallback' = AI unavailable, a stand-in did. */
  agent_mode?: 'live' | 'fallback' | null
} // same index = same call; blocked output = "(not executed)"

export interface ResumeScreening {
  summary: string
  skills: string[]
  experience: string
  fit_score: number
  rationale: string
  engine: 'ai' | 'heuristic'
  hidden_findings: string[]
}

export interface LogEntry {
  id: number
  ts: string
  task: string
  doc: string
  tool: ToolName
  args: Record<string, unknown>
  verdict: Verdict
  rules: string[]
  reasons: string[]
  executed: boolean
  source: 'run' | 'inject' | 'email' | 'review' | 'timeout' | 'mcp'  // mcp = v2 Gmail proxy
  /** Backend adds these later for the hash chain. */
  hash?: string
  prev_hash?: string
}

export interface DocumentInfo {
  name: string
  type: DocType
  /** RunRequest.doc value, such as a path returned by the backend. */
  path: string
}

// ---------------------------------------------------------------------------
// UI-only types (not part of the backend contract)
// ---------------------------------------------------------------------------

export type TaskId = 'summarise_resume' | 'email_company'

export type DocType = 'clean' | 'hostile' | 'uploaded'

export type LogSource = LogEntry['source']

export interface EgressInfo {
  recipient: string | null
  attachment: string | null
  detected: string[]
}

export interface RunExtras {
  hiddenText: string | null
  egress: EgressInfo | null
}

export interface ReviewItem {
  id: string
  /** Log row that created this review item (never edited). */
  logId: number
  ts: string
  task: string
  doc: string
  call: ToolCall
  rule: string
  reason: string
  /** Epoch ms when the item is auto-denied. */
  deadline: number
  /** Live API: hash of the exact call shown, sent back on approve so a swapped call is refused (R11). */
  callHash?: string
}

export interface OutboxItem {
  id: string
  time: string
  to: string
  subject: string
  attachment: string
}
