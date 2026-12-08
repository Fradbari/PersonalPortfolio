# Backend

Backend FastAPI (Python 3.12): unico writer sul DB SQLite del Personal Portfolio.

## Struttura cartelle

```
app/
  main.py            entrypoint FastAPI, monta i router e il backup di avvio
  db.py               connessione e sessione SQLite (WAL mode)
  models.py            modelli SQLAlchemy
  config.py            settings (pydantic-settings)
  backup.py            orchestrazione backup (dump SQLite + export .xlsx)
  drive.py              integrazione Google Drive (OAuth utente, ADR-0035)
  maintenance.py         operazioni sui dati (cancellazione mese, azzeramento, backup preventivo)
  logging_config.py      configurazione dei log (LOG_LEVEL)
  routers/              endpoint FastAPI (accounts, ai, backup, categories, data, imports, insights, settings, transactions)
  services/              logica di dominio (insights, search FTS5, settings, clock)
  ai/                     provider AI (Gemini), tool registry read-only
  ingestion/               parser My Finance e master sheet, riconciliazione/dedup
alembic/                    migrazioni schema DB
tests/                       test pytest
Dockerfile
requirements.txt
requirements-dev.txt
```

## Flusso di `POST /ai/query`

Il modello non scrive mai sul database: i tool sono solo di lettura, e la conversazione viene salvata
dal router **dopo** la risposta (ADR-0023, ADR-0032).

```mermaid
sequenceDiagram
    participant UI as UI React
    participant R as router ai
    participant P as provider Gemini
    participant T as tool read-only
    participant DB as SQLite

    UI->>R: POST /ai/query con domanda e session_id opzionale
    R->>DB: legge la cronologia della conversazione
    R->>P: answer(domanda, cronologia)
    loop finché il modello chiede un tool
        P->>T: list_transactions, get_insights, get_accounts o get_categories
        T->>DB: SELECT
        T-->>P: risultato
    end
    P-->>R: testo, tool usati, flag di troncamento
    R->>DB: scrive i due messaggi, sotto il lock di scrittura
    R-->>UI: answer, tools_used, session_id, model
```

I tool sono registrati in `app/ai/tools.py`, l'adapter del provider è in `app/ai/provider.py`.

## Comandi

