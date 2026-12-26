# Piano blocco `finanza-obiettivi` (14.7) — STATO: APPROVATO, nessuna domanda aperta

> Commit del piano: branch `finanza-obiettivi` da `master` `33723c3`, unico commit con questo file in
> `docs/superpowers/plans/finanza-obiettivi-plan.md`, hook + denylist superati, nessun push.
> **Esecuzione solo dopo la chiusura del blocco 14.6 `metabase-optional`.** Versione `0.1.0-phase14.7`.
> Fonti: 4 riassunti Haiku in sola lettura (insights, AI, settings/categorie, backup/data-ops/alembic),
> CLAUDE.md, ARCHITECTURE.md §"Debito tecnico aperto". I numeri di riga sono indicativi: **ancorarsi
> sempre al simbolo citato** (Grep prima di modificare).

## Obiettivo del blocco (guida ogni scelta)
La pagina `/finanza` aiuta l'utente, usando **solo i dati dell'applicazione**, a:
**(a)** impostare e sostenere un PAC; **(b)** seguire i propri investimenti (versamenti ed entrate
finanziarie); **(c)** leggere statistiche prettamente finanziarie.
Gli obiettivi di risparmio restano, come **strumento del PAC**, non come fine.
L'AI commenta i numeri calcolati e suggerisce comportamenti (importo, costanza, tempi). **Non consiglia
mai prodotti, ISIN, titoli o asset specifici.** Avviso fisso, in pagina e nel prompt di sistema:
**"Indicazioni generali basate sui tuoi dati, non è consulenza finanziaria."** (costante
`ADVICE_DISCLAIMER`).

## Context
Il gruppo "Finance" **non esiste** nel DB (`categories` = `id, name`; i parser My Finance e master non
leggono gruppi): lo dichiara l'utente in `/impostazioni` con due chiavi. Servono persistenza degli
obiettivi (revision `0009`), calcoli deterministici nel backend e un percorso AI di solo commento.

## Decisioni (chiuse)
- **D1.1** Due chiavi `/settings`, tipo lista di nomi di categoria, default `[]`, configurate solo dalla
  sezione "Finanza" di `/impostazioni` (regola 6): `finance_income_categories` ("Finance +") e
  `finance_expense_categories` ("Finance −"). Nessun filtro sui conti. `/settings` passa da 8 a 10
  chiavi (i test che contano 8 chiavi si aggiornano: eccezione dichiarata). Una categoria in entrambe le
  liste → 422 fisso. Filtro **solo sulla categoria** (`transactions.category_id → categories.name`),
  mai su `transactions.account`. Categorie in sospeso (`category_id NULL`) escluse, contate in
  `pending_count`.
- **D1.2** Media del contributo sui mesi chiusi + ETA lineare (R4-R5).
- **D1.3** Verso l'AI solo aggregati, **senza anonimizzazione**: nomi reali delle categorie (top-5 spesa
  e Finance) e titoli degli obiettivi. **Mai**: righe di transazione, commenti, tag, conti. Regola 9
  invariata: nei file tracciati solo fixture inventate; i nomi reali viaggiano solo a runtime.
- **D2 Formula unica "contributo al risparmio"** (in ADR-0044 e nella UI; mai "net"):
  ```
  contributo_mese = Σ |importo Finance −| + Σ importo Finance +
  progress        = Σ contributo_mese da start_date a oggi (mesi nel fuso utente, niente futuro)
  rate (ETA)      = media del contributo sui mesi chiusi (vedi R4)
  ```
  KPI e grafico mostrano separati **versamenti Finance −**, **entrate Finance +** e **contributo**.
- **D3** Un solo avanzamento condiviso da tutti gli obiettivi, nessuna allocazione.
- **D5** Debito 13 dentro il blocco: sidebar a scomparsa sotto `md`.
- **D6** Prima 14.6 `metabase-optional`, poi questo blocco (14.7). Revision `0009` invariata. Il branch è
  pubblicato: niente rebase; finché il 14.6 non è su `master` si lavora da `33723c3`, poi `git merge master`.
- **D7** Nessuno storno: le correzioni si fanno modificando o eliminando la transazione (regole attuali).
- **D8** Il rendimento del simulatore PAC lo inserisce **sempre** l'utente (default 0): mai stimato da
  backend o AI.

## Regole di calcolo comuni (R1-R8, riferite dalle schede)
- **R1 Fuso e finestra**: `now = clock.local_now(clock.user_tz(session))`. Mese corrente = `now` in
  `YYYY-MM`. Mesi chiusi = mesi < mese corrente. Nessuna transazione con `date > now` entra (ADR-0043).
- **R2 Appartenenza**: Finance − = categoria ∈ `finance_expense_categories` **e** `type == "expense"`;
  Finance + = categoria ∈ `finance_income_categories` **e** `type == "income"`. Una riga con categoria
  Finance e tipo incoerente (lista − con `income`, lista + con `expense`) **non entra nei calcoli** ed è
  contata in `inconsistent_count` / `inconsistent[]`.
- **R3 Contributo**: `versamenti = Σ abs(amount)` delle Finance −; `entrate_finance = Σ amount` delle
  Finance +; `contributo = versamenti + entrate_finance`. Mesi senza movimenti = 0 (padding).
- **R4 Rate**: `n_mesi_con_dati` = numero di mesi **chiusi** (su tutto lo storico) con almeno una
  transazione Finance ±. Se `n_mesi_con_dati < 3` → `rate = null`, `rate_basis = null`.
  Altrimenti: `primo` = primo mese chiuso con dati; `span` = mesi chiusi da `primo` all'ultimo mese
  chiuso inclusi; finestra = ultimi `min(12, span)` mesi chiusi; `rate` = media del contributo sulla
  finestra (mesi vuoti = 0); `rate_basis = min(12, span)`.
- **R5 Obiettivo**: `progress = Σ contributo` delle transazioni Finance ± con `start_date ≤ date ≤ now`;
  `remaining = target_amount − progress`. Stato, in ordine: `remaining ≤ 0` → `"reached"`;
  `rate is None` → `"insufficient_data"`; `rate ≤ 0` → `"unreachable"`; altrimenti `"projected"` con
  `eta_month = mese_corrente + ceil(remaining / rate)` mesi. `on_track = eta_month ≤ YYYY-MM(due_date)`
  se entrambi presenti, altrimenti `null`. `pct = max(0, min(100, round(progress / target_amount × 100, 1)))`.
- **R6 Arrotondamenti**: importi in risposta `round(x, 2)`, frazioni `round(x, 4)`; valuta unica.
- **R7 Top spese**: transazioni `type == "expense"` con categoria **non** in `finance_expense_categories`
  (escluse le `category_id NULL`), raggruppate per categoria, media mensile sulla finestra
  `W12` (R8), prime 5 per media decrescente.
- **R8 Statistiche finanziarie** (in `summary.stats`). Finestre:
  `W` = finestra di R4 (vuota se `rate` è null); `W12` = ultimi `min(12, m)` mesi chiusi, dove `m` =
  mesi chiusi dal primo mese con una qualsiasi transazione dell'app (vuota se nessuna).
  - `quota_investita = Σ versamenti(W) / Σ entrate_totali(W)`, entrate totali = tutte le `type == "income"`
    dell'app; `null` se `W` vuota o entrate 0.
  - `costanza_pac = (# mesi in W con versamenti > 0) / len(W)`; `null` se `W` vuota.
  - `versamento_medio` e `versamento_mediano` = media e mediana dei versamenti mensili sui **mesi di W
    con versamenti > 0**; `null` se nessuno.
  - `capacita_di_risparmio = media su W12 di (entrate_totali_mese − spese_non_finance_mese)`, dove
    spese non-Finance = tutte le `type == "expense"` con categoria non in `finance_expense_categories`
    (incluse quelle in sospeso); `null` se `W12` vuota.
  - `pac_sostenibile = max(0, capacita_di_risparmio)`; `null` se la capacità è `null`.
- **R9 Simulatore PAC**: `r = (1 + annual_return_pct/100)^(1/12) − 1`; versamento a inizio mese:
  `v_k = (v_{k−1} + monthly) × (1 + r)`, `v_0 = 0`. Per `year` = 1..years: `contributed = monthly × 12 ×
  year`, `value = v_{12·year}`. `total_contributed` e `projected_value` = valori dell'ultimo anno.

## Schema `savings_goals` (revision `0009`)
| colonna | tipo | vincoli |
|---|---|---|
| id | Integer PK, `sqlite_autoincrement=True` | id mai riusati (come ADR-0037) |
| title | String(120) | NOT NULL, CHECK `length(trim(title)) > 0` (`ck_savings_goals_title_not_blank`) |
| target_amount | Float | NOT NULL, CHECK `target_amount > 0` (`ck_savings_goals_target_positive`) |
| start_date | Date | NOT NULL |
| due_date | Date | NULL, CHECK `due_date IS NULL OR due_date >= start_date` (`ck_savings_goals_due_after_start`) |
| created_at, updated_at | DateTime | NOT NULL |
Nessuna FK, nessun trigger, nessun `batch_alter_table`. Impatti: dump SQLite la include; xlsx no
(rinvio); restore da backup `0008` → `upgrade head` crea la tabella vuota; **l'azzeramento la conserva**;
cancellazione mese e merge conti non la toccano; la replica la copia (Metabase in sola lettura); FTS
invariato.

## Contratti API (endpoint in inglese, SPA `/finanza`)
Router `backend/app/routers/finance.py`, `APIRouter(prefix="/finance", tags=["finance"])`. Tutto in
sola lettura salvo `goals` (POST/PATCH/DELETE sotto `maintenance.writer()`).

