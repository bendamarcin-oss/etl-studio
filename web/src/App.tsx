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
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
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
import { FlowsHome } from './FlowsHome'
import { NotificationsPanel } from './NotificationsPanel'
import { RunsPanel } from './RunsPanel'
import { DRAG_TYPE, Palette } from './Palette'
import { ComponentsContext, EtlNode } from './EtlNode'
import { nextNodeId, toCanvas, toFlow, type EtlEdge, type EtlNode as EtlNodeType } from './convert'

const nodeTypes = { etl: EtlNode }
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
  const [toasts, setToasts] = useState<{ id: number; text: string; error: boolean }[]>([])
  const [view, setView] = useState<'flows' | 'editor'>('flows')
  const [saved, setSaved] = useState<string | null>(null) // zapisana wersja (JSON) do wykrywania zmian
  const fitPending = useRef(false)
  const [busy, setBusy] = useState(false)
  const [connections, setConnections] = useState<Record<string, ConnectionData>>({})
  const [connTypes, setConnTypes] = useState<Record<string, Record<string, unknown>>>({})
  const [editingConn, setEditingConn] = useState<EditingConnection | null>(null)
  const [showRuns, setShowRuns] = useState(false)
  const [showNotify, setShowNotify] = useState(false)
  const [runsKey, setRunsKey] = useState(0)

  // Komunikaty jako dymki w rogu: zwykłe znikają po 5 s, błędy po zamknięciu.
  const setMessage = useCallback((text: string) => {
    if (!text) return
    const error = /^(Błąd|Nie uruchomiono|Przebieg przerwany|Brak połączenia|Znaleziono problemy)/.test(text)
    const id = Date.now() + Math.random()
    setToasts((t) => [...t.slice(-3), { id, text, error }])
    if (!error) setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 5000)
  }, [])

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

  const addNode = useCallback(
    (type: string, position?: { x: number; y: number }) => {
      const id = nextNodeId(type, new Set(nodes.map((n) => n.id)))
      if (!position) {
        // Dwuklik w palecie: środek widocznej kanwy, z przesunięciem, żeby kolejne węzły się nie nakładały.
        const box = document.querySelector('.canvas')?.getBoundingClientRect()
        const center = box ? { x: box.left + box.width / 2, y: box.top + box.height / 2 } : { x: 400, y: 300 }
        const p = screenToFlowPosition(center)
        const shift = (nodes.length % 6) * 24
        position = { x: p.x - 80 + shift, y: p.y - 30 + shift }
      }
      setNodes((nds) => [...nds, { id, type: 'etl', position: position!, data: { type, config: {} } }])
      selectNode(id)
      invalidate()
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [screenToFlowPosition, nodes, setNodes, invalidate],
  )

  const onDrop = useCallback(
    (event: DragEvent) => {
      event.preventDefault()
      const type = event.dataTransfer.getData(DRAG_TYPE)
      if (!type) return
      addNode(type, screenToFlowPosition({ x: event.clientX, y: event.clientY }))
    },
    [screenToFlowPosition, addNode],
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
      setSaved(JSON.stringify(toFlow(flow.id, flow.name ?? flow.id, flow.kind ?? 'data', flow.parameters ?? {}, n, e)))
      setView('editor')
      setFlowId(flow.id)
      setFlowName(flow.name ?? flow.id)
      setFlowKind(flow.kind ?? 'data')
      setParameters(flow.parameters ?? {})
      setSelectedEdgeId(null)
      setNodes(n)
      setEdges(e)
      setSelectedId(null)
      invalidate()
      fitPending.current = true
    })

  const newFlow = (kind: FlowKind) => {
    if (!confirmDiscard()) return
    setSaved(null)
    setView('editor')
    setFlowKind(kind)
    setParameters({})
    setSelectedEdgeId(null)
    setFlowId(kind === 'control' ? 'nowe-sterowanie' : 'nowy-przeplyw')
    setFlowName(kind === 'control' ? 'Nowe sterowanie' : 'Nowy przepływ')
    setNodes([])
    setEdges([])
    setSelectedId(null)
    invalidate()
  }

  const save = () =>
    withBusy(async () => {
      const flow = currentFlow()
      await api.saveFlow(flow)
      setSaved(JSON.stringify(flow))
      setFlows(await api.listFlows())
      setMessage(`Zapisano „${flowName}”.`)
    })

  const runInBackground = () =>
    withBusy(async () => {
      const flow = currentFlow()
      await api.saveFlow(flow)
      setSaved(JSON.stringify(flow))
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

  const execute = (dryRun = false) =>
    withBusy(async () => {
      const res = await api.run(currentFlow(), dryRun && flowKind === 'data')
      setProblems(res.problems)
      setRun(res.problems.length ? null : res)
      // Otwarty podgląd zostaje, jeśli to połączenie nadal ma dane.
      setPreviewRef((ref) => (ref && res.previews[ref] ? ref : null))
      const failed = res.nodes.find((n) => n.status === 'failed')
      setMessage(
        res.problems.length
          ? `Nie uruchomiono: ${res.problems[0].node ? `[${res.problems[0].node}] ` : ''}${res.problems[0].message}${res.problems.length > 1 ? ` (i ${res.problems.length - 1} więcej, lista po prawej)` : ''}`
          : res.ok
            ? flowKind === 'control'
              ? 'Przebieg zakończony.'
              : `${dryRun ? 'Podgląd gotowy, nic nie zapisano.' : 'Przebieg zakończony.'} Kliknij połączenie, żeby zobaczyć dane.`
            : `Przebieg przerwany w „${failed?.node}”: ${failed?.error}`,
      )
    })

  const dirty = useMemo(() => JSON.stringify(currentFlow()) !== saved, [currentFlow, saved])
  const isNew = saved === null
  function confirmDiscard() {
    return !(dirty && nodes.length > 0) || window.confirm('Masz niezapisane zmiany w bieżącym przepływie. Porzucić je?')
  }
  const openFlow = (id: string) => {
    if (id === flowId && !isNew) return setView('editor')
    if (confirmDiscard()) loadFlow(id)
  }

  // Dopasowanie widoku po wczytaniu, gdy kanwa jest już widoczna (na liście jest ukryta).
  useEffect(() => {
    if (view !== 'editor' || !fitPending.current || nodes.length === 0) return
    fitPending.current = false
    // Chwila na zmierzenie węzłów po pokazaniu kanwy.
    setTimeout(() => fitView({ padding: 0.15, maxZoom: 1 }), 60)
  }, [view, nodes, fitView])

  // Ctrl+S zapisuje przepływ (w edytorze).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        if (view === 'editor' && !busy) save()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  // Ostrzeżenie przy zamykaniu karty z niezapisanymi zmianami.
  useEffect(() => {
    if (!dirty || nodes.length === 0) return
    const onBefore = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', onBefore)
    return () => window.removeEventListener('beforeunload', onBefore)
  }, [dirty, nodes.length])

  const selected = nodes.find((n) => n.id === selectedId)
  const selectedInfo = selected ? byType[selected.data.type] : undefined
  const selectedEdge = flowKind === 'control' ? edges.find((e) => e.id === selectedEdgeId) : undefined
  const selectedStats = run?.nodes.find((s) => s.node === selectedId)
  // Wszystkie problemy, z nazwą kroku, w jednym miejscu (problem kroku jest też zaznaczony na kanwie).
  const flowProblems = problems
  const preview = previewRef ? run?.previews[previewRef] : undefined

  return (
    <ComponentsContext.Provider value={byType}>
      <div className={`app ${view === 'flows' ? 'view-flows' : ''}`}>
        <header className="toolbar">
          <strong className="brand">ETL Studio</strong>
          <div className="segmented">
            <button className={view === 'flows' ? 'active' : ''} onClick={() => setView('flows')}>
              Przepływy
            </button>
            <button className={view === 'editor' ? 'active' : ''} onClick={() => setView('editor')}>
              Edytor
            </button>
          </div>
          {view === 'editor' && (
            <>
              <div className="flow-title">
                <span className={`kind-badge ${flowKind}`}>{flowKind === 'control' ? 'Sterowanie' : 'Dane'}</span>
                <input
                  className="title-input"
                  value={flowName}
                  onChange={(e) => setFlowName(e.target.value)}
                  title="Nazwa przepływu (kliknij, żeby zmienić)"
                  size={Math.max(12, flowName.length + 1)}
                />
                <span className={`save-state ${dirty ? 'dirty' : ''}`} title={isNew ? 'Jeszcze nie zapisany' : dirty ? 'Niezapisane zmiany' : 'Zapisano'}>
                  {isNew ? 'nowy, niezapisany' : dirty ? '● niezapisane zmiany' : '✓ zapisano'}
                </span>
              </div>
              <div className="toolbar-group">
                <button onClick={validate} disabled={busy} title="Sprawdź poprawność bez uruchamiania">
                  Sprawdź
                </button>
                {flowKind === 'data' && (
                  <button
                    onClick={() => execute(true)}
                    disabled={busy || nodes.length === 0}
                    title="Policz przepływ i pokaż dane na połączeniach, bez zapisu do celów"
                  >
                    👁 Podgląd
                  </button>
                )}
                <button
                  onClick={() => execute()}
                  disabled={busy || nodes.length === 0}
                  className="primary"
                  title={flowKind === 'data' ? 'Uruchom teraz w edytorze, z zapisem do celów' : 'Uruchom teraz w edytorze'}
                >
                  {busy ? 'Pracuję…' : '▶ Uruchom'}
                </button>
                <button onClick={runInBackground} disabled={busy || nodes.length === 0} title="Zapisuje przepływ i uruchamia go w tle (z historią i powiadomieniami)">
                  W tle
                </button>
              </div>
              <div className="toolbar-group">
                <button onClick={save} disabled={busy} className={dirty ? 'attention' : ''} title="Zapisz (Ctrl+S)">
                  Zapisz
                </button>
              </div>
              <div className="toolbar-group icons">
                <button onClick={openRuns} disabled={busy} title="Historia przebiegów i harmonogram" className={showRuns ? 'active' : ''}>
                  🕒 Historia
                </button>
                <button onClick={openNotify} disabled={busy} title="Powiadomienia e-mail" className={showNotify ? 'active' : ''}>
                  🔔
                </button>
              </div>
            </>
          )}
        </header>
        {view === 'flows' && (
          <FlowsHome currentId={isNew ? null : flowId} onOpen={openFlow} onNew={newFlow} notify={setMessage} />
        )}
        <div className="toasts">
          {toasts.map((t) => (
            <div key={t.id} className={`toast ${t.error ? 'error' : ''}`}>
              <span>{t.text}</span>
              <button onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))} title="Zamknij">
                ×
              </button>
            </div>
          ))}
        </div>

        <aside className="palette">
          <Palette
            components={components}
            categories={CATEGORIES[flowKind]}
            onAdd={(type) => addNode(type)}
            connectionCount={Object.keys(connections).length}
            connections={
              <section>
                {Object.keys(connections).length === 0 && (
                  <p className="hint">Brak połączeń. Dodaj połączenie z bazą SQL, API (HTTP) albo pocztą (SMTP).</p>
                )}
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
            }
          />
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
              flowId={flowId}
              refreshKey={run}
              onFlowIdChange={isNew ? setFlowId : undefined}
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
