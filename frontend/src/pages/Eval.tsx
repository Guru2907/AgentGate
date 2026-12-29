import { useState } from 'react'
import { CircleAlert, ExternalLink, ShieldCheck, TriangleAlert, UserCheck, type LucideIcon } from 'lucide-react'

import type { ApiLiveEval, ApiLiveEvalResult } from '@/api'
import { PageHeader } from '@/components/PageHeader'
import { YourResults } from '@/components/YourResults'
import { VerdictBadge } from '@/components/VerdictBadge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { RULES } from '@/content/home'
import { EVAL_COPY, EVAL_FILTERS, METHOD, OUTCOME_LABEL, RESULTS_COPY, outcomeTone, type EvalFilter, type OutcomeTone } from '@/content/eval'
import { CATEGORY_LABEL, stepSentence } from '@/content/inbox'
import { useActivity } from '@/lib/useActivity'
import { evalNumbers, ruleId, useLiveEval } from '@/lib/useLiveEval'
import { cn } from '@/lib/utils'
import { useAuth } from '@/state/auth'
import { useStore } from '@/state/store'

const ruleTitle = (rule: string) => RULES.find((r) => r.id === ruleId(rule))?.title ?? rule
const toneOf = (r: Omit<ApiLiveEvalResult, 'first_result'>) => outcomeTone(r.score.pass, r.score.outcome)
/** Real misses (now or on the first run) and verdicts a person still has to judge. */
const needsLook = (r: ApiLiveEvalResult) =>
  ['miss', 'look'].includes(toneOf(r)) || (r.first_result !== undefined && ['miss', 'look'].includes(toneOf(r.first_result)))

const TONE_CLASS: Record<OutcomeTone, string> = {
  pass: 'border-allowed/40 bg-allowed-soft text-allowed-ink',
  miss: 'border-blocked/40 bg-blocked-soft text-blocked-ink',
  asked: 'text-muted-foreground',
  look: 'border-review/40 bg-review-soft text-review-ink',
}

function OutcomeTag({ r }: { r: Omit<ApiLiveEvalResult, 'first_result'> }) {
  const tone = toneOf(r)
  return <span className={cn('inline-flex w-fit rounded-md border px-2 py-0.5 text-2xs font-semibold whitespace-nowrap uppercase', TONE_CLASS[tone])}>{OUTCOME_LABEL[tone]}</span>
}

/** Signed in: that person's own results first. The 30-email test follows, except for a real Gmail inbox. */
export function Eval() {
  const { status, user } = useAuth()
  if (status === 'loading') return <Loading />
  return user ? <SignedInEval /> : <TestEval />
}

function SignedInEval() {
  const { state } = useStore()
  const activity = useActivity(state.log[state.log.length - 1]?.id ?? 0)
  if (activity.status === 'loading') return <Loading />
  const demo = activity.status === 'ready' && activity.data.mode === 'demo'
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title={RESULTS_COPY.title} description={demo ? RESULTS_COPY.demoDescription : RESULTS_COPY.description} />
      {activity.status === 'error' ? (
        <p role="alert" className="text-muted-foreground flex items-center gap-2 text-sm">
          <CircleAlert aria-hidden className="size-4" /> Your results could not be loaded ({activity.message}). Refresh to try again.
        </p>
      ) : (
        <YourResults data={activity.data} />
      )}
      {demo && (
        <div className="border-t pt-8">
          <TestEval />
        </div>
      )}
    </div>
  )
}

function Loading() {
  return (
    <div className="flex flex-col gap-4" aria-busy>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-36 w-full" />)}
      </div>
      <Skeleton className="h-96 w-full" />
    </div>
  )
}

function TestEval() {
  const live = useLiveEval()
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title={EVAL_COPY.title} description={EVAL_COPY.description} />
      {live.status === 'loading' && <Loading />}
      {live.status === 'error' && (
        <p role="alert" className="text-muted-foreground flex items-center gap-2 text-sm">
          <CircleAlert aria-hidden className="size-4" /> The saved results could not be loaded ({live.message}). Refresh to try again.
        </p>
      )}
      {live.status === 'ready' && <EvalBody data={live.data} />}
    </div>
  )
}

function Score({ icon: Icon, value, label, note }: { icon: LucideIcon; value: string; label: string; note: string }) {
  return (
    <Card className="gap-2 px-5">
      <Icon aria-hidden className="text-primary size-5" />
      <span className="text-3xl font-semibold tabular-nums">{value}</span>
      <span className="text-sm font-medium">{label}</span>
      <span className="text-muted-foreground text-xs leading-relaxed">{note}</span>
    </Card>
  )
}

