import { useCallback, useEffect, useState } from 'react'
import { api, type RunRecord, type Schedule } from './api'

const PRESETS: { label: string; cron: string }[] = [
  { label: 'Co 15 minut', cron: '*/15 * * * *' },
  { label: 'Co godzinę', cron: '0 * * * *' },
  { label: 'Codziennie o 6:00', cron: '0 6 * * *' },
  { label: 'W dni robocze o 7:30', cron: '30 7 * * 1-5' },
  { label: 'W poniedziałki o 8:00', cron: '0 8 * * 1' },
]

const STATUS = { queued: 'W kolejce', running: 'Trwa', ok: 'OK', failed: 'Błąd' } as const
const TRIGGER = { manual: 'ręcznie', schedule: 'harmonogram' } as const

const fmt = (iso: string | null) => (iso ? new Date(iso).toLocaleString('pl-PL') : '–')

function duration(r: RunRecord): string {
  if (!r.started_at || !r.finished_at) return ''
  const s = (new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000
  return s < 60 ? `${s.toFixed(0)} s` : `${(s / 60).toFixed(1)} min`
}

/** Harmonogram przepływu i historia przebiegów (odświeżana co 3 s). */
export function RunsPanel({ flowId, refreshKey }: { flowId: string; refreshKey: number }) {
  const [runs, setRuns] = useState<RunRecord[]>([])
  const [schedule, setSchedule] = useState<Schedule | null>(null)
  const [cron, setCron] = useState('0 6 * * *')
  const [enabled, setEnabled] = useState(true)
  const [timezone, setTimezone] = useState('Europe/Warsaw')
  const [open, setOpen] = useState<number | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const loadRuns = useCallback(() => api.runs(flowId).then(setRuns).catch(() => {}), [flowId])

  useEffect(() => {
    api
      .schedule(flowId)
      .then((s) => {
        setSchedule(s)
        if (s) {
          setCron(s.cron)
          setEnabled(s.enabled)
          setTimezone(s.timezone)
        }
      })
      .catch(() => setSchedule(null))
  }, [flowId])

  useEffect(() => {
    loadRuns()
    const t = setInterval(loadRuns, 3000)
    return () => clearInterval(t)
  }, [loadRuns, refreshKey])

  const save = async () => {
    try {
      const s = await api.saveSchedule(flowId, { cron, timezone, enabled })
      setSchedule(s)
      setMsg({ ok: true, text: s.enabled ? `Zapisano. Następny przebieg: ${fmt(s.next_run_at)}` : 'Zapisano (wyłączony).' })
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message })
    }
  }

  const remove = async () => {
    await api.deleteSchedule(flowId)
    setSchedule(null)
    setMsg({ ok: true, text: 'Usunięto harmonogram.' })
  }

  return (
    <div className="runs-panel">
      <h3>Harmonogram</h3>
      <div className="muted">Przepływ „{flowId}” (zapisana wersja)</div>
      <label className="field">
        Gotowe ustawienia
        <select value="" onChange={(e) => e.target.value && setCron(e.target.value)}>
          <option value="">Wybierz…</option>
          {PRESETS.map((p) => (
            <option key={p.cron} value={p.cron}>
              {p.label}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        Wyrażenie cron (minuta godzina dzień miesiąc dzień-tygodnia)
        <input value={cron} onChange={(e) => setCron(e.target.value)} className="mono" />
      </label>
      <label className="field">
        Strefa czasowa
        <input value={timezone} onChange={(e) => setTimezone(e.target.value)} />
      </label>
      <label className="check">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Włączony
      </label>
      {schedule?.enabled && <div className="muted">Następny przebieg: {fmt(schedule.next_run_at)}</div>}
      {msg && <div className={msg.ok ? 'ok-box' : 'problem'}>{msg.text}</div>}
      <div className="button-row">
        <button className="primary" onClick={save}>
          Zapisz harmonogram
        </button>
        {schedule && <button onClick={remove}>Usuń</button>}
      </div>

      <h3>Historia przebiegów</h3>
      {runs.length === 0 && <p className="muted">Brak przebiegów. Użyj „Uruchom w tle” albo ustaw harmonogram.</p>}
      <ul className="runs">
        {runs.map((r) => (
          <li key={r.id} className={`run status-${r.status}`} onClick={() => setOpen(open === r.id ? null : r.id)}>
            <div className="run-head">
              <span className="run-status">{STATUS[r.status]}</span>
              <span>#{r.id}</span>
              <span className="muted">{fmt(r.created_at)}</span>
              <span className="muted">{TRIGGER[r.trigger]}</span>
              <span className="muted">{duration(r)}</span>
            </div>
            {open === r.id && (
              <div className="run-detail">
                {r.error && <pre className="problem">{r.error}</pre>}
                <table>
                  <tbody>
                    {r.nodes.map((n) => (
                      <tr key={n.node}>
                        <td>{n.node}</td>
                        <td>{n.status}</td>
                        <td>{n.message ?? (Object.entries(n.rows_out).map(([p, c]) => `${p}: ${c}`).join(', ') || '–')}</td>
                        <td>{n.seconds.toFixed(2)} s</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
