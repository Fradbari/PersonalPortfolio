// frontend/src/pages/AiAssistant.tsx
//
// Pagina /assistente-ai (F14, ADR-0032). La sessione corrente vive SOLO
// nell'URL (`?sessione=<id>`, pattern F12): nessun useState parallelo.
//
// Attesa della risposta (ADR-0040 p.2/p.4): la domanda in corso si legge dalla
// cache delle mutazioni (`useMutationState`), non da uno stato locale, così la
// bolla e il contatore sopravvivono allo smontaggio della pagina. Le opzioni di
// `useMutation` toccano solo la cache di TanStack Query. Il successo, che tocca
// l'URL, sta nel callback di `mutate(...)`, che v5 non esegue se il componente è
// smontato (una risposta tardiva non riporta qui l'utente che ha cambiato
// pagina). Gli errori, invece, hanno un solo percorso: un effetto che li legge
// dalla cache delle mutazioni (`useMutationState`), valido sia se la pagina è
// rimasta montata sia se è stata rimontata a richiesta ancora in corso (un nuovo
// `useMutation` non eredita i callback di `mutate` né `error` del vecchio
// observer). Gli errori già in cache al montaggio sono di una vita precedente
// della pagina e non vengono rigestiti.
import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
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

interface ToolCall {
  name: string
  args: Record<string, unknown>
  result_summary: string
}

interface QueryResponse {
  answer: string
  tools_used: ToolCall[]
  truncated: boolean
  session_id: number
}

interface SessionSummary {
  id: number
  title: string
  created_at: string
  updated_at: string
  message_count: number
}

interface SessionMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  tools_used: ToolCall[] | null
  truncated: boolean
  created_at: string
}

interface SessionDetail {
  id: number
  title: string
  created_at: string
  updated_at: string
  messages: SessionMessage[]
}

// Variabili della mutazione `['ai', 'query']`: `submittedAt` è preso all'invio e
// da lì si calcola il tempo trascorso (mai un contatore che riparte da zero).
interface AskVars {
  q: string
  from: number | null
  submittedAt: number
}

const GONE_NOTICE =
  'Conversazione non più disponibile (es. dopo un restore). Nuova conversazione avviata.'

// Frase di attesa in funzione dei secondi trascorsi: cambia solo oltrepassando
// una soglia, quindi il testo della regione `aria-live` non cambia a ogni tick.
function waitPhrase(seconds: number): string {
  if (seconds >= 200) {
    return 'Il limite del server è di circa 3 minuti: se la risposta non arriva, puoi riprovare.'
  }
  if (seconds >= 120) return 'Può richiedere fino a circa 3 minuti.'
  if (seconds >= 60) return 'Le domande ampie richiedono più passaggi…'
  if (seconds >= 20) return 'Sto ancora lavorando…'
  return 'Analisi in corso…'
}

function useElapsedSeconds(startedAt: number | null): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (startedAt === null) return undefined
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [startedAt])
  return startedAt === null ? 0 : Math.max(0, Math.floor((now - startedAt) / 1000))
}

function formatDate(iso: string): string {
  // Timestamp naive dal backend = UTC: senza suffisso il parser li leggerebbe come locali.
  const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(iso)
  const d = new Date(hasZone ? iso : `${iso}Z`)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('it-IT')
}

function ToolTrace({ tools }: { tools: ToolCall[] }) {
  return (
    <details className="mt-3">
      <summary className="cursor-pointer rounded text-sm font-medium text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        Strumenti usati ({tools.length})
      </summary>
      <ul className="mt-2 space-y-2">
        {tools.map((tc, i) => (
          <li key={i} className="rounded border px-3 py-2 text-xs">
            <div className="font-mono font-semibold">{tc.name}</div>
            <div className="mt-1 text-muted-foreground">
              args: <code>{JSON.stringify(tc.args)}</code>
            </div>
            <div className="mt-1">{tc.result_summary}</div>
          </li>
        ))}
        {tools.length === 0 ? (
          <li className="text-xs text-muted-foreground">Nessun tool chiamato.</li>
        ) : null}
      </ul>
    </details>
  )
}

