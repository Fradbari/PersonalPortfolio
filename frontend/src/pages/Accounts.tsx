import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { ApiError, api } from '@/lib/api'

interface AccountOverview {
  id: number
  name: string
  display_name: string | null
  transaction_count: number
  aliases: string[]
}

interface MergeResult {
  target_id: number
  transactions_moved: number
  aliases_moved: number
  alias_added: string
  backup_timestamp: string
}

interface DeleteResult {
  deleted_aliases: number
  backup_timestamp: string
}

type Pending =
  | { kind: 'merge'; source: AccountOverview; target: AccountOverview }
  | { kind: 'delete'; source: AccountOverview }

const label = (a: AccountOverview) => a.display_name ?? a.name

export function Accounts() {
  const queryClient = useQueryClient()
  const [editingId, setEditingId] = useState<number | null>(null)
  const [displayName, setDisplayName] = useState('')
  const [targets, setTargets] = useState<Record<number, string>>({})
  const [pending, setPending] = useState<Pending | null>(null)
  const [success, setSuccess] = useState<string | null>(null)

  const { data, isLoading } = useQuery<AccountOverview[]>({
    queryKey: ['accounts', 'overview'],
    queryFn: () => api.get<AccountOverview[]>('/accounts/overview'),
  })

  const invalidateAll = () => {
    for (const key of ['accounts', 'transactions', 'insights', 'backups']) {
      queryClient.invalidateQueries({ queryKey: [key] })
    }
  }

  const renameMutation = useMutation({
    mutationFn: (vars: { id: number; display_name: string }) =>
      api.patch(`/accounts/${vars.id}`, { display_name: vars.display_name }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['accounts'] })
      setEditingId(null)
    },
  })

  const mergeMutation = useMutation({
    mutationFn: (vars: { sourceId: number; targetId: number }) =>
      api.post<MergeResult>(`/accounts/${vars.sourceId}/merge`, { target_id: vars.targetId, confirm: true }),
    onSuccess: (res) => {
      setSuccess(`Backup preventivo disponibile nella lista restore: ${res.backup_timestamp}`)
      setPending(null)
      invalidateAll()
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (vars: { id: number }) => api.delete<DeleteResult>(`/accounts/${vars.id}`, { confirm: true }),
    onSuccess: (res) => {
      setSuccess(`Backup preventivo disponibile nella lista restore: ${res.backup_timestamp}`)
      setPending(null)
      invalidateAll()
    },
  })

  const closeDialog = () => {
    setPending(null)
    mergeMutation.reset()
    deleteMutation.reset()
  }

  const openMerge = (source: AccountOverview) => {
    const target = data?.find((a) => String(a.id) === targets[source.id])
    if (!target) return
    setSuccess(null)
    mergeMutation.reset()
    setPending({ kind: 'merge', source, target })
  }

  const openDelete = (source: AccountOverview) => {
    setSuccess(null)
    deleteMutation.reset()
    setPending({ kind: 'delete', source })
  }

  if (isLoading) return <p>Caricamento...</p>

  const activeError = pending?.kind === 'merge' ? mergeMutation.error : pending?.kind === 'delete' ? deleteMutation.error : null
  const busy = mergeMutation.isPending || deleteMutation.isPending
  const deleteConflict = pending?.kind === 'delete' && activeError instanceof ApiError && activeError.status === 409

  return (
    <div>
      <h2 className="mb-4 text-lg font-semibold">Conti</h2>
      {success ? (
        <p role="status" className="mb-3 break-words rounded border bg-muted p-2 text-sm text-foreground">
          {success}
        </p>
      ) : null}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2 pr-2">Nome sorgente</th>
              <th className="pr-2">Nome visualizzato</th>
              <th className="pr-2">Transazioni</th>
              <th className="pr-2">Alias</th>
              <th>Azioni</th>
            </tr>
          </thead>
          <tbody>
            {data?.map((a) => {
              const others = data.filter((o) => o.id !== a.id)
              return (
                <tr key={a.id} className="border-b align-top">
                  <td className="py-2 pr-2">{a.name}</td>
                  <td className="pr-2">
                    {editingId === a.id ? (
                      <input
                        aria-label={`Nome visualizzato di ${a.name}`}
                        value={displayName}
                        onChange={(e) => setDisplayName(e.target.value)}
                        className="rounded border px-2 py-1 text-xs"
                      />
                    ) : (
                      label(a)
                    )}
                  </td>
                  <td className="pr-2">{a.transaction_count}</td>
                  <td className="pr-2">{a.aliases.length > 0 ? a.aliases.join(', ') : '—'}</td>
                  <td className="space-y-2 py-2">
                    <div className="space-x-2">
                      {editingId === a.id ? (
                        <>
                          <Button
                            size="sm"
                            onClick={() => renameMutation.mutate({ id: a.id, display_name: displayName })}
                          >
                            Salva
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => setEditingId(null)}>
                            Annulla
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setEditingId(a.id)
                            setDisplayName(a.display_name ?? a.name)
                          }}
                        >
                          Rinomina
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={a.transaction_count !== 0}
                        title={a.transaction_count !== 0 ? 'Eliminabile solo senza transazioni: usa Unisci' : undefined}
                        onClick={() => openDelete(a)}
                      >
                        Elimina
                      </Button>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <select
                        aria-label={`Conto in cui unire ${a.name}`}
                        value={targets[a.id] ?? ''}
                        onChange={(e) => setTargets((t) => ({ ...t, [a.id]: e.target.value }))}
                        className="rounded border px-2 py-1 text-xs"
                      >
                        <option value="">Scegli conto…</option>
                        {others.map((o) => (
                          <option key={o.id} value={o.id}>
                            {o.display_name && o.display_name !== o.name ? `${o.display_name} (${o.name})` : label(o)}
                          </option>
                        ))}
                      </select>
                      <Button size="sm" variant="outline" disabled={!others.some((o) => String(o.id) === targets[a.id])} onClick={() => openMerge(a)}>
                        Unisci in…
                      </Button>
                    </div>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {renameMutation.error ? (
        <p role="alert" className="mt-3 text-destructive">
          {(renameMutation.error as Error).message}
        </p>
      ) : null}

      <AlertDialog open={pending !== null} onOpenChange={(o) => (!o && !busy ? closeDialog() : undefined)}>
        {pending ? (
          <AlertDialogContent>
            {pending.kind === 'merge' ? (
              <>
                <AlertDialogTitle>
                  Unire «{label(pending.source)}» in «{label(pending.target)}»?
                </AlertDialogTitle>
                <AlertDialogDescription>Operazione distruttiva. Conseguenze:</AlertDialogDescription>
                <ul className="list-disc space-y-1 pl-5 text-sm">
                  <li>
                    {pending.source.transaction_count} transazioni passano al conto «{label(pending.target)}».
                  </li>
                  <li>
                    Il nome sorgente «{pending.source.name}» diventa alias di «{label(pending.target)}».
                  </li>
                  {pending.source.display_name ? (
                    <li>Il nome visualizzato «{pending.source.display_name}» si perde.</li>
                  ) : null}
                  {pending.source.aliases.length > 0 ? (
                    <li>
                      Gli alias della sorgente passano al target: {pending.source.aliases.join(', ')}.
                    </li>
                  ) : null}
                  <li>Viene fatto un backup locale prima dell'unione.</li>
                  <li>Per annullare si usa il restore da Backup e restore (/backup-restore).</li>
                </ul>
              </>
            ) : (
              <>
                <AlertDialogTitle>Eliminare il conto «{label(pending.source)}»?</AlertDialogTitle>
                <AlertDialogDescription>Operazione distruttiva. Conseguenze:</AlertDialogDescription>
                <ul className="list-disc space-y-1 pl-5 text-sm">
                  {pending.source.aliases.length > 0 ? (
                    <li>Gli alias spariscono: {pending.source.aliases.join(', ')}.</li>
                  ) : (
                    <li>Il conto non ha alias.</li>
                  )}
                  <li>Un import futuro con questi nomi creerà un conto nuovo.</li>
                  <li>Viene fatto un backup locale; per annullare si usa il restore da Backup e restore (/backup-restore).</li>
                </ul>
              </>
            )}
            {activeError ? (
              <div
                role="alert"
                className="mt-3 break-words rounded border border-destructive bg-destructive/15 p-2 text-foreground"
              >
                <p>{activeError.message}</p>
                {deleteConflict ? (
                  <p className="mt-1 text-sm">
                    Il conto ha ancora transazioni: chiudi questo dialogo e usa «Unisci in…» sulla sua riga.
                  </p>
                ) : null}
              </div>
            ) : null}
            <div className="mt-4 flex justify-end gap-2">
              <AlertDialogCancel asChild>
                <Button variant="outline" disabled={busy} onClick={closeDialog}>
                  Annulla
                </Button>
              </AlertDialogCancel>
              <AlertDialogAction asChild>
                <Button
                  variant="destructive"
                  disabled={busy}
                  onClick={(e) => {
                    e.preventDefault()
                    if (pending.kind === 'merge') {
                      mergeMutation.mutate({ sourceId: pending.source.id, targetId: pending.target.id })
                    } else {
                      deleteMutation.mutate({ id: pending.source.id })
                    }
                  }}
                >
                  {pending.kind === 'merge' ? 'Unisci' : 'Elimina'}
                </Button>
              </AlertDialogAction>
            </div>
          </AlertDialogContent>
        ) : null}
      </AlertDialog>
    </div>
  )
}
