import { CircleCheck, Mail, ShieldCheck, UserCheck, type LucideIcon } from 'lucide-react'

import type { ApiActivity } from '@/api'
import { EmailActivityList } from '@/components/EmailActivity'
import { EmptyState } from '@/components/EmptyState'
import { Card } from '@/components/ui/card'
import { RESULTS_COPY } from '@/content/eval'

/** What happened to this person's own emails. Every number is counted from their Gate Log. */
export function YourResults({ data }: { data: ApiActivity }) {
  const t = data.totals
  const emails = data.emails.filter((e) => e.mode === data.mode)
  if (emails.length === 0) return <EmptyState icon={Mail} message={RESULTS_COPY.empty} />
  return (
    <>
      <section aria-label="Totals" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Total icon={Mail} value={t.emails} label="emails handled by the AI" note={`${t.ai_actions} actions checked`} />
        <Total icon={ShieldCheck} value={t.emails_blocked} label="emails where something was blocked" note="Blocked actions never run" />
        <Total icon={UserCheck} value={t.held} label="actions held for a person" note={`${t.waiting} still waiting`} />
        <Total icon={CircleCheck} value={t.sent} label="replies sent" note={`${t.drafts} drafts saved`} />
      </section>
      {t.rules.length > 0 && (
        <section aria-labelledby="results-why" className="flex flex-col gap-2">
          <h3 id="results-why" className="font-medium">{RESULTS_COPY.whyTitle}</h3>
          <ul className="flex flex-col divide-y rounded-xl border">
            {t.rules.map((r) => (
              <li key={r.title} className="flex justify-between gap-4 px-4 py-2 text-sm">
                <span>{r.title}</span>
                <span className="font-medium tabular-nums">{r.count}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-labelledby="results-emails" className="flex flex-col gap-3">
        <h3 id="results-emails" className="font-medium">{RESULTS_COPY.emailsTitle}</h3>
        <EmailActivityList emails={emails} />
      </section>
      <p className="text-muted-foreground max-w-3xl text-xs leading-relaxed">{data.mode === 'demo' ? RESULTS_COPY.demoNoScore : RESULTS_COPY.noScore}</p>
    </>
  )
}

function Total({ icon: Icon, value, label, note }: { icon: LucideIcon; value: number; label: string; note: string }) {
  return (
    <Card className="gap-2 px-5">
      <Icon aria-hidden className="text-primary size-5" />
      <span className="text-3xl font-semibold tabular-nums">{value}</span>
      <span className="text-sm font-medium">{label}</span>
      <span className="text-muted-foreground text-xs">{note}</span>
    </Card>
  )
}
