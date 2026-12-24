export function SiteFooter() {
  return (
    <footer className="text-muted-foreground border-t px-8 pt-8 pb-20 text-center font-mono text-xs tracking-[0.08em]">
      <p>AgentGate v2 · built on the AfterHours 1.0 version by Team Y2K Devs (AH53) · Synthetic emails only; the demo inbox never reaches a real mailbox.</p>
      <button
        type="button"
        className="hover:text-foreground mt-3 underline underline-offset-4"
        onClick={() => window.dispatchEvent(new Event('agentgate:cookie-preferences'))}
      >
        Cookie preferences
      </button>
    </footer>
  )
}
