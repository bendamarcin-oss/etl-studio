import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, type FlowKind, type FlowOverview, type RunRecord } from './api'

type Filter = 'all' | 'scheduled' | 'failed' | 'data' | 'control'

const FILTERS: [Filter, string][] = [
  ['all', 'Wszystkie'],
  ['scheduled', 'Z włączonym harmonogramem'],
  ['failed', 'Ostatni przebieg z błędem'],
  ['data', 'Przepływy danych'],
  ['control', 'Przepływy sterowania'],
]

const STATUS: Record<RunRecord['status'], string> = { queued: 'w kolejce', running: 'trwa', ok: 'OK', failed: 'błąd' }

/** „5 min temu”, „wczoraj 18:02”, „za 3 godz.” */
export function relative(iso: string | null | undefined): string {
  if (!iso) return '–'
  const d = new Date(iso)
  const diff = (d.getTime() - Date.now()) / 1000
  const abs = Math.abs(diff)
  const sfx = (t: string) => (diff < 0 ? `${t} temu` : `za ${t}`)
  if (abs < 60) return diff < 0 ? 'przed chwilą' : 'za chwilę'
  if (abs < 3600) return sfx(`${Math.round(abs / 60)} min`)
  if (abs < 6 * 3600) return sfx(`${Math.round(abs / 3600)} godz.`)
  const time = d.toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit' })
  const day = new Date(d)
  day.setHours(0, 0, 0, 0)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const days = Math.round((day.getTime() - today.getTime()) / 86400000)
  if (days === 0) return `dziś ${time}`
  if (days === -1) return `wczoraj ${time}`
  if (days === 1) return `jutro ${time}`
  return `${d.toLocaleDateString('pl-PL')} ${time}`
}

