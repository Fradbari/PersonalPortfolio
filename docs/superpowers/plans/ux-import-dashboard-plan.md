# Piano: blocco `ux-import-dashboard` (0.1.0-phase14.4)

Stato: **approvato dall'utente il 2026-12-06** (decisioni A, D1-D4 e ordine sotto). Branch
`ux-import-dashboard` da `master` (`2a1d10d`): commit 1 = correzione di `.github/copilot-instructions.md`
(T0), commit 2 = questo piano. Il codice parte da T1 in una nuova sessione.

## Contesto
- Il pannello "Confronto mese su mese" ([MonthOverMonthPanel.tsx](../../../frontend/src/components/dashboard/MonthOverMonthPanel.tsx))
  ha barre affiancate senza nomi di categoria (asse X nascosto), delta in una lista separata con scroll,
  colori `chartColors[2]`/`[6]` senza significato (il verde del mese precedente sembra "bene").
  Illeggibile con molte categorie.
- [Import.tsx](../../../frontend/src/pages/Import.tsx): JSON grezzo (debito 14), nessun test del file
  My Finance, errori di dry-run e commit storico mai mostrati, commit storico senza conferma.
- Il backend ha già quanto serve per il dedup in sola lettura: `_prepare_dedup` in
  [imports.py](../../../backend/app/routers/imports.py) (`resolve_account_name`, `account_name_family`,
  `_find_existing_hashes` fanno solo SELECT). **Non** lo è `resolve_category` (crea `CategoryPending` e fa
  flush): il dry-run non la chiama.
- Schema DB: nessun cambio, `alembic heads` resta `0008`.

## Decisioni

### A — Confronto mese su mese (decisa: alternativa 2)
Alternative valutate:
1. **Barre orizzontali (Recharts `layout="vertical"`)**, ordinate per spesa, due barre per categoria,
   delta come etichetta a destra. Pro: resta un grafico, confronto visivo immediato. Contro: 4 numeri per
   riga non entrano nelle etichette Recharts; nomi lunghi tagliati; illeggibile a 375 px; altezza che
   cresce con le categorie.
2. **Tabella con mini-barre (HTML + Tailwind, niente Recharts)**: colonne Categoria · Mese corrente
   (importo + mini-barra) · Mese precedente (importo + mini-barra) · Δ € · Δ %. Pro: i 4 numeri leggibili
   a colpo d'occhio, tabella vera (accessibile), su mobile le mini-barre spariscono sotto `sm`, nessuno
   scroll separato. Contro: meno "grafico"; larghezza delle barre calcolata a mano.

**Scelta: 2.** Regole:
- Ordine per `max(corrente, precedente)` decrescente.
- **Top 8 + "Altre categorie (n)"** come ultima riga aggregata (delta calcolato sulle somme); etichetta
  diversa da una possibile categoria reale "Altro". Pulsante "Mostra tutte (n)" / "Mostra meno".
- Zeri: precedente 0 e corrente > 0 → **"nuova"** (badge, tono neutro); corrente 0 e precedente > 0 →
  **"−100%"** (spesa azzerata, tono positivo). "n/d" sparisce. Il backend dà già `delta_pct = null` per
  precedente 0: il frontend distingue i casi, **nessun cambio di contratto**.
- Δ € calcolata nel frontend (`current − previous`).
- Colori: aumento di spesa `text-destructive`, calo `text-success`, zero `text-muted-foreground`;
  mini-barre corrente/precedente da `chartColors` di `frontend/src/lib/chart-config.ts` (token del tema,
  light e dark). Legenda testuale sopra la tabella.
- Logica pura in `frontend/src/lib/month-over-month.ts` (`buildMomRows(data, topN)`); il componente è solo vista.

### B — Test import My Finance
- Nuovo `POST /import/my-finance/dry-run` (multipart, stesso input di `/import/my-finance`).
  **Contratto API nuovo → ADR-0042 (Proposed).**
