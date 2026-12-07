// frontend/src/lib/aggregate-by-year.ts
//
// Funzioni PURE per il Cash flow annuale (vista "Tutto" della dashboard,
// ADR-0043). Nessun import (solo tipi): il file e' eseguibile con
// `node --experimental-strip-types` per l'auto-verifica fuori dal bundle.
//
// Convenzione dei segni = quella di `GET /insights/panels` (services/insights.py):
// `income` e `expense` sono entrambi >= 0 (somme per tipo), `net = income - expense`.

export interface MonthlyCashFlowPoint {
  year_month: string
  income: number
  expense: number
  net: number
}

export interface YearlyCashFlowPoint {
  year: string
  income: number
  expense: number
  net: number
}

const YEAR_MONTH = /^(\d{4})-\d{2}$/

/** Somma i punti mensili per anno. L'anno e' la parte `YYYY` della chiave
 * `YYYY-MM` (nessun `Date`, nessun fuso). Le somme sono fatte in centesimi
 * interi e divise una sola volta alla fine: nessuna deriva float. Chiavi non
 * conformi a `YYYY-MM` sono ignorate. Output ordinato per anno crescente;
 * lista vuota -> lista vuota (nessun anno inventato). */
export function aggregateByYear(points: readonly MonthlyCashFlowPoint[]): YearlyCashFlowPoint[] {
  const cents = new Map<string, { income: number; expense: number; net: number }>()
  for (const p of points) {
    const match = YEAR_MONTH.exec(p.year_month)
    if (!match) continue
    const year = match[1]
    const acc = cents.get(year) ?? { income: 0, expense: 0, net: 0 }
    acc.income += Math.round(p.income * 100)
    acc.expense += Math.round(p.expense * 100)
    acc.net += Math.round(p.net * 100)
    cents.set(year, acc)
  }
  return [...cents.entries()]
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([year, c]) => ({
      year,
      income: c.income / 100,
      expense: c.expense / 100,
      net: c.net / 100,
    }))
}

/** Dominio Y `[min, max]` calcolato sui dati: include sempre lo zero. Il passo
 * e' "bello" (1, 2 o 5 x 10^k, il maggiore <= span/5); min e max sono
 * arrotondati separatamente a quel passo. Margine del 5% dello span solo in
 * alto (e solo se il massimo e' > 0); in basso si scende solo se il minimo e'
 * < 0, altrimenti resta 0. Lista vuota -> `[0, 1]`. */
export function cashFlowDomain(
  points: readonly { income: number; expense: number; net: number }[],
): [number, number] {
  let lo = 0
  let hi = 0
  for (const p of points) {
    lo = Math.min(lo, p.income, p.expense, p.net)
    hi = Math.max(hi, p.income, p.expense, p.net)
  }
  if (lo === 0 && hi === 0) return [0, 1]
  const span = hi - lo
  const raw = span / 5
  const base = Math.pow(10, Math.floor(Math.log10(raw)))
  const f = raw / base
  const step = (f >= 5 ? 5 : f >= 2 ? 2 : 1) * base
  const top = hi > 0 ? hi + span * 0.05 : 0
  return [lo < 0 ? Math.floor(lo / step) * step : 0, Math.ceil(top / step) * step]
}
