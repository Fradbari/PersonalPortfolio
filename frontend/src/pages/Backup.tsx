import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { api, ApiError } from '@/lib/api'

interface BackupsResponse {
  backups: string[] // timestamp, es. "20260715_143022" — NON filename (backend/app/backup.py::list_local_backups)
}

// Contratto backend/app/drive.py::ProbeResult (ADR-0035, autenticazione OAuth utente).
// La UI mostra `outcome` e `message` cosi' come arrivano, senza logica per-esito:
// il rimedio e' gia' nel messaggio del backend. Esiti possibili: ok, auth_missing,
// auth_invalid, folder_id_missing, auth_expired, folder_not_found, permission_denied,
// api_disabled, quota_exceeded, timeout, network_error, unexpected.
interface ProbeResult {
  ok: boolean
  outcome: string
  stage: string | null
  message: string
  google_status: number | null
  google_reason: string | null
  probe_written: boolean
  probe_deleted: boolean
  orphans_removed: number
  elapsed_ms: number
}

// Contratto backend/app/routers/backup.py (POST /backup). Dopo ADR-0038 p.9 il payload non contiene
// piu' percorsi interni, ma il `timestamp` che identifica la coppia .db/.xlsx (come in `GET /backup`).
// `local_deleted`/`drive_deleted` sono liste di nomi file: la UI ne mostra solo il numero.
interface BackupNowResponse {
  timestamp: string
  row_count: number
  drive_uploaded: boolean
  drive_error: string | null
  local_deleted: string[]
  drive_deleted: string[]
}

interface LastBackup {
  at: string
  trigger: 'manual' | 'startup'
  local_ok: boolean
  drive_uploaded: boolean
  drive_outcome: string | null
  message: string | null
}

interface LastBackupResponse {
  last: LastBackup | null
}

// Contratto backend/app/routers/data.py (ADR-0038).
interface MonthPreview {
  year_month: string
  total: number
  by_type: Record<string, number>
  by_source: Record<string, number>
}

interface MonthDeleteResult {
  deleted: number
  backup_timestamp: string
}

interface ResetResult {
  deleted: Record<string, number>
  backup_timestamp: string
}

// Contratto backend/app/routers/backup.py (POST /backup/restore).
interface RestoreResult {
  restored_from: string
  migrations_applied: number
}

const RESET_PHRASE = 'AZZERA'
const DATA_KEYS = ['accounts', 'transactions', 'insights', 'categories', 'categories-pending']

const TYPE_LABELS: Record<string, string> = { expense: 'Uscite', income: 'Entrate' }
const SOURCE_LABELS: Record<string, string> = {
  my_finance: 'My Finance',
  master_sheet: 'Storico',
  manual: 'Manuale',
}

// "portfolio_backup_20260715_143022.db" -> "20260715_143022": la UI non mostra nomi di file.
const restoredTimestamp = (restoredFrom: string) =>
  restoredFrom.replace(/^portfolio_backup_/, '').replace(/\.db$/, '')