- **Lettura del DB live in sola lettura: sì.** Senza le righe esistenti e senza `account_aliases`
  (famiglia di hash, ADR-0039) "nuove/già presenti" non è calcolabile; un DB effimero darebbe sempre 0
  duplicati. Garanzie: solo `_prepare_dedup` + SELECT; nessuna `resolve_category`, nessun
  `get_or_create_account`, nessun `session.add`; `session.rollback()` in `finally`; nessun
  `maintenance.writer` (non scrive) e nessun refresh della replica. Il risultato è una fotografia: l'import
  reale resta l'autorità (un merge di conti nel frattempo può cambiarlo; la UI lo dice).
- Helper puro condiviso `_split_new_duplicates(rows, family_hashes, existing_hashes)` (comprende il dedup
  interno al file, `existing_hashes.add(row_hash)`), usato **anche** da `_import_my_finance_rows`: dry-run e
  import non possono divergere.
- Validazione leggibile nel parser: `validate_my_finance_xlsx(file) -> list[str]` in
  `backend/app/ingestion/my_finance_parser.py`: `.xlsx` leggibile, fogli `Spese` ed `Entrate` presenti, in
  riga 2 le colonne `Data e ora`, `Categoria`, `Conto`, `Importo in valuta predefinita`. Motivi in
  italiano. Usata anche dall'import reale (400 con messaggio chiaro).
- Risposta (sempre 200 per gli esiti del file; KO non è un errore HTTP):
  `{ ok, reasons[], warnings[], months[], month|null, totals:{expense,income}, new_totals:{expense,income},
  rows:{valid,new,duplicates,invalid}, unmapped_categories_count }`.
  KO se: file illeggibile, fogli o colonne mancanti, 0 righe valide. **Più mesi → `warnings`, non KO (D1).**
  Nessun path, nessun secret (regola 7).

### C — Import storico (master sheet)
- `POST /import/historical/dry-run`: campi **additivi** `ok`, `reasons[]`, `period:{from,to}`,
  `totals:{expense,income}`; parse fallito → 200 `ok:false` con motivo (oggi 400 grezzo). **Resta su DB
  effimero (ADR-0015 p.6)**: i duplicati sono solo quelli interni al file, e la UI lo dice.
- Commit: conferma a 2 passi **solo in UI** (AlertDialog come la Zona pericolosa di
  `frontend/src/pages/Backup.tsx`: Annulla / Conferma, riepilogo dentro: periodo, righe, spese, entrate).
  Backend invariato: il commit non è distruttivo e il dedup protegge (ADR-0015 p.6). Abilitato solo dopo
  un dry-run `ok` sullo stesso file.
- **Import My Finance reale con conferma (D4)**: "Importa" si abilita solo dopo un Test OK sullo stesso
  file; il dialog mostra mese, righe nuove, spese ed entrate nuove.

### D/E — Debito 14 ed errori
- Niente `JSON.stringify` a vista: riepiloghi in card; righe saltate e quadratura mensile in `<details>`
  con `whitespace-pre-wrap break-words` (quadratura come tabellina).
- Ogni mutation (test, import, dry-run, commit) mostra l'errore in chiaro (`ApiError.message` = `detail`),
  `role="alert"` + `scrollIntoView({ block: 'nearest' })` come in Backup.
- Per ogni sezione un riquadro "Requisiti del file" (testo semplice, nessun dato reale).

