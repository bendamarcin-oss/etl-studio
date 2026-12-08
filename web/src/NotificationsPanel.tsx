import { useEffect, useState } from 'react'
import { api, type ConnectionData, type NotificationSettings } from './api'

interface Props {
  connections: Record<string, ConnectionData>
  onClose: () => void
}

/** Ustawienia powiadomień e-mail o zakończonych przebiegach (wysyłka przez połączenie SMTP). */
export function NotificationsPanel({ connections, onClose }: Props) {
  const [s, setS] = useState<NotificationSettings | null>(null)
  const [recipients, setRecipients] = useState('')
  const [status, setStatus] = useState<{ ok: boolean; message: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const smtp = Object.entries(connections).filter(([, c]) => c.kind === 'smtp').map(([n]) => n)

  useEffect(() => {
    api
      .notifications()
      .then((n) => {
        setS(n)
        setRecipients(n.recipients.join(', '))
      })
      .catch((e) => setStatus({ ok: false, message: (e as Error).message }))
  }, [])

  if (!s) return <p className="muted">{status?.message ?? 'Wczytuję…'}</p>

  const current = (): NotificationSettings => ({
    ...s,
    recipients: recipients
      .split(/[,;\s]+/)
      .map((r) => r.trim())
      .filter(Boolean),
    app_url: s.app_url || null,
  })
  const set = (patch: Partial<NotificationSettings>) => setS({ ...s, ...patch })
  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      setStatus({ ok: false, message: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="notify-panel">
      <h3>Powiadomienia e-mail</h3>
      <label className="check">
        <input type="checkbox" checked={s.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Włączone
      </label>
      <label>
        Połączenie SMTP
        <select value={s.smtp_connection ?? ''} onChange={(e) => set({ smtp_connection: e.target.value || null })}>
          <option value="">(wybierz)</option>
          {smtp.map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
      </label>
      {smtp.length === 0 && <p className="muted">Dodaj najpierw połączenie przyciskiem „+ SMTP” w panelu po lewej.</p>}
      <label>
        Odbiorcy (oddziel przecinkami)
        <input value={recipients} onChange={(e) => setRecipients(e.target.value)} placeholder="ja@example.com" />
      </label>
      <label className="check">
        <input type="checkbox" checked={s.on_failure} onChange={(e) => set({ on_failure: e.target.checked })} /> Gdy przebieg
        się nie uda
      </label>
      <label className="check">
        <input type="checkbox" checked={s.on_success} onChange={(e) => set({ on_success: e.target.checked })} /> Gdy przebieg
        się uda
      </label>
      <label className="check">
        <input type="checkbox" checked={s.only_scheduled} onChange={(e) => set({ only_scheduled: e.target.checked })} /> Tylko
        przebiegi z harmonogramu
      </label>
      <label>
        Adres edytora w treści maila (opcjonalnie)
        <input value={s.app_url ?? ''} onChange={(e) => set({ app_url: e.target.value })} placeholder="http://127.0.0.1:8765" />
      </label>
      {status && <div className={status.ok ? 'ok-box' : 'problem'}>{status.message}</div>}
      <div className="button-row">
        <button
          className="primary"
          disabled={busy}
          onClick={() =>
            act(async () => {
              const saved = await api.saveNotifications(current())
              setS(saved)
              setStatus({ ok: true, message: 'Zapisano.' })
            })
          }
        >
          Zapisz
        </button>
        <button disabled={busy} onClick={() => act(async () => setStatus(await api.testNotifications(current())))}>
          Wyślij testowy
        </button>
        <button disabled={busy} onClick={onClose}>
          Zamknij
        </button>
      </div>
    </div>
  )
}
