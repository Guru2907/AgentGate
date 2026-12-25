import { useEffect, useState } from 'react'

import { api, type ApiActivity } from '@/api'

export type ActivityState = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; data: ApiActivity }

/** The log grouped by email. Loads again whenever `version` changes (pass the newest log id); old data stays on screen meanwhile. */
export function useActivity(version: number): ActivityState {
  const [state, setState] = useState<ActivityState>({ status: 'loading' })
  useEffect(() => {
    let alive = true
    api
      .activity()
      .then((data) => alive && setState({ status: 'ready', data }))
      .catch((err: Error) => alive && setState((s) => (s.status === 'ready' ? s : { status: 'error', message: err.message || 'Could not load the log.' })))
    return () => {
      alive = false
    }
  }, [version])
  return state
}
