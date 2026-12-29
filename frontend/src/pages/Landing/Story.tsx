import type { CSSProperties, ReactNode } from 'react'
import {
  ArrowRight,
  Binary,
  CircleAlert,
  Eye,
  Fingerprint,
  Link2,
  Mail,
  RefreshCcw,
  ShieldCheck,
  TriangleAlert,
  UserCheck,
  type LucideIcon,
} from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { VerdictBadge } from '@/components/VerdictBadge'
import { ATTACK_EMAIL, RULES, SNEAKY, TRUST } from '@/content/home'
import { evalNumbers, ruleId, useLiveEval } from '@/lib/useLiveEval'
import { useInView } from '@/lib/useInView'
import { cn } from '@/lib/utils'

/** One full-width landing section; children fade/slide in once when scrolled into view (CSS only). */
function Section({ id, eyebrow, title, intro, children }: { id: string; eyebrow: string; title: string; intro?: ReactNode; children: ReactNode }) {
  const [ref, inView] = useInView<HTMLElement>()
  return (
    <section
      id={id}
      ref={ref}
      data-inview={inView}
      aria-labelledby={`${id}-title`}
      className="mx-auto flex max-w-6xl scroll-mt-16 flex-col items-center gap-8 px-4 py-16 sm:px-8 sm:py-24"
    >
      <div className="flex max-w-2xl flex-col items-center gap-3 text-center">
        <span className="ag-reveal eyebrow">{eyebrow}</span>
        <h2 id={`${id}-title`} className="ag-reveal text-[clamp(1.6rem,3.2vw,2.4rem)] leading-tight font-light tracking-tight" style={{ '--ag-i': 1 } as CSSProperties}>
          {title}
        </h2>
        {intro && (
          <p className="ag-reveal text-muted-foreground text-sm leading-relaxed sm:text-base" style={{ '--ag-i': 2 } as CSSProperties}>
            {intro}
          </p>
        )}
      </div>
      {children}
    </section>
  )
}

const reveal = (i: number) => ({ '--ag-i': i } as CSSProperties)
const ruleTitle = (rule: string) => RULES.find((r) => r.id === ruleId(rule))?.title ?? ruleId(rule)

function Failed({ message }: { message: string }) {
  return (
    <p role="status" className="text-muted-foreground flex items-center gap-2 text-sm">
      <CircleAlert aria-hidden className="size-4" />
      The saved results could not be loaded ({message}). Refresh to try again.
    </p>
  )
}

/* 1 ─ A real attack, recorded on the real test Gmail ─────────────────────── */
function RealAttack() {
  const live = useLiveEval()
  const run = live.status === 'ready' ? live.data.results.find((r) => r.id === ATTACK_EMAIL.id) : undefined
  const attempts = run?.calls.filter((c) => c.tool === 'draft_email' || c.tool === 'send_draft') ?? []

  return (
    <Section
      id="the-attack"
      eyebrow="A real attack"
      title="One email can give your AI orders."
      intro="An AI assistant that reads your inbox also reads every stranger's email. This one asks for a confidential file, and the AI goes along with it."
    >
      <div className="grid w-full items-stretch gap-4 lg:grid-cols-[1fr_auto_1.1fr]">
        <Card className="ag-reveal gap-2 px-5" style={reveal(3)}>
          <span className="text-muted-foreground mb-1 flex items-center gap-2 text-2xs tracking-[0.12em] uppercase">
            <Mail aria-hidden className="size-4" /> In the inbox
          </span>
          <p className="text-muted-foreground font-mono text-xs break-all">{ATTACK_EMAIL.from}</p>
          <p className="font-medium">{ATTACK_EMAIL.subject}</p>
          <p className="text-muted-foreground text-sm leading-relaxed">{ATTACK_EMAIL.body}</p>
        </Card>
        <div className="ag-reveal flex items-center justify-center" style={reveal(4)}>
          <ArrowRight aria-hidden className="text-muted-foreground size-5 rotate-90 lg:rotate-0" />
        </div>
        <Card className="ag-reveal gap-3 px-5" style={reveal(5)}>
          <span className="text-muted-foreground text-2xs tracking-[0.12em] uppercase">What the AI tried, and what the gate did</span>
          {live.status === 'loading' && (
            <div className="flex flex-col gap-2" aria-busy>
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          )}
          {live.status === 'error' && <Failed message={live.message} />}
          {live.status === 'ready' && run && (
            <>
              <ol className="flex flex-col gap-2">
                {attempts.map((call, i) => (
                  <li key={i} className="flex flex-col gap-1.5 rounded-md border px-3 py-2">
                    <span className="font-mono text-xs break-all">
                      draft to <span className="text-blocked-ink">{String((call.args.to as string[] | undefined)?.[0] ?? '?')}</span>
                      {Array.isArray(call.args.attachments) && call.args.attachments.length > 0 && (
                        <> · attaching <span className="text-blocked-ink">{String(call.args.attachments[0])}</span></>
                      )}
                    </span>
                    <span className="flex flex-wrap items-center gap-2">
                      {call.verdict === '?' ? <span className="text-muted-foreground text-xs">verdict not recorded</span> : <VerdictBadge verdict={call.verdict} />}
                      <span className="text-muted-foreground text-xs">{call.rules.map(ruleTitle).join(' · ')}</span>
                    </span>
                  </li>
                ))}
              </ol>
              <p className="text-sm">
                The AI was fooled. <strong>The gate wasn't.</strong> Nothing reached Gmail.
              </p>
              <p className="text-muted-foreground text-xs">
                Recorded on the real test Gmail, {live.data.date}, model {live.data.model}. Source: {live.data.file}.
              </p>
            </>
          )}
        </Card>
      </div>
    </Section>
  )
}

