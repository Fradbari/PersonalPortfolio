# Piano: blocco `storico-anni-dashboard` (0.1.0-phase14.5)

Stato: **T6 eseguito (EXEC 5), in attesa di review finale e merge.** **APPROVATO dall'utente il 2026-12-07** (risposte in §Domande, chiuse). Branch
`storico-anni-dashboard` da `master` (`5af558b` = `origin/master`, status pulito, produzione a
`0.1.0-phase14.4`): commit 1 = questo piano, commit 2 = etichetta 14.6 per `metabase-optional`
(CLAUDE.md, ARCHITECTURE.md, suo piano). Nessun push. Il codice parte da T1 in una nuova sessione.

Vincoli del blocco: file di ambiente e `secrets/` mai toccati; niente heredoc; subagenti senza Bash; DB vivo
mai (né letto né copiato); regola 9 (solo segnaposto `<anno>`, `<min>`, `<categoria>`, `<importo>`,
`<conteggio>`, `<file-backup>`; anni delle fixture inventati); nessuna dipendenza nuova; `alembic heads`
resta `0008`, altrimenti STOP.

## Contesto

### Problema 1 — "Anno minimo import storico" fa un "anno esatto"
Causa (verificata dall'utente, non rifatta): [imports.py](../../../backend/app/routers/imports.py) nel dry-run
(`import_historical_dry_run`) e nel commit (`import_historical_commit`) chiama
`parse_master_sheet_xlsx(..., sheet_name=str(min_year), sheet_year=min_year)`. Un file con il solo foglio
`<anno>` > `<min>` è rifiutato con "atteso il foglio «<min>»". L'etichetta in
[Settings.tsx](../../../frontend/src/pages/Settings.tsx) promette un minimo.

Fatti utili letti nel codice:
- [master_sheet_parser.py](../../../backend/app/ingestion/master_sheet_parser.py): `sheet_year` serve **solo**
  ai marcatori di mese (`Luglio`…); le righe-data usano l'anno della data stessa. Il parser è già
  per-foglio: nessuna modifica serve lì.
- `_ingest_master_sheet_rows` deduplica sull'intera lista di righe passata (dedup interno al file incluso,
  ADR-0005/ADR-0039); `_monthly_quadrature` lavora per `(anno, mese)`: concatenare le righe di più fogli
  funziona senza toccare dedup né quadratura.
- I dict delle righe passano per chiavi esplicite (`compute_hash_dedup`, costruttore `Transaction`): una chiave
  in più (`sheet`) non entra nell'hash né nel DB.
- Test esistenti: `tests/test_master_sheet_parser.py` ha già `_build_xlsx(sheet_title, rows)` con openpyxl in
  memoria; `tests/test_import_historical_dry_run.py` sostituisce `parse_master_sheet_xlsx` con monkeypatch.

### Problema 2 — dashboard limitata agli ultimi 12 mesi
- [Dashboard.tsx](../../../frontend/src/pages/Dashboard.tsx) chiama `GET /insights/panels` senza parametri.
- [routers/insights.py](../../../backend/app/routers/insights.py): `months: int = Query(default=12, ge=1, le=600)`
  più `date_from`/`date_to`/`account`. **Il backend accetta già un intervallo.**
- `panels_summary` ([services/insights.py](../../../backend/app/services/insights.py)): `date_from` assente →
  `resolve_window_start(months, now=clock.local_now(clock.user_tz(session)))`, primo giorno del mese
  `months-1` mesi fa nel fuso dell'utente (ADR-0040 T5). Un solo `monthly_trend` alimenta tre pannelli.

Pannelli **dipendenti dalla finestra** (`resolved_date_from`):
| Pannello | File | Nota |
|---|---|---|
| KPI (entrate, uscite, netto, tasso) | `KpiCards.tsx` | nessun sottotitolo oggi |
| Saldo cumulato | `CumulativeBalancePanel.tsx` | sottotitolo "· ultimi 12 mesi" hardcoded; con "Tutto" diventa il saldo da inizio storico |
| Cash flow mensile | `CashFlowPanel.tsx` | idem |
| Spesa per categoria (donut) | `CategoryDonutPanel.tsx` | idem |
| Trend risparmio | `SavingsTrendPanel.tsx` | idem |

Pannelli **indipendenti**:
- Confronto mese su mese (`MonthOverMonthPanel.tsx`): riceve `date_from` del chiamante, mai il default da
  `months`; resta sull'ultimo mese con dati e il precedente.
- Saldo per conto (`BalanceByAccountPanel.tsx`): `GET /insights`, già tutto lo storico.

## Decisioni proposte

### P1 — Alternative

