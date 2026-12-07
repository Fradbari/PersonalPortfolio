// frontend/src/lib/month-over-month.ts
//
// Logica pura del pannello "Confronto mese su mese" (ADR-0030 p.5, ADR-0042 p.10): nessun React, nessun
// colore. `MonthOverMonthPanel` e' solo vista. Delta € e delta % si calcolano qui dalle somme: il contratto
// di `/insights/panels` non cambia (il suo `delta_pct` e' null con mese precedente a 0, non distingue i casi).

export interface MomData {
  current: Record<string, number>
  previous: Record<string, number>
}

/** `new` = precedente 0 e corrente > 0; `cleared` = corrente 0 e precedente > 0 (spesa azzerata, -100%). */
export type MomKind = 'new' | 'cleared' | 'change'

export interface MomRow {
  key: string
  label: string
  current: number
  previous: number
  delta: number
  /** null solo per `new` (divisione per zero: il pannello mostra "nuova", mai "n/d"). */
  deltaPct: number | null
  kind: MomKind
  isOther: boolean
}

export interface MomResult {
  /** Tutte le categorie con almeno un importo, per max(corrente, precedente) decrescente. */
  all: MomRow[]
  /** Top N + riga aggregata "Altre categorie (n)" (assente se le categorie sono <= N). */
  collapsed: MomRow[]
  /** Categorie nascoste da `collapsed`; > 0 = il pannello offre "Mostra tutte". */
  hiddenCount: number
  /** Massimo fra gli importi delle righe di `all` e di `collapsed`: scala comune delle mini-barre. */
  max: number
}

const round2 = (n: number) => Math.round(n * 100) / 100

function makeRow(key: string, label: string, current: number, previous: number, isOther: boolean): MomRow {
  const cur = round2(current)
  const prev = round2(previous)
  const kind: MomKind = prev === 0 && cur > 0 ? 'new' : cur === 0 && prev > 0 ? 'cleared' : 'change'
  return {
    key,
    label,
    current: cur,
    previous: prev,
    delta: round2(cur - prev),
    deltaPct: prev > 0 ? Math.round(((cur - prev) / prev) * 1000) / 10 : null,
    kind,
    isOther,
  }
}

export function buildMomRows(data: MomData, topN = 8): MomResult {
  const names = new Set([...Object.keys(data.current), ...Object.keys(data.previous)])
  const all = [...names]
    .map((name) => makeRow(`cat:${name}`, name, data.current[name] ?? 0, data.previous[name] ?? 0, false))
    .filter((row) => row.current !== 0 || row.previous !== 0) // entrambe a zero: niente da confrontare
    .sort((a, b) => Math.max(b.current, b.previous) - Math.max(a.current, a.previous) || a.label.localeCompare(b.label))

  const rest = all.slice(topN)
  const collapsed = all.slice(0, topN)
  if (rest.length > 0) {
    const sum = (pick: (row: MomRow) => number) => rest.reduce((acc, row) => acc + pick(row), 0)
    // Etichetta e chiave diverse da una categoria reale "Altro" (che resta una riga normale).
    collapsed.push(makeRow('other', `Altre categorie (${rest.length})`, sum((r) => r.current), sum((r) => r.previous), true))
  }
  const max = Math.max(0, ...all.concat(collapsed).flatMap((row) => [row.current, row.previous]))
  return { all, collapsed, hiddenCount: rest.length, max }
}