**`GET /finance/summary`** → 200
```json
{"configured": true,
 "income_categories": ["CategoriaFinB"], "expense_categories": ["CategoriaFinA"],
 "missing_categories": [], "pending_count": 0,
 "inconsistent_count": 0, "inconsistent": [{"category": "CategoriaFinA", "type": "income", "count": 1}],
 "current_month": {"month": "2026-11", "versamenti": 0.0, "entrate_finance": 0.0, "contributo": 0.0},
 "monthly": [{"month": "2025-11", "versamenti": 0.0, "entrate_finance": 0.0, "contributo": 0.0}],
 "n_mesi_con_dati": 0, "rate": null, "rate_basis": null,
 "avg_contributo_3": 0.0, "avg_contributo_12": 0.0, "savings_rate": 0.0,
 "stats": {"quota_investita": null, "costanza_pac": null, "versamento_medio": null,
           "versamento_mediano": null, "capacita_di_risparmio": null, "pac_sostenibile": null}}
```
`monthly` = ultimi 12 mesi chiusi (padding, ordine crescente). `avg_contributo_3/12` = media semplice
sugli ultimi 3/12 elementi di `monthly`. `configured=false` se entrambe le liste sono vuote.
`missing_categories` = nomi configurati senza riga in `categories`. `pending_count` e
`inconsistent_count` contano i 12 mesi chiusi + mese corrente. `savings_rate` =
`insights.savings_rate_fraction(income_tot, expense_tot)` sugli stessi 12 mesi chiusi.

**`GET /finance/goals`** → 200 `[Goal]`, ordine `id` crescente.
`Goal = {"id","title","target_amount","start_date":"YYYY-MM-DD","due_date":"YYYY-MM-DD"|null,
"progress","remaining","pct","eta_month":"YYYY-MM"|null,"status","on_track":bool|null}`.
**`POST /finance/goals`** `{"title": str 1..120, "target_amount": float > 0, "start_date":
"YYYY-MM-DD"|null (null → oggi nel fuso utente), "due_date": "YYYY-MM-DD"|null}` → 201 `Goal`.
**`PATCH /finance/goals/{id}`** stessi campi opzionali → 200 `Goal`. **`DELETE /finance/goals/{id}`** → 204.
Errori: 422 validazione FastAPI; `due_date < start_date` → 422 `"La scadenza non può precedere la data
di inizio."` (`DUE_BEFORE_START_MESSAGE`); id inesistente → 404 `"Obiettivo non trovato."`
(`GOAL_NOT_FOUND_MESSAGE`).

**`GET /finance/scenario?category=<nome>&reduce_pct=<int 1..100>`** → 200
```json
{"category": "CategoriaSpesaX", "monthly_expense_avg": 0.0, "monthly_delta": 0.0,
 "rate_before": 0.0, "rate_after": 0.0,
 "goals": [{"id": 1, "status_before": "projected", "eta_month_before": "2027-05",
            "status_after": "projected", "eta_month_after": "2027-03"}]}
```
`monthly_expense_avg` = media mensile della spesa della categoria su `W12`; `monthly_delta =
monthly_expense_avg × reduce_pct / 100`; `rate_after = rate_before + monthly_delta` (se `rate_before`
è null, entrambi null e gli stati restano `insufficient_data`). Categoria assente → 404
`"Categoria non trovata."` (`CATEGORY_NOT_FOUND_MESSAGE`); categoria in una delle due liste → 422
`"La categoria fa parte del perimetro Finanza."` (`CATEGORY_IN_PERIMETER_MESSAGE`).

**`GET /finance/pac-simulation?monthly=<float>&years=<int>&annual_return_pct=<float, default 0>`** → 200
```json
{"monthly": 100.0, "years": 1, "annual_return_pct": 0.0,
 "total_contributed": 1200.0, "projected_value": 1200.0,
 "yearly": [{"year": 1, "contributed": 1200.0, "value": 1200.0}]}
```
Validazione manuale nel router (422 con `{"detail": "<messaggio>"}`):
`0 < monthly ≤ 1000000` altrimenti `"Importo mensile non valido."` (`PAC_MONTHLY_MESSAGE`);
`1 ≤ years ≤ 50` intero altrimenti `"Durata non valida: da 1 a 50 anni."` (`PAC_YEARS_MESSAGE`);
`−50 ≤ annual_return_pct ≤ 50` altrimenti `"Rendimento non valido: da -50 a 50%."` (`PAC_RETURN_MESSAGE`).
Parametri non numerici → stesso messaggio del campo (dichiararli `str` e convertire nel router).

**`POST /finance/advice`** body facoltativo `{"simulation": {"monthly": float, "years": int,
"annual_return_pct": float} | null}` → 200 `{"text": str, "model": str, "disclaimer": ADVICE_DISCLAIMER}`.
La simulazione è **ricalcolata dal backend** con R9 dai tre input (stesse validazioni e messaggi 422);
nessun numero del client entra nel payload. Nessuna persistenza. Errori con le **stesse costanti** di
`routers/ai.py`: 400 `_NOT_CONFIGURED_MESSAGE`, 503 `_UNAVAILABLE_MESSAGE`, 504 `_DEADLINE_MESSAGE`,
502 `redact(str(exc))` come in `/ai/query`. Perimetro non configurato → 409 `"Configura le categorie
Finanza in Impostazioni."` (`PERIMETER_NOT_CONFIGURED_MESSAGE`) senza chiamare il provider.

## Payload AI — campo per campo (D1.3)
```json
{"periodo": {"da": "YYYY-MM", "a": "YYYY-MM"},
 "categorie_finance_versamenti": ["<nome>"], "categorie_finance_entrate": ["<nome>"],
 "contributo_mensile": [{"mese": "YYYY-MM", "versamenti": 0.0, "entrate_finance": 0.0, "contributo": 0.0}],
 "media_contributo_3": 0.0, "media_contributo_12": 0.0, "tasso_risparmio": 0.0,
 "statistiche": {"quota_investita": null, "costanza_pac": null, "versamento_medio": null,
                 "versamento_mediano": null, "capacita_di_risparmio": null, "pac_sostenibile": null},
 "top_spese": [{"categoria": "<nome>", "media_mensile": 0.0}],
 "obiettivi": [{"titolo": "<titolo>", "importo": 0.0, "scadenza": "YYYY-MM-DD"|null,
                "avanzamento": 0.0, "percentuale": 0.0, "mese_stimato": "YYYY-MM"|null, "stato": "<status>"}],
 "simulazione_pac": {"mensile": 0.0, "anni": 0, "rendimento_annuo_ipotesi_utente_pct": 0.0,
                     "totale_versato": 0.0, "valore_proiettato": 0.0} }
```
`simulazione_pac` presente solo se la pagina l'ha inviata. Non partono: id, righe di transazione,
`comment`, `tag`, `account`, conti, `pending_count`, `inconsistent*`, `missing_categories`, date di
creazione, `yearly`. Nessun tool nella chiamata.

**`ADVICE_SYSTEM_PROMPT`** (italiano, in `gemini.py`), contenuto obbligatorio:
1) commenta solo i numeri del JSON, non introdurre cifre assenti; 2) "contributo al risparmio" =
versamenti Finance − + entrate Finance +; 3) suggerisci comportamenti su **importo del PAC, costanza e
tempi**, coerenti con `pac_sostenibile` (mai un importo mensile superiore); 4) puoi indicare spese in
`top_spese` da ridurre; 5) **non consigliare mai prodotti, ISIN, titoli, fondi, ETF, azioni, criptovalute
o asset specifici, né stimare rendimenti**; il rendimento della simulazione è un'ipotesi dell'utente;
6) massimo 200 parole; 7) termina con il testo letterale di `ADVICE_DISCLAIMER`; 8) per il totale dei
risparmi usa l'espressione 'saldo cumulato'.

## ADR
- **ADR-0044 (Accepted, 2026-12-26)** "Finanza, PAC e obiettivi di risparmio": obiettivo del blocco (a)(b)(c);
  due chiavi di perimetro e R2 (tipo coerente, `inconsistent_count`); formula D2 letterale; R4-R5; D3;
  R8; simulatore R9 con rendimento solo dell'utente (D8); AI commento-only senza tool, payload della
  sezione precedente, nomi reali solo a runtime (D1.3); limite "nessun consiglio su prodotti" e
  `ADVICE_DISCLAIMER`; `savings_goals` conservata dall'azzeramento.
- Rettifiche: ADR-0027 (10 chiavi, tipo lista) · ADR-0038 (azzeramento conserva `savings_goals`) ·
  ADR-0023 (secondo percorso AI senza tool) · ADR-0033 (rotta `/finanza`) · ADR-0034 (restore da backup
  < 0009 → tabella vuota).

## Convenzioni per tutte le schede
- `<SCRATCH>` = cartella scratch della sessione, passata dal thread principale nel prompt.
- Esito: `<SCRATCH>/finanza/Tn-esito.md`, max 15 righe (file toccati, simboli, test aggiunti, dubbi).
  Il thread principale esegue i comandi del criterio di completamento, legge l'esito e fa i commit.
- Tutti gli esecutori sono agenti di progetto senza Bash (dopo T1): `finance-agent`, `schema-agent`,
  `backup-agent`, `ai-agent`, `react-ui-agent`, `docs-agent` con tools `Read, Grep, Glob, Edit, Write`;
  `review-agent` con `Read, Grep, Glob`. Nessun `general-purpose`.
