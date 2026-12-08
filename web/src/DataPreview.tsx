import type { Preview } from './api'

export function DataPreview({ title, preview, onClose }: { title: string; preview: Preview; onClose: () => void }) {
  return (
    <div className="preview">
      <div className="preview-head">
        <strong>{title}</strong>
        <span>
          {preview.rows.length} z {preview.total} wierszy
        </span>
        <button onClick={onClose}>Zamknij</button>
      </div>
      <div className="preview-body">
        <table>
          <thead>
            <tr>
              {preview.columns.map((c) => (
                <th key={c.name}>
                  {c.name}
                  <small>{c.type}</small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((row, i) => (
              <tr key={i}>
                {preview.columns.map((c) => (
                  <td key={c.name}>{formatCell(row[c.name])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function formatCell(v: unknown): string {
  if (v === null || v === undefined) return 'NULL'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}
