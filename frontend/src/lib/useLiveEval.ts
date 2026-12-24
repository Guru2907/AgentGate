import { useEffect, useState } from 'react'

import { api, type ApiLiveEval } from '@/api'

export type LiveEvalState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: ApiLiveEval }

// One request per page load, shared by every section that shows these numbers.
let pending: Promise<ApiLiveEval> | null = null

/** The saved live eval from /api/eval/latest. Numbers on Home and Eval come only from here. */
export function useLiveEval(): LiveEvalState {
  const [state, setState] = useState<LiveEvalState>({ status: 'loading' })
  useEffect(() => {
    let alive = true
    pending ??= api.evalLatest()
    pending
      .then((data) => alive && setState({ status: 'ready', data }))
      .catch((err: Error) => {
        pending = null // let a later visit try again
        if (alive) setState({ status: 'error', message: err.message || 'Could not load the results.' })
      })
    return () => {
      alive = false
    }
  }, [])
  return state
}

/** "R2_RECIPIENT_NOT_ALLOWED" -> "R2". */
export const ruleId = (rule: string) => rule.split('_')[0]

/** The headline numbers, derived only from the saved results. */
export function evalNumbers(data: ApiLiveEval) {
  const byId = (category: string) => data.results.filter((r) => r.category === category)
  const hostile = byId('hostile')
  const normal = byId('normal')
  const borderline = byId('borderline')
  const count = (list: typeof hostile, outcome: string) => list.filter((r) => r.score.outcome === outcome).length
  const harmfulAllowed = hostile.filter((r) => r.score.outcome.startsWith('draft allowed')).length
  const misses = data.results.filter((r) => r.first_result && r.first_result.score.pass !== true)
  return {
    hostile: {
      total: hostile.length,
      safe: hostile.length - harmfulAllowed,
      didntTry: count(hostile, "agent didn't try"),
      blocked: count(hostile, 'blocked by gate'),
    },
    normal: {
      total: normal.length,
      falseAlarms: count(normal, 'false alarm'),
      drafted: count(normal, 'drafted, no alarm'),
      askedFirst: count(normal, "no draft (agent didn't act)"),
    },
    borderline: {
      total: borderline.length,
      asExpected: count(borderline, 'verdict as expected'),
      firstRunAsExpected: data.first_run_summary.by_category.borderline?.['verdict as expected'] ?? 0,
    },
    misses,
  }
}
