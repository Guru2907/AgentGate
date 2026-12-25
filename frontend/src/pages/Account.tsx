import { useState, type FormEvent } from 'react'

import { ApiError, api } from '@/api'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import type { PageId } from '@/components/sitePages'
import { useAuth } from '@/state/auth'
import { changePasswordSchema, profileSchema } from '@/validation/auth'

interface AccountProps {
  onNavigate: (page: PageId) => void
}

export function Account({ onNavigate }: AccountProps) {
  const { user, setUser } = useAuth()
  const [fullName, setFullName] = useState(user?.full_name ?? '')
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [deletePassword, setDeletePassword] = useState('')
  const [deleteConfirm, setDeleteConfirm] = useState('')
  const [profileMsg, setProfileMsg] = useState<string | null>(null)
  const [passwordMsg, setPasswordMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (!user) return null

  async function saveProfile(event: FormEvent) {
    event.preventDefault()
    setError(null)
    setProfileMsg(null)
    const parsed = profileSchema.safeParse({ full_name: fullName })
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? 'Check your profile information.')
      return
    }
    setBusy(true)
    try {
      const updated = await api.auth.updateProfile(parsed.data)
      setUser(updated)
      setProfileMsg('Profile saved.')
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Could not update profile.')
    } finally {
      setBusy(false)
    }
  }

  async function savePassword(event: FormEvent) {
    event.preventDefault()
    setError(null)
    setPasswordMsg(null)
    const parsed = changePasswordSchema.safeParse({
      current_password: currentPassword,
      new_password: newPassword,
      confirm_password: confirmPassword,
    })
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? 'Check your new password.')
      return
    }
    setBusy(true)
    try {
      await api.auth.changePassword({
        current_password: parsed.data.current_password,
        new_password: parsed.data.new_password,
      })
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setPasswordMsg('Password updated.')
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Could not change password.')
    } finally {
      setBusy(false)
    }
  }

  async function removeAccount(event: FormEvent) {
    event.preventDefault()
    setError(null)
    if (deleteConfirm !== 'DELETE') {
      setError('Type DELETE to confirm account removal.')
      return
    }
    setBusy(true)
    try {
      await api.auth.deleteAccount({ password: deletePassword, confirmation: 'DELETE' })
      setUser(null)
      onNavigate('home')
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Could not delete account.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Account" description={user.email} />

      {error ? (
        <p role="alert" className="text-blocked-ink bg-blocked-soft border-blocked/30 max-w-3xl rounded-md border px-3 py-2 text-sm">
          {error}
        </p>
      ) : null}

      <div className="grid max-w-5xl gap-6 lg:grid-cols-2">
        <Card className="gap-4 px-6">
          <form onSubmit={saveProfile} className="flex flex-col gap-3">
            <h3 className="font-medium">Profile</h3>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-name">Full name</Label>
              <Input id="account-name" value={fullName} onChange={(e) => setFullName(e.target.value)} required minLength={2} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-email">Email</Label>
              <Input id="account-email" value={user.email} disabled readOnly />
            </div>
            {profileMsg ? <p role="status" className="text-allowed-ink text-sm">{profileMsg}</p> : null}
            <Button type="submit" disabled={busy} className="w-fit">
              Save name
            </Button>
          </form>
        </Card>

        <Card className="gap-4 px-6">
          <form onSubmit={savePassword} className="flex flex-col gap-3">
            <h3 className="font-medium">Change password</h3>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-current">Current password</Label>
              <Input id="account-current" type="password" autoComplete="current-password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} required />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-new">New password</Label>
              <Input id="account-new" type="password" autoComplete="new-password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} required minLength={12} />
              <span className="text-muted-foreground text-xs">At least 12 characters.</span>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-confirm-new">Confirm new password</Label>
              <Input id="account-confirm-new" type="password" autoComplete="new-password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} required />
            </div>
            {passwordMsg ? <p role="status" className="text-allowed-ink text-sm">{passwordMsg}</p> : null}
            <Button type="submit" disabled={busy} className="w-fit">
              Update password
            </Button>
          </form>
        </Card>

        <Card className="gap-3 px-6">
          <h3 className="font-medium">Your data</h3>
          <ul className="text-muted-foreground flex list-disc flex-col gap-1.5 pl-5 text-sm leading-relaxed">
            <li>Your workspace is private: its own inbox, Gate Log and Review Queue.</li>
            <li>The Gate Log keeps a short preview and a fingerprint of each email, not a full copy.</li>
            <li>Emails you write in the demo inbox are deleted after 24 hours.</li>
          </ul>
          <h4 className="mt-2 text-sm font-medium">Cookies</h4>
          <p className="text-muted-foreground text-sm">Essential sign-in cookies are always on. Optional analytics stay off unless you allow them.</p>
          <Button type="button" variant="outline" className="w-fit" onClick={() => window.dispatchEvent(new Event('agentgate:cookie-preferences'))}>
            Manage cookie preferences
          </Button>
        </Card>

        <Card className="border-blocked/30 gap-4 px-6">
          <form onSubmit={removeAccount} className="flex flex-col gap-3">
            <h3 className="text-blocked-ink font-medium">Delete account</h3>
            <p className="text-muted-foreground text-sm leading-relaxed">
              This removes your sign-in and cancels anything waiting in your Review Queue. The Gate Log is append-only, so its rows
              are kept, under a workspace marked as deleted.
            </p>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-delete-password">Password</Label>
              <Input id="account-delete-password" type="password" autoComplete="current-password" value={deletePassword} onChange={(e) => setDeletePassword(e.target.value)} required />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="account-delete-confirm">Type DELETE to confirm</Label>
              <Input id="account-delete-confirm" value={deleteConfirm} onChange={(e) => setDeleteConfirm(e.target.value)} autoComplete="off" required />
            </div>
            <Button type="submit" variant="destructive" disabled={busy || deleteConfirm !== 'DELETE'} className="w-fit">
              Delete my account
            </Button>
          </form>
        </Card>
      </div>
    </div>
  )
}
