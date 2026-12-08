// frontend/src/components/import/SelectionTree.tsx
//
// Selezione granulare delle transazioni da importare (ADR-0043 p.16), condivisa dai due import.
// Albero Anno > Mese > Giorno > transazioni, chiuso di default: i figli sono montati solo se il nodo e' aperto.
// Pattern WAI-ARIA "tree": `ul[role=tree]` > `li[role=treeitem]` (`aria-checked` true|false|"mixed", `aria-expanded`
// solo sui gruppi) > `ul[role=group]`. Il nome accessibile sta sul treeitem (`aria-label`).
// Roving tabindex: un solo tab stop (il nodo attivo, tabIndex=0; gli altri -1). Tastiera sul treeitem:
//   Freccia giu'/su  nodo visibile successivo/precedente     Home/Fine  primo/ultimo nodo visibile
//   Freccia destra   apre un gruppo chiuso, se aperto va al primo figlio
//   Freccia sinistra chiude un gruppo aperto, altrimenti va al genitore
//   Spazio o Invio   spunta/deseleziona il nodo (gruppi e foglie); non apre ne' chiude
// Il triangolo ▸/▾ e la casella restano controlli a puntatore (non tab stop); click sulla riga = nodo attivo.
import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { formatCurrency } from '@/lib/format'
import {
  buildTree,
  checkState,
  selectionTotals,
  shortcutSelection,
  toggleIds,
  visibleNodes,
  type CheckState,
  type GroupNode,
  type SelectableRow,
  type Shortcut,
  type TxLeaf,
} from '@/lib/selection-tree'

type TreeNode = GroupNode | TxLeaf

const typeLabel = (t: SelectableRow['type']) => (t === 'expense' ? 'spesa' : 'entrata')
const isoToIt = (iso: string) => iso.split('-').reverse().join('/')

// Il focus e' sul <li>: l'anello si disegna solo sulla riga (primo <div> figlio), non sull'intero sottoalbero.
const itemFocus =
  'focus-visible:outline-none [&:focus-visible>div]:outline [&:focus-visible>div]:outline-2 [&:focus-visible>div]:outline-offset-2 [&:focus-visible>div]:outline-ring [&:focus-visible>div]:rounded'

/** Casella solo visiva (la semantica sta sul treeitem), in un'area cliccabile di 24x24 px. */
function Box({ state, onToggle }: { state: CheckState; onToggle: () => void }) {
  return (
    <span
      aria-hidden="true"
      onClick={onToggle}
      className="flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center"
    >
      <span
        className={`flex h-4 w-4 items-center justify-center rounded border text-[10px] leading-none ${
          state === 'unchecked'
            ? 'border-input bg-background'
            : 'border-primary bg-primary text-primary-foreground'
        }`}
      >
        {state === 'checked' ? '✓' : state === 'mixed' ? '–' : ''}
      </span>
    </span>
  )
}

interface NodeProps {
  node: TreeNode
  selected: Set<string>
  expanded: Set<string>
  activeKey: string | null
  onToggleExpand: (key: string) => void
  onToggleIds: (ids: string[]) => void
  onActivate: (key: string) => void
  onKeyNav: (e: KeyboardEvent<HTMLElement>, node: TreeNode) => void
  registerItem: (key: string, el: HTMLElement | null) => void
}

