// frontend/src/components/finance/PacSection.tsx
//
// Sezione "PAC" di `/finanza`: statistiche R8 e simulatore. La simulazione la calcola solo il
// backend (`/finance/pac-simulation`): qui validazione dei campi e presentazione. L'ultima
// simulazione eseguita vive in `Finance.tsx`, che la passa come prop.
import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { DashboardPanel } from '@/components/dashboard/DashboardPanel'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { api } from '@/lib/api'
import { chartAxis, chartColors, chartGrid, chartTooltip } from '@/lib/chart-config'
import { formatCurrency, formatCurrencyAxis, formatCurrencyTooltip, formatPercent } from '@/lib/format'

export interface PacStats {
  quota_investita: number | null
  costanza_pac: number | null
  versamento_medio: number | null
  versamento_mediano: number | null
  capacita_di_risparmio: number | null
  pac_sostenibile: number | null
}

interface PacInput {
  monthly: number
  years: number
  annual_return_pct: number
}

export interface PacSimulation extends PacInput {
  total_contributed: number
  projected_value: number
  yearly: { year: number; contributed: number; value: number }[]
}

export function PacSection({
  stats,
  simulation,
  onSimulation,
}: {
  /** `undefined` finché il riepilogo non è arrivato (o se è fallito). */
  stats: PacStats | undefined
  simulation: PacSimulation | null
  onSimulation: (next: PacSimulation | null) => void
}) {
  return (
    <section aria-labelledby="pac-title" className="space-y-4">
      <h3 id="pac-title" className="font-semibold">
        PAC
      </h3>
      {stats ? <StatsCards stats={stats} /> : null}
      <Simulator stats={stats} simulation={simulation} onSimulation={onSimulation} />
    </section>
  )
}

function StatsCards({ stats }: { stats: PacStats }) {
  const card = (label: string, value: number | null, format: (v: number) => string, hint: string, missing: string) => ({
    label,
    value: value === null ? 'n.d.' : format(value),
    hint: value === null ? missing : hint,
  })
  const needsMonths = 'Servono almeno 3 mesi chiusi con movimenti Finance'
  const cards = [
    card(
      'Quota investita',
      stats.quota_investita,
      formatPercent,
      'Versamenti sul totale delle entrate, fino a 12 mesi chiusi.',
      `${needsMonths} e delle entrate nel periodo.`,
    ),
    card(
      'Costanza PAC',
      stats.costanza_pac,
      formatPercent,
      'Mesi con almeno un versamento, fino a 12 mesi chiusi.',
      `${needsMonths}.`,
    ),
    card(
      'Versamento medio',
      stats.versamento_medio,
      formatCurrency,
      'Media dei mesi con versamenti.',
      `${needsMonths}, di cui uno con versamenti.`,
    ),
    card(
      'Versamento mediano',
      stats.versamento_mediano,
      formatCurrency,
      'Valore centrale dei mesi con versamenti.',
      `${needsMonths}, di cui uno con versamenti.`,
    ),
    card(
      'Capacità di risparmio',
      stats.capacita_di_risparmio,
      formatCurrency,
      'Media mensile di entrate meno spese non Finance.',
      'Serve almeno un mese chiuso con transazioni.',
    ),
    card(
      'PAC sostenibile',
      stats.pac_sostenibile,
      formatCurrency,
      'La capacità di risparmio, mai sotto zero.',
      'Serve almeno un mese chiuso con transazioni.',
    ),
  ]

  return (
    <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {cards.map((item) => (
        <div key={item.label} className="min-w-0 rounded-lg border bg-card p-4">
          <dt className="break-words text-xs text-muted-foreground">{item.label}</dt>
          <dd className="mt-1 break-words text-xl font-semibold">{item.value}</dd>
          <dd className="mt-1 break-words text-xs text-muted-foreground">{item.hint}</dd>
        </div>
      ))}
    </dl>
  )
}

