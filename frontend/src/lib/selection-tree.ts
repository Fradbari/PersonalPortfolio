// frontend/src/lib/selection-tree.ts
//
// Logica pura della selezione granulare degli import (ADR-0043 p.16): albero Anno > Mese > Giorno >
// transazioni costruito da `selectable_rows`, stato di selezione = Set<id>, stato tri-stato dei nodi,
// scorciatoie e totali. Nessun React, nessun colore.

export interface SelectableRow {
  id: string
  date: string // "YYYY-MM-DD"
  type: 'income' | 'expense'
  amount: number
  category: string
  overlap: boolean
}

export type CheckState = 'checked' | 'unchecked' | 'mixed'

export interface TxLeaf {
  kind: 'tx'
  key: string
  row: SelectableRow
}

export interface GroupNode {
  kind: 'year' | 'month' | 'day'
  key: string // "2091", "2091-03", "2091-03-14"
  label: string
  count: number
  ids: string[] // tutti i discendenti (doppioni inclusi)
  children: (GroupNode | TxLeaf)[]
}

const MONTHS = [
  'gennaio',
  'febbraio',
  'marzo',
  'aprile',
  'maggio',
  'giugno',
  'luglio',
  'agosto',
  'settembre',
  'ottobre',
  'novembre',
  'dicembre',
]

const cents = (n: number) => Math.round(n * 100) / 100

/** Costruisce l'albero; le righe vanno in ordine di data (come le manda il backend), ma si riordina comunque. */
export function buildTree(rows: SelectableRow[]): GroupNode[] {
  const sorted = [...rows].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))
  const years: GroupNode[] = []
  const index = new Map<string, GroupNode>()

  const group = (kind: GroupNode['kind'], key: string, label: string, parent: GroupNode[] ): GroupNode => {
    let node = index.get(key)
    if (!node) {
      node = { kind, key, label, count: 0, ids: [], children: [] }
      index.set(key, node)
      parent.push(node)
    }
    return node
  }

  for (const row of sorted) {
    const [y, m, d] = row.date.split('-')
    const ymKey = `${y}-${m}`
    const yearNode = group('year', y, y, years)
    const monthNode = group('month', ymKey, `${MONTHS[Number(m) - 1] ?? m} ${y}`, yearNode.children as GroupNode[])
    const dayNode = group('day', row.date, `${d}/${m}/${y}`, monthNode.children as GroupNode[])
    dayNode.children.push({ kind: 'tx', key: row.id, row })
    for (const node of [yearNode, monthNode, dayNode]) {
      node.count += 1
      node.ids.push(row.id)
    }
  }
  return years
}

/** Selezione di default: le righe che non sono possibili doppioni. */
export function defaultSelection(rows: SelectableRow[]): Set<string> {
  return new Set(rows.filter((r) => !r.overlap).map((r) => r.id))
}

export function checkState(ids: string[], selected: Set<string>): CheckState {
  let n = 0
  for (const id of ids) if (selected.has(id)) n += 1
  if (n === 0) return 'unchecked'
  return n === ids.length ? 'checked' : 'mixed'
}

/** Toggle di un nodo: se tutto selezionato deseleziona i discendenti, altrimenti li seleziona tutti
 * (mixed -> checked). Doppioni inclusi. Restituisce un nuovo Set. */
export function toggleIds(ids: string[], selected: Set<string>): Set<string> {
  const next = new Set(selected)
  if (checkState(ids, selected) === 'checked') for (const id of ids) next.delete(id)
  else for (const id of ids) next.add(id)
  return next
}

export type Shortcut = 'all' | 'expense' | 'income'

/** Scorciatoie: sostituiscono la selezione e non includono mai i possibili doppioni. */
export function shortcutSelection(rows: SelectableRow[], shortcut: Shortcut): Set<string> {
  return new Set(
    rows.filter((r) => !r.overlap && (shortcut === 'all' || r.type === shortcut)).map((r) => r.id),
  )
}

export interface SelectionTotals {
  rows: number
  total: number
  expenses: number // numero di righe di tipo spesa
  incomes: number // numero di righe di tipo entrata
  expenseAmount: number
  incomeAmount: number
  amount: number // somma degli importi (spese + entrate)
  overlaps: number // possibili doppioni selezionati
}

export function selectionTotals(rows: SelectableRow[], selected: Set<string>): SelectionTotals {
  const t: SelectionTotals = {
    rows: 0,
    total: rows.length,
    expenses: 0,
    incomes: 0,
    expenseAmount: 0,
    incomeAmount: 0,
    amount: 0,
    overlaps: 0,
  }
  for (const r of rows) {
    if (!selected.has(r.id)) continue
    t.rows += 1
    if (r.type === 'expense') {
      t.expenses += 1
      t.expenseAmount += r.amount
    } else {
      t.incomes += 1
      t.incomeAmount += r.amount
    }
    if (r.overlap) t.overlaps += 1
  }
  t.expenseAmount = cents(t.expenseAmount)
  t.incomeAmount = cents(t.incomeAmount)
  t.amount = cents(t.expenseAmount + t.incomeAmount)
  return t
}

/** Elenco piatto di nodi visibili (per la navigazione con le frecce): espansi = chiavi aperte. */
export function visibleNodes(tree: GroupNode[], expanded: Set<string>): (GroupNode | TxLeaf)[] {
  const out: (GroupNode | TxLeaf)[] = []
  const walk = (nodes: (GroupNode | TxLeaf)[]) => {
    for (const n of nodes) {
      out.push(n)
      if (n.kind !== 'tx' && expanded.has(n.key)) walk(n.children)
    }
  }
  walk(tree)
  return out
}
