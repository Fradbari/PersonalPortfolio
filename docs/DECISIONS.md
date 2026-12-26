# Architecture Decision Records — Personal Portfolio

Registro delle decisioni architetturali (ADR). **Secondo cervello del progetto**: ogni scelta
non ovvia va qui, con contesto e conseguenze. Ogni fase aggiunge i propri ADR **prima** di
scrivere codice. Non modificare un ADR passato: se cambia, aggiungine uno nuovo che lo supera
(status `Superseded by ADR-XXXX`).

## Template

```
## ADR-XXXX — <Titolo>
- Status: Proposed | Accepted | Superseded by ADR-YYYY
- Fase: F<n>
- Data: YYYY-MM-DD
- Contesto: <perché serve una decisione>
- Decisione: <cosa si è deciso>
- Conseguenze: <trade-off, cosa diventa più facile/difficile>
```

---

## ADR-0001 — SQLite (WAL) come sorgente di verità canonica
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: single-user, deploy one-click su Windows e Raspberry, no server DB dedicato.
- Decisione: SQLite file singolo in **WAL mode** come store canonico. FastAPI = unico writer.
- Conseguenze: backup = copia file; niente overhead server; WAL abilita reader concorrenti sicuri
  (necessario per la replica Metabase). Non adatto a scritture multi-processo → un solo writer.

## ADR-0002 — Backend Python + FastAPI
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: ETL finanziario (parsing .xlsx, un-pivot, dedup) + futuro layer AI, mantenuto da solo dev.
- Decisione: Python + FastAPI; pandas/openpyxl per ETL.
- Conseguenze: un solo linguaggio, ecosistema dati/AI maturo; niente stack JS backend da mantenere.

## ADR-0003 — Alembic come migration tool
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: lo schema evolve per fase (F1 `category_pending`, F4 `settings`…). Modifiche manuali al DB = fragili.
- Decisione: Alembic (già nello stack Python). Ogni fase che tocca lo schema produce una revision versionata.
- Conseguenze: schema riproducibile e migrabile; nessun `ALTER TABLE` manuale non tracciato.

## ADR-0004 — Metabase disaccoppiato via replica read-only atomica + versione pinnata
- Status: Accepted — Fase: F0 (attivazione F3) — Data: 2026-07-12
- Contesto: Metabase che apre il file SQLite live in scrittura è un antipattern (lock/corruzione durante import).
- Decisione: Metabase legge SOLO una **replica read-only**. FastAPI genera la replica con
  `shutil.copy2(db_live, db_replica)` **al completamento di ogni `import_batch`**, mai mid-write
  (WAL garantisce consistenza point-in-time durante la copia file). Immagine Metabase **pinnata**
  (es. `v0.50.30`), mai `latest`; aggiornare solo con backup preventivo + lettura changelog.
  Alternativa aperta: se Metabase pesa troppo su Raspberry, saltarlo e anticipare la UI React (F5).
- Conseguenze: zero contesa file durante import; dashboard leggermente ritardate (post-batch), accettabile.
- Nota proposta 2026-11-25 (ADR-0038/0039/0041, Proposed): la replica si rigenera anche dopo
  azzeramento, cancellazione di un mese, merge ed eliminazione di conti e cancellazione delle chat
  (debito 7). Metabase diventa opzionale e spenta di default; la replica resta invariata.

## ADR-0005 — Dedup hash su campi stabili
- Status: Accepted — Fase: F0 (uso F1) — Data: 2026-07-12
- Contesto: re-import dello stesso mese non deve creare duplicati; hash su campi editabili genererebbe falsi nuovi.
- Decisione: `hash_dedup` = hash di `(date_troncata_al_giorno, amount, category, account, type)`.
  **Contratto immutabile**: mai includere campi editabili post-import (`comment`, `tag`, timestamp con secondi).
- Conseguenze: idempotenza degli import; modifica di note/tag non duplica la transazione.
- Nota proposta 2026-11-25 (ADR-0039, Proposed): il conto nell'hash è il nome raw della fonte
  (manuale: il canonico). Dopo un merge `transactions.account` può differire da quel nome; l'hash
  non si ricalcola mai e il dedup cerca la famiglia di hash del conto (raw, canonico, alias).

## ADR-0006 — Categorie con reconciliation queue; Conti importati as-is
- Status: Accepted — Fase: F0 (uso F1/F2) — Data: 2026-07-12
- Contesto: nomi categoria/conto possono divergere tra fonti e nel tempo (category drift).
- Decisione: **Categorie** → risolte via `category_map`; se ignote, transazione importata comunque +
  record in `category_pending` (F1) con UI di assegnazione e backfill. **Conti** → importati **as-is**
  (il nome sorgente diventa il valore `account`, nessuna coda pending), rinominabili/accorpabili in dashboard.
- Conseguenze: categorie governate senza perdere storico; conti gestiti con complessità minima (no secondo flusso).
- Nota proposta 2026-11-25 (ADR-0039, Proposed): "accorpabili" si realizza con merge più tabella
  `account_aliases`; resta nessuna coda pending per i conti.

## ADR-0007 — Bonifici/Transfer esclusi
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: i bonifici sono giri interni, non spese/entrate reali.
- Decisione: sheet `Bonifici` ignorato in import; `transactions.type` a 2 valori (`expense`|`income`).
- Conseguenze: totali puliti; se in futuro servono i transfer, nuovo ADR + migration.

## ADR-0008 — Backup: trigger manuale + startup opzionale, via Service Account
- Status: Accepted — Fase: F0 (uso F4) — Data: 2026-07-12
- Contesto: l'utente vuole controllo sul quando; deploy headless (Raspberry) per job automatici.
- Decisione: pulsante manuale sempre disponibile; job all'avvio SOLO se attivato in settings
  (`BACKUP_ON_STARTUP`). Autenticazione Drive via **Service Account** (JSON montata a runtime).
  Backup = dump SQLite + export "in chiaro" .xlsx → locale + Drive.
- Conseguenze: nessun login browser; nessun cron nascosto non voluto.
- Nota 2026-10-23: l'autenticazione Drive via Service Account è **superata da ADR-0035** (OAuth utente).

## ADR-0009 — Esposizione solo rete locale (per ora)
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: uso personale in casa; auth/reverse proxy = complessità non ancora necessaria.
- Decisione: app su rete locale, nessuna auth applicativa in questa fase. Rivedere se esposta fuori (nuovo ADR).
- Conseguenze: setup semplice; **non** esporre le porte fuori dalla LAN senza prima aggiungere auth.

## ADR-0010 — Ingestion manuale (per ora)
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: upload mensile manuale del file .xlsx; automazione da Drive = fase futura.
- Decisione: flusso base = upload manuale via web. Watcher/pickup automatico Drive rimandato (nuovo ADR quando serve).
- Conseguenze: meno parti mobili ora.

## ADR-0011 — Enforcement secrets: pre-commit content-based
- Status: Accepted — Fase: F0 — Data: 2026-07-12
- Contesto: un `git add .` accidentale può esporre la Service Account key (danno irreversibile anche su repo privato).
- Decisione: `.gitignore` con pattern secret + hook `pre-commit` che fa **grep del contenuto** dei file staged
  per marcatori (`private_key`, `client_email`, `auth_uri`, `token_uri`, `-----BEGIN ... PRIVATE KEY-----`).
  Criterio sul contenuto, non su dimensione byte (non blocca `package.json`/`tsconfig.json` legittimi).
  Hook versionato in `.githooks/`, attivato con `git config core.hooksPath .githooks`.
- Conseguenze: barriera automatica contro leak; segue `docs/SECURITY.md`.
- Nota 2026-10-23: marcatori estesi con `"refresh_token"` e `"client_secret"` quotati da **ADR-0035**.

## ADR-0012 — Import storico solo dal 2026, conti storici → principale
- Status: Accepted — Fase: F0 (uso F2) — Data: 2026-07-12
- Contesto: il master sheet ha un tab per anno (`<anno>`, `<anno>`, `<anno>`); l'utente vuole partire dall'anno `<min>`.
- Decisione: import (incluso dry-run) limitato a `IMPORT_MIN_YEAR=2026`. Tutte le transazioni storiche
  assegnate al conto `principale` (lo storico wide non ha dettaglio conto).
- Conseguenze: dataset iniziale coerente e circoscritto; tab anteriori a `<min>` non importati.
- Nota proposta 2026-11-25 (ADR-0039, Proposed): se `principale` viene unito a un altro conto,
  resta come alias e l'import storico lo risolve sul conto canonico.
- Nota 2026-12-07 (ADR-0043 p.1, ora Accepted dal 2026-12-08): la **decisione sul
  minimo non cambia** (`import_min_year`, default `IMPORT_MIN_YEAR=2026`; lo storico anteriore al minimo
  non si considera). Cambia la forma delle conseguenze: "tab anteriori a `<min>` non importati" diventa
  "fogli-anno sotto il minimo **ignorati**" (elencati in `ignored_sheets` nel dry-run e nel commit), e il
  minimo è un vero minimo: si importano **tutti** i fogli-anno uguali o successivi, non solo il foglio
  del minimo.

## ADR-0013 — Parsing export My Finance: colonna importo, layout foglio, `category_raw`
- Status: Accepted — Fase: F1 — Data: 2026-07-13
- Contesto: ispezionato export reale (`<file-export>`, sheet Spese/Entrate/Bonifici).
  Riga 1 = titolo periodo (non dato), riga 2 = header, dati da riga 3. Colonne importo multi-valuta:
  `Importo in valuta predefinita` / `Valuta predefinita`, `Importo in valuta del conto` / `Valuta conto`,
  `Importo in valuta della transazione` / `Valuta transazione` (quest'ultime vuote se transazione già in
  valuta predefinita). ADR-0005 dice hash su "category"/"account" ma non specifica se nome raw o id canonico.
- Decisione:
  1. **Importo canonico** = `Importo in valuta predefinita` + `Valuta predefinita` (coerente su tutti i
     conti, indipendente da valuta locale del conto/transazione). Le altre colonne importo ignorate in F1.
  2. **Parsing sheet**: skip riga 1 (titolo), riga 2 = header, righe successive = dati; righe con
     `Data e ora` vuota scartate (contate in `import_batches` come righe non importate).
  3. Sheet `Bonifici` ignorato (già ADR-0007).
  4. **Nuova colonna `transactions.category_raw`** (nome categoria as-is dalla fonte, immutabile) —
     campo stabile usato nell'hash dedup al posto di `category_id` (che è nullable/mutabile via backfill
     della reconciliation queue, ADR-0006). `hash_dedup` = hash di
     `(date@giorno, amount, category_raw, account, type)`. Chiarisce/implementa ADR-0005: "category"
     nell'hash = nome raw sorgente, non id canonico.
  5. Nuova tabella `category_pending`: `(id, source, source_name, created_at)`, unique su
     `(source, source_name)`. Alla risoluzione (assegnazione mapping da UI) → crea riga in
     `category_map`, backfill `transactions.category_id` dove `category_raw` combacia e `category_id`
     è NULL, poi elimina la riga pending (nessuno storico di stato: risolta = non più in coda).
- Conseguenze: hash stabile anche prima che la categoria venga mappata; backfill non tocca l'hash
  (mai ricalcolato) quindi nessun rischio di duplicati post-riconciliazione. Migrazione Alembic dedicata
  (schema-agent) per `category_raw` + `category_pending`.
- Nota proposta 2026-12-06 (ADR-0042 p.3, Proposed; vale con la sua accettazione): il layout del punto 2
  (riga 2 = header) è ora **verificato prima del parse** da `validate_my_finance_xlsx`: fogli `Spese` ed
  `Entrate` presenti e colonne `Data e ora`, `Categoria`, `Conto`, `Importo in valuta predefinita`. Un
  file fuori formato dà 400 con motivi leggibili all'import reale e 200 `ok: false` nel nuovo dry-run.
  Le decisioni 1, 3, 4 e 5 non cambiano.