- **Review di sessione** = `review-agent` (Opus). Il thread principale salva prima il diff della sessione
  in `<SCRATCH>/finanza/Sn-diff.patch`; il brief elenca i file da leggere per intero; esito
  Critical/Important/Minor con file:riga in `<SCRATCH>/finanza/Sn-review.md`.
- **Build frontend**: `npm run build` / `npm run lint` falliscono per il wrapper rtk/fnm. Si usa node
  diretto da `frontend/`: `tsc -b`, `vite build`, `oxlint` da `node_modules`, eseguiti dal thread
  principale e dichiarati nel report di sessione. Nelle schede: "build frontend (Convenzioni)".
- **Lessico vietato**: nei testi in italiano (UI, prompt, messaggi, documenti) per il totale dei risparmi
  si usa solo "saldo cumulato". Controllo: `git grep -i patrimon -- backend/app frontend/src` = 0 righe.
- Vietato per tutti: file `.env*`, `secrets/`, `docker-compose*.yml`, `data/`, DB vivo; heredoc;
  dipendenze nuove; nomi reali (categorie, conti, importi) in file tracciati; il lessico vietato sopra;
  `batch_alter_table` su `transactions`; consigli o nomi di prodotti finanziari nei testi.
- Fixture inventate ammesse: `CategoriaFinA` (Finance −), `CategoriaFinB` (Finance +),
  `CategoriaSpesaX`, `CategoriaEntrataY` (entrata non Finance), conto `ContoFinA`, titolo
  `"Obiettivo di prova"`, commento `"commento-segreto"`. Orologio congelato a `2026-11-15 10:00`
  Europe/Rome (pattern di `test_insights_tz_regression.py`).

---

## Avvio di ogni sessione (thread principale)
Il branch `finanza-obiettivi` è pubblicato su origin: **niente rebase e niente force push**, mai.
Il 14.6 è su `master` (merge `--no-ff`) e il branch lo contiene (`git merge master`, merge `41e2640`).
Se `master` avanza ancora, a inizio sessione si ripete `git merge master` dentro `finanza-obiettivi`
(mai rebase).
Precondizioni a ogni avvio (se una fallisce: STOP):
- `alembic heads` = `0008` in S1 (da S2 in poi `0009`, una sola riga);
- `pytest backend/tests -q` = numero di `master` in S1 (riportarlo nel report), poi numero della
  sessione precedente;
- produzione non toccata (nessun `docker compose` sullo stack di produzione, DB vivo mai aperto);
- piano presente in `docs/superpowers/plans/finanza-obiettivi-plan.md`.

## Sessioni (max 3 task) e checkpoint
- **S1**: T1 agenti (**primo commit della sessione**: gli agenti senza Bash esistono già per T2 e T3) ·
  T2 revision 0009 · T3 chiavi settings → review-agent
- **S2**: T4 azzeramento/restore · T5 service base · T6 service R8 + simulatore → review-agent
- **S3**: T7 router · T8 consigli AI → review-agent → **CP1**
- **S4**: T9 Impostazioni · T10 pagina base · T11 sezione PAC → review-agent
- **S5**: T12 scenario + consigli in pagina · T13 sidebar (debito 13) → review-agent → **CP2**
- **S6**: T14 documentazione e versione → review-agent finale whole-branch → gate

---

### T1 — `finance-agent`, `docs-agent`, `review-agent` e agenti senza Bash (primo commit di S1)
1. **Obiettivo**: creare l'agente specialista `finance-agent` e i due agenti di servizio, togliere Bash
   dagli agenti di progetto.
2. **Input**: nessuno.
3. **File**: crea `.claude/agents/finance-agent.md`, `.claude/agents/docs-agent.md`,
   `.claude/agents/review-agent.md`; modifica il frontmatter `tools:` di
   `.claude/agents/schema-agent.md`, `backup-agent.md`, `dashboard-agent.md`, `react-ui-agent.md`,
   `ai-agent.md`, `ingestion-agent.md` se presente (togli solo `Bash`); `.claude/agents/README.md`
   (se non esiste: crealo con l'elenco degli agenti, una riga ciascuno); `CLAUDE.md` sezione
   "Sottoagenti di progetto" (aggiungi `finance-agent`, `docs-agent`, `review-agent`, nota "nessun agente
   ha Bash: i comandi li esegue il thread principale").
4. **Contratto**: frontmatter di `finance-agent.md`:
   `name: finance-agent`, `model: sonnet`, `tools: Read, Grep, Glob, Edit, Write`,
   `description: "pagina /finanza, perimetro Finance, contributo al risparmio, PAC, proiezioni deterministiche, payload AI"`.
   Corpo: obiettivo del blocco (a)(b)(c); regole R1-R9 copiate da questo piano; formula D2; regola 9
   (solo fixture inventate); nessun consiglio su prodotti; AI solo commento, mai scritture; rimando a
   `docs/superpowers/plans/finanza-obiettivi-plan.md`.
   `docs-agent.md`: `name: docs-agent`, `model: haiku`, `tools: Read, Grep, Glob, Edit, Write`,
   `description: "documenti, ADR, registro, fixture e testi meccanici"`; corpo: regola 9 (solo
   segnaposto), lessico vietato delle Convenzioni, nessun codice applicativo.
   `review-agent.md`: `name: review-agent`, `model: opus`, `tools: Read, Grep, Glob`,
   `description: "review in sola lettura di un diff salvato in scratch: Critical/Important/Minor con file:riga"`;
   corpo: legge il diff indicato e i file elencati nel brief, verifica i numeri di riga con Grep, non
   modifica nulla, controlla regole 1-9 di CLAUDE.md e i contratti del piano.
5. **Passi**: 1) leggi un agente esistente per il formato; 2) crea i tre agenti; 3) togli `Bash`
   da ogni frontmatter; 4) README; 5) CLAUDE.md.
6. **Test**: nessuno automatico. Grep `Bash` in `.claude/agents/*.md` frontmatter = 0.
7. **Completamento**: Grep `^tools:.*Bash` in `.claude/agents` = 0 risultati; i tre nuovi file presenti;
   commit del thread principale con hook superato, **primo commit di S1**.
8. **Vietato**: toccare il corpo degli agenti esistenti oltre a `tools:`; aggiungere tool.
9. **Esecutore**: docs-agent (Haiku). Poiché `docs-agent` nasce in questo task, il thread principale lo
   lancia con `subagent_type` `docs-agent` solo se già caricato; altrimenti esegue T1 direttamente con
   gli stessi vincoli (nessun general-purpose).
10. **Output**: `<SCRATCH>/finanza/T1-esito.md`.

### T2 — Revision 0009 e modello `SavingsGoal`
1. **Obiettivo**: creare la tabella `savings_goals` con revision `0009` e il modello ORM.
2. **Input**: T1 (agente senza Bash). Head attuale `0008` (`backend/alembic/versions/0008_account_aliases.py`).
3. **File**: crea `backend/alembic/versions/0009_savings_goals.py`; modifica `backend/app/models.py`
   (classe `SavingsGoal` dopo `AccountAlias`); crea `backend/tests/test_savings_goals_schema.py`.
4. **Contratto**: `revision = "0009"`, `down_revision = "0008"`; `upgrade()` = `op.create_table(
   "savings_goals", ..., sqlite_autoincrement=True)` con colonne e CHECK della sezione Schema (nomi
   esatti); `downgrade()` = `op.drop_table("savings_goals")`. `class SavingsGoal(Base)`,
   `__tablename__ = "savings_goals"`, stesse colonne e `__table_args__` con gli stessi `CheckConstraint`.
5. **Passi**: 1) leggi `0008_account_aliases.py` (stile intestazione); 2) scrivi `0009`; 3) aggiungi
   `SavingsGoal`; 4) leggi `test_chat_schema.py` (pattern DB temporaneo + upgrade); 5) scrivi i test.
6. **Test** `test_savings_goals_schema.py`: `test_upgrade_creates_table` (presente dopo `upgrade head`);
   `test_downgrade_drops_table` (assente dopo `downgrade 0008`); `test_title_blank_rejected` (`"  "` →
   IntegrityError); `test_target_not_positive_rejected` (`0` → IntegrityError);
   `test_due_before_start_rejected` (start `2026-05-01`, due `2026-04-30` → IntegrityError);
   `test_valid_insert` (`"Obiettivo di prova"`, `1000.0`, start `2026-01-01`, due null → 1 riga);
   `test_ids_not_reused` (insert, delete, insert → id 2).
7. **Completamento**: `pytest backend/tests/test_savings_goals_schema.py -q` = 7 passed; `alembic heads`
   = 1 riga `0009 (head)`; `pytest backend/tests/test_fts_triggers.py
   backend/tests/test_account_aliases_schema.py -q` verdi invariati.
