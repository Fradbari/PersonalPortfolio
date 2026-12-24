// frontend/src/pages/Settings.tsx
//
// Pagina /impostazioni (F9, ADR-0027). Unico punto di configurazione esposto
// all'utente (CLAUDE.md regola 6): tema, dashboard esterne, parametri ETL,
// backup, AI, data e ora, perimetro Finanza e stato dei secret. Una sola query alimenta valori e metadati
// (`applies_when`/`source`/`secrets_status`); il tema passa da `useTheme()`
// (gia' applica classe DOM + localStorage + PUT /settings da solo, T9), le
// altre chiavi whitelist si salvano con un'unica PUT /settings.
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { useTheme, type Theme } from '@/components/theme-provider'
import { api, ApiError } from '@/lib/api'

type SettingSource = 'db' | 'env' | 'default'

interface SettingsItem {
  key: string
  value: string | number | boolean | string[]
  source: SettingSource
  applies_when: string
}

interface SecretStatus {
  configured: boolean
}

interface SettingsResponse {
  settings: SettingsItem[]
  secrets_status: Record<string, SecretStatus>
}

interface EditableValues {
  metabase_url: string
  import_min_year: number
  backup_retention: number
  backup_on_startup: boolean
  ai_history_max_turns: number
  timezone: string
  ai_model: string
  finance_income_categories: string[]
  finance_expense_categories: string[]
}

// Risposta di GET /categories.
interface Category {
  id: number
  name: string
}

// Messaggi 422 fissi del server per le due chiavi Finanza (backend/app/services/settings.py).
const FINANCE_ERROR_MESSAGES = [
  'Una categoria non può stare in entrambe le liste Finanza.',
  'Elenco categorie non valido.',
]

// Risposta di GET /ai/models (ADR-0040 p.11 e p.13): sempre 200, lista vuota + messaggio
// fisso se il provider non e' configurato o non risponde. `new_candidates` = nomi (solo nomi)
// elencati da Google e non ancora verificati: la verifica parte solo da un clic dell'utente.
interface AiModelsResponse {
  models: string[]
  new_candidates: string[]
  message: string | null
}

// `removed` = esito definitivo su un modello che era in elenco; `kept` = nessuna risposta su un modello
// che era in elenco; `confirmed` = la sonda riesce su un modello che era gia' in elenco (T8f-ter).
type AiVerifyOutcome = 'admitted' | 'excluded' | 'retry' | 'removed' | 'kept' | 'confirmed'

// Risposta di POST /ai/models/verify (ADR-0040 p.13): solo nome ed esito per i modelli provati
// in questa chiamata, mai testo di errore del provider; `message` e' un testo fisso.
interface AiVerifyResponse {
  results: { model: string; outcome: AiVerifyOutcome }[]
  message: string | null
}

const AI_MODELS_UNAVAILABLE_MESSAGE = 'Elenco dei modelli non disponibile in questo momento.'
const AI_VERIFY_FAILED_MESSAGE = 'Verifica non riuscita: riprova tra poco.'

// Testo fisso per esito (T8f-bis): mai un codice d'errore, un testo d'eccezione o un nome tecnico.
const AI_VERIFY_OUTCOME_TEXTS: Record<AiVerifyOutcome, string> = {
  admitted: "aggiunto all'elenco",
  retry: 'Google non ha risposto (servizio sovraccarico): riprova più tardi',
  excluded: "non utilizzabile con questo piano o con l'app",
  removed: "non più utilizzabile, tolto dall'elenco",
  kept: 'nessuna risposta, mantenuto',
  confirmed: "confermato, resta nell'elenco",
}

function verifySummary(results: AiVerifyResponse['results']): string {
  const count = (outcome: AiVerifyOutcome) => results.filter((r) => r.outcome === outcome).length
  const parts = [`${count('admitted')} aggiunti`, `${count('retry')} da riprovare`]
  if (count('confirmed') > 0) parts.push(`${count('confirmed')} confermati`)
  if (count('kept') > 0) parts.push(`${count('kept')} mantenuti`)
  const excluded = count('excluded')
  if (excluded > 0) parts.push(`${excluded} esclusi`)
  const removed = count('removed')
  if (removed > 0) parts.push(`${removed} tolti dall'elenco`)
  return parts.join(', ')
}

