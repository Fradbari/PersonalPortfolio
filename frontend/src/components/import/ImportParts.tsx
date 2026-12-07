// frontend/src/components/import/ImportParts.tsx
//
// Parti condivise della pagina Import (ux-import-dashboard, T6-T8): errore in chiaro, dialog di conferma,
// riepilogo a coppie etichetta/valore, elenchi in <details>. Solo vista: nessun JSON grezzo a schermo.
import { useEffect, useRef, type ReactNode } from 'react'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'

export interface Totals {
  expense: number
  income: number
}

export interface SkippedRow {
  row_number: number
  reason: string
  sheet?: string // import storico (ADR-0043): foglio di provenienza
}

/** Avviso fisso dell'import storico: master sheet e My Finance usano conti e categorie diverse, quindi lo stesso
 * mese importato da entrambe non e' un duplicato per il dedup (doppio conteggio). */
export function OverlapWarning() {
  return (
    <p className="rounded border border-warning bg-warning/15 p-2 text-foreground">
      Se gli stessi mesi sono già stati importati da My Finance, il dedup non li riconosce: verifica prima di
      confermare.
    </p>
  )
}

export interface QuadratureRow {
  year: number | null
  month: number | null
  imported_expense_sum: number
  sheet_spese: number | null
  diff: number | null
}

/** Errore di una mutation, in chiaro (`ApiError.message` = `detail`). `role="alert"` annuncia il messaggio
 * quando compare; `scrollIntoView` lo porta in vista come in Backup. */
export function ErrorAlert({ error }: { error: Error | null }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (error) ref.current?.scrollIntoView({ block: 'nearest' })
  }, [error])
  if (!error) return null
  return (
    <div
      ref={ref}
      role="alert"
      className="mt-3 break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground"
    >
      {error.message}
    </div>
  )
}

/** Requisiti del file: testo semplice, nessun dato reale. */
export function Requirements({ children }: { children: ReactNode }) {
  return (
    <div className="mb-3 rounded border bg-muted/40 p-3 text-sm">
      <p className="font-medium">Requisiti del file</p>
      <div className="mt-1 space-y-1 text-muted-foreground">{children}</div>
    </div>
  )
}

export function Card({ tone, title, children }: { tone: 'ok' | 'ko' | 'info'; title: string; children: ReactNode }) {
  const border = tone === 'ok' ? 'border-success' : tone === 'ko' ? 'border-destructive' : 'border-border'
  return (
    <section role="status" aria-label={title} className={`mt-3 space-y-2 rounded border p-3 text-sm ${border}`}>
      <p className="font-medium">{title}</p>
      {children}
    </section>
  )
}

export function Facts({ items }: { items: [label: string, value: ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1">
      {items.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="text-right font-medium tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Bullets({ items }: { items: string[] }) {
  return (
    <ul className="list-disc space-y-0.5 pl-5">
      {items.map((item, i) => (
        <li key={i} className="break-words">
          {item}
        </li>
      ))}
    </ul>
  )
}

/** Elenco lungo in <details>: una riga di testo per voce, mai JSON. */
export function TextDetails({ title, lines }: { title: string; lines: string[] }) {
  if (lines.length === 0) return null
  return (
    <details className="rounded border p-2">
      <summary className="cursor-pointer">
        {title} ({lines.length})
      </summary>
      <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words text-xs">{lines.join('\n')}</pre>
    </details>
  )
}

export function QuadratureDetails({ rows, format }: { rows: QuadratureRow[]; format: (v: number) => string }) {
  if (rows.length === 0) return null
  return (
    <details className="rounded border p-2">
      <summary className="cursor-pointer">Quadratura mensile ({rows.length})</summary>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-xs">
          <caption className="sr-only">Spese importate a confronto con il totale del foglio, per mese</caption>
          <thead className="text-muted-foreground">
            <tr className="border-b">
              <th scope="col" className="py-1 pr-2 text-left font-medium">Mese</th>
              <th scope="col" className="py-1 pl-2 text-right font-medium">Importate</th>
              <th scope="col" className="py-1 pl-2 text-right font-medium">Foglio</th>
              <th scope="col" className="py-1 pl-2 text-right font-medium">Differenza</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.year}-${r.month}`} className="border-b last:border-b-0">
                <th scope="row" className="py-1 pr-2 text-left font-normal">
                  {r.year}-{String(r.month ?? '').padStart(2, '0')}
                </th>
                <td className="whitespace-nowrap py-1 pl-2 text-right tabular-nums">{format(r.imported_expense_sum)}</td>
                <td className="whitespace-nowrap py-1 pl-2 text-right tabular-nums">
                  {r.sheet_spese === null ? 'n/d' : format(r.sheet_spese)}
                </td>
                <td className="whitespace-nowrap py-1 pl-2 text-right tabular-nums">
                  {r.diff === null ? 'n/d' : format(r.diff)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

/** Dialog di conferma come la Zona pericolosa di Backup: Annulla (focus iniziale, Radix) / Conferma, Esc chiude
 * (non mentre la richiesta è in corso). Il pulsante di conferma è disabilitato durante la richiesta e il gestore
 * ignora un secondo clic. */
export function ConfirmDialog(props: {
  open: boolean
  onClose: () => void
  title: string
  description: string
  confirmLabel: string
  busy: boolean
  destructive?: boolean
  onConfirm: () => void
  children: ReactNode
}) {
  const { open, onClose, title, description, confirmLabel, busy, destructive, onConfirm, children } = props
  return (
    <AlertDialog open={open} onOpenChange={(o) => (!o && !busy ? onClose() : undefined)}>
      {open ? (
        <AlertDialogContent>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
          <div className="mt-3 text-sm">{children}</div>
          <div className="mt-4 flex justify-end gap-2">
            <AlertDialogCancel asChild>
              <Button variant="outline" disabled={busy} onClick={onClose}>
                Annulla
              </Button>
            </AlertDialogCancel>
            <AlertDialogAction asChild>
              <Button
                variant={destructive ? 'destructive' : 'default'}
                disabled={busy}
                onClick={(e) => {
                  e.preventDefault() // Radix chiuderebbe il dialog: lo chiude `onSettled`, a richiesta finita
                  if (!busy) onConfirm()
                }}
              >
                {busy ? 'In corso…' : confirmLabel}
              </Button>
            </AlertDialogAction>
          </div>
        </AlertDialogContent>
      ) : null}
    </AlertDialog>
  )
}