8. **Vietato**: toccare revision esistenti, trigger FTS, `alembic/env.py`; FK verso altre tabelle.
9. **Esecutore**: schema-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T2-esito.md`.

### T3 — Chiavi `finance_income_categories` e `finance_expense_categories`
1. **Obiettivo**: aggiungere le due chiavi lista alla whitelist di `/settings`.
2. **Input**: T1.
3. **File**: `backend/app/services/settings.py` (`WHITELIST`, lettura in `get_effective`, scrittura in
   `set_values`); `backend/app/routers/settings.py` solo se lo schema del PUT limita i tipi a
   str/int/bool; crea `backend/tests/test_settings_finance_categories.py`; aggiorna i test che contano 8
   chiavi (Grep in `backend/tests/` per `WHITELIST` e per `== 8`); `backend/tests/test_clock.py`
   (assert sulle chiavi con `validate`, vedi punto 6).
4. **Contratto**: tipo `list[str]`, default `[]`, nessuna `env_attr`, applicazione immediata (come
   `theme`). Persistenza JSON in `settings.value` (`json.dumps(value, ensure_ascii=False)` /
   `json.loads`). **Scelta**: la validazione passa dal campo `validate` della voce `WHITELIST`
   (stesso meccanismo di `timezone` e `ai_model`), le due voci aggiunte in coda al dict.
   `validate_category_list(value: object) -> list[str]`: solo lista di stringhe; `strip()`;
   scarta vuote; dedup mantenendo l'ordine; max 50; altrimenti `ValueError("Elenco categorie non
   valido.")` → 422. Nessun controllo di esistenza. In `set_values`, dopo il merge con i valori effettivi,
   intersezione non vuota tra le due liste → 422 `"Una categoria non può stare in entrambe le liste
   Finanza."` (costante `FINANCE_OVERLAP_MESSAGE`).
5. **Passi**: 1) leggi `WHITELIST` e il collegamento di `validate_timezone`; 2) supporto al tipo lista;
   3) le due voci; 4) validazione incrociata; 5) test che contano 8 → 10; 6) nuovi test.
6. **Test** `test_settings_finance_categories.py`: `test_defaults_empty` (entrambe `[]`);
   `test_put_and_get_roundtrip` (income `["CategoriaFinB"]`, expense `["CategoriaFinA"]`);
   `test_strip_dedup` (`[" CategoriaFinA ","CategoriaFinA",""]` → `["CategoriaFinA"]`);
   `test_not_a_list_rejected` (`"CategoriaFinA"` → 422 `"Elenco categorie non valido."`);
   `test_non_string_item_rejected` (`[1]` → 422); `test_too_many_rejected` (51 → 422);
   `test_overlap_rejected` (stessa `CategoriaFinA` in entrambe → 422 `FINANCE_OVERLAP_MESSAGE`);
   `test_overlap_against_stored` (expense salvata `["CategoriaFinA"]`, poi PUT solo income
   `["CategoriaFinA"]` → 422); `test_unknown_category_accepted` (`["CategoriaInesistente"]` → 200);
   `test_whitelist_has_ten_keys` (10).
   **Eccezioni dichiarate ai test esistenti** (vedi "Registro eccezioni ai test"): conteggio chiavi
   8 → 10; `test_clock.py` (assert `[key for key, spec in WHITELIST.items() if "validate" in spec]`)
   passa da `["timezone", "ai_model"]` a `["timezone", "ai_model", "finance_income_categories",
   "finance_expense_categories"]` — **terza eccezione**. Nessun altro assert di `test_clock.py` cambia.
7. **Completamento**: `pytest backend/tests/test_settings_finance_categories.py -q` = 10 passed;
   `pytest backend/tests -q -k "settings or clock"` verde.
8. **Vietato**: toccare la blacklist; cambiare il comportamento delle 8 chiavi esistenti.
9. **Esecutore**: finance-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T3-esito.md`.

### T4 — Azzeramento e restore con `savings_goals`
1. **Obiettivo**: provare che l'azzeramento conserva `savings_goals` e il restore di un backup `0008` la crea vuota.
2. **Input**: T2 (`SavingsGoal`).
3. **File**: `backend/app/routers/data.py` (solo il commento che elenca le tabelle conservate vicino a
   `RESET_TABLES`); `backend/tests/test_data_reset.py`; `backend/tests/test_backup_router.py`.
4. **Contratto**: `RESET_TABLES` **invariata**.
5. **Passi**: 1) aggiorna il commento; 2) in `test_data_reset.py` aggiungi un `SavingsGoal` al seed e
   all'elenco delle conservate; 3) in `test_backup_router.py` copia il pattern di un test di restore
   esistente (Grep `upgrade_schema_to_head`) per un backup a `0008`.
6. **Test**: `test_reset_keeps_savings_goals` (1 obiettivo `"Obiettivo di prova"`, `POST /data/reset`
   con `confirm_text "AZZERA"` → count 1); `test_restore_from_0008_creates_empty_goals` (dopo il
   restore: tabella presente, count 0, revision `0009`).
7. **Completamento**: `pytest backend/tests/test_data_reset.py backend/tests/test_backup_router.py -q`
   verdi (precedenti + 2).
8. **Vietato**: modificare `RESET_TABLES`, `backup.py`, `_alembic_config()`.
9. **Esecutore**: backup-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T4-esito.md`.

### T5 — Service `finance.py`: perimetro, contributo, rate, obiettivi, scenario
1. **Obiettivo**: calcoli deterministici R1-R7 nel nuovo service.
2. **Input**: T2 (`SavingsGoal`), T3 (chiavi lette con `settings.get_effective(session, "<chiave>")` → `list[str]`).
3. **File**: crea `backend/app/services/finance.py`; crea `backend/tests/test_finance_service.py`.
   Riusa senza modificarli: `services/clock.py` (`user_tz`, `local_now`), `services/insights.py`
   (`savings_rate_fraction`).
4. **Contratto**:
   - `ADVICE_DISCLAIMER: str = "Indicazioni generali basate sui tuoi dati, non è consulenza finanziaria."`
   - `class CategoryNotFound(Exception)`, `class CategoryInPerimeter(Exception)`.
   - `perimeter(session) -> tuple[list[str], list[str]]` (income, expense).
   - `now_local(session) -> datetime` (R1).
   - `monthly_contributions(session, *, now: datetime, months: int = 12) -> list[dict]`
     (`{"month","versamenti","entrate_finance","contributo"}`, ultimi `months` mesi chiusi, padding).
   - `current_month_contribution(session, *, now: datetime) -> dict`.
   - `rate(session, *, now: datetime) -> tuple[float | None, int | None, int]` (rate, rate_basis, n_mesi_con_dati; R4).
   - `inconsistent(session, *, now: datetime) -> list[dict]` (`{"category","type","count"}`, R2).
   - `goal_view(session, goal: SavingsGoal, *, now: datetime, rate: float | None) -> dict` (forma `Goal`, R5).
   - `top_expenses(session, *, now: datetime, limit: int = 5) -> list[dict]` (`{"categoria","media_mensile"}`, R7).
   - `scenario(session, *, category: str, reduce_pct: int) -> dict` (forma API; solleva le due eccezioni).
   - `summary(session) -> dict` (forma API; `stats` riempito da T6, in T5 tutte le chiavi a `None`).
   Query SQLAlchemy su `Transaction` join `Category`, gruppi per `func.strftime('%Y-%m', Transaction.date)`,
   filtro `Transaction.date <= now`; nessun SQL testuale con interpolazione.
5. **Passi**: 1) leggi `insights.py` e `clock.py`; 2) `perimeter`, `now_local`; 3) `monthly_contributions`
   e `current_month_contribution`; 4) `rate`; 5) `inconsistent`; 6) `goal_view`; 7) `top_expenses`;
   8) `scenario`; 9) `summary`; 10) test.
6. **Test** `test_finance_service.py`:
   - `test_contribution_formula`: ott 2026 FinA expense 200 + FinB income 50 → contributo `250.0`, versamenti `200.0`, entrate_finance `50.0`.
   - `test_account_name_ignored`: conto `ContoFinA`, categoria `CategoriaSpesaX` → contributo `0.0`.
   - `test_pending_excluded_and_counted`: `category_id NULL`, `category_raw "CategoriaFinA"` → contributo `0.0`, `pending_count 1`.
   - `test_inconsistent_type_excluded`: FinA con `type income` 80 → contributo `0.0`, `inconsistent == [{"category":"CategoriaFinA","type":"income","count":1}]`.
   - `test_future_excluded`: FinA il `2026-12-01` → nessun effetto.
   - `test_padding_twelve_months`: `len(monthly) == 12`, primo `"2025-11"`, ultimo `"2026-10"`.
   - `test_rate_basis_12`: 12 mesi chiusi da 100 → `(100.0, 12, 12)`.
   - `test_rate_short_history`: 4 mesi lug-ott 2026 da 100 → `(100.0, 4, 4)`.
   - `test_rate_sparse_months`: FinA 120 a gen, mag, ott 2026 → `n 3`, span 10, rate `36.0`, basis 10.
   - `test_rate_insufficient`: 2 mesi con dati → `(None, None, 2)`, obiettivo `"insufficient_data"`.
   - `test_goal_projected`: target 1000, start `2026-01-01`, progress 600, rate 100 → `eta_month "2027-03"`, `pct 60.0`, `remaining 400.0`.
   - `test_goal_reached`: progress ≥ target → `"reached"`, `eta_month None`.
   - `test_goal_unreachable`: FinA 100 a gen, feb, mar 2025 e nulla dopo → rate `0.0` (finestra nov 2025-ott 2026) → `"unreachable"`.
   - `test_on_track_false`: due `2027-01-31`, eta `"2027-03"` → `on_track False`.
   - `test_scenario_delta`: CategoriaSpesaX 300/mese per 12 mesi, 10% → `monthly_delta 30.0`.
   - `test_scenario_in_perimeter`: `CategoriaFinA` → `CategoryInPerimeter`.
   - `test_scenario_unknown`: `CategoriaFantasma` → `CategoryNotFound`.
   - `test_top_expenses_excludes_finance`: `CategoriaFinA` assente dalla top-5.
   - `test_missing_categories`: config `["CategoriaFantasma"]` → in `missing_categories`.
