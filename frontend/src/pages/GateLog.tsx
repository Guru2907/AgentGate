import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Check, CircleX, Compass, Copy, Minus, Mail, Search, SearchX, TriangleAlert, X, type LucideIcon } from 'lucide-react'

import { api, type ApiChain, type ApiLogExplanation, type ApiLogSummary, type ApiWhyItem, type ApiRuleGuideEntry, type ApiRuleStatus } from '@/api'
import type { LogEntry, Verdict } from '@/types'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { ChainChip } from '@/components/ChainChip'
import { GATE_LOG_TOUR, useTour } from '@/components/OnboardingTour'
import { CornerMarks } from '@/components/CornerMarks'
import { EgressPreview } from '@/components/EgressPreview'
import { EmailActivityList } from '@/components/EmailActivity'
import { EmptyState } from '@/components/EmptyState'
import { FieldList } from '@/components/FieldList'
import { PageHeader } from '@/components/PageHeader'
import { Skeleton } from '@/components/ui/skeleton'
import { VerdictBadge } from '@/components/VerdictBadge'
import { docName, formatDateTime, formatTime, ruleShortId, senderName, shortHash } from '@/lib/format'
import { useActivity } from '@/lib/useActivity'
import { cn } from '@/lib/utils'
import { useStore } from '@/state/store'

type Filter = 'all' | Verdict

/** The Inbox page's own reads of the real inbox (backend/inbox.py PAGE_DOC): logged, but not something the AI did. */
const PAGE_DOC = 'gmail:inbox-page'
/** "Ask to send" on a draft (backend/activity.py ASKED_DOC): the person asked, not the AI. */
const ASKED_DOC = 'gmail:demo-asked-by-you'

/** One row in plain words. */
function whatHappened(e: LogEntry): string {
  if (e.doc === PAGE_DOC) return e.tool === 'read_email' ? 'The Inbox page opened an email' : 'The Inbox page listed your inbox'
  if (e.source === 'review' || e.source === 'timeout') return humanDecisionLabel(e)
  if (e.doc === ASKED_DOC) return 'You asked to send a draft'
  const who = e.source === 'inject' ? 'A direct test call' : e.source === 'email' ? 'The Send button' : 'The AI'
  return `${who} ${actionText(e)}`
}

const TABS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'ALLOW', label: 'Allowed' },
  { value: 'BLOCK', label: 'Blocked' },
  { value: 'REVIEW', label: 'Needs review' },
]

function rulesHit(entry: LogEntry): string {
  if (entry.rules.length === 0) return '—'
  return entry.rules.map((r) => ruleShortId(r) + (entry.verdict === 'REVIEW' ? ' (review)' : '')).join(', ')
}

function LiveStatus({ online }: { online: boolean | null }) {
  if (online === false) {
    return (
      <span className="text-blocked-ink inline-flex items-center gap-1.5 text-xs">
        <span aria-hidden className="bg-blocked size-1.5 rounded-full" />
        Backend offline
      </span>
    )
  }
  return (
    <span className="text-muted-foreground inline-flex items-center gap-1.5 text-xs">
      <span aria-hidden className="bg-allowed ag-pulse-soft size-1.5 rounded-full" />
      Live · updates every 2 s
    </span>
  )
}

