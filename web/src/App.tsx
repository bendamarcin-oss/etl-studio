import Form from '@rjsf/core'
import validator from '@rjsf/validator-ajv8'
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  addEdge,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type IsValidConnection,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react'
import {
  api,
  type Category,
  type ComponentInfo,
  type ConnectionData,
  type FlowKind,
  type FlowSummary,
  type Problem,
  type RunResponse,
} from './api'
import { ConnectionEditor, type EditingConnection } from './ConnectionEditor'
import { prepareForm } from './schema'
import { DataPreview } from './DataPreview'
import { EdgePanel, ParametersPanel } from './FlowPanels'
import { NotificationsPanel } from './NotificationsPanel'
import { RunsPanel } from './RunsPanel'
import { ComponentsContext, EtlNode } from './EtlNode'
import { nextNodeId, toCanvas, toFlow, type EtlEdge, type EtlNode as EtlNodeType } from './convert'

const nodeTypes = { etl: EtlNode }
const DRAG_TYPE = 'application/etl-component'
const CATEGORIES: Record<FlowKind, { key: Category; label: string }[]> = {
  data: [
    { key: 'source', label: 'Źródła' },
    { key: 'transform', label: 'Transformacje' },
    { key: 'target', label: 'Cele' },
  ],
  control: [{ key: 'task', label: 'Kroki' }],
}

export default function App() {
  return (
    <ReactFlowProvider>
      <Editor />
    </ReactFlowProvider>
  )
}