Avvio locale (senza Docker), da lanciare dentro `backend/`:
```bash
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
I percorsi di default in `app/config.py` sono quelli del container (`/data`, `/replica`,
`/backups`): fuori da Docker imposta `DB_PATH`, `REPLICA_PATH` e `BACKUP_DIR` verso cartelle locali,
come variabili d'ambiente oppure in un file `.env` dentro `backend/` (è quello che viene letto, non
quello della radice del repository).

Migrazioni Alembic:
```bash
alembic upgrade head
alembic revision -m "descrizione"   # ogni schema change
```

Test:
```bash
pytest
```

## Logging (`LOG_LEVEL`, ADR-0036)

Variabile d'ambiente `LOG_LEVEL`: `DEBUG`, `INFO` (default), `WARNING`, `ERROR`, `CRITICAL`, senza
distinzione di maiuscole. Un valore non riconosciuto non spegne il logging: si ricade su `INFO` e
parte un warning che nomina il valore rifiutato. Non sta in `/settings` (è configurazione di
infrastruttura, non preferenza utente). Il livello vale per i logger dell'app; sugli **otto**
logger di terze parti (`google`, `googleapiclient`, `google_auth_httplib2`, `urllib3`,
`google_genai`, `httpx`, `httpcore`, `httplib2`) c'è un pavimento a `WARNING` che `LOG_LEVEL=DEBUG`
non può abbassare: `googleapiclient.discovery` a DEBUG logga la query con l'id della cartella
Drive e `httpx` logga ogni richiesta (regola 7). Non impostare `GOOGLE_SDK_PYTHON_LOGGING_SCOPE`
sul container: aggira il pavimento.

## Regole non negoziabili

Le regole del progetto (FastAPI unico writer, `alembic revision` per ogni cambio di schema con una
sola head, hash di dedup su campi stabili, nessun secret in una risposta HTTP, nessun dato
personale reale nel repository) sono in [../CLAUDE.md](../CLAUDE.md), con le motivazioni in
[../docs/DECISIONS.md](../docs/DECISIONS.md). Qui resta quella specifica del backend:

- **Nessun tool di scrittura esposto al modello AI** (ADR-0023/0032): la persistenza delle
  conversazioni è scritta dal router, mai da un tool.

## Endpoint, migrazioni, requisiti

Tutti gli endpoint sono documentati in modo interattivo su `/docs` (Swagger UI). Riepilogo per router:

| Router | Endpoint | Nota |
|---|---|---|
| `transactions` | `GET` `POST /transactions`, `PUT` `DELETE /transactions/{id}` | `POST` = inserimento manuale (`source='manual'`, `import_batch_id=NULL`, 409 se esiste la gemella); `PUT` modifica solo commento, tag, categoria |
| `accounts` | `GET /accounts`, `GET /accounts/overview`, `PATCH /accounts/{id}`, `POST /accounts/{id}/merge`, `DELETE /accounts/{id}` | rinomina, unione (con alias) ed eliminazione di un conto senza transazioni |
| `categories` | `GET /categories`, `GET /categories/pending`, `POST /categories/pending/{id}/resolve` | coda delle categorie non mappate |
| `imports` | `POST /import/my-finance`, `POST /import/my-finance/dry-run`, `POST /import/historical/dry-run`, `POST /import/historical/commit` | import mensile e migrazione dello storico; i due dry-run non scrivono nulla (vedi sotto) |
| `insights` | `GET /insights`, `GET /insights/panels` | KPI e pannelli della dashboard React |
| `backup` | `POST` `GET /backup`, `GET /backup/last`, `POST /backup/gdrive-test`, `POST /backup/restore` | `restore` richiede `confirm: true`; il test Drive è un probe write→read→delete |
| `data` | `GET` `DELETE /data/months/{ym}`, `POST /data/reset` | operazioni sui dati, con backup preventivo e `confirm` |
| `settings` | `GET` `PUT /settings` | solo chiavi in whitelist; i secret escono come `{configured: bool}`, mai come valore |
| `ai` | `POST /ai/query`, `GET /ai/models`, `POST /ai/models/verify`, `GET` `DELETE /ai/sessions`, `GET` `DELETE /ai/sessions/{id}` | `DELETE /ai/sessions` azzera tutto lo storico (`confirm: true`); il modello non scrive mai sul DB |

**Dry-run degli import (ADR-0042).** `POST /import/my-finance/dry-run` legge il DB vivo in sola
lettura e usa lo stesso percorso dell'import reale, quindi non può divergere da esso. Un file non
valido non è un errore HTTP: risposta 200 con `ok: false` e i motivi in `reasons` (frasi fisse, mai
testo d'eccezione). Il dry-run storico (`/import/historical/dry-run`) mantiene i campi esistenti e
aggiunge `ok`, `reasons`, `period` (intervallo di date del file), `totals` (tutte le righe valide) e
`new_totals` (senza i duplicati interni al file e senza le righe già nel DB vivo).

**Campi aggiuntivi del dry-run (ADR-0043).** Il dry-run storico legge il DB vivo **solo in lettura**
(solo `SELECT`, `rollback()` in `finally`): non crea categorie pending, conti né batch.

- `sheets`: una voce per ogni foglio-anno letto (solo nel dry-run storico), con `name`, `rows`,
  `would_import`, `totals`, `new_totals`, `skipped_duplicates`, `new_rows`, `my_finance_overlaps`,
  `overlap_totals`.
- `ignored_sheets`: fogli-anno non letti, come `{name, reason}`. Le `reason` sono frasi fisse
  (`anno precedente al minimo`, `anno duplicato`, `formato non riconosciuto`). I fogli il cui nome non è
  un anno vengono ignorati in silenzio.
- `skipped_rows[].sheet`: foglio di provenienza di ogni riga saltata.
- `new_rows`: righe nuove per hash (uguale a `would_import` più `my_finance_overlaps`).
- `my_finance_overlaps` e `overlap_totals` `{expense, income}`: possibili doppioni con My Finance, sottoinsieme
  delle righe nuove. Il commit li esclude di default.
- `selectable_rows`: una voce per ogni riga nuova, ordinata per data, con `id`, `date`, `type`, `amount`,
  `category`, `overlap`. L'`id` è l'hash di dedup base del nome raw della riga (senza suffisso `#n`).