7. **Completamento**: `pytest backend/tests/test_finance_service.py -q` = 19 passed; `pytest backend/tests -q -k insights` invariato.
8. **Vietato**: modificare `insights.py`, `clock.py`, la dashboard.
9. **Esecutore**: finance-agent, **Sonnet effort high**.
10. **Output**: `<SCRATCH>/finanza/T5-esito.md`.

### T6 — Service: statistiche R8 e simulatore R9
1. **Obiettivo**: aggiungere `stats` alla summary e la funzione di simulazione PAC.
2. **Input**: T5 (`finance.py`: `rate`, finestre, `perimeter`, `summary`).
3. **File**: `backend/app/services/finance.py`; crea `backend/tests/test_finance_stats.py`.
4. **Contratto**:
   - `financial_stats(session, *, now: datetime) -> dict` → chiavi `quota_investita`, `costanza_pac`,
     `versamento_medio`, `versamento_mediano`, `capacita_di_risparmio`, `pac_sostenibile` (R8);
     `summary()` la usa per `stats`.
   - `class InvalidSimulation(ValueError)` con l'attributo `message` uguale a una delle costanti
     `PAC_MONTHLY_MESSAGE = "Importo mensile non valido."`, `PAC_YEARS_MESSAGE = "Durata non valida: da 1 a
     50 anni."`, `PAC_RETURN_MESSAGE = "Rendimento non valido: da -50 a 50%."` (definite qui, importate dal router).
   - `simulate_pac(monthly: float, years: int, annual_return_pct: float = 0.0) -> dict` (R9, forma API).
     Validazione: `0 < monthly ≤ 1_000_000`, `1 ≤ years ≤ 50`, `-50 ≤ annual_return_pct ≤ 50`, valori finiti.
   - Mediana con `statistics.median` (libreria standard).
5. **Passi**: 1) `financial_stats`; 2) collega a `summary`; 3) costanti ed eccezione; 4) `simulate_pac`; 5) test.
6. **Test** `test_finance_stats.py`:
   - `test_quota_investita`: 12 mesi chiusi con `CategoriaEntrataY` 2000 e FinA 200 → `0.1`.
   - `test_quota_null_without_income`: nessuna entrata → `None`.
   - `test_costanza_pac`: 12 mesi di finestra, versamenti in 9 → `0.75`.
   - `test_versamento_medio_mediano`: versamenti 100, 100, 400 (3 mesi) → medio `200.0`, mediano `100.0`.
   - `test_capacita_e_pac_sostenibile`: 12 mesi con entrate 2000, `CategoriaSpesaX` 1500, FinA 300 → capacità `500.0`, sostenibile `500.0`.
   - `test_pac_sostenibile_floor_zero`: entrate 1000, spese 1200 → capacità `-200.0`, sostenibile `0.0`.
   - `test_stats_null_when_insufficient`: 2 mesi con dati → `quota_investita`, `costanza_pac`, `versamento_*` `None`.
   - `test_simulate_zero_return`: `(100, 1, 0)` → `total_contributed 1200.0`, `projected_value 1200.0`, `yearly` di 1 elemento.
   - `test_simulate_positive_return`: `(100, 1, 12)` → `projected_value` = `round(100*(1+r)*((1+r)**12-1)/r, 2)` con `r = 1.12**(1/12)-1` (≈ 1276.6).
   - `test_simulate_negative_return`: `(100, 2, -10)` → `projected_value < 2400.0`, `len(yearly) == 2`.
   - `test_simulate_invalid_monthly`: `0` → `InvalidSimulation` con `PAC_MONTHLY_MESSAGE`.
   - `test_simulate_invalid_years`: `51` → `PAC_YEARS_MESSAGE`.
   - `test_simulate_invalid_return`: `50.5` → `PAC_RETURN_MESSAGE`.
7. **Completamento**: `pytest backend/tests/test_finance_stats.py backend/tests/test_finance_service.py -q` = 13 + 19 passed.
8. **Vietato**: stimare rendimenti; leggere il rendimento da DB o da settings; dipendenze nuove (no numpy).
9. **Esecutore**: finance-agent, **Sonnet effort high**.
10. **Output**: `<SCRATCH>/finanza/T6-esito.md`.

### T7 — Router `/finance` (summary, goals, scenario, pac-simulation)
1. **Obiettivo**: esporre il service via HTTP con i contratti della sezione API (escluso `advice`).
2. **Input**: T2 (`SavingsGoal`), T5 e T6 (funzioni, eccezioni e costanti di `services/finance.py`).
3. **File**: crea `backend/app/routers/finance.py`; `backend/app/main.py` (`include_router` come gli
   altri); crea `backend/tests/test_finance_router.py`; aggiungi un caso al test della regola 7 (Grep
   `test_rule7_paths.py`).
4. **Contratto**: endpoint e messaggi letterali della sezione API; costanti di modulo
   `GOAL_NOT_FOUND_MESSAGE`, `DUE_BEFORE_START_MESSAGE`, `CATEGORY_NOT_FOUND_MESSAGE`,
   `CATEGORY_IN_PERIMETER_MESSAGE`; Pydantic `GoalCreate`, `GoalUpdate`, `GoalOut`; scritture in
   `with maintenance.writer():`; `start_date` null → `finance.now_local(session).date()`; `updated_at`
   aggiornato a ogni PATCH; `pac-simulation` riceve i tre parametri come `str | None`, converte e
   mappa `InvalidSimulation` a `HTTPException(422, detail=exc.message)`.
5. **Passi**: 1) leggi `routers/accounts.py` (pattern writer e sessione); 2) modelli e GET; 3) POST,
   PATCH, DELETE; 4) scenario; 5) pac-simulation; 6) registra in `main.py`; 7) test.
6. **Test** `test_finance_router.py`: `test_summary_unconfigured` (`configured False`, `rate None`);
   `test_summary_configured` (`len(monthly) == 12`, chiave `stats` con 6 chiavi);
   `test_create_goal_default_start` (start null → `"2026-11-15"`); `test_create_goal_blank_title_422`;
   `test_create_goal_due_before_start_422` (messaggio letterale); `test_patch_goal`;
   `test_patch_missing_404` (messaggio letterale); `test_delete_goal_204`; `test_list_goals_order`;
   `test_scenario_unknown_404`; `test_scenario_in_perimeter_422`; `test_scenario_ok`;
   `test_pac_simulation_ok` (`monthly=100&years=1` → `projected_value 1200.0`);
   `test_pac_simulation_non_numeric_422` (`monthly=abc` → `PAC_MONTHLY_MESSAGE`);
   `test_pac_simulation_years_422`; `test_rule7_finance_no_paths_or_secrets`.
