import { useMemo, useRef, useState } from 'react'
import type { Preview } from './api'

type Sort = { column: string; desc: boolean } | null

const HEIGHT_KEY = 'etl.previewHeight'

/** Podgląd danych z połączenia: tabela (filtr, sortowanie, CSV) i profil kolumn. */
export function DataPreview({ title, preview, onClose }: { title: string; preview: Preview; onClose: () => void }) {
  const [tab, setTab] = useState<'data' | 'profile'>('data')
  const [filter, setFilter] = useState('')
  const [sort, setSort] = useState<Sort>(null)
  const [height, setHeight] = useState<number | null>(() => Number(localStorage.getItem(HEIGHT_KEY)) || null)
  const box = useRef<HTMLDivElement>(null)

  const rows = useMemo(() => {
    const needle = filter.trim().toLowerCase()
    let out = needle
      ? preview.rows.filter((r) => preview.columns.some((c) => formatCell(r[c.name]).toLowerCase().includes(needle)))
      : preview.rows
    if (sort) {
      const { column, desc } = sort
      out = [...out].sort((a, b) => {
        const res = compare(a[column], b[column])
        // Puste wartości zawsze na końcu.
        if (a[column] == null || b[column] == null) return res
        return desc ? -res : res
      })
    }
    return out
  }, [preview, filter, sort])

  const toggleSort = (column: string) =>
    setSort((s) => (s?.column !== column ? { column, desc: false } : s.desc ? null : { column, desc: true }))

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const el = box.current
    const parent = el?.parentElement
    if (!el || !parent) return
    const startY = e.clientY
    const start = el.offsetHeight
    const max = parent.clientHeight - 40
    let last = start
    const move = (ev: MouseEvent) => {
      last = Math.min(max, Math.max(120, start + startY - ev.clientY))
      setHeight(last)
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      localStorage.setItem(HEIGHT_KEY, String(last))
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }

  const shown = preview.rows.length
  const info =
    shown < preview.total
      ? `${preview.total.toLocaleString('pl-PL')} wierszy, w podglądzie pierwsze ${shown.toLocaleString('pl-PL')}`
      : `${preview.total.toLocaleString('pl-PL')} wierszy`

  return (
    <div className="preview" ref={box} style={height ? { height } : undefined}>
      <div className="preview-resize" onMouseDown={startResize} title="Przeciągnij, aby zmienić wysokość" />
      <div className="preview-head">
        <strong title="Dane płynące tym połączeniem">{title}</strong>
        <div className="preview-tabs">
          <button className={tab === 'data' ? 'active' : ''} onClick={() => setTab('data')}>
            Dane
          </button>
          <button className={tab === 'profile' ? 'active' : ''} onClick={() => setTab('profile')}>
            Profil kolumn
          </button>
        </div>
        <span>
          {info}
          {tab === 'data' && filter && ` · pasuje ${rows.length.toLocaleString('pl-PL')}`}
        </span>
        {tab === 'data' && (
          <>
            <input
              className="preview-filter"
              placeholder="Szukaj w wierszach…"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <button onClick={() => downloadCsv(title, preview, rows)} title="Pobierz widoczne wiersze jako CSV (Excel)">
              CSV
            </button>
          </>
        )}
        <button onClick={onClose}>Zamknij</button>
      </div>
      <div className="preview-body">
        {tab === 'data' ? (
          <table>
            <thead>
              <tr>
                {preview.columns.map((c) => (
                  <th key={c.name} onClick={() => toggleSort(c.name)} className="sortable" title="Sortuj">
                    {c.name}
                    {sort?.column === c.name && (sort.desc ? ' ▼' : ' ▲')}
                    <small>{c.type}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr key={i}>
                  {preview.columns.map((c) => {
                    const v = row[c.name]
                    return (
                      <td key={c.name} className={v == null ? 'null' : undefined}>
                        {formatCell(v)}
                      </td>
                    )
                  })}
                </tr>
              ))}
              {rows.length === 0 && (
                <tr>
                  <td colSpan={Math.max(1, preview.columns.length)} className="null">
                    {preview.columns.length === 0 ? 'Brak danych' : 'Brak wierszy'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        ) : (
          <ProfileTable preview={preview} />
        )}
      </div>
    </div>
  )
}

function ProfileTable({ preview }: { preview: Preview }) {
  const types = Object.fromEntries(preview.columns.map((c) => [c.name, c.type]))
  const total = preview.total
  return (
    <table className="profile">
      <thead>
        <tr>
          <th>Kolumna</th>
          <th>Typ</th>
          <th>Puste (NULL)</th>
          <th>Różnych wartości</th>
          <th>Min</th>
          <th>Max</th>
        </tr>
      </thead>
      <tbody>
        {(preview.profile ?? []).map((p) => (
          <tr key={p.name}>
            <td>
              <strong>{p.name}</strong>
            </td>
            <td>{types[p.name]}</td>
            <td className={p.nulls ? 'warn' : undefined}>
              {p.nulls.toLocaleString('pl-PL')}
              {total > 0 && p.nulls > 0 && ` (${Math.round((p.nulls * 100) / total)}%)`}
            </td>
            <td>
              {p.distinct == null ? '–' : p.distinct.toLocaleString('pl-PL')}
              {p.distinct != null && total > 1 && p.distinct === total && ' (unikalne)'}
            </td>
            <td>{p.min ?? '–'}</td>
            <td>{p.max ?? '–'}</td>
          </tr>
        ))}
      </tbody>
      <caption>Liczone na wszystkich {total.toLocaleString('pl-PL')} wierszach.</caption>
    </table>
  )
}

function compare(a: unknown, b: unknown): number {
  if (a == null && b == null) return 0
  if (a == null) return 1
  if (b == null) return -1
  if (typeof a === 'number' && typeof b === 'number') return a - b
  return formatCell(a).localeCompare(formatCell(b), 'pl', { numeric: true })
}

function formatCell(v: unknown): string {
  if (v === null || v === undefined) return 'NULL'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

function downloadCsv(title: string, preview: Preview, rows: Record<string, unknown>[]) {
  const cell = (v: unknown) => {
    if (v === null || v === undefined) return ''
    const s = typeof v === 'object' ? JSON.stringify(v) : String(v)
    return /[";\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const lines = [
    preview.columns.map((c) => cell(c.name)).join(';'),
    ...rows.map((r) => preview.columns.map((c) => cell(r[c.name])).join(';')),
  ]
  // BOM i średnik: Excel w polskich ustawieniach otwiera plik poprawnie.
  const blob = new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${title.replace(/[^\w.-]+/g, '_')}.csv`
  a.click()
  URL.revokeObjectURL(a.href)
}
