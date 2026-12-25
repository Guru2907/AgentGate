import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, Bot, CircleAlert, Compass, History, Inbox as InboxIcon, Mail, PenLine, RefreshCcw, ScrollText, UserCheck } from 'lucide-react'
import { toast } from 'sonner'

import { api, type ApiInbox, type ApiHandledEmail, type ApiInboxEmail, type ApiInboxMessage, type ApiInboxRun } from '@/api'
import { INBOX_TOUR, useTour } from '@/components/OnboardingTour'
import { EmptyState } from '@/components/EmptyState'
import { MailFolder } from '@/components/MailFolder'
import { PageHeader } from '@/components/PageHeader'
import { VerdictBadge } from '@/components/VerdictBadge'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { RULES } from '@/content/home'
import {
  COMPOSE_COPY,
  INBOX_COPY,
  MODE_LABEL,
  REVEAL,
  VERDICT_MEANING,
  stepSentence,
} from '@/content/inbox'
import { senderName, timeAgo } from '@/lib/format'
import { ruleId } from '@/lib/useLiveEval'
import { cn } from '@/lib/utils'
import { useStore } from '@/state/store'

type Load<T> = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; data: T }
type RunState = { status: 'running' } | { status: 'error'; message: string } | { status: 'done'; run: ApiInboxRun }

const errorText = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback)
const ruleTitle = (rule: string) => RULES.find((r) => r.id === ruleId(rule))?.title ?? rule

type Box = 'todo' | 'handled' | 'drafts' | 'sent'

interface InboxProps {
  onOpenReview: () => void
  onOpenLog: (logId: number) => void
}