function CountList({
  title,
  counts,
  labels,
}: {
  title: string
  counts: Record<string, number>
  labels?: Record<string, string>
}) {
  const entries = Object.entries(counts)
  return (
    <div>
      <p className="font-medium">{title}</p>
      {entries.length === 0 ? (
        <p className="text-muted-foreground">—</p>
      ) : (
        <ul className="list-disc pl-5">
          {entries.map(([k, n]) => (
            <li key={k} className="break-words">
              {labels?.[k] ?? k}: {n}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

export function Backup() {
  const queryClient = useQueryClient()

  const { data, isLoading } = useQuery<BackupsResponse>({
    queryKey: ['backups'],
    queryFn: () => api.get<BackupsResponse>('/backup'),
  })

  const { data: lastData } = useQuery<LastBackupResponse>({
    queryKey: ['backup', 'last'],
    queryFn: () => api.get<LastBackupResponse>('/backup/last'),
  })
  const last = lastData?.last ?? null

  const refreshAfterBackup = () => {
    queryClient.invalidateQueries({ queryKey: ['backups'] })
    queryClient.invalidateQueries({ queryKey: ['backup', 'last'] })
  }

  const backupNowMutation = useMutation<BackupNowResponse, Error>({
    mutationFn: () => api.post<BackupNowResponse>('/backup'),
    onSuccess: refreshAfterBackup,
    onError: refreshAfterBackup,
  })
  const backupNow = backupNowMutation.data

  // Solo al click: nessuna query/effect automatica su gdrive-test.
  const driveTestMutation = useMutation<ProbeResult, Error>({
    mutationFn: () => api.post<ProbeResult>('/backup/gdrive-test'),
  })
  const probe = driveTestMutation.data
  const driveTestError = driveTestMutation.error
  const driveTestErrorText = driveTestError
    ? driveTestError instanceof ApiError && driveTestError.status === 409
      ? 'Test già in corso.'
      : 'Impossibile eseguire il test di connessione a Drive.'
    : null

  const restoreMutation = useMutation<RestoreResult, Error, string>({
    mutationFn: (filename: string) => api.post<RestoreResult>('/backup/restore', { filename, confirm: true }),
  })

  // --- Zona pericolosa (ADR-0038) ---
  const [month, setMonth] = useState('')
  const [preview, setPreview] = useState<MonthPreview | null>(null)
  const [monthDialogOpen, setMonthDialogOpen] = useState(false)
  const [resetDialogOpen, setResetDialogOpen] = useState(false)
  const [resetText, setResetText] = useState('')
  const [dangerSuccess, setDangerSuccess] = useState<string | null>(null)
  const monthAlertRef = useRef<HTMLDivElement>(null)
  const resetAlertRef = useRef<HTMLDivElement>(null)

  const refreshAfterDanger = () => {
    for (const key of DATA_KEYS) {
      queryClient.invalidateQueries({ queryKey: [key] })
    }
    refreshAfterBackup()
  }

  const previewMutation = useMutation<MonthPreview, Error, string>({
    mutationFn: (ym) => api.get<MonthPreview>(`/data/months/${ym}`),
    onSuccess: (res) => setPreview(res),
  })

  const deleteMonthMutation = useMutation<MonthDeleteResult, Error, { ym: string; expected: number }>({
    mutationFn: (vars) =>
      api.delete<MonthDeleteResult>(`/data/months/${vars.ym}`, { confirm: true, expected_count: vars.expected }),
    onSuccess: (res) => {
      setDangerSuccess(`Backup preventivo disponibile nella lista restore: ${res.backup_timestamp}`)
      setMonthDialogOpen(false)
      setPreview(null)
      refreshAfterDanger()
    },
    onError: (err) => {
      // 409: anteprima aggiornata in err.body; il dialog resta aperto con i nuovi conteggi
      // e la conferma richiede un nuovo click esplicito (expected_count = nuovo totale).
      if (err instanceof ApiError && err.status === 409 && typeof err.body === 'object' && err.body !== null) {
        const b = err.body as Partial<MonthPreview>
        if (typeof b.total === 'number' && b.year_month) {
          setPreview({
            year_month: b.year_month,
            total: b.total,
            by_type: b.by_type ?? {},
            by_source: b.by_source ?? {},
          })
        }
      }
    },
  })

  const resetMutation = useMutation<ResetResult, Error>({
    mutationFn: () => api.post<ResetResult>('/data/reset', { confirm: true, confirm_text: RESET_PHRASE }),
    onSuccess: (res) => {
      setDangerSuccess(`Backup preventivo disponibile nella lista restore: ${res.backup_timestamp}`)
      setResetDialogOpen(false)
      setResetText('')
      setPreview(null)
      refreshAfterDanger()
    },
  })

  const monthBusy = deleteMonthMutation.isPending
  const resetBusy = resetMutation.isPending
  const monthError = deleteMonthMutation.error
  const resetError = resetMutation.error

  useEffect(() => {
    if (monthError) monthAlertRef.current?.scrollIntoView({ block: 'nearest' })
  }, [monthError])
  useEffect(() => {
    if (resetError) resetAlertRef.current?.scrollIntoView({ block: 'nearest' })
  }, [resetError])

  const closeMonthDialog = () => {
    setMonthDialogOpen(false)
    deleteMonthMutation.reset()
  }
  const closeResetDialog = () => {
    setResetDialogOpen(false)
    setResetText('')
    resetMutation.reset()
  }
  const onMonthChange = (value: string) => {
    setMonth(value)
    setPreview(null)
    previewMutation.reset()
    deleteMonthMutation.reset()
  }

  return (
    <div>
      <h2 className="mb-4 text-lg font-semibold">Backup</h2>

      <div role="status" aria-live="polite" className="mb-4 rounded border p-3 text-sm">
        <p className="font-medium">Ultimo backup</p>
        {last === null ? (
          <p className="text-muted-foreground">Nessun backup in questa sessione</p>
        ) : (
          <div className="space-y-1">
            <p>
              {new Date(last.at).toLocaleString('it-IT')} —{' '}
              {last.trigger === 'startup' ? "all'avvio" : 'manuale'}
            </p>
            <p>
              Locale: {last.local_ok ? 'ok' : 'fallito'}
              {last.drive_uploaded ? ' · Drive: caricato' : ''}
            </p>
            {last.message || !last.local_ok ? (
              <p
                className={
                  last.local_ok
                    ? 'break-words rounded border border-warning bg-warning/15 p-2 text-foreground'
                    : 'break-words rounded border border-destructive bg-destructive/15 p-2 text-foreground'
                }
              >
                {last.message ?? last.drive_outcome ?? 'Backup fallito.'}
              </p>
            ) : null}
          </div>
        )}
      </div>

      <Button disabled={backupNowMutation.isPending} onClick={() => backupNowMutation.mutate()}>
        Backup ora
      </Button>
      {backupNow ? (
        <div role="status" aria-live="polite" className="mt-3 space-y-1 rounded border p-3 text-sm">
          <p className="font-medium">Backup completato</p>
          <p>Righe salvate: {backupNow.row_count}</p>
          <p>
            Locale: ok · Drive: {backupNow.drive_uploaded ? 'caricato' : 'non caricato'}
          </p>
          <p className="text-muted-foreground">
            File eliminati dalla rotazione: locale {backupNow.local_deleted.length} · Drive{' '}
            {backupNow.drive_deleted.length}
          </p>
          {backupNow.drive_error ? (
            <p className="break-words rounded border border-warning bg-warning/15 p-2 text-foreground">
              {backupNow.drive_error}
            </p>
          ) : null}
        </div>
      ) : null}

      <h3 className="mb-2 mt-6 font-semibold">Google Drive</h3>
      <Button
        variant="outline"
        disabled={driveTestMutation.isPending}
        onClick={() => driveTestMutation.mutate()}
      >
        {driveTestMutation.isPending ? 'Test in corso…' : 'Test connessione Drive'}
      </Button>
      <p className="mt-2 text-xs text-muted-foreground">
        Crea, rilegge e cancella un file di prova di pochi byte nella cartella Drive configurata. Può richiedere fino a due minuti.
      </p>
      <div role="status" aria-live="polite" className="mt-3 space-y-2 text-sm">
        {probe ? (
          <>
            <span
              className={
                probe.ok
                  ? 'inline-block rounded bg-success px-2 py-0.5 text-xs font-medium text-success-foreground'
                  : 'inline-block rounded bg-destructive px-2 py-0.5 text-xs font-medium text-destructive-foreground'
              }
            >
              {probe.ok ? 'Connessione OK' : 'Connessione fallita'}
            </span>
            <p className="break-words">{probe.message}</p>
            <p className="break-words text-xs text-muted-foreground">
              outcome: {probe.outcome}
              {probe.stage ? ` · stage: ${probe.stage}` : ''}
              {probe.google_status !== null ? ` · google_status: ${probe.google_status}` : ''}
              {probe.google_reason ? ` · google_reason: ${probe.google_reason}` : ''}
            </p>
            {probe.probe_written && !probe.probe_deleted ? (
              <p className="break-words rounded bg-warning/15 p-2 text-warning-foreground">
                Il file di prova potrebbe essere rimasto nella cartella Drive: verrà rimosso al prossimo test.
              </p>
            ) : null}
          </>
        ) : null}
        {driveTestErrorText ? (
          <p className="break-words rounded border border-destructive bg-destructive/15 p-2 text-foreground">
            {driveTestErrorText}
          </p>
        ) : null}
      </div>

      <h3 className="mb-2 mt-6 font-semibold">Backup disponibili</h3>
      {isLoading ? <p>Caricamento...</p> : null}
      <ul className="space-y-2 text-sm">
        {data?.backups.map((ts) => {
          const filename = `portfolio_backup_${ts}.db`
          return (
            <li key={ts} className="flex items-center justify-between rounded border px-3 py-2">
              <span>{ts}</span>
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <Button size="sm" variant="destructive">
                    Restore
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogTitle>Ripristinare da {ts}?</AlertDialogTitle>
                  <AlertDialogDescription>
                    Sovrascrive il DB live corrente. Operazione distruttiva e non reversibile (ADR-0018).
                  </AlertDialogDescription>
                  <div className="mt-4 flex justify-end gap-2">
                    <AlertDialogCancel asChild>
                      <Button variant="outline">Annulla</Button>
                    </AlertDialogCancel>
                    <AlertDialogAction asChild>
                      <Button variant="destructive" onClick={() => restoreMutation.mutate(filename)}>
                        Conferma restore
                      </Button>
                    </AlertDialogAction>
                  </div>
                </AlertDialogContent>
              </AlertDialog>
            </li>
          )
        })}
      </ul>
      {restoreMutation.data ? (
        <div role="status" aria-live="polite" className="mt-3 space-y-1 rounded border p-3 text-sm">
          <p className="font-medium">Restore completato</p>
          <p className="break-words">Backup ripristinato: {restoredTimestamp(restoreMutation.data.restored_from)}</p>
          <p>
            Migration applicate:{' '}
            {restoreMutation.data.migrations_applied === 0
              ? 'nessuna migration da applicare'
              : restoreMutation.data.migrations_applied}
          </p>
        </div>
      ) : null}
      {restoreMutation.error ? (
        <p className="mt-3 break-words text-destructive">{(restoreMutation.error as Error).message}</p>
      ) : null}

      <section aria-labelledby="danger-zone-title" className="mt-10 rounded border border-destructive p-4">
        <h3 id="danger-zone-title" className="mb-1 font-semibold text-destructive">
          Zona pericolosa
        </h3>
        <p className="mb-3 text-sm text-muted-foreground">
          Operazioni distruttive. Prima di ognuna viene fatto un backup locale, ripristinabile dalla lista sopra.
        </p>

        {dangerSuccess ? (
          <p role="status" className="mb-3 break-words rounded border bg-muted p-2 text-sm text-foreground">
            {dangerSuccess}
          </p>
        ) : null}

        <div className="space-y-2">
          <p className="font-medium">Elimina un mese</p>
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex flex-col gap-1">
              <label htmlFor="danger-month" className="text-sm">
                Mese
              </label>
              <input
                id="danger-month"
                type="month"
                value={month}
                onChange={(e) => onMonthChange(e.target.value)}
                className="rounded border px-2 py-1 text-sm"
              />
            </div>
            <Button
              variant="outline"
              disabled={!month || previewMutation.isPending}
              onClick={() => {
                setDangerSuccess(null)
                deleteMonthMutation.reset()
                previewMutation.mutate(month)
              }}
            >
              {previewMutation.isPending ? 'Caricamento…' : 'Anteprima'}
            </Button>
          </div>
          {previewMutation.error ? (
            <p role="alert" className="break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground">
              {previewMutation.error.message}
            </p>
          ) : null}
          {preview ? (
            <div className="space-y-2 rounded border p-3 text-sm">
              <p>
                Transazioni di {preview.year_month}: <span className="font-medium">{preview.total}</span>
              </p>
              {preview.total > 0 ? (
                <div className="grid gap-2 sm:grid-cols-2">
                  <CountList title="Per tipo" counts={preview.by_type} labels={TYPE_LABELS} />
                  <CountList title="Per origine" counts={preview.by_source} labels={SOURCE_LABELS} />
                </div>
              ) : (
                <p className="text-muted-foreground">Nessuna transazione in questo mese.</p>
              )}
              <Button
                variant="destructive"
                disabled={preview.total === 0}
                onClick={() => {
                  setDangerSuccess(null)
                  deleteMonthMutation.reset()
                  setMonthDialogOpen(true)
                }}
              >
                Elimina {preview.total} transazioni di {preview.year_month}
              </Button>
            </div>
          ) : null}
        </div>

        <div className="mt-5 space-y-2 border-t border-destructive/40 pt-4">
          <p className="font-medium">Azzera tutti i dati</p>
          <Button
            variant="destructive"
            onClick={() => {
              setDangerSuccess(null)
              resetMutation.reset()
              setResetText('')
              setResetDialogOpen(true)
            }}
          >
            Azzera i dati…
          </Button>
        </div>
      </section>

      <AlertDialog open={monthDialogOpen} onOpenChange={(o) => (!o && !monthBusy ? closeMonthDialog() : undefined)}>
        {monthDialogOpen && preview ? (
          <AlertDialogContent>
            <AlertDialogTitle>
              Eliminare {preview.total} transazioni di {preview.year_month}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              Operazione distruttiva. Viene fatto un backup locale prima; per annullare si usa il restore.
            </AlertDialogDescription>
            <div className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
              <CountList title="Per tipo" counts={preview.by_type} labels={TYPE_LABELS} />
              <CountList title="Per origine" counts={preview.by_source} labels={SOURCE_LABELS} />
            </div>
            {monthError ? (
              <div
                ref={monthAlertRef}
                role="alert"
                className="mt-3 break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground"
              >
                <p>{monthError.message}</p>
                {monthError instanceof ApiError && monthError.status === 409 ? (
                  <p className="mt-1">
                    I conteggi sopra sono stati aggiornati: conferma di nuovo per eliminare {preview.total} transazioni.
                  </p>
                ) : null}
              </div>
            ) : null}
            <div className="mt-4 flex justify-end gap-2">
              <AlertDialogCancel asChild>
                <Button variant="outline" disabled={monthBusy} onClick={closeMonthDialog}>
                  Annulla
                </Button>
              </AlertDialogCancel>
              <AlertDialogAction asChild>
                <Button
                  variant="destructive"
                  disabled={monthBusy || preview.total === 0}
                  onClick={(e) => {
                    e.preventDefault()
                    deleteMonthMutation.mutate({ ym: preview.year_month, expected: preview.total })
                  }}
                >
                  Elimina {preview.total}
                </Button>
              </AlertDialogAction>
            </div>
          </AlertDialogContent>
        ) : null}
      </AlertDialog>

      <AlertDialog open={resetDialogOpen} onOpenChange={(o) => (!o && !resetBusy ? closeResetDialog() : undefined)}>
        {resetDialogOpen ? (
          <AlertDialogContent>
            <AlertDialogTitle>Azzerare tutti i dati?</AlertDialogTitle>
            <AlertDialogDescription>
              Operazione distruttiva. Viene fatto un backup locale prima; per annullare si usa il restore.
            </AlertDialogDescription>
            <div className="mt-3 space-y-2 text-sm">
              <div>
                <p className="font-medium">Viene cancellato</p>
                <ul className="list-disc pl-5">
                  <li>transazioni</li>
                  <li>batch di import</li>
                  <li>mappa categorie</li>
                  <li>categorie pending</li>
                  <li>categorie</li>
                </ul>
              </div>
              <div>
                <p className="font-medium">Resta</p>
                <ul className="list-disc pl-5">
                  <li>conti</li>
                  <li>alias</li>
                  <li>impostazioni</li>
                  <li>chat</li>
                  <li>obiettivi di risparmio</li>
                </ul>
              </div>
              <div className="flex flex-col gap-1">
                <label htmlFor="reset-confirm" className="font-medium">
                  Per confermare digita {RESET_PHRASE}
                </label>
                <input
                  id="reset-confirm"
                  value={resetText}
                  onChange={(e) => setResetText(e.target.value)}
                  disabled={resetBusy}
                  autoComplete="off"
                  className="rounded border px-2 py-1"
                />
              </div>
            </div>
            {resetError ? (
              <div
                ref={resetAlertRef}
                role="alert"
                className="mt-3 break-words rounded border border-destructive bg-destructive/15 p-2 text-sm text-foreground"
              >
                {resetError.message}
              </div>
            ) : null}
            <div className="mt-4 flex justify-end gap-2">
              <AlertDialogCancel asChild>
                <Button variant="outline" disabled={resetBusy} onClick={closeResetDialog}>
                  Annulla
                </Button>
              </AlertDialogCancel>
              <AlertDialogAction asChild>
                <Button
                  variant="destructive"
                  disabled={resetBusy || resetText !== RESET_PHRASE}
                  onClick={(e) => {
                    e.preventDefault()
                    if (resetText === RESET_PHRASE) resetMutation.mutate()
                  }}
                >
                  Azzera i dati
                </Button>
              </AlertDialogAction>
            </div>
          </AlertDialogContent>
        ) : null}
      </AlertDialog>
    </div>
  )
}