function Simulator({
  stats,
  simulation,
  onSimulation,
}: {
  stats: PacStats | undefined
  simulation: PacSimulation | null
  onSimulation: (next: PacSimulation | null) => void
}) {
  // `null` = campo mai toccato: segue il default asincrono. Ciò che l'utente scrive non si sovrascrive.
  const [monthlyText, setMonthlyText] = useState<string | null>(null)
  const [yearsText, setYearsText] = useState('10')
  const [returnText, setReturnText] = useState('0')

  // PAC sostenibile 0: campo vuoto, né "0" (già in errore) né 100 (sopra il sostenibile).
  const sustainable = stats ? (stats.pac_sostenibile === null ? 100 : Math.round(stats.pac_sostenibile)) : 0
  const defaultMonthly = sustainable > 0 ? String(sustainable) : ''
  const monthlyValue = monthlyText ?? defaultMonthly

  const monthly = Number(monthlyValue)
  const years = Number(yearsText)
  const annualReturn = Number(returnText)
  const monthlyValid = monthlyValue !== '' && monthly > 0 && monthly <= 1_000_000
  const yearsValid = yearsText !== '' && Number.isInteger(years) && years >= 1 && years <= 50
  const returnValid = returnText !== '' && annualReturn >= -50 && annualReturn <= 50
  const valid = monthlyValid && yearsValid && returnValid

  const mutation = useMutation({
    // Offline la richiesta andrebbe in pausa su "Calcolo in corso".
    networkMode: 'always',
    mutationFn: (input: PacInput) => {
      const params = new URLSearchParams({
        monthly: String(input.monthly),
        years: String(input.years),
        annual_return_pct: String(input.annual_return_pct),
      })
      return api.get<PacSimulation>(`/finance/pac-simulation?${params.toString()}`)
    },
    onMutate: () => onSimulation(null),
    onSuccess: (data) => onSimulation(data),
  })

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (!valid || mutation.isPending) return
    mutation.mutate({ monthly, years, annual_return_pct: annualReturn })
  }

  return (
    <DashboardPanel title="Simulatore PAC" subtitle="Versamento all'inizio di ogni mese">
      <form noValidate onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <NumberField
            id="pac-monthly"
            label="Importo mensile"
            hint="Obbligatorio, in euro: maggiore di 0, al massimo 1000000."
            value={monthlyValue}
            onChange={setMonthlyText}
            // Niente errore sul campo vuoto che l'utente non ha ancora toccato.
            invalid={!monthlyValid && (monthlyText !== null || defaultMonthly !== '')}
            step="0.01"
          />
          <NumberField
            id="pac-years"
            label="Anni"
            hint="Numero intero da 1 a 50."
            value={yearsText}
            onChange={setYearsText}
            invalid={!yearsValid}
            step="1"
          />
          <NumberField
            id="pac-return"
            label="Rendimento annuo (ipotesi tua)"
            hint="In percentuale, da -50 a 50: non è una previsione."
            value={returnText}
            onChange={setReturnText}
            invalid={!returnValid}
            step="0.1"
          />
        </div>
        <Button type="submit" disabled={!valid || mutation.isPending}>
          Simula
        </Button>
      </form>

      {mutation.error ? (
        <p
          role="alert"
          className="mt-3 break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground"
        >
          {mutation.error.message}
        </p>
      ) : null}

      <div aria-live="polite">
        {mutation.isPending ? <p className="mt-3 text-sm">Calcolo in corso...</p> : null}
        {simulation ? (
          <div className="mt-4 space-y-2">
            <p className="break-words text-sm text-muted-foreground">
              {formatCurrency(simulation.monthly)} al mese · anni: {simulation.years} · rendimento annuo (ipotesi
              tua): {simulation.annual_return_pct}%
            </p>
            <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="min-w-0 rounded-lg border p-4">
                <dt className="text-xs text-muted-foreground">Totale versato</dt>
                <dd className="mt-1 break-words text-xl font-semibold">
                  {formatCurrency(simulation.total_contributed)}
                </dd>
              </div>
              <div className="min-w-0 rounded-lg border p-4">
                <dt className="text-xs text-muted-foreground">Valore proiettato</dt>
                <dd className="mt-1 break-words text-xl font-semibold">
                  {formatCurrency(simulation.projected_value)}
                </dd>
              </div>
            </dl>
          </div>
        ) : null}
      </div>

      {simulation ? <SimulationDetail yearly={simulation.yearly} /> : null}
    </DashboardPanel>
  )
}

function NumberField({
  id,
  label,
  hint,
  value,
  onChange,
  invalid,
  step,
}: {
  id: string
  label: string
  hint: string
  value: string
  onChange: (value: string) => void
  invalid: boolean
  step: string
}) {
  return (
    <div className="min-w-0 space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type="number"
        step={step}
        required
        aria-invalid={invalid}
        aria-describedby={`${id}-hint`}
        className="w-full min-w-0 aria-[invalid=true]:border-destructive"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <p
        id={`${id}-hint`}
        className={`break-words text-xs ${invalid ? 'text-destructive' : 'text-muted-foreground'}`}
      >
        {hint}
      </p>
    </div>
  )
}

function SimulationDetail({ yearly }: { yearly: PacSimulation['yearly'] }) {
  return (
    <div className="mt-4 space-y-4">
      <div
        role="img"
        aria-label="Grafico a linee del totale versato e del valore proiettato anno per anno. I valori sono nella tabella che segue."
      >
        <ResponsiveContainer width="100%" height={250}>
          <LineChart data={yearly}>
            <CartesianGrid strokeDasharray="3 3" stroke={chartGrid} />
            <XAxis dataKey="year" stroke={chartAxis} tick={{ fill: chartAxis }} />
            <YAxis stroke={chartAxis} tick={{ fill: chartAxis }} width={80} tickFormatter={formatCurrencyAxis} />
            <Tooltip
              contentStyle={chartTooltip}
              formatter={formatCurrencyTooltip}
              labelFormatter={(year) => `Anno ${year}`}
            />
            <Legend />
            <Line type="monotone" dataKey="contributed" name="Versato" stroke={chartColors[0]} strokeWidth={2} />
            <Line
              type="monotone"
              dataKey="value"
              name="Valore proiettato"
              stroke={chartColors[1]}
              strokeWidth={2}
              strokeDasharray="6 3"
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div
        role="region"
        aria-label="Tabella della simulazione"
        tabIndex={0}
        className="max-h-80 overflow-auto rounded border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <table className="w-full text-sm">
          <caption className="p-2 text-left text-xs text-muted-foreground">
            Totale versato e valore proiettato alla fine di ogni anno
          </caption>
          <thead>
            <tr className="border-b">
              <th scope="col" className="p-2 text-left">
                Anno
              </th>
              <th scope="col" className="p-2 text-right">
                Versato
              </th>
              <th scope="col" className="p-2 text-right">
                Valore proiettato
              </th>
            </tr>
          </thead>
          <tbody>
            {yearly.map((row) => (
              <tr key={row.year} className="border-b last:border-0">
                <th scope="row" className="p-2 text-left font-normal">
                  {row.year}
                </th>
                <td className="whitespace-nowrap p-2 text-right">{formatCurrency(row.contributed)}</td>
                <td className="whitespace-nowrap p-2 text-right">{formatCurrency(row.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