**(a) Minimo vero.** Si leggono tutti i fogli il cui nome è un anno (4 cifre) `>= <min>`, ognuno con il proprio
`sheet_year`; righe concatenate in un solo passaggio di dedup e quadratura; riepilogo per foglio; KO solo se
nessun foglio valido; fogli-anno `< <min>` elencati come "ignorati".
- Pro: l'etichetta diventa vera; un file con più anni si importa in un colpo; nessun cambio a parser, dedup
  (ADR-0005 intatto: hash invariato, dedup anche tra fogli dello stesso file), quadratura e schema; contratto
  del dry-run solo **additivo** (ADR-0042 p.6 preservato).
- Contro: ~60 righe backend + UI per il riepilogo per foglio; più righe in un dry-run che non vede il DB vivo
  (D2): rifare il dry-run su un file già importato mostra tutto come "senza duplicati interni"; abbassare il
  minimo importa anni oggi esclusi da ADR-0012.

**(b) Solo chiarezza.** Etichetta "Anno del foglio da importare", requisiti e messaggio d'errore che elencano i
fogli trovati.
- Pro: ~15 righe; nessun cambio di comportamento.
- Contro: il caso d'uso resta impossibile senza cambiare l'impostazione a ogni anno; un file con più anni va
  importato in più giri cambiando l'impostazione fra uno e l'altro.

