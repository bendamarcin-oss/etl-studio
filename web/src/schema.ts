// Dopasowanie JSON Schema z serwera do formularza RJSF:
// pola połączeń dostają listę połączeń danego typu, a pola z formatem textarea/password odpowiedni widżet.
import type { RJSFSchema, UiSchema } from '@rjsf/utils'
import type { ConnectionData } from './api'

type Prop = Record<string, unknown>

export function prepareForm(
  schema: Record<string, unknown>,
  connections: Record<string, ConnectionData>,
  title = 'Konfiguracja',
  flows: string[] = [],
): { schema: RJSFSchema; uiSchema: UiSchema } {
  const props = (schema.properties ?? {}) as Record<string, Prop>
  const newProps: Record<string, Prop> = {}
  const uiSchema: UiSchema = { 'ui:title': title, 'ui:submitButtonOptions': { norender: true } }

  for (const [name, prop] of Object.entries(props)) {
    let p: Prop = collapseNullable({ ...prop })
    const kind = p['x-connection-kind'] as string | undefined
    if (kind) {
      const names = Object.entries(connections)
        .filter(([, c]) => c.kind === kind)
        .map(([n]) => n)
      // Pole opcjonalne w pydantic ma postać anyOf [string, null]; zamieniamy na listę wyboru.
      const { anyOf: _anyOf, ...rest } = p
      p = { ...rest, type: 'string', enum: names.length ? names : [''] }
      if (!names.length) p.description = `Brak połączeń typu ${kind.toUpperCase()}. Dodaj je w panelu Połączenia.`
    }
    if (p['x-flow-ref']) {
      p = { ...p, type: 'string', enum: flows.length ? flows : [''] }
      if (!flows.length) p.description = 'Brak zapisanych przepływów.'
    }
    if (p.format === 'textarea') uiSchema[name] = { 'ui:widget': 'textarea', 'ui:options': { rows: 5 } }
    if (p.format === 'password') uiSchema[name] = { 'ui:widget': 'password' }
    if (name === 'kind') uiSchema[name] = { 'ui:widget': 'hidden' }
    newProps[name] = p
  }
  // Pola „zaawansowane” (np. ponawianie) na końcu formularza.
  const advanced = Object.entries(props)
    .filter(([, p]) => p['x-advanced'])
    .map(([n]) => n)
  if (advanced.length) uiSchema['ui:order'] = ['*', ...advanced]
  // Zagnieżdżone modele ($defs): też upraszczamy pola opcjonalne.
  const defs = schema.$defs as Record<string, Prop> | undefined
  const newDefs = defs
    ? Object.fromEntries(
        Object.entries(defs).map(([k, d]) => {
          const dp = (d.properties ?? {}) as Record<string, Prop>
          return [k, { ...d, properties: Object.fromEntries(Object.entries(dp).map(([n, v]) => [n, collapseNullable(v)])) }]
        }),
      )
    : undefined
  return {
    schema: { ...schema, title, properties: newProps, ...(newDefs ? { $defs: newDefs } : {}) } as RJSFSchema,
    uiSchema,
  }
}

/** anyOf [X, null] (pole opcjonalne w pydantic) -> X, żeby RJSF nie pokazywał wyboru wariantu. */
function collapseNullable(p: Prop): Prop {
  const anyOf = p.anyOf as Prop[] | undefined
  if (!anyOf) return p
  const nonNull = anyOf.filter((a) => a.type !== 'null')
  if (nonNull.length !== 1) return p
  const { anyOf: _drop, ...rest } = p
  return { ...nonNull[0], ...rest }
}
