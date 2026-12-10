import { Handle, Position, type NodeProps } from '@xyflow/react'
import { createContext, useContext } from 'react'
import type { ComponentInfo } from './api'
import type { EtlNode as EtlNodeType } from './convert'

export const ComponentsContext = createContext<Record<string, ComponentInfo>>({})

const CATEGORY_LABEL = { source: 'Źródło', transform: 'Transformacja', target: 'Cel', task: 'Krok' } as const
const OUTCOME_LABEL: Record<string, string> = { ok: 'OK', error: 'Błąd', done: 'Zawsze' }

/** Węzeł na kanwie: nazwa komponentu, identyfikator, porty i stan po przebiegu. */
export function EtlNode({ id, data, selected }: NodeProps<EtlNodeType>) {
  const info = useContext(ComponentsContext)[data.type]
  const inputs = info?.inputs ?? []
  const outputs = info?.outputs ?? []
  const status = data.problems?.length ? 'invalid' : (data.stats?.status ?? 'idle')
  const category = info?.category ?? 'transform'
  const optional = new Set(info?.optionalInputs ?? [])
  // Węzeł rośnie z liczbą portów, żeby etykiety portów się nie nakładały.
  const minHeight = Math.max(56, 22 * Math.max(inputs.length, outputs.length) + 12)

  return (
    <div className={`etl-node cat-${category} status-${status} ${selected ? 'selected' : ''}`} style={{ minHeight }}>
      <div className="etl-node-cat">{CATEGORY_LABEL[category]}</div>
      <div className="etl-node-title">{info?.title ?? data.type}</div>
      <div className="etl-node-id">{id}</div>
      {!!data.problems?.length && <div className="etl-node-problem">{data.problems[0]}</div>}
      {data.stats && (
        <div className="etl-node-stats">
          {data.stats.status === 'ok' && (data.stats.message ?? `${data.stats.seconds.toFixed(3)} s`)}
          {data.stats.status === 'failed' && 'Błąd'}
          {data.stats.status === 'skipped' && 'Pominięty'}
        </div>
      )}
      {inputs.map((port, i) => (
        <Handle
          key={port}
          id={port}
          type="target"
          position={Position.Left}
          style={{ top: `${((i + 1) * 100) / (inputs.length + 1)}%` }}
          title={port}
        >
          {inputs.length > 1 && category !== 'task' && (
            <span className="port-label port-in">
              {port}
              {optional.has(port) ? ' (opcj.)' : ''}
            </span>
          )}
        </Handle>
      ))}
      {outputs.map((port, i) => (
        <Handle
          key={port}
          id={port}
          type="source"
          position={Position.Right}
          style={{ top: `${((i + 1) * 100) / (outputs.length + 1)}%` }}
          title={OUTCOME_LABEL[port] ?? port}
          className={category === 'task' ? `outcome-${port}` : undefined}
        >
          {outputs.length > 1 && (
            <span className="port-label port-out">{category === 'task' ? (OUTCOME_LABEL[port] ?? port) : port}</span>
          )}
        </Handle>
      ))}
    </div>
  )
}
