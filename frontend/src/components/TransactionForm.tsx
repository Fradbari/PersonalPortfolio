// frontend/src/components/TransactionForm.tsx
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { ApiError, api } from '@/lib/api'
import { cn } from '@/lib/utils'

interface Category {
  id: number
  name: string
}

interface Account {
  id: number
  name: string
  display_name: string | null
}

// Sottoinsieme di `_serialize()` (backend/app/routers/transactions.py): solo i
// campi che mostriamo per identificare la gemella nel 409 "duplicate".
interface TwinTransaction {
  date: string
  amount: number
  currency: string
  category_raw: string
  account: string
  comment: string | null
}

// Shape del `detail` per OGNI 409 di POST /transactions (contratto congelato a
// CP1, T7): sempre queste tre chiavi, `transaction` è null per le due reason
// che non hanno una gemella specifica da mostrare.
interface ConflictBody {
  message: string
  reason: 'duplicate' | 'future_date' | 'ordinal_exhausted'
  transaction: TwinTransaction | null
}

interface CreatePayload {
  date: string
  amount: number
  currency: string
  type: string
  category_id: number
  account: string
  comment: string | null
  tag: string | null
  allow_duplicate?: boolean
  confirm_future_date?: boolean
}

interface FormState {
  date: string
  amount: string
  currency: string
  type: string
  category_id: string
  account: string
  comment: string
  tag: string
}

function todayIsoDate(): string {
  // "oggi" nel fuso locale dell'utente, formato YYYY-MM-DD atteso da
  // <input type="date">: senza la correzione dell'offset, .toISOString() da
  // solo darebbe la data UTC, sbagliata di un giorno per chi sta a est di
  // Greenwich la sera tardi (o a ovest la mattina presto).
  const now = new Date()
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
  return local.toISOString().slice(0, 10)
}

function emptyForm(): FormState {
  return {
    date: todayIsoDate(),
    amount: '',
    currency: 'EUR',
    type: 'expense',
    category_id: '',
    account: '',
    comment: '',
    tag: '',
  }
}

// Candidati al focus dentro il pannello; il filtro vero (disabled, tabindex -1,
// nascosti) è in focusableIn(), perché i selettori CSS da soli non vedono
// `display: none` ereditato né `visibility`.
const FOCUSABLE_SELECTOR =
  'a[href], button, input:not([type="hidden"]), select, textarea, [tabindex]'

function focusableIn(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((el) => {
    // Le sentinelle del trap (vedi sotto) sono focusabili ma non sono "campi".
    if (el.hasAttribute('data-focus-sentinel')) return false
    if ((el as HTMLButtonElement).disabled) return false
    if (el.tabIndex < 0) return false
    // getClientRects() è vuoto per display:none (anche ereditato); visibility
    // nascosta lascia il box ma toglie il focus.
    if (el.getClientRects().length === 0) return false
    return getComputedStyle(el).visibility !== 'hidden'
  })
}

// Porta il focus sul primo/ultimo focusabile del pannello; senza focusabili lo
// tiene sul pannello stesso (tabIndex -1), che così non perde mai il focus.
function focusEdge(panel: HTMLElement, edge: 'first' | 'last') {
  const items = focusableIn(panel)
  const target = edge === 'first' ? items[0] : items[items.length - 1]
  ;(target ?? panel).focus()
}

