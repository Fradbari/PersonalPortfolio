// frontend/src/components/dashboard/MonthOverMonthPanel.tsx
//
// Confronto mese su mese (ADR-0030 p.5, ADR-0042 p.10), per categoria di spesa (solo
// uscite, ratificato a CP1b): ancorato all'ultimo mese con dati reali, non
// a "oggi" (`services/insights.py::month_over_month`) — quindi NON riceve
// la finestra `months` degli altri cinque pannelli.
//
// Tabella con mini-barre; la logica (ordine, top 8 + "Altre categorie", casi con zero) sta in
// `lib/month-over-month.ts`: qui solo vista.
//
// A DB vuoto `current_month`/`previous_month` sono `null` (mai una stringa
// vuota, mai assenti): il guard sotto è l'UNICO punto di controllo, fatto
// una volta sola prima di formattare qualunque mese — da qui in poi
// `currentMonth`/`previousMonth` sono garantiti stringhe, niente
// `.split()`/formattazione su un valore nullo più giù nel componente.
import { useState } from 'react'
import { chartColors } from '@/lib/chart-config'
import { formatCurrency, formatYearMonth } from '@/lib/format'
import { buildMomRows, type MomRow } from '@/lib/month-over-month'
import { DashboardPanel } from './DashboardPanel'
import { EmptyState } from './EmptyState'

interface MonthOverMonth {
  current_month: string | null
  previous_month: string | null
  current: Record<string, number>
  previous: Record<string, number>
  delta_pct: Record<string, number | null>
}

// Colori delle mini-barre: token del tema via `chartColors` (nessun verde/rosso, che qui
// avrebbero un significato di "bene/male" che le due serie non hanno).
const CURRENT_COLOR = chartColors[0]
const PREVIOUS_COLOR = chartColors[2]

// Categorie di SOLA spesa: un delta positivo vuol dire "si è speso di più", un peggioramento —
// quindi destructive, non success. Segno invertito rispetto a `KpiCards`/`net`.
function deltaTone(delta: number): string {
  if (delta > 0) return 'text-destructive'
  if (delta < 0) return 'text-success'
  return 'text-muted-foreground'
}

// Segno esplicito (il colore non è l'unico portatore dell'informazione) e vero meno tipografico.
function signed(value: number, text: string): string {
  return value > 0 ? `+${text}` : value < 0 ? `−${text}` : text
}

function DeltaPercent({ row }: { row: MomRow }) {
  if (row.kind === 'new') {
    return <span className="rounded bg-muted px-1.5 py-0.5 text-foreground">nuova</span>
  }
  if (row.kind === 'cleared') return <span className="text-success">−100%</span>
  const pct = row.deltaPct ?? 0
  return <span className={deltaTone(row.delta)}>{signed(pct, `${Math.abs(pct).toFixed(1)}%`)}</span>
}

function Amount({ value, max, color }: { value: number; max: number; color: string }) {
  return (
    <td className="py-1.5 pl-2 text-right align-top">
      <div className="whitespace-nowrap tabular-nums">{formatCurrency(value)}</div>
      {/* Decorativa: l'importo è già nel testo. Sotto `sm` sparisce per far stare le colonne.
          Senza traccia `bg-muted`: la barra su muted scendeva sotto 3:1 (2.84 light, 2.66 dark). */}
      <div className="mt-0.5 hidden h-1.5 sm:block" aria-hidden="true">
        <div
          className="h-full rounded-sm"
          style={{
            width: max > 0 ? `${Math.min(100, (value / max) * 100)}%` : 0,
            minWidth: value > 0 ? 2 : 0,
            backgroundColor: color,
          }}
        />
      </div>
    </td>
  )
}

export function MonthOverMonthPanel({ data }: { data: MonthOverMonth }) {
  const [showAll, setShowAll] = useState(false)
  const { current_month: currentMonth, previous_month: previousMonth } = data

  if (!currentMonth || !previousMonth) {
    return (
      <DashboardPanel title="Confronto mese su mese">
        <EmptyState />
      </DashboardPanel>
    )
  }

  const { all, collapsed, hiddenCount, max } = buildMomRows(data)
  const currentLabel = formatYearMonth(currentMonth)
  const previousLabel = formatYearMonth(previousMonth)
  const rows = showAll ? all : collapsed

  return (
    <DashboardPanel
      title="Confronto mese su mese"
      subtitle={`${currentLabel} vs ${previousLabel} · spese per categoria`}
    >
      {all.length === 0 ? (
        <EmptyState />
      ) : (
        <>
          <p className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <span className="inline-block h-2 w-2 rounded-sm" style={{ backgroundColor: CURRENT_COLOR }} aria-hidden="true" />
              {currentLabel}
            </span>
            <span className="flex items-center gap-1.5">
              <span className="inline-block h-2 w-2 rounded-sm" style={{ backgroundColor: PREVIOUS_COLOR }} aria-hidden="true" />
              {previousLabel}
            </span>
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <caption className="sr-only">
                Spese per categoria: {currentLabel} a confronto con {previousLabel}
              </caption>
              <thead className="text-muted-foreground">
                <tr className="border-b">
                  <th scope="col" className="py-1.5 pr-2 text-left font-medium">Categoria</th>
                  <th scope="col" className="py-1.5 pl-2 text-right font-medium">{currentLabel}</th>
                  <th scope="col" className="py-1.5 pl-2 text-right font-medium">{previousLabel}</th>
                  <th scope="col" className="py-1.5 pl-2 text-right font-medium">Δ €</th>
                  <th scope="col" className="py-1.5 pl-2 text-right font-medium">Δ %</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.key} className={`border-b last:border-b-0 ${row.isOther ? 'italic' : ''}`}>
                    {/* max-width + truncate su un `th` non e' affidabile (layout tabella automatico): sul div. */}
                    <th scope="row" className="py-1.5 pr-2 text-left align-top font-normal">
                      <div title={row.label} className="max-w-[7rem] truncate lg:max-w-[10rem]">
                        {row.label}
                      </div>
                    </th>
                    <Amount value={row.current} max={max} color={CURRENT_COLOR} />
                    <Amount value={row.previous} max={max} color={PREVIOUS_COLOR} />
                    <td className={`whitespace-nowrap py-1.5 pl-2 text-right align-top tabular-nums ${deltaTone(row.delta)}`}>
                      {signed(row.delta, formatCurrency(Math.abs(row.delta)))}
                    </td>
                    <td className="whitespace-nowrap py-1.5 pl-2 text-right align-top tabular-nums">
                      <DeltaPercent row={row} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {hiddenCount > 0 && (
            <button
              type="button"
              onClick={() => setShowAll((v) => !v)}
              aria-expanded={showAll}
              className="mt-2 rounded-md border px-2 py-1 text-xs hover:bg-muted"
            >
              {showAll ? 'Mostra meno' : `Mostra tutte (${all.length})`}
            </button>
          )}
        </>
      )}
    </DashboardPanel>
  )
}