function Node(props: NodeProps) {
  const { node, selected, expanded, activeKey, onToggleExpand, onToggleIds, onActivate, onKeyNav, registerItem } =
    props
  const common = {
    tabIndex: node.key === activeKey ? 0 : -1,
    ref: (el: HTMLLIElement | null) => {
      registerItem(node.key, el)
    },
    onKeyDown: (e: KeyboardEvent<HTMLElement>) => {
      if (e.target === e.currentTarget) onKeyNav(e, node)
    },
  }
  if (node.kind === 'tx') {
    const r = node.row
    const checked = selected.has(r.id)
    return (
      <li
        {...common}
        role="treeitem"
        aria-checked={checked}
        aria-label={`Seleziona ${typeLabel(r.type)} di ${formatCurrency(r.amount)}, ${r.category}, del ${isoToIt(r.date)}${
          r.overlap ? ', possibile doppione' : ''
        }`}
        className={itemFocus}
      >
        <div
          className="flex min-h-6 flex-wrap items-center gap-2 pl-6"
          onClick={() => onActivate(node.key)}
        >
          <Box state={checked ? 'checked' : 'unchecked'} onToggle={() => onToggleIds([r.id])} />
          <span aria-hidden="true" className="tabular-nums">
            {typeLabel(r.type)} {formatCurrency(r.amount)}
          </span>
          <span aria-hidden="true" className="break-words text-muted-foreground">
            {r.category}
          </span>
          {r.overlap ? (
            <span
              aria-hidden="true"
              className="rounded border border-warning bg-warning/15 px-1 text-xs text-foreground"
            >
              possibile doppione
            </span>
          ) : null}
        </div>
      </li>
    )
  }
  const open = expanded.has(node.key)
  const state = checkState(node.ids, selected)
  const n = node.count
  let kids: ReactNode = null
  if (open) {
    kids = (
      <ul role="group" className="ml-4 border-l pl-2">
        {node.children.map((c) => (
          <Node key={c.key} {...props} node={c} />
        ))}
      </ul>
    )
  }
  return (
    <li
      {...common}
      role="treeitem"
      aria-expanded={open}
      aria-checked={state === 'mixed' ? 'mixed' : state === 'checked'}
      aria-label={`Seleziona ${node.label}, ${n} ${n === 1 ? 'transazione' : 'transazioni'}`}
      className={itemFocus}
    >
      <div className="flex min-h-6 items-center gap-2" onClick={() => onActivate(node.key)}>
        <span
          aria-hidden="true"
          onClick={(e) => {
            e.stopPropagation()
            onToggleExpand(node.key)
            onActivate(node.key)
          }}
          className="flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center text-xs leading-none"
        >
          {open ? '▾' : '▸'}
        </span>
        <Box state={state} onToggle={() => onToggleIds(node.ids)} />
        <span aria-hidden="true">{node.label}</span>
        <span aria-hidden="true" className="text-xs text-muted-foreground">
          ({node.ids.filter((id) => selected.has(id)).length}/{n})
        </span>
      </div>
      {kids}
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
  const [activeRaw, setActiveRaw] = useState<string | null>(null)
  const items = useRef(new Map<string, HTMLElement>())
  const totals = selectionTotals(rows, selected)
  const overlapsTotal = useMemo(() => rows.filter((r) => r.overlap).length, [rows])

  const parents = useMemo(() => {
    const m = new Map<string, string | null>()
    const walk = (nodes: TreeNode[], parent: string | null) => {
      for (const nd of nodes) {
        m.set(nd.key, parent)
        if (nd.kind !== 'tx') walk(nd.children, nd.key)
      }
    }
    walk(tree, null)
    return m
  }, [tree])

  const visible = useMemo(() => visibleNodes(tree, expanded), [tree, expanded])

  // Nodo attivo effettivo: se quello scelto non e' piu' visibile (gruppo chiuso) ripiega sul genitore.
  let activeKey: string | null = activeRaw
  const visibleKeys = new Set(visible.map((v) => v.key))
  while (activeKey !== null && !visibleKeys.has(activeKey)) activeKey = parents.get(activeKey) ?? null
  if (activeKey === null) activeKey = visible[0]?.key ?? null

  const toggleExpand = (key: string) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (!next.delete(key)) next.add(key)
      return next
    })

  const registerItem = (key: string, el: HTMLElement | null) => {
    if (el) items.current.set(key, el)
    else items.current.delete(key)
  }

  const activate = (key: string) => {
    setActiveRaw(key)
    items.current.get(key)?.focus()
  }

  const toggleNode = (node: TreeNode) =>
    onChange(toggleIds(node.kind === 'tx' ? [node.row.id] : node.ids, selected))

  const onKeyNav = (e: KeyboardEvent<HTMLElement>, node: TreeNode) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return
    const i = visible.findIndex((v) => v.key === node.key)
    const go = (target: string | null | undefined) => {
      if (target != null) activate(target)
    }
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault()
        go(visible[i + 1]?.key)
        break
      case 'ArrowUp':
        e.preventDefault()
        go(visible[i - 1]?.key)
        break
      case 'Home':
        e.preventDefault()
        go(visible[0]?.key)
        break
      case 'End':
        e.preventDefault()
        go(visible[visible.length - 1]?.key)
        break
      case 'ArrowRight':
        e.preventDefault()
        if (node.kind !== 'tx') {
          if (!expanded.has(node.key)) toggleExpand(node.key)
          else go(node.children[0]?.key)
        }
        break
      case 'ArrowLeft':
        e.preventDefault()
        if (node.kind !== 'tx' && expanded.has(node.key)) toggleExpand(node.key)
        else go(parents.get(node.key))
        break
      case ' ':
      case 'Enter':
        e.preventDefault()
        toggleNode(node)
        break
    }
  }

  const shortcut = (s: Shortcut) => onChange(shortcutSelection(rows, s))

  return (
    <div className="space-y-2">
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
        possibili doppioni che contiene. Nell&apos;albero: frecce per spostarsi, destra/sinistra per aprire e
        chiudere, Spazio o Invio per spuntare.
      </p>
      <div className="rounded border bg-muted/40 p-2 text-sm">
        <p className="font-medium" aria-live="polite">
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
      <ul
        role="tree"
        className="max-h-96 overflow-auto rounded border p-2 text-sm"
        aria-label="Transazioni per anno, mese e giorno"
      >
        {tree.map((n) => (
          <Node
            key={n.key}
            node={n}
            selected={selected}
            expanded={expanded}
            activeKey={activeKey}
            onToggleExpand={toggleExpand}
            onToggleIds={(ids) => onChange(toggleIds(ids, selected))}
            onActivate={activate}
            onKeyNav={onKeyNav}
            registerItem={registerItem}
          />
        ))}
      </ul>
    </div>
  )
}