function Editor() {
  const { screenToFlowPosition, fitView } = useReactFlow()
  const [components, setComponents] = useState<ComponentInfo[]>([])
  const [flows, setFlows] = useState<FlowSummary[]>([])
  const [flowKind, setFlowKind] = useState<FlowKind>('data')
  const [parameters, setParameters] = useState<Record<string, unknown>>({})
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null)
  const [flowId, setFlowId] = useState('nowy-przeplyw')
  const [flowName, setFlowName] = useState('Nowy przepływ')
  const [nodes, setNodes, onNodesChange] = useNodesState<EtlNodeType>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<EtlEdge>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [previewRef, setPreviewRef] = useState<string | null>(null)
  const [run, setRun] = useState<RunResponse | null>(null)
  const [problems, setProblems] = useState<Problem[]>([])
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [connections, setConnections] = useState<Record<string, ConnectionData>>({})
  const [connTypes, setConnTypes] = useState<Record<string, Record<string, unknown>>>({})
  const [editingConn, setEditingConn] = useState<EditingConnection | null>(null)
  const [showRuns, setShowRuns] = useState(false)
  const [showNotify, setShowNotify] = useState(false)
  const [runsKey, setRunsKey] = useState(0)

  const byType = useMemo(() => Object.fromEntries(components.map((c) => [c.type, c])), [components])

  useEffect(() => {
    api.components().then(setComponents).catch((e) => setMessage(`Brak połączenia z serwerem: ${e.message}`))
    api.listFlows().then(setFlows).catch(() => {})
    api.connections().then(setConnections).catch(() => {})
    api.connectionTypes().then(setConnTypes).catch(() => {})
  }, [])

  const reloadConnections = () => api.connections().then(setConnections)
  const selectNode = (id: string | null) => {
    setSelectedId(id)
    setSelectedEdgeId(null)
    if (id) {
      setEditingConn(null)
      setShowRuns(false)
      setShowNotify(false)
    }
  }
  const openConnection = (editing: EditingConnection) => {
    setSelectedId(null)
    setSelectedEdgeId(null)
    setShowRuns(false)
    setShowNotify(false)
    setEditingConn(editing)
  }
  const openRuns = () => {
    setSelectedId(null)
    setSelectedEdgeId(null)
    setEditingConn(null)
    setShowNotify(false)
    setShowRuns(true)
  }
  const openNotify = () => {
    setSelectedId(null)
    setSelectedEdgeId(null)
    setEditingConn(null)
    setShowRuns(false)
    setShowNotify(true)
  }

  // Każda zmiana przepływu unieważnia wynik ostatniego przebiegu i walidacji.
  const invalidate = useCallback(() => {
    setRun(null)
    setProblems([])
    setPreviewRef(null)
  }, [])

  const currentFlow = useCallback(
    () => toFlow(flowId, flowName, flowKind, parameters, nodes, edges),
    [flowId, flowName, flowKind, parameters, nodes, edges],
  )

  // Węzły i krawędzie do wyświetlenia: dane bazowe + wynik przebiegu i problemy walidacji.
  const viewNodes = useMemo(() => {
    const stats = Object.fromEntries((run?.nodes ?? []).map((s) => [s.node, s]))
    return nodes.map((n) => {
      const nodeProblems = problems.filter((p) => p.node === n.id).map((p) => p.message)
      return { ...n, data: { ...n.data, stats: stats[n.id], problems: nodeProblems } }
    })
  }, [nodes, run, problems])

  const viewEdges = useMemo(() => {
    const stats = Object.fromEntries((run?.nodes ?? []).map((s) => [s.node, s]))
    if (flowKind === 'control')
      return edges.map((e) => ({
        ...e,
        label: e.data?.condition || undefined,
        className: `edge-${e.sourceHandle}`,
        selected: e.id === selectedEdgeId,
      }))
    return edges.map((e) => {
      const rows = stats[e.source]?.rows_out[e.sourceHandle ?? '']
      const ref = `${e.source}.${e.sourceHandle}`
      return {
        ...e,
        label: rows === undefined ? undefined : `${rows.toLocaleString('pl-PL')} wierszy`,
        animated: previewRef === ref,
        className: rows === undefined ? '' : 'has-rows',
      }
    })
  }, [edges, run, previewRef, flowKind, selectedEdgeId])

  const onConnect = useCallback(
    (c: Connection) => {
      setEdges((eds) => addEdge({ ...c, id: `${c.source}.${c.sourceHandle}->${c.target}.${c.targetHandle}` }, eds))
      invalidate()
    },
    [setEdges, invalidate],
  )

  // Dane: do jednego wejścia jedno połączenie. Sterowanie: do kroku może prowadzić wiele ścieżek.
  const isValidConnection: IsValidConnection = useCallback(
    (c) =>
      c.source !== c.target &&
      (flowKind === 'control'
        ? !edges.some((e) => e.source === c.source && e.target === c.target && e.sourceHandle === c.sourceHandle)
        : !edges.some((e) => e.target === c.target && e.targetHandle === c.targetHandle)),
    [edges, flowKind],
  )

  const updateEdge = (id: string, patch: { sourceHandle?: string; condition?: string }) => {
    const old = edges.find((e) => e.id === id)
    if (!old) return
    const sourceHandle = patch.sourceHandle ?? old.sourceHandle
    const newId = `${old.source}.${sourceHandle}->${old.target}.${old.targetHandle}`
    const condition = patch.condition ?? old.data?.condition
    setEdges((eds) => eds.map((e) => (e.id === id ? { ...e, id: newId, sourceHandle, data: { ...e.data, condition } } : e)))
    setSelectedEdgeId(newId)
    invalidate()
  }

  const onDrop = useCallback(
    (event: DragEvent) => {
      event.preventDefault()
      const type = event.dataTransfer.getData(DRAG_TYPE)
      if (!type) return
      const position = screenToFlowPosition({ x: event.clientX, y: event.clientY })
      const id = nextNodeId(type, new Set(nodes.map((n) => n.id)))
      setNodes((nds) => [...nds, { id, type: 'etl', position, data: { type, config: {} } }])
      selectNode(id)
      invalidate()
    },
    [screenToFlowPosition, nodes, setNodes, invalidate],
  )

  const updateConfig = (id: string, config: Record<string, unknown>) => {
    setNodes((nds) => nds.map((n) => (n.id === id ? { ...n, data: { ...n.data, config } } : n)))
    invalidate()
  }

  const withBusy = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      setMessage(`Błąd: ${(e as Error).message}`)
    } finally {
      setBusy(false)
    }
  }

  const loadFlow = (id: string) =>
    withBusy(async () => {
      const flow = await api.getFlow(id)
      const { nodes: n, edges: e } = toCanvas(flow)
      setFlowId(flow.id)
      setFlowName(flow.name ?? flow.id)
      setFlowKind(flow.kind ?? 'data')
      setParameters(flow.parameters ?? {})
      setSelectedEdgeId(null)
      setNodes(n)
      setEdges(e)
      setSelectedId(null)
      invalidate()
      setMessage(`Wczytano „${flow.name ?? flow.id}”.`)
      requestAnimationFrame(() => fitView({ padding: 0.2, maxZoom: 1 }))
    })

  const newFlow = (kind: FlowKind) => {
    setFlowKind(kind)
    setParameters({})
    setSelectedEdgeId(null)
    setFlowId(kind === 'control' ? 'nowe-sterowanie' : 'nowy-przeplyw')
    setFlowName(kind === 'control' ? 'Nowe sterowanie' : 'Nowy przepływ')
    setNodes([])
    setEdges([])
    setSelectedId(null)
    invalidate()
    setMessage('')
  }

  const save = () =>
    withBusy(async () => {
      await api.saveFlow(currentFlow())
      setFlows(await api.listFlows())
      setMessage(`Zapisano „${flowName}”.`)
    })

  const runInBackground = () =>
    withBusy(async () => {
      await api.saveFlow(currentFlow())
      setFlows(await api.listFlows())
      const run = await api.enqueueRun(flowId)
      openRuns()
      setRunsKey((k) => k + 1)
      setMessage(`Zapisano i dodano przebieg #${run.id} do kolejki.`)
    })

  const validate = () =>
    withBusy(async () => {
      const { problems: p } = await api.validate(currentFlow())
      setRun(null)
      setProblems(p)
      setMessage(p.length ? `Znaleziono problemy: ${p.length}. Szczegóły w panelu po prawej.` : 'Przepływ jest poprawny.')
    })

  const execute = () =>
    withBusy(async () => {
      const res = await api.run(currentFlow())
      setProblems(res.problems)
      setRun(res.problems.length ? null : res)
      const failed = res.nodes.find((n) => n.status === 'failed')
      setMessage(
        res.problems.length
          ? `Nie uruchomiono: ${res.problems[0].node ? `[${res.problems[0].node}] ` : ''}${res.problems[0].message}${res.problems.length > 1 ? ` (i ${res.problems.length - 1} więcej, lista po prawej)` : ''}`
          : res.ok
            ? (flowKind === 'control' ? 'Przebieg zakończony.' : 'Przebieg zakończony. Kliknij połączenie, żeby zobaczyć dane.')
            : `Przebieg przerwany w „${failed?.node}”: ${failed?.error}`,
      )
    })

  const selected = nodes.find((n) => n.id === selectedId)
  const selectedInfo = selected ? byType[selected.data.type] : undefined
  const selectedEdge = flowKind === 'control' ? edges.find((e) => e.id === selectedEdgeId) : undefined
  const selectedStats = run?.nodes.find((s) => s.node === selectedId)
  // Wszystkie problemy, z nazwą kroku, w jednym miejscu (problem kroku jest też zaznaczony na kanwie).
  const flowProblems = problems
  const preview = previewRef ? run?.previews[previewRef] : undefined

  return (
    <ComponentsContext.Provider value={byType}>
      <div className="app">
        <header className="toolbar">
          <strong className="brand">ETL Studio</strong>
          <select value="" onChange={(e) => e.target.value && loadFlow(e.target.value)} disabled={busy}>
            <option value="">Otwórz przepływ…</option>
            {flows.map((f) => (
              <option key={f.id} value={f.id}>
                {(f.kind === 'control' ? '⚙ ' : '') + (f.name ?? f.id)}
              </option>
            ))}
          </select>
          <select value="" onChange={(e) => e.target.value && newFlow(e.target.value as FlowKind)} disabled={busy}>
            <option value="">Nowy…</option>
            <option value="data">Przepływ danych</option>
            <option value="control">Przepływ sterowania</option>
          </select>
          <span className={`kind-badge ${flowKind}`}>{flowKind === 'control' ? 'Sterowanie' : 'Dane'}</span>
          <label>
            Nazwa <input value={flowName} onChange={(e) => setFlowName(e.target.value)} />
          </label>
          <label>
            Id <input value={flowId} onChange={(e) => setFlowId(e.target.value)} className="narrow" />
          </label>
          <button onClick={save} disabled={busy}>
            Zapisz
          </button>
          <button onClick={validate} disabled={busy}>
            Sprawdź
          </button>
          <button onClick={execute} disabled={busy || nodes.length === 0} className="primary">
            {busy ? 'Pracuję…' : 'Uruchom'}
          </button>
          <button onClick={runInBackground} disabled={busy || nodes.length === 0} title="Zapisuje przepływ i uruchamia go w tle">
            Uruchom w tle
          </button>
          <button onClick={openRuns} disabled={busy}>
            Historia i harmonogram
          </button>
          <button onClick={openNotify} disabled={busy}>
            Powiadomienia
          </button>
          <span className="message">{message}</span>
        </header>

        <aside className="palette">
          {CATEGORIES[flowKind].map((cat) => (
            <section key={cat.key}>
              <h3>{cat.label}</h3>
              {components
                .filter((c) => c.category === cat.key)
                .map((c) => (
                  <div
                    key={c.type}
                    className={`palette-item cat-${c.category}`}
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.setData(DRAG_TYPE, c.type)
                      e.dataTransfer.effectAllowed = 'move'
                    }}
                    title={c.description || c.type}
                  >
                    {c.title}
                  </div>
                ))}
            </section>
          ))}
          <section>
            <h3>Połączenia</h3>
            {Object.entries(connections).map(([name, c]) => (
              <div
                key={name}
                className={`conn-item ${editingConn?.name === name ? 'active' : ''}`}
                onClick={() => openConnection({ name, data: c, isNew: false })}
              >
                <span className="conn-kind">{c.kind.toUpperCase()}</span> {name}
              </div>
            ))}
            <div className="button-row">
              <button onClick={() => openConnection({ name: '', data: { kind: 'sql', dialect: 'postgresql' }, isNew: true })}>
                + SQL
              </button>
              <button onClick={() => openConnection({ name: '', data: { kind: 'http', auth: 'none' }, isNew: true })}>
                + HTTP
              </button>
              <button onClick={() => openConnection({ name: '', data: { kind: 'smtp', port: 587, security: 'starttls' }, isNew: true })}>
                + SMTP
              </button>
            </div>
          </section>
          <p className="hint">Przeciągnij komponent na kanwę, połącz porty, kliknij węzeł, żeby go skonfigurować.</p>
        </aside>

        <main className="canvas" onDragOver={(e) => e.preventDefault()} onDrop={onDrop}>
          <ReactFlow
            nodes={viewNodes}
            edges={viewEdges}
            nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={(changes) => {
              onEdgesChange(changes)
              // Zaznaczenie krawędzi nie zmienia przepływu; usunięcie tak.
              if (changes.getByType('remove').length > 0) invalidate()
            }}
            onNodesDelete={() => {
              setSelectedId(null)
              invalidate()
            }}
            onConnect={onConnect}
            isValidConnection={isValidConnection}
            onNodeClick={(_, n) => selectNode(n.id)}
            onEdgeClick={(_, e) => {
              if (flowKind === 'control') {
                selectNode(null)
                setEditingConn(null)
                setShowRuns(false)
                setShowNotify(false)
                setSelectedEdgeId(e.id)
              } else if (run) setPreviewRef(`${e.source}.${e.sourceHandle}`)
            }}
            onPaneClick={() => selectNode(null)}
            fitView
            fitViewOptions={{ maxZoom: 1 }}
            deleteKeyCode={['Backspace', 'Delete']}
          >
            <Background gap={16} />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
          {preview && previewRef && (
            <DataPreview title={previewRef} preview={preview} onClose={() => setPreviewRef(null)} />
          )}
        </main>

        <aside className="properties">
          {flowProblems.length > 0 && (
            <div className="problems">
              <h3>Problemy przepływu</h3>
              <ul>
                {flowProblems.map((p, i) => (
                  <li key={i}>
                    {p.node ? (
                      <a href="#" onClick={(e) => (e.preventDefault(), selectNode(p.node))}>
                        <strong>{p.node}</strong>
                      </a>
                    ) : null}
                    {p.node ? ': ' : ''}
                    {p.message}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {showNotify ? (
            <NotificationsPanel connections={connections} onClose={() => setShowNotify(false)} />
          ) : showRuns ? (
            <RunsPanel key={flowId} flowId={flowId} refreshKey={runsKey} />
          ) : editingConn ? (
            <ConnectionEditor
              key={editingConn.name + String(editingConn.isNew)}
              editing={editingConn}
              types={connTypes}
              onSaved={(name) => {
                reloadConnections().then(() => setEditingConn((e) => (e ? { ...e, name, isNew: false } : e)))
              }}
              onDeleted={() => {
                setEditingConn(null)
                reloadConnections()
              }}
              onCancel={() => setEditingConn(null)}
            />
          ) : selected && selectedInfo ? (
            <>
              <h3>{selectedInfo.title}</h3>
              <div className="muted">
                {selected.id} · {selectedInfo.type}
              </div>
              {selectedInfo.description && <p className="muted">{selectedInfo.description}</p>}
              <button
                className="danger-link"
                onClick={() => {
                  setNodes((nds) => nds.filter((n) => n.id !== selected.id))
                  setEdges((eds) => eds.filter((e) => e.source !== selected.id && e.target !== selected.id))
                  setSelectedId(null)
                  invalidate()
                }}
              >
                Usuń z przepływu
              </button>
              {(viewNodes.find((n) => n.id === selected.id)?.data.problems ?? []).map((p, i) => (
                <div key={i} className="problem">
                  {p}
                </div>
              ))}
              {selectedStats?.error && <div className="problem">{selectedStats.error}</div>}
              <Form
                key={selected.id}
                {...prepareForm(
                  selectedInfo.configSchema,
                  connections,
                  'Konfiguracja',
                  flows.map((f) => f.id).filter((id) => id !== flowId),
                )}
                formData={selected.data.config}
                validator={validator}
                onChange={(e) => updateConfig(selected.id, (e.formData ?? {}) as Record<string, unknown>)}
              />
            </>
          ) : selectedEdge ? (
            <EdgePanel
              key={selectedEdge.id}
              edge={selectedEdge}
              onChange={(patch) => updateEdge(selectedEdge.id, patch)}
              onDelete={() => {
                setEdges((eds) => eds.filter((e) => e.id !== selectedEdge.id))
                setSelectedEdgeId(null)
                invalidate()
              }}
            />
          ) : (
            <ParametersPanel
              kind={flowKind}
              parameters={parameters}
              onChange={(p) => {
                setParameters(p)
                invalidate()
              }}
            />
          )}
        </aside>
      </div>
    </ComponentsContext.Provider>
  )
}
