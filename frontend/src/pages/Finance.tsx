// frontend/src/pages/Finance.tsx
//
// Pagina `/finanza`: avvisi, contributo al risparmio (formula D2), PAC, obiettivi, scenario e
// consigli AI. Tutti i calcoli arrivano dal backend (`/finance/*`): qui solo presentazione. Le
// categorie del perimetro si scelgono in `/impostazioni`, mai in questa pagina. I consigli AI sono
// una mutazione al click: mai una query, mai automatici, mai salvati.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { DashboardPanel } from '@/components/dashboard/DashboardPanel'
import { EmptyState } from '@/components/dashboard/EmptyState'
import { PacSection, type PacSimulation, type PacStats } from '@/components/finance/PacSection'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { api, ApiError } from '@/lib/api'
import { chartAxis, chartColors, chartGrid, chartTooltip } from '@/lib/chart-config'
import { formatCurrency, formatCurrencyAxis, formatCurrencyTooltip, formatPercent, formatYearMonth } from '@/lib/format'

// Stessa frase di `ADVICE_DISCLAIMER` in backend/app/services/finance.py.
const ADVICE_DISCLAIMER = 'Indicazioni generali basate sui tuoi dati, non è consulenza finanziaria.'

interface MonthContribution {
  month: string
  versamenti: number
  entrate_finance: number
  contributo: number
}

interface FinanceSummary {
  configured: boolean
  income_categories: string[]
  expense_categories: string[]
  pending_count: number
  inconsistent_count: number
  inconsistent: { category: string; type: 'expense' | 'income'; count: number }[]
  current_month: MonthContribution
  monthly: MonthContribution[]
  avg_contributo_3: number
  avg_contributo_12: number
  savings_rate: number
  stats: PacStats
}

interface Goal {
  id: number
  title: string
  target_amount: number
  start_date: string
  due_date: string | null
  progress: number
  remaining: number
  pct: number
  eta_month: string | null
  status: 'reached' | 'projected' | 'unreachable' | 'insufficient_data'
  on_track: boolean | null
}

interface GoalBody {
  title: string
  target_amount: number
  start_date: string | null
  due_date: string | null
}

const WARNING_CLASS = 'break-words rounded border border-warning bg-warning/15 p-3 text-sm text-foreground'
const LINK_CLASS = 'underline underline-offset-2'

/** `"2026-03-05"` -> `"05/03/2026"`, senza passare da `Date` (niente slittamenti di fuso). */
function formatDate(value: string): string {
  return value.split('-').reverse().join('/')
}

export function Finance() {
  const summary = useQuery<FinanceSummary>({
    queryKey: ['finance', 'summary'],
    queryFn: () => api.get<FinanceSummary>('/finance/summary'),
  })
  // Ultima simulazione PAC eseguita: sta qui perché servirà anche ai consigli.
  const [simulation, setSimulation] = useState<PacSimulation | null>(null)

  return (
    <div className="min-w-0 space-y-6">
      <h2 className="text-lg font-semibold">Finanza</h2>
      <p className="break-words rounded border bg-muted p-3 text-sm text-foreground">{ADVICE_DISCLAIMER}</p>

      {summary.isLoading ? (
        <p>Caricamento...</p>
      ) : summary.error ? (
        <p role="alert" className="text-destructive">
          Errore: {(summary.error as Error).message}
        </p>
      ) : summary.data ? (
        <>
          <Warnings summary={summary.data} />
          {summary.data.configured ? <ContributionSection summary={summary.data} /> : null}
        </>
      ) : null}

      <PacSection stats={summary.data?.stats} simulation={simulation} onSimulation={setSimulation} />
      <GoalsSection />
      {summary.data ? <ScenarioSection summary={summary.data} /> : null}
      <AdviceSection simulation={simulation} />
    </div>
  )
}