7. **Completamento**: `pytest backend/tests/test_finance_router.py -q` = 16 passed; `pytest backend/tests -q` intero verde.
8. **Vietato**: rotte SPA, endpoint `advice`, modifiche al service salvo bug (annotati nell'esito).
9. **Esecutore**: finance-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T7-esito.md`.

### T8 — Consigli AI (`comment()` e `POST /finance/advice`)
1. **Obiettivo**: far commentare all'AI i numeri calcolati, senza tool, senza persistenza, senza consigli su prodotti.
2. **Input**: T5-T6 (`summary`, `financial_stats`, `top_expenses`, `goal_view`, `simulate_pac`,
   `ADVICE_DISCLAIMER`), T7 (`routers/finance.py`).
3. **File**: `backend/app/ai/provider.py` (`AIProvider.comment`); `backend/app/ai/providers/gemini.py`
   (`GeminiProvider.comment`, `ADVICE_SYSTEM_PROMPT`); `backend/app/services/finance.py`
   (`build_advice_payload`); `backend/app/routers/finance.py` (endpoint, `PERIMETER_NOT_CONFIGURED_MESSAGE`,
   modello `AdviceRequest`); crea `backend/tests/test_finance_advice.py`.
4. **Contratto**:
   - `AIProvider.comment(self, payload: dict, session) -> AIAnswer`; default `raise NotImplementedError`.
   - `GeminiProvider.comment`: una chiamata `client.interactions.create` **senza tool**; system prompt =
     `ADVICE_SYSTEM_PROMPT` + `current_date_line()` nel fuso utente; input = `json.dumps(payload,
     ensure_ascii=False)`; stessa catena `_auto_chain`, stessi `REQUEST_TIMEOUT_SECONDS` e
     `ASK_DEADLINE_SECONDS`, stesse eccezioni di `answer` (il router mappa 503/504/502 allo stesso modo).
   - `ADVICE_SYSTEM_PROMPT`: gli 8 punti della sezione Payload AI; contiene letteralmente
     `ADVICE_DISCLAIMER` (importato da `services/finance.py`).
   - `build_advice_payload(session, simulation: dict | None) -> dict`: esattamente le chiavi della sezione
     Payload AI; `simulazione_pac` solo se `simulation` non è None, ricalcolata con `simulate_pac`.
   - Endpoint: perimetro vuoto → 409 senza chiamare il provider; simulazione invalida → 422 con il
     messaggio fisso; provider tramite `ai_router.get_ai_provider`; costanti d'errore importate da
     `routers/ai.py`; risposta `{"text","model","disclaimer"}`.
5. **Passi**: 1) leggi `GeminiProvider.answer` e `_auto_chain`; 2) `comment` nell'ABC; 3) implementazione
   Gemini; 4) `build_advice_payload`; 5) endpoint; 6) test (pattern fake provider di `test_ai_router.py`
   e `client_factory` di `GeminiProvider`).
6. **Test** `test_finance_advice.py`: `test_payload_keys_exact` (chiavi radice senza simulazione = 10);
   `test_payload_with_simulation` (`{"monthly":100,"years":1,"annual_return_pct":0}` → `valore_proiettato 1200.0`);
   `test_payload_has_no_forbidden_fields` (`json.dumps` non contiene `"commento-segreto"`, `"ContoFinA"`,
   `"account"`, `"comment"`, `"tag"`, `"yearly"`); `test_payload_has_real_names` (`"CategoriaFinA"`,
   `"Obiettivo di prova"`); `test_prompt_has_disclaimer_and_ban` (`ADVICE_DISCLAIMER` e `"ISIN"` in
   `ADVICE_SYSTEM_PROMPT`); `test_advice_ok` (200 con `text`, `model`, `disclaimer`);
   `test_advice_not_configured_400`; `test_advice_perimeter_empty_409` (provider non chiamato);
   `test_advice_invalid_simulation_422`; `test_advice_unavailable_503`; `test_advice_deadline_504`
   (messaggi letterali uguali a `/ai/query`); `test_advice_writes_nothing` (conteggi `chat_sessions`,
   `chat_messages`, `savings_goals` invariati); `test_gemini_comment_sends_no_tools`.
7. **Completamento**: `pytest backend/tests/test_finance_advice.py -q` = 13 passed; `pytest backend/tests -q -k ai` invariato.
8. **Vietato**: nuovi tool nel registry; modificare `answer`, `TOOLS`, `SYSTEM_PROMPT`; persistenza;
   nomi di prodotti finanziari nei testi salvo l'elenco dei divieti del prompt; lessico vietato
   (Convenzioni) nel prompt e nei messaggi.
9. **Esecutore**: ai-agent, **Sonnet effort high**.
10. **Output**: `<SCRATCH>/finanza/T8-esito.md`.

### T9 — Sezione "Finanza" in `/impostazioni`
1. **Obiettivo**: scegliere le categorie Finance + e Finance − da `/impostazioni`.
2. **Input**: T3 (chiavi, `FINANCE_OVERLAP_MESSAGE`, `"Elenco categorie non valido."`).
3. **File**: `frontend/src/pages/Settings.tsx` (`EditableValues`, hydration, payload esplicito del PUT,
   nuova sezione dopo "Data e ora").
4. **Contratto**: elenco categorie dall'endpoint di lista in `backend/app/routers/categories.py` (Grep
   `@router.get`; se non esiste, scrivilo nell'esito e fermati). Due `fieldset`: legend "Finance +
   (entrate finanziarie)" e "Finance − (versamenti, es. PAC)"; una checkbox per categoria; una categoria
   spuntata in una lista è disabilitata nell'altra; nomi configurati assenti dall'elenco mostrati
   "(non trovata)", spuntati e deselezionabili. Testo d'aiuto: la formula D2 in una riga. Errori 422 con
   `role="alert"`.
5. **Passi**: 1) leggi la sezione AI esistente; 2) campi in `EditableValues`; 3) hydration; 4) payload
   PUT; 5) sezione UI con token semantici.
6. **Test**: se `frontend/package.json` ha uno script `test`, un caso sul payload; altrimenti verifica al CP2.
7. **Completamento**: build frontend (Convenzioni: `tsc -b`, `vite build`, `oxlint`) senza errori.
8. **Vietato**: impostazioni dentro `/finanza`; colori hardcoded; librerie UI nuove; lessico vietato
   (Convenzioni) nei testi italiani.
9. **Esecutore**: react-ui-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T9-esito.md`.

### T10 — Pagina `/finanza`: rotte, avvisi, contributo e obiettivi
1. **Obiettivo**: creare la pagina con avvisi, KPI e grafico del contributo, area Obiettivi.
2. **Input**: T7 (`GET /finance/summary`, CRUD `goals`).
3. **File**: crea `frontend/src/pages/Finance.tsx`; `frontend/src/App.tsx` (route `/finanza`);
   `frontend/src/components/Sidebar.tsx` (voce "Finanza" nell'array `links`); `backend/app/main.py`
   (`SPA_ROUTES` + `"/finanza"`); `backend/tests/test_spa_routing.py` (`_EXPECTED_SPA_ROUTES`).
4. **Contratto**:
   - TanStack Query: chiavi `["finance","summary"]`, `["finance","goals"]`; invalidate dopo ogni mutation.
   - In testa: avviso fisso `ADVICE_DISCLAIMER` (stessa frase, costante TS `ADVICE_DISCLAIMER`).
   - `configured false` → messaggio con link a `/impostazioni`. `pending_count > 0` → avviso con link a
     `/categorie-pending`. `inconsistent_count > 0` → avviso "N movimenti Finance con tipo incoerente non
     conteggiati" con un link per voce a `/transazioni` filtrata per categoria e tipo: leggi i nomi dei
     parametri URL in `frontend/src/pages/Transactions.tsx` (filtri F12); se uno dei due filtri non esiste,
     usa solo quello disponibile e annotalo nell'esito.
   - Sezione "Contributo al risparmio": KPI versamenti Finance −, entrate Finance +, contributo (mese
     corrente, media 3 e 12), tasso di risparmio; formula D2 visibile; grafico Recharts a barre impilate
     (versamenti, entrate) + linea contributo con `chartColors`, `chartGrid`, `chartAxis`, `chartTooltip`
     di `lib/chart-config.ts`.
   - Sezione "Obiettivi (strumento del PAC)": card con titolo, importo, scadenza, barra
     `role="progressbar"` `aria-valuemin=0` `aria-valuemax=100` `aria-valuenow=pct`; stato in testo:
     `reached` "Raggiunto", `projected` "Stima: <mese>", `unreachable` "Non raggiungibile al ritmo attuale",
     `insufficient_data` "Dati insufficienti: servono almeno 3 mesi con movimenti Finance"; dialog crea e
     modifica; elimina con conferma.
5. **Passi**: 1) leggi `Dashboard.tsx` e un pannello di `components/dashboard/`; 2) rotte e sidebar;
   3) `SPA_ROUTES` e test; 4) avvisi; 5) contributo; 6) obiettivi.
6. **Test**: `test_spa_routing.py` con `"/finanza"` atteso.
7. **Completamento**: `pytest backend/tests/test_spa_routing.py -q` verde; build frontend (Convenzioni: `tsc -b`, `vite build`, `oxlint`) senza errori.
8. **Vietato**: pannelli di impostazioni; lessico vietato (Convenzioni) nei testi italiani; colori
   hardcoded; rotte uguali a endpoint.
9. **Esecutore**: react-ui-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T10-esito.md`.

### T11 — Sezione "PAC": statistiche e simulatore
1. **Obiettivo**: mostrare le statistiche R8 e il simulatore PAC con grafico versato contro valore.
2. **Input**: T7 (`summary.stats`, `GET /finance/pac-simulation` e messaggi 422), T10 (`Finance.tsx`).
3. **File**: `frontend/src/pages/Finance.tsx` (eventuale componente `frontend/src/components/finance/PacSection.tsx`
   se il file supera ~400 righe).
4. **Contratto**:
   - Statistiche: quota investita (%), costanza PAC (%), versamento medio, versamento mediano, capacità di
     risparmio, PAC sostenibile; `null` → "n.d." con spiegazione breve.
   - Simulatore: form con `label` per "Importo mensile" (default = `pac_sostenibile` arrotondato, o 100 se
     null), "Anni" (default 10), "Rendimento annuo (ipotesi tua)" (default 0, testo d'aiuto: "non è una
     previsione"); invio esplicito con bottone "Simula"; errori 422 mostrati con `role="alert"`.
   - Risultato: totale versato, valore proiettato, grafico Recharts a linee `yearly` (versato, valore) con
     `chart-config.ts`, tabella accessibile equivalente (`<table>` con `caption`).
   - Lo stato dell'ultima simulazione eseguita resta nella pagina (servirà a T12 per i consigli).
5. **Passi**: 1) statistiche; 2) form; 3) chiamata e grafico; 4) tabella; 5) controllo 375 px con classi responsive.
6. **Test**: script `test` se esiste; altrimenti verifica al CP2.
7. **Completamento**: build frontend (Convenzioni: `tsc -b`, `vite build`, `oxlint`) senza errori.
8. **Vietato**: calcolare la simulazione nel frontend; proporre rendimenti; nomi di prodotti; lessico
   vietato (Convenzioni) nei testi italiani.
9. **Esecutore**: react-ui-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T11-esito.md`.

### T12 — Scenario e consigli AI nella pagina
1. **Obiettivo**: aggiungere lo scenario "riduci X del Y%" e il pannello consigli, funzionante anche con AI spenta.
2. **Input**: T7 (`scenario`), T8 (`advice`, codici 400/409/422/503/504/502), T10-T11 (`Finance.tsx`,
   stato dell'ultima simulazione).
3. **File**: `frontend/src/pages/Finance.tsx`.
4. **Contratto**:
   - Scenario: `select` delle categorie non nel perimetro (endpoint lista categorie meno le due liste),
     input numerico 1-100 con `label`, risultato per obiettivo "prima → dopo".
   - Consigli: bottone "Genera consigli" (POST con `{"simulation": <ultimi input del simulatore> | null}`);
     attesa visibile con `aria-busy` e testo "Sto preparando i consigli…"; risposta in `aria-live="polite"`
     seguita dal `disclaimer` restituito; 400 → "Consigli AI non disponibili: l'AI non è configurata.";
     409 → `detail` con link a `/impostazioni`; 422/503/504/502 → `detail` con `role="alert"`.
     Statistiche, PAC e obiettivi funzionano con AI spenta.
5. **Passi**: 1) scenario; 2) consigli; 3) stati d'errore; 4) controllo 375 px.
6. **Test**: `git grep -i patrimon -- backend/app frontend/src` = 0 righe (eseguito dal thread principale).
7. **Completamento**: build frontend (Convenzioni: `tsc -b`, `vite build`, `oxlint`) senza errori;
   `git grep -i patrimon -- backend/app frontend/src` = 0 righe.