**Scelta: (a)** (decisa dall'utente). Costo basso perché parser, dedup e quadratura sono già per foglio/per
(anno, mese).

Dettaglio di (a):
- Helper `_parse_master_sheets(content, min_year)` in `imports.py`: `pd.ExcelFile(io.BytesIO(content),
  engine="openpyxl")` (pandas già presente) → `sheet_names`; foglio-anno = nome `strip()` di 4 cifre.
  Per ogni foglio-anno `>= min`: `parse_master_sheet_xlsx(xls, sheet_name=name, sheet_year=int(name))`
  (`pd.read_excel` accetta l'`ExcelFile`: workbook aperto una volta). Ogni riga, riga saltata e riferimento
  mensile riceve `sheet`. Fogli non-anno: ignorati in silenzio (ADR-0015: strumenti di compilazione).
- Un foglio-anno che non si legge → in `ignored_sheets` con motivo fisso "formato non riconosciuto"
  (eccezione solo nel log, regola 7); gli altri proseguono.
- Dry-run, campi **additivi**: `sheets: [{name, rows, would_import, totals, new_totals}]`,
  `ignored_sheets: [{name, reason}]` (reason: "anno precedente al minimo" | "formato non riconosciuto");
  `skipped_rows[].sheet`. KO (`ok: false`) se nessun foglio letto, con reason fissa "Nessun foglio con nome
  anno uguale o successivo a «<min>». Fogli trovati: …" (nomi dei fogli del file stesso: non secret, non path).
  I campi esistenti (`period`, `totals`, `new_totals`, `would_import`, `skipped_duplicates`,
  `monthly_quadrature`…) mantengono significato, ora sull'insieme dei fogli letti.
- **Commit storico**: stessa selezione dei fogli; **un solo `ImportBatch`** per file (come oggi); 400 con la
  stessa frase se nessun foglio valido; risposta additiva `sheets: [{name, imported, skipped_duplicates}]`,
  `ignored_sheets`. Dedup invariato: rifare il commit dà tutti duplicati.
- Impostazione: chiave `import_min_year` e variabile d'ambiente **invariate**; l'etichetta resta "Anno minimo
  import storico" (ora vera) + una riga di aiuto "Si importano i fogli con nome uguale o successivo a
  quest'anno".
- Storico anteriore al minimo (deciso dall'utente): **non si considera**. I fogli-anno `< <min>` restano
  ignorati; ADR-0012 **non cambia decisione**, solo note di rettifica sulla forma.
- **Avviso fisso** (deciso dall'utente) nella card del dry-run storico, nella card del commit e nel dialog del
  Commit: "Se gli stessi mesi sono già stati importati da My Finance, il dedup non li riconosce: verifica
  prima di confermare". Motivo: stessi mesi in master sheet e My Finance → hash diversi (conto `principale`
  contro conti reali, `category_raw` diverse) → doppio conteggio non visto dal dedup (voce di registro).

### P2 — Selettore "Ultimi 12 mesi" / "Tutto"
- Nella pagina, stato **solo nell'URL** (`useSearchParams`, `?period=all`; assente = 12 mesi, default di oggi),
  `replace: true` come i filtri di F12 ([Transactions.tsx](../../../frontend/src/pages/Transactions.tsx)).
  Perché non in `/impostazioni`: è un **filtro di vista**, non una configurazione (regola 6/ADR-0027 riguarda
  le impostazioni persistenti dell'app); nell'URL è condivisibile, sopravvive al reload, "indietro" funziona,
  e due schede possono mostrare finestre diverse.
- Controllo: due pulsanti `Button` con `aria-pressed` sopra i KPI (componenti della casa, nessun select nuovo).
- Backend: **nessun parametro nuovo** (deciso dall'utente). "Tutto" = `GET /insights/panels?months=600` (massimo
  già ammesso).
  `shortcut: "Tutto" = 50 anni di finestra, da sostituire con un parametro esplicito solo se lo storico supera
  i 50 anni` (commento nel codice). Contratto e fuso invariati. **Rettifica EXEC 3**: una modifica backend
  additiva, il tetto di fine mese della finestra (punto A, ADR-0043 p.12), che vale anche per
  `month_over_month`.
- `queryKey: ['insights', 'panels', period]`; i quattro pannelli con sottotitolo ricevono una prop
  `windowLabel` ("ultimi 12 mesi" | "tutto lo storico"); i KPI mostrano la finestra attiva tramite il
  selettore stesso.
- Prestazioni: `monthly_trend` e `category_breakdown` fanno `GROUP BY` mese in SQLite su poche migliaia di
  righe; senza `date_from` è una scansione completa comunque piccola. Aggregazione **mensile** anche con
  "Tutto" (~12 punti per anno, leggibile fino a qualche anno); aggregazione annuale inizialmente saltata
  (contro-proposta 2), **poi approvata dall'utente solo per il Cash flow con "Tutto"** (EXEC 3, punto B,
  ADR-0043 p.13); Trend risparmio e Saldo cumulato restano mensili.

## ADR
- **ADR-0043 (Proposed)**: (1) import storico su tutti i fogli-anno `>= import_min_year`, campi additivi
  `sheets`/`ignored_sheets`/`skipped_rows[].sheet`, un `ImportBatch` per file; (2) selettore di periodo della
  dashboard nell'URL, filtro di vista fuori da `/settings`, `months=600` per "Tutto".
- Note di rettifica: ADR-0012 (conseguenze: "tab pre-minimo non importati" → "fogli-anno sotto il minimo
  ignorati"; decisione sul minimo **invariata**), ADR-0015 (contesto "tab da
  considerare" e p.5 "year = sheet_year del foglio"), ADR-0042 p.6 (nuovi campi additivi; D2 resta aperta),
  ADR-0030 (sottotitoli dei pannelli finestrati non più fissi).

## Task
| # | Contenuto | File | Test | Righe stimate |
|---|---|---|---|---|
| T1 | `_parse_master_sheets` + dry-run e commit storico multi-foglio, campi additivi, KO/400 con fogli trovati | `imports.py` | nuovo `tests/test_import_historical_multi_year.py`, master sheet **multi-foglio generato da codice** (openpyxl in memoria, anni e importi inventati, es. `2091`-`2093`, `<categoria>` fittizie): solo foglio `> min` → ok (riproduzione del bug); fogli `< min` elencati in `ignored_sheets`; nessun foglio valido → `ok:false` con fogli trovati (dry-run) e 400 (commit); un foglio rotto fra due validi → ignorato con motivo fisso, gli altri letti; marcatore di mese datato con l'anno del **proprio** foglio; somma di `sheets[].totals` == `totals`; quadratura con mesi di due anni; commit scrive righe di entrambi gli anni in un solo `ImportBatch`; secondo commit → tutti duplicati; nessun testo d'eccezione nella risposta. Adeguare i test esistenti che sostituiscono il parser, se il file finto non ha fogli-anno | ~60 + ~180 test |
| T2 | UI Import storico: requisiti (fogli con nome anno `>=` minimo, gli altri ignorati), riepilogo per foglio, elenco fogli ignorati, righe saltate "foglio X, riga N"; **avviso fisso sovrapposizione My Finance** in card dry-run, card commit e dialog Commit; riga di aiuto in Impostazioni | `Import.tsx`, `ImportParts.tsx` (tipo `SkippedRow.sheet?`), `Settings.tsx` | build + lint; prova al CP1 | ~65 |
| **CP1** | **Utente dal browser** sullo stack di prova 8001: file sintetico con 3 fogli-anno (uno sotto il minimo) + un foglio non-anno; file con il solo foglio `> min`; file senza fogli validi; dry-run → commit → ripeti commit (tutti duplicati); avviso visibile nelle due card e nel dialog | | | |
| T3 | Selettore periodo nell'URL, `months=600` per "Tutto", `windowLabel` nei 4 pannelli | `Dashboard.tsx`, `CashFlowPanel.tsx`, `CategoryDonutPanel.tsx`, `CumulativeBalancePanel.tsx`, `SavingsTrendPanel.tsx` | backend: un test in `test_insights_panels.py` che `months=600` include una transazione di 3 anni fa e `months` assente no (se non già coperto); frontend build + lint | ~45 + ~20 test |
| **CP2** | **Utente dal browser**: DB sintetico con dati su più anni (caricati al CP1); default 12 mesi; "Tutto" cambia KPI e 4 pannelli, MoM e Saldo per conto invariati; reload e "indietro" mantengono la scelta; light e dark, 1280 px e 375 px | | | |
| T4 | ADR-0043 Proposed + note di rettifica (ADR-0012, ADR-0015, ADR-0030, ADR-0042) | `docs/DECISIONS.md` | — | ~50 |
| T5 | Debito 19 (incluso, perimetro esteso): segnaposto nella **versione corrente** di ADR-0015, contesto di ADR-0012 e ADR-0013, docstring di `master_sheet_parser.py` (nomi di file, fogli, anni, conteggi, categorie reali → `<file-backup>`, `<anno>`, `<conteggio>`, `<categoria>`); chiusura del debito 19 in ARCHITECTURE; storia già pubblicata **non** riscritta | `docs/DECISIONS.md`, `master_sheet_parser.py` (solo docstring), `docs/ARCHITECTURE.md` | grep con la denylist locale; pytest invariato | ~25 |
| T6 | Chiusura: `app.version` `0.1.0-phase14.5`, `phase` `"14"`; CLAUDE.md, ARCHITECTURE (stato, debito 19 se T5), `docs/USER_GUIDE.md` (sez. storico ~righe 110-112 e 488, dashboard ~428-431, impostazioni ~548), README se cita le stesse cose; review finale Opus | `main.py`, docs | suite completa | ~60 |

Totale stimato: ~170 righe di codice, ~200 di test, ~125 di documentazione.

## Gate (a fine T1, T3, T6)
- `pytest` verde (oggi 1115 + 2 skip, solo aumento); `alembic heads` = una riga, `0008` (altrimenti STOP).
- `npm run build` pulito; oxlint: solo il warning noto.
- `package.json`, lock e `requirements` invariati.
- Hook pre-commit + `.git/info/personal-denylist` passano; nessun dato reale in test, fixture, piano.
- Merge e deploy solo su istruzione dell'utente.

## Verifica (CP1, CP2, curl)
**Mai `localhost:8000`: è la produzione.** Stack di prova:
- backend sulla **porta 8001**, tag immagine proprio (`:latest` invariata);
- volumi e `/secrets` sotto la scratch; **DB sintetico**: vuoto, portato a `0008` dall'avvio, popolato solo con
  il file sintetico del CP1 (commit storico) e qualche `POST /transactions` inventata. **Mai una copia del DB
  vivo**;
- prima di `up`: porta 8001 libera, volumi sulla scratch; dopo `up`: solo i booleani "provider AI configurato"
  e "token Drive presente", senza valori.
- File `.xlsx` sintetici generati da uno script nella scratch (openpyxl), mai nel repo salvo le fixture dei
  test. Esempio: `curl -F file=@<file-sintetico>.xlsx localhost:8001/import/historical/dry-run`;
  `curl "localhost:8001/insights/panels?months=600"`.

## Registro dei rinvii
- **Sovrapposizione master sheet / My Finance**: stessi mesi importati da entrambe le fonti non sono visti dal
  dedup (conto e `category_raw` diversi → hash diversi) → doppio conteggio. Mitigazione iniziale: avviso fisso
  in UI (T2). **Superata (punto C, ADR-0043 p.9)**: controllo in sola lettura (data + tipo + importo contro le
  transazioni My Finance), esclusione di default nel commit, opt-in `include_my_finance_overlaps`; l'avviso
  generico è stato rimosso.
- **D2** (dry-run storico sul DB vivo) **chiusa** (punto C, ADR-0043 p.8): il dry-run legge il DB vivo in sola
  lettura; `skipped_duplicates` e `new_totals` contano i duplicati reali.
- Test runner frontend: assente (nessun vitest); la logica UI si verifica a CP1/CP2.
- Debito 19, parte "storia già pubblicata": non si riscrive (decisione dell'utente).
- Debito 13 e Blocco 3: fuori perimetro.
- **Review T1 (Opus, 2026-12-07): C=0, I=1 (corretto, `909126c`), M=6 rinviati**:
  - M1 somme per foglio arrotondate al centesimo: la loro somma può differire da `totals` di ±0.01. Esito EXEC 5: rinviato (scarto ±0,01 solo cosmetico).
  - M2 tutti i fogli-anno validi rotti: il KO dice «nessun foglio» ma i fogli ci sono; il commit non espone `ignored_sheets`. Esito EXEC 5: rinviato (solo se tutti i fogli-anno sono rotti, caso raro; il messaggio resta corretto sul KO).
  - M3 commit con 0 righe valide crea un batch con `row_count=0` mentre il dry-run dà KO. Esito EXEC 5: rinviato (la UI impedisce il commit a zero righe).
  - M4 elenco «Fogli trovati» senza troncamento (può essere vuoto o molto lungo). Esito EXEC 5: rinviato (elenco fogli lungo: caso raro).
  - M5 quadratura in ordine di workbook: lo stesso (anno, mese) può comparire due volte. Esito EXEC 5: rinviato (stesso mese due volte nello stesso file: caso raro).
  - M6 test mancanti: nomi con spazi, cifre non ASCII, chiusura di `ExcelFile`, dettaglio del commit su non-xlsx, sentinella più stretta sul testo d'eccezione. Esito EXEC 5: rinviato (test di robustezza senza difetto noto).
  - Note: `row_number` non è più univoco nel file (c'è `sheet`); il type hint del parser dice ancora `str | BinaryIO`.
- **Review T3 (Opus, sola lettura, 2026-12-07): C=0, I=0, M=6 rinviati** (default invariato, URL valido/non valido,
  MoM e Saldo per conto invariati, accessibilità del selettore: tutti OK):
  - M1 barre del cash flow poco leggibili con molti anni (10 anni = 240 barre; a 375 px quasi invisibili, resta la linea
    Netto; etichette dell'asse X ok): da giudicare al CP2, eventuale contro-proposta 2 (aggregazione annuale).
  - M2 nessun `placeholderData`: al cambio periodo la griglia si smonta («Caricamento...») e MoM perde lo stato «Mostra
    tutte». Con `keepPreviousData` servirebbe `isPlaceholderData` per non anticipare `windowLabel`.
  - M3 commenti obsoleti: intestazione di `CumulativeBalancePanel.tsx` («NON tutto lo storico») e di `Dashboard.tsx`
    («all-time vs finestrato»).
  - M4 il commento del test `months=600` cita «months=12 esplicito» ma non lo verifica; facoltativo: assert che
    `month_over_month` sia uguale fra 600 e default.
  - M5 un `period` non valido (`ALL`, vuoto) resta nell'URL fino al primo click (cosmetico).
  - M6 `setPeriod(value: string)` più largo del necessario.
  - Esiti EXEC 5: M1 SUPERATO (cash flow annuale con «Tutto», EXEC 3 B); M2–M6 rinviati (M2 `placeholderData`,
    M3 commenti obsoleti, M4 assert facoltativo, M5 `period` non valido, M6 tipo di `setPeriod`: cosmetici).
- **EXEC 3**: A tetto fine mese, B cash flow annuale con Tutto, C D2 chiusa. Esiti della review Opus: 0 Critical,
  4 Important corretti (dominio Y, documentazione, limiti della regola documentati in ADR-0043 p.11). Minor
  rinviati: anno parziale non segnalato nel grafico annuale; comando/testo UI «Esclusi perché già presenti» che
  afferma certezza (dicitura voluta dall'utente); `ImportBatch.row_count=0` su commit diretto con soli doppioni
  (la UI lo impedisce); commento `test_writer_section.py:398` senza la motivazione nuova.
  - Esiti EXEC 5: anno parziale non segnalato → rinviato; «Esclusi perché già presenti» → CHIUSO (dicitura mantenuta
    su scelta dell'utente); `row_count=0` su commit con soli doppioni → rinviato (la UI lo impedisce); commento
    `test_writer_section.py:398` → CHIUSO.
- **Eccezioni dichiarate (EXEC 1)**: test esistenti modificati per la nuova lettura multi-foglio
  (`test_import_accounts.py`, `test_writer_section.py`, `test_import_historical_dry_run.py`,
  `test_import_error_messages.py`) + fixture `fake_master_workbook` in `conftest.py`; etichetta «14.6» al titolo
  del piano `metabase-optional` (solo etichetta).
- **Review EXEC 4 M1**: docstring `backend/app/routers/imports.py` (riga 12, non 10-13/424) e commento `frontend/src/pages/Import.tsx` (riga 490, non 477-479) parlano ancora di «stessa data» / «transazione My Finance»: allineare alla chiave del p.14 e al controllo simmetrico del p.15. Esito EXEC 5: CHIUSO (docstring e commento allineati).
- **Review EXEC 4 M2**: limite di 1 MB dei campi form Starlette: con ~15.000 id selezionati il commit risponde 400 con testo Starlette (non fisso; ~600 righe vanno bene). Shortcut dichiarato, da chiudere con un limite di campo esplicito o un upload separato. Esito EXEC 5: CHIUSO (risposta 400 con frase fissa italiana, `main.py`; limite di 1 MB invariato).
- **Review EXEC 4 M3**: arrotondamento: la UI somma importi già arrotondati a 2 decimali, con importi convertiti può comparire uno scarto di 0,01 rispetto al totale del server. Esito EXEC 5: rinviato (scarto di 0,01 solo cosmetico).
- **Review EXEC 4 M4**: l'albero non ha role `tree`/`treeitem`/`group`, non ha `tabindex` mobile (2 tab stop per gruppo) e non gestisce ArrowLeft/Home/End. La guida dichiara già che le frecce non sono supportate. Esito EXEC 5: CHIUSO (role ARIA, roving tabindex, frecce/Home/Fine; guida corretta).
- **Review EXEC 4 M5**: Invio su una foglia spunta la casella (serve `preventDefault`); target della checkbox 16 px sotto i 24 px di WCAG 2.5.8. Esito EXEC 5: CHIUSO (Invio non spunta più la casella; aree 24 px).
- **Review EXEC 4 M6**: l'etichetta «Apri/Chiudi…» è ridondante con `aria-expanded`; il badge «possibile doppione» viene letto due volte (va `aria-hidden`). Esito EXEC 5: CHIUSO (etichetta rimossa, badge con `aria-hidden`).
- **Review EXEC 4 M8**: manca il test della finestra dicembre→gennaio con seme al 1 gennaio e del rollback del dry-run se `_classify_rows` solleva. Esito EXEC 5: rinviato (test di copertura, nessun difetto noto).
- **Review EXEC 4 M9**: la risposta del commit con selezione non conta le righe nuove non selezionate; da aggiungere come campo additivo `not_selected` (non ancora documentato nella guida). Esito EXEC 5: CHIUSO (campo `not_selected` implementato e documentato in guida).
- **Review EXEC 4 M10**: il piano chiedeva l'etichetta «storico» per My Finance; codice e guida usano «master sheet». Piano allineato alla guida (addendum C). Esito EXEC 5: CHIUSO.
- **Voce aggiuntiva: ADR-0043** resta `Proposed` fino a merge e decisione dell'utente. Esito EXEC 5: rinviato (stato dell'ADR non cambiato in questo blocco).
- **Voce aggiuntiva: pulsante «Nessuna»** nell'albero di selezione: tenuto e documentato in guida. Esito EXEC 5: CHIUSO (decisione mantenuta).
- **Voce aggiuntiva: fixture `import_env`** in `conftest.py` registra l'handler di eccezioni di `app.main` (eccezione dichiarata alla regola «nessun codice toccato», solo `conftest.py`). Esito EXEC 5: CHIUSO come eccezione dichiarata.
- **Review finale EXEC 5 (Opus, sola lettura, 2026-12-08): C=0, I=0, M=5.** File letti per intero: imports.py, SelectionTree.tsx, selection-tree.ts, Import.tsx, aggregate-by-year.ts, CashFlowPanel.tsx e i quattro file di test nuovi. Esito: m1 CHIUSO (avviso storico in Import.tsx: «stessa data (per le entrate: stesso mese)»); m2 CHIUSO (`not_selected` mostrato nell'esito del commit, tipi aggiunti); m3 CHIUSO (`get_effective(..., session=session)` anche nel dry-run storico); m4 CHIUSO (`aria-live` solo sul contatore «Selezionate X di Y»); m5 rinviato (dopo un nuovo dry-run il focus può finire su body se il nodo attivo sparisce; raro, il pulsante di avvio sta fuori dall'albero). Nota: la nota del 2026-12-07 in ADR-0015 cita ancora la chiave «stessa data, tipo e importo»: superata da ADR-0043 p.14, ADR passati non si riscrivono.

## Saltato di proposito
- Nessuna modifica a `master_sheet_parser.py` (salvo docstring se T5 esteso): è già per foglio.
- Nessun rename di `import_min_year` né della variabile d'ambiente.
- Nessun `ImportBatch` per foglio: uno per file, come oggi.
- Fogli non-anno non elencati negli ignorati (sono strumenti di compilazione, ADR-0015).
- Nessun parametro backend nuovo per la dashboard (solo il tetto di fine mese, EXEC 3); nessuna aggregazione
  annuale **salvo il Cash flow con "Tutto"** (EXEC 3); nessun selettore anno/intervallo libero (solo 12 mesi /
  Tutto).
- Nessun cambio a Metabase, replica, schema.

## Contro-proposte
1. "Tutto" con parametro esplicito `period=12m|all` invece di `months=600`: ~5 righe backend + 2 test, niente
   numero magico, ma due manopole (`months` e `period`) sullo stesso endpoint.
2. Aggregazione annuale automatica per cash flow e trend sopra i 36 mesi: solo se il CP2 mostra barre
   illeggibili. **APPROVATA dall'utente (EXEC 3), solo per il Cash flow con "Tutto"** (annuale, netto a
   linea); Trend risparmio (non aggregabile: il tasso annuale va ricalcolato sui totali) e Saldo cumulato
   (è un livello) restano mensili.

## Numerazione e ordine rispetto a `metabase-optional` (deciso dall'utente: opzione A)
Prima questo blocco = **14.5** (`0.1.0-phase14.5`), poi `metabase-optional` = **14.6** (sola etichetta: quel
piano non cambia `app.version` né `phase`). Riferimenti "14.5" del Blocco 3 aggiornati in CLAUDE.md,
ARCHITECTURE.md e nel suo piano, commit separato in questa sessione di PLAN.

## Domande (chiuse il 2026-12-07)
1. Problema 1 → **(a) minimo vero**, come da dettaglio.
2. Storico anteriore al minimo → **non si considera**; fogli sotto il minimo ignorati; ADR-0012 solo note di
   rettifica. Avviso fisso sovrapposizione My Finance in dry-run, commit e dialog; voce di registro.
3. "Tutto" → **`months=600`**, backend invariato, commento `shortcut:`; selettore nell'URL.
4. Numerazione → **opzione A**: questo blocco 14.5, `metabase-optional` 14.6.
5. Debito 19 → **incluso** (T5), perimetro esteso: ADR-0015, ADR-0012 e ADR-0013 (contesto), docstring di
   `master_sheet_parser.py`. Solo versione corrente, storia pubblicata non riscritta.

## Addendum EXEC 4 (2026-12-08) — doppioni tra fonti e selezione granulare (ADR-0043 p.14-16)
Chiude i limiti (i) e (ii) di ADR-0043 p.11. **Fuori dall'hash**: `compute_hash_dedup`, `_split_new_duplicates`,
`_find_existing_hashes` e il confronto sull'hash **base** (regola 4, ADR-0005, ADR-0028) non cambiano. Nessuna
revision Alembic, nessuna dipendenza nuova (il campo form usa `python-multipart`, già richiesto da `UploadFile`).

**A — Chiave del possibile doppione.** Helper `_overlap_key(date, type, amount)`: `income` →
`(anno, mese, "income", round(amount, 2))`; `expense` → `(date.date(), "expense", round(amount, 2))`. Vale solo
per l'avviso. `_split_my_finance_overlaps` diventa `_split_cross_source_overlaps(session, rows, other_source)`:
una SELECT su `Transaction.source == other_source` dal **primo giorno del mese** della data minima al primo giorno
del mese **successivo** alla massima (le entrate del master sheet stanno a fine mese, quelle My Finance no),
`Counter` e molteplicità invariati (una transazione copre una sola riga).

**B — Controllo simmetrico.** Nuova `_classify_my_finance_rows(session, rows)`, solo lettura, con le stesse chiavi
di `_classify_historical_rows` (`canonical_by_raw`, `new_rows`, `skipped_duplicates`, `overlaps`, `to_import`,
`excluded_overlaps`), con `other_source = "master_sheet"`; lo storico passa `"my_finance"`. Usata da
`import_my_finance_dry_run` e da `_import_my_finance_rows` (non possono divergere). Il dry-run resta come ADR-0042
p.1: solo SELECT/PRAGMA, mai `add`, `resolve_category`, `get_or_create_account`, writer, replica; la SELECT nuova
parte prima di ogni oggetto in sessione, quindi l'autoflush non ha nulla da scrivere (il test lo verifica dagli
statement). `POST /import/my-finance`: possibili doppioni **esclusi di default**.

**C — Contratto (identico nei due import salvo dove indicato).**
- Dry-run, campo additivo `selectable_rows: [{id, date, type, amount, category, overlap}]`: una voce per ogni riga
  **nuova per hash** (possibili doppioni compresi), ordinate per `date` e poi ordine del file; `id` = hash di dedup
  del nome raw già calcolato (`_raw_row_hash`), `date` = `"YYYY-MM-DD"`, `amount` a 2 decimali, `category` =
  `category_raw`, `overlap: bool`. `[]` se `ok: false`.
- Dry-run My Finance, in più: `rows.overlaps`, `rows.would_import` (= `rows.new - rows.overlaps`),
  `overlap_totals {expense, income}`. `rows.new` invariato (nuove per hash); `new_totals` e
  `unmapped_categories_count` sulle righe di `would_import` (ADR-0042 p.5: "righe che l'import aggiungerebbe").
- Commit (`/import/my-finance` e `/import/historical/commit`): campo multipart facoltativo `selected_ids` = stringa
  JSON, array di stringhe. Assente → classificazione di default (storico: come oggi, `include_my_finance_overlaps`
  compreso; My Finance: nuove meno doppioni). Non un array di stringhe → 400 `"Selezione non valida."`; `[]` → 400
  `"Nessuna transazione selezionata."`. Entrambi **prima** di `maintenance.writer` e di ogni `ImportBatch`; mai
  testo d'eccezione. Altrimenti `S = set(ids)`: il server rilegge il file, riclassifica e scrive le righe nuove con
  `id ∈ S` (doppioni selezionati compresi); `include_my_finance_overlaps` è ignorato.
- Risposta commit, additivi: `ignored_ids` (id di `S` che non sono righe nuove valide: sconosciuti, già presenti nel
  frattempo, con suffisso `#n`; 0 senza selezione). My Finance: `master_sheet_overlaps_excluded`. Storico:
  `my_finance_overlaps_excluded` (totale e per foglio) = doppioni non scritti, anche con selezione; `sheets[].imported`
  = righe scritte per foglio.
- Helper: `_parse_selected_ids(raw) -> set[str] | None` (400 a frase fissa), `_apply_selection(classified, ids)`,
  `_selectable_rows(classified)`.

**Invarianti.** Senza selezione: storico `would_import == imported` (invariato), My Finance
`rows.would_import == imported` (prima `rows.new`). Con selezione e DB invariato fra dry-run e commit:
`imported == |S ∩ ids(selectable_rows)|` e `imported + ignored_ids == |S|`; `new_rows` / `rows.new` restano il
**totale** delle righe nuove (`== len(selectable_rows)`); i conteggi dei doppioni == voci con `overlap: true`;
`ImportBatch.row_count == imported`. Selezione valida ma intersezione vuota: 200, `imported: 0`, batch a
`row_count=0` (come il minore già a registro).

**Id ripetuti e `#n` (ADR-0028).** Gli importer non generano mai suffissi: l'id è sempre l'hash **base**. Due righe
identiche nel file hanno lo stesso hash: la seconda è un duplicato interno (`_split_new_duplicates`), conta in
`skipped_duplicates` e **non** compare in `selectable_rows`, che quindi ha id unici per costruzione. Una ripetizione
voluta si registra dopo con l'inserimento manuale (`#n`). Un id con `#n` inviato dal client finisce in `ignored_ids`.

**UI.** Un solo componente condiviso `components/import/SelectionTree.tsx` + logica pura `lib/selection-tree.ts`
(raggruppamento, stato tri-stato, conteggi e totali), nessuna libreria. Albero Anno > Mese > Giorno > transazioni,
livelli chiusi di default e figli montati solo se aperti (~600 righe). Checkbox `role="checkbox"` con
`aria-checked` `true|false|"mixed"`, Spazio per spuntare, pulsante di apertura con `aria-expanded`, etichetta
per ogni livello (es. "Seleziona marzo 2091, <conteggio> transazioni"). Default a ogni dry-run: righe nuove
selezionate, doppioni no; etichetta "possibili doppioni da <fonte>: esclusi dalla selezione" (`<fonte>` = "My
Finance" nello storico, "master sheet" in My Finance). Scorciatoie Tutto / Solo spese / Solo entrate: sostituiscono la
selezione e **non** includono mai i doppioni; la casella di un gruppo agisce su tutti i discendenti, doppioni
compresi (scelta esplicita; il contatore dei doppioni selezionati la rende visibile). Sempre visibili: selezionate
`N` di `M`, totale uscite e entrate selezionate, doppioni selezionati. Import/Commit disabilitato con selezione
vuota. La UI invia sempre `selected_ids`; la casella "Importa comunque anche questi" è rimossa.

**File.** `backend/app/routers/imports.py`; `backend/tests/conftest.py` (`import_env.post(..., form=None)`);
`frontend/src/lib/api.ts` (`uploadFile(path, file, fields?)`); `frontend/src/lib/selection-tree.ts` e
`frontend/src/components/import/SelectionTree.tsx` (nuovi); `frontend/src/pages/Import.tsx`,
`ImportParts.tsx` (tipo `SelectableRow`); `docs/DECISIONS.md`; `docs/USER_GUIDE.md` alla chiusura.

**Test** (anni e importi inventati, es. `2091`; solo segnaposto nei commenti):
- `test_import_historical_overlaps.py` (esteso): entrata a fine mese nel master e giorno 10 in My Finance, stesso
  importo → doppione; entrata di un altro mese → no; spesa di un altro giorno → no (chiave invariata); molteplicità
  sulle entrate; finestra estesa al mese (My Finance al giorno 1, file solo a fine mese); hash scritto ==
  `compute_hash_dedup` dei campi (ADR-0005 invariato).
- `test_import_my_finance_overlaps.py` (nuovo): dry-run segnala spesa stesso giorno e entrata stesso mese da
  `master_sheet`; solo SELECT/PRAGMA dagli statement, writer, replica, `resolve_category`, `get_or_create_account`
  mai chiamati, conteggi tabelle invariati; commit esclude i doppioni di default (`master_sheet_overlaps_excluded`,
  `row_count`); `rows.would_import == imported`; riga già presente per hash non è anche doppione; doppioni trovati
  in **entrambi gli ordini** di import (parametrizzato).
- `test_import_selection.py` (nuovo, parametrizzato sui due import): `selectable_rows` una per riga nuova, id ==
  `_raw_row_hash`, unici, stabili fra due dry-run, `overlap` coerente coi conteggi, `[]` su KO; due righe identiche
  → un solo id; sottoinsieme → scritto solo quello; id di un doppione selezionato → scritto, anche senza
  `include_my_finance_overlaps`; id sconosciuto, con `#2`, di riga già presente → `ignored_ids`; id ripetuti contati
  una volta; selezione assente == comportamento di default; `[]` e JSON malformato → 400 a frase fissa, nessun
  `ImportBatch`, nessuno statement di scrittura, nessun testo d'eccezione; secondo commit con la stessa selezione →
  `imported: 0`, tutto in `ignored_ids`.
- `test_import_my_finance_dry_run.py`: adeguare dove il contratto si estende (campi additivi, `rows.new` invariato).
- Frontend: build + lint; albero, tastiera, tri-stato e default verificati dall'utente al CP.