function Warnings({ summary }: { summary: FinanceSummary }) {
  // `GET /transactions` filtra per `category_id`, il riepilogo riporta il nome: serve la mappa.
  const categories = useQuery<{ id: number; name: string }[]>({
    queryKey: ['categories'],
    queryFn: () => api.get<{ id: number; name: string }[]>('/categories'),
    enabled: summary.inconsistent_count > 0,
  })

  const transactionsLink = (category: string, type: string) => {
    const params = new URLSearchParams()
    const id = categories.data?.find((c) => c.name === category)?.id
    if (id !== undefined) params.set('category_id', String(id))
    params.set('type', type)
    return `/transazioni?${params.toString()}`
  }

  return (
    <>
      {!summary.configured ? (
        <p className={WARNING_CLASS}>
          Nessuna categoria Finanza configurata: scegli le categorie in{' '}
          <Link to="/impostazioni" className={LINK_CLASS}>
            Impostazioni
          </Link>
          .
        </p>
      ) : null}
      {summary.pending_count > 0 ? (
        <p className={WARNING_CLASS}>
          Movimenti con categoria in sospeso, non conteggiati: {summary.pending_count}.{' '}
          <Link to="/categorie-pending" className={LINK_CLASS}>
            Risolvi le categorie in sospeso
          </Link>
        </p>
      ) : null}
      {summary.inconsistent_count > 0 ? (
        <div className={WARNING_CLASS}>
          <p>
            {summary.inconsistent_count === 1
              ? '1 movimento Finance con tipo incoerente non conteggiato'
              : `${summary.inconsistent_count} movimenti Finance con tipo incoerente non conteggiati`}
          </p>
          <ul className="mt-1 list-disc pl-5">
            {summary.inconsistent.map((item) => (
              <li key={`${item.category}-${item.type}`}>
                <Link to={transactionsLink(item.category, item.type)} className={LINK_CLASS}>
                  {item.category} ({item.type === 'income' ? 'entrate' : 'uscite'}): {item.count}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </>
  )
}

function ContributionSection({ summary }: { summary: FinanceSummary }) {
  const { current_month: current, monthly } = summary
  const month = formatYearMonth(current.month)
  const cards = [
    { label: `Versamenti Finance − · ${month}`, value: formatCurrency(current.versamenti) },
    { label: `Entrate Finance + · ${month}`, value: formatCurrency(current.entrate_finance) },
    { label: `Contributo · ${month}`, value: formatCurrency(current.contributo) },
    { label: 'Contributo medio · 3 mesi chiusi', value: formatCurrency(summary.avg_contributo_3) },
    { label: 'Contributo medio · 12 mesi chiusi', value: formatCurrency(summary.avg_contributo_12) },
    { label: 'Tasso di risparmio · 12 mesi chiusi', value: formatPercent(summary.savings_rate) },
  ]
  const hasData = monthly.some((m) => m.versamenti !== 0 || m.entrate_finance !== 0)

  return (
    <section aria-labelledby="contributo-title" className="space-y-4">
      <h3 id="contributo-title" className="font-semibold">
        Contributo al risparmio
      </h3>
      <p className="break-words text-sm text-muted-foreground">
        Contributo del mese = somma dei versamenti Finance − (in valore assoluto) + somma delle entrate Finance +.
      </p>
      <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {cards.map((card) => (
          <div key={card.label} className="min-w-0 rounded-lg border bg-card p-4">
            <dt className="break-words text-xs text-muted-foreground">{card.label}</dt>
            <dd className="mt-1 break-words text-xl font-semibold">{card.value}</dd>
          </div>
        ))}
      </dl>
      <DashboardPanel title="Contributo mensile" subtitle="Versamenti, entrate e contributo · ultimi 12 mesi chiusi">
        {!hasData ? (
          <EmptyState />
        ) : (
          <div
            role="img"
            aria-label={`Contributo mensile. ${monthly
              .map(
                (m) =>
                  `${formatYearMonth(m.month)}: versamenti ${formatCurrency(m.versamenti)}, entrate ${formatCurrency(m.entrate_finance)}, contributo ${formatCurrency(m.contributo)}`,
              )
              .join('; ')}`}
          >
            <ResponsiveContainer width="100%" height={250}>
              <ComposedChart data={monthly}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartGrid} />
                <XAxis dataKey="month" stroke={chartAxis} tick={{ fill: chartAxis }} />
                <YAxis stroke={chartAxis} tick={{ fill: chartAxis }} width={70} tickFormatter={formatCurrencyAxis} />
                <Tooltip contentStyle={chartTooltip} formatter={formatCurrencyTooltip} />
                <Legend />
                <Bar dataKey="versamenti" name="Versamenti Finance −" stackId="contributo" fill={chartColors[0]} />
                <Bar dataKey="entrate_finance" name="Entrate Finance +" stackId="contributo" fill={chartColors[1]} />
                <Line type="monotone" dataKey="contributo" name="Contributo" stroke={chartColors[3]} strokeWidth={2} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        )}
      </DashboardPanel>
    </section>
  )
}

type DialogState = { kind: 'create' } | { kind: 'edit'; goal: Goal } | { kind: 'delete'; goal: Goal }

function GoalsSection() {
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<DialogState | null>(null)
  // Dialog aperti senza `AlertDialogTrigger`: il focus di ritorno va gestito a mano.
  const openerRef = useRef<HTMLElement | null>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)

  const goals = useQuery<Goal[]>({
    queryKey: ['finance', 'goals'],
    queryFn: () => api.get<Goal[]>('/finance/goals'),
  })

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['finance', 'summary'] })
    queryClient.invalidateQueries({ queryKey: ['finance', 'goals'] })
    queryClient.invalidateQueries({ queryKey: ['finance', 'scenario'] })
  }

  const saveMutation = useMutation({
    mutationFn: ({ id, body }: { id: number | null; body: GoalBody }) =>
      id === null ? api.post<Goal>('/finance/goals', body) : api.patch<Goal>(`/finance/goals/${id}`, body),
    onSuccess: () => {
      invalidate()
      setDialog(null)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => api.delete<void>(`/finance/goals/${id}`),
    onSuccess: () => {
      // La card sparisce con il refetch: il focus torna al titolo della sezione.
      openerRef.current = null
      invalidate()
      setDialog(null)
    },
  })

  const busy = saveMutation.isPending || deleteMutation.isPending

  const open = (next: DialogState, opener: HTMLElement) => {
    openerRef.current = opener
    saveMutation.reset()
    deleteMutation.reset()
    setDialog(next)
  }

  const restoreFocus = (event: Event) => {
    event.preventDefault()
    const opener = openerRef.current
    ;(opener?.isConnected ? opener : headingRef.current)?.focus()
  }

  return (
    <section aria-labelledby="obiettivi-title" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="obiettivi-title" ref={headingRef} tabIndex={-1} className="font-semibold">
          Obiettivi (strumento del PAC)
        </h3>
        <Button size="sm" onClick={(e) => open({ kind: 'create' }, e.currentTarget)}>
          Nuovo obiettivo
        </Button>
      </div>

      {goals.isLoading ? (
        <p>Caricamento...</p>
      ) : goals.error ? (
        <p role="alert" className="text-destructive">
          Errore: {(goals.error as Error).message}
        </p>
      ) : goals.data && goals.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nessun obiettivo.</p>
      ) : (
        <ul className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {goals.data?.map((goal) => (
            <GoalCard
              key={goal.id}
              goal={goal}
              onEdit={(opener) => open({ kind: 'edit', goal }, opener)}
              onDelete={(opener) => open({ kind: 'delete', goal }, opener)}
            />
          ))}
        </ul>
      )}

      <AlertDialog open={dialog !== null} onOpenChange={(o) => (!o && !busy ? setDialog(null) : undefined)}>
        {dialog?.kind === 'create' || dialog?.kind === 'edit' ? (
          <GoalFormDialog
            goal={dialog.kind === 'edit' ? dialog.goal : null}
            busy={busy}
            error={saveMutation.error}
            onSubmit={(body) =>
              saveMutation.mutate({ id: dialog.kind === 'edit' ? dialog.goal.id : null, body })
            }
            onCloseAutoFocus={restoreFocus}
          />
        ) : dialog?.kind === 'delete' ? (
          <AlertDialogContent onCloseAutoFocus={restoreFocus}>
            <AlertDialogTitle className="break-words font-semibold">
              Eliminare l'obiettivo «{dialog.goal.title}»?
            </AlertDialogTitle>
            <AlertDialogDescription className="mt-2 text-sm">
              L'obiettivo viene eliminato. Le transazioni non cambiano.
            </AlertDialogDescription>
            {deleteMutation.error ? (
              <DialogError>{(deleteMutation.error as Error).message}</DialogError>
            ) : null}
            <div className="mt-4 flex flex-wrap justify-end gap-2">
              <AlertDialogCancel asChild>
                <Button variant="outline" disabled={busy}>
                  Annulla
                </Button>
              </AlertDialogCancel>
              <AlertDialogAction asChild>
                <Button
                  variant="destructive"
                  disabled={busy}
                  onClick={(e) => {
                    e.preventDefault()
                    deleteMutation.mutate(dialog.goal.id)
                  }}
                >
                  Elimina
                </Button>
              </AlertDialogAction>
            </div>
          </AlertDialogContent>
        ) : null}
      </AlertDialog>
    </section>
  )
}