export function TransactionForm() {
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState<FormState>(emptyForm)

  // Pannello del dialog (focus iniziale + trap) e pulsante d'apertura. Il pulsante
  // "Nuova transazione" viene SMONTATO mentre il dialog è aperto e rimontato come
  // nodo NUOVO alla chiusura: non si può salvare il nodo originale, il restore usa
  // `triggerRef`, che alla chiusura punta già al sostituto.
  const panelRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  // true dopo la prima apertura: distingue "appena chiuso" (restore) dal primo render.
  const wasOpenRef = useRef(false)

  const queryClient = useQueryClient()

  const {
    data: categories,
    isError: isCategoriesError,
    error: categoriesError,
  } = useQuery<Category[]>({
    queryKey: ['categories'],
    queryFn: () => api.get<Category[]>('/categories'),
  })
  const {
    data: accounts,
    isError: isAccountsError,
    error: accountsError,
  } = useQuery<Account[]>({
    queryKey: ['accounts'],
    queryFn: () => api.get<Account[]>('/accounts'),
  })

  const createMutation = useMutation({
    mutationFn: (payload: CreatePayload) => api.post('/transactions', payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['transactions'] })
      // Oggi nessuna mutation invalida ['insights']: senza, la dashboard
      // resterebbe ferma dopo un inserimento manuale (T10 brief).
      queryClient.invalidateQueries({ queryKey: ['insights'] })
      closeAndReset()
    },
  })

  function closeAndReset() {
    setOpen(false)
    setForm(emptyForm())
    createMutation.reset()
  }

  // Focus iniziale all'apertura e restore alla chiusura, in un effect SENZA cleanup:
  // a open=false gira dopo il commit, quindi il pulsante rimontato ha già `triggerRef`
  // valorizzato. Copre TUTTI i modi di chiudere (Escape, backdrop, Annulla, salvataggio
  // riuscito) senza ripeterlo in ognuno. Se il pulsante non c'è (componente smontato
  // o ref nullo) non si fa nulla.
  useEffect(() => {
    if (open) {
      wasOpenRef.current = true
      const panel = panelRef.current
      const initial = panel?.querySelector<HTMLElement>('#txn-date') ?? panel
      initial?.focus()
    } else if (wasOpenRef.current) {
      wasOpenRef.current = false
      triggerRef.current?.focus()
    }
  }, [open])

  // Escape e Tab a livello di `document`, registrati SOLO mentre il dialog è aperto.
  // Non sul backdrop: se il focus finisce su <body> (es. "Salva" che diventa disabled
  // durante isPending, o "Inserisci comunque" smontato dopo un 409) gli eventi
  // tastiera non passerebbero più dal backdrop e agirebbero sulla pagina dietro. Un
  // solo punto di gestione, quindi nessun Escape doppio.
  useEffect(() => {
    if (!open) return
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        // Durante la composizione IME Escape annulla la composizione, non è un
        // comando al dialog.
        if (e.isComposing) return
        // SOLO setOpen(false), come per il backdrop: vedi il commento sull'onClick.
        // Niente preventDefault: non deve interferire con la chiusura dei popup
        // nativi (datalist, picker della data).
        setOpen(false)
        return
      }
      if (e.key !== 'Tab' || e.ctrlKey || e.altKey || e.metaKey) return
      const panel = panelRef.current
      if (!panel) return
      const active = document.activeElement
      // Focus dentro il pannello: la navigazione (compresi i sotto-campi di <input
      // type="date">) resta al browser, e il wrap ai bordi lo fanno le sentinelle.
      if (active && active !== panel && panel.contains(active)) return
      // Focus su <body>, fuori dal pannello o sul pannello stesso: si rientra dal
      // lato giusto (Tab -> primo, Shift+Tab -> ultimo).
      e.preventDefault()
      focusEdge(panel, e.shiftKey ? 'last' : 'first')
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open])

  // Punto unico di aggiornamento campo (review T10, Important #1): un edit dopo un
  // 409 deve far sparire SUBITO banner e pulsante di conferma. Senza questo,
  // "Inserisci comunque"/"Confermi la data?" resterebbero visibili e rimanderebbero
  // ancora createMutation.variables — il payload di PRIMA della correzione, non
  // quello che lo schermo mostra ora. Un solo punto invece di ripeterlo negli 8
  // onChange sotto.
  function updateField<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((f) => ({ ...f, [key]: value }))
    if (createMutation.error) {
      createMutation.reset()
    }
  }

  function buildPayload(): CreatePayload {
    return {
      date: new Date(form.date).toISOString(),
      amount: Number(form.amount),
      currency: form.currency.trim().toUpperCase() || 'EUR',
      type: form.type,
      category_id: Number(form.category_id),
      account: form.account.trim(),
      comment: form.comment.trim() || null,
      tag: form.tag.trim() || null,
    }
  }

  function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (createMutation.isPending) return
    createMutation.mutate(buildPayload())
  }

  // Ripropongono l'ULTIMO payload effettivamente inviato (via createMutation.variables),
  // non i campi correnti del form — l'utente ha visto l'avviso su QUEI dati e ha
  // scelto di procedere, non su un'eventuale modifica successiva non ancora inviata.
  function resubmitAsDuplicate() {
    const previous = createMutation.variables
    if (!previous || createMutation.isPending) return
    createMutation.mutate({ ...previous, allow_duplicate: true })
  }

  function resubmitWithFutureDateConfirmed() {
    const previous = createMutation.variables
    if (!previous || createMutation.isPending) return
    createMutation.mutate({ ...previous, confirm_future_date: true })
  }

  // instanceof, non un cast cieco: se api.ts tornasse a un `throw new Error(...)`
  // nativo, questo controllo torna false e i pulsanti di conferma sotto spariscono
  // — la dipendenza da T8 (ApiError con .status/.body) è rumorosa, non silenziosa.
  const mutationError = createMutation.error
  const apiError = mutationError instanceof ApiError ? mutationError : null
  const conflict: ConflictBody | null =
    apiError && apiError.status === 409 ? (apiError.body as ConflictBody) : null

  const isFormValid =
    form.date !== '' &&
    Number(form.amount) > 0 &&
    form.category_id !== '' &&
    form.account.trim() !== ''

  // A 375 px il riquadro compare sotto la piega del pannello: lo si porta in vista
  // senza spostare il focus (il focus trap del dialog resta intatto).
  const conflictRef = useRef<HTMLDivElement>(null)
  const errorRef = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    if (conflict) conflictRef.current?.scrollIntoView({ block: 'nearest' })
  }, [conflict])
  useEffect(() => {
    if (!conflict && mutationError) errorRef.current?.scrollIntoView({ block: 'nearest' })
  }, [conflict, mutationError])

  if (!open) {
    return (
      <Button ref={triggerRef} size="sm" onClick={() => setOpen(true)}>
        Nuova transazione
      </Button>
    )
  }

  return (
    // Solo React state (`open`): nessun history.pushState / location.hash qui o
    // altrove nel componente — il back del browser non deve chiudere il dialog,
    // deve fare quello che avrebbe fatto comunque (criterio T10).
    <div
      // Layout: il backdrop centra il pannello con flex e gli dà un padding laterale
      // (p-4), così il pannello non tocca mai i bordi della viewport. Niente più
      // `fixed + translate` sul pannello: era posizionato rispetto alla viewport, senza
      // margine, e non c'era un contenitore che ne limitasse la larghezza.
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      // SOLO setOpen(false), MAI closeAndReset qui (review T10, Important #2): un
      // click sul backdrop può scattare anche da un drag di selezione testo iniziato
      // dentro un campo (es. Commento) e rilasciato fuori dal pannello — il click
      // sintetico punta all'antenato comune di mousedown/mouseup, cioè il backdrop
      // stesso, e lo stopPropagation sul pannello sotto non lo previene (non è un
      // bubbling dal pannello, il target è già il backdrop). Azzerare form/mutation
      // qui perderebbe input dell'utente senza conferma su un gesto incidentale;
      // riaprendo il form i dati sono ancora lì. Solo Annulla o un salvataggio
      // riuscito azzerano davvero (closeAndReset).
      // Stessa regola per Escape (listener su `document` nell'effect [open]): è un
      // gesto incidentale quanto il click sul backdrop (es. Escape per chiudere il
      // popup della datalist sul campo Conto) e deve conservare l'input, quindi solo
      // setOpen(false).
      onClick={() => setOpen(false)}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Nuova transazione"
        // tabIndex -1: un click su un'area non interattiva del pannello porta il
        // focus qui invece che su <body>, così Escape e Tab restano dentro il dialog.
        tabIndex={-1}
        // `relative` àncora le sentinelle sr-only (position:absolute) al pannello;
        // `overflow-hidden` le ritaglia comunque (sono 1px) e fa da rete contro lo scroll
        // orizzontale. Lo scroll verticale sta nel corpo del form, non qui, così il
        // footer Annulla/Salva resta sempre visibile.
        className="relative flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-lg border bg-card text-card-foreground shadow-lg outline-none"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Sentinelle del focus trap (inizio/fine pannello): Tab dall'ultimo campo
            atterra sulla finale -> primo campo; Shift+Tab dal primo atterra
            sull'iniziale -> ultimo campo. Al posto di un controllo "active === first/last"
            sulla keydown, che scatterebbe anche a metà dei sotto-campi di
            <input type="date"> (activeElement è l'input intero). Invisibili
            (sr-only, 1px) e nascoste agli screen reader; escluse da focusableIn(). */}
        <div
          tabIndex={0}
          aria-hidden="true"
          data-focus-sentinel=""
          className="sr-only"
          onFocus={() => panelRef.current && focusEdge(panelRef.current, 'last')}
        />
        <h3 className="shrink-0 px-6 pt-6 text-lg font-semibold">Nuova transazione</h3>
        {/* Il <form> è il contenitore flex-col del pannello (min-h-0 perché il corpo possa
            restringersi sotto la sua altezza naturale): corpo scrollabile + footer fuori
            dallo scroll, quindi Annulla/Salva sono sempre visibili. */}
        <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          {/* Griglia dei campi: 1 colonna sotto `sm`, 2 da `sm`. Ogni cella ha min-w-0 e
              ogni controllo w-full min-w-0: un <input> ha una larghezza intrinseca (~20ch)
              che come item di griglia/flex gli impedisce di restringersi (min-width:auto)
              e lo fa sporgere dal pannello. */}
          <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto overflow-x-hidden px-6 py-4 sm:grid-cols-2">
            {isCategoriesError ? (
              <p className="col-span-full text-sm text-destructive">
                {(categoriesError as Error).message}
              </p>
            ) : null}
            {isAccountsError ? (
              <p className="col-span-full text-sm text-destructive">
                {(accountsError as Error).message}
              </p>
            ) : null}
            <div className="min-w-0 sm:col-span-2">
              <Label htmlFor="txn-date">Data</Label>
              <Input
                id="txn-date"
                type="date"
                required
                className="w-full min-w-0"
                value={form.date}
                onChange={(e) => updateField('date', e.target.value)}
              />
            </div>

            <div className="min-w-0">
              <Label htmlFor="txn-amount">Importo</Label>
              <Input
                id="txn-amount"
                type="number"
                step="0.01"
                min="0.01"
                required
                className="w-full min-w-0"
                value={form.amount}
                onChange={(e) => updateField('amount', e.target.value)}
              />
            </div>
            <div className="min-w-0">
              <Label htmlFor="txn-currency">Valuta</Label>
              <Input
                id="txn-currency"
                className="w-full min-w-0"
                value={form.currency}
                onChange={(e) => updateField('currency', e.target.value)}
              />
            </div>

            <div className="min-w-0">
              <Label htmlFor="txn-type">Tipo</Label>
              <Select
                id="txn-type"
                className="w-full min-w-0"
                value={form.type}
                onChange={(e) => updateField('type', e.target.value)}
              >
                <option value="expense">Uscita</option>
                <option value="income">Entrata</option>
              </Select>
            </div>
            <div className="min-w-0">
              <Label htmlFor="txn-category">Categoria</Label>
              <Select
                id="txn-category"
                required
                className="w-full min-w-0"
                value={form.category_id}
                onChange={(e) => updateField('category_id', e.target.value)}
              >
                <option value="" disabled>
                  Seleziona...
                </option>
                {categories?.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </div>

            <div className="min-w-0 sm:col-span-2">
              <Label htmlFor="txn-account">Conto</Label>
              <Input
                id="txn-account"
                className="w-full min-w-0"
                list="txn-account-options"
                required
                value={form.account}
                onChange={(e) => updateField('account', e.target.value)}
              />
              {/* Suggerisce i conti esistenti ma non li impone: il backend registra
                  as-is anche un conto mai visto prima (ADR-0006), quindi un input
                  libero — non una <Select> chiusa alle sole opzioni note — è l'unica
                  scelta che non blocca il caso d'uso reale (conto nuovo di zecca). */}
              <datalist id="txn-account-options">
                {accounts?.map((a) => (
                  <option key={a.id} value={a.name} />
                ))}
              </datalist>
            </div>

            <div className="min-w-0 sm:col-span-2">
              <Label htmlFor="txn-comment">Commento</Label>
              <Input
                id="txn-comment"
                className="w-full min-w-0"
                value={form.comment}
                onChange={(e) => updateField('comment', e.target.value)}
              />
            </div>

            <div className="min-w-0 sm:col-span-2">
              <Label htmlFor="txn-tag">Tag</Label>
              <Input
                id="txn-tag"
                className="w-full min-w-0"
                value={form.tag}
                onChange={(e) => updateField('tag', e.target.value)}
              />
            </div>

            {conflict ? (
              <div
                ref={conflictRef}
                role="alert"
                className={cn(
                  'col-span-full min-w-0 break-words rounded border px-3 py-2 text-sm',
                  conflict.reason === 'ordinal_exhausted'
                    ? 'border-destructive bg-destructive/10 text-destructive'
                    : 'border-warning bg-warning/10 text-warning-foreground',
                )}
              >
                <p>{conflict.message}</p>
                {conflict.reason === 'duplicate' && conflict.transaction ? (
                  <p className="mt-1 text-xs opacity-90">
                    {conflict.transaction.date.slice(0, 10)} · {conflict.transaction.amount.toFixed(2)}{' '}
                    {conflict.transaction.currency} · {conflict.transaction.category_raw} ·{' '}
                    {conflict.transaction.account}
                    {conflict.transaction.comment ? ` · ${conflict.transaction.comment}` : ''}
                  </p>
                ) : null}
                {conflict.reason === 'duplicate' ? (
                  <Button
                    type="button"
                    size="sm"
                    className="mt-2"
                    disabled={createMutation.isPending}
                    onClick={resubmitAsDuplicate}
                  >
                    Inserisci comunque
                  </Button>
                ) : null}
                {conflict.reason === 'future_date' ? (
                  <Button
                    type="button"
                    size="sm"
                    className="mt-2"
                    disabled={createMutation.isPending}
                    onClick={resubmitWithFutureDateConfirmed}
                  >
                    Confermi la data?
                  </Button>
                ) : null}
              </div>
            ) : mutationError ? (
              <p
                ref={errorRef}
                role="alert"
                className="col-span-full break-words text-sm text-destructive"
              >
                {mutationError.message}
              </p>
            ) : null}
          </div>

          {/* Footer fuori dall'area scrollabile: sempre visibile in fondo al pannello. */}
          <div className="flex shrink-0 justify-end gap-2 border-t bg-card px-6 py-4">
            <Button type="button" variant="outline" onClick={closeAndReset}>
              Annulla
            </Button>
            <Button type="submit" disabled={!isFormValid || createMutation.isPending}>
              {createMutation.isPending ? 'Salvataggio...' : 'Salva'}
            </Button>
          </div>
        </form>
        <div
          tabIndex={0}
          aria-hidden="true"
          data-focus-sentinel=""
          className="sr-only"
          onFocus={() => panelRef.current && focusEdge(panelRef.current, 'first')}
        />
      </div>
    </div>
  )
}