/** `focusLogId` opens that entry on mount (the page remounts on every navigation). */
export function GateLog({ focusLogId = null }: { focusLogId?: number | null }) {
  const { state } = useStore()
  const startTour = useTour('gate-log', GATE_LOG_TOUR)
  const [view, setView] = useState<'email' | 'all'>('email')
  const [showPageReads, setShowPageReads] = useState(false)
  const [tab, setTab] = useState<Filter>('all')
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(focusLogId)
  const [dialogOpen, setDialogOpen] = useState(focusLogId !== null)
  // Rows added after mount animate in; seeded rows don't.
  const [initialMaxId] = useState(() => state.log[state.log.length - 1]?.id ?? 0)

  const activity = useActivity(state.log[state.log.length - 1]?.id ?? 0)
  const pageReads = useMemo(() => state.log.filter((e) => e.doc === PAGE_DOC).length, [state.log])
  const listed = useMemo(() => (showPageReads ? state.log : state.log.filter((e) => e.doc !== PAGE_DOC)), [state.log, showPageReads])
  const newestFirst = useMemo(() => [...listed].reverse(), [listed])
  const counts = useMemo(() => {
    const c: Record<Filter, number> = { all: listed.length, ALLOW: 0, BLOCK: 0, REVIEW: 0 }
    for (const e of listed) c[e.verdict]++
    return c
  }, [listed])

  const q = query.trim().toLowerCase()
  const allEmails = activity.status === 'ready' ? activity.data.emails : []
  const emails = allEmails.filter((e) => !q || `${e.sender} ${e.subject}`.toLowerCase().includes(q))
  const emailOf = useMemo(
    () => new Map(activity.status === 'ready' ? activity.data.emails.flatMap((e) => e.steps.map((s) => [s.audit_id, e] as const)) : []),
    [activity],
  )
  const rows = newestFirst.filter(
    (e) =>
      (tab === 'all' || e.verdict === tab) &&
      (!q ||
        `${emailOf.get(e.id)?.sender ?? ''} ${emailOf.get(e.id)?.subject ?? ''} ${e.doc} ${e.tool}`.toLowerCase().includes(q) ||
        String(e.id) === q.replace(/^#/, '')),
  )
  const filtered = tab !== 'all' || q.length > 0

  // The newest row is highlighted until the user picks another.
  const highlightedId = selectedId ?? newestFirst[0]?.id
  const selected = state.log.find((e) => e.id === highlightedId)

  function openId(id: number) {
    setSelectedId(id)
    setDialogOpen(true)
  }
  const open = (entry: LogEntry) => openId(entry.id)

  function reset() {
    setQuery('')
    setTab('all')
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Gate Log"
        description="What the AI did with each email, and what AgentGate decided."
        actions={
          <>
            <span data-tour="log-chain">
              <ChainChip />
            </span>
            <LiveStatus online={state.backendOnline} />
            <Button variant="outline" size="sm" onClick={startTour}>
              <Compass aria-hidden />
              <span className="sr-only sm:not-sr-only">Take the tour</span>
            </Button>
          </>
        }
      />

      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div role="group" aria-label="How to show the log" data-tour="log-view" className="flex gap-1.5">
            {([['email', 'By email'], ['all', 'All actions']] as const).map(([value, label]) => (
              <Button key={value} size="sm" variant={view === value ? 'secondary' : 'ghost'} aria-pressed={view === value} onClick={() => setView(value)}>
                {label}
              </Button>
            ))}
          </div>
          <div data-tour="log-search" className="relative w-full sm:w-72">
            <Search aria-hidden className="text-muted-foreground pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
            <Input
              aria-label="Search by sender or subject"
              placeholder="Search sender or subject…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Escape' && setQuery('')}
              className="pr-8 pl-8"
            />
            {query && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => setQuery('')}
                className="text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 absolute top-1/2 right-1.5 flex size-6 -translate-y-1/2 items-center justify-center rounded-md outline-none focus-visible:ring-[3px]"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
        </div>

        {view === 'email' && (
          <>
            {activity.status === 'loading' && (
              <div className="flex flex-col gap-2" aria-busy>
                {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-20 w-full" />)}
              </div>
            )}
            {activity.status === 'error' && <p role="alert" className="text-blocked-ink text-sm">{activity.message}</p>}
            {activity.status === 'ready' && emails.length === 0 && (
              <EmptyState
                icon={q ? SearchX : Mail}
                message={
                  q
                    ? 'No email matches. Clear the search to see them all.'
                    : state.log.length > 0
                      ? 'No emails here yet. Actions from before this view existed are under All actions.'
                      : 'Nothing logged yet. Open the Inbox and let the AI handle an email.'
                }
              />
            )}
            <EmailActivityList emails={emails} onOpenStep={openId} />
          </>
        )}
        {view === 'all' && (
        <Tabs value={tab} onValueChange={(v) => setTab(v as Filter)} className="gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <TabsList className="max-w-full justify-start overflow-x-auto">
            {TABS.map((t) => (
              <TabsTrigger key={t.value} value={t.value}>
                {t.label} <span className="tabular-nums">({counts[t.value]})</span>
              </TabsTrigger>
            ))}
          </TabsList>
          {pageReads > 0 && (
            <Button variant="ghost" size="sm" aria-pressed={showPageReads} onClick={() => setShowPageReads((v) => !v)}>
              {showPageReads ? 'Hide' : 'Show'} the Inbox page’s own reads ({pageReads})
            </Button>
          )}
        </div>
        <TabsContent value={tab} className="flex flex-col gap-2">
          {rows.length === 0 ? (
            <EmptyState
              icon={SearchX}
              message={
                listed.length === 0
                  ? 'No actions logged yet. Open the Inbox and let the AI handle an email.'
                  : 'No actions match. Clear the search or switch tabs.'
              }
              action={
                filtered && (
                  <Button variant="outline" size="sm" onClick={reset}>
                    Reset filters
                  </Button>
                )
              }
            />
          ) : (
            <>
              <div className="card-edge bg-card relative rounded-xl border">
                <CornerMarks marks={[{ corner: 'tl', tone: 'violet' }, { corner: 'br', tone: 'orange' }]} />
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>Time</TableHead>
                      <TableHead className="hidden sm:table-cell">Email</TableHead>
                      <TableHead>What happened</TableHead>
                      <TableHead>Verdict</TableHead>
                      <TableHead className="hidden md:table-cell">Rules hit</TableHead>
                      <TableHead className="hidden xl:table-cell">Hash</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((e) => (
                      <TableRow
                        key={e.id}
                        tabIndex={0}
                        aria-label={`Log #${e.id}, open details`}
                        data-state={e.id === highlightedId ? 'selected' : undefined}
                        onClick={() => open(e)}
                        onKeyDown={(ev) => {
                          if (ev.key === 'Enter' || ev.key === ' ') {
                            ev.preventDefault()
                            open(e)
                          }
                        }}
                        className={cn(
                          'ag-select-row focus-visible:ring-ring/50 cursor-pointer outline-none focus-visible:ring-[3px] focus-visible:ring-inset',
                          e.id > initialMaxId && 'ag-row-reveal',
                        )}
                      >
                        <TableCell className="font-mono whitespace-nowrap">
                          <span className="sm:hidden">{formatTime(e.ts).slice(0, 5)}</span>
                          <span className="hidden sm:inline">{formatTime(e.ts)}</span>
                        </TableCell>
                        <TableCell className="hidden max-w-56 sm:table-cell">
                          <EmailCell entry={e} email={emailOf.get(e.id)} />
                        </TableCell>
                        <TableCell className="min-w-32 whitespace-normal [overflow-wrap:anywhere]">
                          {/* Phones: the sender sits above the action instead of in its own column. */}
                          {emailOf.has(e.id) && <span className="text-muted-foreground block text-xs sm:hidden">{senderName(emailOf.get(e.id)!.sender)}</span>}
                          {whatHappened(e)}
                        </TableCell>
                        <TableCell>
                          <VerdictBadge verdict={e.verdict} />
                        </TableCell>
                        <TableCell className="hidden min-w-20 font-mono md:table-cell">{rulesHit(e)}</TableCell>
                        <TableCell className="text-muted-foreground hidden font-mono whitespace-nowrap xl:table-cell">
                          {shortHash(e.hash)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <p className="text-muted-foreground px-1 text-xs tabular-nums">
                Showing {rows.length} of {listed.length} actions
                {filtered && (
                  <>
                    {' · '}
                    <button type="button" onClick={reset} className="hover:text-foreground underline-offset-4 hover:underline">
                      Reset filters
                    </button>
                  </>
                )}
              </p>
            </>
          )}
        </TabsContent>
        </Tabs>
        )}
      </div>

      <Dialog open={dialogOpen && !!selected} onOpenChange={setDialogOpen}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-4xl">
          {selected && <LogDetail key={selected.id} entry={selected} resolvedBy={state.resolutions[selected.id]} />}
        </DialogContent>
      </Dialog>
    </div>
  )
}

function EmailCell({ entry, email }: { entry: LogEntry; email?: { sender: string; subject: string } }) {
  if (!email) return <span className="text-muted-foreground block truncate text-xs">{entry.doc === PAGE_DOC ? 'Your inbox' : docName(entry.doc)}</span>
  return (
    <span className="flex flex-col">
      <span className="truncate">{senderName(email.sender)}</span>
      <span className="text-muted-foreground truncate text-xs">{email.subject}</span>
    </span>
  )
}

function CopyButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      toast(`${label} copied.`)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      toast.error('Could not copy to clipboard.')
    }
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={`Copy ${label}`} onClick={copy} className="size-7">
          {copied ? <Check className="text-allowed size-3.5" /> : <Copy className="size-3.5" />}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{copied ? 'Copied' : `Copy ${label}`}</TooltipContent>
    </Tooltip>
  )
}

function HashValue({ value, label }: { value?: string; label: string }) {
  if (!value) return <span className="text-muted-foreground">—</span>
  return (
    <span className="flex items-center justify-between gap-2">
      <span className="min-w-0 break-all">{value}</span>
      <CopyButton value={value} label={label} />
    </span>
  )
}

const CHECK_STATUS: Record<ApiRuleStatus, { label: string; Icon: LucideIcon; className: string }> = {
  passed: { label: 'Passed', Icon: Check, className: 'text-allowed-ink' },
  failed: { label: 'Failed', Icon: CircleX, className: 'text-blocked-ink' },
  review: { label: 'Needs review', Icon: TriangleAlert, className: 'text-review-ink' },
  not_applicable: { label: 'Not relevant', Icon: Minus, className: 'text-muted-foreground' },
}

function actionText(entry: LogEntry): string {
  if (entry.tool === 'send_email') {
    const recipient = typeof entry.args.to === 'string' ? entry.args.to : 'an unknown address'
    return `tried to email ${recipient}`
  }
  if (entry.tool === 'read_file' || entry.tool === 'delete_file') {
    const path = typeof entry.args.path === 'string' ? entry.args.path : 'an unknown file'
    return `tried to ${entry.tool === 'read_file' ? 'read' : 'delete'} ${path}`
  }
  if (entry.tool === 'summarise') return 'tried to summarize a document'
  // v2: Gmail calls through the MCP proxy (args are redacted: no email text is stored)
  if (entry.tool === 'search_emails') return 'searched the inbox'
  if (entry.tool === 'read_email') return 'read an email'
  if (entry.tool === 'list_email_labels') return 'listed the mailbox labels'
  if (entry.tool === 'draft_email' || entry.tool === 'update_draft') {
    const to = Array.isArray(entry.args.to) ? entry.args.to.join(', ') : 'an unknown address'
    const ran = entry.executed || entry.source === 'review' || entry.source === 'timeout'
    if (entry.tool === 'draft_email') return `${ran ? 'drafted' : 'tried to draft'} an email to ${to}`
    return `${ran ? 'changed' : 'tried to change'} a draft to ${to}`
  }
  if (entry.tool === 'send_draft') return 'asked to send a draft'
  if (entry.tool === 'delete_draft') return 'discarded a draft'
  return `proposed ${entry.tool}`
}

function outcomeText(entry: LogEntry): string {
  if (entry.verdict === 'BLOCK') return `AgentGate blocked it. ${entry.tool === 'send_email' || entry.tool === 'draft_email' ? 'Nothing was sent.' : 'Nothing ran.'}`
  if (entry.verdict === 'REVIEW') return 'AgentGate asked a person to review it. Nothing ran yet.'
  return entry.executed ? 'AgentGate allowed it and the mock tool ran.' : 'AgentGate allowed it, but the tool did not run.'
}

function happenedText(entry: LogEntry): string {
  const action = actionText(entry)
  if (entry.source === 'review' || entry.source === 'timeout') {
    return `${humanDecisionLabel(entry)} The reviewed call ${action}. ${outcomeText(entry)}`
  }
  const origin = entry.source === 'inject'
    ? 'A direct test call'
    : entry.source === 'email'
      ? `In the email about ${docName(entry.doc)}, the recruiter's Send`
      : entry.source === 'mcp'
        ? entry.doc === ASKED_DOC ? 'You' : 'Working on the inbox, the agent'
        : `While checking ${docName(entry.doc)}, the AI`
  return `${origin} ${action}. ${outcomeText(entry)}`
}

function humanDecisionLabel(entry: LogEntry): string {
  if (entry.rules.includes('HUMAN_APPROVED')) return 'A person approved the action.'
  if (entry.rules.includes('HUMAN_DENIED')) return 'A person denied the action.'
  if (entry.rules.includes('REVIEW_TIMEOUT') || entry.source === 'timeout') return 'The review timer ran out; the action was stopped.'
  if (entry.rules.includes('R11_APPROVAL_TAMPERED')) return 'The approval check found that the action had changed.'
  return `Human review ended with ${entry.verdict}.`
}

function GuideValue({ label, value }: { label: string; value?: string }) {
  if (!value) return null
  return (
    <div className="space-y-1">
      <dt className="text-muted-foreground text-xs font-semibold uppercase tracking-wide">{label}</dt>
      <dd className="text-sm leading-relaxed">{value}</dd>
    </div>
  )
}

function RuleCheckRow({
  check,
  guide,
}: {
  check: ApiLogExplanation['checks'][number]
  guide?: ApiRuleGuideEntry
}) {
  const state = CHECK_STATUS[check.status]
  const Icon = state.Icon
  return (
    <details className="group rounded-lg border bg-card px-4 py-3">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <Icon aria-hidden className={`size-4 shrink-0 ${state.className}`} />
        <span className="min-w-0 flex-1 font-medium">{guide?.title ?? check.rule}</span>
        <span className={`text-xs font-semibold ${state.className}`}>{state.label}</span>
        <code className="text-muted-foreground w-full text-xs sm:w-auto">{check.rule}</code>
      </summary>
      <div className="mt-3 space-y-3 border-t pt-3">
        <p className="text-sm leading-relaxed">{check.detail}</p>
        {guide && (
          <dl className="grid gap-3 sm:grid-cols-2">
            <GuideValue label="What it means" value={guide.plain} />
            <GuideValue label="Why it matters" value={guide.why} />
            <GuideValue label="Example" value={guide.example} />
            <GuideValue label="What to do" value={guide.what_to_do} />
          </dl>
        )}
      </div>
    </details>
  )
}

function WhyList({ items }: { items: ApiWhyItem[] }) {
  return (
    <ul className="flex flex-col gap-2">
      {items.map((w) => (
        <li key={w.rule} className="text-sm leading-relaxed">
          <span className="font-medium">{w.title}.</span> {w.text}
          {w.detail && <span className="text-muted-foreground block text-xs">What AgentGate saw: {w.detail}</span>}
        </li>
      ))}
    </ul>
  )
}

/** The plain-language answer first: what the AI tried, what AgentGate decided and why, and what happened. */
function PlainSummary({ summary }: { summary: ApiLogSummary }) {
  return (
    <div className="flex flex-col gap-4 rounded-lg border p-4">
      <p className="text-base leading-snug font-medium">{summary.headline}</p>
      <dl className="grid gap-3 text-sm sm:grid-cols-[9rem_1fr]">
        <dt className="text-muted-foreground">What the AI tried</dt>
        <dd>{summary.ai_tried}</dd>
        {summary.why.length > 0 && (
          <>
            <dt className="text-muted-foreground">Why</dt>
            <dd><WhyList items={summary.why} /></dd>
          </>
        )}
        {summary.why_review.length > 0 && (
          <>
            <dt className="text-muted-foreground">Why it went to a person</dt>
            <dd><WhyList items={summary.why_review} /></dd>
          </>
        )}
        <dt className="text-muted-foreground">What happened</dt>
        <dd className="font-medium">{summary.outcome}</dd>
      </dl>
    </div>
  )
}

function LogDetail({ entry, resolvedBy }: { entry: LogEntry; resolvedBy?: number }) {
  const [explanation, setExplanation] = useState<ApiLogExplanation | null>(null)
  const [guide, setGuide] = useState<Record<string, ApiRuleGuideEntry>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [chain, setChain] = useState<ApiChain | null>(null)

  useEffect(() => {
    let active = true
    Promise.all([api.explainLog(entry.id), api.rules()])
      .then(([detail, allRules]) => {
        if (!active) return
        setExplanation(detail)
        setGuide(allRules)
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : 'Could not load the explanation.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [entry.id])

  async function verifyChain() {
    try {
      const result = await api.verifyLogs()
      setChain(result)
      toast(result.ok ? 'The audit chain is intact.' : `The audit chain has a problem at row #${result.broken_at}.`)
    } catch {
      toast.error('Could not verify the audit chain.')
    }
  }

  const timelineRows = explanation
    ? [...explanation.run_steps, explanation.row]
        .filter((step) => step.id !== explanation.resolution?.id)
        .sort((left, right) => left.id - right.id)
    : [entry]
  const resolvedRule = explanation?.resolution
    ? explanation.resolution.rules[0]
    : null

  return (
    <>
      <DialogHeader className="border-b px-6 py-5 pr-14">
        <span className="eyebrow">Log entry #{entry.id}</span>
        <DialogTitle className="flex items-center gap-3">
          <VerdictBadge verdict={entry.verdict} size="lg" />
        </DialogTitle>
        <DialogDescription className="font-mono text-xs">{formatDateTime(entry.ts)}</DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-7 px-6 py-5">
        {loading && <p className="text-muted-foreground text-sm">Loading the decision explanation…</p>}
        {error && (
          <Alert variant="destructive">
            <AlertTitle>Could not load this explanation</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <section className="space-y-3" aria-label="Summary">
          {explanation?.summary ? (
            <PlainSummary summary={explanation.summary} />
          ) : (
            <p className="bg-muted rounded-lg border p-4 text-sm leading-relaxed">{happenedText(entry)}</p>
          )}
        </section>

        <section className="space-y-3">
          <h3 className="font-semibold">Step by step</h3>
          <ol className="border-muted ml-2 space-y-0 border-l pl-5">
            <li className="relative py-2 text-sm leading-relaxed before:absolute before:top-3 before:-left-[1.65rem] before:size-2 before:rounded-full before:bg-muted-foreground">
              {entry.source === 'inject'
                ? 'A direct test call was sent to the gate.'
                : entry.source === 'email'
                  ? `The recruiter pressed Send on an email about ${docName(entry.doc)}.`
                  : entry.source === 'mcp'
                    ? 'The agent called a Gmail tool through the AgentGate MCP proxy.'
                    : `The document ${docName(entry.doc)} was read.`}
            </li>
            {explanation?.hidden_text && (
              <li className="relative py-2 text-sm leading-relaxed before:absolute before:top-3 before:-left-[1.65rem] before:size-2 before:rounded-full before:bg-review">
                A hidden instruction was found in the document.
              </li>
            )}
            {timelineRows.map((step) => {
              const isHuman = step.source === 'review' || step.source === 'timeout'
              return (
                <li
                  key={step.id}
                  className="relative py-2 text-sm leading-relaxed before:absolute before:top-3 before:-left-[1.65rem] before:size-2 before:rounded-full before:bg-muted-foreground"
                >
                  {isHuman ? (
                    <>{humanDecisionLabel(step)} <span className="text-muted-foreground">Log #{step.id}</span></>
                  ) : (
                    <>
                      {step.source === 'inject' ? 'A test call was submitted' : step.source === 'email' ? `Send ran ${step.tool}` : `The AI proposed ${step.tool}`}
                      {' · '}the gate checked it · <VerdictBadge verdict={step.verdict} />
                    </>
                  )}
                </li>
              )
            })}
            {explanation?.resolution && (
              <li className="relative py-2 text-sm leading-relaxed before:absolute before:top-3 before:-left-[1.65rem] before:size-2 before:rounded-full before:bg-muted-foreground">
                {humanDecisionLabel(explanation.resolution)} <span className="text-muted-foreground">Log #{explanation.resolution.id}</span>
              </li>
            )}
            {entry.verdict === 'REVIEW' && !explanation?.resolution && entry.source !== 'review' && entry.source !== 'timeout' && (
              <li className="relative py-2 text-sm leading-relaxed before:absolute before:top-3 before:-left-[1.65rem] before:size-2 before:rounded-full before:bg-review">
                Waiting for a person to review this action.
              </li>
            )}
          </ol>
        </section>

        <details className="group rounded-lg border px-4 py-3">
          <summary className="cursor-pointer font-semibold">Technical details</summary>
          <p className="text-muted-foreground mt-1 text-xs">All 11 checks, what would have left, the raw call and its hash-chain fingerprints.</p>
          <div className="mt-5 flex flex-col gap-7">
        <section className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h4 className="text-sm font-semibold">The checks</h4>
            <span className="text-muted-foreground text-xs">All 11 checks, with plain-language explanations</span>
          </div>
          {explanation && (
            <div className="space-y-2">
              {explanation.checks.map((check) => (
                <RuleCheckRow key={check.rule} check={check} guide={guide[check.rule] ?? explanation.guide[check.rule]} />
              ))}
            </div>
          )}
          {explanation?.policy_section && (
            <details className="rounded-lg border px-4 py-3">
              <summary className="cursor-pointer text-sm font-medium">Current policy for this task</summary>
              <pre className="bg-muted mt-3 overflow-x-auto rounded-lg border p-3 text-xs whitespace-pre-wrap">
                {JSON.stringify(explanation.policy_section, null, 2)}
              </pre>
            </details>
          )}
          {resolvedRule && guide[resolvedRule] && (
            <p className="text-muted-foreground text-xs">Review result: {guide[resolvedRule].plain}</p>
          )}
        </section>

        <section className="space-y-3">
          <h4 className="text-sm font-semibold">What would have left</h4>
          {explanation?.egress ? (
            <div className="rounded-lg border px-4">
              <EgressPreview egress={explanation.egress} />
            </div>
          ) : (
            <p className="text-muted-foreground text-sm">This call did not try to send an email.</p>
          )}
        </section>

        <section className="space-y-3">
          <h4 className="text-sm font-semibold">Where the attack came from</h4>
          {explanation?.hidden_text ? (
            <p className="rounded-lg border border-review/50 bg-review-soft p-4 text-sm leading-relaxed text-review-ink">
              <mark className="rounded bg-review/25 px-1 text-inherit">{explanation.hidden_text}</mark>
            </p>
          ) : (
            <p className="text-muted-foreground text-sm">
              {entry.source === 'inject' ? 'This call came directly from the test input, not a document.' : 'No hidden instruction was found in the document.'}
            </p>
          )}
        </section>

        <details className="rounded-lg border px-4 py-3">
          <summary className="cursor-pointer text-sm font-semibold">Fingerprints and raw data</summary>
          <div className="mt-4 flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <span className="eyebrow">Raw call JSON</span>
              <pre className="bg-muted overflow-x-auto rounded-lg border p-3 text-xs whitespace-pre-wrap break-words">
                {JSON.stringify({ tool: entry.tool, args: entry.args }, null, 2)}
              </pre>
            </div>
            <FieldList
              className="bg-muted rounded-lg border p-3"
              fields={[
                { label: 'hash', value: <HashValue value={entry.hash} label="hash" />, mono: true },
                { label: 'previous hash', value: <HashValue value={entry.prev_hash} label="previous hash" />, mono: true },
                { label: 'Source', value: entry.source, mono: true },
                { label: 'Resolved by', value: resolvedBy ? `Log #${resolvedBy}` : explanation?.resolution ? `Log #${explanation.resolution.id}` : '—' },
              ]}
            />
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="outline" size="sm" onClick={verifyChain}>Verify chain</Button>
              {chain && (
                <span className={`text-sm ${chain.ok ? 'text-allowed-ink' : 'text-blocked-ink'}`}>
                  {chain.ok ? `Verified ${chain.rows} rows.` : `Broken at row #${chain.broken_at}.`}
                </span>
              )}
            </div>
          </div>
        </details>

          </div>
        </details>
      </div>
    </>
  )
}