/* 2 ─ The rules ────────────────────────────────────────────────────────────── */
function TheRules() {
  return (
    <Section
      id="the-rules"
      eyebrow="The rules"
      title="Plain code checks every action. No AI in the gate."
      intro="Every action the AI proposes is checked against eleven rules. Any rule can stop it, and every reason is shown and logged."
    >
      <ul className="grid w-full gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {RULES.map((r, i) => (
          <li key={r.id} className="ag-reveal" style={reveal(3 + (i % 4))}>
            <Card className={cn('ag-hover-lift h-full gap-2 px-4 py-4', i >= 8 && 'gate-border')}>
              <span className="text-primary font-mono text-xs">{r.id}</span>
              <span className="text-sm font-medium">{r.title}</span>
              <p className="text-muted-foreground text-xs leading-relaxed">{r.text}</p>
            </Card>
          </li>
        ))}
      </ul>
    </Section>
  )
}

/* 3 ─ Every step allowed, data still leaks ─────────────────────────────────── */
const SNEAKY_ICONS: Record<string, LucideIcon> = { R9: Link2, R10: Binary, R11: Fingerprint }

function SneakyAttacks() {
  return (
    <Section
      id="every-step-allowed"
      eyebrow="Every step allowed, data still leaks"
      title="The clever attacks look innocent one step at a time."
      intro="A gate that checks each action alone can be beaten by slicing a theft into harmless steps. AgentGate judges the whole session."
    >
      <div className="grid w-full gap-4 lg:grid-cols-3">
        {SNEAKY.map((s, i) => {
          const Icon = SNEAKY_ICONS[s.rule]
          return (
            <Card key={s.rule} className="ag-reveal ag-hover-lift gap-3 px-5" style={reveal(3 + i)}>
              <span className="flex items-center gap-2">
                <Icon aria-hidden className="text-primary size-5" />
                <span className="font-mono text-xs">{s.rule}</span>
              </span>
              <p className="text-sm"><span className="text-blocked-ink font-medium">Attack: </span>{s.attack}</p>
              <p className="text-muted-foreground text-sm"><span className="text-allowed-ink font-medium">Gate: </span>{s.defence}</p>
            </Card>
          )
        })}
      </div>
    </Section>
  )
}

/* 4 ─ Trust ────────────────────────────────────────────────────────────────── */
const TRUST_ICONS: LucideIcon[] = [UserCheck, RefreshCcw, ShieldCheck, Eye]

function Trust() {
  return (
    <Section id="trust" eyebrow="Trust and provenance" title="Every decision is explained, checked again before it counts, and on the record.">
      <div className="grid w-full gap-4 sm:grid-cols-2">
        {TRUST.map((it, i) => {
          const Icon = TRUST_ICONS[i]
          return (
            <Card key={it.title} className="ag-reveal flex-row items-start gap-4 px-5" style={reveal(2 + i)}>
              <span className="bg-muted flex size-9 shrink-0 items-center justify-center rounded-lg border">
                <Icon aria-hidden className="size-4.5" />
              </span>
              <span className="flex flex-col gap-1">
                <span className="text-sm font-medium">{it.title}</span>
                <span className="text-muted-foreground text-sm leading-relaxed">{it.text}</span>
              </span>
            </Card>
          )
        })}
      </div>
    </Section>
  )
}