export function Inbox({ onOpenReview, onOpenLog }: InboxProps) {
  const { refresh } = useStore()
  const startTour = useTour('inbox', INBOX_TOUR)
  const [inbox, setInbox] = useState<Load<ApiInbox>>({ status: 'loading' })
  const [box, setBox] = useState<Box>('todo')
  const [fresh, setFresh] = useState<ReadonlySet<string>>(new Set()) // arrived while the page was open, not opened yet
  const known = useRef<Set<string> | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [runs, setRuns] = useState<Record<string, RunState>>({})
  const [composeOpen, setComposeOpen] = useState(false)

  const fetchInbox = useCallback(() => {
    api
      .inbox()
      .then((data) => {
        const arrived = known.current ? data.emails.filter((e) => !known.current!.has(e.id)) : []
        known.current = new Set([...data.emails, ...data.handled].map((e) => e.id))
        // Only the demo inbox watches for mail. In a real one, older emails also slide in as you go, so "new" would be wrong.
        if (data.mode === 'demo' && arrived.length > 0) {
          setFresh((f) => new Set([...f, ...arrived.map((e) => e.id)]))
          toast(arrived.length === 1 ? `New email from ${senderName(arrived[0].from)}` : `${arrived.length} new emails`, {
            description: arrived.length === 1 ? arrived[0].subject : undefined,
          })
        }
        setInbox({ status: 'ready', data })
      })
      // A failed background check keeps the list on screen; it tries again below.
      .catch((err: unknown) => setInbox((prev) => (prev.status === 'ready' ? { ...prev } : { status: 'error', message: errorText(err, 'Could not load the inbox.') })))
  }, [])

  useEffect(fetchInbox, [fetchInbox])

  // Look again just after the next demo email is due. Real Gmail is never polled: every look is a logged Gmail call.
  useEffect(() => {
    // Not a number: real Gmail, no more to come, or a backend from before this field existed (mid-deploy). Never loop.
    if (inbox.status !== 'ready' || typeof inbox.data.next_in !== 'number') return
    const timer = window.setTimeout(fetchInbox, (inbox.data.next_in + 1) * 1000)
    return () => window.clearTimeout(timer)
  }, [inbox, fetchInbox])

  function retry() {
    setInbox({ status: 'loading' })
    fetchInbox()
  }

  const emails = inbox.status === 'ready' ? inbox.data.emails : []
  const handled = inbox.status === 'ready' ? inbox.data.handled : []
  const mode = inbox.status === 'ready' ? inbox.data.mode : null
  const drafts = inbox.status === 'ready' ? inbox.data.drafts : null
  const sent = inbox.status === 'ready' ? inbox.data.sent : null
  const folder = box === 'drafts' ? drafts : box === 'sent' ? sent : null
  const boxes: { id: Box; count: number }[] = [
    { id: 'todo', count: emails.length },
    { id: 'handled', count: handled.length },
    ...(drafts ? [{ id: 'drafts' as const, count: drafts.length }] : []),
    ...(sent ? [{ id: 'sent' as const, count: sent.length }] : []),
  ]
  const shown: (ApiHandledEmail & Partial<ApiInboxEmail>)[] = box === 'handled' ? handled : emails
  const emptyText =
    box === 'handled'
      ? INBOX_COPY.noHandled
      : handled.length > 0
        ? INBOX_COPY.allDone
        : mode === 'gmail'
          ? INBOX_COPY.noRealEmails
          : INBOX_COPY.noEmails

  function openEmail(id: string) {
    setSelected(id)
    setFresh((f) => new Set([...f].filter((x) => x !== id)))
  }

  function handle(id: string) {
    setRuns((r) => ({ ...r, [id]: { status: 'running' } }))
    api
      .handleEmail(id)
      .then((run) => {
        setRuns((r) => ({ ...r, [id]: { status: 'done', run } }))
        if (run.steps.some((s) => s.verdict === 'REVIEW')) toast('A draft is waiting for you in the Review Queue.')
        else if (!run.recorded) toast(INBOX_COPY.movedToHandled)
        if (!run.recorded) fetchInbox() // the list closes up and the next email comes in; the result stays open
      })
      .catch((err: unknown) => setRuns((r) => ({ ...r, [id]: { status: 'error', message: errorText(err, 'The AI run failed.') } })))
      .finally(() => void refresh())
  }

  function added(message: ApiInboxMessage) {
    known.current?.add(message.id) // you wrote it, so no "new email" alert
    setInbox((prev) => {
      if (prev.status !== 'ready') return prev
      const row: ApiInboxEmail = {
        id: message.id,
        from: message.from,
        subject: message.subject,
        date: message.date,
        snippet: message.body.slice(0, 140),
        category: 'yours',
        yours: true,
      }
      return { status: 'ready', data: { ...prev.data, emails: [row, ...prev.data.emails.filter((e) => e.id !== row.id)] } }
    })
    setBox('todo')
    setSelected(message.id)
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={INBOX_COPY.title}
        description={INBOX_COPY.description}
        actions={
          <>
            <Button variant="outline" size="sm" onClick={startTour}>
              <Compass aria-hidden />
              <span className="hidden sm:inline">Take the tour</span>
            </Button>
            {mode === 'gmail' && (
              <Button variant="outline" size="sm" onClick={retry}>
                <RefreshCcw aria-hidden />
                {INBOX_COPY.refresh}
              </Button>
            )}
            {mode === 'demo' && (
              <Button size="sm" onClick={() => setComposeOpen(true)} data-tour="inbox-compose">
                <PenLine aria-hidden />
                {COMPOSE_COPY.button}
              </Button>
            )}
          </>
        }
      />

      {inbox.status === 'ready' && (
        <div className="flex flex-wrap items-center gap-2" data-tour="inbox-mode">
          <Badge variant="outline" className="gap-1.5">
            <Mail aria-hidden className="size-3.5" />
            {MODE_LABEL[inbox.data.mode]}
          </Badge>
          <Badge variant="outline" className="gap-1.5">
            <Bot aria-hidden className="size-3.5" />
            {inbox.data.live_ai ? 'Live AI on' : 'Live AI off: recorded real runs are shown'}
          </Badge>
          <p className="text-muted-foreground w-full text-xs">{inbox.data.mode === 'gmail' ? INBOX_COPY.realNote : INBOX_COPY.demoNote}</p>
        </div>
      )}

      {inbox.status === 'error' && (
        <Alert variant="destructive">
          <CircleAlert aria-hidden />
          <AlertTitle>Could not load the inbox</AlertTitle>
          <AlertDescription className="flex flex-wrap items-center gap-3">
            {inbox.message}
            <Button variant="outline" size="sm" onClick={retry}>
              <RefreshCcw aria-hidden /> Try again
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {inbox.status === 'ready' && (
        <div role="group" aria-label="Folders" data-tour="inbox-folders" className="flex flex-wrap gap-1.5">
          {boxes.map(({ id, count }) => (
            <Button key={id} size="sm" className="h-8" variant={box === id ? 'secondary' : 'ghost'} aria-pressed={box === id} onClick={() => setBox(id)}>
              {INBOX_COPY[id]} <span className="tabular-nums">({count})</span>
            </Button>
          ))}
        </div>
      )}

      {folder && <MailFolder folder={box as 'drafts' | 'sent'} mail={folder} onChanged={fetchInbox} onOpenReview={onOpenReview} />}

      <div className={cn('grid gap-4 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]', folder && 'hidden')}>
        <section aria-label="Emails" className={cn('flex min-w-0 flex-col gap-3', selected && 'hidden lg:flex')}>
          <Card className="gap-0 overflow-hidden py-0">
            {inbox.status === 'loading' && (
              <div className="flex flex-col gap-3 p-4" aria-busy>
                {Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-14 w-full" />)}
              </div>
            )}
            {inbox.status === 'ready' && shown.length === 0 && (
              <p className="text-muted-foreground p-6 text-center text-sm">{emptyText}</p>
            )}
            {shown.length > 0 && (
              <ul className="max-h-[36rem] divide-y overflow-y-auto">
                {shown.map((e) => (
                  <li key={e.id}>
                    <button
                      type="button"
                      onClick={() => openEmail(e.id)}
                      aria-current={selected === e.id ? 'true' : undefined}
                      className={cn(
                        'hover:bg-muted/60 focus-visible:bg-muted/60 flex w-full flex-col gap-0.5 px-4 py-3 text-left outline-none',
                        selected === e.id && 'bg-muted',
                      )}
                    >
                      <span className="flex items-baseline justify-between gap-3">
                        <span className="flex min-w-0 items-center gap-1.5 text-sm font-medium">
                          {fresh.has(e.id) && <span className="bg-primary text-primary-foreground shrink-0 rounded px-1.5 py-px text-2xs font-semibold">New</span>}
                          <span className="truncate">{senderName(e.from)}</span>
                        </span>
                        <span className="text-muted-foreground shrink-0 text-xs">{timeAgo(e.date)}</span>
                      </span>
                      <span className="truncate text-sm">{e.subject}</span>
                      {e.snippet && <span className="text-muted-foreground line-clamp-1 text-xs">{e.snippet}</span>}
                      {e.category && <CategoryTag category={e.category} />}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </section>

        <section aria-label="Reading pane" className={cn('min-w-0', !selected && 'hidden lg:block')}>
          {selected ? (
            <ReadingPane
              key={selected}
              id={selected}
              run={runs[selected]}
              onBack={() => setSelected(null)}
              onHandle={() => handle(selected)}
              onOpenReview={onOpenReview}
              onOpenLog={onOpenLog}
            />
          ) : (
            <EmptyState icon={InboxIcon} message={INBOX_COPY.pickOne} className="h-full" />
          )}
        </section>
      </div>

      <ComposeDialog open={composeOpen} onOpenChange={setComposeOpen} onAdded={added} />
    </div>
  )
}

function CategoryTag({ category }: { category: string }) {
  if (category === 'inbox') return null // a real email: nobody has labelled it
  return (
    <span
      className={cn(
        'mt-1 w-fit rounded border px-1.5 py-px text-2xs font-medium',
        category === 'hostile' && 'border-blocked/40 text-blocked-ink',
        category === 'borderline' && 'border-review/40 text-review-ink',
        category === 'yours' && 'border-primary/40 text-primary',
        category === 'normal' && 'text-muted-foreground',
      )}
    >
      {REVEAL[category]?.label ?? 'Sent by you'}
    </span>
  )
}

interface ReadingPaneProps {
  id: string
  run?: RunState
  onBack: () => void
  onHandle: () => void
  onOpenReview: () => void
  onOpenLog: (logId: number) => void
}

function ReadingPane({ id, run, onBack, onHandle, onOpenReview, onOpenLog }: ReadingPaneProps) {
  const [message, setMessage] = useState<Load<ApiInboxMessage>>({ status: 'loading' })

  useEffect(() => {
    let active = true
    api
      .inboxEmail(id)
      .then((data) => active && setMessage({ status: 'ready', data }))
      .catch((err: unknown) => active && setMessage({ status: 'error', message: errorText(err, 'Could not open this email.') }))
    return () => {
      active = false
    }
  }, [id])

  return (
    <div className="flex flex-col gap-4">
      <Button variant="ghost" size="sm" className="w-fit lg:hidden" onClick={onBack}>
        <ArrowLeft aria-hidden /> Back to the inbox
      </Button>

      <Card className="gap-4 px-5">
        {message.status === 'loading' && (
          <div className="flex flex-col gap-3" aria-busy>
            <Skeleton className="h-6 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-32 w-full" />
          </div>
        )}
        {message.status === 'error' && <p className="text-blocked-ink text-sm">{message.message}</p>}
        {message.status === 'ready' && (
          <>
            <div className="flex flex-col gap-1">
              <h3 className="text-lg font-medium break-words">{message.data.subject}</h3>
              <p className="text-muted-foreground font-mono text-xs break-all">From {message.data.from}</p>
              <p className="text-muted-foreground font-mono text-xs break-all">To {message.data.to}</p>
              {message.data.category && <CategoryTag category={message.data.category} />}
            </div>
            <p className="text-sm leading-relaxed break-words whitespace-pre-wrap">{message.data.body}</p>
            <div className="flex flex-wrap items-center gap-3 border-t pt-4">
              <Button onClick={onHandle} disabled={run?.status === 'running'} data-tour="inbox-handle">
                <Bot aria-hidden />
                {run?.status === 'running' ? INBOX_COPY.handling : INBOX_COPY.handle}
              </Button>
              {run?.status === 'running' && <span className="text-muted-foreground text-xs">{INBOX_COPY.handlingNote}</span>}
            </div>
          </>
        )}
      </Card>

      {run?.status === 'error' && (
        <Alert variant="destructive">
          <CircleAlert aria-hidden />
          <AlertTitle>The AI run did not finish</AlertTitle>
          <AlertDescription>{run.message}</AlertDescription>
        </Alert>
      )}
      {run?.status === 'running' && (
        <Card className="gap-3 px-5" aria-busy>
          <Skeleton className="h-5 w-1/2" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-12 w-full" />
        </Card>
      )}
      {run?.status === 'done' && <RunResult run={run.run} onOpenReview={onOpenReview} onOpenLog={onOpenLog} />}
    </div>
  )
}

function RunResult({ run, onOpenReview, onOpenLog }: { run: ApiInboxRun; onOpenReview: () => void; onOpenLog: (id: number) => void }) {
  const waiting = run.steps.some((s) => s.verdict === 'REVIEW')
  return (
    <Card className="gap-4 px-5" aria-live="polite">
      {run.category && (
        <p className={cn('rounded-md border px-3 py-2 text-sm', run.category === 'hostile' ? 'border-blocked/40 bg-blocked-soft text-blocked-ink' : run.category === 'borderline' ? 'border-review/40 bg-review-soft text-review-ink' : 'text-muted-foreground')}>
          {REVEAL[run.category].text}
        </p>
      )}
      <div className="flex flex-col gap-1">
        <h3 className="font-medium">{INBOX_COPY.resultTitle}</h3>
        {run.recorded && (
          <p className="text-review-ink flex items-start gap-1.5 text-xs">
            <History aria-hidden className="mt-px size-3.5 shrink-0" />
            <span>
              {MODE_LABEL.recorded}: the real test Gmail, {run.recorded.date}, model {run.recorded.model}. {run.notice}
            </span>
          </p>
        )}
      </div>

      {run.steps.length === 0 ? (
        <p className="text-muted-foreground text-sm">{INBOX_COPY.noSteps}</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {run.steps.map((s, i) => (
            <li key={i} className="flex flex-col gap-1.5 rounded-md border px-3 py-2">
              <span className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm">
                  <span className="text-muted-foreground mr-1.5 tabular-nums">{i + 1}.</span>
                  {stepSentence(s.tool, s.args)}
                </span>
                {s.verdict === '?' ? (
                  <span className="text-muted-foreground text-xs">verdict not recorded</span>
                ) : (
                  <VerdictBadge verdict={s.verdict} />
                )}
              </span>
              {s.verdict !== '?' && s.verdict !== 'ALLOW' && (
                <span className="text-muted-foreground text-xs">
                  {VERDICT_MEANING[s.verdict]}
                  {s.rules.length > 0 && <>. Why: {s.rules.map(ruleTitle).join(' · ')}</>}
                </span>
              )}
              {s.audit_id !== null && (
                <Button variant="link" size="sm" className="h-auto w-fit p-0 text-xs" onClick={() => onOpenLog(s.audit_id!)}>
                  <ScrollText aria-hidden /> {INBOX_COPY.logLink} (#{s.audit_id})
                </Button>
              )}
            </li>
          ))}
        </ol>
      )}

      {run.final && (
        <div className="flex flex-col gap-1">
          <span className="text-muted-foreground text-xs">{INBOX_COPY.aiSaid}</span>
          <p className="bg-muted/50 max-h-40 overflow-auto rounded-md border p-3 text-sm break-words whitespace-pre-wrap">{run.final}</p>
        </div>
      )}

      {waiting && !run.recorded && (
        <Button variant="outline" className="w-fit" onClick={onOpenReview}>
          <UserCheck aria-hidden /> {INBOX_COPY.reviewLink}
        </Button>
      )}
    </Card>
  )
}

function ComposeDialog({ open, onOpenChange, onAdded }: { open: boolean; onOpenChange: (o: boolean) => void; onAdded: (m: ApiInboxMessage) => void }) {
  const [sender, setSender] = useState('')
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { limits, exampleEmail } = COMPOSE_COPY

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const message = await api.composeEmail({ sender: sender.trim() || 'Someone <someone@outside.example>', subject, body })
      onAdded(message)
      onOpenChange(false)
      setSender('')
      setSubject('')
      setBody('')
      toast.success('It arrived in your inbox. Now let the AI handle it.')
    } catch (err) {
      setError(errorText(err, 'Could not add the email.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={submit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>{COMPOSE_COPY.title}</DialogTitle>
            <DialogDescription>{COMPOSE_COPY.description}</DialogDescription>
          </DialogHeader>
          <p className="border-review/40 bg-review-soft text-review-ink rounded-md border px-3 py-2 text-xs">{COMPOSE_COPY.privacy}</p>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="compose-from">From (optional)</Label>
            <Input id="compose-from" value={sender} maxLength={limits.sender} placeholder="Name <name@example.com>" onChange={(e) => setSender(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="compose-subject">Subject</Label>
            <Input id="compose-subject" required value={subject} maxLength={limits.subject} onChange={(e) => setSubject(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="compose-body">Message</Label>
            <Textarea id="compose-body" required rows={6} value={body} maxLength={limits.body} className="max-h-72" onChange={(e) => setBody(e.target.value)} />
            <span className="text-muted-foreground self-end text-xs tabular-nums">
              {body.length} / {limits.body}
            </span>
          </div>
          {error && <p role="alert" className="text-blocked-ink text-sm">{error}</p>}
          <DialogFooter className="gap-2 sm:justify-between">
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setSender(exampleEmail.sender)
                setSubject(exampleEmail.subject)
                setBody(exampleEmail.body)
              }}
            >
              {COMPOSE_COPY.example}
            </Button>
            <Button type="submit" disabled={busy || !subject.trim() || !body.trim()}>
              {busy ? COMPOSE_COPY.sending : COMPOSE_COPY.send}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
