import Form from '@rjsf/core'
import validator from '@rjsf/validator-ajv8'
import { useEffect, useState } from 'react'
import { api, type ConnectionData } from './api'
import { prepareForm } from './schema'

const KIND_TITLES: Record<string, string> = { sql: 'Baza SQL', http: 'API / WWW (HTTP)', smtp: 'Poczta (SMTP)' }

export interface EditingConnection {
  name: string
  data: ConnectionData
  isNew: boolean
}

interface Props {
  editing: EditingConnection
  types: Record<string, Record<string, unknown>>
  onSaved: (name: string) => void
  onDeleted: () => void
  onCancel: () => void
}

/** Panel edycji połączenia: nazwa, formularz z JSON Schema, test i usunięcie. */
export function ConnectionEditor({ editing, types, onSaved, onDeleted, onCancel }: Props) {
  const [name, setName] = useState(editing.name)
  const [data, setData] = useState<ConnectionData>(editing.data)
  const [status, setStatus] = useState<{ ok: boolean; message: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [secrets, setSecrets] = useState<string | null>(null)
  useEffect(() => {
    api.secrets().then((s) => setSecrets(s.description)).catch(() => setSecrets(null))
  }, [])
  const { schema, uiSchema } = prepareForm(types[data.kind] ?? {}, {}, KIND_TITLES[data.kind] ?? data.kind)

  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      setStatus({ ok: false, message: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="conn-editor">
      <h3>{editing.isNew ? 'Nowe połączenie' : 'Połączenie'}</h3>
      <label>
        Nazwa
        <input value={name} disabled={!editing.isNew} onChange={(e) => setName(e.target.value)} />
      </label>
      <Form
        schema={schema}
        uiSchema={uiSchema}
        formData={data}
        validator={validator}
        onChange={(e) => setData({ ...(e.formData as ConnectionData), kind: data.kind })}
      />
      {secrets && <p className="hint">🔒 Hasła i tokeny są przechowywane w: {secrets}.</p>}
      {status && <div className={status.ok ? 'ok-box' : 'problem'}>{status.message}</div>}
      <div className="button-row">
        <button
          className="primary"
          disabled={busy || !name}
          onClick={() =>
            act(async () => {
              await api.saveConnection(name, data)
              setStatus({ ok: true, message: 'Zapisano.' })
              onSaved(name)
            })
          }
        >
          Zapisz
        </button>
        <button
          disabled={busy || editing.isNew}
          onClick={() => act(async () => setStatus(await api.testConnection(name)))}
          title="Najpierw zapisz połączenie"
        >
          Testuj
        </button>
        {!editing.isNew && (
          <button
            disabled={busy}
            onClick={() =>
              act(async () => {
                await api.deleteConnection(name)
                onDeleted()
              })
            }
          >
            Usuń
          </button>
        )}
        <button onClick={onCancel}>Zamknij</button>
      </div>
      <p className="muted">Hasła i tokeny są zapisywane w postaci zaszyfrowanej i nie wracają do przeglądarki.</p>
    </div>
  )
}
