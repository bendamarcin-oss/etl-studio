import { useEffect, useState } from 'react'
import { api } from './api'
import type { EtlEdge } from './convert'

/** Wartość parametru wpisana jako tekst: liczby i true/false zamieniamy na typy JSON. */
function parseValue(text: string): unknown {
  const t = text.trim()
  if (/^-?\d+(\.\d+)?$/.test(t)) return Number(t)
  if (t === 'true' || t === 'false') return t === 'true'
  return text
}

interface ParamsProps {
  flowId: string
  /** Tylko dla nowego, niezapisanego przepływu: identyfikator to nazwa pliku. */
  onFlowIdChange?: (id: string) => void
  /** Zmienia się po każdym przebiegu, żeby odświeżyć zapamiętane wartości. */
  refreshKey?: unknown
  parameters: Record<string, unknown>
  onChange: (p: Record<string, unknown>) => void
  kind: 'data' | 'control'
}

/** Parametry przepływu (nazwa = wartość domyślna), używane w konfiguracji jako ${nazwa}. */
export function ParametersPanel({ flowId, onFlowIdChange, refreshKey, parameters, onChange, kind }: ParamsProps) {
  const [remembered, setRemembered] = useState<{ name: string; value: unknown; updated_at: string }[]>([])
  useEffect(() => {
    if (kind !== 'control' || onFlowIdChange) return setRemembered([])
    api.flowState(flowId).then(setRemembered).catch(() => setRemembered([]))
  }, [flowId, kind, onFlowIdChange, refreshKey])
  const [rows, setRows] = useState<[string, string][]>(() =>
    Object.entries(parameters).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]),
  )
  useEffect(() => {
    setRows(Object.entries(parameters).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(parameters)])

  const commit = (next: [string, string][]) => {
    setRows(next)
    onChange(Object.fromEntries(next.filter(([k]) => k.trim()).map(([k, v]) => [k.trim(), parseValue(v)])))
  }

  return (
    <div className="params-panel">
      <h3>Przepływ</h3>
      <label className="field">
        Identyfikator (nazwa pliku)
        <input
          value={flowId}
          disabled={!onFlowIdChange}
          onChange={(e) => onFlowIdChange?.(e.target.value.replace(/[^A-Za-z0-9_-]/g, '-'))}
          title={onFlowIdChange ? 'Ustal przed pierwszym zapisem' : 'Identyfikatora zapisanego przepływu nie zmienia się'}
        />
      </label>
      <h3>Parametry przepływu</h3>
      <p className="muted">
        {kind === 'control'
          ? 'Zmienne startowe. Kroki mogą je zmieniać; w polach używaj ${nazwa}, a w warunkach ścieżek samej nazwy.'
          : 'Wartości domyślne. W dowolnym polu wpisz ${nazwa}; pętla albo krok „Przepływ” może podać inne wartości.'}
      </p>
      {rows.map(([k, v], i) => (
        <div className="param-row" key={i}>
          <input
            value={k}
            placeholder="nazwa"
            onChange={(e) => commit(rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))}
          />
          <input
            value={v}
            placeholder="wartość"
            onChange={(e) => commit(rows.map((r, j) => (j === i ? [r[0], e.target.value] : r)))}
          />
          <button title="Usuń" onClick={() => commit(rows.filter((_, j) => j !== i))}>
            ×
          </button>
        </div>
      ))}
      <button onClick={() => setRows([...rows, ['', '']])}>+ Parametr</button>
      {kind === 'control' && remembered.length > 0 && (
        <>
          <h3>Zapamiętane wartości</h3>
          <p className="muted">
            Zapisane przez krok „Ustaw zmienną” z opcją „Zapamiętaj”. Mają pierwszeństwo przed wartościami domyślnymi.
            Usuń, żeby następny przebieg zaczął od wartości domyślnej.
          </p>
          {remembered.map((r) => (
            <div className="param-row" key={r.name}>
              <code className="state-name">{r.name}</code>
              <code className="state-value" title={`zapisano ${new Date(r.updated_at).toLocaleString('pl-PL')}`}>
                {JSON.stringify(r.value)}
              </code>
              <button
                title="Zapomnij"
                onClick={() => api.deleteFlowState(flowId, r.name).then(() => setRemembered(remembered.filter((x) => x.name !== r.name)))}
              >
                ×
              </button>
            </div>
          ))}
        </>
      )}
      <p className="muted hint-top">Kliknij węzeł albo ścieżkę na kanwie, żeby zobaczyć ich właściwości.</p>
    </div>
  )
}

const OUTCOMES: [string, string][] = [
  ['ok', 'OK (krok się udał)'],
  ['error', 'Błąd (krok się nie udał)'],
  ['done', 'Zawsze (po zakończeniu)'],
]

interface EdgeProps {
  edge: EtlEdge
  onChange: (patch: { sourceHandle?: string; condition?: string }) => void
  onDelete: () => void
}

/** Właściwości ścieżki w przepływie sterowania: kiedy prowadzi dalej i pod jakim warunkiem. */
export function EdgePanel({ edge, onChange, onDelete }: EdgeProps) {
  return (
    <div className="edge-panel">
      <h3>Ścieżka</h3>
      <div className="muted">
        {edge.source} → {edge.target}
      </div>
      <label>
        Kiedy
        <select value={edge.sourceHandle ?? 'ok'} onChange={(e) => onChange({ sourceHandle: e.target.value })}>
          {OUTCOMES.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </label>
      <label>
        Warunek (opcjonalnie)
        <input
          value={edge.data?.condition ?? ''}
          placeholder="np. wiersze > 0 and status == 'nowy'"
          onChange={(e) => onChange({ condition: e.target.value })}
        />
      </label>
      <p className="muted">
        Krok docelowy rusza, gdy wszystkie prowadzące do niego ścieżki są spełnione. Warunek używa nazw zmiennych,
        operatorów ==, !=, &lt;, &gt;, and, or, not, in i funkcji len, int, str, lower, upper.
      </p>
      <button onClick={onDelete}>Usuń ścieżkę</button>
    </div>
  )
}