// Il server risponde 422 con un messaggio fisso per campo: quelli del nome del modello (forma
// non valida, modello non selezionabile) iniziano cosi' (backend/app/services/settings.py),
// l'altro e' del fuso orario.
const AI_MODEL_ERROR_PREFIX = 'Nome del modello'

// Valore di `ai_model` che attiva la catena di modelli del server (ADR-0040 p.12).
const AI_MODEL_AUTO = 'auto'

function aiModelLabel(name: string): string {
  return name === AI_MODEL_AUTO ? 'Automatico' : name
}

const THEME_OPTIONS: { value: Theme; label: string }[] = [
  { value: 'light', label: 'Chiaro' },
  { value: 'dark', label: 'Scuro' },
  { value: 'system', label: 'Sistema' },
]

const SECRET_FIELDS: { key: string; envVar: string; label: string }[] = [
  { key: 'ai_api_key', envVar: 'AI_API_KEY', label: 'Chiave provider AI' },
  { key: 'google_oauth_token_path', envVar: 'GOOGLE_OAUTH_TOKEN_PATH', label: 'Token OAuth Google Drive' },
  { key: 'gdrive_backup_folder_id', envVar: 'GDRIVE_BACKUP_FOLDER_ID', label: 'Cartella backup Google Drive' },
]

function sourceLabel(source: SettingSource): string {
  switch (source) {
    case 'db':
      return 'salvato'
    case 'env':
      return "variabile d'ambiente"
    default:
      return 'valore predefinito'
  }
}

function findSetting(data: SettingsResponse | undefined, key: string): SettingsItem | undefined {
  return data?.settings.find((item) => item.key === key)
}

function SettingMeta({ item }: { item: SettingsItem | undefined }) {
  if (!item) return null
  return (
    <p className="mt-1 text-xs text-muted-foreground">
      Si applica: {item.applies_when} · Fonte: {sourceLabel(item.source)}
    </p>
  )
}

function toStringList(value: SettingsItem['value'] | undefined): string[] {
  return Array.isArray(value) ? value : []
}

interface CategoryChecklistProps {
  legend: string
  known: string[]
  saved: string[]
  selected: string[]
  otherSelected: string[]
  errorId: string | undefined
  onChange: (next: string[]) => void
}

// Una checkbox per categoria. I nomi configurati ma assenti dall'elenco restano visibili
// ("non trovata") finche' non si salva la deselezione, cosi' il controllo non sparisce
// sotto il focus della tastiera.
function CategoryChecklist({
  legend,
  known,
  saved,
  selected,
  otherSelected,
  errorId,
  onChange,
}: CategoryChecklistProps) {
  const missing = [...new Set([...saved, ...selected])].filter((name) => !known.includes(name))
  const names = [...known, ...missing]

  return (
    <fieldset aria-describedby={errorId} className="min-w-0 rounded border p-3">
      <legend className="px-1 text-sm font-medium">{legend}</legend>
      {names.length === 0 ? (
        <p className="text-xs text-muted-foreground">Nessuna categoria disponibile.</p>
      ) : (
        <div className="max-h-64 space-y-2 overflow-y-auto p-1">
          {names.map((name) => {
            const checked = selected.includes(name)
            const disabled = !checked && otherSelected.includes(name)
            return (
              <label
                key={name}
                className={`flex items-start gap-2 text-sm ${disabled ? 'text-muted-foreground' : ''}`}
              >
                <input
                  type="checkbox"
                  className="mt-1 shrink-0"
                  checked={checked}
                  disabled={disabled}
                  onChange={(e) =>
                    onChange(
                      e.target.checked ? [...selected, name] : selected.filter((item) => item !== name),
                    )
                  }
                />
                <span className="min-w-0 break-words">
                  {name}
                  {known.includes(name) ? '' : ' (non trovata)'}
                </span>
              </label>
            )
          })}
        </div>
      )}
    </fieldset>
  )
}