function DialogError({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="mt-3 break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground">
      {children}
    </p>
  )
}

function statusText(status: Goal['status'], etaMonth: string | null): string {
  switch (status) {
    case 'reached':
      return 'Raggiunto'
    case 'projected':
      return `Stima: ${etaMonth ? formatYearMonth(etaMonth) : 'n/d'}`
    case 'unreachable':
      return 'Non raggiungibile al ritmo attuale'
    case 'insufficient_data':
      return 'Dati insufficienti: servono almeno 3 mesi con movimenti Finance'
  }
}

function GoalCard({
  goal,
  onEdit,
  onDelete,
}: {
  goal: Goal
  onEdit: (opener: HTMLElement) => void
  onDelete: (opener: HTMLElement) => void
}) {
  return (
    <li className="min-w-0 space-y-2 rounded-lg border bg-card p-4">
      <h4 className="break-words font-semibold">{goal.title}</h4>
      <p className="break-words text-sm">
        Importo: {formatCurrency(goal.target_amount)}
        <br />
        Dal {formatDate(goal.start_date)} · Scadenza: {goal.due_date ? formatDate(goal.due_date) : 'nessuna'}
      </p>
      <div
        role="progressbar"
        aria-label={`Avanzamento dell'obiettivo ${goal.title}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={goal.pct}
        className="h-2 w-full overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full bg-primary" style={{ width: `${goal.pct}%` }} />
      </div>
      <p className="break-words text-xs text-muted-foreground">
        {goal.pct}% · Accumulato {formatCurrency(goal.progress)}
        {goal.status !== 'reached' ? ` · Mancano ${formatCurrency(Math.max(0, goal.remaining))}` : ''}
      </p>
      <p className="break-words text-sm font-medium">
        {statusText(goal.status, goal.eta_month)}
        {goal.on_track === null ? '' : goal.on_track ? ' · entro la scadenza' : ' · oltre la scadenza'}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" aria-label={`Modifica ${goal.title}`} onClick={(e) => onEdit(e.currentTarget)}>
          Modifica
        </Button>
        <Button size="sm" variant="outline" aria-label={`Elimina ${goal.title}`} onClick={(e) => onDelete(e.currentTarget)}>
          Elimina
        </Button>
      </div>
    </li>
  )
}

const ALERT_CLASS = 'break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground'
const GENERIC_ERROR_MESSAGE = 'Qualcosa è andato storto, riprova.'
const AI_OFF_MESSAGE = "Consigli AI non disponibili: l'AI non è configurata."
const AI_FAILED_MESSAGE = 'Il servizio AI ha restituito un errore, riprova più tardi.'

/** Solo il testo del backend (o quello di rete di `api`): mai messaggi tecnici del browser. */
function errorText(error: unknown): string {
  return error instanceof ApiError && typeof error.body === 'string' ? error.body : GENERIC_ERROR_MESSAGE
}

interface ScenarioResult {
  category: string
  monthly_delta: number
  rate_before: number | null
  rate_after: number | null
  goals: {
    id: number
    status_before: Goal['status']
    eta_month_before: string | null
    status_after: Goal['status']
    eta_month_after: string | null
  }[]
}

function ScenarioSection({ summary }: { summary: FinanceSummary }) {
  const [category, setCategory] = useState('')
  const [pctText, setPctText] = useState('10')
  const [submitted, setSubmitted] = useState<{ category: string; pct: number } | null>(null)

  const categories = useQuery<{ id: number; name: string }[]>({
    queryKey: ['categories', 'expense'],
    queryFn: () => api.get<{ id: number; name: string }[]>('/categories?type=expense'),
  })
  // Stessa cache della sezione obiettivi: serve solo per i titoli.
  const goals = useQuery<Goal[]>({
    queryKey: ['finance', 'goals'],
    queryFn: () => api.get<Goal[]>('/finance/goals'),
  })
  const scenario = useQuery<ScenarioResult>({
    queryKey: ['finance', 'scenario', submitted?.category, submitted?.pct],
    queryFn: () => {
      const params = new URLSearchParams({
        category: submitted?.category ?? '',
        reduce_pct: String(submitted?.pct),
      })
      return api.get<ScenarioResult>(`/finance/scenario?${params.toString()}`)
    },
    enabled: submitted !== null,
    // Offline la query andrebbe in pausa senza alcun messaggio.
    networkMode: 'always',
  })

  const perimeter = new Set([...summary.income_categories, ...summary.expense_categories])
  const options = categories.data?.filter((c) => !perimeter.has(c.name)) ?? []
  const selected = options.some((c) => c.name === category) ? category : ''
  const pct = Number(pctText)
  const pctValid = pctText !== '' && Number.isInteger(pct) && pct >= 1 && pct <= 100
  const valid = selected !== '' && pctValid

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (!valid || scenario.isFetching) return
    if (submitted?.category === selected && submitted.pct === pct) void scenario.refetch()
    else setSubmitted({ category: selected, pct })
  }

  const money = (value: number | null) => (value === null ? 'n.d.' : formatCurrency(value))
  const result = scenario.data

  return (
    <section aria-labelledby="scenario-title" className="space-y-4">
      <h3 id="scenario-title" className="font-semibold">
        Scenario: riduci una spesa
      </h3>
      {categories.error ? (
        <p role="alert" className={ALERT_CLASS}>
          {errorText(categories.error)}
        </p>
      ) : null}
      <form noValidate onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="min-w-0 space-y-1">
            <Label htmlFor="scenario-category">Categoria fuori dal perimetro Finanza</Label>
            <Select
              id="scenario-category"
              className="w-full min-w-0"
              value={selected}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option value="">Scegli una categoria</option>
              {options.map((c) => (
                <option key={c.id} value={c.name}>
                  {c.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="min-w-0 space-y-1">
            <Label htmlFor="scenario-pct">Riduzione (%)</Label>
            <Input
              id="scenario-pct"
              type="number"
              min="1"
              max="100"
              step="1"
              required
              aria-invalid={!pctValid}
              aria-describedby="scenario-pct-hint"
              className="w-full min-w-0 aria-[invalid=true]:border-destructive"
              value={pctText}
              onChange={(e) => setPctText(e.target.value)}
            />
            <p
              id="scenario-pct-hint"
              className={`break-words text-xs ${pctValid ? 'text-muted-foreground' : 'text-destructive'}`}
            >
              Numero intero da 1 a 100.
            </p>
          </div>
        </div>
        <Button type="submit" disabled={!valid || scenario.isFetching}>
          Calcola scenario
        </Button>
      </form>

      {scenario.error && !scenario.isFetching ? (
        <p role="alert" className={ALERT_CLASS}>
          {errorText(scenario.error)}
        </p>
      ) : null}

      <div aria-live="polite">
        {scenario.isFetching ? <p className="text-sm">Calcolo in corso...</p> : null}
        {result && submitted && !scenario.error ? (
          <div className="min-w-0 space-y-2 rounded-lg border bg-card p-4">
            <p className="break-words text-sm">
              {result.category} ridotta del {submitted.pct}%: {formatCurrency(result.monthly_delta)} in più al mese.
            </p>
            <p className="break-words text-sm">
              Ritmo mensile: {money(result.rate_before)} → {money(result.rate_after)}
            </p>
            {result.goals.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nessun obiettivo.</p>
            ) : (
              <ul className="space-y-2">
                {result.goals.map((goal) => (
                  <li key={goal.id} className="break-words text-sm">
                    <span className="font-semibold">
                      {goals.data?.find((g) => g.id === goal.id)?.title ?? `Obiettivo ${goal.id}`}
                    </span>
                    : {statusText(goal.status_before, goal.eta_month_before)} →{' '}
                    {statusText(goal.status_after, goal.eta_month_after)}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : null}
      </div>
    </section>
  )
}

interface Advice {
  text: string
  model: string
  disclaimer: string
}

function AdviceSection({ simulation }: { simulation: PacSimulation | null }) {
  // Solo mutazione al click. `networkMode: 'always'`: offline fallisce subito, invece di restare in
  // pausa e partire da sola al ritorno della rete.
  const advice = useMutation<Advice, Error, void>({
    mutationFn: () =>
      api.post<Advice>('/finance/advice', {
        simulation: simulation
          ? {
              monthly: simulation.monthly,
              years: simulation.years,
              annual_return_pct: simulation.annual_return_pct,
            }
          : null,
      }),
    retry: false,
    networkMode: 'always',
  })
  const status = advice.error instanceof ApiError ? advice.error.status : null

  // A risposta arrivata il focus va sull'esito, ma solo se l'utente non si è spostato altrove nel
  // frattempo (l'attesa è lunga); al primo caricamento (nessun dato né errore) no.
  const buttonRef = useRef<HTMLButtonElement>(null)
  const textRef = useRef<HTMLParagraphElement>(null)
  const errorRef = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    const target = advice.error ? errorRef.current : advice.data ? textRef.current : null
    const active = document.activeElement
    if (active === buttonRef.current || active === document.body) target?.focus()
  }, [advice.data, advice.error])

  return (
    <section aria-labelledby="consigli-title" aria-busy={advice.isPending} className="space-y-4">
      <h3 id="consigli-title" className="font-semibold">
        Consigli AI
      </h3>
      <p className="break-words text-sm text-muted-foreground">
        {simulation
          ? `Inclusa l'ultima simulazione PAC: ${formatCurrency(simulation.monthly)} al mese, anni: ${simulation.years}.`
          : 'Nessuna simulazione PAC inclusa.'}
      </p>
      <div className="flex flex-wrap items-center gap-3">
        {/* aria-disabled e non disabled: il bottone resta focalizzabile durante l'attesa. */}
        <Button
          ref={buttonRef}
          aria-disabled={advice.isPending}
          className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:hover:bg-primary"
          onClick={() => {
            if (!advice.isPending) advice.mutate()
          }}
        >
          Genera consigli
        </Button>
        {/* Regione sempre montata: l'annuncio parte quando cambia il contenuto. */}
        <p role="status" className="min-w-0 break-words text-sm">
          {advice.isPending ? 'Sto preparando i consigli…' : null}
        </p>
      </div>

      {advice.error ? (
        <p ref={errorRef} tabIndex={-1} role="alert" className={ALERT_CLASS}>
          {status === 400 ? AI_OFF_MESSAGE : status === 502 ? AI_FAILED_MESSAGE : errorText(advice.error)}
          {status === 409 ? (
            <>
              {' '}
              <Link to="/impostazioni" className={LINK_CLASS}>
                Vai a Impostazioni
              </Link>
            </>
          ) : null}
        </p>
      ) : null}

      <div aria-live="polite">
        {advice.data ? (
          <div className="min-w-0 space-y-3 rounded-lg border bg-card p-4">
            <p ref={textRef} tabIndex={-1} className="whitespace-pre-wrap break-words text-sm">
              {advice.data.text}
            </p>
            <p className="break-words rounded border bg-muted p-2 text-sm text-foreground">{advice.data.disclaimer}</p>
          </div>
        ) : null}
      </div>
    </section>
  )
}

