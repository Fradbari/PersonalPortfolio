import { useMutation } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import {
  Bullets,
  Card,
  ConfirmDialog,
  ErrorAlert,
  Facts,
  QuadratureDetails,
  Requirements,
  TextDetails,
  type QuadratureRow,
  type SkippedRow,
  type Totals,
} from '@/components/import/ImportParts'
import { SelectionTree } from '@/components/import/SelectionTree'
import { Button } from '@/components/ui/button'
import { uploadFile } from '@/lib/api'
import { formatCurrency, formatYearMonth } from '@/lib/format'
import { defaultSelection, selectionTotals, type SelectableRow } from '@/lib/selection-tree'

interface MyFinanceTest {
  ok: boolean
  reasons: string[]
  warnings: string[]
  months: string[]
  month: string | null
  totals: Totals
  new_totals: Totals
  overlap_totals: Totals
  rows: { valid: number; new: number; duplicates: number; invalid: number; overlaps: number; would_import: number }
  unmapped_categories_count: number
  selectable_rows: SelectableRow[]
}

interface MyFinanceResult {
  imported: number
  skipped_duplicates: number
  skipped_invalid_rows: number
  master_sheet_overlaps_excluded: number
  ignored_ids: number
  not_selected?: number
  selected_overlaps_written: number
  pending_categories: string[]
}

interface CommitArgs {
  upload: File
  ids: string[]
}

/** Campo form `selected_ids`: array JSON degli id selezionati (ADR-0043 p.16). */
const selectionFields = (ids: string[]) => ({ selected_ids: JSON.stringify(ids) })

function SelectedOverlaps({ count }: { count: number }) {
  if (!count || count <= 0) return null
  return (
    <p className="rounded border border-warning bg-warning/15 p-2 text-foreground">
      {count} {count === 1 ? 'riga scritta risulta' : 'righe scritte risultano'} possibil{count === 1 ? 'e doppione' : 'i doppioni'}{' '}
      dell'altra fonte, selezionat{count === 1 ? 'a' : 'e'} da te.
    </p>
  )
}

function NotSelected({ count }: { count?: number }) {
  if (!count || count <= 0) return null
  return (
    <p className="text-muted-foreground">
      {count} {count === 1 ? 'transazione nuova non selezionata, non importata' : 'transazioni nuove non selezionate, non importate'}.
    </p>
  )
}

function IgnoredIds({ count }: { count: number }) {
  if (count <= 0) return null
  return (
    <p className="text-muted-foreground">
      {count} {count === 1 ? 'transazione selezionata non è stata importata' : 'transazioni selezionate non sono state importate'}{' '}
      (già presenti nel frattempo o non più valide).
    </p>
  )
}

// Fogli-anno non letti (ADR-0043): "anno precedente al minimo" o "formato non riconosciuto".
interface IgnoredSheet {
  name: string
  reason: string
}

// `would_import` / `new_totals` = cio' che il commit scrive di default (nuove senza i possibili doppioni da My
// Finance); `skipped_duplicates` = gia' presenti; `new_rows` = nuove (= `would_import` + `my_finance_overlaps`).
interface HistoricalDryRun {
  ok: boolean
  reasons: string[]
  period: { from: string; to: string } | null
  totals: Totals
  new_totals: Totals
  would_import: number
  skipped_duplicates: number
  new_rows: number
  my_finance_overlaps: number
  overlap_totals: Totals
  selectable_rows: SelectableRow[]
  skipped_rows: SkippedRow[]
  pending_categories: string[]
  monthly_quadrature: QuadratureRow[]
  sheets: {
    name: string
    rows: number
    would_import: number
    totals: Totals
    new_totals: Totals
    skipped_duplicates: number
    new_rows: number
    my_finance_overlaps: number
    overlap_totals: Totals
  }[]
  ignored_sheets: IgnoredSheet[]
}