## Task
| # | Contenuto | File | Test | Righe stimate |
|---|---|---|---|---|
| T0 | Correzione di copilot-instructions: il controllo `git grep -i patrimon -- backend frontend/src` = 0 vale per il codice; la riga del divieto resta. Poi commit del piano | `.github/copilot-instructions.md`, piano | grep | ~2 |
| T1 | `validate_my_finance_xlsx` + uso in `/import/my-finance` | `my_finance_parser.py`, `imports.py` | `tests/test_my_finance_validation.py`: foglio mancante, colonna mancante, file non xlsx, file valido; xlsx sintetici generati da codice (openpyxl), dati inventati | ~50 + ~80 test |
| T2 | `POST /import/my-finance/dry-run` + `_split_new_duplicates` condiviso | `imports.py` | `tests/test_import_my_finance_dry_run.py`: **nessuna scrittura** (conteggi di transactions, category_pending, accounts, import_batches invariati; **nessuna `CategoryPending` nuova** con una categoria non mappata nel file; **replica non aggiornata**: `refresh_replica_best_effort` non chiamata, verificato con monkeypatch); new/duplicates su DB seminato; famiglia alias (conto unito); duplicato interno al file; dry-run.new == import.imported subito dopo; KO con motivi; più mesi → warning; nessun path nella risposta; `SPA_ROUTES` senza collisione | ~90 + ~200 test |
| T3 | Dry-run storico arricchito (`ok`, `reasons`, `period`, `totals`; parse KO → 200) | `imports.py` | estensione dei test storici + nuovi casi; i campi esistenti restano invariati | ~40 + ~80 test |
| T4 | ADR-0042 Proposed (endpoint nuovo, campi additivi, dry-run My Finance che legge il DB live in sola lettura; **D2 citata come punto aperto, non decisa**) + note di rettifica ad ADR-0015 p.6, ADR-0030 p.5, ADR-0013 | `docs/DECISIONS.md` | — | ~50 |
| T5 | Pannello MoM a tabella con mini-barre, top 8 + Altre categorie, regole sugli zeri | `lib/month-over-month.ts`, `MonthOverMonthPanel.tsx` | `npm run build` + lint; casi limite al CP1 | ~70 + ~120 |
| **CP1** | **Utente dal browser** (stack di prova, vedi Verifica): dashboard light e dark, 1280 px e 375 px, mese con una categoria nuova e una azzerata | | | |
| T6 | Import My Finance: requisiti, "Test import", riepilogo OK/KO, "Importa" dopo Test OK + dialog | `Import.tsx`, eventuale `components/import/*` | build + lint | ~180 |
| T7 | Import storico: requisiti, spiegazione Dry-run/Commit, riepilogo, commit con dialog, `<details>` | `Import.tsx` | build + lint | ~150 |
| T8 | Errori in chiaro su tutte le mutation, chiusura del debito 14 | `Import.tsx`, `docs/ARCHITECTURE.md` | build + lint | ~40 |
| **CP2** | **Utente dal browser** sullo stack di prova (porta 8001): file sintetico valido, file con foglio mancante, file già importato (tutte già presenti), file con due mesi (avviso), storico dry-run → commit → Annulla e poi Conferma | | | |
| T9 | `app.version` `0.1.0-phase14.4`; stato in CLAUDE.md e ARCHITECTURE; **guida utente `USER_GUIDE.md` (sezioni Import e Dashboard)** e **README se cita la pagina Import**; review finale Opus | `main.py`, docs | suite completa | ~80 |

## Gate (a fine T3, T8, T9)
- `pytest` verde (oggi 1080 + 2 skip, solo aumento); `alembic heads` = una riga, `0008`.
- `npm run build` pulito; **oxlint: solo il warning noto**.
- **`package.json` e lock invariati (nessuna dipendenza nuova).**
- `git grep -i patrimon -- backend frontend/src` = 0; hook pre-commit + denylist personale passano.
- Nessun dato reale in test, piano, esempi (regola 9): solo `<categoria>`, `<conto>`, importi inventati.
- Merge e deploy solo su istruzione dell'utente.

## Verifica (CP1, CP2, curl)
**Mai `localhost:8000`: è la produzione.** Prove solo su uno stack di prova separato:
- backend esposto sulla **porta 8001**;
- volumi e `/secrets` dello stack di prova **sotto la scratch**, mai quelli di produzione;
- **copia** del DB nella scratch, presa a stack di produzione fermo oppure con il backup via API;
- produzione mai toccata, **immagine `:latest` invariata** (lo stack di prova usa un tag proprio);
- prima di `up`: verifica che la porta 8001 sia libera e che i volumi puntino alla scratch;
- dopo `up`: riportare solo i booleani "provider AI configurato" e "token Drive presente", senza valori.

I file `.xlsx` usati con curl e nella prova dell'utente sono **sintetici, con dati inventati**, e restano
nella scratch: mai nel repo, salvo le fixture dei test, generate da codice. Esempio:
`curl -F file=@<file-sintetico>.xlsx localhost:8001/import/my-finance/dry-run`, con conteggi del DB di prova
invariati prima e dopo.