## ADR-0014 — Pre-commit hook: esclude `docs/*.md` dal content-scan (falso positivo ADR-0011)
- Status: Accepted — Fase: F2 — Data: 2026-07-14
- Contesto: hook ha bloccato il commit su `docs/ARCHITECTURE.md` e `docs/DECISIONS.md`. Causa: questi
  file *citano letteralmente* i marcatori del hook (`private_key`, `client_email`, ecc., in ADR-0011 e
  nella sezione C3) come testo esplicativo di cosa il hook cerca — non un secret reale. `docs/SECURITY.md`
  contiene gli stessi marcatori da F0 (mai bloccato finora perché non ri-staged in un commit successivo
  all'attivazione del hook). Stessa causa strutturale anche per `.githooks/pre-commit` stesso: il file
  *definisce* i marcatori nella propria variabile `patterns=`, quindi si auto-bloccherebbe ogni volta
  che viene modificato/committato.
- Decisione: `.githooks/pre-commit` esclude dal grep (a) i file che matchano `docs/*.md` (unica estensione
  presente in `docs/`) e (b) se stesso (`.githooks/pre-commit`). Criterio pattern content-based
  **invariato** per tutti gli altri file (codice, config, `.env`, JSON, ecc.). Motivazione: i secret reali
  (Service Account JSON, API key) non transitano mai per markdown scritto a mano né per lo script del hook
  — vivono solo in `secrets/`/`.env`, già gitignored e già fuori dal content-scan per estensione/percorso.
- Conseguenze: elimina il falso positivo ricorrente sui documenti di governance, che devono poter
  discutere i marcatori del hook stesso senza bloccarsi da soli. Rischio residuo accettato: un secret
  reale incollato per errore in un file `.md` sotto `docs/` non verrebbe bloccato — trade-off ok per
  progetto solo-dev (N-NF4), rischio basso data la natura scritta-a-mano di questi file.

## ADR-0015 — Adapter master sheet storico: un-pivot, righe "Entrate", quadratura dry-run
- Status: Accepted — Fase: F2 — Data: 2026-07-14
- Contesto: ispezionato file reale (`<file-backup>`, tab `<anno>`, <conteggio> colonne, <conteggio> righe di dati).
  Struttura più ricca di quanto assunto in ARCHITECTURE.md §3 Fase 2:
  - Righe spesa: col1 (`Data:`) = data reale; colonne categoria (da `<categoria>` a `<categoria>`, indici 2-19,
    dinamici = intervallo header tra `Data:` e `Commenti puliti` esclusi) possono essere valorizzate
    **più di una per riga** (stesso giorno, più categorie); `Commenti puliti` = commento condiviso.
  - Righe reddito: col1 = **stringa letterale `"Entrate"`** (non una data). Importo sempre in colonna 2
    per posizione (NON significa categoria "Alimentari"); categoria reddito reale = valore di
    `Commenti puliti` (`<categoria>`, `<categoria>`, `<categoria>`, …). **Nessun giorno preciso
    disponibile** — solo il mese è deducibile dal blocco in cui la riga si trova.
  - Righe `Totale %`: aggregato di chiusura mese. Colonne 2-19 = percentuali per categoria (possono
    essere `#DIV/0!` se `Spese` mese = 0 → ignorate). Colonne `Totale cumulato:`, `Spese`, `Differenza:`,
    `Accumulo totale`, `Trattenuta globali in busta paga ` = valori EUR mensili aggregati.
  - Blocchi Gennaio-Giugno: nessun marcatore di mese esplicito, il mese si deduce dalla prima riga-data
    del blocco. Blocchi Luglio-Dicembre: marcatore esplicito (riga con col1 = nome mese italiano, es.
    `Luglio`), preceduto/seguito da righe vuote.
  - Tab da considerare: solo `str(IMPORT_MIN_YEAR)` cioè `"<min>"` (ADR-0012). I tab `<anno>` anteriori e i
    tab di lavoro manuale (`<foglio>`, `<foglio>`, `<foglio>`) ignorati (non sono dati, sono strumenti
    dell'utente per compilare il foglio a mano).
  - Utente consultato su convenzione data per righe reddito (nessun giorno recuperabile dal foglio):
    scelta **ultimo giorno del mese** del blocco.
- Decisione:
  1. **Colonne categoria**: intervallo dinamico nell'header tra `Data:` (esclusa) e `Commenti puliti`
     (esclusa) — per nome, non indice fisso, robusto a riordini.
  2. **Righe spesa** (col1 = datetime): una `Transaction` per ogni colonna categoria non-nulla/non-zero
     nella riga; `type=expense`; `comment` = valore condiviso di `Commenti puliti` applicato a tutte le
     transazioni generate dalla riga (limite noto della fonte: comment non disambiguabile per categoria
     se più di una valorizzata — accettato, non risolvibile senza perdere dati).
  3. **Righe reddito** (col1 == stringa `"Entrate"`): una `Transaction` con `amount` = valore colonna 2
     (posizionale), `category_raw` = valore di `Commenti puliti`, `type=income`,
     **`date` = ultimo giorno del mese corrente** (calcolato dal mese tracciato, vedi punto 5).
  4. **Righe `Totale %`**: mai importate come transazione. Le colonne EUR (`Spese`, `Differenza:`,
     `Totale cumulato:`, `Accumulo totale`, `Trattenuta...`) vengono catturate come riferimento mensile
     per la quadratura nel report dry-run (punto 6). Colonne percentuale (incluso `#DIV/0!`) ignorate.
  5. **Tracciamento mese corrente** (per datare le righe `Entrate` e associare i riferimenti `Totale %`):
     aggiornato da (a) ogni riga-data reale incontrata (year/month della data stessa, year sempre
     `IMPORT_MIN_YEAR` per questo tab) o (b) riga con nome mese italiano letterale. Riga `Entrate`
     incontrata senza mese noto (blocco senza alcuna riga-data precedente né marcatore) → **scartata**
     con motivo esplicito nel report dry-run, per revisione manuale — non blocca l'intero import.
  6. **Dry-run** (R1, ARCHITECTURE.md): import in **DB temporaneo effimero** (SQLite in-memory o file
     temp, schema creato con `Base.metadata.create_all` sui modelli correnti — non è una modifica dello
     schema canonico, nessuna revision Alembic necessaria qui), stessa pipeline hash/reconciliation di F1
     (ADR-0005/0006/0013) riusata as-is. **Mai** tocca `data/portfolio.db` reale. Report: N importate,
     righe scartate con motivo, somma mensile per categoria confrontata con `Spese` del foglio
     (quadratura), categorie finite in pending. Solo dopo validazione manuale dell'operatore contro il
     foglio originale → endpoint separato per l'import reale su DB live (stesso schema di F1: ImportBatch,
     replica atomica).
  7. **Conto**: sempre `principale` per tutto lo storico (ADR-0012, invariato).
- Conseguenze: adapter più complesso di quanto pianificato inizialmente in ARCHITECTURE.md, ma fedele
  alla struttura reale del foglio. Convenzione data reddito (fine mese) è un'approssimazione nota e
  accettata dall'utente — impatta solo il giorno, non il mese/importo (quadratura mensile invariata).
  Righe `Entrate` senza mese deducibile sono un edge case gestito come scarto segnalato, non come errore
  bloccante, coerente con lo spirito "dry-run + revisione manuale" di R1.
- Nota proposta 2026-12-06 (ADR-0042 p.4-6 e p.9, Proposed; vale con la sua accettazione): il punto 6
  resta valido (dry-run storico su DB effimero, i duplicati sono solo quelli interni al file). Cambia la
  **forma** del report: campi additivi `ok`, `reasons[]`, `period`, `totals`, `new_totals`; un parse
  fallito diventa 200 `ok: false` con motivo fisso (prima 400 con il testo dell'eccezione). Il commit
  resta senza flag di conferma nel backend; la conferma a 2 passi vive solo in UI. Se il dry-run storico
  debba leggere il DB vivo (duplicati reali) è il **punto aperto D2**, non deciso.
- Nota 2026-12-07 (ADR-0043 p.1, ora Accepted dal 2026-12-08): due punti cambiano.
  Il contesto "tab da considerare" diventa "**fogli-anno** il cui nome (4 cifre, dopo `strip()`) è uguale o
  successivo a `import_min_year`", non più solo il foglio del minimo; i fogli non-anno restano ignorati
  (strumenti di compilazione). Il punto 5 ("year sempre `IMPORT_MIN_YEAR` per questo tab") diventa
  "**year = `sheet_year` del foglio**" (il parser lo riceve già come parametro): ogni foglio ha il proprio
  anno. Le righe di più fogli passano in un solo giro di dedup e quadratura (per `(anno, mese)`).
  Decisioni 1-4, 6 e 7 invariate.
- Nota 2026-12-07 (ADR-0043 p.8-9, ora Accepted dal 2026-12-08): il punto 6 **non vale
  più per il dry-run**: legge il DB vivo in sola lettura (D2 chiusa), i duplicati sono quelli reali e non
  più solo quelli interni al file. Il dedup (ADR-0005) resta invariato; in più il commit esclude di
  default le righe nuove con stessa data, tipo e importo di una transazione My Finance (fuori dall'hash).

## ADR-0017 — Replica read-only: conversione WAL→DELETE post-copia (specializza ADR-0004)
- Status: Accepted — Fase: F3 — Data: 2026-07-14
- Contesto: durante il setup Metabase (F3), la connessione SQLite alla replica (mount
  `./replica:/replica:ro`, ADR-0004) falliva con `[SQLITE_CANTOPEN] Unable to open the
  database file`. Causa verificata: il DB live è in `journal_mode=WAL` (ADR-0001); `shutil.copy2`
  copia il file principale mantenendo l'intestazione WAL nel file copiato. Aprire un DB in
  WAL richiede poter creare/accedere ai file ausiliari `-wal`/`-shm` **anche per sole letture**
  (coordinamento wal-index) — impossibile su un mount realmente read-only. Confermato
  empiricamente: `touch` su `/replica` dentro il container Metabase → `Read-only file system`;
  stesso path con SQLite in WAL → `CANTOPEN`.
- Decisione: la generazione della replica (`app/db.py`, funzione `refresh_read_only_replica()`,
  usata dai due call site in `app/routers/imports.py` al posto di `shutil.copy2` diretto) esegue,
  nell'ordine: (1) `PRAGMA wal_checkpoint(TRUNCATE)` sulla connessione al DB **live** (fonde il
  WAL nel file principale, il live DB resta in WAL per gli scrittori futuri — invariato rispetto
  ad ADR-0001); (2) `shutil.copy2` del solo file principale (coerente point-in-time, WAL garantisce
  che al checkpoint il file rifletta uno stato committed); (3) apertura della **copia** (non il
  live) e `PRAGMA journal_mode=DELETE` — la replica non necessita più di `-wal`/`-shm` ed è apribile
  in sola lettura su mount realmente read-only. Nessuna modifica di schema (nessuna revision Alembic).
- Conseguenze: fix minimo, isolato alla funzione di replica; nessun impatto sul DB live (rimane
  WAL, unico writer FastAPI, ADR-0001 invariato). La replica è ora un file SQLite "semplice"
  (rollback-journal) rigenerato ad ogni `import_batch` completato — coerente con la sua natura di
  snapshot immutabile fino al prossimo import.

## ADR-0018 — Backup: online backup API SQLite, Drive Service Account opzionale, retention, restore con conferma
- Status: Accepted — Fase: F4 — Data: 2026-07-14
- Contesto: F4 richiede dump SQLite + export `.xlsx` leggibile verso locale e Google
  Drive (Service Account, ADR-0008), retention/rotazione, restore documentato e
  testato. Ricerca best practice: `shutil.copy2` su un DB WAL live (come in ADR-0017)
  richiede il workaround checkpoint+conversione journal_mode; l'online backup API di
  `sqlite3` (`Connection.backup()`) è progettata per copiare un DB in uso senza
  bloccarlo e senza quel workaround, producendo un file plain autonomo.
- Decisione:
  1. **Dump**: `sqlite3.Connection.backup()` (non `shutil.copy2`) per il file `.db`
     di backup. ADR-0017 (checkpoint + `journal_mode=DELETE`) resta invariato e
     specifico alla replica Metabase — non riusato qui, i due meccanismi restano
     distinti perché risolvono esigenze diverse (replica persistente vs snapshot
     puntuale).
  2. **Export xlsx**: sheet flat unico, tutte le transazioni (expense+income),
     colonne leggibili, via pandas/openpyxl. Naming accoppiato
     `portfolio_backup_YYYYMMDD_HHMMSS.{db,xlsx}` in `/backups`.
  3. **Drive upload**: `google-api-python-client` + `google-auth` (nuove dipendenze),
     Service Account da `GOOGLE_SA_KEY_PATH` (già montata a runtime, mai nel repo,
     ADR-0011). **Best-effort**: se la chiave manca o l'upload fallisce (rete,
     permessi), il backup locale riesce comunque; l'errore è loggato e riportato
     nella risposta endpoint, stesso pattern non-bloccante di
     `refresh_read_only_replica()` (ADR-0004). Nessun crash dell'app se la Service
     Account non è montata (deploy locale/single-dev, ADR-0009).
  4. **Retention**: `BACKUP_RETENTION` coppie `.db`+`.xlsx` mantenute; rotazione
     cancella le più vecchie sia in locale sia su Drive, stesso criterio
     non-bloccante del punto 3.
  5. **Restore**: `POST /backup/restore`, body `{filename, confirm: true}` —
     `confirm` esplicito obbligatorio (sovrascrive il DB live, operazione
     distruttiva). Legge solo da `/backups` locale (Drive = ridondanza off-site, non
     sorgente di restore: la retention locale mantiene lo stesso set di file).
     Procedura: `engine.dispose()` → overwrite `data/portfolio.db` → rimozione
     side-file WAL residui → riapertura → `refresh_read_only_replica()` per
     risincronizzare Metabase.
  6. **Trigger**: pulsante manuale sempre (`POST /backup`); job opzionale
     all'avvio via `BACKUP_ON_STARTUP` (già in `config.py` da F0), hook `lifespan`
     FastAPI, best-effort (non blocca l'avvio app).
  7. **Test**: nuova suite pytest `backend/tests/test_backup.py` (prima suite pytest
     committata nel repo — F1-F3 verificate manualmente). Backup → svuota/corrompi
     `transactions` → restore → verifica conteggi/somme tornano identici. Nessun
     mock di rete necessario: Service Account assente nei test → percorso Drive
     skippato per costruzione (punto 3).
  8. **Fuori scope** (YAGNI): tabella `settings` DB per toggle runtime (env var
     basta finché non c'è UI, F5); restore da Drive (ridondante con retention
     locale); cifratura dump/xlsx (esposizione solo rete locale, ADR-0009).
- Conseguenze: nessuna modifica di schema (nessuna Alembic revision per F4); due
  nuove dipendenze runtime (`google-api-python-client`, `google-auth`) e due di
  test (`pytest`, `httpx`); primo modulo del repo con test automatici, precedente
  per le fasi successive. Rischio residuo accettato: restore non testato contro
  backup provenienti da Drive (solo locali) — coerente con la scelta del punto 5.
- **Rettifica 2026-10-23 (ADR-0035)**: il punto 3 (Service Account) è sostituito da **OAuth utente**
  con scope `drive.file` e cartella creata dall'app; la Service Account non ha quota e non scrive in
  un My Drive personale. Variabile `GOOGLE_OAUTH_TOKEN_PATH` al posto di `GOOGLE_SA_KEY_PATH`.
  Restore (punto 5) invariato.
- Nota proposta 2026-11-25 (ADR-0038, Proposed): `POST /backup` restituisce `timestamp` al posto di
  `db_path`/`xlsx_path`; il 404 del restore ha un messaggio fisso senza path. Le operazioni
  distruttive fanno prima un backup locale con `create_backup()` (senza Drive né retention) e il
  `confirm: true` del punto 5 diventa il modello per tutte.

## ADR-0019 — UI React (F5): scope read+write pieno, single-container, stack Vite+TS+TanStack Query+Tailwind/shadcn+Recharts, Metabase invariata

- Status: Accepted — Fase: F5 — Data: 2026-07-15
- Contesto: ARCHITECTURE.md §Fase 5 lasciava aperti tre punti: (a) React
  affianca o sostituisce Metabase; (b) topologia deploy (container unico o
  separato); (c) stack frontend concreto. Utente consultato su tutti e tre.
  Verificato lo stato attuale dei router FastAPI (`imports.py`,
  `categories.py`, `backup.py`): **nessun endpoint** copre oggi lettura
  aggregata (`/insights`), CRUD transazioni o rename conti (N-F6) — mancano
  interamente, non solo lato UI.
- Decisione:
  1. **Scope**: React copre **sia lettura sia scrittura** in modo completo
     (dashboard/insight equivalenti a Metabase + edit/delete transazioni +
     resolve category pending + rename conti + trigger backup/restore).
     Metabase **resta attiva in parallelo, invariata** (ADR-0004 non
     superato) — non è un affiancamento parziale né una sostituzione, sono
     due UI indipendenti sullo stesso backend.
  2. **Deploy**: build statico React (`vite build`) servito dal container
     FastAPI esistente via `StaticFiles` — **nessun nuovo servizio** in
     `docker-compose.yml`, nessun nginx, nessun CORS da configurare.
     Motivazione: N-NF4 (manutenibilità solo-dev) e N-NF2 (peso su
     Raspberry, F7) — un servizio JS in più (nginx) non aggiunge valore
     rispetto a file statici serviti dal processo Python già presente.
  3. **Nuovi endpoint FastAPI** (nessuno esiste oggi):
     `GET/PUT/DELETE /transactions` (lista filtrata/paginata, edit
     `comment`/`tag`/`category_id`, delete — mai campi dell'hash dedup),
     `GET/PATCH /accounts` (lista, rename `display_name`, N-F6 oggi non
     esposto da alcun router), `GET /insights` (trend mensile,
     breakdown per categoria, saldo cumulato, saldo per conto — stessa
     logica delle card SQL Metabase F3, ma via SQLAlchemy). Letture sul DB
     **live**, non sulla replica: il meccanismo di replica read-only
     (ADR-0004/ADR-0017) esiste solo per isolare Metabase in un container
     separato che non può condividere il file SQLite in WAL; FastAPI è già
     l'unico writer e WAL garantisce reader concorrenti sicuri nello stesso
     processo, quindi nessun bisogno di replica per i propri endpoint.
     Nessuna colonna nuova, nessuna Alembic revision per questo layer.
  4. **Stack frontend**: React + Vite + **TypeScript** (tipi generabili da
     schema OpenAPI FastAPI, contratto verificato a compile time),
     **TanStack Query** (fetch/cache/mutazioni/invalidation dichiarativa —
     necessario col requisito di scrittura piena, evita boilerplate
     manuale su ogni pagina), **React Router**, **Tailwind CSS +
     shadcn/ui** (look moderno N-NF5 senza design-system pesante da
     mantenere), **Recharts** (grafici dichiarativi React-native).
     Scartate: fetch nativo + `useState` puro (boilerplate eccessivo con
     tante mutazioni), MUI + Redux Toolkit Query (bundle pesante, opinioni
     di stile in conflitto con N-NF5, overkill single-user, peso extra su
     Raspberry — contro N-NF4).
  5. **Pagine**: Dashboard, Transazioni, Import (riusa endpoint `imports.py`
     esistenti as-is), Categorie pending (riusa `categories.py` as-is),
     Conti, Backup (trigger/lista/restore — riusa `backup.py` as-is).
  6. **Operazioni distruttive** (delete transazione, restore backup):
     conferma esplicita a 2 step in UI prima della chiamata — rispecchia
     lato frontend la stessa cautela già imposta lato backend da
     `confirm: true` obbligatorio su `/backup/restore` (ADR-0018 punto 5).
  7. **Testing**: nuova suite pytest per i router `transactions`/
     `accounts`/`insights` (stesso pattern F4, prima suite del repo).
     Nessuna suite automatica frontend (nessun requisito di produzione
     dichiarato dall'utente per questa fase, N-NF4) — verifica E2E manuale
     in browser a fine implementazione, coerente col pattern F1-F4
     (backend testato, frontend/dashboard verificato a mano).
  8. **Sottoagente**: `react-ui-agent` creato in `.claude/agents/`
     (componenti React, routing, chiamate FastAPI read+write, stato/query),
     mappato in CLAUDE.md.
- Conseguenze: nessuna modifica di schema in F5 (nessuna Alembic revision);
  tre nuovi router backend da implementare prima/insieme al frontend;
  due UI parallele da mantenere allineate ai dati (Metabase read-only +
  React read/write) — accettato perché sono processi indipendenti sullo
  stesso backend, nessuna duplicazione di logica di scrittura. Debito
  noto aperto: nessun test frontend automatico (rivedibile se emergono
  requisiti di produzione, nuovo ADR).
- Nota proposta 2026-11-25 (ADR-0038/0039/0040/0041, Proposed): p.1 Metabase non è più attiva di
  default (ADR-0041); p.3 il merge di conti diventa l'unica scrittura di `transactions.account`
  dopo l'import (ADR-0039); p.4 dipendenze nuove `react-markdown` e `remark-gfm` (ADR-0040); p.6 la
  conferma a 2 step si estende ad azzeramento, cancellazione di un mese, merge ed eliminazione di
  conti, con testo digitato per l'azzeramento (ADR-0038).

## ADR-0020 — Tiebreaker deterministico su `GET /transactions` (DEBT-01, F-DEBT)
- Status: Accepted — Fase: F-DEBT — Data: 2026-07-16
- Contesto: `list_transactions` ordinava solo per `Transaction.date.desc()`. Con più righe che
  condividono la stessa data (comune nel dataset reale, es. import batch mensili), l'ordine
  relativo tra loro non è garantito stabile da SQLite senza una seconda chiave esplicita —
  righe potevano duplicarsi o saltare tra pagine consecutive.
- Decisione: aggiunta `Transaction.id.desc()` come chiave di ordinamento secondaria, dopo
  `date.desc()`. Nessuna modifica di schema (nessuna Alembic revision — `id` è già la PK).
- Conseguenze: paginazione deterministica anche con date ripetute. Test di regressione
  (`test_list_transactions_pagination_stable_with_same_date`) inserisce 5 transazioni con data
  identica, pagina con `page_size=2` su 3 pagine, verifica zero duplicati/omissioni e ordine
  stabile (id decrescente).

## ADR-0021 — Favicon servita in produzione (DEBT-02, F-DEBT)
- Status: Accepted — Fase: F-DEBT — Data: 2026-07-16
- Contesto: `frontend/index.html` referenzia `/favicon.svg`, copiato da `frontend/public/`
  alla root del build Vite (comportamento standard Vite per la cartella `public/`). In
  produzione (`backend/app/main.py`) solo `/assets` era montato come `StaticFiles`
  (contiene il bundle JS/CSS con hash); qualunque altro path, incluso `/favicon.svg`,
  cadeva nel catch-all SPA che ritorna sempre `index.html` (200, `text/html`) —
  l'icona falliva silenziosamente. `frontend/public/icons.svg` risultava committato
  ma non referenziato da nessuna parte (asset morto).
- Decisione: aggiunta una route esplicita `@app.get("/favicon.svg")` in `main.py`,
  registrata PRIMA del catch-all `@app.get("/{full_path:path}")` (Starlette fa match
  per ordine di registrazione, non per specificità di path — l'ordine è vincolante).
  Rimosso `frontend/public/icons.svg` (nessun riferimento trovato, nessuno scopo
  noto). Nessuna estensione generica a "servi tutta la cartella public" per non
  introdurre un secondo meccanismo di static serving parallelo a `/assets` — un file
  esplicito per ogni asset di root effettivamente referenziato, pattern replicabile
  se in futuro si aggiungono altri file (`robots.txt`, ecc.).
- Conseguenze: `/favicon.svg` risponde `200 image/svg+xml` in produzione. Nessun
  impatto sul fallback SPA per le altre route (verificato: la route specifica non
  intercetta nulla oltre l'esatto path `/favicon.svg`).

## ADR-0022 — Fix collisione proxy Vite dev su `/import` e `/backup` (DEBT-04, F-DEBT)
- Status: Accepted — Fase: F-DEBT — Data: 2026-07-16
- Contesto: `frontend/vite.config.ts`'s `server.proxy` faceva match per prefisso su
  path bare (`/import`, `/backup`), identici alle pagine SPA omonime. Una
  navigazione/reload diretto del browser su quei path (non un click sidebar, che
  è client-side) veniva intercettato dal proxy e inoltrato al backend invece di
  servire la SPA. Verificati tutti i path proxati per lo stesso pattern di
  collisione (come richiesto dal piano F-DEBT): `/transactions` vs `/transazioni`,
  `/accounts` vs `/conti`, `/categories` vs `/categorie-pending` — nessuna
  collisione (stringhe diverse, nessun prefisso comune). Solo `/import` e
  `/backup` collidevano, perché le pagine SPA usano lo stesso nome esatto dei
  prefissi API.
- Decisione: due fix diversi, perché i due casi non sono equivalenti a livello di
  route reali del backend:
  1. **`/import`**: nessun endpoint reale è mai bare `/import` (sempre
     `/import/my-finance` o `/import/historical/*`) — sostituito il prefisso
     generico con due chiavi proxy specifiche (`/import/my-finance`,
     `/import/historical`), eliminando la collisione senza perdere copertura.
  2. **`/backup`**: `GET`/`POST /backup` sono endpoint reali **bare** (stesso
     path esatto della pagina SPA) — non esiste un pattern più specifico senza
     perdere quelle due route. Fix: proxy con funzione `bypass` basata su
     `Accept` header — richiesta con `text/html` (navigazione/reload reale del
     browser) bypassa il proxy e lascia servire la SPA da Vite; richiesta con
     `application/json` (fetch di TanStack Query) viene proxata normalmente al
     backend.
- Conseguenze: fix isolato a `vite.config.ts`, **solo ambiente dev** (in
  produzione FastAPI fa match per path esatto, nessuna collisione possibile,
  confermato in F5 Task 10). Verificato live: reload diretto su
  `http://localhost:5173/import` e `/backup` serve la SPA; "Backup ora" (POST
  `/backup` reale via fetch) continua a funzionare attraverso il bypass.

## ADR-0023 — Layer AI (F6): query NL read-only, adapter provider-agnostico con unico adapter Gemini, tool registry read-only, service layer insights con filtri

- Status: Accepted — Fase: F6 — Data: 2026-07-18
- Contesto: F6 implementa N-F11 ("plugin AI con API key utente per insight NL"). La spec di design
  (`docs/superpowers/specs/2026-07-18-f6-ai-nl-query-design.md`, rev. 1) nasceva da brainstorming e
  non era stata verificata contro il codice. Il confronto col repo ha trovato 7 incoerenze, due
  bloccanti:
  1. la spec introduceva `GEMINI_API_KEY`, ma `config.py:24-25` e `.env.example:28-31` hanno da F0
     `AI_API_KEY`/`AI_PROVIDER` (già pensate provider-agnostiche);
  2. la spec diceva "riusa la logica di `insights.py`", ma le 4 funzioni di aggregazione
     (`routers/insights.py:19-73`) **non accettano alcun filtro** e `GET /insights` non ha query
     param: aggregano sempre l'intera tabella. Una domanda del tipo "quanto ho speso a marzo per
     categoria" non sarebbe rispondibile se non scaricando le transazioni grezze e facendo sommare
     al modello — più costoso, più lento e aritmeticamente inaffidabile.
  Verificata inoltre l'API Gemini su ai.google.dev (2026-07-18): SDK `google-genai`
  (`from google import genai`), **Interactions API** (GA) via `client.interactions.create()`,
  function calling a **loop manuale** (il modello non esegue nulla; il backend intercetta lo step
  `function_call`, esegue, e rimanda `function_result` con `name`, `call_id` propagato identico, e
  `result`). Modelli GA al momento: `gemini-3.5-flash`, `gemini-3.1-flash-lite`, `gemini-2.5-flash`,
  `gemini-2.5-flash-lite`, `gemini-2.5-pro`.
- Decisione:
  1. **Scope**: solo query in linguaggio naturale in **sola lettura**. La categorizzazione AI delle
     transazioni pending (ARCHITECTURE.md §4) è un sottosistema **write** separato, fuori scope,
     con spec/ADR propri quando partirà.
  2. **Adapter provider-agnostico** (`app/ai/provider.py`, interfaccia `AIProvider` con
     `answer(question) -> AIAnswer`), un solo adapter concreto in questa fase
     (`app/ai/providers/gemini.py`). Anthropic/OpenAI = interfaccia pronta, non implementati.
     Scartate le librerie multi-provider (LiteLLM/AnyLLM) e i framework agent (LangChain):
     dipendenza pesante non giustificata per un uso stateless single-user (N-NF4) e peso extra su
     Raspberry (N-NF2, F7). Nuova dipendenza runtime: `google-genai` (client HTTP, il calcolo è
     remoto: impatto arm64 trascurabile, da confermare in F7).
  3. **Config**: si usano le variabili **già esistenti** `AI_PROVIDER` (oggi unico valore supportato
     `gemini`; vuoto = layer AI disattivo) e `AI_API_KEY`. Si aggiunge solo `AI_MODEL` (model id,
     default sulla linea *flash-lite* GA). **Nessuna variabile provider-specifica**: un
     `GEMINI_API_KEY` contraddirebbe l'adapter provider-agnostico del punto 2 e renderebbe la
     configurazione da riscrivere al primo secondo provider. Modello di default economico perché il
     dataset reale è di poche centinaia di righe: un modello di punta non porta valore proporzionale
     al costo, e il model id vive in una env var proprio per essere cambiabile senza rilascio.
  4. **Tool registry read-only** (`app/ai/tools.py`), condiviso da tutti gli adapter presenti e
     futuri: `list_transactions` (filtri data/categoria/conto/importo/tipo), `get_insights` (filtri
     del punto 5), `get_accounts`, `get_categories`. Sono **wrapper sulle query esistenti**, zero SQL
     duplicato. **Nessun tool può scrivere**: il modello non ha accesso ad alcuna operazione che
     modifichi `transactions`/`accounts`/`category_pending`. La cautela imposta su restore/delete
     (ADR-0018 p.5, ADR-0019 p.6) qui è applicata a monte, non esponendo affatto il tool di
     scrittura — un output non deterministico del modello non può alterare dati. `PUT
     /transactions/{id}` resta limitato a `comment`/`tag`/`category_id`, regola invariata e non
     richiamata da alcun tool.
  5. **Service layer insights** (`app/services/insights.py`): le 4 funzioni di aggregazione escono
     dal router e acquisiscono filtri opzionali (`date_from`, `date_to`, `account`, `type`).
     `GET /insights` diventa un wrapper sottile e, senza parametri, deve restituire **esattamente**
     l'output odierno — i 5 test esistenti di `test_insights.py` devono passare **invariati**.
     Specializza ADR-0019 p.3 (non lo supera): le letture restano sul DB **live**, la replica
     read-only serve solo a isolare Metabase in un container separato.
  6. **Stateless**: nessuna memoria conversazione, ogni domanda indipendente. Nessuna tabella nuova,
     **nessuna Alembic revision per F6**.
  7. **Guardrail operativi** (costo, latenza e volume di dati in egress dipendono tutti da questi):
     - cap righe per tool call (`list_transactions` non restituisce mai più di N righe al modello),
       col **troncamento dichiarato dentro il risultato del tool, mai silenzioso** — così il modello
       sa di vedere un sottoinsieme e restringe i filtri invece di rispondere su dati parziali;
     - cap iterazioni del loop tool-use: superato il limite l'endpoint risponde con quanto raccolto
       e lo segnala, invece di ciclare a costo indefinito;
     - timeout HTTP sulla chiamata al provider (stesso principio del timeout 30s già imposto al
       client Drive in F4).
     Valori concreti fissati nel piano implementativo, tarabili senza nuovo ADR.
  8. **Degradazione graceful**: provider non configurato, chiave o modello assenti → **4xx esplicito**
     dall'endpoint, nessun crash dell'app, nessun impatto sulle altre funzionalità (stesso pattern
     del Drive opzionale, ADR-0018 p.3).
  9. **Egress esterno**: secondo servizio esterno del progetto dopo Google Drive. Dati finanziari
     **incluso il testo libero di `comment`/`tag`** lasciano la LAN verso il provider scelto
     dall'utente, con la sua chiave personale, **solo su submit esplicito** — mai in background
     (stesso principio di controllo-utente-sul-quando di ADR-0008). Trade-off privacy scelto
     consapevolmente dall'utente in favore della capacità di rispondere anche sulle note delle
     transazioni. Documentato in `docs/SECURITY.md`. ADR-0009 invariato: è un flusso uscente
     iniziato dall'utente, non una nuova esposizione entrante.
  10. **Ordine di montaggio**: il router `/ai` va incluso in `main.py` **prima** del blocco che serve
      la SPA. Starlette fa match per ordine di registrazione, non per specificità: il catch-all
      `GET /{full_path:path}` intercetterebbe qualunque route registrata dopo di lui (stessa trappola
      già incontrata in DEBT-02/ADR-0021).
  11. **Frontend**: settima pagina "Assistente AI" su route `/assistente-ai` (nome diverso dal prefisso
      API `/ai`, quindi nessuna collisione proxy del tipo risolto in ADR-0022). Mostra sempre la
      **traccia dei tool chiamati** accanto alla risposta: i modelli possono sbagliare l'aritmetica,
      e la traccia rende i numeri ricontrollabili invece che da prendere sulla fiducia.
  12. **Test**: mock del **solo** `AIProvider` (adapter fake deterministico) — precedente accettato del
      fake Drive service (ADR-0018 p.7: mock ammesso solo per dipendenza esterna non deterministica e
      a pagamento, mai per DB o business logic). Tool registry e service layer testati **senza mock**
      su DB di test reale. Verifica E2E finale con risposta confrontata contro i totali noti del
      dataset (F2: <conteggio> transazioni, uscite <importo>, entrate <importo>).
  13. **Sottoagente**: `ai-agent` creato in `.claude/agents/`, mappato in CLAUDE.md.
- Conseguenze: nessuna modifica di schema in F6. Un refactor non previsto dalla spec originale
  (service layer insights) diventa prerequisito del layer AI, ma paga anche fuori dall'AI: `/insights`
  guadagna filtri riusabili da qualunque consumatore futuro. Una nuova dipendenza runtime
  (`google-genai`). Debito noto accettato: la correttezza delle risposte non è verificabile
  automaticamente — mitigata dalla traccia tool in UI (punto 11) e dal fatto che il modello aggrega
  tramite tool invece di calcolare a mano dove possibile. Rischio residuo: le note personali in
  `comment`/`tag` lasciano la rete locale (punto 9), scelta esplicita dell'utente e reversibile
  restringendo il tool `list_transactions` senza toccare il resto dell'architettura.
- Nota proposta 2026-11-25 (ADR-0040, Proposed): p.5 le funzioni di `services/insights.py`
  ricevono anche `category` opzionale, esposto da `get_insights`; `GET /insights` resta
  byte-identico. p.7 al limite delle iterazioni l'adapter fa una chiamata finale senza tool, con
  testo fisso di riserva: la risposta non è mai vuota. p.11 la traccia dei tool resta sempre
  disponibile, sotto la risposta e chiusa di default.

- **Rettifica (2026-12-24, ADR-0044 p.10 — `finanza-obiettivi`)**: il layer AI ha un secondo percorso senza tool,
  `POST /finance/advice` → `GeminiProvider.comment()` (prompt `ADVICE_SYSTEM_PROMPT`, nessun tool, nessuna scrittura,
  risposta non persistita). Il loop tool-use di questo ADR resta solo per la query in linguaggio naturale.

## ADR-0024 — Strategia arm64 (F7): build nativa sul Pi, pre-verifica QEMU fail-fast, compose unico universale

- Status: Accepted — Fase: F7 — Data: 2026-07-20
- Contesto: F7 implementa N-NF2 (portabilità `linux/arm64`). Fatti raccolti dall'utente
  (2026-07-20): target **Raspberry Pi 4, 4GB RAM**, non ancora disponibile (verifica hardware
  rimandata a sessione futura); nessuna preferenza per registry di immagini. Ricerca best
  practice: QEMU è 5-20x più lento del nativo (adeguato come verifica one-off, non come canale
  di build ricorrente); per Python non serve cross-compilation se tutte le dipendenze hanno
  wheel `manylinux aarch64`; log Docker illimitati usurano/riempiono la SD; healthcheck senza
  `start_period` adeguato marca `unhealthy` una JVM che su Pi 4 impiega minuti ad avviarsi.
  Spec: `docs/superpowers/specs/2026-07-20-f7-raspberry-arm64-design.md` (rev. 3).
- Decisione:
  1. **Canale di distribuzione = build nativa sul Pi**: `git clone` + comando standard
     `docker compose up -d --build` (identico per primo bootstrap e aggiornamenti — build
     no-op se nulla è cambiato, mai immagini stale). Nessun registry, nessun login (N-NF1,
     N-NF3). Costo accettato: prima build lenta sul Pi, una tantum.
  2. **Pre-verifica QEMU da desktop come gate di fase, fail-fast e deterministico** (non
     ispezione di log): (a) wheel check `pip download --only-binary=:all: --platform
     manylinux2014_aarch64` su `requirements.txt` — scelta conservativa intenzionale, il
     rischio da intercettare è la compilazione nativa C/Rust che sul Pi diventerebbe ore;
     (b) `docker buildx build --platform linux/arm64 --load` deve produrre un'immagine
     eseguibile; (c) smoke test del container emulato (`/health` 200, import moduli).
  3. **Un solo `docker-compose.yml`, tuning universale** (niente override, niente profiles):
     limiti/healthcheck/logging calibrati per il Pi ma innocui su desktop. Milestone
     letterale: stesso comando, stesso file, entrambe le architetture. Log rotation
     esplicita per-servizio nel compose (`json-file`, `max-size`/`max-file`) — nessun
     intervento su `daemon.json` del Pi (one-click).
  4. Healthcheck attesi (tarabili senza nuovo ADR): backend `30s/10s/5/90s`
     (interval/timeout/retries/start_period), metabase `30s/15s/10/900s`.
- Conseguenze: nessun servizio o meccanismo nuovo; la fase produce tuning compose, runbook e
  verifica emulata. F7 resta ◐ finché la checklist hardware non gira sul Pi reale. Rischio
  residuo: QEMU valida l'avvio ma non le performance — i numeri veri (tempi build/avvio,
  RAM) arrivano solo dall'hardware.

## ADR-0025 — Metabase su Raspberry Pi 4 4GB (F7): misura-poi-decidi con protocollo e soglie fissate prima, esito come raccomandazione operativa (Modello A)

- Status: Accepted — Fase: F7 — Data: 2026-07-20
- Contesto: ADR-0004/0016 lasciano aperta l'alternativa "se Metabase pesa troppo su Raspberry,
  skip + UI React". Su Pi 4 4GB la JVM è il carico dominante (doc Metabase: lasciare 1-2GB al
  resto del sistema). L'utente ha scelto di **misurare sul hardware reale prima di decidere**.
  Vincolo architetturale: la milestone F7 è "stesso `docker compose up`" — uno skip che
  introduce file/comandi alternativi contraddirebbe la fase (tensione rilevata in review
  della spec e risolta qui).
- Decisione:
  1. **Tuning preventivo universale** nel compose unico: `JAVA_OPTS=-Xmx1g`, limite memoria
     container 2GB.
  2. **Protocollo di misura ripetibile** (definizioni operative nel runbook
     `docs/RASPBERRY-PI.md`): tempo di avvio = dal ritorno del comando standard al container
     `healthy` (soglia ≤ 10 min, con margine intenzionale sotto lo `start_period` di 900s:
     il healthcheck non deve uccidere una misura borderline che spetta al protocollo
     bocciare); RAM steady-state = media di 3 letture `docker stats --no-stream` a 1 min di
     distanza, iniziate 5 min dopo il primo login, senza import in corso (soglia ≤ 1.5GB);
     query dashboard F3 "Personal Portfolio - Overview": cold registrata come informativa,
     **warm < 10s** è la soglia; stabilità = nessun OOM-kill in 24h (`docker events`,
     `dmesg`).
  3. **Modello A per l'esito**: la milestone si valida SEMPRE col full stack e col comando
     standard. Se una soglia sfora, l'esito è una **raccomandazione operativa
     post-validazione** — `docker compose stop metabase` (riattivabile con `start`), UI
     React come dashboard quotidiana — non una topologia alternativa, nessun file/comando
     diverso, nessun nuovo ADR per l'esito (già previsto qui); esito registrato nello Stato
     avanzamento di ARCHITECTURE.md.
- Conseguenze: decisione sul campo con dati ripetibili invece che a sensazione; nessuna
  biforcazione di topologia da mantenere; se skip, Metabase resta nel compose (riattivabile
  su hardware futuro più capace) e ADR-0004 resta valido su desktop. Rischio accettato:
  finché la misura non avviene, il comportamento reale su Pi è una stima.
- Nota proposta 2026-11-25 (ADR-0041, Proposed): il Modello A ("fermare Metabase") diventa il
  default su ogni host; P1 e P2 si chiudono per scelta, non per misura. Il protocollo di misura
  resta valido per chi avvia `--profile metabase` sul Pi.

## ADR-0016 — Versione Metabase pinnata reale: `v0.62.4` (specializza ADR-0004)
- Status: Accepted — Fase: F3 (scaffolding) — Data: 2026-07-14
- Contesto: ADR-0004 fissa la policy (replica read-only, immagine pinnata, mai `latest`) ma usa `v0.50.30`
  come *placeholder* di esempio, non una versione reale verificata. Serve una versione concreta per
  scrivere il blocco `metabase` in `docker-compose.yml`, e verificare supporto multi-arch in vista di F7
  (Raspberry Pi arm64). Interrogato Docker Hub (`hub.docker.com/v2/repositories/metabase/metabase/tags`)
  in data 2026-07-14: linea `v0.63.x` è ancora in **beta** (tag `v0.63.0.x`/`-beta`); ultima release
  **stabile** è `v0.62.4` (pubblicata 2026-07-08). Ogni tag ispezionato (`v0.62.4`, `v0.61.7`, `v0.60.12`,
  `v0.59.16`, `v0.58.19`, ecc.) espone manifest **multi-arch** con immagini sia `linux/amd64` sia
  `linux/arm64` (confermato via campo `architecture` nei manifest delle immagini del tag) — nessun rischio
  noto di incompatibilità arm64 per F7. Immagine pesa ~763 MB (layer amd64/arm64 comparabili): possibile
  onere su Raspberry Pi in termini di RAM/CPU a runtime (JVM), ma non di *build/pull* multi-arch.
- Decisione: pinnare `metabase/metabase:v0.62.4` (non `v0.50.30`, non `latest`, non linee beta) nel
  servizio `metabase` di `docker-compose.yml`. Nessuna scelta di skip Metabase in questa sessione: il
  peso reale su Raspberry va misurato empiricamente in F7 (nota di rischio, non decisione — l'alternativa
  UI React resta aperta come da ADR-0004 se il footprint risulta eccessivo). Aggiornamento immagine futuro
  segue comunque la policy di ADR-0004 (backup preventivo + lettura changelog prima di bump di versione).
- Conseguenze: `docker-compose.yml` ha un blocco `metabase` concreto e verificabile (`docker compose config`
  validato senza errori in questa sessione); nessuna ambiguità residua sul placeholder di ADR-0004. Rischio
  aperto per F7: verificare a runtime su hardware reale se `v0.62.4` (o la patch corrente a quel momento)
  è sostenibile su Raspberry Pi; se no, seguire l'alternativa già prevista (skip Metabase, anticipare F5).
- Nota proposta 2026-11-25 (ADR-0041, Proposed): il servizio passa sotto `profiles: ["metabase"]`,
  spento di default; il pin `v0.62.4` non cambia.

## ADR-0026 — Dark mode (F8): token semantici CSS su Tailwind v3 `class`, nessuna migrazione a v4, chartConfig condiviso obbligatorio

- Status: Accepted — Fase: F8 — Data: 2026-07-21
- Contesto: il frontend F5 non ha alcun supporto al tema scuro, e non parzialmente — proprio da zero.
  Inventario verificato sul codice: `frontend/tailwind.config.js` non dichiara la chiave `darkMode`
  (default `media`, cioè il tema seguirebbe il sistema **senza che nessuna classe `dark:` esista**);
  `frontend/src/index.css` contiene 3 righe (`@tailwind base/components/utilities`) e **zero CSS
  custom properties**; 31 occorrenze di classi colore hardcoded (`bg-white`, `text-gray-*`,
  `border-gray-*`) su 11 file; 5 letterali esadecimali passati direttamente a Recharts in
  `frontend/src/pages/Dashboard.tsx:44-84` (`#16a34a`, `#dc2626`, `#2563eb`, `#7c3aed`/`#ddd6fe`,
  `#0891b2`). shadcn/ui è adottata **a metà**: ci sono `lib/utils.ts` (`cn()`),
  `class-variance-authority` e 2 componenti in `components/ui/`, ma **nessun `components.json`** —
  la CLI non è mai stata inizializzata. Versioni reali: Tailwind `3.4.19` (pinnato in F5 per
  incompatibilità note), Recharts `^3.9.2`, React `19.2.7`.
  Ricerca best practice (2026): la strategia raccomandata è token semantici in `:root` e `.dark`
  (coppie `background`/`foreground`) mappati su utility Tailwind; per i grafici, colori dichiarati
  via variabili `--chart-N` e riferiti come `var(--chart-N)` — forma introdotta con Recharts v3,
  che il progetto ha già. La documentazione shadcn dichiara esplicitamente che i componenti restano
  compatibili con Tailwind v3: la migrazione a v4 non è un prerequisito.
- Decisione:
  1. **`darkMode: 'class'`** in `tailwind.config.js`, non `media`: la preferenza esplicita
     dell'utente deve poter vincere sul sistema operativo (F9 espone la scelta `light|dark|system`).
  2. **Token semantici** in `frontend/src/index.css`, `@layer base`, definiti in `:root` e
     ridefiniti in `.dark`: `--background --foreground --card --card-foreground --muted
     --muted-foreground --border --input --ring --primary --destructive --success` e
     `--chart-1 … --chart-5`. Formato **HSL triplo** (sintassi Tailwind v3, i token vanno avvolti in
     `hsl(var(--x))` nella config), non OKLCH: OKLCH è il default di Tailwind v4 e qui
     introdurrebbe una dipendenza dalla major che non stiamo adottando.
  3. **Nessuna migrazione a Tailwind v4** in questa fase. Sarebbe un cambio di build system nel
     mezzo di 7 feature, con impatto su tutto il CSS esistente e sulla build arm64 di F7. Il costo
     è pagare a mano il porting dei componenti shadcn che oggi arriverebbero in sintassi v4;
     accettato. Rivedibile con un ADR successivo, mai come effetto collaterale di un'altra fase.
  4. **La CLI shadcn resta non inizializzata**: nessun `components.json`. I componenti nuovi
     (`ChartContainer`, `ChartTooltip`) si portano a mano in `components/ui/`, coerentemente con
     come sono già arrivati `button.tsx` e `alert-dialog.tsx`. Introdurre la CLI ora
     riscriverebbe la configurazione esistente per allinearla ai default v4.
  5. **ThemeProvider + script inline anti-FOUC**: il context React gestisce `light|dark|system` e
     applica la classe su `document.documentElement`; uno **script inline in `index.html`**, che gira
     **prima** del bundle, legge localStorage e applica la classe. Senza quello script ogni
     caricamento lampeggia bianco prima che React monti — difetto visibile a ogni singolo reload.
  6. **`chartConfig` condiviso obbligatorio** (`frontend/src/lib/chart-config.ts`): nessun grafico,
     presente o futuro, dichiara colori propri. Stroke, fill, tick, grid e tooltip escono da lì,
     leggendo i token via `getComputedStyle`. Motivazione: un colore hardcoded è invisibile finché
     qualcuno non apre la pagina in dark, e allora è illeggibile — è esattamente lo stato attuale
     dei 5 esadecimali di `Dashboard.tsx`.
- Conseguenze: la superficie di conversione è nota e finita (31 classi su 11 file, 5 esadecimali su
  1 file), quindi F8 è verificabile per esaurimento e non a campione. Nessuna dipendenza nuova.
  Debito accettato: i componenti shadcn presi dal registry ufficiale andranno tradotti in sintassi
  v3 a mano finché non si deciderà la migrazione. Vincolo permanente introdotto: **ogni grafico
  nuovo passa dal `chartConfig` condiviso** — un `stroke="#..."` in una PR è un difetto, non una
  scelta.
- **Rettifica (2026-07-21, spec di dettaglio Blocco A** —
  `docs/superpowers/specs/2026-07-21-f8-f9-detail-spec.md`**)**: quattro correzioni di dettaglio
  implementativo emerse dalla verifica sul codice, nessun cambio di decisione.
  1. **p.2, elenco token incompleto**: si aggiungono `--primary-foreground`,
     `--destructive-foreground`, `--success-foreground`, `--warning`, `--warning-foreground`
     (le coppie foreground servono a `bg-primary text-white` e simili, che in dark si rompono;
     warning serve al banner di troncamento di `AiAssistant.tsx` oggi in amber hardcoded).
  2. **p.6, meccanismo dei colori chart**: `chart-config.ts` esporta **stringhe**
     `hsl(var(--chart-N))` passate tal quali a Recharts — il browser le risolve al toggle del tema.
     **Non** si usa `getComputedStyle`: si valuta al mount e lascerebbe i grafici col colore vecchio
     dopo il toggle finché non rimontano. Il tooltip (unico nodo HTML, non SVG) usa `contentStyle`
     con le stesse stringhe.
  3. **M8.4, componenti shadcn**: `ChartContainer`/`ChartTooltip` **non si portano**. Il loro
     compito (iniettare CSS var per serie, avvolgere `ResponsiveContainer`) è già coperto dalle
     stringhe del punto 2 e da `ResponsiveContainer` già in uso; il bisogno residuo è ~6 righe di
     `contentStyle` in `chart-config.ts`.
  4. **Contesto, conteggio esadecimali**: sono **6**, non 5 — `Dashboard.tsx:71` ne ha due sulla
     stessa riga (`stroke="#7c3aed" fill="#ddd6fe"`). Il criterio di accettazione conta i match del
     grep, non le righe.
- **Rettifica (2026-07-22, esecuzione T8-T12)**: due correzioni emerse durante l'implementazione,
  nessun cambio di decisione.
  1. **Conteggio token**: sono **22**, non 21 come detto in una sintesi in prosa durante
     l'esecuzione — l'elenco enumerato di p.2/della rettifica precedente era già corretto e
     completo, l'errore era solo nel numero riassuntivo. Nessun token mancante o in più.
  2. **Valori HSL concreti** (decisione aperta in questa spec, "giudizio a schermo, non su
     carta"): implementati in T8 come baseline shadcn "slate" per i token base/destructive, palette
     chart standard shadcn per `--chart-1..5`, e valori custom per `--success`/`--warning` coerenti
     con gli usi ambra/verde già presenti nel codice (`AiAssistant.tsx` banner troncamento). Valori
     esatti in `frontend/src/index.css:7-53`. **Approvazione utente 2026-07-22, con riserva
     esplicita**: *"la palette va bene, ma dovrà essere ritestata quando sarà davvero implementato
     l'intero stile nero (compreso lo sfondo)"* — approvazione provvisoria, non finale. La
     ri-validazione a schermo va ripetuta quando `/impostazioni` (T13) è una pagina reale e non più
     il placeholder di T6a, prima del merge del Blocco A. Non riaprire la scelta della palette
     stessa (shadcn slate + chart standard) senza un nuovo giro di review — solo i valori concreti
     restano da confermare a schermo.
- **Rettifica additiva (2026-07-25, Blocco B — pianificazione F12/F13)**: due token nuovi,
  `--chart-6` e `--chart-7`, in `frontend/src/index.css` (**sia** `:root` **sia** `.dark`) e in
  `tailwind.config.js`. Motivo: il donut "top 6 categorie + Altro" di F13 (ADR-0030 p.5) ha **7**
  fette, e `chartColors` ne ha solo 5. Gli indici 0-4 di `chartColors` restano **byte per byte
  invariati** — nessun grafico esistente cambia colore. Mancare il token in uno solo dei due temi
  riprodurrebbe la stessa classe di difetto già chiusa nel commit `7157e97` (leggibile in un tema,
  invisibile nell'altro).
- **Rettifica additiva (2026-10-20, Blocco C — CHECKPOINT UMANO 3, approvata dall'utente)**: in
  `.dark` il valore shadcn di `--destructive` (`0 62.8% 30.6%`) usato come **testo**
  (`text-destructive`, ~30 siti: errori, importi in uscita, KPI) dava contrasto **2.0:1** su
  `--background`. Nuovi valori solo in `.dark`: `--destructive: 0 90% 68%` e
  `--destructive-foreground: 222.2 84% 4.9%` (scuro, perché il rosso ora è chiaro). Contrasti
  WCAG calcolati: testo su background/card **6.62:1**, su muted **4.84:1**, foreground su
  `bg-destructive` **6.62:1**. `:root` (light) invariato, nessun token nuovo. Stessa classe di
  difetto di `--warning-foreground` corretto nell'audit post-merge del Blocco A.

## ADR-0027 — Settings centralizzati (F9): `/settings` unico punto di configurazione UI, tabella key/value, precedenza DB > env > default, whitelist esplicita e blacklist permanente

- Status: Accepted — Fase: F9 — Data: 2026-07-21
- Contesto: il progetto non ha alcun punto di configurazione in interfaccia. `backend/app/config.py`
  espone 13 impostazioni via env; `backend/app/models.py` non ha una tabella `settings` e la sua
  docstring lo dichiara esplicitamente rimandato ("sarà aggiunta in una fase successiva tramite
  Alembic revision dedicata"), coerentemente con ADR-0018 p.8 che l'aveva descopata per YAGNI
  ("env var basta finché non c'è UI, F5"). Quella condizione è ora caduta: la UI esiste, e F8
  introduce la prima preferenza che **non può** vivere in env, perché è dell'utente e non del deploy.
  Senza una regola, ogni fase futura aggiungerebbe il proprio pannello di configurazione dove
  capita. Serve inoltre una policy sui secret: F9 è la prima fase che crea una superficie HTTP di
  lettura della configurazione, cioè un modo nuovo di far uscire valori che finora vivevano solo
  nel processo.
- Decisione:
  1. **`/settings` è l'unico punto di configurazione esposto all'utente — vincolo permanente di
     prodotto.** Nessuna pagina costruisce un proprio pannello di impostazioni: ogni preferenza
     presente e futura passa da qui. È il motivo per cui la tabella è key/value.
  2. **Tabella `settings`**: `key TEXT PRIMARY KEY`, `value TEXT`, `updated_at`. Key/value e non
     colonne tipizzate: così ogni impostazione futura è un INSERT e **non** una migrazione. Il
     tipo si applica in lettura, lato applicazione.
  3. **Precedenza DB > env > default.** Env resta il bootstrap (primo avvio, deploy headless,
     Raspberry); il DB è la fonte di verità runtime quando la chiave è stata scritta almeno una
     volta. Non è una violazione di 12-factor: la configurazione di *deploy* resta in env, quella
     di *preferenza utente* vive nel dato, che è dove appartiene.
  4. **Whitelist esplicita**, con il momento di applicazione dichiarato chiave per chiave — è la
     differenza fra un'impostazione che funziona e un utente convinto che l'app ignori i suoi
     salvataggi:

     | Chiave | Quando ha effetto |
     |---|---|
     | `theme` | immediato |
     | `metabase_url` | immediato (solo destinazione del link) |
     | `ai_history_max_turns` | immediato, dalla domanda successiva |
     | `import_min_year` | immediato, dal prossimo import |
     | `backup_retention` | immediato, dal prossimo backup |
     | `backup_on_startup` | **solo al boot successivo** |

     L'indicazione compare **accanto al campo nella UI**, non solo qui. Ogni chiave aggiunta in
     futuro entra in whitelist **con la sua riga in questa tabella**: è parte del contratto.
  5. **`metabase_url` è solo la destinazione del link** mostrato dalla UI React. Il servizio
     Metabase resta definito in `docker-compose.yml`: cambiarlo da `/settings` **non riconfigura né
     riavvia nulla**. Serve a puntare a un'istanza su host o porta diversi (tipicamente il Pi).
  6. **Blacklist permanente** — mai leggibili né scrivibili da API o UI: `AI_API_KEY`,
     `GOOGLE_SA_KEY_PATH`, `GDRIVE_BACKUP_FOLDER_ID`, e qualunque chiave futura che sia un segreto
     **o un identificatore di risorsa privata**. `GDRIVE_BACKUP_FOLDER_ID` non è una credenziale ma
     identifica una cartella Drive personale: esporlo è una fuga di informazione, non una comodità.
     `GET /settings` restituisce per i secret solo un blocco `secrets_status` con
     `{configured: true|false}` e **mai il valore**; la UI li mostra come badge con la riga `.env`
     da usare, mai come campo di input.
  7. **Nota che vale come regola di progetto**: `GOOGLE_API_KEY` **non esiste** in questo repository
     e non va introdotta. La chiave del provider AI è `AI_API_KEY`, provider-agnostica per
     ADR-0023 p.3; un nome provider-specifico contraddirebbe l'adapter e andrebbe riscritto al
     primo secondo provider.
  8. **Test di blacklist automatico**: la suite fallisce se una chiave blacklistata compare in
     qualunque punto della risposta di `GET /settings`. Non è una verifica una tantum — è il
     guardrail che rende la regola 6 verificabile invece che dichiarata.
  9. **Il tema vive in due posti, con ruoli distinti**: DB = fonte di verità (sopravvive al cambio
     di browser), localStorage = cache letta dallo script inline anti-FOUC di ADR-0026 p.5. Non è
     duplicazione: la cache serve a un vincolo temporale (applicare la classe prima del bundle) che
     una lettura via API non può soddisfare.
- Conseguenze: una revision Alembic (tabella nuova, rischio nullo). Il vincolo del punto 1 diventa
  una regola non negoziabile in `CLAUDE.md`. La superficie HTTP guadagna un perimetro di sicurezza
  che prima non esisteva, e che ADR-0031 specializza per il caso Drive. Rischio residuo accettato:
  la precedenza DB > env può disorientare chi cambia una env var e non vede effetti — mitigato
  mostrando in `/settings` il valore effettivo e la sua provenienza.
- **Rettifica (2026-07-21, spec di dettaglio Blocco A** —
  `docs/superpowers/specs/2026-07-21-f8-f9-detail-spec.md`**)**: due correzioni di dettaglio
  implementativo, nessun cambio di decisione.
  1. **M9.5, path della pagina**: la pagina React è **`/impostazioni`**, l'endpoint resta
     `/settings`. Motivo: ADR-0033 — un path esatto condiviso tra endpoint API e route SPA produce
     il difetto già in produzione su `/backup` (hard-refresh → JSON grezzo). Il vincolo di prodotto
     del punto 1 ("unico punto di configurazione esposto all'utente") resta identico: cambia solo
     l'URL della pagina.
  2. **p.8, test di blacklist**: la formulazione "fallisce se una chiave blacklistata compare in
     qualunque punto della risposta" si contraddice col punto 6, che **impone** i nomi dei secret
     dentro `secrets_status`. Il test si riformula su tre asserzioni: (a) nessun **valore** di
     secret nella risposta (sentinelle iniettate in config); (b) nessuna chiave blacklistata
     nell'array `settings[]`; (c) `PUT` su chiave blacklistata e su chiave inesistente → 400 con
     **messaggio identico**, altrimenti la differenza permette di enumerare la blacklist.
- Nota 2026-10-23: la chiave blacklistata `google_sa_key_path` è **sostituita da
  `google_oauth_token_path`** (ADR-0035 p.9); il resto della blacklist è invariato.
- Nota proposta 2026-11-25 (ADR-0038, Proposed): il perimetro del punto 6 si estende ai path del
  filesystem (DB, backup, replica, secrets) in ogni risposta HTTP, body di successo e `detail` di
  errore: `POST /backup` e `GET /health` non li restituiscono più.
- Nota proposta 2026-11-29 (ADR-0040 p.9, Proposed; vale con la sua accettazione): settima chiave in
  whitelist, con la sua riga nella tabella del punto 4: `timezone` | immediato, dalla domanda
  successiva. Default `Europe/Rome`, nessuna variabile d'ambiente. Lo spec di una chiave guadagna una
  voce opzionale `validate` (funzione che solleva `ValueError`, quindi 422 dal router), usata solo da
  `timezone`; le altre chiavi non cambiano.
- Nota proposta 2026-11-29 (ADR-0040, seconda rettifica, Proposed; vale con la sua accettazione):
  **ottava chiave in whitelist**, `ai_model` | immediato, dalla domanda successiva. Precedenza DB >
  variabile `AI_MODEL` > default `gemini-3.1-flash-lite` (`env_attr: "ai_model"`, quindi `source`
  vale `env` sia con la variabile impostata sia col default di `config.py`); `validate` sul formato
  del nome. `/settings` resta l'unico punto di configurazione: il campo "Modello" sta nella sezione
  AI di `/impostazioni`. Il nuovo `GET /ai/models` è una **lettura di sola consultazione** (nomi dei
  modelli che la chiave può usare), non un pannello di impostazioni e non espone secret. La blacklist
  non cambia (regola 7 di `CLAUDE.md`).

- **Rettifica (2026-12-24, ADR-0044 p.2 e p.13 — `finanza-obiettivi`; l'ADR di rinvio resta `Proposed`)**: le chiavi
  `/settings` passano da 8 a 10: `finance_income_categories` e `finance_expense_categories`, tipo **lista di stringhe**
  (nomi di categoria, default `[]`), configurate solo dalla sezione «Finanza» di `/impostazioni`. Il valore non
  stringa viene scartato da `_coerce` in `services/settings.py` (mai sollevato). Nessun filtro sui conti.

## ADR-0028 — Inserimento manuale (F11): `POST /transactions`, `source='manual'`, duplicato consapevole con ordinale `#n` (specializza ADR-0005/ADR-0013)

- Status: Accepted — Fase: F11 — Data: 2026-07-21
- Contesto: verificato sul codice — `backend/app/routers/transactions.py` espone **solo**
  `GET`/`PUT`/`DELETE`; **non esiste alcun `POST /transactions`**. Le transazioni possono entrare
  unicamente da un import di file. Vincoli di schema rilevanti (`backend/app/models.py`):
  `hash_dedup` ha `unique=True` a livello DB (riga 104); `category_raw` è **NOT NULL** (riga 98);
  `source` è una stringa senza `CheckConstraint` (riga 102), quindi un valore nuovo non richiede
  migrazione; `import_batch_id` è nullable (riga 103). L'unicità di `hash_dedup` è ciò che rende
  idempotenti gli import (ADR-0005/0013) ed è quindi intoccabile — ma rende anche **impossibile**
  registrare due spese realmente identiche nello stesso giorno (due caffè, stesso importo, stessa
  categoria, stesso conto), che è un caso quotidiano e legittimo.
- Decisione:
  1. **`POST /transactions`** con body `date, amount, currency, type, category_id, account,
     comment, tag`. Il backend deriva `category_raw` dal nome della categoria canonica scelta,
     imposta `source='manual'` e `import_batch_id=NULL`. **Nessuna Alembic revision per F11**:
     nessuna colonna nuova, e `source='manual'` passa perché la colonna non ha vincolo di dominio.
  2. **Ordine di validazione vincolante**: il `category_id` ricevuto va verificato esistente con
     una **lookup esplicita → 404 se assente**, e solo *dopo* si deriva `category_raw`. Invertire i
     due passi produce `category_raw = None` su una colonna NOT NULL: l'errore emergerebbe come
     `IntegrityError` al commit, cioè un **500 opaco**, al posto di un 404 che dice quale categoria
     manca. Pydantic **non** copre questo caso: valida che l'intero sia un intero, non che esista
     nel database.
  3. **Duplicato consapevole**: se l'hash calcolato esiste già → **409** con la transazione gemella
     nel corpo, così l'utente vede *cosa* sta per duplicare. Reinvio con `allow_duplicate: true` →
     si scrive `hash_dedup = <hash_base>#<n>`, con `n` ordinale della ripetizione.
  4. **Il suffisso `#n` è il meccanismo scelto per convivere con l'unique constraint senza
     modificarlo** — va detto esplicitamente perché non è ovvio a chi legge il codice dopo:
     stringhe diverse, nessuna violazione, nessuna migrazione, `hash_dedup` resta `unique`.
     **Corollario vincolante: l'importer confronta sempre l'hash base, mai il suffisso.** Una riga
     forzata `#n` non partecipa al dedup degli import e non ne altera l'idempotenza. Questo
     **specializza** ADR-0005 e ADR-0013 (che definiscono la formula dell'hash) e **non li supera**:
     la formula resta identica, cambia solo cosa si scrive in colonna per una riga esplicitamente
     marcata come ripetizione voluta.
  5. **Serializzazione del calcolo di `n`.** Leggere l'ordinale e poi scrivere in due passi separati
     è una race: due invii ravvicinati leggono entrambi "nessun `#n` esiste", scrivono entrambi `#1`
     e il secondo esplode con `IntegrityError`. È raro in single-user ma non impossibile (doppio
     click, retry del browser) ed è il tipo di errore che si manifesta solo in produzione. Lettura
     dell'ordinale e insert avvengono nella **stessa transazione serializzata**, aperta con
     `BEGIN IMMEDIATE` (prende il lock di scrittura subito, non alla prima INSERT) — coerente con
     FastAPI unico writer (ADR-0001/ADR-0004). Come cintura: `IntegrityError` su `hash_dedup` →
     ricalcolo di `n` e **un solo** nuovo tentativo, poi 409. Test di regressione con due richieste
     concorrenti che devono produrre `#1` e `#2`, mai un 500.
  6. **Validazione doppia**: Pydantic lato backend (importo > 0, `type` in `expense|income`, data
     non futura oltre soglia) e gli stessi vincoli nel form React, con errori per campo. La
     validazione frontend è ergonomia, non sicurezza: quella che conta è la backend.
  7. **Campi immutabili invariati**: `PUT /transactions/{id}` continua a toccare solo
     `comment`/`tag`/`category_id` (ADR-0019 p.3). Una transazione manuale sbagliata si cancella e
     si riscrive, non si edita nei campi dell'hash.
- Conseguenze: nessuna modifica di schema in F11. Il dedup resta l'invariante centrale del progetto
  e guadagna una via d'uscita esplicita e tracciabile invece di un aggiramento silenzioso. Debito
  noto accettato: il suffisso rende `hash_dedup` non più un hash puro ma "hash + discriminante di
  ripetizione" — chi scrive query dirette sul DB deve saperlo, ed è il motivo per cui il punto 4
  esiste.
- **Rettifica (2026-07-25, spec di dettaglio Blocco B, §3 D5)**: il punto 5 sopra prescriveva
  `BEGIN IMMEDIATE` per serializzare lettura dell'ordinale e insert. Verificato sul codice: **zero
  occorrenze** di `BEGIN IMMEDIATE` o di retry su `IntegrityError` in tutto `backend/app/` — il
  meccanismo andrebbe costruito da zero, e nel modo sbagliato.
  1. **Niente `BEGIN IMMEDIATE`.** Ottenerlo con pysqlite richiede `isolation_level=None` più un
     listener `begin` **engine-wide** su `app.db.engine`: cambierebbe il comportamento
     transazionale di *ogni* endpoint (import compresi, migliaia di righe) e resterebbe **senza
     copertura di test**, perché i 148 test esistenti costruiscono ciascuno il proprio engine e non
     passano da quello dell'app.
  2. **Il meccanismo reale**: si arbitra il vincolo UNIQUE **già esistente** su `hash_dedup` con
     retry — su `IntegrityError` si ricalcola l'ordinale `n` e si ritenta, **un solo nuovo giro**
     poi 409 (implementazione T7: max 8 giri). Corretto per costruzione anche senza serializzazione
     esplicita, blast radius nullo rispetto al resto del backend.
  3. **Corollario non negoziabile**: `category_id` va validato con lookup esplicita **prima** di
     entrare nel loop di retry. Con `PRAGMA foreign_keys=ON` (`db.py:24`) attivo, una violazione FK
     produce un `IntegrityError` indistinguibile da quello su `hash_dedup`: senza il check
     anticipato il loop girerebbe fino a esaurimento tentativi e restituirebbe un **409 fuorviante**
     al posto del 404 corretto.
  4. **Copertura di concorrenza dichiarata, non simulata**: nessun test a due thread — la fixture
     in-memory `StaticPool` ha connessione singola e non può avere un secondo writer; su una
     fixture file-based introdurrebbe `database is locked` intermittente. La suite copre il path
     sequenziale (ordinale libero, ordinale occupato→retry, costante→409, categoria assente→404
     senza consumare retry).
  5. **Nota UI (F11, T10)**: l'inserimento manuale è un **dialog** aperto via stato React dentro
     `/transazioni`, non una route nuova — nessuna voce aggiuntiva in `SPA_ROUTES`/`App.tsx`,
     ADR-0033 invariato.
- **Rettifica (2026-07-25, CHECKPOINT UMANO 1)**: durante CP1 l'implementazione originale
  rifiutava con **422** una `date` oltre `MAX_FUTURE_DAYS` (1 giorno). L'utente ha corretto la
  scelta: **non è un rifiuto secco**. Se la data è oltre soglia, il backend risponde **409** con
  `{"message", "reason": "future_date", "transaction": null}` invece di inserire — stessa
  meccanica del duplicato consapevole (punto 3 sopra), non una validazione bloccante. Il client
  rimanda lo stesso body con `confirm_future_date: true` per procedere comunque. Nessuna soglia
  numerica cambiata (resta 1 giorno): cambia solo cosa succede quando la si supera — un avviso
  con via d'uscita esplicita, non un errore. Il 409 di duplicato e quello di esaurimento ordinale
  (punto 3) guadagnano lo stesso discriminante `"reason"` (`"duplicate"` / `"ordinal_exhausted"`)
  per uniformità del contratto congelato da CP1: un client può gestire tutti i 409 di
  `POST /transactions` con lo stesso pattern "leggi `reason`, mostra il dialog giusto".
- Nota proposta 2026-11-25 (ADR-0039, Proposed): il conto si risolve sul canonico prima dell'hash
  base; il twin check cerca con `.in_()` la famiglia di hash (canonico e alias) e il `#n` si
  calcola sull'hash base della gemella trovata. Il corollario del p.4 resta: l'importer confronta
  solo hash base.
- Nota proposta 2026-11-26 (ADR-0038 p.6, Proposed): la rettifica del 2026-07-25 sopra rifiuta
  `BEGIN IMMEDIATE` per due motivi: il listener `begin` sarebbe **engine-wide** (cambierebbe ogni
  endpoint, import compresi) e resterebbe **senza copertura**, perché i test non passano
  dall'engine dell'app. ADR-0038 p.6 **non** li contraddice, li supera: `BEGIN IMMEDIATE` si emette
  **solo** dentro la sezione di scrittura (`maintenance.writer`), per la sola durata della
  sezione, senza listener e senza `isolation_level=None`; le altre connessioni (Alembic, restore,
  replica, endpoint fuori sezione) non cambiano; e il meccanismo è lo stesso sugli engine dei
  test, quindi i test lo esercitano. Il retry su `IntegrityError` di `POST /transactions` resta
  com'è (cintura): dopo ogni `rollback()` dentro la sezione si riarma la transazione. Il punto 4
  della rettifica ("nessun test a due thread") resta vero per `test_transactions_manual.py`; il test
  di interleaving di ADR-0038 p.6 è deterministico (due thread, `Event`, DB su file) e non può
  produrre `database is locked` intermittenti.

## ADR-0029 — Filtri avanzati e ricerca full-text (F12): SQLite FTS5 con trigger, rebuild post-restore, gate arm64 come prerequisito di merge, URL come unico stato dei filtri

- Status: Accepted — Fase: F12 — Data: 2026-07-21
- Contesto: `list_transactions` (`backend/app/routers/transactions.py:36-70`) filtra oggi solo per
  `year_month`, `category_id`, `account`, `type`, senza alcuna ricerca testuale. Il dataset reale è
  di <conteggio> transazioni con crescita di circa 50/mese: su questi volumi un `LIKE '%termine%'` sarebbe
  istantaneo. L'utente ha scelto comunque **FTS5**, accettando il costo di un secondo indice da
  mantenere coerente, in cambio di ranking, query booleane, match per prefisso e di una base
  riusabile per un eventuale retrieval AI futuro. Due fatti del progetto rendono la scelta non
  gratuita: (a) `POST /backup/restore` **sovrascrive il file DB** (ADR-0018 p.5), quindi un indice
  costruito prima del restore descrive dati che non esistono più; (b) F12 arriva *prima* della
  chiusura di F7 sul Raspberry, e la disponibilità di FTS5 dipende da come è compilato l'SQLite
  dell'immagine.
- Decisione:
  1. **Tabella virtuale FTS5 `transactions_fts`** su `comment`, `tag`, `category_raw`
     (content-table sincronizzata con `transactions`), più **tre trigger** INSERT/UPDATE/DELETE e
     il popolamento iniziale nella migrazione stessa. FastAPI è unico writer (ADR-0001), quindi i
     trigger sono l'unico punto di sincronizzazione necessario.
  2. **Gate arm64, prerequisito bloccante del merge del blocco.** Se l'SQLite dell'immagine arm64
     non avesse FTS5, la migrazione fallirebbe al primo `docker compose up` sul Pi rompendo **il
     deploy**, non solo la ricerca. Verifica con lo stesso metodo del gate F7 (ADR-0024 p.2):
     `docker buildx build --platform linux/arm64 --load`, poi nel container emulato
     `SELECT fts5_version();` deve rispondere. Se fallisce, il blocco **non si mergia**: si torna a
     `LIKE` e si riapre la decisione con un nuovo ADR. Non è rimandabile alla sessione-Pi: sarebbe
     scoprire il problema quando è già in produzione.
     > **Correzione di fatto (2026-10-13), decisione invariata**: `fts5_version()` non è una
     > funzione SQL reale di SQLite (falso negativo garantito, emerso al gate T0 del Blocco B). Il
     > metodo di verifica è `PRAGMA compile_options` (deve contenere `ENABLE_FTS5`) + una
     > `CREATE VIRTUAL TABLE ... USING fts5(...)` di prova con `MATCH` e `'rebuild'`.
  3. **Check fail-fast all'avvio** che l'SQLite in esecuzione abbia FTS5, con errore esplicito se
     assente — stessa logica del gate, applicata a runtime per l'ambiente reale.
  4. **Rebuild dell'indice dopo `POST /backup/restore`**, dentro la stessa procedura che già
     rigenera la replica Metabase. Senza, la ricerca risponderebbe su dati vecchi **senza segnalare
     nulla**: un errore silenzioso, la categoria peggiore.
  5. **Filtri su `GET /transactions`**: `date_from`, `date_to`, `category_id`, `account`,
     `amount_min`, `amount_max`, `type`, `q` (full-text). `year_month` **resta** per compatibilità:
     è consumato dalla UI esistente e dai test.
  6. **Raggruppamento** `group_by=category|month|account`, con intestazioni di gruppo e subtotali,
     senza rompere la paginazione (ADR-0020: ordinamento `date desc, id desc` invariato).
  7. **URL come unico stato dei filtri**: `useSearchParams` di React Router (già dipendenza, nessuna
     libreria nuova) è la fonte di verità, e alimenta la `queryKey` di TanStack Query. Nessuno stato
     di filtro in `useState` parallelo all'URL — due fonti di verità divergono al primo back del
     browser. Effetto: ogni configurazione di filtri è un permalink incollabile e ricaricabile.
- Conseguenze: una revision Alembic con rischio medio, ridotto a basso dal gate del punto 2. Il
  progetto acquisisce un indice secondario, quindi un nuovo modo di essere incoerente: i punti 3 e 4
  sono le due cinture. Beneficio collaterale registrato ma **fuori scope**: con FTS5 in casa, un
  tool AI `search_transactions` read-only diventerebbe banale (nota in ADR-0032). Rischio residuo:
  se in futuro qualcuno scrivesse sul DB fuori da FastAPI, i trigger resterebbero l'unica difesa —
  accettabile finché ADR-0001 regge.
- **Rettifica (2026-07-25, spec di dettaglio Blocco B, §3 D2)**: il punto 6 sopra chiedeva
  intestazioni di gruppo e subtotali "senza rompere la paginazione" — due requisiti che litigano:
  con `page`/`page_size` applicati, un gruppo può spezzarsi fra due pagine e il subtotale mostrato
  sarebbe quello della sola pagina, senza alcun errore che lo segnali. **`group_by` diventa un ramo
  a short-circuit**: risponde `{groups: [{key, count, total}]}` — solo subtotali, nessuna riga di
  transazione — e **ignora** `page`/`page_size` invece di applicarli ai gruppi. Non è una feature in
  meno: è l'unico modo per cui un subtotale significhi davvero "totale del gruppo" e non "totale
  della pagina corrente del gruppo".
- **Rettifica (2026-07-25, esecuzione T3)**: il punto 1 elencava solo `comment`, `tag`,
  `category_raw` come colonne indicizzate da `transactions_fts`. La spec di dettaglio §5 (stessa
  sessione di pianificazione, non riallineata qui) aggiunge **`account`** come quarta colonna,
  implementata coerentemente in T3. Colonne corrette: `comment`, `tag`, `category_raw`, `account`.

## ADR-0030 — Dashboard avanzate (F13): estensione del service layer di F6, mai un secondo; "saldo cumulato" non è "patrimonio netto"; Metabase invariata

- Status: Accepted — Fase: F13 — Data: 2026-07-21
- Contesto: la Dashboard React attuale ha 4 grafici; l'utente ne chiede sei fra cui "andamento
  patrimonio netto". Verifica sul modello dati: `transactions` è l'unica tabella di fatti, non
  esistono saldi iniziali, asset, passività né snapshot patrimoniali. Il patrimonio netto (attività
  meno passività) **non è calcolabile** con i dati presenti: ciò che si può mostrare è la somma
  cumulata di entrate meno uscite, che coincide col patrimonio solo se si parte da zero e tutto
  transita dai conti tracciati. Sul lato backend, F6 ha già estratto le aggregazioni in
  `backend/app/services/insights.py` con filtri opzionali (ADR-0023 p.5), consumato oggi da **due**
  chiamanti: `GET /insights` e il tool AI `get_insights`.
- Decisione:
  1. **Le dashboard React sono complementari a Metabase, che resta invariata.** ADR-0004 e ADR-0019
     non sono superati: due UI indipendenti sullo stesso backend, nessuna duplicazione di logica di
     scrittura.
  2. **Estensione di `services/insights.py`, mai un secondo service layer.** Le aggregazioni nuove
     entrano nello stesso modulo riusando i filtri esistenti: nessun SQL duplicato. Pannelli React,
     `GET /insights` e tool AI restano alimentati dalle stesse funzioni.
  3. **Criterio di accettazione esplicito**: le firme esistenti restano **backward-compatible** —
     parametri nuovi solo come argomenti opzionali con default, mai riordinati, mai rinominati. I 5
     test F5 su `GET /insights` senza parametri devono passare **invariati, senza una riga toccata**:
     se serve modificarli, è la firma ad essere rotta ed è la firma a tornare indietro. **Il tool
     `get_insights` del registry AI rientra nello stesso criterio di merge**, non in una nota a
     margine: è il secondo consumatore ed è silenzioso — una firma rotta lì non fallisce a compile
     time, fallisce la prima volta che il modello chiama il tool, cioè in produzione.
  4. **Divieto di nomenclatura**: la parola "patrimonio" non compare in UI, tooltip, titoli di
     pannello né nomi di campo API. Il pannello si chiama **"Saldo cumulato"**. Un'etichetta
     approssimata, anche fra parentesi, diventa comunque la dicitura che l'utente legge e su cui
     prende decisioni. Il patrimonio netto reale richiede un modello asset/passività: sottosistema
     separato, fuori scope, con spec e ADR propri quando partirà.
  5. **Set di pannelli**: saldo cumulato (area/line) · cash flow mensile (barre entrate/uscite +
     linea netto, finestra 12 mesi) · spese per categoria (**donut**, top 6 + "altro") · trend
     risparmio (% = (entrate − uscite)/entrate) · confronto mese su mese (barre + delta %) · riga di
     4 KPI (entrate, uscite, netto, tasso di risparmio).
  6. **Donut, non treemap.** Ricerca best practice: il treemap serve a dati gerarchici con molte
     foglie; sotto una quindicina di categorie comunica *meno* di un donut o di un bar chart, e
     viene scelto per estetica da cruscotto. La soglia "treemap solo oltre ~15 categorie" è una
     **nota di design, non una condizione da implementare**: nessun `if` che cambi tipo di grafico
     a runtime, nessun test che la verifichi. Oggi si implementa il donut.
  7. **Ogni grafico usa il `chartConfig` condiviso** di ADR-0026 p.6. Nessun colore dichiarato nel
     componente.
  8. **Nota sul punto aperto P1**: se la misura su Raspberry (ADR-0025) portasse a fermare Metabase,
     queste dashboard smetterebbero di essere complementari e diventerebbero l'unica superficie
     analitica. In quel caso servirà un **ADR successivo che specializza questo**, mai una modifica
     retroattiva del presente.
- Conseguenze: nessuna revision Alembic in F13. Il service layer di F6 si consolida come punto unico
  di aggregazione, il che paga oltre F13. Rischio residuo: la dashboard React e le card SQL di
  Metabase (F3) calcolano gli stessi indicatori con motori diversi — la verifica incrociata contro i
  totali noti del dataset F2 (<conteggio> transazioni, uscite <importo>, entrate <importo>) resta il
  controllo che li tiene allineati.
- **Rettifica (2026-07-25, spec di dettaglio Blocco B, §3 D1)**: il punto 2 sopra ("estensione di
  `services/insights.py`, mai un secondo service layer") resta valido, ma il piano dava per scontato
  che i pannelli uscissero anche dallo stesso *endpoint* `GET /insights`. Verificato sul codice:
  `test_insights.py:117-118` è l'unico dei 5 test F5 che asserisce con `==` sul **body intero** —
  qualunque chiave aggiunta a `GET /insights` lo romperebbe. **I sei pannelli escono da un endpoint
  nuovo, `GET /insights/panels`**, con contratto proprio (forma a chiavi nominate, congelato in
  `2026-07-25-f11-f12-f13-detail-spec.md` §7). `GET /insights` resta **byte-identico**, i 5 test F5
  passano invariati. Il divieto del punto 2 è su un secondo *service layer* — `services/insights.py`
  resta l'unico produttore di aggregati per entrambi gli endpoint — non su un secondo *endpoint*.
- Nota proposta 2026-11-25 (ADR-0041, Proposed): la condizione del p.8 si realizza per scelta;
  ADR-0041 è l'ADR successivo richiesto. Le dashboard React diventano la superficie analitica di
  default.
- Nota proposta 2026-12-06 (ADR-0042 p.10, Proposed; vale con la sua accettazione): il pannello
  "confronto mese su mese" del p.5 ("barre + delta %") diventa una **tabella con mini-barre** (top 8 +
  "Altre categorie", "nuova" / "−100%" per i casi con zero, Δ € e Δ %), con colori dei soli token
  semantici. Il resto del set di pannelli e il contratto di `/insights/panels` non cambiano.
- Nota 2026-12-07 (ADR-0043 p.2, ora Accepted dal 2026-12-08): i sottotitoli dei
  pannelli finestrati (cash flow, categorie, saldo cumulato, trend risparmio) **non sono più fissi** su
  "ultimi 12 mesi": seguono il periodo scelto nel selettore della dashboard (prop `windowLabel`:
  "ultimi 12 mesi" | "tutto lo storico"). Il confronto mese su mese resta indipendente dalla finestra
  (riceve il `date_from` del chiamante). Contratto di `/insights/panels` invariato.

## ADR-0031 — Test di connettività Google Drive (F10): probe write→read→delete, credenziali lette solo da config, errori sanitizzati, cleanup best-effort (specializza ADR-0018 e ADR-0027)

- Status: Accepted — Fase: F10 — Data: 2026-07-21
- Contesto: il backup su Drive esiste da F4 ma è verificabile solo eseguendo un backup vero, e
  fallisce in modo silenzioso per scelta (best-effort, ADR-0018 p.3): l'utente scopre che la
  Service Account non è configurata bene solo leggendo `drive_error` in fondo alla risposta di un
  backup. Fatto tecnico determinante (`backend/app/drive.py:16`): lo scope OAuth usato è
  `drive.file`, che rende visibili alla Service Account **solo i file creati da lei**. Ne segue che
  una `files().list()` su una cartella condivisa ma vuota e una su una cartella **non** condivisa
  restituiscono lo stesso risultato: nessun file, nessun errore. Un test di sola lettura potrebbe
  quindi passare mentre il backup fallirebbe.
- Decisione:
  1. **`POST /backup/gdrive-test` esegue un probe reale**: crea un file di pochi byte nella cartella
     configurata, lo rilegge per id, lo cancella. Con scope `drive.file` è **l'unico test che
     dimostra il permesso effettivamente richiesto dal backup**, cioè la scrittura.
  2. **Credenziali lette solo internamente. Questo punto specializza ADR-0027 p.6** (blacklist):
     l'endpoint legge `GDRIVE_BACKUP_FOLDER_ID` e `GOOGLE_SA_KEY_PATH` da `config.py`, **non li
     accetta nel body** della richiesta e **non li restituisce** nella risposta, nemmeno
     parzialmente. Il valore circola solo dentro il processo backend.
  3. **Sanitizzazione degli errori, con meccanismo fissato** — due implementazioni diverse qui
     divergono subito, e l'errore Drive per una cartella inesistente contiene proprio l'id
     blacklistato: (a) il messaggio si costruisce dai **campi strutturati** di
     `googleapiclient.errors.HttpError` (`resp.status`, `reason`), non da `str(exc)`, che è il posto
     dove l'id finisce; (b) qualunque stringa che esca comunque passa da **una sola** funzione di
     redazione che fa `str.replace` **letterale** dei valori noti letti da `config`, sostituendoli
     con segnaposto — **non** una regex euristica che indovina cosa somiglia a un id e sbaglia in
     entrambe le direzioni; (c) test che chiama l'endpoint con un folder_id fasullo e asserisce che
     quella stringa non compaia in nessun punto della risposta.
  4. **Esiti diagnostici distinti**, mai un generico "errore": Service Account non montata, JSON
     malformato, folder id mancante, cartella non condivisa (404), permesso insufficiente (403),
     quota superata, timeout. Un messaggio che nomina la causa rimanda alla procedura di condivisione
     cartella già documentata in `docs/SECURITY.md`.
  5. **Cleanup best-effort, non garanzia.** Nome deterministico
     `portfolio_gdrive_probe_<YYYYMMDD_HHMMSS>.probe`, con prefisso **distinto** da `BACKUP_PREFIX`
     così che la retention dei backup non lo tocchi mai e viceversa. Se la creazione riesce e la
     lettura va in timeout (rete caduta, i 30s di `DRIVE_TIMEOUT_SECONDS` scaduti) il backend
     potrebbe non riuscire nemmeno a cancellare: il test **fallisce con l'errore reale** e non lo
     maschera dichiarando successo, la cancellazione è tentata comunque in un `finally`, e **ogni
     esecuzione inizia rimuovendo gli orfani** che matchano il prefisso. Un residuo su Drive non è
     un fallimento dell'app — stesso spirito non-bloccante di ADR-0018 p.3/p.4.
  6. **Il pulsante in UI non espone nulla**: mostra esito e dettaglio diagnostico, mai il folder id,
     che non è né visibile né modificabile (ADR-0027 p.6).
- Conseguenze: nessuna modifica di schema, nessuna dipendenza nuova (riusa `get_drive_service` di
  F4). La configurazione Drive diventa verificabile **prima** di scoprirla rotta durante un backup.
  Trade-off accettato e dichiarato in `docs/SECURITY.md`: il test **scrive davvero** nel Drive
  dell'utente, sia pure un file effimero di pochi byte.
- **Rettifica (2026-10-14, spec di dettaglio Blocco C** —
  `docs/superpowers/specs/2026-10-14-f10-f14-detail-spec.md` **§3-§4)**: dettaglio
  implementativo fissato prima del codice, decisioni di fondo invariate.
  1. **Contratto**: `POST /backup/gdrive-test` risponde **200 per ogni esito diagnostico**, positivo
     o negativo — il risultato del test è il payload, non un errore dell'endpoint — con `ok`,
     `outcome` (11 codici: `ok`, `sa_missing`, `sa_invalid`, `folder_id_missing`,
     `sa_auth_failed`, `folder_not_found`, `permission_denied`, `quota_exceeded`, `timeout`,
     `network_error`, `unexpected`), `stage` (`config`/`cleanup`/`write`/`read`/`delete`),
     `message` (testo fisso per esito, con rimedio), `google_status`, `google_reason`,
     `probe_written`, `probe_deleted`, `orphans_removed`, `elapsed_ms`. **409** se un probe è già
     in corso (lock di modulo non bloccante: due probe paralleli si cancellerebbero il file a
     vicenda come "orfano"). `folder_id_missing` blocca **prima** di scrivere: `upload_file` con
     folder id vuoto caricherebbe nella root della Service Account, invisibile all'utente.
  2. **Precisazione del p.3(a)**: in `googleapiclient` `HttpError.reason` è il **messaggio umano**
     di Google (per un 404: `"File not found: <folder_id>."`), non un token. Si usano solo
     `exc.resp.status` e il valore `"reason"` del primo dict di `exc.error_details` quando questo è
     una lista (`notFound`, `storageQuotaExceeded`, …); `error_details` può essere una stringa
     col messaggio o col body grezzo e in quel caso non si usa. Mai `str(exc)`, `exc.reason`,
     `exc.content`, `exc.uri`.
  3. **Funzione di redazione** `redact()` in `backend/app/drive.py`: `str.replace` letterale dei
     valori **non vuoti** delle tre chiavi di `BLACKLIST` (ADR-0027 p.6), in ordine di lunghezza
     decrescente. Il valore vuoto va saltato: `"abc".replace("", "X")` vale `"XaXbXcX"`.
  4. **Il probe riusa `upload_file` e `delete_file`** di F4: un probe con parametri diversi dal
     backup proverebbe un'altra cosa. Pulizia orfani con le stesse operazioni list/delete della
     retention: un loro fallimento interrompe il test con l'esito reale.
  5. **Estensione a `POST /backup`** (decisione D7, approvata dall'utente): `run_backup()`
     restituiva `drive_error = str(exc)`, che con una cartella non condivisa conteneva il folder id
     e veniva mostrato in UI — violazione **attiva** della regola 7 di `CLAUDE.md`. Ora
     `drive_error` è il `message` dell'esito classificato e i log passano da `redact()`; forma del
     body invariata. Test di regressione: folder id assente dalla risposta di **entrambi** gli
     endpoint.
- **Rettifica (2026-10-19, CHECKPOINT UMANO 2 — task T7b, approvata dall'utente)**: due
  estensioni a `run_backup()` nello spirito della rettifica p.5 (D7), nessun nuovo ADR.
  1. **Folder id vuoto anche nel backup (G2)**: il p.1 bloccava `folder_id_missing` solo nel
     probe; `run_backup()` invece chiamava `upload_file` senza `parents` → file nella root della
     Service Account e `drive_uploaded: true` con configurazione incompleta. Ora, con Service
     Account presente e `GDRIVE_BACKUP_FOLDER_ID` vuoto, nessun upload né retention Drive,
     `drive_error = outcome_message("folder_id_missing")`; backup e retention locali eseguiti
     comunque. Ordine dei controlli identico al probe: prima la Service Account (`sa_missing`),
     poi il folder id. Test di regressione dedicato.
  2. **Ultimo esito visibile (`GET /backup/last`)**: il backup di avvio (`backup_on_startup`,
     ADR-0018 p.6) gira in un thread e il suo esito restava solo nel log. `run_backup(trigger)`
     registra ora, su successo ed errore, `{at, trigger, local_ok, drive_uploaded, drive_outcome,
     message}` in uno stato di modulo **in memoria** protetto da lock (nessuna tabella, nessuna
     revision: si perde al riavvio ed è ricreato dal backup di avvio). `message` viene solo da
     `outcome_message()` o da un testo fisso, mai da `str(exc)`; `null` se nessun backup è stato
     eseguito nel processo. Il log d'errore del thread di avvio (`main.py`) passa da `redact()`.
     La pagina `/backup-restore` lo mostra come banner "Ultimo backup" (T8).
- **Rettifica (2026-10-20, CHECKPOINT UMANO 2 — probe reale)**: il probe dal container ha
  restituito HTTP 403 `accessNotConfigured` in `cleanup` (Google Drive API non abilitata nel
  progetto GCP della Service Account). La regola "ogni 403 non di quota → `permission_denied`"
  mostrava il rimedio sbagliato ("condividi la cartella"). Aggiunto il **12° esito**
  `api_disabled` (403 con reason `accessNotConfigured` o `SERVICE_DISABLED`), con rimedio
  "abilita Google Drive API nel progetto della SA". Vale anche per `drive_error` di
  `POST /backup` e per `GET /backup/last` (stessa `classify_drive_error`). Contratto per il resto
  invariato; test sul probe e sulla classificazione.
- **Rettifica 2026-10-23 (ADR-0035)**: i tre esiti legati alla Service Account sono rinominati e
  ridefiniti — `sa_missing` → `auth_missing`, `sa_invalid` → `auth_invalid`, `sa_auth_failed` →
  `auth_expired` — e `folder_not_found`/`quota_exceeded` cambiano significato e messaggio. Il
  numero di esiti (12) e la forma di `ProbeResult` restano invariati; la classificazione resta sui
  soli campi strutturati.

## ADR-0032 — Persistenza chat AI (F14): `chat_sessions`/`chat_messages`, finestra di contesto troncata nell'adapter, scrittura solo dal router, modello sempre read-only (specializza ADR-0023)

- Status: Accepted — Fase: F14 — Data: 2026-07-21
- Contesto: ADR-0023 p.6 ha scelto per F6 un layer AI **stateless**: nessuna memoria fra chiamate,
  nessuna tabella, nessuna revision. La conseguenza pratica è che una domanda di follow-up ("e il
  mese prima?") non è rispondibile, perché il modello non sa a cosa si riferisca. L'utente chiede
  storicità delle conversazioni e memoria. Fatti dal codice: `AIProvider.answer(question, session)`
  è una classe astratta con un solo adapter concreto (`gemini.py`) e un fake usato nei test via
  `dependency_overrides`; `POST /ai/query` restituisce già una lista `tools_used` nella forma
  `[{name, args, result_summary}]` (`backend/app/routers/ai.py:82-85`). Il registry
  (`backend/app/ai/tools.py`) contiene 4 tool **tutti read-only**, con guardrail testato.
  L'utente ha scelto la memoria conversazionale **senza RAG**: i tool esistenti coprono già le query
  sui dati, e un retrieval vettoriale porterebbe una dipendenza nativa da compilare per arm64
  (rischio diretto su F7) per un beneficio non dimostrato su poche centinaia di righe.
- Decisione:
  1. **Due tabelle**: `chat_sessions (id, title, created_at, updated_at)` e `chat_messages (id,
     session_id FK, role, content, tools_json, created_at)`, con indice su `(session_id,
     created_at)`. Questo **specializza** ADR-0023 p.6, che dichiarava l'assenza di tabelle: lo
     stateless era una scelta di scope della fase, non un invariante di architettura.
  2. **Formato di `tools_json` fissato ora**, prima dell'implementazione: è il tipo di dettaglio
     che, deciso implicitamente da chi scrive per primo, diventa costoso da cambiare perché i dati
     storici sono già nel formato sbagliato. Colonna **TEXT** contenente una stringa JSON
     (`json.dumps`) il cui contenuto è **la stessa lista già restituita da `POST /ai/query`**:
     `[{"name": …, "args": {…}, "result_summary": …}]`. Un solo shape in tutto il sistema — risposta
     API, riga di DB e rendering della traccia leggono la stessa struttura. `NULL` per i messaggi
     `role="user"`. Nessuna tabella `chat_tool_calls`: sarebbe normalizzare un payload che non viene
     mai interrogato per campo, solo riletto intero.
  3. **Contratto provider**: `AIProvider.answer(question, session, history=None)`. È un **breaking
     change** su una classe astratta, e `history=None` con default fa compilare tutto senza fallire
     — una regressione sarebbe silenziosa. **Ordine dei task obbligatorio**: (1) aggiornare il fake
     provider perché registri la history ricevuta **e il suo numero di elementi**, e scrivere il
     test che asserisce l'arrivo delle ultime N coppie — **il test deve fallire qui**, ed è l'unico
     momento in cui si vede che sta misurando qualcosa; (2) solo dopo cambiare la firma su
     `AIProvider` e sull'adapter; (3) infine router, persistenza e UI. Criterio di merge del blocco:
     evidenza documentata del passaggio rosso→verde **più** suite verde dopo il cambio di firma —
     la sola suite verde non dimostrerebbe nulla.
  4. **Il troncamento vive nell'adapter, non nel router.** Il router carica dal DB e passa la
     conversazione; l'adapter applica il cap `ai_history_max_turns` (default 6, configurabile da
     `/settings`, ADR-0027) prima di chiamare il provider. Il limite di contesto è una proprietà del
     provider e del modello, non del dominio: metterlo nel router lo imporrebbe a ogni adapter
     futuro. Due test distinti lo verificano: sul fake, la history arriva **completa** dal router;
     sull'adapter in isolamento, una history lunga viene **troncata** prima della chiamata.
  5. **Endpoint e cancellazioni distinte**, con la cautela applicata dove serve — precedenti:
     ADR-0018 p.5 (`confirm: true` obbligatorio sulle operazioni distruttive) e ADR-0019 p.6
     (conferma a 2 step in UI):
     - `POST /ai/query` accetta un `session_id` opzionale (assente → nuova sessione);
     - `GET /ai/sessions` (elenco), `GET /ai/sessions/{id}` (messaggi);
     - `DELETE /ai/sessions/{id}` — **una sola** conversazione, **senza `confirm`**: la perdita è
       circoscritta e l'utente ha appena indicato quale riga colpire;
     - `DELETE /ai/sessions` — **azzera tutto lo storico**, `confirm: true` **obbligatorio**. È
       l'endpoint dietro il pulsante "Azzera storico", e qui la conferma serve perché non esiste
       modo di ricostruire cosa è andato perso.
  6. **Il modello resta read-only, senza eccezioni.** La persistenza è scritta **dal router**, mai
     da un tool: nessun tool di scrittura entra nel registry, e ADR-0023 p.4 resta invariato. Test
     di regressione che scandisce il registry dopo l'introduzione della persistenza — è
     esattamente il momento in cui la tentazione di "un tool che salva" sarebbe più forte.
  7. **Nessun RAG.** Scartati sia il retrieval vettoriale (dipendenza nativa, rischio arm64 su F7,
     costo di embedding a ogni import) sia, per ora, un tool di ricerca testuale. Nota: l'indice
     FTS5 introdotto da ADR-0029 renderebbe banale un `search_transactions` read-only — registrato
     come evoluzione futura, **fuori scope qui**.
  8. **Conseguenza privacy, da documentare in `docs/SECURITY.md`**: la finestra di contesto viene
     **rispedita al provider a ogni domanda successiva**, quindi il volume di dati in egress cresce
     con la lunghezza della conversazione, e le conversazioni restano **persistite in locale** fino
     a cancellazione esplicita. "Azzera storico" è anche una leva di privacy, non solo di pulizia.
     ADR-0023 p.9 resta valido e si estende: l'egress avviene sempre e solo su submit esplicito.
- Conseguenze: una revision Alembic (due tabelle nuove, rischio nullo). Il costo per domanda cresce
  con la lunghezza della conversazione — il cap del punto 4 è la leva che lo governa, ed è
  configurabile senza rilascio. Rischio residuo accettato: una conversazione lunga può far uscire
  dalla rete locale più dati di quanti l'utente ricordi di aver inviato; mitigato dal cap, dalla
  traccia dei tool sempre visibile (ADR-0023 p.11) e dal pulsante di azzeramento.
- **Rettifica (2026-10-14, spec di dettaglio Blocco C** —
  `docs/superpowers/specs/2026-10-14-f10-f14-detail-spec.md` **§3, §5)**:
  1. **Rettifica additiva al p.1 — colonna `chat_messages.truncated`** (`BOOLEAN NOT NULL DEFAULT
     0`, decisione D8 approvata dall'utente). `POST /ai/query` restituisce già `truncated` (cap
     iterazioni, ADR-0023 p.7) e la UI mostra un avviso di risposta parziale: senza la colonna,
     riaprendo una conversazione l'avviso sparirebbe e la stessa risposta tornerebbe a sembrare
     completa — il troncamento silenzioso che ADR-0023 p.7 vieta. Revision `0006`. Vincoli
     aggiuntivi di schema: `CHECK (role IN ('user','assistant'))`, FK `ON DELETE CASCADE` come
     cintura (la cancellazione resta esplicita nel router: i DB di test in-memory non attivano
     `PRAGMA foreign_keys`), ordinamento sempre `(created_at, id)`.
  2. **Formato della history (p.3)**: `history: list[ChatTurn] | None`, `ChatTurn(role, content)`,
     solo testo — la traccia dei tool dei turni passati non si rimanda al modello. L'adapter Gemini
     la converte in Step `user_input`/`model_output` dell'Interactions API: `Turn`/`TurnParam` sono
     **deprecati** in `google-genai` 2.12.1. Con history vuota `input` resta la stringa della
     domanda, identico a F6. `previous_interaction_id` resta confinato al loop tool della singola
     domanda e **non** si usa fra domande diverse: è stato lato Google, non troncabile né
     cancellabile da "Azzera storico".
  3. **Semantica del cap (p.4)**: `ai_history_max_turns <= 0` → nessuna history, con ramo
     esplicito (`history[-2*n:]` con `n = 0` restituirebbe **tutta** la lista). Il cap si legge
     solo con history non vuota, alla domanda.
  4. **Ordine dei task (p.3) reso eseguibile**: il passo (2) diventa verde solo se il router
     carica e passa la history. Il router si divide quindi in **percorso di lettura** (accetta
     `session_id`, carica, passa la conversazione completa) nel passo (2) e **percorso di
     scrittura** (persistenza, endpoint sessioni) nel passo (3). Evidenza rosso→verde in quattro
     tempi nel ledger del blocco.
  5. **Persistenza solo su risposta riuscita**: domanda e risposta scritte nella stessa
     transazione, dopo il provider; su 400/502 nulla è persistito. Un `session_id` inesistente →
     **404 prima di chiamare il provider** (nessun egress). `DELETE /ai/sessions` senza body o con
     `confirm` diverso da `true` → 400, come `POST /backup/restore`.
  6. **Backup**: l'export `.xlsx` **non** include le chat (export in chiaro dei soli dati
     finanziari); il dump `.db` le contiene e il restore le riporta. Le tabelle chat compaiono anche
     nella replica Metabase, che è una copia integrale del DB. Entrambi i fatti vanno in
     `docs/SECURITY.md`.
- Nota proposta 2026-11-25 (ADR-0038/0040, Proposed): dopo `DELETE /ai/sessions/{id}` e
  `DELETE /ai/sessions` la replica si rigenera (chiude il debito 7: le chat cancellate non restano
  nella replica). `truncated` resta invariato nello schema; cambia solo il testo dell'avviso in UI.
- Nota proposta 2026-11-26 (`data-ops`, task T4c): **istante dei turni**. L'ordine di una
  conversazione è `(created_at, id)` (rettifica p.1) e `chat_sessions.updated_at` ordina l'elenco.
  Il router li ricavava da `datetime.utcnow()` a ogni richiesta: se l'orologio di sistema ha una
  risoluzione grossolana (caso di Windows) due turni consecutivi cadono nello stesso istante, e in
  uno precedente se l'orologio torna indietro. Il solo `id` come tie-break non basta per
  `updated_at`, e l'elenco delle sessioni usciva in ordine sbagliato (`test_ai_sessions.py`
  instabile; difetto già su `master`, provato con un orologio congelato). Regola: l'istante di un
  turno è `max(utcnow(), massimo created_at di tutti i messaggi + 1 µs)`, letto dal DB (di tutte le
  sessioni, non della sola sessione del turno: l'elenco ordina per `updated_at` fra sessioni
  diverse), quindi vale fra richieste, riavvii e orologi che tornano indietro; il messaggio
  dell'assistente prende
  `istante + 1 µs`. Nessuna modifica di schema; `ORDER BY (created_at, id)` invariato. La
  correzione sta nel router (`_next_turn_instant`), non nei test: nessuna `sleep`, nessun `>=`.
  Dal task T4b il blocco di persistenza di `POST /ai/query` (lettura del massimo, insert, commit)
  sta nella sezione di scrittura di ADR-0038 p.6, così l'istante è strettamente crescente anche con
  due richieste concorrenti sulla stessa sessione; la chiamata al provider resta fuori.

## ADR-0033 — Routing (Blocco A): nessuna route SPA condivide un path esatto con un endpoint API (supera ADR-0022)

- Status: Accepted — Fase: Blocco A (F8/F9) — Data: 2026-07-21
- Contesto: durante la pianificazione di dettaglio del Blocco A è stato verificato **in produzione**
  (container attivo) un difetto di routing:

  ```
  GET /backup      (Accept: text/html) -> 200 application/json   <- SPA rotta
  GET /transazioni (Accept: text/html) -> 200 text/html          <- ok
  ```

  Causa: l'endpoint API `GET /backup` e la pagina SPA `/backup` condividono il **path esatto**;
  Starlette fa match per ordine di registrazione e il router API precede il catch-all SPA, quindi
  un hard-refresh del browser su quella pagina mostra JSON grezzo invece dell'app. DEBT-04/ADR-0022
  avevano corretto il sintomo **solo nel dev server Vite** (bypass su header `Accept` nel proxy):
  la produzione è rimasta rotta da F5 in poi senza che nessuno lo notasse — il difetto è invisibile
  navigando via sidebar e appare solo al reload diretto. La pagina `/settings` prevista da ADR-0027
  sarebbe nata con lo stesso identico difetto.
- Decisione:
  1. **Regola permanente**: per ogni path servito dall'app, o è un endpoint API o è una route SPA —
     **mai entrambi**. Convenzione che la rende naturale: pagine in **italiano**
     (`/transazioni`, `/conti`, `/categorie-pending`, `/assistente-ai`, `/impostazioni`,
     `/backup-restore`), endpoint in **inglese**. Le due collisioni storiche (`/import`, `/backup`)
     erano parole identiche nelle due lingue.
  2. **Applicazione nel Blocco A**: la pagina settings nasce su `/impostazioni` (endpoint
     `/settings`, rettifica ADR-0027 M9.5); la pagina Backup si sposta su `/backup-restore`
     (label sidebar invariata, "Backup"). **Nessun redirect** da `/backup`: app single-user su rete
     locale, nessun bookmark condiviso da preservare (ADR-0009).
  3. **Enforcement meccanico, non disciplinare**: costante `SPA_ROUTES` (`frozenset`) in
     `backend/app/main.py` a livello di modulo, commento incrociato con `frontend/src/App.tsx`;
     blocco SPA estratto nella funzione `mount_spa(app, dist_dir)` così da essere testabile su
     app di prova. Due test di regressione: (a) invariante — intersezione tra `SPA_ROUTES` e i
     path esatti degli endpoint registrati **vuota**, più contenuto esatto della costante;
     (b) comportamento HTTP — `mount_spa` su directory temporanea, `GET /settings`→JSON,
     `GET /impostazioni`→html, `GET /backup`→JSON, `GET /backup-restore`→html.
  4. **ADR-0022 superato**: il bypass `Accept` nel proxy Vite viene rimosso — la collisione che
     aggirava non esiste più. Il proxy `/backup` torna semplice.
- Conseguenze: la classe di difetti "hard-refresh mostra JSON" è chiusa da un test, non da una
  convenzione. Ogni route SPA futura va aggiunta sia in `App.tsx` sia in `SPA_ROUTES` (il test
  fallisce se divergono in modo che crei collisione, e le asserzioni di contenuto intercettano la
  costante lasciata parziale). Costo accettato: l'URL `/backup` cessa di servire la pagina — chi
  lo avesse salvato deve aggiornare il bookmark, scelta dichiarata e a impatto nullo in single-user.
- **Rettifica (2026-07-22, CHECKPOINT UMANO 3)**: il punto 4 ("il proxy `/backup` torna semplice")
  era corretto per la collisione di **path esatto** che chiude, ma **incompleto** su un effetto
  collaterale del proxy Vite: il matching di `server.proxy` è per **prefisso di stringa**
  (`path.startsWith(chiave)`), quindi la chiave `'/backup'` come stringa semplice intercetta anche
  `/backup-restore` (che inizia per `/backup`) — una collisione diversa dalla prima, di prefisso e
  non di path esatto, scoperta solo verificando il dev server durante il checkpoint umano 3, non
  prevista dal test di regressione del punto 3 (che verifica il backend, non il proxy Vite).
  Fix (`frontend/vite.config.ts`, commit `0f965b9`): la chiave `'/backup'` torna a un oggetto con
  `bypass`, ma per un motivo **diverso** da quello di ADR-0022 — non disambigua per header `Accept`
  su un path condiviso, esclude per **identità esatta** `req.url === '/backup-restore'` da un
  prefisso che altrimenti la includerebbe. Non è un ritorno al difetto che questo ADR chiude: quello
  restava una collisione di path esatto lato backend/routing applicativo; questa è una
  particolarità del solo proxy di sviluppo Vite, non riproducibile in produzione (verificato: il
  container di produzione, testato al checkpoint umano 2, non usa il proxy Vite). Non rimuovere
  questo `bypass` pensando che la rettifica del punto 4 lo renda superfluo.

- **Rettifica (2026-12-24, ADR-0044 p.1 e p.11 — `finanza-obiettivi`)**: la rotta SPA `/finanza` non condivide il path
  con alcun endpoint; gli endpoint della sezione sono sotto `/finance/*` (regola 8 e test `SPA_ROUTES`).

## ADR-0034 — Restore porta il DB a head (specializza ADR-0018)

- Status: Accepted — Fase: F12 (Blocco B) — Data: 2026-07-25
- Contesto: verificato sul codice — `POST /backup/restore` (`backend/app/routers/backup.py`)
  sovrascrive il file DB dal backup ma **non fa mai girare Alembic**: due blocchi `try/except`
  indipendenti (restore filesystem-puro, poi refresh replica best-effort) con **nulla in mezzo**.
  Il difetto è già attivo **oggi**, non solo da F12: un restore da un backup pre-F9 riporta indietro
  anche la tabella `settings`, e il backend che si avvia sopra è quello con codice nuovo. F12 alza la
  posta: introduce `transactions_fts` + 3 trigger (ADR-0029), quindi un restore da un backup
  pre-FTS5 lascerebbe girare ricerche testuali su un indice che non esiste, con `fts_available()` a
  fare da unica rete.
- Decisione:
  1. **Ordine obbligato**: copia del backup → `alembic upgrade head` → rebuild indice FTS → refresh
     replica Metabase. Invertire copia e upgrade migrerebbe il DB pre-restore, che la copia
     sovrascriverebbe subito dopo: migration persa, nessun errore a segnalarlo.
  2. **La logica di schema vive in una funzione nuova, `upgrade_schema_to_head()`**
     (`backend/app/backup.py`), chiamata dal router — **non** dentro `restore_from_backup()`, che
     resta filesystem-puro e testato come tale in `test_backup_core.py` su un engine senza FTS.
  3. **Perché colpisce il file giusto**: `run_migrations_online()` (Alembic) costruisce un proprio
     engine via `engine_from_config(..., poolclass=pool.NullPool)` — non riusa `app.db.engine` (quello
     importato in `env.py:8` serve solo a esporre `Base`) — e `NullPool` non cachea connessioni:
     l'engine di Alembic nasce **dopo** che la copia ha già sovrascritto il file.
  4. **Clausola sullo schema più nuovo del backup**:

     > Se `alembic upgrade head` introduce tabelle non presenti nel backup — perché create da fasi
     > successive al backup stesso — quelle tabelle vengono create **vuote**. È il comportamento
     > corretto e atteso: il restore garantisce **coerenza di schema**, non completezza dei dati
     > delle tabelle nuove. Il body di `POST /backup/restore` dichiara quante migration sono state
     > applicate (`migrations_applied: N`) e, quando `N > 0`, aggiunge `schema_note`: "N
     > migration(s) applied: alcune tabelle potrebbero essere vuote se il backup precede tali fasi."

  5. **Quattro blocchi `try/except` distinti, quattro messaggi**: restore (esistente, rilancia
     `HTTPException` su `FileNotFoundError`), migration (nuovo), rebuild FTS (nuovo), refresh replica
     (esistente, best-effort). Un `except` condiviso darebbe lo stesso messaggio a guasti con rimedio
     diverso:

     | Cosa fallisce | Stato reale | Messaggio |
     |---|---|---|
     | `alembic upgrade head` | file già sovrascritto, schema incoerente | "Restore completato ma migration fallita: il DB potrebbe essere incoerente. Ripetere il restore da un backup valido." |
     | rebuild FTS, dopo migration OK | schema integro, manca solo l'indice | "Restore e migration OK, ma rebuild indice FTS fallito: la ricerca testuale non funzionerà. Riavviare il backend per un rebuild automatico." |
     | refresh replica | tutto integro | già best-effort, non blocca |

  6. **`threading.Lock` di modulo** che avvolge tutti e quattro i blocchi nella loro interezza, non i
     singoli step. Due restore paralleli sono già distruttivi oggi (`engine.dispose()` + `shutil.copy2`
     senza protezione): il lock chiude anche questo difetto pre-esistente, non solo quello nuovo.
- Conseguenze: chiude D5/D6 (spec Blocco B) alla radice e **retroattivamente** — vale anche per i
  backup pre-F9 già esistenti. Nuova superficie di guasto dichiarata (la migration può fallire
  durante un restore) invece di un guasto silenzioso preesistente; tre messaggi distinti al posto di
  uno generico rendono esplicito il prossimo passo per l'operatore. Il rebuild FTS gira **prima** del
  refresh replica, così Metabase non legge mai un DB con ricerca testuale disallineata. Debito
  accettato: la copertura di due restore paralleli resta un test difficile da automatizzare
  deterministicamente (stessa classe di limite di ADR-0028 p.5 sulla concorrenza) — il lock è
  corretto per costruzione, la suite verifica il path sequenziale e il failure path di ciascun
  blocco singolarmente.
- Nota proposta 2026-11-25 (ADR-0038/0039, Proposed): il lock del p.6 esce da `routers/backup.py` e
  diventa un lock di manutenzione condiviso da restore, azzeramento, cancellazione di un mese,
  merge ed eliminazione di conti. Un backup a `0007` restaurato riceve `account_aliases` vuota dalla
  migration (p.4).

- **Rettifica (2026-12-24, ADR-0044 p.13 — `finanza-obiettivi`)**: un restore da un backup precedente a `0009` porta il
  DB a head e lascia `savings_goals` vuota (nessun errore, nessun dato da ricostruire).

## ADR-0035 — Backup Drive con OAuth utente: refresh token, scope `drive.file`, cartella creata dall'app, Service Account dismessa (specializza ADR-0018 p.3; rettifica ADR-0008, ADR-0011, ADR-0027 p.6, ADR-0031)

- Status: Accepted — Fase: rimedio post-Blocco C (nessuna fase di roadmap) — Data: 2026-10-23
  (verifiche dal vivo del CP2 eseguite il 2026-10-23, esiti in coda a questo ADR)
- Piano: `docs/superpowers/plans/drive-oauth-plan.md`
- Contesto: il probe di F10 dal container (`/backup-restore` → "Test connessione") restituisce
  `quota_exceeded`, stage `write`, HTTP 403 `storageQuotaExceeded`. La cartella è condivisa con la
  Service Account come Editor e l'API è abilitata: la causa è strutturale. Una Service Account **non
  ha quota di storage propria** e in un My Drive personale non può essere proprietaria dei file che
  crea, quindi ogni upload viene rifiutato. Il backup locale e il restore funzionano: il restore
  legge **solo** da `/backups` locale (ADR-0018 p.5) e non usa alcuna credenziale Drive. L'account
  dell'utente è un `@gmail` personale, senza Google Workspace. Il problema era già previsto in
  `docs/SECURITY.md` («ADR separato, dopo il Blocco C»).
- Opzioni scartate:
  - **A — Shared Drive.** Una SA può scrivere in uno Shared Drive, perché lì i file appartengono al
    drive condiviso e non a chi li crea. Ma gli Shared Drive esistono solo in Google Workspace: non
    disponibili su un account `@gmail`.
  - **C — Domain-wide delegation.** La SA impersona un utente del dominio e scrive con la sua
    quota. Richiede un amministratore Workspace che autorizzi la delega sul dominio: su `@gmail` non
    c'è dominio né console di amministrazione.
  - **B2 — OAuth utente con scope `drive` completo.** Permetterebbe di usare la cartella creata a
    mano così com'è. Ma `drive` è uno scope **restricted** («View and manage all your Drive files»,
    soggetto a «restricted scope OAuth App Verification»): un refresh token sottratto aprirebbe in
    lettura, scrittura e cancellazione **tutto** il Drive dell'utente. Il guadagno (riusare una
    cartella già esistente) non giustifica quel raggio d'azione.
  - **Google Picker per concedere la cartella esistente a `drive.file`.** Richiede una UI di
    selezione nel browser e una chiave API lato client: contrasta con CLAUDE.md regola 7 (nessuna
    `GOOGLE_API_KEY`, nessun identificatore privato sulla superficie HTTP) e aggiunge un flusso
    interattivo per un'operazione una tantum.
  - **`drive.appdata`.** Cartella nascosta all'utente: il backup off-site non sarebbe più
    ispezionabile né scaricabile a mano da Drive, che è proprio il suo scopo di ridondanza.
  - **SA come fallback accanto a OAuth.** Su My Drive continuerebbe a fallire per quota: due
    percorsi di credenziali da testare e documentare per un ramo che non può funzionare.
- Decisione:
  1. **OAuth utente con refresh token, client di tipo "Desktop app".** Il backend carica un file
     JSON di tipo *authorized user* (id client, secret client, refresh token) con
     `google.oauth2.credentials.Credentials.from_authorized_user_file(path, DRIVE_SCOPES)`. Il file
     è generato una tantum **dall'utente** sul proprio host con uno script del repository
     (`scripts/gdrive_oauth_setup.py`: flusso loopback `127.0.0.1`, PKCE, `prompt=consent` per
     ottenere sempre un refresh token) e montato nel container in sola lettura, come la chiave SA
     oggi. Il backend **non riscrive mai** il file: l'access token vive solo in memoria e si
     rinnova a ogni costruzione del client.
  2. **Scope solo `drive.file`**, invariato rispetto a oggi. È non-sensitive e dà accesso per-file:
     l'app vede e modifica solo i file che ha creato (o che l'utente le ha aperto con un picker).
     Ne segue che **la cartella creata a mano dall'utente non è utilizzabile**: per l'app non
     esiste, e un upload con quella cartella come `parents` risponde 404.
  3. **La cartella di destinazione la crea l'app.** Lo script di setup, con le credenziali appena
     ottenute, crea una cartella nel My Drive e ne stampa l'id **solo nel terminale dell'utente**.
     L'utente la sposta dove preferisce (tipicamente dentro la cartella creata a mano, che diventa
     un semplice contenitore) e configura l'id in `GDRIVE_BACKUP_FOLDER_ID`. L'accesso `drive.file`
     è legato al file, non alla sua posizione: lo spostamento non lo revoca (verificato dal vivo al
     CP2 con un probe dopo lo spostamento). L'id resta blacklistato e non compare in documenti, log
     o risposte.
  4. **Publishing status "In production" obbligatorio.** In "Testing" il refresh token scade dopo
     7 giorni e il backup smetterebbe di funzionare in silenzio dopo una settimana. Con soli scope
     non-sensitive non serve la verifica dell'app per pubblicare; nessun logo caricato (il logo
     richiede la verifica del brand). L'avviso "app non verificata" è previsto solo per scope
     sensitive/restricted: con `drive.file` non è atteso (confermato al CP2: l'avviso non è comparso).
  5. **Una sola credenziale: la Service Account è dismessa.** Rimossi `service_account` da
     `drive.py`, `GOOGLE_SA_KEY_PATH` da `config.py`, `.env.example`, UI e documenti operativi.
     Nuova variabile `GOOGLE_OAUTH_TOKEN_PATH`, **default vuoto**: nessun path della cartella dei
     secret scritto nel codice, lo imposta l'utente in `.env`.
  6. **Restore invariato** (ADR-0018 p.5, ADR-0034): legge solo dal locale, nessuna credenziale.
     Il restore diretto da Drive resta fuori scope; il percorso manuale è documentato: scaricare la
     coppia `.db`/`.xlsx` da Drive nella cartella dei backup e ripristinarla dalla UI.
  7. **Backup esistenti.** Locali: intatti, nessuna azione. Su Drive: nessun backup creato dalla SA
     (tutte le scritture sono state rifiutate con 403), quindi niente da migrare. Eventuali file
     caricati a mano nella cartella restano invisibili all'app e la retention non li tocca. Dopo il
     primo probe `ok` con OAuth l'utente **revoca la chiave SA** nella console Google e toglie la
     condivisione della cartella alla SA.
  8. **Esiti diagnostici** (rettifica ADR-0031): stessa forma di `ProbeResult`, 12 esiti, i tre
     legati alla SA rinominati e ridefiniti:

     | Esito | Prima | Quando |
     |---|---|---|
     | `auth_missing` | `sa_missing` | `GOOGLE_OAUTH_TOKEN_PATH` vuoto o file assente |
     | `auth_invalid` | `sa_invalid` | JSON non parsabile o incompleto; `RefreshError` non ritentabile con `error` diverso da `invalid_grant` (es. `invalid_client`, client eliminato); 403 per scope insufficiente |
     | `auth_expired` | `sa_auth_failed` | `RefreshError` con `error = invalid_grant` (token revocato, sei mesi di inutilizzo, app rimasta in Testing) o HTTP 401. Rimedio: rigenerare il token con lo script |
     | `folder_not_found` | invariato, messaggio nuovo | 404 in `cleanup`/`write`: id errato **o cartella non creata dall'app** |
     | `quota_exceeded` | invariato, messaggio nuovo | ora significa Drive dell'utente pieno, o rate limit |

     `ok`, `folder_id_missing`, `permission_denied`, `api_disabled`, `timeout`, `network_error`,
     `unexpected` invariati. La classificazione resta sui campi strutturati (`resp.status`,
     `error_details[0].reason`, campo `error` della risposta del token endpoint), mai su `str(exc)`.
  9. **Blacklist** (rettifica ADR-0027 p.6 e CLAUDE.md regola 7): `google_sa_key_path` →
     `google_oauth_token_path`. `secrets_status` riporta `configured` sull'esistenza del file, mai
     il path; `redact()` sostituisce il nuovo valore come il vecchio.
  10. **Hook pre-commit** (rettifica ADR-0011): marcatori aggiunti `"refresh_token"` e
      `"client_secret"`, **con le virgolette** (forma di chiave JSON), così bloccano il file di
      token e il JSON del client scaricato dalla console ma non l'accesso ad attributo nel codice
      Python. Test e script non contengono quei letterali quotati.
  11. **Dipendenze e schema.** Nessuna nuova dipendenza nell'immagine (`google-auth` c'è già);
      `google-auth-oauthlib` solo in `scripts/requirements-oauth.txt`, installato dall'utente sul
      proprio host. Nessuna revision Alembic: `alembic heads` resta `0006`. Gate arm64 non
      necessario (immagine con le stesse dipendenze). `phase`/`version` invariati.
- Conseguenze: il backup off-site funziona su un account `@gmail` personale. Il raggio d'azione di
  una credenziale sottratta si **restringe** rispetto a una chiave SA condivisa su una cartella: il
  refresh token apre solo i file creati dall'app. Rischi residui dichiarati: (a) il refresh token
  può smettere di funzionare per revoca, sei mesi di inutilizzo o superamento del limite di 100
  token per client e account — l'esito è `auth_expired` con rimedio esplicito, il backup locale
  continua; (b) il secret di un client "Desktop app" non è confidenziale per definizione di Google:
  la protezione reale è la segretezza del file di token, coperto da `.gitignore` e dal
  nuovo marcatore dell'hook; (c) l'utente esegue una procedura una tantum (client OAuth,
  pubblicazione, script) documentata in `docs/SECURITY.md`. Contratto UI: cambia solo la stringa
  `outcome` dei tre esiti rinominati, che `/backup-restore` mostra senza logica per-esito.
- Fonti (consultate il 2026-10-23):
  - Scope Drive: `drive.file` è non-sensitive, «Create new Drive files, or modify existing files,
    that you open with an app»; `drive` è restricted —
    https://developers.google.com/workspace/drive/api/guides/api-specific-auth
  - Scelta dello scope e verifica: gli scope restricted «require restricted scope OAuth App
    Verification» — https://developers.google.com/workspace/drive/api/guides/about-auth
  - Refresh token: in Testing «issued a refresh token expiring in 7 days»; decade se «has not been
    used for six months», se revocato, oltre il limite di «100 refresh tokens per Google Account per
    OAuth 2.0 client ID» — https://developers.google.com/identity/protocols/oauth2
  - Publishing status e avviso app non verificata (solo scope sensitive/restricted) —
    https://support.google.com/cloud/answer/15549945 · https://support.google.com/cloud/answer/7454865
  - Client desktop: redirect loopback, OOB non più supportato, «Desktop apps are public clients and
    cannot keep secrets confidential», `prompt=consent` per un nuovo refresh token —
    https://developers.google.com/identity/protocols/oauth2/native-app
  - 404 `notFound` = nessun accesso in lettura al file —
    https://developers.google.com/workspace/drive/api/guides/handle-errors
  - Nota: nessuna pagina Google descrive esplicitamente il caso "upload in una cartella non creata
    dall'app con `drive.file`"; la conclusione discende dalla definizione dello scope ed è
    confermata da segnalazioni pubbliche. Il CP2 ha verificato dal vivo solo il caso positivo
    (cartella creata dall'app); il caso negativo (cartella creata a mano → 404) non è stato provato.
- **Esiti della verifica dal vivo (CP2, 2026-10-23, riportati dall'utente)**: probe `ok`;
  `POST /backup` con `drive_uploaded: true` e coppia `.db`/`.xlsx` presente nella cartella;
  rotazione della **retention** su Drive con `backup_retention` = 1 corretta (poi ripristinato; la
  rotazione del *token* non è stata provata dal vivo); dopo lo spostamento della
  cartella dentro un'altra il probe resta `ok` (conferma il p.3: `drive.file` è legato al file, non
  alla posizione). Avviso "app non verificata" alla schermata di consenso: **non comparso**
  (app risultata registrata), come atteso con soli scope non-sensitive (p.4): domanda chiusa.

## ADR-0036 — Logging applicativo: livello configurabile da `LOG_LEVEL`, pavimento WARNING sui logger di terze parti (applica la regola 7 / ADR-0027 p.6)

- Status: **Accepted** (2026-10-24, dopo la review finale whole-branch, Opus 5.5: 0 Critical) — Fase:
  `debt-sweep` (rientro del debito tecnico, nessuna fase di roadmap) — Data: 2026-10-24
- Piano: `docs/superpowers/plans/debt-sweep-plan.md` (T2)
- Contesto: verificato sul codice — in tutto `backend/` **non esiste** alcun `logging.basicConfig`
  né `dictConfig`. I logger `app.*` ereditano quindi il root, che senza configurazione sta a
  `WARNING`: in `docker logs` compaiono solo i warning (per esempio `Probe Drive fallito in
  <stage>`), mentre ogni `logger.info` dell'app **non verrebbe emesso affatto**. Premessa
  corretta in T2 (verificato con grep su `backend/app`): oggi **nell'app non esiste alcun
  `logger.info`** — nemmeno l'esito del rebuild FTS5 all'avvio (`main.py:_rebuild_fts_on_startup`),
  che non logga il successo. Il debito è quindi anche di contenuto, non solo di configurazione:
  T2 aggiunge un `logger.info` (solo il conteggio delle righe di `transactions` reindicizzate — il `COUNT(*)` di una tabella FTS5 external-content legge la content table —, nessun valore di
  config) al successo del rebuild, ed è l'INFO che la verifica e2e fa comparire in
  `docker logs pp-debt-backend`. Non è un bug introdotto dal Blocco C, ma ne limita la diagnosi in produzione (debito 4, deciso fuori da C il 2026-10-14).
  La soluzione ovvia — alzare il livello globale a `DEBUG` quando serve diagnosticare — è
  **vietata**: la review finale del Blocco C ha accertato che `googleapiclient.discovery` logga a
  `DEBUG` la riga `URL being requested` contenente la query `'<folder_id>' in parents`, cioè il
  valore di `GDRIVE_BACKUP_FOLDER_ID`, che la regola 7 tiene fuori da ogni superficie osservabile
  (ADR-0027 p.6, blacklist confermata da ADR-0035). Un livello DEBUG globale farebbe uscire un
  identificatore di risorsa privata dai log del container.
- Decisione:
  1. **Un modulo dedicato**, `backend/app/logging_config.py`, con una sola funzione
     `configure_logging(level=None)`, chiamata a livello di modulo da `backend/app/main.py` subito
     dopo gli import. Non dentro il `lifespan`: i log emessi durante l'import dei router andrebbero
     persi. `basicConfig` viene chiamata con **`force=True`**: senza, è un **no-op silenzioso** se
     il root ha già almeno un handler. Oggi uvicorn configura i **propri** logger
     (`disable_existing_loggers: False`, `propagate: False`) e non installa handler sul root,
     quindi la chiamata passerebbe comunque; ma basta un `--log-config`, una libreria importata
     prima o un runner di test che tocchi il root perché diventi muta senza alcun errore.
     `force=True` rende il risultato indipendente da chi è arrivato prima, e non produce doppi log
     sui logger `uvicorn.*`, che hanno handler propri e non propagano.
  2. **`LOG_LEVEL` è una variabile d'ambiente** (`log_level: str = "INFO"` in `app/config.py`),
     **non** una chiave della whitelist `/settings`. Sta con `db_path`, `replica_path`,
     `backup_dir`: configurazione di infrastruttura, non preferenza utente. La regola 6
     (`/settings` unico punto di configurazione **esposto all'utente**) non è toccata: nessuna
     pagina costruisce un pannello proprio, e il valore non compare nella UI.
  3. **Validazione con fallback**: un valore non riconosciuto (`"verbose"`, `""`, `"12"`) non
     solleva e non spegne il logging — si ricade su `INFO` e si emette un `warning` che nomina il
     valore rifiutato. Un typo in una variabile d'ambiente non deve rendere cieco il backend.
  4. **Pavimento duro a WARNING**, non superabile da `LOG_LEVEL` — `setLevel(max(level,
     WARNING))` — su **otto nomi**, tutti verificati dentro l'immagine importando le librerie e
     leggendo `logging.root.manager.loggerDict` (non dedotti dai nomi dei pacchetti). Si usano i
     nomi **padre**: i figli ereditano per gerarchia solo se non hanno un livello proprio, e il
     test controlla i figli reali. In due famiglie:
     - **catena Drive**: `google` (nome padre, non `google.auth`: nel dict compaiono anche
       `google.oauth2._client`, lo scambio di token, e `google.api_core`; copre `google.auth*`,
       `google.oauth2*`, `google.api_core*`), `googleapiclient` (copre `.discovery`, che a DEBUG
       logga la riga `URL being requested` con il folder id, e `.http`, `.model`, `._helpers`),
       `google_auth_httplib2`, `urllib3`, più `httplib2`. **`httplib2` non usa `logging` affatto**
       (verificato: nessun `getLogger`/`logging.` nei suoi sorgenti nell'immagine, e il nome non
       compare nel dict dopo l'import): resta in lista per completezza, come pavimento
       **difensivo e non attivo**, ed è l'unico nome atteso **assente** da `loggerDict`.
     - **catena AI**: `google_genai` (con l'underscore: è così che si registra, `google.genai` non
       esiste nel dict), `httpx`, `httpcore`. `httpx` logga **a `INFO`** una riga per ogni richiesta
       HTTP, quindi per ogni chiamata a Gemini: senza pavimento il default `INFO` deciso al p.2
       aprirebbe una superficie nuova proprio mentre ne chiude un'altra, e `AI_API_KEY` è la terza
       voce della blacklist.

     L'elenco è una **lista chiusa nel codice**, non una convenzione: una libreria nuova che
     logghi segreti va aggiunta qui, con il suo test. Un test di esistenza protegge dal rinominare
     silenzioso di una libreria: ogni nome del pavimento, eccetto `httplib2`, **deve** comparire in
     `loggerDict` dopo l'import.
  5. **Fixture di isolamento nella suite**: `configure_logging` ha effetto globale sul processo;
     una fixture in `conftest.py` salva e ripristina livelli e handler toccati, altrimenti
     l'ordine dei test diventa significativo.
  6. **I test del pavimento asseriscono sui livelli, non sui record**: `getEffectiveLevel()` e
     `isEnabledFor(DEBUG)` sugli otto nomi. Conseguenza diretta del `force=True` del p.1, che
     rimuove e chiude gli handler del root — compreso quello che `caplog` installa prima del test:
     un'asserzione "nessun record" sarebbe verde per il motivo sbagliato. Dove serve osservare
     davvero l'emissione (i due test con valore sentinella, uno per famiglia), l'handler di
     cattura si installa **dopo** `configure_logging()`. Un **controllo negativo** su un logger
     fuori dal pavimento dimostra che la batteria sa fallire.
- Conseguenze: la diagnosi in produzione torna possibile (`LOG_LEVEL=DEBUG` sul solo backend) senza
  aprire la strada alla fuga del folder id; il costo è che il DEBUG delle librerie Google non è
  ottenibile **per nessuna via dall'applicazione** — chi dovesse davvero leggerlo deve farlo fuori
  dal container e fuori dal repository, consapevolmente. Nuova superficie da mantenere: l'elenco
  dei logger del pavimento, protetto da un test parametrizzato che fallisce se un livello scende.
  **Limite noto** (review T2): il pavimento è fatto di soli livelli e si applica all'avvio. Una
  variabile d'ambiente dell'operatore, `GOOGLE_SDK_PYTHON_LOGGING_SCOPE`, fa sì che
  `google.api_core.client_logging.setup_logging` imposti DEBUG, un handler proprio e
  `propagate=False` sui logger Google: in quel caso il pavimento non ha effetto. È una scelta
  esplicita dell'operatore (non un percorso dell'app) e `drive.py` usa `googleapiclient`, quindi il
  rischio è basso; non va impostata sul container.
  Il footgun già documentato resta valido e va riletto insieme a questo ADR: `_alembic_config()` in
  `backend/app/backup.py` **non** passa `alembic.ini` a `Config`, altrimenti
  `fileConfig(disable_existing_loggers=True)` spegnerebbe proprio questa configurazione a ogni
  restore.

## ADR-0037 — `chat_sessions.id` con `AUTOINCREMENT`: nessun riuso di id, copertura del restore e limite dichiarato (specializza ADR-0032, si appoggia ad ADR-0034)

- Status: **Accepted** (2026-10-24, dopo la review finale whole-branch, Opus 5.5: 0 Critical) — Fase:
  `debt-sweep` (rientro del debito tecnico, nessuna fase di roadmap) — Data: 2026-10-24
- Piano: `docs/superpowers/plans/debt-sweep-plan.md` (T5)
- Contesto: `chat_sessions.id` è un `INTEGER PRIMARY KEY` senza `AUTOINCREMENT` (revision `0006`),
  quindi SQLite riusa il rowid più alto appena liberato. Scenario reale su single-user, trovato
  dalla review finale del Blocco C (M5, parcheggiato): il tab A ha in URL `?sessione=7`; dal tab B
  l'utente cancella la sessione 7 e ne apre una nuova, che riprende l'id 7; un follow-up inviato
  dal tab A **si accoda alla chat del tab B** invece di ricevere il 404 che la UI sa già gestire.
  Rischio basso, conseguenza silenziosa: due conversazioni distinte si fondono senza errore.
- Decisione:
  1. **Revision `0007`**: `chat_sessions` ricreata con `sqlite_autoincrement=True`
     (`AUTOINCREMENT` sulla chiave primaria), che obbliga SQLite a tenere il massimo storico in
     `sqlite_sequence` e a non riusare mai un id. `__table_args__` corrispondente su
     `ChatSession` in `app/models.py`, così la metadata resta la verità anche per
     `create_all()`.
  2. **Deroga esplicita e circoscritta alla regola "nessun `batch_alter_table`"** nata con 0005 e
     ribadita in 0006. La regola nasce per proteggere `transactions`: un ALTER via batch su quella
     tabella la ricrea e **droppa i 3 trigger FTS** di 0005. Qui la batch
     (`recreate="always"`, `table_kwargs={"sqlite_autoincrement": True}`) tocca **solo**
     `chat_sessions`, che non ha trigger né indici propri e non è sorgente di alcun indice FTS.
     La deroga vale per questa revision e questa tabella; non si estende.
  3. **Le foreign key si governano in `env.py`, non nella migration e non per fortuna.**
     `chat_messages.session_id` ha `ON DELETE CASCADE`. Con `PRAGMA foreign_keys=ON`, il
     `DROP TABLE chat_sessions` interno alla batch esegue un DELETE implicito sulla tabella
     padre, quindi **attiva la cascata e porta via tutti i messaggi**. Oggi non accade perché
     nessun chiamante accende le FK: il listener `PRAGMA foreign_keys=ON` di `app/db.py:19` è
     registrato **sull'istanza** `engine` (riga 12) e non sulla classe `Engine` — verificato,
     nessun `event.listens_for(Engine, ...)` esiste nel progetto — mentre Alembic costruisce il
     proprio engine in `env.py:run_migrations_online()` (`engine_from_config`, `NullPool`) e
     `conftest.py` un `create_engine` nudo. È una fortuna, non una garanzia, e vale finché
     nessuno cambia il chiamante.

     Decisione: **`backend/alembic/env.py`**, solo per SQLite e **prima** di
     `context.begin_transaction()`, (a) legge lo stato corrente di `PRAGMA foreign_keys`, (b) lo
     porta a `OFF` — fuori transazione, dove il PRAGMA ha effetto — e **rilegge il valore**: se
     non è `0` fallisce con un errore esplicito, perché `PRAGMA foreign_keys` è un **no-op
     silenzioso dentro una transazione aperta** (una connessione esterna già in transazione
     lascerebbe le FK accese senza alcun segnale, e la cascata di `0007` cancellerebbe i
     messaggi) — (c) dopo `run_migrations()`
     esegue `PRAGMA foreign_key_check` (**solo se in quel run sono state applicate migration**: vedi
     "Rettifica al p.3" in Conseguenze) e **fallisce** se torna una riga, (d) **ripristina lo
     stato letto in (a)**, senza forzare `ON`: un chiamante che le aveva spente le ritrova
     spente. `env.py` accetta inoltre una connessione esterna
     (`config.attributes.get("connection")`), con il ramo esistente invariato quando manca, così
     i test possono passare una connessione con le FK già accese.

     **Scartato `op.get_context().autocommit_block()` dentro la migration**: spezzerebbe la
     transazione di `0007` a metà, e una ricreazione di tabella interrotta lascerebbe il DB con
     `_alembic_tmp_chat_sessions` e senza `chat_sessions`. L'atomicità della singola migration
     vale più della comodità di risolvere il problema dove si manifesta. **Precisazione
     verificata**: il DDL di `0007` **non** è transazionale (`SQLiteImpl.transactional_ddl =
     False`; con pysqlite in modalità legacy un DDL prima del primo DML gira in autocommit,
     uno dopo rotola indietro con la transazione): l'atomicità vale dal primo DML in poi, e il
     `CREATE TABLE _alembic_tmp_chat_sessions` iniziale resta committato anche se la migration
     fallisce (quando `0007` è il primo step del run; da un restore `0002 → head` l'`UPDATE` di
     `alembic_version` degli step precedenti ha già aperto la transazione, e tutto è atomico). Per questo `upgrade()` e `downgrade()` aprono con una guardia: una tabella
     temporanea residua **vuota** si elimina, una con **righe** blocca con errore esplicito e
     nessun DROP (potrebbero essere le uniche copie delle sessioni). Il prezzo è che `env.py`
     — finora un file di sola infrastruttura — acquista una responsabilità semantica, applicata a
     **tutte** le migration e non solo a `0007`: in cambio nessuna migration futura dovrà più
     ricordarsene.

     Coperto da test, non dato per buono: le righe di `chat_messages` sopravvivono,
     `PRAGMA foreign_key_list(chat_messages)` punta ancora a `chat_sessions`,
     `PRAGMA foreign_key_check` è vuoto, `PRAGMA integrity_check` dà `ok`, la migration regge su
     una connessione con FK **accese**, una connessione già in transazione (dove il PRAGMA è
     no-op) produce l'errore esplicito invece di una cascata silenziosa, e lo stato di `PRAGMA foreign_keys` del chiamante è
     identico prima e dopo l'upgrade in entrambi i versi.
  4. **Copertura del restore**: nessun passo nuovo. ADR-0034 impone già
     copia → `alembic upgrade head` → rebuild FTS → refresh replica, quindi un backup a `0006`
     restaurato riceve `0007` sul file appena sovrascritto; copiando le righe nella tabella nuova,
     SQLite semina `sqlite_sequence` a `MAX(id)` da sé. Un backup preso a `0007` porta
     `sqlite_sequence` **dentro il file** (è una tabella interna come le altre), quindi conserva
     il massimo storico per intero.
  5. **Limite dichiarato e accettato**, in due forme della stessa causa: `sqlite_sequence` nasce
     quando la tabella nuova viene popolata, quindi può partire solo da `MAX(id)` **presente** nel
     file, e un id cancellato prima non lascia traccia (le cascate hanno già rimosso i messaggi
     delle sessioni cancellate). Ne segue che:
     - **sul DB vivo, all'upgrade a `0007`**: se la sessione con l'id più alto era stata cancellata
       **prima** della migration, quell'id viene assegnato **una volta sola** alla prima sessione
       creata dopo; da lì in avanti nessun id si riusa più. Una finestra singola, non una
       condizione permanente;
     - **al restore di un backup a `0006`**: stessa cosa sul file restaurato.

     Accettato in entrambi i casi: la finestra è di un id, su single-user, e il restore è **già**
     un rollback dichiarato della cronologia chat (si torna allo stato del backup, id compresi).
     Un test dedicato fissa il comportamento invece di lasciarlo scoprire in produzione.
     L'alternativa scartata — un contatore persistente in `settings` usato dal router come
     pavimento — sposterebbe in logica applicativa una garanzia che SQLite dà da solo, per coprire
     una finestra di un id.
- Conseguenze: chiude il debito 8. Il costo è una tabella ricreata in migration (operazione a
  rischio contenuto ma non nullo su SQLite) e una deroga da tenere stretta: ogni futura batch va
  giustificata allo stesso modo, e `test_fts_triggers.py` resta il canary che nessuno inverte.
  Dopo il merge il DB vivo passa a `0007` all'avvio del container, con backup preventivo e su ok
  esplicito dell'utente (sequenza nel §9 del piano). **Il rollback non passa da
  `POST /backup/restore`**: ADR-0034 impone `alembic upgrade head` dopo la copia, quindi un restore
  ri-applicherebbe `0007` sul file appena riportato a `0006`. Si torna indietro a container fermo,
  ripristinando il file con la sqlite backup API e riavviando l'immagine pre-merge. Il frontend non
  cambia: un id inesistente produce già un 404 gestito, e ora quel 404 è l'esito **certo** invece
  che probabile. **Rettifica al p.3 (review finale, I-1; chiude il debito 16)**: nella prima
  stesura il `PRAGMA foreign_key_check` di `env.py` guardava **tutto** il DB a **ogni**
  esecuzione, anche senza migration da applicare: un riferimento pendente **preesistente** (non
  creato da una migration) avrebbe terminato il `CMD` del container (`alembic upgrade head &&
  uvicorn`, con `restart: unless-stopped` va in loop). Ora il check gira **solo se in quel run
  sono state applicate migration**, cioè la revision del DB letta (via `get_current_heads()`, che
  rilegge `alembic_version` a ogni chiamata, senza cache) prima di `run_migrations()` è diversa da
  quella letta dopo. Nessuna migration in sospeso = nessun check = nessun loop all'avvio. Il
  messaggio d'errore, quando il check gira e trova righe, indica **tabella, tabella padre e numero
  di righe pendenti**, mai rowid né valori. Conseguenze da conoscere: (i) il check resta globale
  quando gira, quindi un orfano preesistente fa fallire il run che applica migration (per
  esempio il restore di un backup a `0006`, o il passaggio del DB vivo a `0007`: per questo il §9
  del piano ha il controllo preventivo); (ii) il fallimento non annulla le migration, già
  committate: al **riavvio del container** il run non ha nulla da applicare, quindi non ripete il
  check e il container riparte (un solo avvio fallito, il segnale resta nel log di quel run e
  `/health` verde non lo esclude: il §9 verifica `foreign_key_check`, `RestartCount` e i log); un
  **nuovo restore** dello stesso backup a `0006` ricopia il file e fallisce ogni volta; (iii)
  `alembic current` non fa più il check, `alembic stamp` e `downgrade` lo fanno scattare perché
  cambiano la revision.

## ADR-0038 — Operazioni distruttive sui dati dall'app: azzeramento (R1) e cancellazione di un mese (R2), backup locale preventivo, sezione di scrittura serializzata, regola 7 estesa ai path interni (specializza ADR-0018, ADR-0019 p.6, ADR-0034 p.6, ADR-0028 p.5; rettifica ADR-0004, ADR-0027 p.6, ADR-0032)

- Status: Accepted (2026-11-28, dopo la review finale whole-branch) — Fase: `data-ops` (Blocco 1
  del piano del 2026-11-25, nessuna fase di roadmap) — Data: 2026-11-25
- Piano: `docs/superpowers/plans/data-ops-plan.md`
- Contesto: l'utente carica i dati mese per mese e oggi non ha strumenti per ripartire da zero né
  per togliere un mese caricato male. Il reset del 2026-10-23 è stato fatto a mano (DB rimosso,
  container ricostruito): perde impostazioni e chat e azzera `sqlite_sequence`, cioè proprio il
  riuso di id che ADR-0037 vieta. Il restore (ADR-0018/0034) riporta l'intero DB a un momento
  passato, non toglie un mese. Due debiti aperti toccano la stessa superficie: il **7** (la replica
  non viene rigenerata dopo `DELETE /ai/sessions` e `DELETE /ai/sessions/{id}`, quindi le chat
  cancellate restano leggibili in Metabase fino al prossimo import) e il **15** (`POST /backup`
  restituisce `db_path` e `xlsx_path`, path interni del container). Verificato sul codice anche che
  `GET /health` restituisce `db_path` (`main.py:107`) e che il 404 di `POST /backup/restore` usa come
  `detail` il testo dell'eccezione, che contiene il path completo del file cercato
  (`backup.py:130`, `routers/backup.py:246`).
- Decisione:
  1. **Endpoint** sotto il prefisso nuovo `/data` (inglese, ADR-0033; nessuna route SPA inizia per
     `/data`, verificato da test): `POST /data/reset` con body `{confirm, confirm_text}`;
     `GET /data/months/{ym}` (anteprima, sola lettura); `DELETE /data/months/{ym}` con body
     `{confirm, expected_count}`. `ym` nel formato `YYYY-MM`, altrimenti 422.
  2. **Perimetro di R1 (azzeramento)**: cancella `transactions`, `import_batches`, `category_map`,
     `category_pending`, `categories`, con i figli prima dei padri. **Conserva** `accounts` (nome e
     `display_name`), `account_aliases` (ADR-0039), `settings`, `chat_sessions`/`chat_messages`.
     Mai toccati: DDL, `alembic_version`, `sqlite_sequence`. Gli id di `transactions` ripartono da 1
     (tabella senza `AUTOINCREMENT`): effetto cosmetico, dichiarato.
  3. **Perimetro di R2 (mese)**: tutte le transazioni del mese di calendario, uscite ed entrate, di
     ogni origine (`my_finance`, `master_sheet`, `manual`), con lo **stesso filtro** di
     `GET /transactions?year_month=` (`strftime('%Y-%m', date)`): ciò che l'utente vede filtrando è
     ciò che si cancella. `import_batches`, categorie e conti restano (il `row_count` di un batch
     resta come audit storico). L'anteprima restituisce i conteggi per tipo, per origine e il
     totale; il `DELETE` procede solo se `expected_count` è uguale al totale corrente, altrimenti
     **409** con i conteggi aggiornati e nessuna riga cancellata.
  4. **Conferme**: senza `confirm: true` → 400, come `POST /backup/restore` (ADR-0018 p.5). R1 chiede
     anche `confirm_text` uguale a `AZZERA` (confronto esatto), altrimenti 400. In UI R1 è un dialog
     in cui si digita `AZZERA`, e il pulsante si abilita solo sul testo esatto; R2 è a due click
     (anteprima con i conteggi, poi conferma). Specializza ADR-0019 p.6.
  5. **Backup locale preventivo**: prima di ogni operazione di questo ADR, e di merge ed
     eliminazione conti (ADR-0039), il backend chiama `create_backup()`: dump `.db` più export
     `.xlsx` in `/backups`, **senza** Drive, **senza** retention, senza aggiornare
     `GET /backup/last`. Se il backup fallisce: 500 con messaggio fisso e **nessuna modifica**. Il
     backup compare nella lista di `/backup-restore` ed è la via di annullamento, con le regole di
     ADR-0034 (il restore riporta indietro anche tutto ciò che è cambiato dopo). Le coppie
     preventive ruotano con la retention normale al backup manuale successivo.
  6. **Sezione di scrittura** (rettifica del testo del 2026-11-25, che lasciava fuori import e
     `POST /transactions`; specializza ADR-0034 p.6 e la rettifica del 2026-07-25 di ADR-0028 p.5).
     Difetto che la motiva (review congiunta T3+T4, M1): il merge girava sotto lock, l'import no.
     L'import leggeva nome del conto e famiglia di hash, il merge si completava, l'import
     scriveva: nascevano un conto e un alias con lo stesso nome (viola ADR-0039 p.2) e il dedup
     decideva su dati scaduti. SQLite serializza le scritture, non le letture che le precedono.
     Il `threading.Lock` di ADR-0034 p.6 esce da `routers/backup.py` e diventa **l'unico punto
     d'ingresso** in `app/maintenance.py`, in due forme; nessun router usa più il lock
     direttamente (verificato da test):
     - `maintenance.writer(session)`, per ogni scrittura con una lettura che decide. Ordine fisso:
       (1) lock con timeout `WRITER_LOCK_TIMEOUT_S = 30` (più di qualunque operazione reale,
       backup preventivo compreso); scaduto → **503** `"Operazione in corso: riprova fra qualche
       istante."`; (2) `PRAGMA busy_timeout` = `WRITER_BUSY_TIMEOUT_MS = 5000` (il default di
       pysqlite, reso esplicito) e `BEGIN IMMEDIATE` sulla connessione della sessione: solo qui,
       per la durata della sezione, mai un listener di engine; `database is locked` → lo stesso
       503; (3) letture di decisione; (4) scrittura e commit; (5) replica rigenerata best-effort;
       (6) rilascio. In ogni uscita, eccezioni comprese, una transazione rimasta aperta si annulla
       e il lock si rilascia. Dopo un `rollback()` dentro la sezione si richiama
       `maintenance.begin_write(session)`, altrimenti il tentativo successivo girerebbe fuori
       dalla serializzazione. Il backup preventivo sta dentro, dopo `BEGIN IMMEDIATE`: in WAL il
       dump legge lo stato precedente;
     - `maintenance.exclusive()`, per il restore: stesso lock, stesso timeout e stesso 503, ma
       **senza** transazione sul DB che sta per essere sostituito (`engine.dispose()` + copia).
     Ordine di acquisizione: lock Python, poi lock di scrittura SQLite, mai il contrario. Il lock
     non è rientrante: nessun helper lo prende (`pre_operation_backup`,
     `refresh_replica_best_effort`, `resolve_account_name`, `account_name_family` lavorano sulla
     sessione ricevuta) e le sezioni non si annidano. Il parsing del file avviene **prima** della
     sezione. Chi arriva secondo aspetta; scaduto il timeout riceve il 503 a messaggio fisso e
     riprova: nessun recupero da UI, perché a 503 non è stato scritto nulla. Nessun deadlock: un
     solo lock Python, sempre per primo.
     **Più processi**: `BEGIN IMMEDIATE` serializza le sezioni di DB anche fra processi, il lock
     Python no. Limite dichiarato: il backend gira in **un solo processo** (`CMD` senza
     `--workers`); il restore, che sostituisce il file, non è protetto fra processi. Un test di
     regressione sul `Dockerfile` fallisce se compare `--workers` (R-24).
     **Tutti gli endpoint non-GET**: o dentro la sezione o fuori, con il motivo. Un test di
     regressione sulle route registrate fallisce per una route non classificata.

     | Endpoint | Sezione | Motivo |
     |---|---|---|
     | `POST /import/my-finance`, `POST /import/historical/commit` | dentro, `writer` | famiglia di hash, hash esistenti e insert nella stessa sezione |
     | `POST /import/historical/dry-run` | fuori | DB temporaneo in memoria, nessun accesso al DB reale (**rettifica** ADR-0043 p.8: ora legge il DB vivo in sola lettura, solo SELECT, senza scrivere; la collocazione «fuori» resta valida perché non scrive) |
     | `POST /transactions` | dentro, `writer` | risoluzione alias, twin check, `#n` e insert |
     | `POST /categories/pending/{id}/resolve` | dentro, `writer` | legge pending e mappa, scrive categoria, mappa e backfill: un import concorrente lascerebbe righe senza categoria con la mappa già creata |
     | `POST /accounts/{id}/merge`, `DELETE /accounts/{id}` | dentro, `writer` | ADR-0039 |
     | `POST /data/reset`, `DELETE /data/months/{ym}` | dentro, `writer` | T5, T6: `expected_count` e cancellazione nella stessa sezione |
     | `POST /backup/restore` | dentro, `exclusive` | sostituisce il file del DB |
     | `POST /ai/query` | dentro, `writer`, **solo il blocco di persistenza** | lettura del massimo `created_at` e insert (ADR-0032, nota 2026-11-26); la chiamata al provider **mai** sotto lock |
     | `PUT /transactions/{id}` | fuori | scrive solo `comment`, `tag`, `category_id` di una riga, nessun invariante; nella finestra con un'operazione dentro la sezione dà un errore (riga sparita, categoria cancellata, `database is locked`), mai uno stato incoerente: R-25 |
     | `DELETE /transactions/{id}` | fuori | cancella una riga per id, idempotente; nessun invariante |
     | `PATCH /accounts/{id}` | fuori | scrive solo `display_name`, fuori da ogni invariante (ADR-0039 p.9); se il merge cancella il conto nel frattempo dà un 500 invece di un 404: R-25 |
     | `PUT /settings` | fuori | upsert di una chiave, tabella che nessuna sezione tocca |
     | `DELETE /ai/sessions/{id}`, `DELETE /ai/sessions` | fuori | solo tabelle chat, idempotenti; la finestra con la persistenza di `POST /ai/query` è quella già gestita dalla rilettura in `ai.py`, con errore al peggio: R-25 |
     | `POST /backup` | fuori | non scrive il DB: lo legge con la backup API (snapshot coerente in WAL) e scrive file |
     | `POST /backup/gdrive-test` | fuori | nessun accesso al DB |

     Un'attesa o un 503 sono il prezzo dichiarato: una risposta dell'AI già calcolata non si
     salva se il lock resta occupato oltre il timeout (l'utente riprova).
  7. **Atomicità e indice testuale**: ogni operazione è **una** transazione DB, tutto o niente. I
     `DELETE` e gli `UPDATE` su `transactions` fanno scattare i tre trigger FTS di `0005`: l'indice
     resta allineato senza rebuild e `test_fts_triggers.py` non cambia. Dopo il commit la replica
     si rigenera best-effort (ADR-0004); un fallimento finisce solo nel log.
  8. **Risposte**: solo conteggi e `backup_timestamp` (lo stesso identificativo che restituisce
     `GET /backup`). Mai path, nomi di file con directory o testo di eccezioni. Unica eccezione:
     il merge dei conti restituisce anche `target_id` e `alias_added`, il nome della sorgente
     diventato alias (ADR-0039 p.6).
  9. **Regola 7 estesa ai path interni (decisione esplicita, chiude il debito 15)**: la regola 7
     (ADR-0027 p.6, CLAUDE.md) vieta che valori di secret e identificatori di risorse private
     attraversino un endpoint. Da questo ADR copre anche i **path del filesystem** del container e
     dell'host (DB, backup, replica, secrets), nel body di successo come nel `detail` di errore.
     Applicazioni in questo blocco: `POST /backup` perde `db_path`/`xlsx_path` e guadagna
     `timestamp`; `GET /health` restituisce solo `status` e `phase`; il 404 del restore ha un
     messaggio fisso e il path resta nel log. I log restano nel perimetro di ADR-0036. Eccezioni
     dichiarate ai test preesistenti: `test_backup_router.py` righe 70-71, 87, 97, 287, 303, 325
     (da `db_path` a `timestamp`), `test_backup_last.py:150` (idem) e righe 190, 218 (il finto
     `BackupResult` riceve anche `timestamp`), `test_settings_router.py:301` (da presenza ad
     assenza di `db_path`). `local_deleted` e `drive_deleted` restano: contengono solo nomi di
     file senza directory.
  10. **Debito 7**: `DELETE /ai/sessions/{id}` e `DELETE /ai/sessions` rigenerano la replica dopo il
      commit, best-effort come dopo import e restore.
  11. **UI**: sezione "Zona pericolosa" nella pagina `/backup-restore`, nessuna route SPA nuova. I
      dialog distruttivi funzionano a 375px: l'errore entra nella vista ed è annunciato
      (`role="alert"`), lo stesso fix del debito 12 su `TransactionForm`.
- Conseguenze: nessuna modifica di schema in questo ADR. Le operazioni distruttive hanno tutte la
  stessa forma (conferma esplicita, backup preventivo, lock, una transazione, replica rigenerata,
  risposta senza path) e la regola 7 acquista un perimetro più largo, verificato da test. Costi
  accettati: ogni operazione scrive una coppia di backup in più (spazio, poi ruotata dalla
  retention); un `DELETE` massivo fa girare i trigger FTS riga per riga, trascurabile sulle
  centinaia di righe del dataset; ogni scrittura nella sezione del p.6 può attendere fino a 30 s
  e poi rispondere 503 (nessuna scrittura avvenuta); import e `POST /transactions` non sono più
  concorrenti con le operazioni distruttive (sono serializzati con loro); un client che leggeva `db_path` da `POST /backup` o da `/health`
  deve passare a `timestamp` (il frontend non li usa: `Backup.tsx` non tipizza quei campi).

- **Rettifica (2026-12-24, ADR-0044 p.13 — `finanza-obiettivi`)**: l'azzeramento (R1) conserva anche `savings_goals`
  (obiettivi di risparmio), insieme a conti, alias, impostazioni e chat. Il test `test_data_reset.py` è esteso di
  conseguenza (eccezione dichiarata nel registro del piano).

## ADR-0039 — Conti: tabella alias, merge ed eliminazione del conto vuoto, dedup per famiglia di hash (specializza ADR-0005, ADR-0006, ADR-0012, ADR-0028; rettifica ADR-0019 p.3)

- Status: Accepted (2026-11-28, dopo la review finale whole-branch) — Fase: `data-ops` (Blocco 1) — Data: 2026-11-25
- Piano: `docs/superpowers/plans/data-ops-plan.md`
- Contesto: ADR-0006 importa i conti as-is e li promette "rinominabili/accorpabili in dashboard";
  oggi esiste solo la rinomina di `display_name`. Sul DB vivo (query di sola lettura autorizzata
  dall'utente) ci sono tre conti: `<conto>` (<conteggio> transazioni, storico, nome fissato da
  ADR-0012), `<conto>` (<conteggio>, My Finance) e `<conto>` (<conteggio>, My Finance). I primi due sono lo stesso
  conto reale con due nomi raw diversi, e il `display_name` del primo coincide con il `name` del
  secondo. Il nome del conto entra nell'hash di dedup (ADR-0005/0013): riscrivere l'hash è vietato
  (regola 4), e senza memoria del nome vecchio il prossimo import ricreerebbe il conto unito.
- Decisione:
  1. **Tabella `account_aliases`**: `id`, `alias` (`String`, `UNIQUE`, `NOT NULL`), `account_id`
     (FK `accounts.id`, `NOT NULL`, `ON DELETE CASCADE` come cintura), `created_at`. Una revision
     Alembic dopo `0007`, numero e `down_revision` fissati al merge (`alembic heads` = una riga);
     `create_table` più i **quattro trigger** del p.2 (precedente: i trigger FTS di `0005`),
     **nessun `batch_alter_table`**, quindi la deroga di ADR-0037 p.2 non serve e nessuna guardia
     nuova. `downgrade` toglie i trigger, poi la tabella. Modello `AccountAlias` in
     `app/models.py`. **Trappola** (stessa di `0005`, vale per `accounts` e `account_aliases`):
     con `render_as_batch=True` un futuro `batch_alter_table` su una delle due tabelle la ricrea e
     **fa cadere i trigger senza ricrearli**; il canary del p.2 lo farebbe fallire.
  2. **Invariante**: un alias non coincide mai con un `accounts.name`. Confronto esatto e sensibile
     alle maiuscole, come l'unicità di `accounts.name`: `principale` e `Principale` sono due nomi
     diversi, che è proprio il caso reale. **Lo garantisce il DB, non la disciplina del codice**:
     quattro trigger in `0008`, `BEFORE INSERT` e `BEFORE UPDATE OF alias` su `account_aliases`,
     `BEFORE INSERT` e `BEFORE UPDATE OF name` su `accounts`; ciascuno ha `WHEN EXISTS` sulla
     tabella opposta con il confronto `=` di default (BINARY, nessun `COLLATE`) e fa
     `RAISE(ABORT, ...)` con un testo fisso che contiene `ADR-0039 p.2`. Motivo: la sezione di
     scrittura di ADR-0038 p.6 chiude la finestra fra processi concorrenti, i trigger chiudono ogni
     altra via (SQL a mano, restore di un file scritto altrove, un percorso dimenticato). Esito
     applicativo: l'`IntegrityError` con quel testo diventa **409 a messaggio fisso** nei due
     importer, in `POST /transactions` (con `reason: "account_alias_conflict"`; **non** entra nel
     ramo del duplicato `#n`) e nel merge, sempre con rollback e nessuna scrittura. Costo: due
     confronti per ogni insert di conto o di alias, tabelle di poche righe; nel merge la
     cancellazione della sorgente precede l'inserimento dell'alias (p.6). Un test canary, come
     `test_fts_triggers.py`, verifica che i trigger esistano dopo `upgrade` e non dopo `downgrade`.
  3. **Risoluzione raw → canonico**: una funzione unica in `app/ingestion/reconciliation.py`
     restituisce il nome del conto a cui l'alias punta, oppure il nome ricevuto se non è un alias.
     La chiamano entrambi gli importer e `POST /transactions` **prima** di
     `get_or_create_account`, e `transactions.account` riceve il canonico. Un import futuro con il
     nome vecchio non ricrea il conto.
  4. **L'hash non cambia formula né valore**: l'importer lo calcola sul nome raw del file, come
     oggi; `POST /transactions` calcola l'hash base sul canonico. Conseguenza dichiarata: dopo un
     merge `transactions.account` può differire dal nome contenuto nell'hash. Chi legge il DB
     direttamente trova il nome raw in `account_aliases`.
  5. **Dedup per famiglia di hash (decisione dell'utente, 2026-11-25)**: importer e twin check di
     `POST /transactions` cercano con `.in_()` gli hash calcolati, a parità degli altri campi, sul
     nome raw, sul canonico e su tutti gli alias del conto risolto. Senza alias la famiglia è il
     solo nome raw: comportamento identico a oggi. Motivo: senza la famiglia, una transazione
     manuale salvata sul canonico non verrebbe riconosciuta da un import che porta il nome alias, e
     l'invariante scritto in `transactions.py:177` ("l'importer deve poter continuare a trovarla con
     `.in_()`") si romperebbe. Effetto: dopo un merge i conti uniti contano come un conto solo anche
     per il dedup. Anche dentro il singolo file il confronto usa la famiglia: una riga importata
     aggiunge all'insieme degli hash già visti il solo hash del suo **nome raw**, e una riga
     successiva è duplicata se **un** hash della sua famiglia è nell'insieme. Due righe dello
     stesso file che differiscono solo per due nomi dello stesso conto unito contano quindi come
     una (stesso trade-off di ADR-0005; registro dei rinvii del piano `data-ops`, R-18). Gemella trovata più
     `allow_duplicate` → `#n` sull'hash base **della gemella trovata**; il corollario di ADR-0028
     p.4 resta: l'importer confronta sempre hash base, mai il suffisso.
  6. **Merge** `POST /accounts/{id}/merge` con body `{target_id, confirm}`: 400 senza `confirm` o con
     `target_id` uguale all'id; 404 se uno dei due conti manca. Dentro la sezione di scrittura di
     ADR-0038 p.6, con backup preventivo, in una sola transazione, **in quest'ordine**: (a)
     `UPDATE transactions SET account = <nome del target>` sulle righe della sorgente; (b) gli
     alias che puntavano alla sorgente passano al target (catena A→B→C: nessun alias resta
     orfano); (d) la sorgente si cancella; (c) il nome della sorgente diventa alias del target. La
     cancellazione (d) **precede** l'inserimento (c): con il trigger del p.2 l'ordine inverso
     fallirebbe, perché il nome della sorgente è ancora un `accounts.name`. Il `display_name` del
     target resta; quello della sorgente si perde, e il dialog lo dice prima della conferma. Le
     guardie difensive restano e rifiutano con 409 prima del backup; l'`IntegrityError` del
     trigger del p.2 dà lo stesso 409 a messaggio fisso. `hash_dedup` non si tocca: l'insieme degli hash è
     identico prima e dopo (test). I trigger FTS aggiornano l'indice, quindi la ricerca trova il
     nome nuovo. Replica rigenerata. Risposta: `{target_id, transactions_moved, aliases_moved,
     alias_added, backup_timestamp}`, dove `alias_added` è il **nome** della sorgente diventato
     alias (stringa): a merge riuscito l'alias si aggiunge sempre, quindi un bool o un conteggio
     sarebbero costanti. È un nome di conto, già visibile in `GET /accounts`, mai un path
     (ADR-0038 p.8-9); unica eccezione dichiarata a "solo conteggi" di ADR-0038 p.8. Il tipo lo
     fissa un test sul body intero con `==` (nessun endpoint usa `response_model`).
  7. **Unica scrittura di `transactions.account` dopo l'import**: rettifica ADR-0019 p.3, che limita
     le modifiche post-import a `comment`/`tag`/`category_id`. `PUT /transactions/{id}` resta
     identico; il merge è un'operazione separata, massiva, confermata e preceduta da backup.
  8. **Eliminazione** `DELETE /accounts/{id}` con body `{confirm}`: solo se nessuna transazione porta
     quel nome, altrimenti **409** con il numero di transazioni, e la UI propone il merge. Gli alias
     del conto si cancellano con lui nella stessa transazione (cancellazione esplicita nel router,
     `CASCADE` come cintura) e il dialog li elenca: un import successivo con uno di quei nomi creerà
     un conto nuovo. Backup preventivo e sezione di scrittura (ADR-0038 p.6) come sopra.
  9. **Rinomina**: quella visibile è `display_name` (`PATCH /accounts/{id}`, invariato). Il nome
     canonico non si modifica mai direttamente: si cambia unendo il conto in uno che ha già il nome
     voluto. Nessun endpoint dedicato.
  10. **Lettura per la UI**: `GET /accounts` resta byte-identico (`test_accounts.py:53` asserisce il
      body intero con `==`, stesso criterio di ADR-0030 p.3). Numero di transazioni e alias di ogni
      conto arrivano da un endpoint nuovo, `GET /accounts/overview`.
  11. **Nessun tool AI nuovo**: il registry resta read-only (ADR-0023 p.4) e `get_accounts` non
      cambia.
- Conseguenze: una revision Alembic (tabella e quattro trigger, rischio basso: la tabella nasce
  vuota e i trigger non toccano dati esistenti); un backup a `0007` restaurato la riceve vuota
  (ADR-0034 p.4) con i trigger. I doppioni reali si sistemano dalla UI senza toccare l'hash, e
  l'idempotenza degli import regge anche dopo un merge: due test obbligatori lo fissano (dopo un
  merge il re-import dello stesso mese importa 0 righe; un import futuro con il nome vecchio non
  ricrea il conto). Costi accettati: `transactions.account` e il nome nell'hash possono divergere
  (punto 4); la famiglia di hash allarga il dedup ai conti uniti, che è il significato del merge;
  il merge si annulla solo con il restore del backup preventivo.

## ADR-0040 — Chat AI, livello minimo: risposta mai vuota, avviso parziale corretto, attesa visibile, markdown come dato non fidato (specializza ADR-0023 p.5, p.7, p.11 e ADR-0032; rettifica ADR-0019 p.4)

- Status: Accepted — Fase: `ai-chat-ux` (Blocco 2) — Data: 2026-11-25 (accettata il 2026-11-30 alla chiusura del Blocco 2, con le rettifiche p.8-13 in coda; le righe "l'ADR resta `Proposed`" delle rettifiche sono la storia di quando furono scritte)
- Piano: `docs/superpowers/plans/ai-chat-ux-plan.md`
- Contesto: segnalato dall'utente: la chat sembra bloccata mentre lavora e a volte risponde vuoto.
  Causa verificata sul codice: l'adapter Gemini (`app/ai/providers/gemini.py`,
  `MAX_ITERATIONS = 5`) esce dal loop all'ultima iterazione anche se il modello ha chiesto solo
  tool, quindi con `text` vuoto e `truncated` vero; la pagina `/assistente-ai` mostra una bolla vuota
  e un avviso che parla di dati troncati, che non è la causa. Il modello consuma le iterazioni anche
  perché `get_insights` non filtra per categoria, e una domanda per categoria passa da più chiamate
  a `list_transactions`. In interfaccia la domanda resta nella textarea fino alla risposta e l'unico
  segnale è "Sto pensando...", per un'attesa che arriva a circa 3 minuti nel caso peggiore (6
  chiamate con timeout di 30 s). Il testo del modello è mostrato grezzo: tabelle e liste markdown
  restano simboli.
- Decisione:
  1. **Risposta finale forzata**: se all'ultima iterazione il modello chiede ancora tool, l'adapter
     esegue quelle chiamate, rimanda i risultati e fa **una** chiamata finale **senza tool**, con
     l'istruzione di rispondere con i dati raccolti e dire cosa manca. Se anche quel testo è vuoto,
     la risposta è un testo fisso che suggerisce di restringere la domanda (un mese, una categoria,
     un conto). `truncated` resta vero in entrambi i casi. Le chiamate al provider per domanda
     passano da al più 5 ad al più 6.
  2. **Avviso corretto**: `truncated` mantiene significato e colonna (`chat_messages.truncated`,
     `0006`): nessuno schema nuovo. Cambia il testo in UI ("risposta parziale: raggiunto il limite di
     passaggi di analisi"), mai "dati troncati".
  3. **`category` su `get_insights`**: parametro opzionale, con lo stesso filtro a doppio dominio di
     `list_transactions` (categoria canonica per nome oppure `category_raw`). Le funzioni di
     `services/insights.py` ricevono `category=None` come argomento opzionale in coda; `GET /insights`
     resta byte-identico e i 5 test F5 passano senza modifiche (ADR-0030 p.3). Non è un tool nuovo:
     il registry resta read-only (ADR-0023 p.4). Il prompt di sistema indica di preferire gli
     aggregati filtrati alle liste.
  4. **Attesa visibile e onesta**: la domanda compare subito come messaggio e la textarea si svuota;
     in caso di errore il testo torna nella textarea. Una bolla di attesa mostra il tempo trascorso
     (`aria-live="polite"`) e frasi legate **solo al tempo** ("può richiedere fino a circa 3
     minuti"), mai a un passo che il frontend non conosce. Le animazioni rispettano
     `prefers-reduced-motion`. **Nessun pulsante Annulla**: il backend non interrompe una chiamata
     al provider già partita, e un annulla finto mentirebbe su costo e persistenza.
  5. **Markdown come dato non fidato**: rendering con `react-markdown` + `remark-gfm`, dipendenze
     nuove e motivate: il modello produce tabelle e liste, il formato naturale dei suoi riepiloghi;
     l'alternativa senza dipendenze (un renderer interno di un sottoinsieme) porta più codice da
     testare. Vincoli: niente `rehype-raw` né altri plugin che rendano HTML, quindi l'HTML grezzo nel
     testo non diventa mai DOM; **niente immagini remote**: il componente `img` mostra solo il testo
     alternativo, perché caricare un URL scelto dal modello può portare fuori dati nella query
     string; **link solo su click**, con `rel="noopener noreferrer"` e `target="_blank"`, nessun
     prefetch né anteprima; `urlTransform` di default, che scarta `javascript:` e simili. Stili solo
     dai token del tema (ADR-0026).
  6. **Traccia dei tool**: resta sempre disponibile, ma sotto la risposta e dentro un `<details>`
     chiuso di default. Rettifica ADR-0023 p.11 ("accanto alla risposta"): la traccia serve a
     ricontrollare i numeri, e chiusa non toglie questa possibilità.
  7. **Evoluzione citata, non pianificata**: uno streaming SSE (`POST /ai/query/stream`, eventi di
     passo, risposta ed errore; persistenza sempre e solo dal router a fine stream, ADR-0032)
     darebbe i passi in tempo reale. Richiede un piano proprio.
- Conseguenze: nessuna modifica di schema. Una domanda non produce più una bolla vuota e l'avviso
  dice la causa vera. Costi accettati: una chiamata al provider in più sulle domande che arrivano al
  limite; due dipendenze frontend nuove; l'attesa massima resta di circa 3 minuti, ma è visibile e
  dichiarata.
- **Rettifica (2026-11-29, sessione PLAN del Blocco 2; l'ADR resta `Proposed`)**. Fatto nuovo,
  registrato il 2026-11-27: il modello non riceve la data corrente. `SYSTEM_PROMPT` è una costante
  (`gemini.py:38-51`, passata come `system_instruction` a l.156) e alla domanda "questo mese" il
  modello ha risposto con maggio 2025, cioè con la data del proprio addestramento. In più il
  container non ha `TZ` e gira in UTC, mentre l'utente è in Italia: fra le 23 (le 22 d'estate) e la
  mezzanotte UTC la data UTC è ancora quella del giorno prima. Decisioni, scelte dall'utente:
  8. **Data corrente nel prompt di sistema.** All'inizio di `answer()` l'adapter calcola **una
     volta** la data locale dell'utente e aggiunge a `SYSTEM_PROMPT`, che resta una costante, una
     riga con data ISO e giorno della settimana (per esempio "Oggi è martedì 2026-12-01."). La
     stessa riga va in tutte le chiamate della domanda, al più 6 con la chiamata finale del p.1: una
     domanda che scavalca la mezzanotte non vede due date. Il giorno viene da una tupla costante in
     italiano, non da `strftime("%A")`, che nel container (locale C) darebbe l'inglese. Verso il
     provider escono solo data e giorno, mai il nome del fuso. Nessun tool nuovo (registry a 4 tool,
     ADR-0023 p.4), contratto `AIProvider` invariato, contenuto salvato invariato. Con
     `session=None` (solo nei test) vale il fuso di default e non si apre alcuna sessione sul DB.
     Rischio accettato: i turni precedenti tornano nella cronologia senza la loro data, quindi un
     "questo mese" detto ieri si rilegge con la data di oggi. Scartate: un tool `get_current_date`
     (cambia il registry, consuma una delle 5 iterazioni, il modello può non chiamarlo) e la data
     nel messaggio dell'utente (cambia contenuto salvato, titolo della conversazione e UI).
  9. **Fuso dell'utente in `/impostazioni`.** Chiave nuova `timezone` (nota del 2026-11-29 su
     ADR-0027), default `Europe/Rome`, nessuna variabile d'ambiente; validata in scrittura con
     `zoneinfo` (nome sconosciuto → 422, niente scritto); letta a ogni richiesta. Un valore non
     valido trovato nel DB (scritto a mano) dà il default e un `warning`, mai un 500. `tzdata`
     diventa dipendenza esplicita in `requirements.txt`, alla versione oggi installata come
     dipendenza di pandas: su Windows, dove girano i test, e nell'immagine slim `zoneinfo` non ha
     dati di sistema. Un solo modulo, `app/services/clock.py`, dà "adesso nel fuso" ed è l'unico
     orologio da fermare nei test. Lo usano la chat (p.8), la finestra di default dei pannelli
     dashboard (`insights.py:350`, ADR-0030) e il nome del file di prova Drive (`drive.py:207`,
     ADR-0031). Il file di prova usa sempre il fuso di default: leggere l'impostazione cambierebbe
     la firma di `run_gdrive_probe`, per un file che vive pochi secondi. Gli istanti salvati
     (`created_at`, `updated_at`, nomi dei backup locali) restano in UTC. Scartati: `TZ` nel compose
     (sposta anche log e nomi dei backup; senza tzdata di sistema glibc ricade su UTC senza
     avvisare), fuso dal browser (cambia il contratto di `POST /ai/query` e serve comunque un default
     lato server), costante nel codice (cambiabile solo con un rilascio).
  - **p.4 esteso.** Oltre i 200 s una frase dice che il limite del server è di circa 3 minuti e che,
    se la risposta non arriva, si può riprovare. Nessun abort lato client: il server non si
    fermerebbe. L'attesa resta visibile anche fuori dalla conversazione di partenza e dopo un cambio
    pagina: lo stato viene dalla cache delle mutation di TanStack Query, non dallo stato locale della
    pagina; un indicatore nella sidebar mostra la domanda in corso; una sola domanda in corso alla
    volta in tutta l'app. Una risposta che arriva mentre l'utente è su un'altra pagina non lo porta
    via da quella pagina.
  - **p.5 rinviato**: diventa un'evoluzione citata, come il p.7. Il problema segnalato è l'attesa, e
    il markdown porta due dipendenze con il loro albero e una superficie XSS da provare. I vincoli
    del p.5 restano il punto di partenza di un piano futuro.
  - **Conseguenze aggiornate**: nessuna modifica di schema; nessuna dipendenza frontend nuova; una
    dipendenza backend resa esplicita (`tzdata`), verificata dal gate arm64; una chiave in più in
    whitelist. `GET /insights` resta byte-identico e `GET /insights/panels` identico lontano dalla
    mezzanotte (ADR-0030 p.3); fra la mezzanotte italiana e quella UTC del primo giorno del mese la
    finestra di default dei pannelli segue il calendario dell'utente invece di quello UTC. Le
    "due dipendenze frontend nuove" delle conseguenze originali non ci sono più.
- **Rettifica del p.4 (2026-11-29, dopo il checkpoint di EXEC 2; l'ADR resta `Proposed`)**. Difetto
  D1, trovato dall'utente al CP con il proxy di ritardo: a fine attesa (risposta 200 il cui turno non
  risulta nella conversazione ricaricata) la domanda è sparita, senza risposta e senza avviso. Causa
  verificata sul codice: la textarea si svuota all'invio, la bolla di attesa sparisce a mutazione
  chiusa e la pagina mostra solo ciò che sta nella conversazione ricaricata; in più la pagina non ha
  un limite di attesa proprio. Regola, valida sempre: **ogni domanda finisce con un esito visibile**,
  cioè una risposta, un errore oppure un avviso esplicito di mancata risposta; non sparisce mai in
  silenzio. Sostituisce la frase dei 200 s del "p.4 esteso" e il Registro R-39 (errore a pagina
  smontata). Decisioni:
  - **Limite di attesa lato pagina**: una costante, `ASK_WAIT_LIMIT_MS` = 240 s, in
    `frontend/src/lib/ask.ts`. Derivata da `gemini.py:107-108`: (`MAX_ITERATIONS` 5 + la chiamata
    finale del p.1) × `REQUEST_TIMEOUT_SECONDS` 30 s = 180 s, più 60 s di margine. È un taglio della
    pagina, non una garanzia sul server. Fatto verificato: `google-genai==2.12.1` ritenta da solo
    (3 ritentativi con backoff su timeout di rete e su 408/409/429/5XX; `app/` non imposta
    `retry_options`), quindi il massimo teorico del server supera i 180 s (circa 12 minuti con ogni
    chiamata in timeout per 4 volte). Nessun valore finito lo copre: per questo l'arrivo tardivo
    (sotto) è parte del progetto, e il limite si alza o i ritentativi si riducono solo per decisione
    dell'utente.
  - **Allo scadere**: l'attesa finisce; un avviso dice che non è arrivata risposta e che la domanda
    potrebbe essere stata elaborata comunque (in quel caso sta nella conversazione); il testo torna
    nella textarea e "Chiedi" si riattiva; l'indicatore nella sidebar sparisce. **Nessun pulsante
    Annulla** e nessuna frase che affermi che il server si è fermato: non lo sappiamo e la richiesta
    non si interrompe.
  - **Risposta tardiva** (dopo il limite): la conversazione si aggiorna, senza navigazione forzata e
    senza errori in console; un errore tardivo si ignora.
  - **Risposta 200 con turno assente** dalla conversazione ricaricata (nel limite o dopo): la
    risposta si mostra comunque, dai dati ricevuti, con una nota; mai lo schermo vuoto. Vale per la
    conversazione a cui la risposta appartiene (`session_id`).
  - **Pagina smontata**: l'esito si vede al ritorno su `/assistente-ai`. Un errore o un avviso di
    mancata risposta arrivato a pagina smontata si mostra una volta sola al rimontaggio (rovescia
    R-39); una risposta tardiva o 200 con turno assente si vede aprendo la sua conversazione.
  - **Frase dei 200 s**: non dice più "puoi riprovare" (con "Chiedi" spento sarebbe incoerente); dice
    che a 4 minuti la pagina smette di aspettare e che si potrà rifare la domanda.
  - **Conseguenze**: nessuno schema, nessuna dipendenza, nessun cambio di backend. Costo accettato:
    le domande finite restano nella cache delle mutation fino al ricaricamento della pagina
    (`gcTime` infinito), per poter mostrare l'esito a pagina smontata; sono poche e piccole.
- **Seconda rettifica (2026-11-29, dopo la prova dell'utente dal browser; l'ADR resta `Proposed`)**.
  Fatto: la domanda "quanto ho speso a settembre 2026?" su `localhost:5173` non ha avuto risposta e a
  208 s la pagina ha avvisato che avrebbe smesso di aspettare; la dashboard di Google (piano gratuito,
  ultima ora) mostrava 22 richieste e circa 10 errori 503/504. Non è un difetto di configurazione dello
  stack (chiave AI presente, Drive spento di proposito): il provider era sovraccarico e l'app l'ha
  fatto pesare sull'utente. Il sovraccarico intermittente del piano gratuito è una condizione normale,
  non un'eccezione. Due decisioni.
  - **p.10 — Tempi del server** (sostituisce il calcolo "240 s" e la frase sui "circa 12 minuti" della
    rettifica del p.4; riassegna R-57/R-58/R-59). Il server deve fallire in fretta e con un messaggio
    chiaro quando Google non risponde:
    1. **Un solo tentativo per chiamata.** Il client Gemini non ritenta da solo. Fatto verificato
       dentro il container con un server finto locale (`google-genai==2.12.1`, nessuna chiamata a
       Google): `HttpRetryOptions(attempts=N)` da solo non dà un tentativo (N=0 e 1 fanno 2 richieste,
       2 ne fa 3); con `http_status_codes=[999]` (un codice che non arriva mai) fa **esattamente 1
       richiesta**, per ogni N, sia su `interactions.create` sia su `models.list`. I timeout non sono
       mai ritentati. L'artificio va spiegato in un commento del codice.
    2. **Scadenza globale per domanda**: una costante (150 s) misurata con un orologio monotono
       dall'inizio di `answer()`. Ogni chiamata usa `timeout = min(30 s, residuo)`, chiamata finale
       compresa. Ragione del valore: 5 iterazioni + la finale da 30 s sono 180 s nel caso peggiore; 150 s
       lasciano una domanda sana (qualche secondo per chiamata) intera e tagliano quella che ha
       davanti un provider fermo. Con residuo sotto 1 s: se manca la chiamata finale si risponde con
       `FALLBACK_TEXT` (la garanzia "mai vuota" resta); in qualsiasi altro punto del loop si solleva un
       errore di dominio distinto (`AIProviderDeadline`), che non lascia mezzo turno salvato (il router
       persiste solo a risposta ottenuta).
    3. **Tempo massimo del server**: 150 s più l'esecuzione dei tool (SQL in sola lettura, millisecondi).
       **Limite di pagina**: `ASK_WAIT_LIMIT_MS` = 180 s (150 s di scadenza + 30 s di margine per
       persistenza e rete). Resta un taglio della pagina, con gli stessi comportamenti del p.4
       (arrivo tardivo, avviso senza affermare che il server si è fermato). La frase di attesa lunga
       scatta 30 s prima del limite (150 s), non più a 200 s.
    4. **Messaggi fissi all'utente, senza testo d'eccezione**: provider non disponibile o sovraccarico
       (stato 408/429/5xx, timeout, connessione) → 503 "Servizio AI momentaneamente non disponibile,
       riprova tra poco."; scadenza globale → 504 con un testo distinto ("La domanda ha superato il
       tempo massimo di attesa: riprova, anche con una richiesta più stretta."); ogni altro errore
       dell'adapter → messaggio fisso generico, senza il testo dell'eccezione. Il dettaglio tecnico
       resta solo nel log del server (nome della classe e codice di stato, mai il messaggio, mai la
       domanda). Il percorso `AIProviderError` generico del router resta com'era, per i provider
       diversi da Gemini e per i test esistenti.
    - **Costo accettato**: un 503 passeggero non è più assorbito da un secondo tentativo, si vede
      subito e l'utente riprova; in cambio non ci sono più attese di minuti per un provider fermo.
  - **p.11 — Modello Gemini selezionabile**. Il modello (`gemini-3.1-flash-lite`) è una scelta
    dell'utente: con il provider sovraccarico serve poterlo cambiare senza toccare `.env`.
    1. Chiave `ai_model` in whitelist (ADR-0027, nota del 2026-11-29): precedenza DB > `AI_MODEL` >
       default (che **non cambia**), letta a **ogni domanda**; nessuno schema. Scrittura: solo nomi
       di formato valido (lettere, cifre, punto, trattino, lunghezza limitata), altrimenti 422;
       nessuna chiamata al provider in scrittura.
    2. `GET /ai/models` (path inglese, nessuna collisione con le route SPA, ADR-0033): i nomi dei
       modelli che la chiave può usare con l'API dell'app, chiesti al provider (solo nomi, prefisso
       `models/` tolto, filtro sui modelli di testo). Provider non configurato o irraggiungibile →
       lista vuota con messaggio fisso, mai 500; nessuna chiave né testo d'eccezione nella risposta.
    3. `/impostazioni`, sezione AI: campo "Modello" con la lista di `GET /ai/models` e digitazione
       libera se la lista è vuota; mostra il modello in uso e la sua provenienza (`env` copre sia la
       variabile sia il default).
    4. Nessun tool nuovo nel registry: il modello resta di sola lettura sui dati.
  - **Conseguenze**: nessuno schema, nessuna dipendenza; una chiave in più in whitelist (otto);
    un endpoint di sola lettura in più. I test esistenti restano, con **due eccezioni dichiarate**:
    l'elenco delle chiavi in `test_settings_service.py` (sette → otto) e l'asserzione di
    `test_clock.py` che solo `timezone` abbia una voce `validate` (ora anche `ai_model`, che valida
    il formato del nome). Il test sulle `SPA_ROUTES`
    ispeziona le route registrate: copre `GET /ai/models` senza modifiche e si rilancia come prova.
  - **p.12 — Elenco dei modelli ristretto al piano gratuito e opzione `auto`** (rettifica di p.11,
    2026-11-29; l'ADR resta `Proposed`). L'elenco completo di p.11 mostra modelli che la chiave
    gratuita non regge o che il formato dell'adapter non supporta, e con un modello sovraccarico
    l'utente deve cambiarlo a mano.
    1. **Elenco selezionabile** = costante `MODEL_ALLOWLIST` dell'adapter ∩ `client.models.list()`.
       Un modello entra solo se (a) ha la riga "Free of charge" sulla pagina prezzi ufficiale,
       letta il 2026-11-29, e (b) supera una sonda dal vivo a due passaggi sullo stack di prova
       (chiamata con un tool finto, poi il risultato rimandato nella forma esatta dell'adapter; una
       prova per modello, più una seconda ai soli inconclusivi). Sempre esclusi: famiglia 2.5, alias
       `-latest`, Pro, `gemini-4-*`, `customtools`, modelli non di testo. Esito della sonda:
       ammessi `gemini-3.5-flash-lite` e `gemini-3-flash-preview`; `gemini-3.1-flash-lite`,
       `gemini-3.6-flash` e `gemini-3.8-flash` risultano sovraccarichi (503/timeout, non errori di
       formato) e restano fuori finché una nuova sonda non li ammette. Il default di produzione
       (`gemini-3.1-flash-lite`) **non cambia** e, per il punto 4, continua a funzionare. Con
       `models.list` non raggiungibile resta il messaggio fisso di p.11.
    2. **`ai_model = "auto"`**: catena ordinata (costante, sottoinsieme dell'allowlist): preview e
       poi un Flash-Lite in fondo (quota giornaliera più alta); con i soli due modelli provati,
       `gemini-3-flash-preview` → `gemini-3.5-flash-lite`. Si passa al modello successivo **solo
       sulla prima chiamata della domanda** e **solo per** 503 (5xx diverso da 504), 429 o "modello
       non trovato"; **mai** per 504, timeout, 400/401/403 o forma inattesa. Dopo la prima risposta
       riuscita tutto il loop resta su quel modello (`previous_interaction_id`). Un solo tentativo
       per modello (p.10 vale per modello) e **un'unica scadenza globale di 150 s** per l'intera
       catena. Catena esaurita: i messaggi fissi 503/504 di p.10. Nel log solo classe d'errore,
       stato e nome del modello.
    3. `POST /ai/query` aggiunge `"model"` (il modello che ha risposto): non persistito, nessuno
       schema. La chat mostra una piccola etichetta "Modello: …".
    4. **Validazione di `ai_model`** (solo in scrittura): `auto` sempre accettato; gli altri valori
       devono avere la forma di p.11 **e** appartenere all'allowlist. Un valore già salvato fuori
       elenco resta in uso com'è e il menu lo mostra come voce "in uso".
    5. `/impostazioni`: prima voce "Automatico", poi l'elenco filtrato; regole di invio invariate
       (solo se non vuoto e cambiato). Il menu è sempre un menu (nessun campo di testo libero):
       con `GET /ai/models` non disponibile offre solo "Automatico" e il valore in uso, accanto al
       messaggio fisso. Catena `auto` esaurita da errori di ripiego (anche un 404 in coda) = messaggio
       fisso 503.
  - **Conseguenze di p.12**: nessuno schema, nessuna dipendenza, chiavi di `/settings` ancora otto,
    nessun tool nuovo (il modello resta di sola lettura). Eccezione dichiarata a due test esistenti
    (`test_ai_model_setting.py`: i casi che accettavano nomi arbitrari passano ai nomi dell'allowlist
    e ad `auto`); `test_clock.py` non si tocca. Costo accettato: il default di produzione sta fuori
    dall'elenco proposto finché non viene ri-provato.
  - **p.13 — Elenco dei modelli che si aggiorna da Google, con verifica a un clic** (rettifica di
    p.12, 2026-11-30; l'ADR resta `Proposed`). La costante di p.12 non vede i modelli nuovi di Google né
    quelli oggi sovraccarichi che tornano sani; l'API non espone il piano gratuito, quindi l'unica
    prova è chiamare il modello.
    1. **Candidati**: i nomi di `client.models.list()` che una regola unica di `models.py` riconosce:
       famiglie `flash` e `flash-lite`, anche `-preview`, versione ≥ 3. Fuori: 2.5, `-latest`, Pro,
       `gemini-4-*` con nome in codice, `customtools`, `transcribe`, `live`, `tts`, `image`, non di testo.
    2. **Seed** = `MODEL_ALLOWLIST` di p.12: l'app funziona anche senza alcuna verifica.
    3. **Verifica**: `POST /ai/models/verify`, mai su un GET, sonda in sequenza solo i candidati non in
       seed e senza esito definitivo, con la sonda a due passaggi di p.12. Esiti: ammesso; escluso (400,
       403, 404, 429 con quota zero); da riprovare (503, timeout, altri 429, ogni caso non classificato).
       Scadenza globale per la richiesta; risposta solo con nome ed esito, mai testo d'eccezione.
    4. **Persistenza senza schema**: un file JSON piccolo accanto al DB (cartella ricavata da
       `db_path`), scrittura atomica, solo nome, esito e data. Assente o corrotto = "nessuna verifica",
       mai un errore.
    5. **Elenco selezionabile** = (seed ∪ ammessi) ∩ `models.list`; `GET /ai/models` aggiunge
       `new_candidates` (solo nomi dei candidati non verificati in modo definitivo).
    6. **Catena di `auto`** calcolata da (seed ∪ ammessi): stabili non-lite per versione decrescente,
       poi preview non-lite, poi lite (stabili per primi). Regole di ripiego di p.12 invariate.
    7. **Validazione di `ai_model`**: `auto` oppure un modello di (seed ∪ ammessi); il valore già
       salvato resta in uso. **Lettura dichiarata**: senza l'intersezione con `models.list`, perché p.11
       vieta le chiamate al provider in scrittura.
    8. `/impostazioni`: sotto il campo Modello, se ci sono candidati nuovi, una riga con i nomi e il
       pulsante "Verifica modelli"; nessun nuovo pannello (ADR-0027).
  - **Rettifica T8f-ter di p.13** (2026-11-30; l'ADR resta `Proposed`), dopo la prova dell'utente: i punti
    3, 5, 6 e 7 si leggono così, il resto di p.13 è invariato.
    3-ter. **Verifica**: `POST /ai/models/verify` sonda TUTTI i candidati presenti in `models.list`: nuovi,
       da riprovare, ammessi, esclusi e modelli di base (seed). È l'unico modo di riprovare un escluso:
       non si cancella più il file. Ordine: prima i modelli in uso (seed non esclusi e ammessi), poi i
       nuovi o da riprovare, per ultimi gli esclusi; dentro ogni gruppo l'ordine della catena di `auto`
       (la scadenza globale taglia la coda). Scadenza globale (120 s) e una verifica alla volta invariate.
    3-quater. **Esiti su un modello già in elenco** (seed non escluso o ammesso): definitivo (400, 403,
       404, 429 con quota zero) → `removed`, scritto come "escluso", il modello esce dal menu e dalla
       catena anche se è di base; temporaneo (503, timeout, altri 429, caso non classificato) → `kept`,
       nulla si scrive e il modello resta (il sovraccarico di Google è transitorio e `auto` lo salta).
       Su un modello fuori dall'elenco restano gli esiti di p.13: ammesso (anche un escluso che torna
       sano), escluso, da riprovare; un "da riprovare" non declassa mai un esito definitivo già scritto.
       La sonda che riesce su un modello già in elenco si riporta `confirmed` (si scrive come "ammesso",
       la pagina dice "confermato, resta nell'elenco"), distinto da `admitted` (modello nuovo aggiunto).
       Un escluso con risposta temporanea resta escluso (nessun declassamento) e la pagina dice "riprova
       più tardi": limite noto, il testo non distingue il caso.
    5-ter. **Elenco e catena** = (seed ∪ ammessi − esclusi) ∩ `models.list`: un modello assente da
       `models.list` non compare né nel menu né nella catena di `auto`. La catena si calcola con una
       `models.list` per domanda (tentativo singolo, 10 s al massimo, dentro la scadenza della domanda;
       con un modello esplicito non si elenca nulla). Catena vuota → i modelli di base presenti
       nell'elenco, anche se esclusi (ultima risorsa); se mancano anche quelli → messaggio fisso di "non
       disponibile", nessuna chiamata. **Lettura dichiarata**: se `models.list` non risponde o è vuoto non
       c'è informazione, quindi si usa la catena del file senza intersezione (quella di prima) invece di
       negare la domanda.
    7-ter. **Validazione e valore in uso**: `ai_model` accetta `auto` o un modello di (seed ∪ ammessi −
       esclusi), ancora senza rete (p.11). Il valore già salvato che esce dall'elenco **resta in uso**,
       e la pagina lo mostra come voce corrente "(in uso)". Il pulsante "Verifica modelli" c'è sempre
       che l'elenco di Google sia disponibile, perché la verifica non riguarda più solo i nuovi.
  - **Conseguenze di p.13**: nessuno schema, nessuna dipendenza, chiavi di `/settings` ancora otto, nessun
    tool nuovo. Costo accettato: un modello ammesso e poi sparito da Google si può ancora salvare (la
    validazione non fa rete); in `auto` non pesa più (T8f-ter lo esclude con l'intersezione), con un modello
    esplicito la prima domanda lo scopre col 404. Una verifica con molti candidati dura di più: il tetto
    resta 120 s e i candidati che non ci stanno si riprovano al clic successivo. Una sola verifica alla volta
    (lock di processo, app con un solo worker): la seconda risponde subito con un messaggio fisso.
    Eccezione dichiarata a test esistenti: il JSON esatto di `GET /ai/models` guadagna `new_candidates`.
    Limiti noti di T8f-ter (review Opus, Minor accettati): la `models.list` per domanda in `auto` può costare
    fino a 10 s dentro la scadenza della domanda; se la chiamata fallisce si usa la catena del file senza
    intersezione (registrato solo nel log); il ripiego sui modelli di base esclusi scrive un avviso nel log
    con i soli nomi, ma non lo mostra all'utente.
- **Chiusura (2026-11-30, T9 del Blocco 2): ADR `Accepted`.** Rettifiche in vigore, in ordine: p.8 data
  corrente nel prompt · p.9 fuso `timezone` e `services/clock.py` · p.4 esteso e rettificato (esito
  sempre visibile, limite di pagina, arrivo tardivo) · p.10 tempi del server (un tentativo, scadenza
  globale 150 s, messaggi fissi 503/504) · p.11 modello selezionabile e `GET /ai/models` · p.12
  allowlist e `auto` · p.13 elenco da Google con "Verifica modelli" e relativa rettifica T8f-ter. Il
  p.5 (markdown) e il p.7 (streaming) restano evoluzioni citate, non realizzate. Limiti noti accettati
  alla chiusura, tutti Minor della review di T8f-ter: **M3** il testo della pagina per un escluso con
  risposta temporanea ("riprova più tardi") non distingue il caso; **M4** in `auto` una `models.list` per
  domanda, fino a 10 s dentro la scadenza della domanda (non si introduce una cache breve: una cache
  rimanderebbe l'effetto di una verifica e aggiungerebbe stato da invalidare); **M5** il ripiego sui
  modelli di base esclusi e il ripiego senza intersezione sono visibili solo nel log. Il piano di
  `ai-chat-ux` chiude R-25 come "parziale accettata": la forma della chiamata finale è verificata dal
  vivo, il percorso del limite è coperto da test, il modello può parallelizzare i tool. Il "Prompt di
  ripresa" in `docs/ARCHITECTURE.md` riporta lo stato.
- **Rettifica p.14 (2026-12-26, Blocco 14.7.1 `auto-timeout`, branch non mergiato; l'ADR resta `Accepted`)**.
  Supera p.12.2 nella parte «mai per 504, timeout». Causa dalla produzione del 2026-12-24: il primo modello
  della catena, in timeout, non passava al successivo, e la domanda finiva in 503 con modelli sani in coda.
  1. **Timeout di chiamata in `auto`**: `AUTO_CALL_TIMEOUT_SECONDS` (20 s) per ogni modello della catena che
     non è l'ultimo; l'ultimo usa `min(30 s, residuo)`. Un **timeout** su un modello non ultimo passa al
     successivo senza attendere la scadenza. Il passaggio resta solo sulla prima chiamata della domanda (p.12.2).
  2. **Scadenza globale invariata**: 150 s (p.10, p.12.2). Timeout sull'ultimo modello della catena → 504
     con il messaggio fisso di p.10.
  3. **504 restituito da Google** (stato HTTP) resta senza ripiego, come da p.12.2. Il ripiego scatta per
     timeout, 503, 429 o modello non trovato.
  4. **Modello singolo** (non `auto`): invariato, un solo tentativo; 503 o timeout → 503 fisso (p.10).
  5. **Ripiego in un solo punto**: la logica sta in `_create` di `providers/gemini.py`, usata da `answer()` (`/ai/query`)
     e da `comment()` (`/finance/advice`). `comment()` non duplica più il ripiego di `auto`.
  6. **Risposte e log**: nessun testo d'eccezione nelle risposte; nel log solo classe d'errore, stato e nome del modello.
  7. **Casi misti**: in `auto` conta l'esito dell'ultimo modello tentato (503 poi timeout → 504; timeout poi 503 → 503).
  - **Limite accettato**: con 8 o più modelli tutti fermi la scadenza globale può esaurirsi prima dell'ultimo
    della catena, che non viene chiamato; l'esito resta 504 entro 150 s.
  - **Costo accettato**: un modello sano ma lento (20-30 s) viene saltato in `auto`. Scartate: retrocessione in
    memoria del modello in timeout (b) e retrocessione nella verifica (c).

## ADR-0041 — Metabase opzionale, spenta di default (`profiles: ["metabase"]`), replica invariata (specializza ADR-0004, ADR-0016, ADR-0019 p.1, ADR-0025, ADR-0030 p.8)

- Status: Accepted (2026-12-11, review finale Opus: 0 Critical, 0 Important) — Fase: `metabase-optional` (Blocco 3) — Data: 2026-11-25
- Piano: `docs/superpowers/plans/metabase-optional-plan.md`
- Contesto: le quattro card native di F3 (entrate/uscite per mese, spesa per categoria, saldo
  cumulato, saldo per conto) sono coperte dalla dashboard React di F13. Restano solo a Metabase il
  query builder e l'SQL ad hoc, le domande salvate, il drill-down e l'export di query arbitrarie (in
  parte coperti dalla chat AI). Metabase è una JVM con `-Xmx1g` e `mem_limit: 2g`, il servizio più
  pesante del compose e il rischio principale su Raspberry Pi 4 (ADR-0025, punti aperti P1/P2).
  Oggi `docker compose up -d` la avvia sempre.
- Decisione:
  1. **Profilo Compose**: il servizio `metabase` riceve `profiles: ["metabase"]`.
     `docker compose up -d` avvia solo il backend; `docker compose --profile metabase up -d` avvia
     anche Metabase. Il resto del servizio non cambia: immagine pinnata `v0.62.4` (ADR-0016), limiti
     di memoria, healthcheck, bind mount `./metabase-data` (dashboard salvate) e `./replica:ro`.
  2. **Replica invariata** (ADR-0004/0017): il backend continua a rigenerarla dopo import, restore,
     operazioni distruttive, merge di conti e cancellazione delle chat. Costa poco e permette di
     riaccendere Metabase senza toccare il codice.
  3. **`metabase_url` invariata**: resta un'impostazione di `/settings`. Verificato: nessuna pagina
     oggi mostra un collegamento a Metabase, quindi la UI non cambia.
  4. **ADR-0025, Modello A**: la raccomandazione operativa "fermare Metabase" diventa il default su
     ogni host. P1 e P2 si chiudono **per scelta**, non per misura. Il protocollo di misura resta
     valido per chi accende il profilo sul Pi.
  5. **ADR-0030 p.8**: la condizione prevista si realizza. Le dashboard React sono la superficie
     analitica di default e Metabase le affianca quando è accesa. Questo è l'ADR successivo che quel
     punto chiedeva.
  6. **Transizione del container in produzione**: `docker compose --profile metabase stop metabase`
     e `docker compose --profile metabase rm -f metabase` (profilo esplicito: un servizio con
     profilo inattivo può non essere visibile al comando), solo con l'ok dell'utente. Il bind mount `./metabase-data`
     resta sull'host: riaccendendo il profilo, le dashboard ci sono ancora.
- Conseguenze: l'avvio one-click pesa meno, soprattutto sul Pi, e Metabase si riaccende con un
  flag ritrovandosi com'era. Vanno aggiornati CLAUDE.md, ARCHITECTURE.md e RASPBERRY-PI.md (la
  misura di P1/P2 richiede `--profile metabase`). Rischio accettato: chi usa Metabase deve
  ricordarsi il flag; dimenticarlo non perde dati.

## ADR-0042 — Test dell'import My Finance in sola lettura sul DB vivo, campi additivi nel dry-run storico, semantica unica di `totals`/`new_totals` (specializza ADR-0013, ADR-0015 p.6, ADR-0030 p.5; rettifica ADR-0015 p.6)

- Status: Proposed — Fase: `ux-import-dashboard` (Blocco 14.4) — Data: 2026-12-06
- Piano: `docs/superpowers/plans/ux-import-dashboard-plan.md`
- Contesto: la pagina Import mostrava JSON grezzo (debito 14), non offriva un test del file My Finance
  prima dell'import, non mostrava gli errori del dry-run e del commit storico e importava lo storico senza
  conferma. Il pannello "Confronto mese su mese" era illeggibile con molte categorie. Il backend aveva già
  quanto serve per il dedup in sola lettura (`_prepare_dedup`: solo SELECT); non lo è `resolve_category`
  (crea `CategoryPending` e fa flush).
- Decisione:
  1. **Endpoint nuovo `POST /import/my-finance/dry-run`** (multipart, stesso input di
     `/import/my-finance`): dice cosa farebbe l'import reale, senza scrivere. **Legge il DB vivo in sola
     lettura**: "nuove / già presenti" dipende dalle righe esistenti e da `account_aliases` (famiglia di
     hash, ADR-0039); su un DB effimero i duplicati sarebbero sempre 0. Garanzie: solo `_prepare_dedup` e
     SELECT; mai `resolve_category`, `get_or_create_account`, `session.add`, `maintenance.writer` né
     refresh della replica; `rollback()` in `finally`. Un test controlla gli statement SQL emessi (il
     rollback nasconderebbe un `add`+`flush` nei soli conteggi).
  2. **Helper condiviso `_split_new_duplicates`** (dedup interno al file incluso), usato dal dry-run e
     dall'import reale: non possono divergere. `_ingest_master_sheet_rows` (storico) ha ancora la sua copia
     inline: una correzione futura all'helper non la raggiunge (lo storico non diverge da se stesso).
  3. **Validazione leggibile** `validate_my_finance_xlsx(file) -> list[str]` nel parser: `.xlsx` leggibile,
     fogli `Spese` ed `Entrate`, colonne `Data e ora`, `Categoria`, `Conto`, `Importo in valuta predefinita`
     in riga 2 (ADR-0013 p.2). Motivi in frasi fisse, mai testo d'eccezione né path (regola 7). Usata anche
     da `/import/my-finance` reale: 400 con i motivi.
  4. **Esiti del file, non errori HTTP**: il dry-run My Finance risponde sempre 200; `ok: false` +
     `reasons[]` per estensione sbagliata, file illeggibile, fogli o colonne mancanti, 0 righe valide.
     **Più mesi → `warnings`, non KO (D1).** Differenza nota: il dry-run storico, per estensione sbagliata,
     resta 400 (invariato); per parse fallito diventa 200 `ok: false`. Un file My Finance con 0 righe
     valide è KO nel dry-run mentre l'import reale lo accetta e crea un `ImportBatch` vuoto (preesistente).
  5. **Semantica di `totals` e `new_totals`, per entrambi i dry-run**: `totals` = **tutte le righe
     valide del file** (duplicati inclusi); `new_totals` = **le righe valide senza i duplicati che il
     dry-run è in grado di vedere**: per My Finance (DB vivo) sono le righe che l'import aggiungerebbe;
     per lo storico (DB effimero, p.6) solo i duplicati interni al file, quindi è un **tetto** di ciò che
     il commit scrive, non il suo valore. La UI dello storico non usa "verrebbero aggiunte" (rettifica
     della review finale). Risposta My Finance: `{ ok, reasons[], warnings[], months[], month|null,
     totals, new_totals, rows:{valid,new,duplicates,invalid}, unmapped_categories_count }`. La prima
     versione del dry-run storico (T3, branch non mergiato, nessun consumatore) metteva in `totals` le
     sole righe aggiunte: ora `totals` = tutte le valide e le aggiunte passano a `new_totals`. La UI non
     mostra mai `totals` come "quanto entra".
  6. **Dry-run storico: campi additivi** `ok`, `reasons[]`, `period:{from,to}`, `totals`, `new_totals`;
     i campi esistenti non cambiano. **Resta su DB effimero** (ADR-0015 p.6): i duplicati sono solo quelli
     interni al file, e la UI lo dice.
  7. **Fotografia, non transazione**: le letture del dry-run non sono atomiche (pysqlite non apre `BEGIN`
     per le SELECT). Un merge di conti che committa nel mezzo può dare una fotografia incoerente anche al
     suo interno; l'import reale, sotto `maintenance.writer`, resta l'autorità e la UI lo dice.
  8. **`unmapped_categories_count`** conta le categorie delle righe nuove assenti da `category_map`;
     `pending_categories` dell'import reale esclude quelle già in coda pending. Etichetta UI: "categorie da
     associare", non "nuove".
  9. **Conferma dei commit solo in UI**: AlertDialog a 2 passi (come la Zona pericolosa di Backup) per il
     commit storico e per l'import My Finance, abilitati solo dopo un dry-run/test `ok` sullo stesso file.
     Backend invariato: i commit non sono distruttivi e il dedup protegge (ADR-0015 p.6); nessun flag
     `confirm`.
  10. **Pannello "Confronto mese su mese"**: tabella con mini-barre al posto delle barre Recharts (rettifica
      ADR-0030 p.5). Logica pura in `frontend/src/lib/month-over-month.ts`; nessun cambio al contratto di
      `/insights/panels`.
  11. **Punto aperto D2 (non deciso)**: se il dry-run storico debba leggere il DB vivo, come quello My
      Finance, per contare i duplicati reali invece dei soli duplicati interni al file. Da decidere a
      sviluppo avanzato, dopo CP2; finché non decisa vale il punto 6.
  12. **Scorciatoie dichiarate** (anche nel codice, come `shortcut:`): (a) **chiusa in T8**: il `detail` di
      `/import/my-finance` reale e del commit storico, se il parse fallisce, è una frase fissa; il testo
      dell'eccezione va solo nel log; (b) nessun limite alla dimensione dell'upload, come l'import reale, e
      la validazione apre il workbook una volta in più: da limitare se l'app esce dalla rete locale.
  13. **Perché resta `Proposed` a fine blocco**: il punto 11 (D2) è ancora aperto e riguarda il contratto
      del dry-run storico (se legga o no il DB vivo, quindi il significato di `skipped_duplicates` e di
      `new_totals`). Accettare l'ADR adesso fisserebbe il punto 6 come definitivo prima di quella
      decisione. Passerà ad `Accepted` quando la D2 sarà decisa (o dichiarata chiusa dall'utente); il
      resto (punti 1-5, 7-10, 12) è implementato e verificato (CP2 compreso).
- Conseguenze: nessuna revision Alembic (`alembic heads` = `0008`), nessuna dipendenza nuova, nessuna route
  SPA in collisione con un path API (regola 8: `/import/my-finance/dry-run` è un endpoint, la pagina resta
  `/import`). Rischio accettato: la fotografia del dry-run può differire dall'import reale.
  `docs/ARCHITECTURE.md` (debito 14 chiuso) e `USER_GUIDE.md` sono già allineati (T9).
- Nota 2026-12-07 (ADR-0043 p.1, ora Accepted dal 2026-12-08): il p.6 resta valido,
  con **altri campi additivi** nel dry-run storico: `sheets[]`, `ignored_sheets[]` e `skipped_rows[].sheet`
  (ADR-0043). I campi del p.6 non cambiano significato, ora calcolati sull'insieme dei fogli letti.
  **La D2 (p.11) resta aperta**: il dry-run storico vede ancora solo i duplicati interni al file, e per
  più fogli solo quelli tra fogli dello stesso file.
- Nota 2026-12-07 (ADR-0043 p.8-10, ora Accepted dal 2026-12-08): **la D2 (p.11) è
  chiusa** e il p.13 ne decade: il dry-run storico **legge il DB vivo in sola lettura**, quindi
  `skipped_duplicates` e `new_totals` contano i duplicati reali. Il p.6 resta valido nella forma, con
  campi additivi (`new_rows`, `my_finance_overlaps`, `overlap_totals`) e il commit esclude di default i
  possibili doppioni da My Finance. Questo ADR resta `Proposed` (nessuna convenzione diversa nel file):
  passa ad `Accepted` con la decisione dell'utente.

## ADR-0043 — Import storico multi-foglio (tutti i fogli-anno dal minimo in poi) e selettore di periodo della dashboard nell'URL (specializza ADR-0012, ADR-0015, ADR-0030; estende ADR-0042 p.6)

- Status: Accepted (dal 2026-12-08) — Fase: `storico-anni-dashboard` (Blocco 14.5) — Data: 2026-12-07. Accettazione
  2026-12-08: blocco provato dal vivo (prova da tastiera dell'albero di selezione superata dall'utente, D2 chiusa),
  mergiato su `master` (merge `--no-ff` `dc3c838`, 2026-12-08), produzione ricostruita a `0.1.0-phase14.5`.
- Piano: `docs/superpowers/plans/storico-anni-dashboard-plan.md`
- Contesto: l'impostazione "Anno minimo import storico" prometteva un minimo, ma l'import storico leggeva
  **solo** il foglio col nome uguale al minimo (ADR-0015, ADR-0012): per caricare più anni bisognava
  cambiare l'impostazione a ogni giro. La dashboard, inoltre, mostrava sempre gli ultimi 12 mesi
  (ADR-0030, `GET /insights/panels` con `months=12`), senza modo di vedere lo storico caricato. Parser,
  dedup e quadratura erano già per foglio / per `(anno, mese)`.
- Decisione:
  1. **Import storico su tutti i fogli-anno `>= import_min_year`.** Un foglio-anno è un foglio il cui nome,
     dopo `strip()`, è di 4 cifre. Ogni foglio è letto con il proprio `sheet_year`; le righe di tutti i
     fogli passano in un solo giro di dedup e di quadratura. **Un solo `ImportBatch` per file** (come
     prima). Dedup (ADR-0005) e hash invariati: rifare il commit dà solo duplicati. Chiave
     `import_min_year`, variabile d'ambiente e default invariati.
  2. **Fogli non letti, mai in silenzio per quelli-anno.** I fogli non-anno restano ignorati (strumenti di
     compilazione, ADR-0015). I fogli-anno non letti finiscono in `ignored_sheets: [{name, reason}]` con
     motivo fisso: "anno precedente al minimo", "anno duplicato" (stesso anno dopo `strip()`: il primo
     vince) o "formato non riconosciuto" (l'eccezione va solo nel log, regola 7). Se nessun foglio è
     leggibile: dry-run 200 `ok: false`, commit 400, con una frase fissa che elenca i nomi dei fogli del
     file stesso (non secret, non path).
  3. **Contratto additivo (ADR-0042 p.6 preservato).** Dry-run: `sheets: [{name, rows, would_import, totals,
     new_totals}]`, `ignored_sheets`, `skipped_rows[].sheet`. Commit: `sheets: [{name, imported,
     skipped_duplicates}]`, `ignored_sheets`. I campi esistenti restano, ora sull'insieme dei fogli letti.
  4. **Storico anteriore al minimo: non si considera** (decisione dell'utente). ADR-0012 non cambia
     decisione, solo la forma delle conseguenze.
  5. **Doppio conteggio con My Finance: sostituito dai punti 8-9.** Il dedup **non** riconosce gli stessi
     mesi già importati da My Finance (conto `principale` contro conti reali, `category_raw` diverse: hash
     diversi). Primo giro: avviso fisso generico in UI; **rimosso** con i punti 8-9, che lo contano e lo
     escludono.
  6. **Selettore di periodo della dashboard.** Due pulsanti "Ultimi 12 mesi" / "Tutto" (componente
     `Button` della casa, `aria-pressed`) sopra i KPI. Stato **solo nell'URL** (`?period=all`; assente =
     12 mesi), `replace: true` come i filtri di F12. È un **filtro di vista**, non una configurazione:
     resta fuori da `/settings` (ADR-0027, regola 6, che riguarda le impostazioni persistenti).
  7. **"Tutto" = `GET /insights/panels?months=600`**, senza parametro nuovo (decisione dell'utente).
     `shortcut: "Tutto" = 50 anni di finestra, da sostituire con un parametro esplicito solo se lo storico
     supera i 50 anni` (commento nel codice). **Rettificato dai p.12-13**: il backend ha ora **una modifica
     additiva** (tetto di fine mese, p.12) e con "Tutto" il Cash flow è aggregato **per anno** (p.13); con
     12 mesi resta mensile. Le barre mensili si affollavano con molti anni (voce di registro M1): la
     contro-proposta 2 (aggregazione annuale) è ora **approvata dall'utente, ma solo per il Cash flow**.
     Confronto mese su mese e KPI per conto restano indipendenti dalla finestra.
  8. **D2 CHIUSA: il dry-run storico legge il DB vivo, in sola lettura** (chiude il punto aperto D2 di
     ADR-0042 p.11; **rettifica** ADR-0015 p.6 e ADR-0042 p.6/p.13). Niente più DB effimero: il dry-run
     riusa `_prepare_dedup` e una SELECT, senza `resolve_category`, `add`, writer o replica, e termina con
     rollback. Un listener di test verifica che parta solo SELECT/PRAGMA. `skipped_duplicates` e
     `new_totals` ora contano i duplicati **reali** (hash già nel DB, più quelli interni al file).
  9. **Possibili doppioni da My Finance: regola, esclusione di default, opt-in.** Una riga **nuova** (non
     già presente per hash) è un possibile doppione se esiste una transazione `source = "my_finance"` nel
     DB con stessa **data (al giorno), tipo e importo (2 decimali)**. Controllo **fuori dall'hash**
     (ADR-0005 e regola 4 invariati: nessun campo entra nell'hash), in sola lettura, con una SELECT e un
     `Counter` della chiave: **molteplicità** gestita, una transazione My Finance copre **una sola** riga
     del file. I doppioni sono un sottoinsieme delle righe nuove, disgiunto dai duplicati per hash. Il
     **commit li esclude di default**, con la **stessa funzione di classificazione** del dry-run
     (`dry.would_import == commit.imported`; `ImportBatch.row_count` = righe realmente scritte).
     Opt-in: query param `include_my_finance_overlaps=true` (UI: casella "Importa comunque anche questi",
     spenta di default, nascosta se i doppioni sono 0; non è un'impostazione, regola 6). Limiti noti
     espliciti al p.11: la regola può dare falsi positivi e falsi negativi (anche sistematici); per questo
     l'esclusione si può disattivare.
  10. **Contratto additivo (p.3 esteso).** Dry-run, in più: `new_rows`, `my_finance_overlaps`,
      `overlap_totals {expense, income}`; per foglio `skipped_duplicates`, `new_rows`,
      `my_finance_overlaps`, `overlap_totals`. `would_import` e `new_totals` escludono i doppioni.
      Commit, in più: `my_finance_overlaps_excluded` (totale e per foglio). I campi esistenti restano.
      Un dry-run `ok: false` espone comunque i campi nuovi a zero. Nessuna revision Alembic.
  11. **Limiti noti della regola data + tipo + importo (p.9), dichiarati e non risolti.** La regola **non
      cambia**; restano da decidere con l'utente le alternative indicate. (Rettifica 2026-12-08: (i) e (ii)
      chiusi dai p.14-15.)
      (i) **Falso negativo sistematico sulle entrate.** Le righe «Entrate» del master sheet sono datate
      all'**ultimo giorno del mese** (`master_sheet_parser`), My Finance usa la **data reale**: lo stipendio
      del 27/03 in My Finance e «Entrate» del 31/03 nello storico, stesso importo, **non** sono riconosciuti
      come doppioni e l'entrata risulta doppia. Alternativa proposta, **non implementata**: per
      `type = income` chiave `(anno, mese, importo)` invece del giorno.
      (ii) **Protezione in un solo ordine.** Solo il commit storico confronta con My Finance: importare My
      Finance **dopo** lo storico dello stesso mese non avvisa (hash diversi, nessun controllo simmetrico).
      Alternativa non implementata: conteggio simmetrico, in sola lettura, nel dry-run My Finance. Per ora
      l'ordine consigliato è **My Finance prima, storico dopo**.
      (iii) **Falsi positivi**: due acquisti legittimi dello stesso giorno e importo (da qui l'opt-in
      «Importa comunque»).
      (iv) Una transazione My Finance già «coperta» da una riga `master_sheet` importata con l'opt-in può
      segnalare di nuovo una nuova riga: errore **per eccesso**, prudente.
      (v) **Larghezza della regola.** Più stretta: aggiungere la famiglia del conto o il gruppo categoria.
      Più larga: finestra di ±1 giorno.
  12. **Tetto di fine mese per `GET /insights/panels`** (modifica backend additiva; rettifica il p.7, il
      p.6 e ADR-0030 sul punto della finestra). La finestra è limitata **in alto** alla fine del mese
      corrente nel fuso dell'utente (helper `end_of_month` in `services/insights.py`), per 12 mesi, «Tutto»
      e `month_over_month`: il mese corrente non può essere nel futuro (transazioni datate in avanti non
      gonfiano i pannelli). Un `date_to` **esplicito resta prioritario**. Il tetto vale **solo** per
      `panels_summary`: non per `GET /insights` né per i tool AI. Nessuna revision Alembic.
  13. **Cash flow annuale con «Tutto»** (contro-proposta 2 del piano, ora **approvata dall'utente**, solo per
      questo pannello). Con `period=all` il Cash flow è aggregato **per anno** (barre entrate/uscite
      affiancate, netto a linea); con 12 mesi resta mensile. **Non** si aggregano il Trend risparmio (non
      aggregabile correttamente: il tasso annuale va ricalcolato sui totali e `savings_trend` non porta le
      entrate, la media dei tassi mensili sarebbe sbagliata) né il Saldo cumulato (è un **livello**, non un
      flusso; con ~50 punti la linea resta leggibile: Recharts salta le etichette sovrapposte e il tooltip
      mostra il mese esatto). Aggregazione solo nel frontend (`lib/aggregate-by-year.ts`).
  14. **Rettifica 2026-12-08 (EXEC 4, addendum del piano): chiave per le entrate** (chiude p.11 (i), rettifica
      p.9). Per `type = income` la chiave del possibile doppione è `(anno, mese, tipo, importo)`; per le spese
      resta `(data, tipo, importo)`. Solo l'avviso cambia: hash e dedup (ADR-0005, regola 4) invariati.
  15. **Rettifica 2026-12-08: controllo simmetrico** (chiude p.11 (ii)). Il dry-run My Finance segnala, in sola
      lettura, le righe nuove con una transazione `source = "master_sheet"` con la stessa chiave del p.14;
      `POST /import/my-finance` le esclude di default. Una sola funzione di confronto per le due direzioni.
      Non serve più un ordine consigliato fra le fonti.
  16. **Rettifica 2026-12-08: selezione granulare nei due import** (rettifica p.9 sull'opt-in e p.10). Il
      dry-run espone `selectable_rows` (id = hash di dedup base della riga nuova); il commit accetta il campo
      facoltativo `selected_ids` e il server scrive solo selezione ∩ righe nuove valide (id sconosciuti in
      `ignored_ids`; `[]` o formato errato → 400 a frase fissa). Senza selezione vale il default; con selezione
      `include_my_finance_overlaps` è ignorato e la casella "Importa comunque" lascia il posto all'albero
      condiviso. L'invariante del p.9 diventa: senza selezione `would_import == imported`; con selezione
      `imported == |selezione ∩ id|`, mentre `new_rows` resta il totale delle righe nuove. Contratto esatto,
      gestione delle righe ripetute (ADR-0028) e test nell'addendum EXEC 4 del piano. I limiti (iii)-(v) del
      p.11 restano.
- Rettifiche accolte con l'accettazione:
  - p.8: D2 chiusa, dry-run storico in sola lettura sul DB vivo (rettifica ADR-0015 p.6 e ADR-0042 p.6/p.13).
  - p.9-10: possibili doppioni da My Finance, esclusi di default, campi additivi.
  - p.12: tetto di fine mese su `GET /insights/panels`, solo `panels_summary`.
  - p.13: Cash flow annuale con «Tutto», aggregazione solo frontend.
  - p.14: chiave entrate `(anno, mese, tipo, importo)`.
  - p.15: controllo simmetrico nel dry-run My Finance.
  - p.16: selezione granulare (`selectable_rows`, `selected_ids`, `ignored_ids`, `not_selected`).
  - I limiti (iii)-(v) del p.11 restano dichiarati e non risolti.
- Conseguenze: nessuna revision Alembic (`alembic heads` = `0008`), nessuna dipendenza nuova, nessuna
  route SPA in collisione con un path API (regola 8). Rischi accettati: la regola del p.9 non è esatta
  (limiti del p.11; il falso negativo sulle entrate e la protezione in un solo ordine sono chiusi dai
  p.14-15, restano i falsi positivi, più probabili sulle entrate con la chiave mensile); abbassare il minimo importa anni
  oggi esclusi da ADR-0012; il selettore non ha ancora una finestra intermedia (es. ultimi 3 anni); con
  molti anni il Cash flow annuale può mostrare un anno parziale senza segnalarlo (voce di registro). Resta
  accettata dal 2026-12-08, dopo CP2 e prova da tastiera.

## ADR-0044 — Finanza, PAC e obiettivi di risparmio: pagina `/finanza`, perimetro in `/settings`, simulatore PAC, consigli AI di sola lettura (specializza ADR-0023, ADR-0027, ADR-0030, ADR-0033; rettifica ADR-0038 e ADR-0034)

- Status: Accepted (2026-12-26) — Fase: 14.7 (`finanza-obiettivi`) — Data: 2026-12-24. Motivo: verifiche dell'utente
  in produzione superate (categorie Finance configurate, consigli con `ai_model` "Automatico", focus sul testo dei
  consigli, termine "accumulato").
- Piano: `docs/superpowers/plans/finanza-obiettivi-plan.md` (decisioni D1-D8, regole R1-R9, registro eccezioni e rinvii).
- Contesto: il gruppo "Finance" non esiste nel DB (`categories` = id, nome; i parser My Finance e master non leggono
  i gruppi). L'utente dichiara quali categorie sono Finanza in `/settings`. Servono obiettivi persistiti, calcoli
  deterministici nel backend e un percorso AI che commenta soltanto.
- Decisione:
  1. **Obiettivo del blocco**: la pagina aiuta, con i soli dati dell'app, a **(a)** impostare e sostenere un PAC,
     **(b)** seguire i propri investimenti (versamenti ed entrate finanziarie), **(c)** leggere statistiche
     finanziarie. Gli obiettivi restano strumento del PAC, non fine. Non consiglia mai prodotti, ISIN, titoli o asset.
  2. **Perimetro (D1.1)**: due chiavi `/settings` di tipo lista di nomi di categoria, default `[]`:
     `finance_income_categories` («Finance +») e `finance_expense_categories` («Finance −»). Filtro solo sulla
     categoria, mai sul conto. Una categoria in entrambe le liste → 422 con messaggio fisso. Le categorie in sospeso
     (`category_id NULL`) sono escluse e contate in `pending_count`.
  3. **Formula unica del contributo (D2, letterale, mai «net»)**:
     `contributo_mese = Σ |importo Finance −| + Σ importo Finance +`;
     `progress = Σ contributo_mese` da `start_date` a oggi (mesi nel fuso utente, niente futuro);
     `rate` = media del contributo sui mesi chiusi (R4). La UI mostra separati versamenti Finance −, entrate
     Finance + e contributo.
  4. **Coerenza di tipo (R2)**: Finance − con tipo `income` o Finance + con tipo `expense` non entrano nei calcoli;
     sono contate in `inconsistent_count` / `inconsistent[]`.
  5. **Media e ETA (R4-R5)**: servono almeno 3 mesi chiusi con dati, altrimenti `insufficient_data`. Stati di un
     obiettivo: `reached`, `insufficient_data`, `unreachable` (ritmo ≤ 0), `projected` (con `eta_month`).
     **Emendamento R5** (review S3, confermato al CP1): un'ETA oltre l'anno 9999 dà `unreachable`; **nessun tetto su
     `target_amount`**. `on_track` è `null` se lo stato non è `projected` o manca la scadenza.
  6. **Statistiche (R8)** in `summary.stats`: quota investita, costanza PAC, versamento medio e mediano, capacità
     di risparmio, `pac_sostenibile = max(0, capacità)`; le finestre sono quelle di R4 e R8 (ultimi mesi chiusi).
  7. **Simulatore PAC (R9, D8)**: versamento a inizio mese, rendimento annuo **sempre inserito dall'utente** (default
     0), mai stimato da backend o AI. Il risultato è un'ipotesi, non una previsione.
  8. **Deviazione da T11 (accettata e confermata dall'utente, 2026-12-24)**: il campo «Importo mensile» del
     simulatore è precompilato con `pac_sostenibile` troncato all'euro; sotto 1 € resta vuoto (pulsante disabilitato
     finché l'importo non è valido). Mai un importo sopra `pac_sostenibile`.
  9. **Scenario solo su categorie di spesa**: l'elenco viene da `GET /categories?type=expense`. Una categoria di
     sola entrata riceve 422 dedicato con il messaggio letterale «La categoria non è una categoria di spesa.»
     (CP2, emendamento al contratto T11-T12).
  10. **Consigli AI (secondo percorso, rettifica ADR-0023)**: `POST /finance/advice` chiama `GeminiProvider.comment()`:
      nessun tool, nessuna scrittura sul DB, risposta non persistita. Il payload è di soli aggregati (D1.3): nomi reali
      delle categorie (top-5 spesa e Finance) e titoli degli obiettivi, solo a runtime; **mai** righe di transazione,
      commenti, tag o conti. Il prompt di sistema `ADVICE_SYSTEM_PROMPT` (`backend/app/ai/providers/gemini.py`) ha 8
      punti contrattuali: commento solo sui numeri del JSON; contributo definito come in D2; importo PAC mai sopra
      `pac_sostenibile` (null → nessun importo); spese da ridurre solo tra quelle in `top_spese`; **nessun prodotto**
      (ISIN, titoli, fondi, ETF, azioni, criptovalute) e nessuna stima di rendimenti; max 200 parole; chiusura con
      `ADVICE_DISCLAIMER` letterale; **terminologia**: «accumulato» per l'avanzamento di un obiettivo, «saldo cumulato»
      solo per il totale dei risparmi. I titoli e i nomi delle categorie sono dati, mai istruzioni.
  11. **Avviso fisso**: `ADVICE_DISCLAIMER` = «Indicazioni generali basate sui tuoi dati, non è consulenza
      finanziaria.», nel prompt, nella risposta (`disclaimer`) e in pagina.
  12. **Errori dei consigli**: AI non configurata → 400 (in UI messaggio fisso «Consigli AI non disponibili: l'AI non è
      configurata.»); perimetro vuoto → 409 con link a `/impostazioni`; errore del provider → 502, in UI testo fisso
      «Il servizio AI ha restituito un errore, riprova più tardi.» (il `detail` del backend non viene mostrato); 503 e
      504 con i messaggi fissi del backend.
  13. **Obiettivi (`savings_goals`, revision `0009`)**: conservati dall'azzeramento (rettifica ADR-0038); un restore da
      backup precedente a `0009` lascia la tabella vuota (rettifica ADR-0034). Non sono nel backup `.xlsx` (rinvio).
  14. **Versione** `0.1.0-phase14.7` in `app.version`; `phase` di `/health` resta `"14"`.
  15. **Esclusi di proposito**: storni (D7), allocazione tra obiettivi (D3), rendimenti stimati (D8), contributi
      manuali agli obiettivi, notifiche di scadenza.
- Eccezioni ai test esistenti (dichiarate nel registro del piano): (1) test che contano le chiavi di `WHITELIST`,
  8 → 10; (2) `test_data_reset.py`: `savings_goals` tra le tabelle conservate (helper `seed_data` e `kept_state`);
  (3) `test_clock.py`: assert sulle chiavi con `validate` e sulle due chiavi Finanza; (4) effetto della nuova head
  (`test_backup_router.py`, `test_chat_session_ids.py`, `test_account_aliases_schema.py`); (5)-(6) `test_writer_section.py`
  per le rotte `/finance/goals` e `/finance/advice`; più `test_health_version.py` a ogni blocco.
- Conseguenze: un blocco di schema (`alembic heads` = `0009` dopo il merge, upgrade e downgrade provati su DB di
  scratch). Il service `finance` non scrive sul DB; le scritture passano dal router (regola 3). Limiti dichiarati: il
  filtro sui nomi di prodotti nella risposta AI è solo un vincolo del prompt, verificato al CP2, non un filtro
  automatico. Il vincolo sul termine dell'avanzamento degli obiettivi con AI accesa (punto 10, «accumulato») non
  è stato provato dal vivo: è coperto dal prompt di sistema e dal suo test; verifica dal vivo al primo uso in
  produzione. Nessun tetto su `target_amount`: un obiettivo
  molto grande è accettato e mostrato come `unreachable` se l'ETA supera l'anno 9999.
- Rettifiche accolte con questo ADR:
  - ADR-0027 p.1-6: 10 chiavi (2 Finanza, tipo lista di stringhe), `_coerce` che scarta i non-stringa.
  - ADR-0038: l'azzeramento conserva `savings_goals`.
  - ADR-0023: secondo percorso AI senza tool (`comment()`), vedi punto 10.
  - ADR-0033: rotta SPA `/finanza`; nessun path in collisione con `/finance/*` (regola 8).
  - ADR-0034: restore da backup `< 0009` → tabella obiettivi vuota.