interface HistoricalCommit {
  imported: number
  skipped_duplicates: number
  my_finance_overlaps_excluded: number
  ignored_ids: number
  not_selected?: number
  selected_overlaps_written: number
  skipped_rows: SkippedRow[]
  pending_categories: string[]
  monthly_quadrature: QuadratureRow[]
  sheets: { name: string; imported: number; skipped_duplicates: number; my_finance_overlaps_excluded: number }[]
  ignored_sheets: IgnoredSheet[]
}

// Un esito vale solo per il file con cui e' stato ottenuto: "Importa" e "Commit" si sbloccano se `file`
// e' lo stesso oggetto `File` scelto adesso (un file ri-selezionato e' un oggetto nuovo). `upload` e' la copia
// in memoria dei byte testati: un `File` punta al disco, e un file risalvato dopo il Test cambierebbe contenuto.
interface Tested<T> {
  file: File
  upload: File
  result: T
}

/** Legge i byte del file una volta sola e invia quella copia: Test e import/commit vedono gli stessi byte. */
async function testUpload<T>(path: string, f: File): Promise<{ upload: File; result: T }> {
  let upload: File
  try {
    upload = new File([await f.arrayBuffer()], f.name, { type: f.type })
  } catch {
    throw new Error('Impossibile leggere il file: riselezionalo e ripeti il test.')
  }
  return { upload, result: await uploadFile<T>(path, upload) }
}

const isoToIt = (iso: string) => iso.split('-').reverse().join('/')
const skippedLines = (rows: SkippedRow[]) =>
  rows.map((r) => `${r.sheet ? `foglio ${r.sheet}, ` : ''}riga ${r.row_number}: ${r.reason}`)
const ignoredLines = (sheets: IgnoredSheet[]) => sheets.map((s) => `${s.name}: ${s.reason}`)

function PendingCategories({ names, preview = false }: { names: string[]; preview?: boolean }) {
  if (names.length === 0) return null
  // Dry-run storico: legge il DB vivo in sola lettura (hash per riconoscere le righe gia' presenti), non scrive
  // nulla e non legge CategoryMap; nessuna coda reale: l'elenco e' solo "categorie nel file".
  if (preview) {
    return (
      <>
        <TextDetails title="Categorie presenti nel file" lines={names} />
        <p className="text-muted-foreground">
          Il dry-run non conosce le associazioni già salvate: dopo il commit le categorie ancora senza associazione
          compaiono in «Categorie in sospeso».
        </p>
      </>
    )
  }
  return (
    <>
      <TextDetails title="Categorie da associare" lines={names} />
      <p className="text-muted-foreground">Associale da «Categorie in sospeso»: finché non lo fai restano senza categoria.</p>
    </>
  )
}

function MyFinanceTestCard({ r }: { r: MyFinanceTest }) {
  if (!r.ok) {
    return (
      <Card tone="ko" title="Test non superato">
        <Bullets items={r.reasons} />
      </Card>
    )
  }
  return (
    <Card tone="ok" title="Test superato">
      <Facts
        items={[
          ['Mese', r.month ? formatYearMonth(r.month) : `più mesi (${r.months.join(', ')})`],
          ['Righe valide nel file', r.rows.valid],
          ['Righe nuove', r.rows.new],
          ['Righe già presenti', r.rows.duplicates],
          ['Possibili doppioni da master sheet (esclusi dalla selezione)', r.rows.overlaps],
          ['Righe non valide, scartate', r.rows.invalid],
          ['Spese nel file', formatCurrency(r.totals.expense)],
          ['Entrate nel file', formatCurrency(r.totals.income)],
          ['Spese aggiunte di default', formatCurrency(r.new_totals.expense)],
          ['Entrate aggiunte di default', formatCurrency(r.new_totals.income)],
          ['Categorie da associare', r.unmapped_categories_count],
        ]}
      />
      {r.warnings.length > 0 ? (
        <div className="rounded border border-warning bg-warning/15 p-2 text-foreground">
          <Bullets items={r.warnings} />
        </div>
      ) : null}
      <p className="text-muted-foreground">Il risultato è una fotografia: l'import reale resta l'autorità.</p>
    </Card>
  )
}

