// frontend/src/components/dashboard/CashFlowPanel.tsx
//
// Cash flow mensile (ADR-0030 p.5): barre entrate/uscite + linea netto sulla
// stessa finestra scorrevole di `months` (default 12). Array di lunghezza
// variabile — `months` tronca, non riempie (spec F13 §7): nessun mese a
// zero inventato per pareggiare la finestra, coerente con `monthly_trend`
// che aggrega via `GROUP BY` senza emettere mesi vuoti.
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
import { chartAxis, chartColors, chartGrid, chartTooltip } from '@/lib/chart-config'
import { aggregateByYear, cashFlowDomain, type MonthlyCashFlowPoint } from '@/lib/aggregate-by-year'
import { formatCurrency, formatCurrencyAxis, formatCurrencyTooltip } from '@/lib/format'
import { DashboardPanel } from './DashboardPanel'
import { EmptyState } from './EmptyState'

// Con `period="all"` (ADR-0043) i mesi di molti anni sono aggregati per anno:
// ~50 barre mensili affiancate sarebbero illeggibili. Con "12m" resta il
// grafico mensile invariato.
export function CashFlowPanel({
  data,
  windowLabel,
  period,
}: {
  data: MonthlyCashFlowPoint[]
  windowLabel: string
  period: 'all' | '12m'
}) {
  if (period === 'all') {
    const yearly = aggregateByYear(data)
    return (
      <DashboardPanel title="Cash flow annuale" subtitle={`Entrate, uscite e netto, per anno · ${windowLabel}`}>
        {yearly.length === 0 ? (
          <EmptyState />
        ) : (
          <div
            role="img"
            aria-label={`Cash flow annuale: entrate, uscite e netto per anno. ${yearly
              .map(
                (p) =>
                  `${p.year}: entrate ${formatCurrency(p.income)}, uscite ${formatCurrency(p.expense)}, netto ${formatCurrency(p.net)}`,
              )
              .join('; ')}`}
          >
            <ResponsiveContainer width="100%" height={250}>
              <ComposedChart data={yearly}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartGrid} />
                <XAxis dataKey="year" stroke={chartAxis} tick={{ fill: chartAxis }} />
                <YAxis
                  stroke={chartAxis}
                  tick={{ fill: chartAxis }}
                  width={80}
                  domain={cashFlowDomain(yearly)}
                  tickFormatter={formatCurrencyAxis}
                />
                <Tooltip contentStyle={chartTooltip} formatter={formatCurrencyTooltip} />
                <Legend />
                <Bar dataKey="income" name="Entrate (per anno)" fill={chartColors[1]} />
                <Bar dataKey="expense" name="Uscite (per anno)" fill={chartColors[0]} />
                <Line type="monotone" dataKey="net" name="Netto (per anno)" stroke={chartColors[3]} strokeWidth={2} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        )}
      </DashboardPanel>
    )
  }

  return (
    <DashboardPanel title="Cash flow mensile" subtitle={`Entrate, uscite e netto · ${windowLabel}`}>
      {data.length === 0 ? (
        <EmptyState />
      ) : (
        <ResponsiveContainer width="100%" height={250}>
          <ComposedChart data={data}>
            <CartesianGrid strokeDasharray="3 3" stroke={chartGrid} />
            <XAxis dataKey="year_month" stroke={chartAxis} tick={{ fill: chartAxis }} />
            <YAxis stroke={chartAxis} tick={{ fill: chartAxis }} />
            <Tooltip contentStyle={chartTooltip} formatter={formatCurrencyTooltip} />
            <Legend />
            <Bar dataKey="income" name="Entrate" fill={chartColors[1]} />
            <Bar dataKey="expense" name="Uscite" fill={chartColors[0]} />
            <Line type="monotone" dataKey="net" name="Netto" stroke={chartColors[3]} strokeWidth={2} dot={false} />
          </ComposedChart>
        </ResponsiveContainer>
      )}
    </DashboardPanel>
  )
}