function GoalFormDialog({
  goal,
  busy,
  error,
  onSubmit,
  onCloseAutoFocus,
}: {
  goal: Goal | null
  busy: boolean
  error: Error | null
  onSubmit: (body: GoalBody) => void
  onCloseAutoFocus: (event: Event) => void
}) {
  const [title, setTitle] = useState(goal?.title ?? '')
  const [amount, setAmount] = useState(goal ? String(goal.target_amount) : '')
  const [startDate, setStartDate] = useState(goal?.start_date ?? '')
  const [dueDate, setDueDate] = useState(goal?.due_date ?? '')
  const titleRef = useRef<HTMLInputElement>(null)

  const datesInvalid = startDate !== '' && dueDate !== '' && dueDate < startDate
  const amountValue = Number(amount)
  const valid = title.trim() !== '' && Number.isFinite(amountValue) && amountValue > 0 && !datesInvalid

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (!valid || busy) return
    onSubmit({
      title: title.trim(),
      target_amount: amountValue,
      start_date: startDate || null,
      due_date: dueDate || null,
    })
  }

  return (
    <AlertDialogContent
      onOpenAutoFocus={(event) => {
        // Il default di AlertDialog mette il focus su "Annulla": in un form va sul primo campo.
        event.preventDefault()
        titleRef.current?.focus()
      }}
      onCloseAutoFocus={onCloseAutoFocus}
    >
      <AlertDialogTitle className="font-semibold">{goal ? 'Modifica obiettivo' : 'Nuovo obiettivo'}</AlertDialogTitle>
      <AlertDialogDescription className="mt-1 text-sm text-muted-foreground">
        {goal ? 'Aggiorna i dati dell’obiettivo.' : 'Senza data di inizio si parte da oggi.'}
      </AlertDialogDescription>
      <form onSubmit={handleSubmit} className="mt-3 space-y-3">
        <div className="min-w-0 space-y-1">
          <Label htmlFor="goal-title">Titolo</Label>
          <Input
            id="goal-title"
            ref={titleRef}
            required
            maxLength={120}
            className="w-full min-w-0"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </div>
        <div className="min-w-0 space-y-1">
          <Label htmlFor="goal-amount">Importo da raggiungere (€)</Label>
          <Input
            id="goal-amount"
            type="number"
            step="0.01"
            min="0.01"
            required
            className="w-full min-w-0"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
        </div>
        <div className="min-w-0 space-y-1">
          <Label htmlFor="goal-start">Data di inizio</Label>
          <Input
            id="goal-start"
            type="date"
            required={goal !== null}
            className="w-full min-w-0"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
        </div>
        <div className="min-w-0 space-y-1">
          <Label htmlFor="goal-due">Scadenza (facoltativa)</Label>
          <Input
            id="goal-due"
            type="date"
            min={startDate || undefined}
            aria-invalid={datesInvalid}
            aria-describedby={datesInvalid ? 'goal-due-error' : undefined}
            className="w-full min-w-0"
            value={dueDate}
            onChange={(e) => setDueDate(e.target.value)}
          />
          {datesInvalid ? (
            <p id="goal-due-error" role="alert" className="text-sm text-destructive">
              La scadenza non può precedere la data di inizio.
            </p>
          ) : null}
        </div>
        {error ? <DialogError>{error.message}</DialogError> : null}
        <div className="flex flex-wrap justify-end gap-2 pt-1">
          <AlertDialogCancel asChild>
            <Button type="button" variant="outline" disabled={busy}>
              Annulla
            </Button>
          </AlertDialogCancel>
          <Button type="submit" disabled={!valid || busy}>
            Salva
          </Button>
        </div>
      </form>
    </AlertDialogContent>
  )
}