interface SectionProps {
  writing: boolean
  setWriting: (v: boolean) => void
  /** Cambia dopo ogni commit riuscito di QUALSIASI sezione: i dry-run fatti prima non valgono piu'. */
  version: number
  onCommitted: () => void
}

function MyFinanceSection({ writing, setWriting, version, onCommitted }: SectionProps) {
  const [file, setFile] = useState<File | null>(null)
  const [tested, setTested] = useState<Tested<MyFinanceTest> | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())

  useEffect(() => {
    setTested(null)
    setSelected(new Set())
  }, [version])

  const testMutation = useMutation<{ upload: File; result: MyFinanceTest }, Error, File>({
    mutationFn: (f) => testUpload<MyFinanceTest>('/import/my-finance/dry-run', f),
    onSuccess: (data, f) => {
      setTested({ file: f, ...data })
      setSelected(defaultSelection(data.result.selectable_rows ?? []))
    },
  })
  const importMutation = useMutation<MyFinanceResult, Error, CommitArgs>({
    mutationFn: ({ upload, ids }) => uploadFile<MyFinanceResult>('/import/my-finance', upload, selectionFields(ids)),
    onMutate: () => setWriting(true),
    onSuccess: onCommitted, // un nuovo import richiede un nuovo Test (in entrambe le sezioni)
    onSettled: () => {
      setWriting(false)
      setDialogOpen(false)
    },
  })

  const busy = testMutation.isPending || importMutation.isPending
  const rowsAvailable = tested?.result.selectable_rows ?? []
  const sel = selectionTotals(rowsAvailable, selected)
  const ready =
    tested !== null && tested.file === file && tested.result.ok && rowsAvailable.length > 0 && selected.size > 0
  const hint = !file
    ? 'Scegli un file.'
    : !tested || tested.file !== file
      ? 'Esegui prima «Test import» su questo file.'
      : !tested.result.ok
        ? 'Il test non è superato: correggi il file e ripeti il test.'
        : rowsAvailable.length === 0
          ? 'Nessuna riga nuova: sono già tutte presenti.'
          : selected.size === 0
            ? 'Nessuna transazione selezionata: seleziona almeno una riga.'
            : null

  const onFileChange = (f: File | null) => {
    setFile(f)
    setTested(null)
    testMutation.reset()
    importMutation.reset()
  }

  return (
    <section aria-labelledby="mf-title">
      <h2 id="mf-title" className="mb-2 text-lg font-semibold">
        Import My Finance (mensile)
      </h2>
      <Requirements>
        <p>File .xlsx esportato da My Finance, con i fogli «Spese» ed «Entrate».</p>
        <p>
          In riga 2 di ogni foglio le colonne «Data e ora», «Categoria», «Conto», «Importo in valuta predefinita».
        </p>
        <p>Di norma un export copre un solo mese; con più mesi il test mostra un avviso.</p>
      </Requirements>
      <label htmlFor="mf-file" className="mb-1 block text-sm font-medium">
        File My Finance (.xlsx)
      </label>
      <input
        id="mf-file"
        type="file"
        accept=".xlsx"
        disabled={busy}
        onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
      />
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          disabled={!file || busy || writing}
          onClick={() => {
            if (!file) return
            importMutation.reset()
            testMutation.mutate(file)
          }}
        >
          {testMutation.isPending ? 'Test in corso…' : 'Test import'}
        </Button>
        <Button disabled={!ready || busy || writing} onClick={() => setDialogOpen(true)} aria-describedby="mf-hint">
          Importa
        </Button>
      </div>
      <p id="mf-hint" className="mt-1 text-xs text-muted-foreground">
        {ready ? '' : hint}
      </p>
      <ErrorAlert error={testMutation.error} />
      <ErrorAlert error={importMutation.error} />
      {tested && tested.file === file ? <MyFinanceTestCard r={tested.result} /> : null}
      {tested && tested.file === file && tested.result.ok && rowsAvailable.length > 0 ? (
        <SelectionTree
          rows={rowsAvailable}
          selected={selected}
          onChange={setSelected}
          overlapSource="master sheet"
        />
      ) : null}
      {importMutation.data ? (
        <Card tone="ok" title="Import completato">
          <Facts
            items={[
              ['Righe importate', importMutation.data.imported],
              ['Righe già presenti, saltate', importMutation.data.skipped_duplicates],
              ['Righe non valide, scartate', importMutation.data.skipped_invalid_rows],
              ['Possibili doppioni da master sheet non importati', importMutation.data.master_sheet_overlaps_excluded],
              ['Categorie da associare', importMutation.data.pending_categories.length],
            ]}
          />
          <IgnoredIds count={importMutation.data.ignored_ids} />
          <NotSelected count={importMutation.data.not_selected} />
          <SelectedOverlaps count={importMutation.data.selected_overlaps_written} />
          <PendingCategories names={importMutation.data.pending_categories} />
        </Card>
      ) : null}
      <ConfirmDialog
        open={dialogOpen && ready}
        onClose={() => setDialogOpen(false)}
        title={`Importare ${sel.rows} transazioni selezionate?`}
        description="L'import scrive nei dati solo le transazioni selezionate. Le righe già presenti vengono saltate."
        confirmLabel="Importa"
        busy={importMutation.isPending}
        confirmDisabled={selected.size === 0}
        onConfirm={() => {
          if (ready && tested) importMutation.mutate({ upload: tested.upload, ids: Array.from(selected) })
        }}
      >
        {tested ? (
          <Facts
            items={[
              ['Mese', tested.result.month ? formatYearMonth(tested.result.month) : tested.result.months.join(', ')],
              ['Righe selezionate', sel.rows],
              ['Spese', `${sel.expenses} (${formatCurrency(sel.expenseAmount)})`],
              ['Entrate', `${sel.incomes} (${formatCurrency(sel.incomeAmount)})`],
              ['Possibili doppioni selezionati', sel.overlaps],
            ]}
          />
        ) : null}
      </ConfirmDialog>
    </section>
  )
}

