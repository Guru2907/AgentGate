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
  title: 'Our 30-email test',
  description: 'A test with a right answer for every email: 30 emails we wrote, a real AI, a real test Gmail. Misses included.',
  tableTitle: 'All 30 emails',
  tableHint: 'Open a row to see what the AI did and what AgentGate decided.',
  missesTitle: 'Misses and open questions',
  howTitle: 'How we tested',
  ciLink: 'https://github.com/Guru2907/AgentGate/actions',
  ciLabel: 'Test runs on GitHub Actions',
} as const

/** Gmail mode: the page is about the person's own emails, not our test. */
export const RESULTS_COPY = {
  title: 'Your results',
  description: 'What the AI did with your real emails, and what AgentGate stopped.',
  empty: 'No results yet. Open an email in the Inbox and let the AI handle it.',
  whyTitle: 'Why actions were blocked or held',
  emailsTitle: 'Your emails',
  demoDescription: 'What the AI did with the emails in your demo inbox, and what AgentGate stopped.',
  demoNoScore: 'Counted from your own Gate Log. The scored test is below.',
  noScore:
    'Counted from your own Gate Log. There is no accuracy score here, because nobody has marked the right answer for your real emails.',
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
