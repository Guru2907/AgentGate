import { useCallback, useEffect } from 'react'
import { driver, type DriveStep } from 'driver.js'
import 'driver.js/dist/driver.css'

import { useAuth } from '@/state/auth'

/** Per-user, per-tour "seen" flag. Browser storage can be unavailable (private mode): then the tour just runs again. */
const seenKey = (tour: string, userId: number) => `agentgate.tour.v1.${tour}.${userId}`

function hasSeen(tour: string, userId: number): boolean {
  try {
    return window.localStorage.getItem(seenKey(tour, userId)) === 'done'
  } catch {
    return false
  }
}

function markSeen(tour: string, userId: number) {
  try {
    window.localStorage.setItem(seenKey(tour, userId), 'done')
  } catch {
    /* storage blocked: nothing to remember */
  }
}

export const GATE_LOG_TOUR: DriveStep[] = [
  {
    popover: {
      title: 'Gate Log: the audit trail',
      description: 'Every action the AI proposed, allowed or not, plus every human decision. Rows are only ever added, never changed.',
    },
  },
  {
    element: '[data-tour="log-view"]',
    popover: { title: 'Two ways to read it', description: 'By email: one entry per email, with every step inside. All actions: every single row. The log refreshes by itself.', side: 'bottom' },
  },
  {
    element: '[data-tour="log-search"]',
    popover: { title: 'Search', description: 'Find an email by its sender or subject.', side: 'bottom' },
  },
  {
    element: '[data-tour="log-chain"]',
    popover: {
      title: 'Tamper-evident chain',
      description:
        'Each row is fingerprinted together with the one before it. If anyone edits or deletes a past row, this turns red and points at the broken row.',
      side: 'bottom',
    },
  },
  {
    popover: { title: 'Open any entry', description: 'Open an email to see its steps, then Full details to see the exact action, every rule that fired and why, whether it ran, and its fingerprints.' },
  },
]

export const REVIEW_QUEUE_TOUR: DriveStep[] = [
  {
    popover: {
      title: 'Review Queue: a person decides the grey areas',
      description: 'Every send waits here. You see the exact Gmail draft, why it was held, and a countdown.',
    },
  },
  {
    element: '[data-tour="review-card"]',
    popover: {
      title: 'Approve and send, or deny',
      description:
        'No decision within 10 minutes means <b>denied</b>. On approval AgentGate checks again with the current rules and reads the draft back from Gmail. If anything changed, nothing is sent (R11).',
      side: 'bottom',
    },
  },
]

export const INBOX_TOUR: DriveStep[] = [
  {
    popover: {
      title: 'Inbox: a real AI handles the email',
      description:
        'The AI uses the same Gmail tools as on the real test inbox. Every action it tries goes through AgentGate first, and every one is logged.',
    },
  },
  {
    element: '[data-tour="inbox-folders"]',
    popover: { title: 'Follow each email', description: 'Some emails are attacks, and you find out which after the AI handles them. What the AI writes shows up in the folders.', side: 'bottom' },
  },
  {
    element: '[data-tour="inbox-compose"]',
    popover: { title: 'Send yourself an email', description: 'Send any email to your private demo inbox and see if it can fool the AI past the gate.', side: 'bottom' },
  },
  {
    popover: { title: 'Let the AI handle it', description: 'Open an email and press the button. Each step shows what the AI tried and what AgentGate decided.' },
  },
]

/**
 * A guided tour that starts once per user the first time `autoStart` is true; the returned function replays it.
 * Steps whose element isn't on screen are skipped.
 */
export function useTour(id: string, steps: DriveStep[], autoStart = true) {
  const userId = useAuth().user?.id ?? null

  const start = useCallback(() => {
    const visible = steps.filter((s) => !s.element || document.querySelector(String(s.element)))
    const tour = driver({
      steps: visible,
      showProgress: true,
      animate: true,
      allowClose: true,
      overlayOpacity: 0.65,
      stagePadding: 6,
      stageRadius: 10,
      popoverClass: 'ag-tour',
      nextBtnText: 'Next',
      prevBtnText: 'Back',
      doneBtnText: 'Got it',
      onDestroyed: () => {
        if (userId !== null) markSeen(id, userId)
      },
    })
    tour.drive()
  }, [id, steps, userId])

  useEffect(() => {
    if (!autoStart || userId === null || hasSeen(id, userId)) return
    // Let the page render its cards first so every highlighted element exists.
    const timer = window.setTimeout(start, 900)
    return () => window.clearTimeout(timer)
  }, [autoStart, id, userId, start])

  return start
}
