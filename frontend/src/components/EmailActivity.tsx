import { Bot, ChevronDown, Clock, UserCheck } from 'lucide-react'

import type { ApiEmailActivity, ApiEmailOutcome, ApiEmailStep } from '@/api'
import { VerdictBadge } from '@/components/VerdictBadge'
import { Button } from '@/components/ui/button'
import { formatDayTime, formatTime, senderName } from '@/lib/format'
import { cn } from '@/lib/utils'

const OUTCOME_CLASS: Record<ApiEmailOutcome['kind'], string> = {
  waiting: 'border-review/40 bg-review-soft text-review-ink',
  blocked: 'border-blocked/40 bg-blocked-soft text-blocked-ink',
  denied: 'border-blocked/40 text-blocked-ink',
  sent: 'border-allowed/40 bg-allowed-soft text-allowed-ink',
  draft: 'border-allowed/40 text-allowed-ink',
  failed: 'text-muted-foreground',
  running: 'text-muted-foreground',
  read: 'text-muted-foreground',
}

const BY: Record<ApiEmailStep['by'], { label: string; Icon: typeof Bot }> = {
  ai: { label: 'AI', Icon: Bot },
  person: { label: 'Person', Icon: UserCheck },
  timeout: { label: 'Timer', Icon: Clock },
}

/** One card per email: who it is from and how it ended. Opening it shows every step, in order. */
export function EmailActivityList({ emails, onOpenStep }: { emails: ApiEmailActivity[]; onOpenStep?: (auditId: number) => void }) {
  return (
    <ul className="flex flex-col gap-2">
      {emails.map((e) => (
        <li key={`${e.mode}:${e.email_id}`}>
          <details className="group bg-card rounded-xl border">
            <summary className="hover:bg-muted/40 focus-visible:ring-ring/50 flex cursor-pointer list-none items-center gap-3 rounded-xl px-4 py-3 outline-none focus-visible:ring-[3px] [&::-webkit-details-marker]:hidden">
              <span className="flex min-w-0 flex-1 flex-col gap-1">
                <span className="flex items-baseline justify-between gap-3">
                  <span className="truncate text-sm font-medium">{senderName(e.sender) || 'Unknown sender'}</span>
                  <span className="text-muted-foreground shrink-0 text-xs tabular-nums">{formatDayTime(e.last_ts)}</span>
                </span>
                <span className="truncate text-sm">{e.subject || '(no subject)'}</span>
                <span className="mt-0.5 flex flex-wrap items-center gap-1.5">
                  {e.outcomes.map((o) => (
                    <span key={o.text} className={cn('rounded-md border px-2 py-0.5 text-2xs font-semibold', OUTCOME_CLASS[o.kind])}>
                      {o.text}
                    </span>
                  ))}
                  <span className="text-muted-foreground text-xs">
                    {e.steps.length} {e.steps.length === 1 ? 'step' : 'steps'}
                    {e.mode === 'demo' && ' · demo inbox'}
                  </span>
                </span>
              </span>
              <ChevronDown aria-hidden className="text-muted-foreground size-4 shrink-0 transition-transform group-open:rotate-180" />
            </summary>
            <ol className="flex flex-col gap-4 border-t px-4 py-4">
              {e.steps.length === 0 && <li className="text-muted-foreground text-sm">The AI did not try any Gmail action.</li>}
              {e.steps.map((s) => (
                <Step key={s.audit_id} step={s} onOpen={onOpenStep} />
              ))}
            </ol>
          </details>
        </li>
      ))}
    </ul>
  )
}

function Step({ step, onOpen }: { step: ApiEmailStep; onOpen?: (auditId: number) => void }) {
  const { label, Icon } = BY[step.by]
  return (
    <li className="flex gap-3">
      <span className="bg-muted flex size-7 shrink-0 items-center justify-center rounded-full" title={label}>
        <Icon aria-hidden className="size-3.5" />
        <span className="sr-only">{label}:</span>
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
          <p className="min-w-0 text-sm break-words">{step.text}</p>
          <VerdictBadge verdict={step.verdict} />
        </div>
        <p className="text-muted-foreground text-xs">
          <span className="tabular-nums">{formatTime(step.ts)}</span> · {step.result}
        </p>
        {step.why.map((w) => (
          <p key={w.rule} className="text-xs leading-relaxed break-words">
            <span className="font-medium">Why: {w.title}.</span> {w.detail}
          </p>
        ))}
        {onOpen && (
          <Button variant="link" size="sm" className="h-auto w-fit p-0 text-xs" onClick={() => onOpen(step.audit_id)}>
            Full details (#{step.audit_id})
          </Button>
        )}
      </div>
    </li>
  )
}
