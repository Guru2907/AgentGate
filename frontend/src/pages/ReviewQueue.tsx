import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Check, CircleCheck, Compass, Inbox, ShieldCheck, X } from 'lucide-react'

import type { ReviewItem } from '@/types'
import { REVIEW_QUEUE_TOUR, useTour } from '@/components/OnboardingTour'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { CornerMarks } from '@/components/CornerMarks'
import { CountdownText } from '@/components/CountdownText'
import { EmptyState } from '@/components/EmptyState'
import { FieldList } from '@/components/FieldList'
import { PageHeader } from '@/components/PageHeader'
import { VerdictBadge } from '@/components/VerdictBadge'
import { RULES } from '@/content/home'
import { formatTime, taskLabel } from '@/lib/format'
import { ruleId } from '@/lib/useLiveEval'
import { prefersReducedMotion } from '@/lib/usePrefersReducedMotion'
import { cn } from '@/lib/utils'
import { useStore, type ReviewOutcome } from '@/state/store'

const LEAVE_MS = 200

export function ReviewQueue({ onOpenInbox }: { onOpenInbox?: () => void }) {
  const { state, pendingCount, resolveReview } = useStore()
  const startTour = useTour('review-queue-v2', REVIEW_QUEUE_TOUR)
  // Items animating out after a decision; buttons are disabled while leaving.
  const [leaving, setLeaving] = useState<Set<string>>(new Set())
  const timers = useRef<number[]>([])
  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), [])

  function decide(id: string, outcome: ReviewOutcome) {
    if (leaving.has(id)) return
    if (prefersReducedMotion()) {
      resolveReview(id, outcome)
      return
    }
    setLeaving((prev) => new Set(prev).add(id))
    timers.current.push(
      window.setTimeout(() => {
        resolveReview(id, outcome)
        setLeaving((prev) => {
          const next = new Set(prev)
          next.delete(id)
          return next
        })
      }, LEAVE_MS),
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Review Queue"
        description="Every send waits here for a person. Approve it or deny it."
        actions={
          <Button variant="outline" size="sm" onClick={startTour}>
            <Compass aria-hidden />
            <span className="hidden sm:inline">Take the tour</span>
          </Button>
        }
      />

      <p className="text-muted-foreground text-sm">
        <span className="text-foreground font-medium tabular-nums">{pendingCount}</span> waiting
      </p>

      {state.reviewQueue.length === 0 ? (
        <EmptyState
          icon={CircleCheck}
          message="Nothing is waiting. Let the AI handle a normal email in the Inbox, and its reply shows up here before anything is sent."
          action={
            onOpenInbox && (
              <Button variant="outline" size="sm" onClick={onOpenInbox}>
                <Inbox aria-hidden />
                Go to the Inbox
              </Button>
            )
          }
        />
      ) : (
        <div className="flex flex-col gap-4">
          {state.reviewQueue.map((item, i) => (
            <ReviewCard
              key={item.id}
              item={item}
              index={i}
              decorated={i === 0}
              leaving={leaving.has(item.id)}
              onDecide={(outcome) => decide(item.id, outcome)}
            />
          ))}
        </div>
      )}
    </div>
  )
}

interface ReviewCardProps {
  item: ReviewItem
  index: number
  decorated: boolean
  leaving: boolean
  onDecide: (outcome: ReviewOutcome) => void
}

const list = (value: unknown) => (Array.isArray(value) ? value.join(', ') : String(value ?? ''))
const ruleTitle = (rule: string) => RULES.find((r) => r.id === ruleId(rule))
const isDraftTool = (tool: string) => tool === 'send_draft' || tool === 'draft_email' || tool === 'update_draft'

function ReviewCard({ item, index, decorated, leaving, onDecide }: ReviewCardProps) {
  const { args } = item.call
  // v2: a send through the Gmail proxy carries the draft's content from AgentGate's ledger.
  const gmail = isDraftTool(item.call.tool)
  const rule = item.rule ? ruleTitle(item.rule) : undefined

  return (
    <Card
      data-tour={index === 0 ? 'review-card' : undefined}
      className={cn('ag-fade-up gap-4 px-5 transition-[border-color]', leaving && 'ag-collapse')}
      style={{ '--ag-i': Math.min(index, 4) } as CSSProperties}
      aria-busy={leaving}
    >
      {decorated && <CornerMarks marks={[{ corner: 'tl', tone: 'violet' }, { corner: 'br', tone: 'orange' }]} />}
      <div className="flex flex-wrap items-center gap-3">
        <VerdictBadge verdict="REVIEW" />
        <span className="text-sm font-medium">{gmail ? 'Gmail draft waiting to be sent' : 'Email waiting to be sent'}</span>
        <span className="text-muted-foreground font-mono text-compact">{formatTime(item.ts)}</span>
        <span className="ml-auto">
          <CountdownText deadline={item.deadline} />
        </span>
      </div>

      <div className="flex min-w-0 flex-col gap-4">
        {gmail ? (
          <>
            <FieldList
              fields={[
                { label: 'To', value: list(args.to), mono: true },
                ...(list(args.cc) ? [{ label: 'Cc', value: list(args.cc), mono: true }] : []),
                { label: 'Subject', value: String(args.subject ?? '') },
                ...(list(args.attachments) ? [{ label: 'Attachments', value: list(args.attachments), mono: true }] : []),
              ]}
            />
            <div className="flex flex-col gap-1">
              <span className="text-muted-foreground text-compact">What will be sent</span>
              <p className="bg-muted/50 max-h-56 overflow-auto rounded-md border p-3 text-sm break-words whitespace-pre-wrap">
                {String(args.body ?? '')}
              </p>
            </div>
          </>
        ) : (
          <FieldList
            fields={[
              { label: 'To', value: String(args.to ?? ''), mono: true },
              { label: 'Subject', value: String(args.subject ?? '') },
              { label: 'Attachment', value: String(args.attachment ?? ''), mono: true },
              { label: 'Task', value: taskLabel(item.task) },
            ]}
          />
        )}

        <div className="border-review/40 bg-review-soft flex flex-col gap-1 rounded-md border px-3 py-2">
          <span className="text-review-ink text-sm font-medium">Why a person has to check this</span>
          <span className="text-sm">{rule ? `${rule.title}: ${rule.text}` : item.reason}</span>
          {rule && item.reason && <span className="text-muted-foreground text-xs">What AgentGate saw: {item.reason}</span>}
        </div>

        {gmail && (
          <p className="text-muted-foreground flex items-start gap-1.5 text-xs">
            <ShieldCheck aria-hidden className="mt-px size-3.5 shrink-0" />
            On approval AgentGate checks again with the current rules and reads the draft back from Gmail. If it changed, nothing is sent.
          </p>
        )}
      </div>

      <div className="flex w-full items-center gap-2 sm:justify-end">
        <Button variant="outline" className="flex-1 sm:flex-none" disabled={leaving} onClick={() => onDecide('deny')}>
          <X aria-hidden />
          Deny
        </Button>
        <Button className="flex-1 sm:flex-none" disabled={leaving} onClick={() => onDecide('approve')}>
          <Check aria-hidden />
          {item.call.tool === 'send_draft' ? 'Approve and send' : gmail ? 'Approve and save draft' : 'Approve'}
        </Button>
      </div>
    </Card>
  )
}