function aiModelSourceLabel(source: SettingSource): string {
  return source === 'db' ? 'scelto qui' : "da variabile d'ambiente o predefinito"
}

function parseNumberInput(raw: string): number {
  const next = Number(raw)
  return Number.isNaN(next) ? 0 : next
}

// `backup_retention` e `import_min_year` non ammettono 0/vuoto: 0 in
// `apply_local_retention` (backend/app/backup.py) cancella TUTTO lo storico
// backup locale (`timestamps[0:]`), non "nessuna retention" — nessun default
// silenzioso, il submit va bloccato con un messaggio visibile (Finding 2).
const POSITIVE_INT_FIELDS: { key: keyof EditableValues; label: string }[] = [
  { key: 'backup_retention', label: 'Numero di backup da conservare' },
  { key: 'import_min_year', label: 'Anno minimo import storico' },
]

function validatePositiveInts(values: EditableValues): string | null {
  for (const { key, label } of POSITIVE_INT_FIELDS) {
    const value = values[key] as number
    if (!Number.isFinite(value) || value < 1) {
      return `"${label}" deve essere un numero intero maggiore o uguale a 1.`
    }
  }
  // D11: `ai_history_max_turns` ammette 0 ("nessuna memoria"), non negativi.
  const turns = values.ai_history_max_turns
  if (!Number.isInteger(turns) || turns < 0) {
    return '"Turni massimi di cronologia" deve essere un numero intero maggiore o uguale a 0.'
  }
  return null
}

