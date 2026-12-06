// frontend/src/lib/ask.ts
//
// Limite di attesa di una domanda all'assistente AI (ADR-0040, rettifica del
// p.4). Nessun import dall'app e solo sintassi cancellabile (niente `enum`, niente
// parameter property): il modulo deve poter essere caricato da Node per il test di
// scratch, che rimuove i tipi ma non traspila.

// Derivato da `ASK_DEADLINE_SECONDS` in `backend/app/ai/providers/gemini.py`: scadenza
// globale del server 150 s, più 30 s di margine per esecuzione dei tool, persistenza
// e rete = 180 s. È il taglio della pagina, non una garanzia sul server (ADR-0040,
// p.10, rettifica del 2026-11-29).
export const ASK_WAIT_LIMIT_MS = 180_000

export class AskTimeoutError extends Error {
  constructor(message = 'Nessuna risposta entro il limite di attesa.') {
    super(message)
    this.name = 'AskTimeoutError'
  }
}

// Fa valere un limite di attesa su `request` senza annullarla.
// - Se `request` si chiude entro `limitMs`, la promessa restituita fa lo stesso
//   (stesso valore o stesso errore).
// - Altrimenti rifiuta con `AskTimeoutError`. `request` NON viene abortita: una
//   risposta tardiva serve (il server l'ha salvata). Se poi `request` riesce,
//   `onLate(data)` gira una volta sola; se fallisce, l'esito è ignorato.
// Il timer nasce qui, fuori da React, quindi sopravvive allo smontaggio della
// pagina; si cancella appena `request` si chiude o scatta. Su `request` c'è un
// gestore in ogni ramo: nessun rifiuto non gestito. Anche un'eccezione di
// `onLate` viene assorbita (`try/catch` nel solo ramo del successo tardivo): la
// chiusura tardiva non deve mai produrre un rifiuto non gestito.
export function postWithLimit<T>(
  request: Promise<T>,
  limitMs: number,
  onLate: (data: T) => void,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      reject(new AskTimeoutError())
    }, limitMs)
    void request.then(
      (data) => {
        clearTimeout(timer)
        if (timedOut) {
          try {
            onLate(data)
          } catch {
            // l'esito tardivo non deve mai produrre un rifiuto non gestito
          }
        } else {
          resolve(data)
        }
      },
      (err: unknown) => {
        clearTimeout(timer)
        if (!timedOut) reject(err)
      },
    )
  })
}