8. **Vietato**: persistere i consigli; chiamate AI automatiche al caricamento; lessico vietato
   (Convenzioni) nei testi italiani.
9. **Esecutore**: react-ui-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T12-esito.md`.

### T13 — Debito 13: sidebar a scomparsa sotto `md`
1. **Obiettivo**: eliminare l'overflow orizzontale sotto 768 px su tutte le pagine.
2. **Input**: T10 (`Sidebar.tsx` con "Finanza").
3. **File**: `frontend/src/components/Sidebar.tsx`; il layout che la contiene (Grep `<Sidebar` in `frontend/src`).
4. **Contratto**: `≥ md` sidebar fissa come oggi. `< md`: sidebar nascosta; barra superiore con bottone
   "Menu" (`aria-expanded`, `aria-controls="sidebar-nav"`); pannello sovrapposto con sfondo; chiusura con
   Escape, clic sullo sfondo e clic su un link; focus al primo link all'apertura, ritorno al bottone alla
   chiusura. Solo classi Tailwind e token semantici.
5. **Passi**: 1) leggi `Sidebar.tsx` e il layout; 2) stato `open` nel layout; 3) bottone e pannello;
   4) Escape e focus.
6. **Test**: script `test` se esiste; altrimenti verifica al CP2 (375 px, tastiera).
7. **Completamento**: build frontend (Convenzioni: `tsc -b`, `vite build`, `oxlint`) senza errori.
8. **Vietato**: dipendenze nuove; cambiare le rotte.
9. **Esecutore**: react-ui-agent, Sonnet, effort medium.
10. **Output**: `<SCRATCH>/finanza/T13-esito.md`.

### T14 — Documentazione, versione e chiusura
1. **Obiettivo**: ADR, stato e versione del blocco.
2. **Input**: esiti T1-T13.
3. **File**: `docs/DECISIONS.md` (ADR-0044 Proposed + rettifiche della sezione ADR); `docs/ARCHITECTURE.md`
   (stato avanzamento, debito 13 ☑, registro rinvii); `CLAUDE.md` (stato del blocco); versione
   `0.1.0-phase14.7` **solo** in due file: `app.version` in `backend/app/main.py` (argomento
   `version=` di `FastAPI(...)`) e l'assert in `backend/tests/test_health_version.py`. Nessuna
   sostituzione nei documenti storici.
4. **Contratto**: ADR-0044 contiene obiettivo (a)(b)(c), formula D2 letterale, R2, R4, R8, R9, D8, la
   scelta D1.3 (dati inviati e non inviati), il limite "nessun consiglio su prodotti" e
   `ADVICE_DISCLAIMER`; stato `Proposed`.
5. **Passi**: 1) ADR-0044; 2) rettifiche; 3) ARCHITECTURE; 4) CLAUDE.md; 5) versione nei due file.
6. **Test**: `backend/tests/test_health_version.py` aggiornato a `0.1.0-phase14.7`.
7. **Completamento**: `pytest backend/tests -q` intero verde; hook pre-commit e `.git/info/personal-denylist` superati.
8. **Vietato**: numeri o nomi reali (solo `<importo>`, `<categoria>`, `<conteggio>`); segnare `Accepted`;
   toccare la versione in file diversi dai due indicati; lessico vietato (Convenzioni).
9. **Esecutore**: docs-agent (Haiku).
10. **Output**: `<SCRATCH>/finanza/T14-esito.md`.

---

## Checkpoint (stack di prova porta 8001, DB **sintetico**)
DB sintetico: `.xlsx` inventato in `<SCRATCH>` (categorie `CategoriaFinA`, `CategoriaFinB`,
`CategoriaSpesaX`, `CategoriaEntrataY`, conto `ContoFinA`, 14 mesi, una riga FinA di tipo entrata per
l'incoerenza, una categoria lasciata in sospeso), importato nello stack di prova con volumi in scratch.
Mai copia del DB vivo, mai file reali.
- **CP1** (fine S3): `/docs` su 8001 → imposta le due chiavi, crea 2 obiettivi, leggi `summary` (con
  `stats`, `inconsistent_count 1`, `pending_count`), `goals`, `scenario`, `pac-simulation` (rendimento 0
  e uno inventato); verifica il conto omonimo escluso.
- **CP2** (fine S5): browser su `/finanza` e `/impostazioni`: avviso fisso, contributo, obiettivi, PAC
  e simulatore, scenario, consigli con AI spenta (messaggio) e accesa (comportamenti, nessun prodotto,
  avviso finale), light e dark, 375 px con sidebar a scomparsa, tastiera; prima del CP2 il thread
  principale verifica `git grep -i patrimon -- backend/app frontend/src` = 0 righe.

## Gate standard (prima del merge)
`pytest backend/tests -q` verde (base + nuovi, 2 skip) · `alembic heads` = 1 riga `0009` · upgrade
0008→0009 e downgrade su DB scratch · build frontend (Convenzioni: `tsc -b`, `vite build`, `oxlint`) ·
test SPA_ROUTES · hook pre-commit + denylist · `git grep -i patrimon -- backend/app frontend/src` = 0
righe · nessun file env o secrets toccato · review-agent finale whole-branch · passaggio della
produzione a `0009` solo su istruzione dell'utente.

## Registro eccezioni ai test esistenti
1. Test che contano le chiavi di `WHITELIST`: 8 → 10 (T3).
2. `test_data_reset.py`: elenco delle tabelle conservate + `savings_goals` (T4). Realizzata negli helper
   `seed_data` (+1 obiettivo) e `kept_state` (+`savings_goals`): anche gli altri test che usano `kept_state`
   ora confrontano `savings_goals`; nessun corpo di test modificato.
3. `test_clock.py`: assert sulle chiavi con `validate` + le due chiavi Finanza (T3).
4. **Emersa in T2, non prevista dalla scheda** (effetto di ogni nuova head, +1 migration): `test_backup_router.py`
   (`migrations_applied` 6→7 e 1→2), `test_chat_session_ids.py` (`upgrade_schema_to_head()` 2→3),
   `test_account_aliases_schema.py` (`_base_revision()` ora parte da 0008, non più dalla head).
5. **T7**: `test_writer_section.py`, `INSIDE_WRITER` + 3 rotte `/finance/goals` (POST, PATCH, DELETE).
6. **T8**: `test_writer_section.py`, `("POST", "/finance/advice")` in `OUTSIDE`.
7. **T10** (dichiarata in S6): `test_spa_routing.py`, `"/finanza"` tra le rotte attese (da 8 a 9, funzione rinominata).
Più l'aggiornamento di versione in `test_health_version.py` (T14), atteso a ogni blocco.

## Registro rinvii
Minor della review S1 (nessun Critical/Important): (1) `test_backup_router.py` commento della catena migration ferma a 0008,
manca 0009; (2) `test_clock.py` commento «le altre sei chiavi non hanno `validate`» da aggiornare con le due chiavi Finanza;
(3) `test_settings_service.py` test `..._the_eight_expected_keys` da rinominare in `..._ten_...`; (4) ~~`services/settings.py`
`_coerce` di una lista letta dal DB non verifica che gli elementi siano `str`~~ **CHIUSO in T5** (scarta i non-stringa, non solleva mai; test dedicato).
Minor della review S2 (nessun Critical/Important; T4-T6): (1) `finance.py` `goal_view`: `remaining` negativo con stato
`reached` (R5 letterale): in T7/T10 mostrare `max(0, remaining)` o nasconderlo; (2) ETA e scenario usano il `rate`
già arrotondato a 2 decimali (decisione dichiarata nel docstring, scarto max 1 mese in casi limite); (3) `on_track` è
null per `reached`/`insufficient_data`/`unreachable` anche con scadenza: la UI mostra lo stato, non «fuori tempo»;
(4) R7/R8 letterali: riga Finance+ con tipo `expense` entra in capacità e top spese; riga Finance− con tipo `income`
entra in `quota_investita` e `savings_rate`; escluderle richiede un emendamento a R7/R8; (5) spesa in sospeso con
`category_raw` in Finance− conta come non-Finance nella capacità (valutare `category_raw.not_in(expense)`);
(6) ~~`simulate_pac`: `contributed` usa `monthly` non arrotondato, mentre la risposta riporta `monthly` arrotondato
(33.333 → `monthly` 33.33, `total_contributed` 400.0): arrotondare `monthly` all'ingresso e aggiornare
`test_finance_stats.py` (~riga 403)~~ **CHIUSO in S3** (`monthly` arrotondato a 2 decimali prima di ogni calcolo; `total_contributed` 399.96, test aggiornato); (7) `years` accetta solo `int`: in T7 il router converte da `str` con `int()` e
rifiuta «10.5»; (8) `_expense_sum_by_category` chiamata prima del guard `if not months` (innocuo, riordinare);
(9) test mancanti in `test_finance_service.py`: limite inferiore e futuro per `pending_count`/`inconsistent`, e R1 con
fuso (transazione alle 09:30 locali dopo l'ora UTC congelata ma prima di `now` locale).
S3/T7: Minor S2 (1) **chiuso** (il router restituisce `remaining` = `max(0, remaining)`, service R5 invariato); (3)
invariato (`on_track` null passa così com'è, la UI mostra lo stato); (7) **chiuso** (`years` "10.5" → 422).
Review S3 (review-agent Opus: 0 Critical, 4 Important **corretti**: target enorme → 500, `on_track` errato oltre l'anno
9999, `Infinity`/`NaN` nel body → 500, test mancanti). Emendamento a R5 introdotto dalla correzione: ETA oltre l'anno
9999 → `unreachable`; nessun tetto su `target_amount` (**confermato al CP1**; da riportare in ADR-0044 a T14).
CP1 superato (tutti i valori coincidono con gli attesi). Nota per T11/T12: in pagina il campo «Importo mensile» del
simulatore è obbligatorio lato UI (pulsante disabilitato finché è vuoto), per non mostrare il 422 a ogni apertura. Minor aperti: (M1) ~~`comment()` duplica il ripiego
`auto` di `answer()` (estrarre un helper in un task che possa toccare `answer`)~~ **CHIUSO in 14.7.1** (branch `auto-timeout`, mergiato su `master` il 2026-12-26: ripiego unico in `_create`, usato da `/ai/query` e `/finance/advice`); (M2) `target_amount` < 0.005 accettato e
mostrato 0.0/`reached`; (M3) il test regola 7 di `test_finance_router.py` non controlla gli status; (M4) float non finito
annidato (es. in una lista) nel body di goals o advice può ancora dare 500 sul 422.
Review S4 (review-agent Opus: 0 Critical, 1 Important **corretto**: con `pac_sostenibile` < 0,5 il campo «Importo
mensile» parte vuoto e senza errore, emendamento a T11 da confermare). Minor aperti: (m1) il frontend accetta un
importo < 0,01, che il backend rifiuta con 422 (mostrato); (m2) `onMutate` in `PacSection` azzera l'ultima simulazione
anche se la nuova fallisce (da valutare in T12); (m3) link dei movimenti incoerenti senza `date_from` e, finché
`/categories` non risponde, senza categoria; (m4) dialog obiettivo: importo ≤ 0 senza testo d'errore né `aria-invalid`;
(m5) linea «Contributo» con `chartColors[3]`, contrasto basso in light (verificare al CP2); (m6) `role="img"` attorno a
grafici Recharts con svg focusabile (verificare al CP2); (m7) `ADVICE_DISCLAIMER` duplicato in `Finance.tsx` senza test
di allineamento. Dalla T9: i due messaggi 422 sono duplicati in `Settings.tsx`.
Deviazione accettata dalla lettera di T11 (2026-12-24, confermata dall'utente): con `pac_sostenibile` < 0,5 il
campo «Importo mensile» è vuoto, coerente con il campo obbligatorio (pulsante disabilitato finché l'importo non è
valido).

Review S5 (review-agent Opus: 0 Critical, 3 Important). **Corretti**: scenario e simulatore muti offline
(`networkMode: 'always'`), overflow a 375 px in `/assistente-ai`. **Da decidere al CP2**: (I2) il 502 mostra il
`detail` del backend come da scheda T12 (testo generico, senza secret, ma da addetto ai lavori). Minor aperti:
(n1) didascalia dei consigli che cambia dopo una nuova simulazione; (n2) **CHIUSO in 14.7.1 come accettato**: il testo del 504 è identico al messaggio fisso di ADR-0040 p.10 (`routers/ai.py`, riusato da `/finance/advice`), nessuna modifica; la parola «domanda» resta anche su `/finanza` (da decidere: cambiarla richiede di rettificare ADR-0040 p.10);
(n3) disclaimer ripetuto se il modello lo scrive; (n4) `<nav>` della sidebar senza `aria-label`; (n5) «n/d» e
«n.d.» nella stessa pagina; (n6) `<table>` non reindentate nei wrapper. Il Minor (m2) di S4 resta aperto. Al CP2
guardare anche `KpiCards` a 375 px. T13: wrapper `overflow-x-auto` aggiunto a `Transactions.tsx` e
`CategoriesPending.tsx`, oltre i file della scheda.

Voci aperte al 2026-12-26 (chiusura 14.7 / 14.7.1, per blocchi futuri): (1) 504 di Google senza ripiego in modalità
`auto` (la chiamata si chiude con 504 invece di passare al modello successivo); (2) «domanda» in `/finanza` invece di
«richiesta di consigli» (riapre n2; cambiarla richiede di rettificare ADR-0040 p.10); (3) sweep di UI e accessibilità;
(4) regole R7/R8 (esclusione di righe Finance+ di tipo `expense` e Finance− di tipo `income`: richiede emendamento);
(5) pulizia dei branch.

CP2 (2026-12-24): superati pagina `/finanza`, simulatore, scenario, consigli con AI spenta, nessuna chiamata AI
automatica, 375 px su 9 pagine, menu (Esc e focus), tema scuro. Esiti riportati in seguito, vedi «CP2, esiti riportati
dall'utente» e «CP2 SUPERATO» sotto (storia della sequenza).
Correzioni dal CP2, con emendamenti al contratto (da riportare in ADR-0044 a T14): scenario solo su categorie di
spesa (`GET /categories?type=expense`; categoria di sola entrata → 422 «La categoria non è una categoria di
spesa.»); importo PAC precompilato = `pac_sostenibile` troncato all'euro (sotto 1 € campo vuoto); avviso di
incoerenza al singolare con 1; 502 nei consigli con testo fisso (chiude I2 della review S5, emenda T12).

CP2, esiti riportati dall'utente dopo le correzioni: superati scenario, importo precompilato, avviso, dialog
obiettivi, impostazioni Finanza, menu a 375 px e oltre 768 px, 375 px su 9 pagine, tema scuro, consigli con AI
spenta e accesa (numeri corretti, nessun prodotto, disclaimer), domanda trappola sugli ETF. Due difetti corretti:
attesa dei consigli non visibile (testo ora accanto al bottone, `aria-busy` sulla sezione, bottone `disabled`: il
focus da tastiera si perde durante l'attesa); «saldo cumulato» usato per l'avanzamento di un obiettivo (punto 8
di `ADVICE_SYSTEM_PROMPT`). **Da riprovare:** consigli con AI accesa. Minor nuovo: `test_patch_goal` instabile su
Windows (una corsa su due: `updated_at` identico al microsecondo per la granularità dell'orologio).

**CP2 SUPERATO** (2026-12-24, esito dell'utente su dati sintetici): pagina, simulatore, scenario, dialog obiettivi,
impostazioni Finanza, menu a 375 px e oltre 768 px, 9 pagine senza overflow, tema scuro; consigli con AI spenta
(messaggio fisso, nessuna chiamata automatica); attesa visibile subito con `aria-busy` e bottone disabilitato (anche
con risposta rallentata); consigli con AI accesa (numeri corretti, nessun prodotto, disclaimer); domanda sugli ETF
rifiutata. **Termine usato per l'avanzamento degli obiettivi:** vincolo coperto dal prompt di sistema e dal suo test; verificato dall'utente in produzione (2026-12-26).

Da valutare in S6, chiusi in S6: (s1) **chiuso** (bottone consigli con `aria-disabled` al posto di `disabled`, focus sull'esito a
risposta arrivata); (s2) **chiuso** (`test_patch_goal` deterministico, 20/20 esecuzioni verdi; codice applicativo invariato).

Review finale whole-branch S6 (review-agent Opus: 0 Critical, 2 Important **corretti**: il focus sull'esito dei consigli
veniva preso anche se l'utente si era spostato altrove, ora solo se è ancora sul bottone o sul `body`; la conferma di
azzeramento in `Backup.tsx` e la guida non elencavano gli obiettivi tra ciò che resta). Minor: (f1) **CHIUSO** (`docs/SECURITY.md`, sottoparagrafo «Consigli della pagina /finanza» con `POST /finance/advice`);
Minor aperti: (f2) USER_GUIDE, Scenario: la pagina mostra
risparmio e «Ritmo mensile», non media della spesa e tasso di risparmio; (f3) guida e ADR-0044: le transazioni in
sospeso sono fuori solo dal contributo (entrano in tasso di risparmio e statistiche R8); (f4) con `pac_sostenibile`
null il campo «Importo mensile» parte da 100, non documentato; (f5) l'eccezione su `test_spa_routing.py` manca
nell'elenco di ADR-0044; (f6) elementi focalizzati che sono anche live region: possibile doppia lettura (non provata);
(f7) riga «Impostazioni» del README senza la sezione Finanza; (f8) CLAUDE.md, blocco 14.6: «branch già su origin con il
solo piano» superato.

`GET /insights` senza finestra (include il futuro) · obiettivi non nell'xlsx di backup · padding mesi in
`insights.monthly_trend` · storico dei consigli AI · filtro automatico dei nomi di prodotti nella risposta
AI (oggi solo vincolo del prompt, verificato al CP2) · debiti 7, 16 (residuo), 17, 18 invariati.

## Saltato di proposito
Regressione e stagionalità · allocazione tra obiettivi (D3) · persistenza dei consigli · nuovi tool AI ·
notifiche di scadenza · multi-valuta · contributi manuali agli obiettivi · flag sulle categorie · lettura
del gruppo dall'export My Finance · rendimenti stimati (D8) · storni (D7).

## Contro-proposte
Se in futuro l'export My Finance esporrà il gruppo, una fase successiva potrà pre-compilare le due chiavi.

## Domande aperte
Nessuna.