Nel dry-run My Finance il controllo simmetrico verso il master sheet non ha un campo di primo livello
`my_finance_overlaps`: i conteggi stanno in `rows` (`new`, `overlaps`, `would_import`), mentre `overlap_totals` e
`selectable_rows` hanno la stessa forma del dry-run storico. Le righe sono confrontate con il master sheet
per data e importo (chiave dell'avviso, ADR-0043 p.14).

**Campi aggiuntivi dei commit (ADR-0043).**

- `selected_ids` (campo multipart facoltativo): stringa JSON con un array di id, come `selectable_rows[].id`.
  Il server scrive solo l'intersezione tra la selezione e le righe nuove valide, ricalcolate lato server; la
  classificazione non si fida del client. Gli id sconosciuti, già presenti o con suffisso `#n` finiscono in
  `ignored_ids`. Un array vuoto risponde 400 `Nessuna transazione selezionata.`; un valore che non è un array
  di stringhe risponde 400 `Selezione non valida.`. Vale per `POST /import/my-finance` e per
  `POST /import/historical/commit`.
- `not_selected`: righe nuove non scritte per scelta (doppioni inclusi).
- `selected_overlaps_written`: doppioni che la selezione ha scelto di scrivere.
- `my_finance_overlaps_excluded` (commit storico) o `master_sheet_overlaps_excluded` (commit My Finance): doppioni
  non scritti. I due nomi differiscono nel codice e vanno usati così come sono.
- `include_my_finance_overlaps` (query param, default `false`, solo `POST /import/historical/commit`): con `true`
  importa anche i possibili doppioni da My Finance. Con `selected_ids` il parametro viene ignorato.
- Il commit storico restituisce anche `sheets` (`name`, `imported`, `skipped_duplicates`,
  `my_finance_overlaps_excluded`) e `ignored_sheets`.

**Limite di 1 MB sul corpo multipart.** Il limite è quello di default di Starlette (`max_part_size`, 1 MiB) per
ogni campo non-file del corpo multipart; il repository non lo configura. In pratica colpisce `selected_ids`. Oltre
il limite la risposta è 400 con `{"detail": "Selezione troppo grande: importa un mese alla volta."}`, la frase fissa
di `FORM_PART_TOO_LARGE_DETAIL` in `app/main.py`, che sostituisce il testo inglese di Starlette. Il file `.xlsx`
è un campo file e non è soggetto a questo limite.

**Tetto di fine mese in `GET /insights/panels` (ADR-0043).** Senza `date_to` esplicito la finestra termina alla
fine del mese corrente nel fuso dell'utente (`end_of_month` in `app/services/insights.py`, `23:59:59.999999`): le
righe con data futura restano fuori da tutti i pannelli, anche con `months=600`. Un `date_to` esplicito prevale
sempre sul tetto.

`GET /transactions` accetta i filtri `date_from`, `date_to`, `amount_min`, `amount_max`, `q`
(full-text) e `group_by`; `year_month` resta per compatibilità.

**Migrazioni** — `settings` key/value (0003) · indici `transactions` (0004) · `transactions_fts` FTS5
+ 3 trigger (0005) · `chat_sessions` + `chat_messages` (0006) · `chat_sessions` AUTOINCREMENT (0007)
· `account_aliases` (0008, head attuale). La storia delle fasi è in
[../docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

**Requisito FTS5 (F12).** La migrazione della ricerca full-text richiede un SQLite compilato con
FTS5. Guardrail: (1) il `lifespan` rifiuta l'avvio con errore esplicito se l'SQLite in esecuzione
non ha `ENABLE_FTS5` in `PRAGMA compile_options` (ADR-0029 p.3); (2) gate arm64 eseguito prima del
merge del Blocco B (GO) — `docker buildx build --platform linux/arm64 --load`, poi nel container
emulato `PRAGMA compile_options` (deve contenere `ENABLE_FTS5`) + una `CREATE VIRTUAL TABLE ...
USING fts5(...)` di prova. **Non** usare `SELECT fts5_version()`: non è una funzione SQL reale,
dà un falso negativo. Se l'immagine arm64 non avesse FTS5, la migrazione fallirebbe al primo
`docker compose up` sul Raspberry rompendo il deploy, non solo la ricerca.
L'indice viene ricostruito (`'rebuild'`) **dopo `POST /backup/restore`** (ADR-0034) e **a ogni
avvio** del backend se la tabella esiste; se manca, `GET /transactions?q=` risponde 503.

## Approfondimenti

- Piano architetturale + stato avanzamento: [../docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md)
- Decisioni (ADR): [../docs/DECISIONS.md](../docs/DECISIONS.md)
- Guida avvio: [../docs/GETTING_STARTED.md](../docs/GETTING_STARTED.md)
- Guida funzionale endpoint: [../docs/USER_GUIDE.md](../docs/USER_GUIDE.md)

## Stato

Versione `0.1.0-phase14.4`, `phase` `"14"`, `alembic heads` = `0008`. Lo stato vivo (fasi, test, debiti
aperti) è in [../docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).