## Registro dei rinvii
- **C — Import storico (master sheet)**: "D2 aperta: duplicati reali nel dry-run storico, da decidere a
  sviluppo avanzato (dopo CP2)".
- Test runner frontend (nessun vitest nel repo): la logica di `month-over-month.ts` si verifica al CP1.
- Conferma lato backend (`confirm`) per il commit storico: non introdotta (non distruttivo).
- Debito 13 (layout mobile della sidebar): fuori perimetro.

## Saltato di proposito
- Nessun cambio al contratto di `/insights` per il confronto mese su mese: Δ € e "nuova" si calcolano nel
  frontend dai dati già presenti.
- Nessuna revision Alembic, nessuna tabella per i risultati dei test di import (il dry-run non persiste nulla).
- Nessun Recharts nel pannello MoM: la tabella non ne ha bisogno.
- Nessun cambio a Metabase e alla replica.
- Nessuna nuova dipendenza npm o Python.

## Contro-proposte
Nessuna.

## Ordine rispetto al Blocco 3 (deciso dall'utente)
Prima questo blocco (14.4), poi `metabase-optional` (14.5).

## Registro di esecuzione (T1-T3, 2026-12-06)
Backend: `1080 + 2 skip` → `1106 + 2 skip`; `alembic heads` = `0008`; nessuna revision, nessuna dipendenza.

**Eccezioni dichiarate** (test esistenti toccati, motivo per ciascuno):
- T1 — `test_import_accounts.py`, `test_data_months.py`, `test_data_reset.py`, `test_writer_section.py`: le fixture
  sostituiscono `parse_my_finance_xlsx` e caricano byte finti, che il nuovo 400 rifiuterebbe. Aggiunta una riga per
  fixture che sostituisce anche `validate_my_finance_xlsx` (6 righe in tutto, nessuna asserzione cambiata). Il percorso
  vero (validazione + parser reale + import) e' coperto da `test_my_finance_validation.py`.
- T2 — `test_writer_section.py`: la nuova route `POST /import/my-finance/dry-run` e' classificata in `OUTSIDE` (il test
  elenca ogni route non-GET). Una riga + commento; la sezione scrittore non c'entra, il dry-run non scrive.
- T3 — nessun test esistente cambia: il dry-run storico non aveva test sul 400 di parse.

**Shortcut:**
- shortcut: `/import/my-finance` (reale) tiene il `detail` con il testo dell'eccezione se il parse fallisce dopo la
  validazione (preesistente), da sostituire con frase fissa entro T8, quando la UI lo mostra in chiaro.
- shortcut: il dry-run My Finance non limita la dimensione dell'upload (come l'import reale), da limitare se l'app esce
  dalla rete locale.

**Review finale T1-T3 (Opus, sola lettura): 0 Critical, 1 Important (corretta), 7 Minor.**
- I1 corretta: `validate_my_finance_xlsx` non gestiva errori durante la lettura delle righe (XML di un foglio troncato →
  500 invece di `ok:false`/400). Aggiunto `except` con motivo fisso + test con foglio troncato (verificato: fallisce
  senza il fix).
- M1 corretto: test che controlla gli statement SQL emessi dal dry-run (solo SELECT/PRAGMA), perche' il rollback
  nasconderebbe un `add`+`flush` nei conteggi.
- M2 (per T4): le letture del dry-run non sono atomiche (pysqlite non apre `BEGIN` per le SELECT): la "fotografia" non
  e' coerente nemmeno al suo interno se un merge di conti committa nel mezzo. Scriverlo in ADR-0042.
- M3 (per T4/T6-T7): `totals` ha significati diversi: My Finance = tutte le righe valide (con `new_totals` per le
  nuove), storico = solo le righe che il commit aggiungerebbe. Fissare la semantica in ADR-0042; la UI non deve
  mostrare i due come lo stesso numero.
- M4 (per T4): estensione sbagliata = 200 `ok:false` nel dry-run My Finance, 400 nel dry-run storico (invariato).
  Dichiarare in ADR-0042 o uniformare.
