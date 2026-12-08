// frontend/src/components/import/SelectionTree.tsx
//
// Selezione granulare delle transazioni da importare (ADR-0043 p.16), condivisa dai due import.
// Albero Anno > Mese > Giorno > transazioni, chiuso di default: i figli sono montati solo se il nodo e' aperto.
// Checkbox tri-stato (`role="checkbox"`, `aria-checked` true|false|"mixed"). Tastiera: Tab, Spazio (spunta),
// Invio (apre/chiude un gruppo), frecce su/giu' (fra le righe visibili), destra/sinistra (apre/chiude).
import { useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { Button } from '@/components/ui/button'
import { formatCurrency } from '@/lib/format'
import {
  buildTree,
  checkState,
  selectionTotals,
  shortcutSelection,
  toggleIds,
  type CheckState,
  type GroupNode,
  type SelectableRow,
  type Shortcut,
  type TxLeaf,
} from '@/lib/selection-tree'

const typeLabel = (t: SelectableRow['type']) => (t === 'expense' ? 'spesa' : 'entrata')
const isoToIt = (iso: string) => iso.split('-').reverse().join('/')

function Box({ state, label, onToggle, onKeyDown }: {
  state: CheckState
  label: string
  onToggle: () => void
  onKeyDown?: (e: KeyboardEvent<HTMLButtonElement>) => void
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={state === 'mixed' ? 'mixed' : state === 'checked'}
      aria-label={label}
      data-tree-item=""
      onClick={onToggle}
      onKeyDown={onKeyDown}
      className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border text-[10px] leading-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring ${
        state === 'unchecked'
          ? 'border-input bg-background'
          : 'border-primary bg-primary text-primary-foreground'
      }`}
    >
      {state === 'checked' ? '✓' : state === 'mixed' ? '–' : ''}
    </button>
  )
}

interface NodeProps {
  node: GroupNode | TxLeaf
  selected: Set<string>
  expanded: Set<string>
  onToggleExpand: (key: string) => void
  onToggleIds: (ids: string[]) => void
  onKeyNav: (e: KeyboardEvent<HTMLButtonElement>, node: GroupNode | TxLeaf) => void
}

function Node(props: NodeProps) {
  const { node, selected, expanded, onToggleExpand, onToggleIds, onKeyNav } = props
  if (node.kind === 'tx') {
    const r = node.row
    return (
      <li className="flex flex-wrap items-center gap-2 py-0.5 pl-6">
        <Box
          state={selected.has(r.id) ? 'checked' : 'unchecked'}
          label={`Seleziona ${typeLabel(r.type)} di ${formatCurrency(r.amount)}, ${r.category}, del ${isoToIt(r.date)}${
            r.overlap ? ', possibile doppione' : ''
          }`}
          onToggle={() => onToggleIds([r.id])}
          onKeyDown={(e) => onKeyNav(e, node)}
        />
        <span aria-hidden="true" className="tabular-nums">
          {typeLabel(r.type)} {formatCurrency(r.amount)}
        </span>
        <span aria-hidden="true" className="break-words text-muted-foreground">
          {r.category}
        </span>
        {r.overlap ? (
          <span className="rounded border border-warning bg-warning/15 px-1 text-xs text-foreground">
            possibile doppione
          </span>
        ) : null}
      </li>
    )
  }
  const open = expanded.has(node.key)
  const state = checkState(node.ids, selected)
  const n = node.count
  return (
    <li>
      <div className="flex items-center gap-2 py-0.5">
        <button
          type="button"
          aria-expanded={open}
          aria-label={`${open ? 'Chiudi' : 'Apri'} ${node.label}`}
          onClick={() => onToggleExpand(node.key)}
          className="h-4 w-4 shrink-0 rounded text-xs leading-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
        >
          <span aria-hidden="true">{open ? '▾' : '▸'}</span>
        </button>
        <Box
          state={state}
          label={`Seleziona ${node.label}, ${n} ${n === 1 ? 'transazione' : 'transazioni'}`}
          onToggle={() => onToggleIds(node.ids)}
          onKeyDown={(e) => onKeyNav(e, node)}
        />
        <span aria-hidden="true">{node.label}</span>
        <span aria-hidden="true" className="text-xs text-muted-foreground">
          ({node.ids.filter((id) => selected.has(id)).length}/{n})
        </span>
      </div>
      {open ? (
        <ul className="ml-4 border-l pl-2">
          {node.children.map((c) => (
            <Node key={c.key} {...props} node={c} />
          ))}
        </ul>
      ) : null}
    </li>
  )
}

export function SelectionTree({ rows, selected, onChange, overlapSource }: {
  rows: SelectableRow[]
  selected: Set<string>
  onChange: (next: Set<string>) => void
  /** Fonte dei possibili doppioni: "My Finance" o "master sheet". */
  overlapSource: string
}) {
  const tree = useMemo(() => buildTree(rows), [rows])
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const container = useRef<HTMLDivElement>(null)
  const totals = selectionTotals(rows, selected)
  const overlapsTotal = useMemo(() => rows.filter((r) => r.overlap).length, [rows])

  const toggleExpand = (key: string) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (!next.delete(key)) next.add(key)
      return next
    })

  const onKeyNav = (e: KeyboardEvent<HTMLButtonElement>, node: GroupNode | TxLeaf) => {
    const items = Array.from(container.current?.querySelectorAll<HTMLElement>('[data-tree-item]') ?? [])
    const i = items.indexOf(e.currentTarget)
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      items[i + (e.key === 'ArrowDown' ? 1 : -1)]?.focus()
    } else if (node.kind !== 'tx') {
      const open = expanded.has(node.key)
      if (e.key === 'Enter' || (e.key === 'ArrowRight' && !open) || (e.key === 'ArrowLeft' && open)) {
        e.preventDefault()
        toggleExpand(node.key)
      }
    }
    // Spazio: comportamento nativo del <button> (click -> toggle).
  }

  const shortcut = (s: Shortcut) => onChange(shortcutSelection(rows, s))

  return (
    <div className="space-y-2" ref={container}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium">Seleziona:</span>
        <Button type="button" size="sm" variant="outline" onClick={() => shortcut('all')}>
          Tutto
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={() => shortcut('expense')}>
          Solo spese
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={() => shortcut('income')}>
          Solo entrate
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={() => onChange(new Set())}>
          Nessuna
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Le scorciatoie non includono i possibili doppioni. Spuntare un anno, un mese o un giorno seleziona anche i
        possibili doppioni che contiene.
      </p>
      <div aria-live="polite" className="rounded border bg-muted/40 p-2 text-sm">
        <p className="font-medium">
          Selezionate {totals.rows} di {totals.total} transazioni
        </p>
        <p className="tabular-nums">
          Spese: {totals.expenses} ({formatCurrency(totals.expenseAmount)}) · Entrate: {totals.incomes} (
          {formatCurrency(totals.incomeAmount)})
        </p>
        {overlapsTotal > 0 ? (
          <p>
            Possibili doppioni da {overlapSource}: esclusi dalla selezione di default; selezionati ora:{' '}
            {totals.overlaps} di {overlapsTotal}
          </p>
        ) : null}
      </div>
      <ul className="max-h-96 overflow-auto rounded border p-2 text-sm" aria-label="Transazioni per anno, mese e giorno">
        {tree.map((n) => (
          <Node
            key={n.key}
            node={n}
            selected={selected}
            expanded={expanded}
            onToggleExpand={toggleExpand}
            onToggleIds={(ids) => onChange(toggleIds(ids, selected))}
            onKeyNav={onKeyNav}
          />
        ))}
      </ul>
    </div>
  )
}
