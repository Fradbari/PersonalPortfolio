"""Modelli AI selezionabili e catena dell'opzione `auto` (ADR-0040 p.12).

Modulo senza import dall'app: lo importano sia l'adapter Gemini sia `app.services.settings`
(validazione di `ai_model`), e `gemini.py` importa gia' `settings`, quindi un import nel verso
opposto sarebbe circolare.

Un modello entra in `MODEL_ALLOWLIST` solo se (1) ha la riga "Free of charge" sulla pagina prezzi
ufficiale (`aistudio.google.com/docs/pricing`) e (2) supera una sonda dal vivo a due passaggi
(chiamata con un tool finto, poi il risultato rimandato nella forma esatta dell'adapter). Sonda
del 2026-11-29: ammessi `gemini-3.5-flash-lite` e `gemini-3-flash-preview`; `gemini-3.1-flash-lite`,
`gemini-3.6-flash` e `gemini-3.8-flash` erano sovraccarichi (503/timeout) e restano fuori finche' una
nuova sonda non li ammette. Sempre esclusi: famiglia 2.5, alias `-latest`, Pro, `gemini-4-*`,
`customtools`, modelli non di testo. Per aggiungere un modello: rifare la sonda, poi una riga qui."""
from __future__ import annotations

# Valore di `ai_model` che attiva la catena di ripiego.
AUTO_MODEL = "auto"

# Modelli proponibili all'utente (intersecati con `client.models.list()` da `GET /ai/models`).
MODEL_ALLOWLIST: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
)

# Ordine di `auto`: sottoinsieme ordinato di `MODEL_ALLOWLIST`. Il preview per primo, un Flash-Lite
# in fondo (quota giornaliera piu' alta, ultima rete di sicurezza). Con soli due modelli provati le
# regole "stabili prima, preview dopo" e "Flash-Lite in fondo" collidono (l'unico stabile provato e'
# un Flash-Lite): prevale la seconda. Uno stabile non lite che superi la sonda va davanti al preview.
AUTO_CHAIN: tuple[str, ...] = (
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
)