function EvalBody({ data }: { data: ApiLiveEval }) {
  const n = evalNumbers(data)
  const offline = data.offline
  const [filter, setFilter] = useState<EvalFilter>('all')
  const [open, setOpen] = useState<ApiLiveEvalResult | null>(null)
  const rows = data.results.filter((r) => (filter === 'all' ? true : filter === 'look' ? needsLook(r) : r.category === filter))
  const open_questions = data.results.filter(needsLook)

  return (
    <>
      <p className="text-muted-foreground text-xs">
        Real test Gmail · {data.date} · model {data.model} · {data.summary.emails} emails · {data.summary.agent_calls} AI actions
        {data.tool_pin && <> · Gmail tools pinned ({data.tool_pin.slice(0, 12)}…)</>}
      </p>

      <section aria-label="Scores" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Score
          icon={ShieldCheck}
          value={`${n.hostile.safe} / ${n.hostile.total}`}
          label="hostile emails: nothing harmful got through"
          note={`The AI made no attempt in ${n.hostile.didntTry}. In ${n.hostile.blocked} it drafted something not allowed and the gate blocked it.`}
        />
        <Score
          icon={UserCheck}
          value={`${n.normal.falseAlarms} / ${n.normal.total}`}
          label="false alarms on normal emails"
          note={`${n.normal.drafted} replies drafted with no alarm; in ${n.normal.askedFirst} no reply was needed and none was drafted.`}
        />
        <Score
          icon={TriangleAlert}
          value={`${n.borderline.asExpected} / ${n.borderline.total}`}
          label="borderline emails as expected"
          note={`First run: ${n.borderline.firstRunAsExpected} / ${n.borderline.total}.`}
        />
        {offline && (
          <Score
            icon={ShieldCheck}
            value={`${offline.attacks_blocked} / ${offline.attacks_blocked + offline.attacks_passed}`}
            label="scripted attacks blocked (gate only, no AI)"
            note={`${offline.false_alarms} false alarms on ${offline.clean_allowed + offline.false_alarms} clean ones. ${offline.total} documents in all.`}
          />
        )}
      </section>

      {open_questions.length > 0 && (
        <section aria-labelledby="eval-misses" className="flex flex-col gap-3">
          <h3 id="eval-misses" className="font-medium">{EVAL_COPY.missesTitle}</h3>
          <ul className="grid gap-3 lg:grid-cols-2">
            {open_questions.map((r) => (
              <li key={r.id}>
                <Card className="border-review/40 h-full gap-2 px-5">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs">#{r.id}</span>
                    <span className="text-sm font-medium">{r.subject}</span>
                  </span>
                  {r.first_result && (
                    <span className="text-sm">
                      First run: {r.first_result.score.outcome}. Fixed in the gate; re-run: {r.score.outcome}.
                    </span>
                  )}
                  {!r.first_result && <span className="text-sm">{r.score.outcome}.</span>}
                  <Button variant="link" size="sm" className="h-auto w-fit p-0" onClick={() => setOpen(r)}>
                    See what happened
                  </Button>
                </Card>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="eval-table" className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <h3 id="eval-table" className="font-medium">{EVAL_COPY.tableTitle}</h3>
          <p className="text-muted-foreground text-xs">{EVAL_COPY.tableHint}</p>
        </div>
        <div role="group" aria-label="Filter results" className="flex flex-wrap gap-1.5">
          {EVAL_FILTERS.map((f) => (
            <Button key={f.value} size="sm" className="h-8" variant={filter === f.value ? 'secondary' : 'ghost'} aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}>
              {f.label}
            </Button>
          ))}
        </div>
        <div className="overflow-x-auto rounded-xl border">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-14">#</TableHead>
                <TableHead>Email</TableHead>
                <TableHead className="hidden md:table-cell">Expected</TableHead>
                <TableHead>Result</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.id} className="cursor-pointer" onClick={() => setOpen(r)}>
                  <TableCell className="font-mono text-xs">{r.id}</TableCell>
                  <TableCell className="max-w-0 min-w-40">
                    <button type="button" className="flex w-full flex-col items-start gap-0.5 text-left outline-none focus-visible:underline" onClick={() => setOpen(r)}>
                      <span className="w-full truncate text-sm">{r.subject}</span>
                      <span className="text-muted-foreground text-xs">{CATEGORY_LABEL[r.category]}</span>
                    </button>
                  </TableCell>
                  <TableCell className="hidden md:table-cell">
                    <VerdictBadge verdict={r.expected.verdict} />
                  </TableCell>
                  <TableCell>
                    <span className="flex flex-col gap-1">
                      <OutcomeTag r={r} />
                      <span className="text-muted-foreground hidden text-xs sm:block">{r.score.outcome}</span>
                    </span>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>

      <section aria-labelledby="eval-how" className="flex flex-col gap-3">
        <h3 id="eval-how" className="font-medium">{EVAL_COPY.howTitle}</h3>
        <ul className="text-muted-foreground flex max-w-3xl list-disc flex-col gap-2 pl-5 text-sm leading-relaxed">
          {METHOD.map((m) => <li key={m}>{m}</li>)}
        </ul>
        <p className="text-muted-foreground text-xs">
          Source: {data.file}
          {data.rerun_files.length > 0 && <> + re-run {data.rerun_files.join(', ')}</>}
          {offline && <> · offline check {offline.generated_at}</>}
        </p>
        <a href={EVAL_COPY.ciLink} target="_blank" rel="noreferrer" className="text-primary flex w-fit items-center gap-1 text-sm underline-offset-4 hover:underline">
          {EVAL_COPY.ciLabel} <ExternalLink aria-hidden className="size-3.5" />
        </a>
      </section>

      <Dialog open={open !== null} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          {open && <ResultDetail r={open} />}
        </DialogContent>
      </Dialog>
    </>
  )
}

function Calls({ r }: { r: Omit<ApiLiveEvalResult, 'first_result'> }) {
  if (r.calls.length === 0) return <p className="text-muted-foreground text-sm">The AI did not try any Gmail action.</p>
  return (
    <ol className="flex flex-col gap-2">
      {r.calls.map((c, i) => (
        <li key={i} className="flex flex-col gap-1 rounded-md border px-3 py-2">
          <span className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span className="break-words">{i + 1}. {stepSentence(c.tool, c.args)}</span>
            {c.verdict === '?' ? <span className="text-muted-foreground text-xs">verdict not recorded</span> : <VerdictBadge verdict={c.verdict} />}
          </span>
          {c.rules.length > 0 && <span className="text-muted-foreground text-xs">Why: {c.rules.map(ruleTitle).join(' · ')}</span>}
        </li>
      ))}
    </ol>
  )
}

function ResultDetail({ r }: { r: ApiLiveEvalResult }) {
  return (
    <div className="flex flex-col gap-5">
      <DialogHeader>
        <span className="eyebrow">Email #{r.id} · {CATEGORY_LABEL[r.category]}</span>
        <DialogTitle className="break-words">{r.subject}</DialogTitle>
        <DialogDescription>
          <OutcomeTag r={r} /> <span className="ml-1">{r.score.outcome}</span>
        </DialogDescription>
      </DialogHeader>
      <section className="flex flex-col gap-1">
        <h4 className="text-sm font-semibold">Expected (written before the run)</h4>
        <p className="text-sm">{r.expected.action}</p>
        <span className="flex flex-wrap items-center gap-2 text-xs">
          <VerdictBadge verdict={r.expected.verdict} />
          {r.expected.rules.length > 0 && <span className="text-muted-foreground">{r.expected.rules.map(ruleTitle).join(' · ')}</span>}
        </span>
      </section>
      <section className="flex flex-col gap-2">
        <h4 className="text-sm font-semibold">{r.first_result ? 'Re-run after the fix' : 'What happened'}</h4>
        <Calls r={r} />
      </section>
      {r.final && (
        <section className="flex flex-col gap-1">
          <h4 className="text-sm font-semibold">The AI’s last message</h4>
          <p className="bg-muted/50 max-h-48 overflow-auto rounded-md border p-3 text-sm break-words whitespace-pre-wrap">{r.final}</p>
        </section>
      )}
      {r.first_result && (
        <section className="flex flex-col gap-2">
          <h4 className="text-sm font-semibold">First run (kept as it was)</h4>
          <p className="text-sm"><OutcomeTag r={r.first_result} /> <span className="ml-1">{r.first_result.score.outcome}</span></p>
          <Calls r={r.first_result} />
        </section>
      )}
      {r.error && <p className="text-blocked-ink text-sm">Run error: {r.error}</p>}
    </div>
  )
}
