import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Category, ComponentInfo } from './api'

export const DRAG_TYPE = 'application/etl-component'

const COLLAPSED_KEY = 'etl.palette.collapsed'

/** Porównanie bez wielkości liter i polskich znaków („zlacz” znajdzie „Złączenie”). */
export function fold(text: string): string {
  return text
    .toLowerCase()
    .replace(/ł/g, 'l')
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
}

export function matches(c: ComponentInfo, query: string): boolean {
  const words = fold(query).split(/\s+/).filter(Boolean)
  const hay = fold(`${c.title} ${c.description ?? ''} ${c.type}`)
  return words.every((w) => hay.includes(w))
}

/** Paleta: wyszukiwarka, zwijane sekcje komponentów i zakładka połączeń. */
export function Palette({
  components,
  categories,
  onAdd,
  connectionCount,
  connections,
}: {
  components: ComponentInfo[]
  categories: { key: Category; label: string }[]
  onAdd: (type: string) => void
  connectionCount: number
  connections: ReactNode
}) {
  const [tab, setTab] = useState<'components' | 'connections'>('components')
  const [query, setQuery] = useState('')
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>(() => {
    try {
      return JSON.parse(localStorage.getItem(COLLAPSED_KEY) ?? '{}')
    } catch {
      return {}
    }
  })
  const search = useRef<HTMLInputElement>(null)

  useEffect(() => localStorage.setItem(COLLAPSED_KEY, JSON.stringify(collapsed)), [collapsed])

  // Ctrl+K albo „/” poza polami tekstowymi: przejdź do wyszukiwarki.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      const typing = el.closest('input, textarea, select, [contenteditable="true"]')
      if ((e.ctrlKey && e.key.toLowerCase() === 'k') || (!typing && e.key === '/')) {
        e.preventDefault()
        setTab('components')
        setTimeout(() => search.current?.focus(), 0)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const found = useMemo(() => components.filter((c) => !query.trim() || matches(c, query)), [components, query])
  const searching = query.trim() !== ''

  return (
    <>
      <div className="palette-tabs">
        <button className={tab === 'components' ? 'active' : ''} onClick={() => setTab('components')}>
          Komponenty
        </button>
        <button className={tab === 'connections' ? 'active' : ''} onClick={() => setTab('connections')}>
          Połączenia{connectionCount ? ` (${connectionCount})` : ''}
        </button>
      </div>
      {tab === 'connections' ? (
        connections
      ) : (
        <>
          <input
            ref={search}
            className="palette-search"
            type="search"
            placeholder="Szukaj (Ctrl+K)…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setQuery('')
              // Enter dodaje pierwszy znaleziony komponent.
              if (e.key === 'Enter' && searching && found.length > 0) {
                onAdd(found[0].type)
                setQuery('')
              }
            }}
          />
          {categories.map((cat) => {
            const items = found.filter((c) => c.category === cat.key)
            if (searching && items.length === 0) return null
            const isOpen = searching || !collapsed[cat.key]
            return (
              <section key={cat.key}>
                <h3
                  className="palette-section"
                  onClick={() => !searching && setCollapsed((s) => ({ ...s, [cat.key]: !s[cat.key] }))}
                  title={searching ? undefined : isOpen ? 'Zwiń' : 'Rozwiń'}
                >
                  <span className="chevron">{isOpen ? '▾' : '▸'}</span> {cat.label}
                  <span className="count">{items.length}</span>
                </h3>
                {isOpen &&
                  items.map((c) => (
                    <div
                      key={c.type}
                      className={`palette-item cat-${c.category}`}
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.setData(DRAG_TYPE, c.type)
                        e.dataTransfer.effectAllowed = 'move'
                      }}
                      onDoubleClick={() => onAdd(c.type)}
                      title={`${c.description || c.type}\n\nPrzeciągnij na kanwę albo kliknij dwukrotnie.`}
                    >
                      <div>{c.title}</div>
                      {searching && c.description && <small>{c.description}</small>}
                    </div>
                  ))}
              </section>
            )
          })}
          {searching && found.length === 0 && <p className="hint">Nic nie pasuje do „{query}”.</p>}
          <p className="hint">
            Przeciągnij komponent na kanwę albo kliknij go dwukrotnie. W wyszukiwarce Enter dodaje pierwszy wynik.
          </p>
        </>
      )}
    </>
  )
}