function HistoricalSection({ writing, setWriting, version, onCommitted }: SectionProps) {
  const [file, setFile] = useState<File | null>(null)
  const [tested, setTested] = useState<Tested<HistoricalDryRun> | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())

  useEffect(() => {
    setTested(null)
    setSelected(new Set())
  }, [version])

  const dryRunMutation = useMutation<{ upload: File; result: HistoricalDryRun }, Error, File>({
    mutationFn: (f) => testUpload<HistoricalDryRun>('/import/historical/dry-run', f),
    onSuccess: (data, f) => {
      setTested({ file: f, ...data })
      setSelected(defaultSelection(data.result.selectable_rows ?? []))
    },
  })
  const commitMutation = useMutation<HistoricalCommit, Error, CommitArgs>({
    mutationFn: ({ upload, ids }) =>
      uploadFile<HistoricalCommit>('/import/historical/commit', upload, selectionFields(ids)),
    onMutate: () => setWriting(true),
    onSuccess: onCommitted, // un nuovo commit richiede un nuovo dry-run (in entrambe le sezioni)
    onSettled: () => {
      setWriting(false)
      setDialogOpen(false)
    },
  })

  const busy = dryRunMutation.isPending || commitMutation.isPending
  const rowsAvailable = tested?.result.selectable_rows ?? []
  const sel = selectionTotals(rowsAvailable, selected)
  const ready =
    tested !== null && tested.file === file && tested.result.ok && rowsAvailable.length > 0 && selected.size > 0
  const hint = !file
    ? 'Scegli un file.'
    : !tested || tested.file !== file
      ? 'Esegui prima il Dry-run su questo file.'
      : !tested.result.ok
        ? 'Il dry-run non è superato: correggi il file e ripeti.'
        : rowsAvailable.length === 0
          ? 'Nessuna riga da importare.'
          : selected.size === 0
            ? 'Nessuna transazione selezionata: seleziona almeno una riga.'
            : null

  const onFileChange = (f: File | null) => {
    setFile(f)
    setTested(null)
    dryRunMutation.reset()
    commitMutation.reset()
  }
  const dry = tested && tested.file === file ? tested.result : null
  const period = dry?.period ? `${isoToIt(dry.period.from)} – ${isoToIt(dry.period.to)}` : '—'

  return (
    <section aria-labelledby="hist-title">
      <h2 id="hist-title" className="mb-2 text-lg font-semibold">
        Import storico (master sheet)
      </h2>
      <Requirements>
        <p>
          File .xlsx del master sheet, con uno o più fogli il cui nome è un anno. Si importano i fogli con nome uguale
          o successivo all'anno minimo (si cambia in Impostazioni); i fogli con nome anno precedente sono elencati
          come ignorati, gli altri fogli sono ignorati in silenzio.
        </p>
        <p>
          In riga 1 le intestazioni (colonna «Data:»), poi i marcatori dei mesi, le righe delle spese e le righe
          «Totale %» usate per la quadratura.
        </p>
        <p>
          <span className="font-medium text-foreground">Dry-run</span>: legge il file e mostra cosa verrebbe importato
          rispetto ai dati già presenti; non scrive nei tuoi dati.{' '}
          <span className="font-medium text-foreground">Commit</span>: scrive davvero nei dati, ed è sbloccato solo
          dopo un dry-run riuscito sullo stesso file.
        </p>
      </Requirements>
      <label htmlFor="hist-file" className="mb-1 block text-sm font-medium">
        File master sheet (.xlsx)
      </label>
      <input
        id="hist-file"
        type="file"
        accept=".xlsx"
        disabled={busy}
        onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
      />
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          disabled={!file || busy || writing}
          onClick={() => {
            if (!file) return
            commitMutation.reset()
            dryRunMutation.mutate(file)
          }}
        >
          {dryRunMutation.isPending ? 'Dry-run in corso…' : 'Dry-run'}
        </Button>
        <Button
          variant="destructive"
          disabled={!ready || busy || writing}
          onClick={() => setDialogOpen(true)}
          aria-describedby="hist-hint"
        >
          Commit
        </Button>
      </div>
      <p id="hist-hint" className="mt-1 text-xs text-muted-foreground">
        {ready ? '' : hint}
      </p>
      <ErrorAlert error={dryRunMutation.error} />
      <ErrorAlert error={commitMutation.error} />
      {dry && !dry.ok ? (
        <Card tone="ko" title="Dry-run non superato">
          <Bullets items={dry.reasons} />
          <TextDetails title="Fogli ignorati" lines={ignoredLines(dry.ignored_sheets)} />
        </Card>
      ) : null}
      {dry && dry.ok ? (
        <Card tone="ok" title="Dry-run superato">
          <Facts
            items={[
              ['Periodo', period],
              ['Righe valide nel file', dry.new_rows + dry.skipped_duplicates],
              ['Righe nuove', dry.new_rows],
              ['Righe già presenti', dry.skipped_duplicates],
              ['Possibili doppioni da My Finance', dry.my_finance_overlaps],
              ['Righe importate di default', dry.would_import],
              ['Spese nel file', formatCurrency(dry.totals.expense)],
              ['Entrate nel file', formatCurrency(dry.totals.income)],
              ['Spese aggiunte di default', formatCurrency(dry.new_totals.expense)],
              ['Entrate aggiunte di default', formatCurrency(dry.new_totals.income)],
              ['Categorie presenti nel file', dry.pending_categories.length],
            ]}
          />
          <Facts
            items={dry.sheets.map((s) => [
              `Foglio ${s.name}`,
              `${s.new_rows} nuove · ${s.skipped_duplicates} già presenti · ${s.my_finance_overlaps} possibili doppioni da My Finance · da importare: spese ${formatCurrency(s.new_totals.expense)}, entrate ${formatCurrency(s.new_totals.income)}`,
            ])}
          />
          <TextDetails title="Fogli ignorati" lines={ignoredLines(dry.ignored_sheets)} />
          {dry.my_finance_overlaps > 0 ? (
            <p className="rounded border border-warning bg-warning/15 p-2 text-foreground">
              I possibili doppioni da My Finance sono righe nuove con stessa data (per le entrate: stesso mese), stesso tipo e stesso importo
              di una transazione già importata da My Finance, anche se conto o categoria sono diversi. Sono escluse
              dalla selezione di default: puoi sceglierle una per una nell'albero qui sotto.
            </p>
          ) : null}
          <PendingCategories names={dry.pending_categories} preview />
          <TextDetails title="Righe saltate" lines={skippedLines(dry.skipped_rows)} />
          <QuadratureDetails rows={dry.monthly_quadrature} format={formatCurrency} />
        </Card>
      ) : null}
      {dry && dry.ok && rowsAvailable.length > 0 ? (
        <SelectionTree rows={rowsAvailable} selected={selected} onChange={setSelected} overlapSource="My Finance" />
      ) : null}
      {commitMutation.data ? (
        <Card tone="ok" title="Commit completato">
          <Facts
            items={[
              ['Righe importate', commitMutation.data.imported],
              ['Righe già presenti, saltate', commitMutation.data.skipped_duplicates],
              ['Possibili doppioni da My Finance non importati', commitMutation.data.my_finance_overlaps_excluded],
              ['Categorie da associare', commitMutation.data.pending_categories.length],
            ]}
          />
          <IgnoredIds count={commitMutation.data.ignored_ids} />
          <NotSelected count={commitMutation.data.not_selected} />
          <SelectedOverlaps count={commitMutation.data.selected_overlaps_written} />
          <Facts
            items={commitMutation.data.sheets.map((s) => [
              `Foglio ${s.name}`,
              `${s.imported} importate · ${s.skipped_duplicates} già presenti · ${s.my_finance_overlaps_excluded} esclusi (My Finance)`,
            ])}
          />
          <TextDetails title="Fogli ignorati" lines={ignoredLines(commitMutation.data.ignored_sheets)} />
          <PendingCategories names={commitMutation.data.pending_categories} />
          <TextDetails title="Righe saltate" lines={skippedLines(commitMutation.data.skipped_rows)} />
          <QuadratureDetails rows={commitMutation.data.monthly_quadrature} format={formatCurrency} />
        </Card>
      ) : null}
      <ConfirmDialog
        open={dialogOpen && ready}
        onClose={() => setDialogOpen(false)}
        title="Avviare il commit dello storico?"
        description="Il commit scrive nei dati. Le righe già presenti vengono saltate; per tornare indietro serve un restore da backup."
        confirmLabel="Commit"
        destructive
        busy={commitMutation.isPending}
        confirmDisabled={selected.size === 0}
        onConfirm={() => {
          if (ready && tested) commitMutation.mutate({ upload: tested.upload, ids: Array.from(selected) })
        }}
      >
        {tested ? (
          <Facts
            items={[
              [
                'Periodo',
                tested.result.period
                  ? `${isoToIt(tested.result.period.from)} – ${isoToIt(tested.result.period.to)}`
                  : '—',
              ],
              ['Righe selezionate', sel.rows],
              ['Spese', `${sel.expenses} (${formatCurrency(sel.expenseAmount)})`],
              ['Entrate', `${sel.incomes} (${formatCurrency(sel.incomeAmount)})`],
              ['Possibili doppioni da My Finance selezionati', sel.overlaps],
            ]}
          />
        ) : null}
      </ConfirmDialog>
    </section>
  )
}

export function Import() {
  // Le due sezioni scrivono sugli stessi dati: mentre una scrive, l'altra non puo' partire.
  const [writing, setWriting] = useState(false)
  const [version, setVersion] = useState(0)
  const onCommitted = () => setVersion((v) => v + 1)
  return (
    <div className="space-y-8">
      <MyFinanceSection writing={writing} setWriting={setWriting} version={version} onCommitted={onCommitted} />
      <HistoricalSection writing={writing} setWriting={setWriting} version={version} onCommitted={onCommitted} />
    </div>
  )
}
