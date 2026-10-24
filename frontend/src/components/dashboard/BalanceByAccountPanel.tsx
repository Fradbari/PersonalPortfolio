// frontend/src/components/dashboard/BalanceByAccountPanel.tsx
//
// Saldo per conto: MANTENUTO da `GET /insights` (non ha equivalente nel
// contratto di `/insights/panels` — nessuno ha chiesto di rimuoverlo, T14).
// Stessa query di prima (`balance_by_account`, tutto lo storico, nessuna
// finestra `months`: non è uno dei sei pannelli nuovi).
//
// Debito 3 (T8): il pannello possiede la PROPRIA query. Prima la pagina
// teneva `/insights` nel gate globale di caricamento/errore, così un
// `GET /insights` fallito svuotava l'intera dashboard; ora degrada solo questa
// card (caricamento ed errore dentro il pannello). La `queryKey` è invariata.
import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '@/lib/api'
import { chartAxis, chartColors, chartGrid, chartTooltip } from '@/lib/chart-config'
import { formatCurrencyTooltip } from '@/lib/format'
import { DashboardPanel } from './DashboardPanel'
import { EmptyState } from './EmptyState'

// Sottoinsieme di `GET /insights` (F5/F6): qui serve solo `balance_by_account`.
interface Insights {
  balance_by_account: { account: string; balance: number }[]
}

export function BalanceByAccountPanel() {
  const { data, isLoading, error } = useQuery<Insights>({
    queryKey: ['insights'],
    queryFn: () => api.get<Insights>('/insights'),
  })

  if (isLoading) {
    return (
      <DashboardPanel title="Saldo per conto">
        <div className="flex h-[250px] items-center justify-center text-sm text-muted-foreground">
          Caricamento...
        </div>
      </DashboardPanel>
    )
  }

  if (error || !data) {
    return (
      <DashboardPanel title="Saldo per conto">
        <div className="flex h-[250px] items-center justify-center text-sm text-destructive">
          Errore: {error ? (error as Error).message : 'dati non disponibili.'}
        </div>
      </DashboardPanel>
    )
  }

  return (
    <DashboardPanel title="Saldo per conto">
      {data.balance_by_account.length === 0 ? (
        <EmptyState />
      ) : (
        <ResponsiveContainer width="100%" height={250}>
          <BarChart data={data.balance_by_account} layout="vertical">
            <CartesianGrid strokeDasharray="3 3" stroke={chartGrid} />
            <XAxis type="number" stroke={chartAxis} tick={{ fill: chartAxis }} />
            <YAxis dataKey="account" type="category" width={100} stroke={chartAxis} tick={{ fill: chartAxis }} />
            <Tooltip contentStyle={chartTooltip} formatter={formatCurrencyTooltip} />
            <Bar dataKey="balance" fill={chartColors[4]} />
          </BarChart>
        </ResponsiveContainer>
      )}
    </DashboardPanel>
  )
}