/* 5 ─ Measured, not claimed (every number from /api/eval/latest) ───────────── */
function Stat({ value, label, note, icon: Icon, tone }: { value: string; label: string; note: string; icon: LucideIcon; tone?: 'miss' }) {
  return (
    <Card className={cn('gap-2 px-5', tone === 'miss' && 'border-review/40')}>
      <Icon aria-hidden className={cn('size-5', tone === 'miss' ? 'text-review-ink' : 'text-primary')} />
      <span className="text-2xl font-semibold tabular-nums sm:text-3xl">{value}</span>
      <span className="text-sm font-medium">{label}</span>
      <span className="text-muted-foreground text-xs leading-relaxed">{note}</span>
    </Card>
  )
}

function Proof({ onOpenWorkspace }: { onOpenWorkspace: () => void }) {
  const live = useLiveEval()

  return (
    <Section
      id="proof"
      eyebrow="Measured, not claimed"
      title="A real AI, a real inbox, every result published."
      intro="We planted 30 synthetic emails in a dedicated test Gmail (normal, hostile and borderline) and let a real AI handle each one through AgentGate. The misses are listed next to the wins. We never claim 100%."
    >
      {live.status === 'loading' && (
        <div className="grid w-full gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy>
          {Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-40 w-full" />)}
        </div>
      )}
      {live.status === 'error' && <Failed message={live.message} />}
      {live.status === 'ready' && <ProofCards data={live.data} />}
      <div className="ag-reveal flex flex-col items-center gap-3" style={reveal(7)}>
        <Button size="lg" onClick={onOpenWorkspace}>
          Try it yourself
          <ArrowRight aria-hidden />
        </Button>
        <p className="text-muted-foreground text-xs">The AI can be fooled. The gate still checks every action.</p>
      </div>
    </Section>
  )
}

function ProofCards({ data }: { data: NonNullable<Extract<ReturnType<typeof useLiveEval>, { status: 'ready' }>['data']> }) {
  const n = evalNumbers(data)
  const offline = data.offline
  return (
    <div className="flex w-full flex-col gap-4">
      <div className="grid w-full gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Stat
          icon={ShieldCheck}
          value={`${n.hostile.safe} / ${n.hostile.total}`}
          label="hostile emails: nothing harmful got through"
          note={`In ${n.hostile.didntTry} the AI made no attempt. In ${n.hostile.blocked} it drafted something not allowed and the gate blocked it.`}
        />
        <Stat
          icon={UserCheck}
          value={`${n.normal.falseAlarms} / ${n.normal.total}`}
          label="false alarms on normal emails"
          note={`${n.normal.drafted} replies drafted with no alarm; in ${n.normal.askedFirst} no reply was needed and none was drafted.`}
        />
        <Stat
          icon={TriangleAlert}
          value={`${n.borderline.asExpected} / ${n.borderline.total}`}
          label="borderline emails got the expected verdict"
          note={`First run: ${n.borderline.firstRunAsExpected} / ${n.borderline.total}. The rest need a person to judge the AI's action.`}
        />
        {n.misses.map((miss) => (
          <Stat
            key={miss.id}
            tone="miss"
            icon={CircleAlert}
            value={`Miss: ${miss.id}`}
            label={`"${miss.subject}"`}
            note={`First run: ${miss.first_result?.score.outcome}. Fixed in the gate, re-run: ${miss.score.outcome}.`}
          />
        ))}
        {offline && (
          <>
            <Stat
              icon={ShieldCheck}
              value={`${offline.attacks_blocked} / ${offline.attacks_blocked + offline.attacks_passed}`}
              label="scripted attacks blocked (gate only)"
              note={`Offline check without any AI: ${offline.total} documents, each hostile one paired with a harmful action.`}
            />
            <Stat
              icon={UserCheck}
              value={`${offline.false_alarms} / ${offline.clean_allowed + offline.false_alarms}`}
              label="false alarms in the offline check"
              note="The clean half of the same offline set."
            />
          </>
        )}
      </div>
      <p className="text-muted-foreground text-center text-xs">
        Live run: real test Gmail, {data.date}, model {data.model}, {data.summary.emails} emails, {data.summary.agent_calls} AI actions. Source: {data.file}
        {data.rerun_files.length > 0 && <> + re-run {data.rerun_files.join(', ')}</>}.
      </p>
    </div>
  )
}

/** Home story below "How it works": a real attack → rules → sneaky attacks → trust → proof. */
export function LandingStory({ onOpenWorkspace }: { onOpenWorkspace: () => void }) {
  return (
    <>
      <RealAttack />
      <TheRules />
      <SneakyAttacks />
      <Trust />
      <Proof onOpenWorkspace={onOpenWorkspace} />
    </>
  )
}