- M5 (per T6): `unmapped_categories_count` del dry-run conta le categorie delle righe nuove assenti da `category_map`;
  `pending_categories` dell'import esclude quelle gia' in coda pending. Etichetta UI: "categorie da associare", non "nuove".
- M6 (T8): `{exc}` nel `detail` dell'import My Finance reale e del commit storico (preesistente).
- M7: nessun limite di dimensione dell'upload, e la validazione apre il workbook una volta in piu.
- Nota: `_ingest_master_sheet_rows` ha ancora la sua copia inline dello split; una correzione futura a
  `_split_new_duplicates` non la raggiunge (lo storico non diverge da se stesso).

Differenza nota, non un bug: un file My Finance con 0 righe valide e' KO nel dry-run mentre l'import reale lo accetta e
crea un `ImportBatch` vuoto (preesistente).

## Registro di esecuzione (T4-T5, 2026-12-06)
**T4** — ADR-0042 `Proposed` in `docs/DECISIONS.md` + note di rettifica su ADR-0013, ADR-0015 p.6, ADR-0030 p.5; D2 resta
punto aperto (p.11). **Semantica unica di `totals`** (M3 chiuso): `totals` = tutte le righe valide del file, `new_totals` =
solo quelle che l'import aggiungerebbe. Il dry-run storico si e' allineato (additivo: `new_totals`; `totals` passa da "righe
aggiunte" a "tutte le valide", campo di T3 non ancora mergiato; test di T3 aggiornato). M2, M4, M5, M7 scritti in ADR-0042; le
due shortcut stanno ora anche nel codice (`imports.py`, commento `shortcut:`). M6 resta per T8.

**T5** — `lib/month-over-month.ts` (`buildMomRows`, logica pura) + `MonthOverMonthPanel.tsx` a tabella con mini-barre.
Self-check con assert fuori dal bundle (scratch, `node` con type-stripping): categoria nuova/azzerata (anche assenti da un
lato), entrambe a zero, >8 categorie (somma di "Altre categorie" e ordine), esattamente 8, "Altro" reale distinto da
"Altre categorie", nessun NaN/Infinity: OK. Build: `npm run build` fallisce per il wrapper rtk/fnm; workaround
`tsc -b` + `vite build` lanciati con `node` diretto.

**Review T5 (Opus, sola lettura): 0 Critical, 2 Important, 9 Minor.**
- I1 corretta: `max-w` + `truncate` su un `th` non e' affidabile nel layout tabella automatico; spostati su un `div`
  interno, tetto ridotto a `lg` (`10rem`).
- I2 **non corretta, preesistente e globale**: `--destructive` in light = 3.76:1 su card (sotto 4.5:1 per testo piccolo), usato
  anche in `Transactions`, `KpiCards`, messaggi d'errore. Proposta del reviewer: `--destructive: 0 72% 45%` (~5.8:1). Decisione
  all'utente (tocca tutta l'app).
- Minor aperti: M1 badge "nuova" 4.34:1 in light; M2 barra del mese corrente su traccia `bg-muted` 2.84:1 light / 2.66:1
  dark (traccia trasparente); M3 "0.0%" colorato con Δ € != 0; M4 importi negativi (rimborsi) danno barra piena e "0.0%";
  M5 "Altre categorie (n)" troncata a 7rem; M6 con 9 categorie l'aggregato ha una sola voce; M7 la scala include sempre
  l'aggregato; M8 intestazioni "Δ" per screen reader; M9 sidebar `w-56` fissa (preesistente, debito 13).

## Registro di esecuzione (T6-T8 + I2, 2026-12-06)
Backend: `1106 + 2 skip` → `1108 + 2 skip` (solo aumento); `alembic heads` = `0008`; nessuna revision, nessuna dipendenza.
Frontend: `tsc -b` e `vite build` puliti (workaround `node` diretto + `builtin cd`, come in T5); oxlint: solo il warning noto
di `theme-provider.tsx`. `package.json` e lock invariati.

