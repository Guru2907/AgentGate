import type { CSSProperties } from 'react'
import { ArrowDown, ArrowRight, Bot, Inbox, Mail, type LucideIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { GateGlyph } from '@/components/GateGlyph'
import { HOW_IT_WORKS } from '@/content/home'
import { useInView } from '@/lib/useInView'
import { cn } from '@/lib/utils'
import { useAuth } from '@/state/auth'

const ICONS: (LucideIcon | null)[] = [Mail, Bot, null, Inbox]
const STEPS = HOW_IT_WORKS.map((step, i) => ({ ...step, icon: ICONS[i] }))

export function HowItWorks({ onOpenWorkspace }: { onOpenWorkspace: () => void }) {
  const [ref, inView] = useInView<HTMLElement>()
  const signedIn = useAuth().user !== null

  return (
    <section
      id="how-it-works"
      ref={ref}
      data-inview={inView}
      className="mx-auto flex max-w-6xl scroll-mt-16 flex-col items-center gap-10 px-4 py-16 sm:px-8 sm:py-24"
    >
      <span className="ag-reveal eyebrow">How it works</span>
      {/* Phones: single column with down arrows. Tablets: 2x2. Desktop: one row with right arrows. */}
      <ol className="grid w-full grid-cols-1 gap-3 sm:grid-cols-2 lg:flex lg:items-stretch">
        {STEPS.map((step, i) => (
          <li
            key={step.title}
            className="ag-reveal flex min-w-0 flex-col items-center gap-3 lg:flex-1 lg:flex-row"
            style={{ '--ag-i': i + 1 } as CSSProperties}
          >
            {i > 0 && (
              <>
                <ArrowDown aria-hidden className="text-muted-foreground size-4 shrink-0 lg:hidden" />
                <ArrowRight aria-hidden className="text-muted-foreground hidden size-4 shrink-0 lg:block" />
              </>
            )}
            <Card
              className={cn(
                'ag-hover-lift h-full w-full flex-1 gap-3 px-5',
                !step.icon && 'gate-border glow-gate',
              )}
            >
              <span className="flex items-center gap-3">
                <span className="bg-muted flex size-9 shrink-0 items-center justify-center rounded-lg border">
                  {step.icon ? (
                    <step.icon aria-hidden className="text-foreground size-4.5" />
                  ) : (
                    <GateGlyph compact className="glow-gate-icon size-5" />
                  )}
                </span>
                <span className="text-muted-foreground font-mono text-2xs tracking-[0.12em] uppercase">Step {i + 1}</span>
              </span>
              <span className="text-base font-medium">{step.title}</span>
              <p className="text-muted-foreground text-sm leading-relaxed">{step.text}</p>
            </Card>
          </li>
        ))}
      </ol>
      <div className="ag-reveal flex flex-col items-center gap-3" style={{ '--ag-i': 5 } as CSSProperties}>
        <Button size="lg" onClick={onOpenWorkspace}>
          Open workspace
          <ArrowRight aria-hidden />
        </Button>
        <p className="text-muted-foreground text-xs">
          {signedIn ? 'The demo inbox is yours alone. Nothing is sent to a real mailbox.' : 'Sign in to get your own demo inbox.'}
        </p>
      </div>
    </section>
  )
}
