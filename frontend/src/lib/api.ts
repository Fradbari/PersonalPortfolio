// frontend/src/lib/api.ts

export class ApiError extends Error {
  status: number
  body: unknown

  constructor(status: number, body: unknown) {
    const message = resolveErrorMessage(body, status)
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.body = body
  }
}

function resolveErrorMessage(body: unknown, status: number): string {
  if (typeof body === 'string') {
    return body
  }
  if (typeof body === 'object' && body !== null) {
    const message = (body as Record<string, unknown>).message
    if (typeof message === 'string') {
      return message
    }
  }
  return `Errore HTTP ${status}`
}

const NETWORK_ERROR_MESSAGE =
  'Impossibile contattare il server. Controlla che il backend sia avviato e la connessione di rete.'

// `fetch` rifiuta con `TypeError` ("Failed to fetch") quando la rete o il server non rispondono:
// solo quello diventa un ApiError con status 0 e messaggio in italiano. Ogni altro errore, in
// particolare l'`AbortError` (DOMException) di un AbortSignal, viene rilanciato invariato.
// Assunzione: i path sono relativi e costanti (mai costruiti da input), quindi un `TypeError` di
// `fetch` e' davvero un errore di rete / backend non raggiungibile, non un URL malformato.
async function safeFetch(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init)
  } catch (err) {
    if (err instanceof TypeError) {
      throw new ApiError(0, NETWORK_ERROR_MESSAGE)
    }
    throw err
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await safeFetch(path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(options.headers ?? {}) },
  })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new ApiError(res.status, body.detail)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body !== undefined ? JSON.stringify(body) : undefined }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PUT', body: JSON.stringify(body) }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PATCH', body: JSON.stringify(body) }),
  delete: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'DELETE', body: body !== undefined ? JSON.stringify(body) : undefined }),
}

/** Upload multipart; `fields` = campi form testuali extra (es. `selected_ids` come stringa JSON). */
export async function uploadFile<T>(path: string, file: File, fields?: Record<string, string>): Promise<T> {
  const formData = new FormData()
  formData.append('file', file)
  for (const [key, value] of Object.entries(fields ?? {})) formData.append(key, value)
  const res = await safeFetch(path, { method: 'POST', body: formData })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new ApiError(res.status, body.detail)
  }
  return res.json() as Promise<T>
}