**I2 (decisione dell'utente, applicata)**: `--destructive` light `0 72% 45%`, dark invariato. Contrasti (script nella scratch):
testo `destructive` su background/card 3.76 → 5.81, su muted 3.44 → 5.31; `destructive-foreground` su `bg-destructive`
3.59 → 5.55; dark invariato (6.62 su background, 4.84 su muted). M1 chiuso: badge "nuova" `text-foreground` (4.34 → 18.25).
M2 chiuso: traccia `bg-muted` tolta, la barra corrente poggia sulla card (light 3.11, dark 3.64; prima 2.84/2.66).

**T6/T7/T8**: `pages/Import.tsx` + `components/import/ImportParts.tsx`. Esito del Test/Dry-run legato al `File` testato
(`{file, result}`, sblocco solo se `tested.file === file`); la mutation di import/commit riceve il file testato, non quello
corrente. Stato `writing` condiviso: una sezione che scrive blocca l'altra. Dialog `AlertDialog` (Annulla con focus iniziale,
Esc chiude tranne durante la richiesta, conferma disabilitata e secondo clic ignorato). Errori di ogni mutation in `role="alert"`
con `scrollIntoView`. Nessun JSON grezzo a vista.

**Eccezione dichiarata (T8)**: nuovo file `backend/tests/test_import_error_messages.py` (2 test): parse KO dopo la validazione =
400 con frase fissa senza testo d'eccezione (import reale); parse KO nel commit storico = 400 con frase fissa, nessun
`ImportBatch`. Nessun test esistente modificato. **Shortcut chiusa**: il `detail` con `{exc}` (import reale e commit storico)
e' sostituito da frasi fisse; l'eccezione va solo in log (`logger.warning(..., exc_info=True)`). Debito 14 chiuso in ARCHITECTURE.md.

**Minor del registro T1-T3/T4-T5 destinati a T6-T8**: M3 (T1-T3) la UI mostra `totals` e `new_totals` con etichette distinte
("nel file" / "che verrebbero aggiunte"), mai come lo stesso numero; M5 etichetta "categorie da associare" in UI; M6 chiuso;
M7 (limite upload) **rinviato**: l'app non esce dalla rete locale, shortcut gia' nel codice.

**Review T6-T8 + I2** (agente `claude-code-guide`, solo Read/Grep/Glob, nessun Bash, ponytail spenta; letti per intero
`Import.tsx`, `ImportParts.tsx`, `imports.py`, test nuovo): **0 Critical, 1 Important (corretta), 6 Minor**. Backend: `1110 + 2 skip`.
- I1 corretta: l'identita' di `File` non garantiva i byte (un file risalvato dopo il Test veniva caricato diverso). Il Test legge
  `arrayBuffer()` e tiene `upload` (copia in memoria): import e commit inviano quella copia. Errore di lettura = frase propria,
  non piu' "Impossibile contattare il server".