function duration(r: RunRecord): string {
  if (!r.started_at || !r.finished_at) return ''
  const s = (new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000
  return s < 60 ? `${s.toFixed(1)} s` : `${(s / 60).toFixed(1)} min`
}

interface Props {
  currentId: string | null
  onOpen: (id: string) => void
  onNew: (kind: FlowKind) => void
  notify: (text: string) => void
}

/** Ekran startowy: wszystkie zapisane przepływy z harmonogramem i ostatnim przebiegiem. */
export function FlowsHome({ currentId, onOpen, onNew, notify }: Props) {
  const [items, setItems] = useState<FlowOverview[] | null>(null)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')

  const load = useCallback(
    () =>
      api
        .overview()
        .then(setItems)
        .catch((e) => notify(`Błąd: ${(e as Error).message}`)),
    [notify],
  )
  useEffect(() => {
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [load])

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (items ?? []).filter((f) => {
      if (q && !`${f.name ?? ''} ${f.id}`.toLowerCase().includes(q)) return false
      if (filter === 'scheduled') return !!f.schedule?.enabled
      if (filter === 'failed') return f.last_run?.status === 'failed'
      if (filter === 'data' || filter === 'control') return f.kind === filter
      return true
    })
  }, [items, query, filter])

  const runNow = async (f: FlowOverview) => {
    try {
      const r = await api.enqueueRun(f.id)
      notify(`Dodano przebieg #${r.id} „${f.name ?? f.id}” do kolejki.`)
      load()
    } catch (e) {
      notify(`Błąd: ${(e as Error).message}`)
    }
  }

  const toggleSchedule = async (f: FlowOverview) => {
    if (!f.schedule) return
    try {
      const s = await api.saveSchedule(f.id, { cron: f.schedule.cron, timezone: f.schedule.timezone, enabled: !f.schedule.enabled })
      notify(s.enabled ? `Włączono harmonogram „${f.name ?? f.id}”.` : `Wyłączono harmonogram „${f.name ?? f.id}”.`)
      load()
    } catch (e) {
      notify(`Błąd: ${(e as Error).message}`)
    }
  }

  const stats = useMemo(() => {
    const all = items ?? []
    return {
      total: all.length,
      scheduled: all.filter((f) => f.schedule?.enabled).length,
      failed: all.filter((f) => f.last_run?.status === 'failed').length,
      running: all.filter((f) => f.last_run && ['queued', 'running'].includes(f.last_run.status)).length,
    }
  }, [items])

  return (
    <div className="home">
      <div className="home-head">
        <div>
          <h2>Przepływy</h2>
          <div className="muted">
            {stats.total} zapisanych · {stats.scheduled} z harmonogramem
            {stats.running > 0 && ` · ${stats.running} w toku`}
            {stats.failed > 0 && <span className="text-danger"> · {stats.failed} z błędem</span>}
          </div>
        </div>
        <div className="home-new">
          <button className="primary" onClick={() => onNew('data')}>
            + Przepływ danych
          </button>
          <button onClick={() => onNew('control')}>+ Przepływ sterowania</button>
        </div>
      </div>
      <div className="home-filters">
        <input
          type="search"
          placeholder="Szukaj po nazwie…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          autoFocus
        />
        <div className="chips">
          {FILTERS.map(([key, label]) => (
            <button key={key} className={`chip ${filter === key ? 'active' : ''}`} onClick={() => setFilter(key)}>
              {label}
            </button>
          ))}
        </div>
      </div>
      {items === null ? (
        <p className="muted">Wczytuję…</p>
      ) : shown.length === 0 ? (
        <div className="empty">
          {items.length === 0 ? 'Nie masz jeszcze zapisanych przepływów. Utwórz pierwszy przyciskiem powyżej.' : 'Nic nie pasuje do filtra.'}
        </div>
      ) : (
        <table className="flows-table">
          <thead>
            <tr>
              <th>Nazwa</th>
              <th>Harmonogram</th>
              <th>Ostatni przebieg</th>
              <th>Zmieniony</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {shown.map((f) => {
              const r = f.last_run
              return (
                <tr key={f.id} className={f.id === currentId ? 'current' : ''} onDoubleClick={() => onOpen(f.id)}>
                  <td>
                    <button className="link flow-name" onClick={() => onOpen(f.id)}>
                      {f.name || f.id}
                    </button>
                    <div className="muted small">
                      <span className={`kind-badge ${f.kind}`}>{f.kind === 'control' ? 'Sterowanie' : 'Dane'}</span> {f.id} ·{' '}
                      {f.nodes} {f.kind === 'control' ? 'kroków' : 'komponentów'}
                    </div>
                  </td>
                  <td>
                    {f.schedule ? (
                      <div className={f.schedule.enabled ? '' : 'disabled-text'}>
                        <label className="switch" title={f.schedule.enabled ? 'Wyłącz harmonogram' : 'Włącz harmonogram'}>
                          <input type="checkbox" checked={f.schedule.enabled} onChange={() => toggleSchedule(f)} />
                          <span>{f.schedule.description}</span>
                        </label>
                        <div className="muted small">
                          {f.schedule.enabled ? `następny: ${relative(f.schedule.next_run_at)}` : 'wyłączony'}
                        </div>
                      </div>
                    ) : (
                      <span className="muted">brak</span>
                    )}
                  </td>
                  <td>
                    {r ? (
                      <div title={r.error ?? ''}>
                        <span className={`dot status-${r.status}`} /> {STATUS[r.status]}{' '}
                        <span className="muted small">#{r.id}</span>
                        <div className="muted small">
                          {relative(r.finished_at ?? r.started_at ?? r.created_at)}
                          {duration(r) && ` · ${duration(r)}`}
                          {r.trigger === 'schedule' && ' · z harmonogramu'}
                        </div>
                      </div>
                    ) : (
                      <span className="muted">jeszcze nie uruchamiany</span>
                    )}
                  </td>
                  <td className="muted small">{relative(f.modified)}</td>
                  <td className="row-actions">
                    <button onClick={() => onOpen(f.id)}>Otwórz</button>
                    <button onClick={() => runNow(f)} title="Uruchom w tle (z zapisanej wersji)">
                      ▶ W tle
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </div>
  )
}