// Bolla della domanda in corso: la domanda, il contatore dei secondi (decorativo,
// `aria-hidden`) e la frase di attesa in una regione `aria-live` che cambia solo
// alle soglie di `waitPhrase`.
function PendingBubble({ pending }: { pending: AskVars }) {
  const elapsed = useElapsedSeconds(pending.submittedAt)
  return (
    <>
      <div className="rounded-lg border bg-muted p-4">
        <p className="mb-1 text-xs font-medium text-muted-foreground">Tu</p>
        <p className="whitespace-pre-wrap text-sm">{pending.q}</p>
      </div>
      <div className="flex items-center gap-3 rounded-lg border bg-card p-4 text-sm text-muted-foreground">
        <span
          aria-hidden="true"
          className="h-2 w-2 shrink-0 rounded-full bg-current motion-safe:animate-pulse"
        />
        <p aria-live="polite" className="flex-1">
          {waitPhrase(elapsed)}
        </p>
        <span aria-hidden="true" className="shrink-0 tabular-nums">
          {elapsed} s
        </span>
      </div>
    </>
  )
}

export function AiAssistant() {
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [question, setQuestion] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  // Errore (non 404) dell'ultima domanda, mostrato sotto il form.
  const [askError, setAskError] = useState<string | null>(null)

  const rawSession = searchParams.get('sessione')
  const parsed = rawSession !== null ? Number(rawSession) : NaN
  const sessionId = Number.isInteger(parsed) && parsed > 0 ? parsed : null

  const setSession = (id: number | null, replace = false) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (id === null) next.delete('sessione')
        else next.set('sessione', String(id))
        return next
      },
      { replace },
    )
  }

  const sessionsQuery = useQuery({
    queryKey: ['ai', 'sessions'],
    queryFn: () => api.get<{ sessions: SessionSummary[] }>('/ai/sessions'),
  })

  const detailQuery = useQuery({
    queryKey: ['ai', 'sessions', sessionId],
    queryFn: () => api.get<SessionDetail>(`/ai/sessions/${sessionId}`),
    enabled: sessionId !== null,
    retry: false,
  })

  const invalidate = (id: number | null) => {
    const jobs = [queryClient.invalidateQueries({ queryKey: ['ai', 'sessions'], exact: true })]
    if (id !== null) jobs.push(queryClient.invalidateQueries({ queryKey: ['ai', 'sessions', id] }))
    return Promise.all(jobs)
  }

  // Sessione cancellata: il dettaglio si rimuove dalla cache (un invalidate lo
  // rifetcherebbe con 404 prima che l'URL aggiornato disabiliti la query).
  const dropDetail = (id?: number) =>
    queryClient.removeQueries({
      queryKey: id === undefined ? ['ai', 'sessions'] : ['ai', 'sessions', id],
      predicate: (q) => q.queryKey.length === 3,
    })

  // Sessione visualizzata ora: una risposta tardiva non deve spostare l'utente
  // se nel frattempo ha cambiato conversazione.
  const currentSession = useRef(sessionId)
  currentSession.current = sessionId

  // 404 sul GET dettaglio (es. dopo un restore): sessione fuori dall'URL + avviso.
  const detailError = detailQuery.error
  const detailGone = detailError instanceof ApiError && detailError.status === 404
  useEffect(() => {
    if (!detailGone) return
    setNotice(GONE_NOTICE)
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        next.delete('sessione')
        return next
      },
      { replace: true },
    )
    void queryClient.invalidateQueries({ queryKey: ['ai', 'sessions'] })
  }, [detailGone, setSearchParams, queryClient])

  // Nelle opzioni solo operazioni sulla cache di TanStack Query (girano anche a
  // componente smontato). L'URL del successo sta nel callback di `mutate`; lo
  // stato della pagina per gli errori, nell'effetto su `failedList` più sotto.
  const queryMutation = useMutation({
    mutationKey: ['ai', 'query'],
    mutationFn: ({ q, from }: AskVars) =>
      api.post<QueryResponse>('/ai/query', {
        question: q,
        ...(from !== null ? { session_id: from } : {}),
      }),
    onSuccess: async (data) => {
      await invalidate(data.session_id)
    },
    onError: (err, vars) => {
      if (err instanceof ApiError && err.status === 404) {
        if (vars.from !== null) dropDetail(vars.from)
        void invalidate(null)
      }
    },
  })

  // Domanda in corso in tutta l'app (anche se avviata prima di uno smontaggio).
  const pendingList = useMutationState({
    filters: { mutationKey: ['ai', 'query'], status: 'pending' },
    select: (m) => m.state.variables as AskVars,
  })
  const pending: AskVars | null = pendingList[0] ?? null

  // Domande fallite ancora in cache (gcTime): unica fonte degli errori, anche per
  // una richiesta avviata prima di uno smontaggio, i cui callback di `mutate`
  // non girano più. `submittedAt` identifica la domanda (una alla volta:
  // `handleSubmit` non invia se ce n'è già una `pending`).
  const failedList = useMutationState({
    filters: { mutationKey: ['ai', 'query'], status: 'error' },
    select: (m) => ({ vars: m.state.variables as AskVars, error: m.state.error }),
  })

  // `submittedAt` degli errori già gestiti. Al primo run dell'effetto (ref ancora
  // `null`) si registrano gli errori già presenti: sono di una vita precedente
  // della pagina e non devono ripristinare il testo né mostrare messaggi. Il ref
  // sopravvive al doppio run di StrictMode, quindi il secondo run non rigestisce
  // nulla; un vero rimontaggio crea un ref nuovo.
  const seenFailures = useRef<Set<number> | null>(null)
  useEffect(() => {
    if (seenFailures.current === null) {
      seenFailures.current = new Set(failedList.map((f) => f.vars.submittedAt))
      return
    }
    const seen = seenFailures.current
    for (const { vars: v, error } of failedList) {
      if (seen.has(v.submittedAt)) continue
      seen.add(v.submittedAt)
      // Il testo torna nella textarea solo se nel frattempo è rimasta vuota.
      setQuestion((cur) => (cur === '' ? v.q : cur))
      if (error instanceof ApiError && error.status === 404) {
        // Conversazione sparita: avviso + fuori dall'URL, solo se è ancora quella
        // visualizzata (dropDetail e invalidate sono in `onError` di useMutation).
        if (currentSession.current === v.from) {
          setNotice(GONE_NOTICE)
          setSearchParams(
            (prev) => {
              const next = new URLSearchParams(prev)
              next.delete('sessione')
              return next
            },
            { replace: true },
          )
        }
      } else {
        setAskError(error instanceof Error ? error.message : 'Errore sconosciuto')
      }
    }
  }, [failedList, setSearchParams])

  const deleteOne = useMutation({
    mutationFn: (id: number) => api.delete<void>(`/ai/sessions/${id}`),
    onSuccess: async (_d, id) => {
      if (id === currentSession.current) setSession(null)
      dropDetail(id)
      await invalidate(null)
    },
  })

  const deleteAll = useMutation({
    mutationFn: () =>
      api.delete<{ deleted_sessions: number; deleted_messages: number }>('/ai/sessions', {
        confirm: true,
      }),
    onSuccess: async () => {
      setSession(null)
      dropDetail()
      await invalidate(null)
    },
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const q = question.trim()
    if (!q || pending !== null) return
    const vars: AskVars = { q, from: sessionId, submittedAt: Date.now() }
    // La textarea si svuota subito; l'errore non passa da qui ma dall'effetto su
    // `failedList` (vale anche se la pagina viene smontata e rimontata prima
    // della risposta), che rimette il testo solo se la textarea è rimasta vuota.
    setQuestion('')
    setAskError(null)
    queryMutation.mutate(vars, {
      onSuccess: (data, v) => {
        if (currentSession.current === v.from) {
          setNotice(null)
          setSession(data.session_id)
        }
      },
    })
  }

  const newConversation = () => {
    setNotice(null)
    setAskError(null)
    setQuestion('')
    setSession(null)
  }

  const sessions = sessionsQuery.data?.sessions ?? []
  const messages = detailQuery.data?.messages ?? []

  return (
    <div>
      <h2 className="mb-4 text-lg font-semibold">Assistente AI</h2>
      <p className="mb-4 text-sm text-muted-foreground">
        Fai una domanda in linguaggio naturale sulle tue finanze. Le conversazioni sono salvate in
        locale e le ultime N coppie di messaggi (impostazione «Turni massimi di cronologia») vengono
        rinviate al provider a ogni domanda. Dettagli in SECURITY.md.
      </p>

      <div className="grid gap-6 md:grid-cols-[16rem_1fr]">
        <aside className="space-y-3">
          <Button className="w-full" onClick={newConversation}>
            Nuova conversazione
          </Button>
          <ul className="space-y-2">
            {sessions.map((s) => (
              <li
                key={s.id}
                className={`flex items-start justify-between gap-2 rounded border px-3 py-2 text-sm ${
                  s.id === sessionId ? 'border-primary bg-muted' : 'bg-card'
                }`}
              >
                <button
                  type="button"
                  onClick={() => {
                    setNotice(null)
                    setSession(s.id)
                  }}
                  className="min-w-0 flex-1 text-left"
                >
                  <span className="block truncate font-medium">{s.title}</span>
                  <span className="block text-xs text-muted-foreground">
                    {formatDate(s.updated_at)}
                  </span>
                </button>
                <button
                  type="button"
                  aria-label={`Elimina conversazione ${s.title}`}
                  onClick={() => deleteOne.mutate(s.id)}
                  disabled={deleteOne.isPending}
                  className="shrink-0 rounded px-1 text-muted-foreground hover:text-destructive"
                >
                  ✕
                </button>
              </li>
            ))}
            {sessions.length === 0 && !sessionsQuery.isLoading ? (
              <li className="text-xs text-muted-foreground">Nessuna conversazione salvata.</li>
            ) : null}
          </ul>
          {sessionsQuery.error ? (
            <p className="text-xs text-destructive">{(sessionsQuery.error as Error).message}</p>
          ) : null}
          {deleteOne.error ? (
            <p className="text-xs text-destructive">{(deleteOne.error as Error).message}</p>
          ) : null}

          {sessions.length > 0 ? (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button variant="destructive" size="sm" className="w-full">
                  Azzera storico
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogTitle>Azzerare tutto lo storico?</AlertDialogTitle>
                <AlertDialogDescription>
                  Cancella tutte le conversazioni salvate e i loro messaggi. Operazione distruttiva
                  e non reversibile (ADR-0032).
                </AlertDialogDescription>
                <div className="mt-4 flex justify-end gap-2">
                  <AlertDialogCancel asChild>
                    <Button variant="outline">Annulla</Button>
                  </AlertDialogCancel>
                  <AlertDialogAction asChild>
                    <Button variant="destructive" onClick={() => deleteAll.mutate()}>
                      Conferma azzeramento
                    </Button>
                  </AlertDialogAction>
                </div>
              </AlertDialogContent>
            </AlertDialog>
          ) : null}
          {deleteAll.error ? (
            <p className="text-xs text-destructive">{(deleteAll.error as Error).message}</p>
          ) : null}
        </aside>

        <section className="min-w-0">
          {notice ? (
            <p className="mb-3 rounded border border-warning bg-warning/10 px-3 py-2 text-sm text-warning-foreground">
              {notice}
            </p>
          ) : null}

          {pending !== null && pending.from !== sessionId ? (
            <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded border bg-muted px-3 py-2 text-sm">
              <span>Una domanda è in corso in un'altra conversazione.</span>
              {pending.from !== null ? (
                <Link
                  to={`/assistente-ai?sessione=${pending.from}`}
                  onClick={() => setNotice(null)}
                  className="font-medium underline"
                >
                  Vai alla conversazione
                </Link>
              ) : null}
            </div>
          ) : null}

          <div className="space-y-4">
            {detailQuery.isLoading ? <p className="text-sm">Caricamento...</p> : null}
            {detailError && !detailGone ? (
              <p className="text-destructive">{(detailError as Error).message}</p>
            ) : null}

            {messages.map((m) =>
              m.role === 'user' ? (
                <div key={m.id} className="rounded-lg border bg-muted p-4">
                  <p className="mb-1 text-xs font-medium text-muted-foreground">Tu</p>
                  <p className="whitespace-pre-wrap text-sm">{m.content}</p>
                </div>
              ) : (
                <div key={m.id} className="rounded-lg border bg-card p-4">
                  {m.truncated ? (
                    <p
                      role="status"
                      className="mb-3 rounded border border-warning bg-warning/10 px-3 py-2 text-xs text-warning-foreground"
                    >
                      Risposta parziale: raggiunto il limite di passaggi di analisi. Prova a restringere la domanda.
                    </p>
                  ) : null}
                  <h3 className="mb-2 font-semibold">Risposta</h3>
                  <p className="whitespace-pre-wrap text-sm">{m.content}</p>
                  <ToolTrace tools={m.tools_used ?? []} />
                </div>
              ),
            )}

            {pending !== null && pending.from === sessionId ? (
              <PendingBubble key={pending.submittedAt} pending={pending} />
            ) : null}
          </div>

          <form onSubmit={handleSubmit} className="mt-4 rounded-lg border bg-card p-4">
            <textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="es. Quanto ho speso in alimentari negli ultimi 3 mesi?"
              rows={3}
              className="w-full rounded border bg-background px-3 py-2 text-sm text-foreground"
            />
            <div className="mt-3 flex justify-end">
              <Button type="submit" disabled={!question.trim() || pending !== null}>
                Chiedi
              </Button>
            </div>
          </form>

          {askError ? <p className="mt-3 text-destructive">{askError}</p> : null}
        </section>
      </div>
    </div>
  )
}