- M4 corretto (Test/Dry-run disabilitati mentre l'altra sezione scrive); M7 corretto (`role="status"` sui riquadri di esito);
  M9 corretto (2 test per i dry-run, totale 4 test in `test_import_error_messages.py`).
- **Rinviati, motivati**: `res.json()` non protetto in `lib/api.ts` (200 non JSON, file condiviso da tutta l'app, fuori perimetro);
  "categorie da associare" Test vs risultato contano insiemi diversi (gia' in ADR-0042 M5, etichetta distinta in UI); focus su
  body dopo il successo (il riquadro di esito e' un `role="status"`, il focus resta sul documento); guardia doppio clic via
  `busy` e non via ref (non riproducibile: i click discreti rendono in modo sincrono, il pulsante e' `disabled`).
## Registro: bug CP2, read_only + dimension A1 degli export reali
- **Causa**: `validate_my_finance_xlsx` apriva con `read_only=True`; gli export reali dichiarano `<dimension ref="A1"/>` nei fogli,
  quindi `iter_rows` restituiva solo la colonna A e la validazione dava «colonne mancanti» su un file corretto. Colpiva anche
  l'import reale (400), perche' la validazione sta davanti a entrambi. Il parser pandas non e' affetto.
- **Fix**: `ws.reset_dimensions()` prima di `iter_rows` (resta `read_only`). Master sheet non toccato.
- **Test** `test_my_finance_dimension_a1.py` (5): fixture sintetica riscritta con zipfile (`<dimension ref="A1"/>`), anche con
  terzo foglio «Bonifici». Rosso sul codice precedente (4 falliti: validate x2, dry-run, import reale), verde dopo. Il caso di
  colonna davvero mancante resta KO.
- **Lezione**: le fixture generate da openpyxl dichiarano la dimensione giusta e non riproducono gli export reali.

## Registro di esecuzione (T9, 2026-12-07)
`app.version` `0.1.0-phase14.4`; USER_GUIDE (Import, Dashboard), README (riga Import, versione), CLAUDE.md, ARCHITECTURE
(Prompt di ripresa, debito 14 chiuso). ADR-0042 resta `Proposed` (p.13: D2 aperta). Gate: pytest `1115 + 2 skip`, `alembic heads`
`0008`, `tsc -b` + `vite build` + oxlint con `node` diretto e `builtin cd` (`npm run build` fallisce per il wrapper rtk/fnm).

**Review finale 2a1d10d..HEAD** (agente `claude-code-guide`, modello Opus, solo Read/Grep/Glob, ponytail spenta; letti per intero:
`imports.py`, `my_finance_parser.py`, `Import.tsx`, `ImportParts.tsx`, `MonthOverMonthPanel.tsx`, `month-over-month.ts`, `index.css`,
`alert-dialog.tsx`, il piano, i 5 test nuovi, il diff; ADR-0042 per intero; **letti solo in parte**: resto di `DECISIONS.md`,
`conftest.py` e i 4 test esistenti (solo diff), `reconciliation.py`, `settings.py`, `insights.py`, `transactions.py`, `chart-config.ts`,
`master_sheet_parser.py` (grep)). **0 Critical, 2 Important (corretti), 13 Minor.** Punti obbligati: dry-run senza scritture (autoflush
compreso) OK; nessun path/secret/testo d'eccezione OK; contrasti I2 ricalcolati e confermati.
- I1 corretta: il dry-run storico presentava `would_import`/`new_totals` come "verrebbero aggiunte", ma e' calcolato su DB vuoto
  (D2). Etichette e dialog riscritti ("senza duplicati interni", titolo senza conteggio), commento in `imports.py` e ADR-0042 p.5
  corretti (`new_totals` storico = tetto, non valore).
- I2 corretta: nel dry-run storico "Categorie presenti nel file" con testo proprio (nessuna coda reale in un dry-run).
- M5 corretto (categoria del test sostituita da `CategoriaC`); M6 corretto: `conftest.py` e' un'eccezione dichiarata, solo fixture
  nuove (`make_my_finance_xlsx`, `import_env`); M7 corretto (ADR-0042 p.12a segnata chiusa).
- **Minor registrati, non corretti** (nessuno blocca il merge): M1 copia inline del dedup in `_ingest_master_sheet_rows` (dichiarata in
  ADR-0042 p.2); M2-M4 casi limite MoM con importi negativi, scala che include l'aggregato, "Altre categorie (1)" (gia' M3-M7 del T5);
  M8 un Test resta valido dopo un import nell'altra sezione (il dedup protegge, effetto solo informativo); M9 `role="status"` montato
  col contenuto puo' non essere annunciato; M10 focus sul `body` dopo l'import (gia' rinviato); M11 `onClose` chiamato due volte da
  Annulla (idempotente); M12 nessun test del dry-run storico con `get_effective` reale (verificato a mano: una sola SELECT di
  `import_min_year`); M13 errore in `_prepare_dedup` = 500 generico, senza testo (regola 7 regge).
- Nota fuori diff: ADR-0015 cita categorie e un nome di file reali (preesistente), da valutare a parte con la denylist.

- Risposte ai punti obbligati: file diverso → no per identita', no per contenuto dopo I1; concorrenza ok; nessun testo
  d'eccezione/path nelle risposte; dialog ok (focus su Annulla, Esc non durante busy, titolo/descrizione); nessun JSON grezzo.
