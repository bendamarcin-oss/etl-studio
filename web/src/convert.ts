// Konwersja między modelem przepływu (JSON silnika) a węzłami i krawędziami React Flow.
import type { Edge, Node } from '@xyflow/react'
import type { Flow, FlowKind, NodeStats } from './api'

export type EtlNodeData = {
  type: string
  config: Record<string, unknown>
  stats?: NodeStats
  problems?: string[]
}
export type EtlNode = Node<EtlNodeData, 'etl'>
export type EtlEdge = Edge<{ condition?: string }>

export const edgeId = (from: string, to: string) => `${from}->${to}`

export function toCanvas(flow: Flow): { nodes: EtlNode[]; edges: EtlEdge[] } {
  const nodes: EtlNode[] = flow.nodes.map((n, i) => ({
    id: n.id,
    type: 'etl',
    position: n.position ?? { x: 80 + 240 * i, y: 120 },
    data: { type: n.type, config: n.config ?? {} },
  }))
  const edges: EtlEdge[] = flow.edges.map((e) => {
    const [source, sourceHandle] = splitRef(e.from)
    const [target, targetHandle] = splitRef(e.to)
    return { id: edgeId(e.from, e.to), source, sourceHandle, target, targetHandle, data: { condition: e.condition } }
  })
  return { nodes, edges }
}

export function toFlow(
  id: string,
  name: string,
  kind: FlowKind,
  parameters: Record<string, unknown>,
  nodes: EtlNode[],
  edges: EtlEdge[],
): Flow {
  return {
    id,
    name,
    kind,
    parameters,
    nodes: nodes.map((n) => ({
      id: n.id,
      type: n.data.type,
      config: n.data.config,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    })),
    edges: edges.map((e) => ({
      from: `${e.source}.${e.sourceHandle}`,
      to: `${e.target}.${e.targetHandle}`,
      ...(e.data?.condition ? { condition: e.data.condition } : {}),
    })),
  }
}

function splitRef(ref: string): [string, string] {
  const i = ref.indexOf('.')
  return [ref.slice(0, i), ref.slice(i + 1)]
}

/** Następny wolny identyfikator węzła, np. filter_2. */
export function nextNodeId(type: string, existing: Set<string>): string {
  const base = type.split('.').pop() ?? 'node'
  for (let i = 1; ; i++) {
    const id = `${base}_${i}`
    if (!existing.has(id)) return id
  }
}
