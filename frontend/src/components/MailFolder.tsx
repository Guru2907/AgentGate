import { useState } from 'react'
import { FileText, Paperclip, Send } from 'lucide-react'
import { toast } from 'sonner'

import { api, type ApiDraft, type ApiSentMail } from '@/api'
import { EmptyState } from '@/components/EmptyState'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { FOLDER_COPY } from '@/content/inbox'
import { timeAgo } from '@/lib/format'
import { useStore } from '@/state/store'

interface MailFolderProps {
  folder: 'drafts' | 'sent'
  mail: (ApiDraft | ApiSentMail)[]
  onChanged: () => void
  onOpenReview: () => void
}

/** Drafts and Sent of the demo inbox: what the AI wrote, and what really went out after a person approved it. */
export function MailFolder({ folder, mail, onChanged, onOpenReview }: MailFolderProps) {
  if (mail.length === 0) return <EmptyState icon={folder === 'drafts' ? FileText : Send} message={FOLDER_COPY.empty[folder]} />
  return (
    <section aria-label={folder === 'drafts' ? 'Drafts' : 'Sent'} className="flex flex-col gap-3">
      <p className="text-muted-foreground text-xs">{FOLDER_COPY.note[folder]}</p>
      <ul className="grid gap-3 lg:grid-cols-2">
        {mail.map((m) => (
          <li key={m.id}>
            <Card className="h-full gap-3 px-5">
              <div className="flex items-baseline justify-between gap-3">
                <h3 className="min-w-0 font-medium break-words">{m.subject || '(no subject)'}</h3>
                {'date' in m && <span className="text-muted-foreground shrink-0 text-xs">{timeAgo(m.date)}</span>}
              </div>
              <p className="text-muted-foreground font-mono text-xs break-all">
                To {m.to.join(', ')}
                {m.cc && m.cc.length > 0 && <> · Cc {m.cc.join(', ')}</>}
              </p>
              <p className="max-h-48 overflow-y-auto text-sm leading-relaxed break-words whitespace-pre-wrap">{m.body}</p>
              {m.attachments && m.attachments.length > 0 && (
                <p className="text-muted-foreground flex items-center gap-1.5 text-xs break-all">
                  <Paperclip aria-hidden className="size-3.5 shrink-0" /> {m.attachments.join(', ')}
                </p>
              )}
              {'state' in m && <DraftActions draft={m} onChanged={onChanged} onOpenReview={onOpenReview} />}
            </Card>
          </li>
        ))}
      </ul>
    </section>
  )
}

function DraftActions({ draft, onChanged, onOpenReview }: { draft: ApiDraft; onChanged: () => void; onOpenReview: () => void }) {
  const { refresh } = useStore()
  const [busy, setBusy] = useState(false)

  async function ask() {
    setBusy(true)
    try {
      const res = await api.askToSend(draft.id)
      if (res.verdict === 'REVIEW') toast(FOLDER_COPY.queued, { action: { label: FOLDER_COPY.openReview, onClick: onOpenReview } })
      else toast.error('Blocked: nothing was sent.', { description: res.reasons[0] })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not ask to send this draft.')
    } finally {
      setBusy(false)
      onChanged()
      void refresh()
    }
  }

  return (
    <div className="mt-auto border-t pt-3">
      {draft.state === 'ready' && (
        <Button size="sm" onClick={ask} disabled={busy}>
          <Send aria-hidden /> {busy ? 'Asking…' : FOLDER_COPY.ask}
        </Button>
      )}
      {draft.state === 'waiting' && (
        <Button size="sm" variant="outline" onClick={onOpenReview}>
          {FOLDER_COPY.waiting}
        </Button>
      )}
      {draft.state === 'closed' && <p className="text-muted-foreground text-xs">{FOLDER_COPY.closed}</p>}
    </div>
  )
}