export function Settings() {
  const queryClient = useQueryClient()
  const { theme, setTheme } = useTheme()
  const hydrated = useRef(false)
  const [validationError, setValidationError] = useState<string | null>(null)

  const { data, isLoading, error } = useQuery<SettingsResponse>({
    queryKey: ['settings'],
    queryFn: () => api.get<SettingsResponse>('/settings'),
  })

  const [values, setValues] = useState<EditableValues>({
    metabase_url: '',
    import_min_year: new Date().getFullYear(),
    backup_retention: 30,
    backup_on_startup: false,
    ai_history_max_turns: 6,
    timezone: '',
    ai_model: '',
    finance_income_categories: [],
    finance_expense_categories: [],
  })

  const categoriesQuery = useQuery<Category[]>({
    queryKey: ['categories'],
    queryFn: () => api.get<Category[]>('/categories'),
  })

  // Elenco dei modelli del provider: query dedicata, mai bloccante e mai in rosso
  // (se fallisce o e' vuota si ripiega sul campo di testo libero). Nessun
  // ritentativo e nessun refetch al focus: ogni richiesta interroga il provider.
  const modelsQuery = useQuery<AiModelsResponse>({
    queryKey: ['ai-models'],
    queryFn: () => api.get<AiModelsResponse>('/ai/models'),
    retry: false,
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
  })

  // Idrata il form una sola volta al primo caricamento riuscito: un refetch
  // successivo (es. refetchOnWindowFocus, o l'invalidate dopo il salvataggio)
  // non deve sovrascrivere modifiche non ancora salvate dall'utente.
  useEffect(() => {
    if (!data || hydrated.current) return
    setValues({
      metabase_url: String(findSetting(data, 'metabase_url')?.value ?? ''),
      import_min_year: Number(findSetting(data, 'import_min_year')?.value ?? 0),
      backup_retention: Number(findSetting(data, 'backup_retention')?.value ?? 0),
      backup_on_startup: Boolean(findSetting(data, 'backup_on_startup')?.value ?? false),
      ai_history_max_turns: Number(findSetting(data, 'ai_history_max_turns')?.value ?? 0),
      timezone: String(findSetting(data, 'timezone')?.value ?? ''),
      ai_model: String(findSetting(data, 'ai_model')?.value ?? ''),
      finance_income_categories: toStringList(findSetting(data, 'finance_income_categories')?.value),
      finance_expense_categories: toStringList(findSetting(data, 'finance_expense_categories')?.value),
    })
    hydrated.current = true
  }, [data])

  const saveMutation = useMutation({
    mutationFn: (payload: Omit<EditableValues, 'ai_model'> & { ai_model?: string }) =>
      api.put('/settings', payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['settings'] }),
  })

  // Verifica dei modelli nuovi (ADR-0040 p.13): parte solo dal clic, mai da un GET. Puo' durare
  // un paio di minuti (il server ha un limite globale di 120 s): nessun timeout lato client, il
  // pulsante resta disabilitato e lo stato di attesa e' visibile. A fine verifica (anche in errore)
  // l'elenco dei modelli si rilegge: i modelli ammessi entrano nel menu, gli esclusi escono dai nuovi.
  const verifyMutation = useMutation({
    mutationFn: () => api.post<AiVerifyResponse>('/ai/models/verify'),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['ai-models'] }),
  })

  if (isLoading) return <p>Caricamento...</p>
  if (error) return <p className="text-destructive">Errore: {(error as Error).message}</p>

  // Un 422 da PUT /settings riguarda `timezone`, `ai_model` o le categorie Finanza (il
  // server rifiuta un valore non valido con un messaggio fisso per campo): compare
  // accanto al campo, non una seconda volta nel paragrafo generico sotto il pulsante.
  const unprocessableMessage =
    saveMutation.error instanceof ApiError && saveMutation.error.status === 422
      ? saveMutation.error.message
      : null
  const aiModelError =
    unprocessableMessage && unprocessableMessage.startsWith(AI_MODEL_ERROR_PREFIX)
      ? unprocessableMessage
      : null
  const financeError =
    unprocessableMessage && FINANCE_ERROR_MESSAGES.includes(unprocessableMessage)
      ? unprocessableMessage
      : null
  const timezoneError =
    unprocessableMessage && !aiModelError && !financeError ? unprocessableMessage : null

  const categoryNames = categoriesQuery.data?.map((category) => category.name)
  const financeErrorId = financeError ? 'finance-error' : undefined

  const modelItem = findSetting(data, 'ai_model')
  const currentModel = String(modelItem?.value ?? '')
  const availableModels = modelsQuery.data?.models ?? []
  const newCandidates = modelsQuery.data?.new_candidates ?? []
  // Il blocco di verifica resta visibile anche quando l'elenco dei nuovi si svuota subito dopo la
  // verifica, finche' l'utente vede gli esiti (o l'attesa, o l'errore).
  // T8f-ter: la verifica prova tutti i modelli elencati (anche ammessi, di base ed esclusi: e' l'unico
  // modo di riprovare un escluso), quindi il pulsante c'e' sempre che l'elenco di Google sia disponibile.
  const canVerify = modelsQuery.data !== undefined && modelsQuery.data.message === null
  const showVerify =
    canVerify || verifyMutation.isPending || verifyMutation.isError || verifyMutation.isSuccess
  // Dopo "Automatico" l'elenco filtrato dal server (solo modelli gratuiti provati). Il valore
  // effettivo sta sempre nel menu come voce "in uso", anche se non e' in elenco (es. salvato
  // prima del filtro o preso dal .env): resta in uso finche' l'utente non cambia. `auto` e'
  // gia' la prima voce, non si ripete.
  const modelOptions =
    currentModel !== '' && currentModel !== AI_MODEL_AUTO && !availableModels.includes(currentModel)
      ? [currentModel, ...availableModels]
      : availableModels
  const modelsMessage = modelsQuery.isError
    ? AI_MODELS_UNAVAILABLE_MESSAGE
    : (modelsQuery.data?.message ?? null)

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    const validationMessage = validatePositiveInts(values)
    if (validationMessage) {
      setValidationError(validationMessage)
      return
    }
    setValidationError(null)
    // `ai_model` parte nel PUT solo se l'utente l'ha cambiato davvero: diverso dal
    // valore effettivo del server e non vuoto. Un campo vuoto (AI non configurata, o
    // campo cancellato) significa "invariato", mai un errore; inviare sempre il
    // valore farebbe fallire l'intera PUT sulla validazione e trasformerebbe in
    // `db` una scelta che l'utente non ha fatto (l'`AI_MODEL` del .env non varrebbe piu').
    const trimmedModel = values.ai_model.trim()
    const serverModel = String(findSetting(data, 'ai_model')?.value ?? '')
    saveMutation.mutate({
      metabase_url: values.metabase_url,
      import_min_year: values.import_min_year,
      backup_retention: values.backup_retention,
      backup_on_startup: values.backup_on_startup,
      ai_history_max_turns: values.ai_history_max_turns,
      timezone: values.timezone.trim(),
      finance_income_categories: values.finance_income_categories,
      finance_expense_categories: values.finance_expense_categories,
      ...(trimmedModel !== '' && trimmedModel !== serverModel ? { ai_model: trimmedModel } : {}),
    })
  }

  return (
    <div className="space-y-6">
      <h2 className="text-lg font-semibold">Impostazioni</h2>

      <section className="rounded-lg border bg-card p-4">
        <h3 className="mb-3 font-semibold">Aspetto</h3>
        <div className="flex gap-2">
          {THEME_OPTIONS.map((option) => (
            <Button
              key={option.value}
              size="sm"
              variant={theme === option.value ? 'default' : 'outline'}
              onClick={() => setTheme(option.value)}
            >
              {option.label}
            </Button>
          ))}
        </div>
        <SettingMeta item={findSetting(data, 'theme')} />
      </section>

      <form onSubmit={handleSubmit} className="space-y-6">
        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">Dashboard esterne</h3>
          <label className="block text-sm">
            URL Metabase
            <input
              value={values.metabase_url}
              onChange={(e) => setValues((v) => ({ ...v, metabase_url: e.target.value }))}
              className="mt-1 block w-full rounded border px-2 py-1 text-xs"
            />
          </label>
          <SettingMeta item={findSetting(data, 'metabase_url')} />
        </section>

        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">Parametri ETL</h3>
          <label className="block text-sm">
            Anno minimo import storico
            <input
              type="number"
              min={1}
              value={values.import_min_year}
              onChange={(e) =>
                setValues((v) => ({ ...v, import_min_year: parseNumberInput(e.target.value) }))
              }
              className="mt-1 block w-32 rounded border px-2 py-1 text-xs"
            />
          </label>
          <p className="mt-1 text-xs text-muted-foreground">
            Si importano i fogli con nome uguale o successivo a quest'anno.
          </p>
          <SettingMeta item={findSetting(data, 'import_min_year')} />
        </section>

        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">Backup</h3>
          <label className="block text-sm">
            Numero di backup da conservare
            <input
              type="number"
              min={1}
              value={values.backup_retention}
              onChange={(e) =>
                setValues((v) => ({ ...v, backup_retention: parseNumberInput(e.target.value) }))
              }
              className="mt-1 block w-32 rounded border px-2 py-1 text-xs"
            />
          </label>
          <SettingMeta item={findSetting(data, 'backup_retention')} />

          <label className="mt-4 flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={values.backup_on_startup}
              onChange={(e) => setValues((v) => ({ ...v, backup_on_startup: e.target.checked }))}
            />
            Backup automatico all'avvio
          </label>
          <SettingMeta item={findSetting(data, 'backup_on_startup')} />
        </section>

        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">AI</h3>
          <label className="block text-sm">
            Turni massimi di cronologia
            <input
              type="number"
              min={0}
              step={1}
              value={values.ai_history_max_turns}
              onChange={(e) =>
                setValues((v) => ({ ...v, ai_history_max_turns: parseNumberInput(e.target.value) }))
              }
              className="mt-1 block w-32 rounded border px-2 py-1 text-xs"
            />
          </label>
          <p className="mt-1 text-xs text-muted-foreground">0 = nessuna memoria</p>
          <SettingMeta item={findSetting(data, 'ai_history_max_turns')} />

          <label className="mt-4 block text-sm">
            Modello
            <select
              id="ai_model"
              value={values.ai_model}
              onChange={(e) => setValues((v) => ({ ...v, ai_model: e.target.value }))}
              aria-invalid={aiModelError ? true : undefined}
              aria-describedby={aiModelError ? 'ai-model-error' : undefined}
              className="mt-1 block w-64 rounded border px-2 py-1 text-xs"
            >
              {values.ai_model === '' ? (
                <option value="" disabled>
                  Non impostato
                </option>
              ) : null}
              <option value={AI_MODEL_AUTO}>Automatico</option>
              {modelOptions.map((name) => (
                <option key={name} value={name}>
                  {name}
                  {name === currentModel ? ' (in uso)' : ''}
                </option>
              ))}
              {/* Candidati non ancora ammessi (T8f-bis): visibili ma disabilitati, quindi non
                  selezionabili ne' inviabili; entrano tra le opzioni attive solo con la sonda superata. */}
              {newCandidates
                .filter((name) => !modelOptions.includes(name))
                .map((name) => (
                  <option key={`candidate-${name}`} value={name} disabled>
                    {name} (da verificare)
                  </option>
                ))}
            </select>
          </label>
          <p className="mt-1 text-xs text-muted-foreground">
            Automatico prova i modelli gratuiti in ordine se uno è sovraccarico.
          </p>
          {modelsMessage ? <p className="mt-1 text-xs text-muted-foreground">{modelsMessage}</p> : null}
          {showVerify ? (
            <div className="mt-2 space-y-1 text-xs">
              {newCandidates.length > 0 ? (
                <p className="text-muted-foreground">Nuovi modelli Google: {newCandidates.join(', ')}</p>
              ) : null}
              {canVerify ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={verifyMutation.isPending}
                  onClick={() => verifyMutation.mutate()}
                >
                  Verifica modelli
                </Button>
              ) : null}
              {verifyMutation.isPending ? (
                <p role="status" className="text-muted-foreground">
                  Verifica in corso: può richiedere un paio di minuti, non chiudere la pagina.
                </p>
              ) : null}
              {verifyMutation.isError ? (
                <p role="alert" className="text-destructive">
                  {AI_VERIFY_FAILED_MESSAGE}
                </p>
              ) : null}
              {verifyMutation.data ? (
                <div role="status" className="text-muted-foreground">
                  {verifyMutation.data.results.length > 0 ? (
                    <>
                      <p>{verifySummary(verifyMutation.data.results)}</p>
                      <ul>
                        {verifyMutation.data.results.map((r) => (
                          <li key={r.model}>
                            {r.model}: {AI_VERIFY_OUTCOME_TEXTS[r.outcome] ?? AI_VERIFY_OUTCOME_TEXTS.retry}
                          </li>
                        ))}
                      </ul>
                    </>
                  ) : null}
                  {verifyMutation.data.message ? <p>{verifyMutation.data.message}</p> : null}
                </div>
              ) : null}
            </div>
          ) : null}
          {aiModelError ? (
            <p id="ai-model-error" role="alert" className="mt-1 text-xs text-destructive">
              {aiModelError}
            </p>
          ) : null}
          {modelItem ? (
            <p className="mt-1 text-xs text-muted-foreground">
              Modello in uso: {aiModelLabel(currentModel)} ({aiModelSourceLabel(modelItem.source)}) · Si
              applica: {modelItem.applies_when}
            </p>
          ) : null}
        </section>

        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">Data e ora</h3>
          <label className="block text-sm">
            Fuso orario
            <input
              type="text"
              id="timezone"
              autoComplete="off"
              spellCheck={false}
              value={values.timezone}
              onChange={(e) => setValues((v) => ({ ...v, timezone: e.target.value }))}
              aria-invalid={timezoneError ? true : undefined}
              aria-describedby={timezoneError ? 'timezone-error' : undefined}
              className="mt-1 block w-64 rounded border px-2 py-1 text-xs"
            />
          </label>
          <p className="mt-1 text-xs text-muted-foreground">
            Nome IANA, per esempio Europe/Rome. Vale dalla domanda successiva e per la finestra della dashboard.
          </p>
          {timezoneError ? (
            <p id="timezone-error" role="alert" className="mt-1 text-xs text-destructive">
              {timezoneError}
            </p>
          ) : null}
          <SettingMeta item={findSetting(data, 'timezone')} />
        </section>

        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">Finanza</h3>
          <p className="mb-3 text-xs text-muted-foreground">
            Contributo al risparmio = somma dei versamenti Finance − (in valore assoluto) + somma delle
            entrate Finance +. Una categoria può stare in una sola lista.
          </p>
          {categoryNames ? (
            <div className="grid gap-4 sm:grid-cols-2">
              <CategoryChecklist
                legend="Finance + (entrate finanziarie)"
                known={categoryNames}
                saved={toStringList(findSetting(data, 'finance_income_categories')?.value)}
                selected={values.finance_income_categories}
                otherSelected={values.finance_expense_categories}
                errorId={financeErrorId}
                onChange={(next) => setValues((v) => ({ ...v, finance_income_categories: next }))}
              />
              <CategoryChecklist
                legend="Finance − (versamenti, es. PAC)"
                known={categoryNames}
                saved={toStringList(findSetting(data, 'finance_expense_categories')?.value)}
                selected={values.finance_expense_categories}
                otherSelected={values.finance_income_categories}
                errorId={financeErrorId}
                onChange={(next) => setValues((v) => ({ ...v, finance_expense_categories: next }))}
              />
            </div>
          ) : categoriesQuery.isError ? (
            <p role="alert" className="text-xs text-destructive">
              Elenco delle categorie non disponibile in questo momento.
            </p>
          ) : (
            <p role="status" className="text-xs text-muted-foreground">
              Caricamento categorie...
            </p>
          )}
          {financeError ? (
            <p id="finance-error" role="alert" className="mt-2 text-xs text-destructive">
              {financeError}
            </p>
          ) : null}
          <SettingMeta item={findSetting(data, 'finance_income_categories')} />
        </section>

        <div>
          <Button type="submit" disabled={saveMutation.isPending}>
            Salva impostazioni
          </Button>
          {saveMutation.isSuccess && !saveMutation.isPending ? (
            <span className="ml-3 text-sm text-success">Impostazioni salvate.</span>
          ) : null}
          {validationError ? <p className="mt-2 text-destructive">{validationError}</p> : null}
          {saveMutation.error && !timezoneError && !financeError ? (
            <p className="mt-2 text-destructive">{(saveMutation.error as Error).message}</p>
          ) : null}
        </div>
      </form>

      <section className="rounded-lg border bg-card p-4">
        <h3 className="mb-3 font-semibold">Secret</h3>
        <div className="space-y-3">
          {SECRET_FIELDS.map((field) => {
            const configured = data?.secrets_status[field.key]?.configured ?? false
            return (
              <div key={field.key} className="flex items-center justify-between gap-4">
                <div>
                  <p className="text-sm">{field.label}</p>
                  <p className="text-xs text-muted-foreground">
                    Imposta <code className="rounded bg-muted px-1 py-0.5">{field.envVar}</code> nel
                    file <code className="rounded bg-muted px-1 py-0.5">.env</code>
                  </p>
                </div>
                <span
                  className={
                    configured
                      ? 'shrink-0 rounded px-2 py-1 text-xs text-success bg-success/10'
                      : 'shrink-0 rounded px-2 py-1 text-xs text-muted-foreground bg-muted'
                  }
                >
                  {configured ? 'Configurato' : 'Non configurato'}
                </span>
              </div>
            )
          })}
        </div>
      </section>
    </div>
  )
}
