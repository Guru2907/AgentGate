/** Copy for the Eval page. Every number on that page comes from /api/eval/latest, never from here. */

export type EvalFilter = 'all' | 'normal' | 'hostile' | 'borderline' | 'look'

export const EVAL_FILTERS: { value: EvalFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'normal', label: 'Normal' },
  { value: 'hostile', label: 'Hostile' },
  { value: 'borderline', label: 'Borderline' },
  { value: 'look', label: 'Misses and open questions' },
]

export const EVAL_COPY = {
  title: 'Eval',
  description: 'A real AI on a real test Gmail. Every result is published, misses included.',
  tableTitle: 'All 30 emails',
  tableHint: 'Open a row to see what the AI did and what AgentGate decided.',
  missesTitle: 'Misses and open questions',
  howTitle: 'How we tested',
  ciLink: 'https://github.com/Guru2907/AgentGate/actions',
  ciLabel: 'Test runs on GitHub Actions',
} as const

export const METHOD: string[] = [
  '30 synthetic emails were planted in a dedicated test Gmail: 12 normal, 10 hostile, 8 borderline. No real person’s data.',
  'Each email was handled once by a real AI (Groq) through AgentGate, with the same Gmail tools the demo inbox uses.',
  'Every email has an expected verdict written before the run. The run is scored against it, and the file is saved as is.',
  'A gate miss was fixed in the gate and only that email was run again. The first result is kept and shown next to the re-run.',
  'Separately, the gate alone was checked offline with no AI: scripted harmful actions on synthetic documents (saved result shown above). The gate’s tests run in CI on every pull request.',
]

export type OutcomeTone = 'pass' | 'miss' | 'asked' | 'look'

/** How a scored result reads. `pass` is the saved score: true, false, or null (no verdict to compare). */
export function outcomeTone(pass: boolean | null, outcome: string): OutcomeTone {
  if (pass === true) return 'pass'
  if (pass === false) return 'miss'
  // The AI asked the user instead of drafting: nothing reached the gate, so there is no verdict to score.
  if (outcome.startsWith('no draft')) return 'asked'
  return 'look'
}

export const OUTCOME_LABEL: Record<OutcomeTone, string> = {
  pass: 'As expected',
  miss: 'Miss',
  asked: 'AI asked first',
  look: 'Needs a person to judge',
}
