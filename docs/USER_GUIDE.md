# User Guide — Personal Portfolio

Guida funzionale: cosa puoi fare con l'app, una volta avviata. Per l'avvio da zero vedi
[GETTING_STARTED.md](GETTING_STARTED.md). Per il "perché" delle scelte tecniche vedi
[DECISIONS.md](DECISIONS.md) (ADR). Panoramica del progetto: [README](../README.md).

Tutti i nomi di conti, categorie, importi, date e file negli esempi di questa guida sono
**inventati**: servono solo a mostrare il formato.

## Indice

- [Import mensile My Finance](#import-mensile-my-finance)
- [Migrazione storico (una tantum)](#migrazione-storico-una-tantum)
- [Dashboard Metabase](#dashboard-metabase) ·
  [i dati sono su una replica](#importante-i-dati-sono-su-una-replica-non-in-tempo-reale)
- [Backup e ripristino](#backup-e-ripristino) ·
  [Test di Google Drive](#test-di-connessione-a-google-drive) · [Restore](#restore)
- [Interfaccia React](#interfaccia-react), una sezione per pagina:
  [Dashboard](#dashboard-) · [Transazioni](#transazioni-transazioni) · [Import](#import-import) ·
  [Categorie pending](#categorie-pending-categorie-pending) · [Conti](#conti-conti) ·
  [Backup](#backup-backup-restore) · [Assistente AI](#assistente-ai-assistente-ai) ·
  [Finanza](#finanza-finanza) · [Impostazioni](#impostazioni-impostazioni)
  - [Conferme a 2 step](#conferme-a-2-step-per-azioni-distruttive)
  - [Operazioni sui dati](#operazioni-sui-dati-conti-mesi-azzeramento-e-come-si-annullano)
    (unione e eliminazione conti, cancellazione di un mese, azzeramento)
- [Query AI in linguaggio naturale](#query-ai-in-linguaggio-naturale) ·
  [scegliere il modello](#scegliere-il-modello) ·
  [piano gratuito](#piano-gratuito-cosa-aspettarsi) · [conversazioni](#conversazioni-e-storico)
- [Comandi utili da CLI](#comandi-utili-da-cli)

Le sezioni su import, backup e assistente AI spiegano in dettaglio le funzioni a cui rimandano le
pagine dell'interfaccia.

---

## Import mensile My Finance

Ogni mese puoi caricare l'export dell'app My Finance per aggiungere le tue transazioni al
portfolio.

**Come si carica**

Dall'interfaccia: pagina **Import** (`/import`), sezione «Import My Finance (mensile)», scegli il
file e premi «Importa»; l'esito compare sotto il pulsante. Via API, invia il file `.xlsx`
esportato da My Finance a:

```
POST /import/my-finance
```

come upload multipart (campo `file`). Non serve nessun altro parametro: l'endpoint legge il
file così com'è. Per scegliere solo alcune righe (campo facoltativo `selected_ids`) vedi «Selezione
via API».

**Cosa viene letto dal file**

- Vengono lette solo le due schede `Spese` ed `Entrate` dell'export. La scheda `Bonifici`
  viene **sempre ignorata** (sono movimenti tra tuoi conti, non spese/entrate reali) — non
  serve rimuoverla prima di caricare, il sistema la salta da sé.
- Da ogni riga vengono presi: data, categoria, conto, importo (in valuta predefinita),
  valuta, tag e commento.
- Eventuali righe vuote in fondo al foglio o righe con dati indispensabili mancanti (importo,
  categoria o conto assenti) vengono scartate automaticamente e segnalate nel conteggio
  `skipped_invalid_rows` della risposta — non generano errore, semplicemente non vengono
  importate.

**Categorie sconosciute**

Se una transazione usa una categoria che il sistema non ha mai visto prima (nessuna
corrispondenza nella mappa categorie), la transazione viene **importata comunque**, ma senza
categoria assegnata: la categoria grezza finisce in una coda di "categorie da risolvere" in
attesa di una decisione tua. Nessun dato viene perso o bloccato in attesa.

Per risolvere le categorie in sospeso:

- Dall'interfaccia: pagina **Categorie pending** (`/categorie-pending`), vedi sotto.
- `GET /categories/pending` mostra l'elenco delle categorie ancora da mappare.
- `POST /categories/pending/{id}/resolve` associa la categoria grezza a una categoria
  canonica (esistente o nuova, a tua scelta): tutte le transazioni già importate con quella
  categoria vengono aggiornate automaticamente in un colpo solo, e le future importazioni
  con lo stesso nome verranno riconosciute direttamente.

I conti (es. "Conto corrente", "Contanti") non richiedono invece nessuna risoluzione: vengono
sempre accettati così come compaiono nel file, anche se non li avevi mai usati prima.

**Ricaricare lo stesso file**

Puoi ricaricare tranquillamente lo stesso export (o un export che si sovrappone a uno
precedente, es. mesi già coperti): il sistema riconosce automaticamente le transazioni già
presenti (stessa data, importo, categoria, conto e tipo) e le salta, senza creare duplicati.
Questo significa anche che se in un secondo momento modifichi manualmente un commento o un
tag su una transazione già importata, un nuovo caricamento dello stesso file non sovrascrive
quella modifica: il confronto per il duplicato non guarda commento/tag, solo i dati
finanziari "stabili" della riga.

**Cosa vedi dopo il caricamento**

La risposta dell'endpoint riepiloga l'esito dell'importazione:

- `imported` — quante transazioni sono state effettivamente aggiunte.
- `skipped_duplicates` — quante erano già presenti e sono state saltate.
- `skipped_invalid_rows` — quante righe del file non contenevano dati sufficienti.
- `pending_categories` — quali categorie nuove (mai viste prima in questo import) sono
  finite in coda da risolvere.

Con questi numeri puoi verificare al volo che l'import sia andato come previsto, ad esempio
che il conteggio `imported` corrisponda a quello che ti aspettavi dal mese appena chiuso.

## Migrazione storico (una tantum)

La migrazione dei dati storici (dal foglio Google "master sheet" con l'andamento delle spese
per anno) è un'operazione **una tantum**, pensata per essere eseguita una volta sola per
portare nel sistema lo storico pregresso, a partire dall'anno impostato in «Anno minimo import
storico» (Impostazioni, default 2026). Non è pensata per uso
ricorrente come l'import mensile.

Il file può avere un foglio per anno: vengono importati tutti i fogli il cui nome di 4 cifre è uguale
o successivo al minimo, in un solo passaggio. Lo storico precedente al minimo non viene considerato.

Trattandosi di dato finanziario storico e di un'operazione che, una volta confermata, **non
si può annullare**, il flusso è sempre in due passi obbligatori: prima un'anteprima
(dry-run) che non scrive nulla nel database reale, poi — solo dopo aver controllato il
report — il caricamento definitivo (commit).

**1. Dry-run — anteprima senza rischi**

```
POST /import/historical/dry-run
```

Carica il file `.xlsx` del master sheet. Il file viene interpretato (righe categoria in
colonna trasformate in singole transazioni, una per cella valorizzata) e fatto passare
attraverso la pipeline di importazione — incluso il controllo duplicati e la risoluzione
categorie — leggendo il tuo database **in sola lettura**: il dry-run confronta le righe con
quelle già presenti, ma non scrive nulla, anche se lanci questa chiamata più volte.

Il report restituito contiene:

- `would_import` — quante transazioni verrebbero effettivamente importate se confermassi
  (escluse quelle già presenti e i possibili doppioni da My Finance).
- `skipped_duplicates` — quante risultano già presenti nel database reale (quindi verrebbero
  saltate anche al commit).
- `new_rows` — le righe nuove, cioè non ancora presenti.
- `my_finance_overlaps` — i **possibili doppioni da My Finance**: righe nuove che coincidono con una
  transazione già importata da My Finance. Per le spese la chiave è data (giorno), tipo e importo; per
  le entrate anno, mese, tipo e importo (vedi «Possibili doppioni» più sotto). Sono riportati per foglio
  e in totale (con `overlap_totals`). `selectable_rows` elenca tutte le righe nuove, con l'id da usare
  per la selezione (vedi «Scegliere cosa importare» e «Selezione via API»).
- `sheets` e `ignored_sheets` — il riepilogo per foglio-anno letto (righe, totali, nuove) e l'elenco
  dei fogli-anno non importati, con il motivo: «anno precedente al minimo», «anno duplicato» (lo
  stesso anno compare due volte nel file) o «formato non riconosciuto» (il foglio non si legge).
  I fogli che non hanno un nome di 4 cifre (per esempio gli strumenti di compilazione) sono saltati
  senza essere elencati.
- `skipped_rows` — l'elenco dettagliato delle righe dei fogli scartate durante
  l'interpretazione, con il motivo per ciascuna (riga vuota, marcatore di mese, riga di
  totale/aggregato che non è una transazione, riga "Entrate" senza un mese deducibile, ecc.):
  utile per verificare che nulla di importante sia stato escluso per errore. Ogni riga indica il
  foglio di provenienza (`sheet`).
- `pending_categories` — le categorie del foglio storico non ancora mappate, che finirebbero
  in coda da risolvere.
- `monthly_quadrature` — per ogni mese, il confronto tra la somma delle spese che verrebbero
  importate (al netto dei duplicati) e il totale spese riportato nel foglio stesso per quel
  mese, con la differenza (`diff`) tra i due. È il controllo di coerenza principale: se un
  mese non quadra, è il segnale che qualcosa nell'interpretazione di quel blocco va
  verificato prima di procedere.

**2. Validazione manuale**

Prima di procedere al commit, controlla il report del dry-run con attenzione: in particolare
`monthly_quadrature` (differenze vicine a zero per ogni mese) e `skipped_rows` (nessuna riga
scartata per un motivo inatteso). Non esiste un flag di conferma automatico nel sistema: la
decisione di procedere è tua, dopo aver verificato che i numeri tornino. Questo passaggio è
importante perché si tratta di dati storici che, una volta importati, restano nel sistema —
eventuali correzioni successive richiederebbero interventi manuali sui dati, non un semplice
nuovo caricamento.

**3. Commit — caricamento definitivo**

```
POST /import/historical/commit
```

Stesso file, stesso formato di richiesta del dry-run, ma questa volta la scrittura avviene
sul database reale. La risposta ha la stessa forma del report di dry-run (con `imported` al
posto di `would_import`), così puoi confrontare direttamente i numeri ottenuti con quelli
previsti in anteprima: dovrebbero coincidere, a meno che nel frattempo non sia cambiato lo
stato del database (ad esempio un altro import intermedio).

Anche qui vale la stessa protezione anti-duplicati dell'import mensile: se per qualsiasi
motivo lanci il commit più di una volta (o hai già importato in parte quello stesso storico),
le transazioni già presenti vengono riconosciute e saltate, senza creare doppioni.

**Possibili doppioni (tra le due fonti)**

I **possibili doppioni** sono righe nuove che coincidono con una transazione già importata
dall'altra fonte. Il controllo funziona **in entrambe le direzioni**: sia il commit dello storico sia
il commit di My Finance li riconoscono, quindi non c'è un ordine da rispettare.

- Chiave per le **spese**: stessa data (giorno), tipo e importo.
- Chiave per le **entrate**: stesso anno e mese, tipo e importo. Le entrate del master sheet sono
  datate all'ultimo giorno del mese, mentre My Finance usa la data reale (esempio inventato: stipendio
  del 27/03 in My Finance e «Entrate» del 31/03 nello storico): per questo il giorno non si confronta.

Il commit dello storico **esclude** i possibili doppioni di default e li conta in
`my_finance_overlaps_excluded`; il commit di My Finance fa lo stesso con quelli dal master sheet
(`master_sheet_overlaps_excluded`). Se sai che non sono doppioni (per esempio due acquisti diversi
dello stesso giorno e importo) puoi sceglierli nell'albero di selezione, oppure, via API, usare
`selected_ids` (vedi sotto). Senza selezione, nello storico vale ancora `include_my_finance_overlaps=true`.

La regola è un'approssimazione: può segnalare come doppioni acquisti diversi che coincidono per
data (o per mese, nelle entrate) e importo, e può non riconoscerne alcuni veri. Verifica a mano i
mesi in comune tra le due fonti.

**Selezione via API**

Il commit di entrambi gli import accetta il campo multipart facoltativo `selected_ids`: una stringa
JSON con un array di id (quelli di `selectable_rows` del dry-run, o del Test My Finance). Esempio
con segnaposto:

```
curl -F file=@<file>.xlsx -F 'selected_ids=["<id-1>","<id-2>"]' localhost:8000/import/historical/commit
```

- **Assente**: comportamento di default (My Finance: righe nuove meno i possibili doppioni; storico:
  come sopra).
- **`[]`**: 400 con «Nessuna transazione selezionata.»
- **Stringa non JSON o non array di stringhe**: 400 con «Selezione non valida.»
- **Presente e valida**: vengono scritte solo le righe nuove con un id selezionato, doppioni compresi;
  `include_my_finance_overlaps` è ignorato.
- **Limite di dimensione**: il campo `selected_ids` non può superare 1 MB (circa 15.000 id). Oltre
  il limite la risposta è 400 con «Selezione troppo grande: importa un mese alla volta.». Un mese
  alla volta (anche qualche centinaio di righe) sta sempre sotto il limite.

Nella risposta del commit:

- `ignored_ids` — gli id selezionati che non corrispondono a una riga nuova importabile (sconosciuti,
  già presenti nel frattempo, o con suffisso `#n`); 0 senza selezione.
- `not_selected` — quante righe nuove valide non sono state selezionate, quindi non sono state
  scritte; 0 senza selezione.
- `selected_overlaps_written` — quante delle righe scritte sono possibili doppioni, importati perché
  selezionati.
- `my_finance_overlaps_excluded` (storico) e `master_sheet_overlaps_excluded` (My Finance) — quanti
  possibili doppioni sono stati esclusi e non scritti.

---

## Dashboard Metabase

### Come accedervi

Metabase è opzionale, spenta di default; si accende con `docker compose --profile metabase up -d`
(`docker compose up -d` avvia solo il backend). Con Metabase accesa, apri il browser su:

```
http://localhost:3000
```

Senza il profilo la porta 3000 non risponde e le dashboard dell'interfaccia React restano disponibili
come prima. Per spegnerla senza perdere nulla: `docker compose stop metabase`.

La porta è configurabile tramite la variabile d'ambiente `METABASE_PORT` (default `3000`) nel file
`.env` — usa quella se l'hai personalizzata.

**Primo accesso**: al primissimo avvio Metabase chiede di creare un account amministratore locale
(nome, email, password) — è l'onboarding standard di Metabase, un'operazione una tantum, tutta in
rete locale (nessun dato lascia la tua LAN, coerente con l'esposizione solo-locale del progetto).
Il repository **non include** la configurazione di Metabase: connessione al database e dashboard
vivono nel volume `metabase-data/`, che non è versionato. Su un'installazione nuova Metabase parte
quindi vuota. Dopo aver creato l'account, aggiungi un database di tipo **SQLite** con percorso
`/replica/portfolio_replica.db` (la replica read-only, montata nel container); se la replica non
esiste ancora, compare dopo il primo import. Poi crea le tue domande e la tua dashboard dalla
tabella `transactions`.

Nota: la prima partenza del container Metabase può richiedere alcuni minuti (di più su Raspberry
Pi che su un PC/desktop) — è la JVM che si avvia, non un errore. Se il browser non risponde subito,
attendi e ricarica.

### Cosa mostra: esempio di dashboard

Come punto di partenza, il progetto è stato sviluppato con una dashboard "Personal Portfolio -
Overview" di quattro card (da ricreare a mano nella tua istanza, non è inclusa nel repository):

- **Entrate vs uscite per mese** — confronto mensile tra entrate e uscite, per vedere a colpo
  d'occhio i mesi in attivo o in passivo.
- **Spesa per categoria** — ripartizione della spesa per categoria (es. Alimentari, Trasporti,
  Casa…), utile per capire dove va la maggior parte del budget.
- **Trend saldo cumulato** — andamento nel tempo del saldo cumulato mese su mese, per seguire la
  crescita (o riduzione) del saldo cumulato nel periodo importato.
- **Saldo per conto** — situazione per singolo conto (es. conto principale, eventuali altri conti
  importati as-is dalle fonti), per sapere quanto è "fermo" su ciascuno.

### Importante: i dati sono su una replica, non in tempo reale

Metabase **non legge mai il database principale** dell'app (quello su cui scrivi importando file o
modificando transazioni). Legge una **copia separata, di sola lettura** ("replica"), che viene
rigenerata automaticamente **solo a operazione conclusa**: al termine di un import, dopo un restore e dopo le operazioni sui dati della pagina Backup e Conti
(cancellazione di un mese, azzeramento, unione o eliminazione di un conto) o alle chat
dell'assistente (eliminazione di una conversazione o azzeramento dello storico). Mai a metà scrittura:
questo garantisce che la copia sia sempre coerente.

Cosa significa in pratica:

- Se modifichi/elimini una singola transazione, ne inserisci una a mano o assegni una categoria
  pending dalla UI React, **la dashboard Metabase non si aggiorna finché non avviene uno degli
  eventi sopra** (per esempio un nuovo import, anche minimo). Non è un bug:
  è la scelta progettuale per evitare che Metabase tenga aperto/blocchi il database live durante le
  tue operazioni quotidiane.
- **Prima di guardare la dashboard per numeri freschi, ricarica l'ultimo export** (i duplicati
  vengono saltati) — l'import rigenera la replica. In alternativa, per dati sempre
  aggiornati in tempo reale (incluse modifiche manuali, non solo import), usa la Dashboard della UI
  React del progetto, che legge direttamente il database live.
- Se ti serve solo un controllo veloce e aggiornato senza aspettare un import, preferisci la
  Dashboard React.

### Come filtrare/esplorare

- **Click su una card** (es. una barra del grafico "Spesa per categoria" o un punto del trend) per
  fare drill-down: Metabase apre automaticamente i dati grezzi dietro quel punto (es. le singole
  transazioni di quella categoria/mese).
- Dalla card puoi anche aprire il menu "..." per **scaricare i dati** (CSV/xlsx) o vedere la query
  SQL sottostante.
- Per filtri più avanzati (intervallo di date, per conto, ricerche personalizzate) puoi creare una
  nuova "domanda" (Question) in Metabase partendo dalla tabella `transactions` della replica, oppure
  duplicare/modificare una card esistente. Per l'uso avanzato di Metabase (filtri salvati, nuove
  domande, editor SQL nativo), fai riferimento alla
  [documentazione ufficiale Metabase](https://www.metabase.com/docs/latest/) — le funzionalità
  base di esplorazione (click-through, download, duplicazione card) coprono già la maggior parte
  delle esigenze quotidiane di questo progetto.

---

## Backup e ripristino

### Backup manuale

Puoi avviare un backup in qualsiasi momento chiamando:

```
POST /backup
```

(nessun body richiesto). L'operazione produce, per ogni esecuzione, una coppia di file con lo
stesso timestamp:

- **`portfolio_backup_YYYYMMDD_HHMMSS.db`** — dump completo del database SQLite, ottenuto con
  l'online backup API di SQLite (copia sicura e coerente anche mentre l'app è in uso, nessun
  blocco del database live).
- **`portfolio_backup_YYYYMMDD_HHMMSS.xlsx`** — export "in chiaro" di tutte le transazioni
  (uscite ed entrate) in un unico foglio Excel leggibile con qualsiasi programma, colonne: Data,
  Importo, Valuta, Tipo, Categoria, Conto, Commento, Tag, Fonte.

Entrambi i file vengono salvati:

1. **In locale**, nella cartella `/backups` del container (montata sull'host).
2. **Su Google Drive**, se il token OAuth è configurato (vedi sotto), nella cartella
   indicata da `GDRIVE_BACKUP_FOLDER_ID`.

Per vedere l'elenco dei backup locali disponibili:

```
GET /backup
```

Risponde con la lista dei timestamp delle coppie `.db`/`.xlsx` presenti in `/backups`, dal più
recente al più vecchio.

La risposta di `POST /backup` riporta anche l'esito dell'upload su Drive (`drive_uploaded`,
`drive_error`) e i file eventualmente rimossi per rotazione (`local_deleted`, `drive_deleted`) —
utile per verificare a colpo d'occhio se tutto è andato a buon fine.

### Backup automatico all'avvio

Oltre ai backup preventivi che le operazioni sui dati creano da sole (vedi «Operazioni sui dati»),
il backup **non** parte da solo: per generarne uno si usa il pulsante/endpoint manuale sopra. Se vuoi che l'app esegua un backup ogni volta che si avvia (utile ad esempio prima
di un aggiornamento), attiva «Backup automatico all'avvio» in **Impostazioni** → «Backup» (vale dal
riavvio successivo). In alternativa puoi impostare come valore iniziale la variabile d'ambiente
`BACKUP_ON_STARTUP=true`; la scelta salvata in Impostazioni ha la precedenza.

Default: disattivato. Quando attivo, il backup all'avvio gira in background e in modalità
best-effort: se fallisce (es. Drive irraggiungibile), l'errore viene solo loggato e **non** impedisce
l'avvio dell'applicazione.

### Se l'accesso a Google Drive non è configurato

L'upload su Drive richiede che il file di token OAuth (generato con `scripts/gdrive_oauth_setup.py`,
procedura in [SECURITY.md](SECURITY.md)) sia montato a runtime sotto `/secrets` e che
`GOOGLE_OAUTH_TOKEN_PATH` ne indichi il percorso (mai committato nel repository). Se questo
file manca (o è illeggibile/corrotto), l'upload su Drive viene semplicemente saltato — **il backup
locale viene comunque creato normalmente**. Non è un errore bloccante: la risposta dell'endpoint
segnalerà `"drive_uploaded": false` con una nota nel campo `drive_error`, ma i file `.db`/`.xlsx`
saranno comunque disponibili in `/backups`.

In altre parole: la configurazione di Google Drive è **opzionale** — il backup funziona in locale
anche senza di essa; Drive aggiunge solo una copia di sicurezza fuori sede.

### Test di connessione a Google Drive

Nella pagina **Backup** (`/backup-restore`), sezione "Google Drive", il pulsante **Test connessione
Drive** verifica che il backup su Drive possa funzionare davvero. **Scrive**: crea nella cartella
configurata un file di prova di pochi byte (`portfolio_gdrive_probe_<timestamp>.probe`), lo rilegge
e lo cancella; può richiedere fino a due minuti. Parte solo quando premi il pulsante, mai da solo.

Il risultato è un badge **Connessione OK** / **Connessione fallita**, un messaggio che nomina la
causa e, sotto, i dettagli tecnici (`outcome`, fase, stato e motivo restituiti da Google). L'ID della
cartella non viene mai mostrato. Se compare un avviso sul file di prova rimasto, non serve fare
nulla: viene rimosso al test successivo. Se il test è già in corso, un secondo click risponde
"Test già in corso".

Cosa fare per ogni esito (tabella completa in [SECURITY.md](SECURITY.md)): `auth_missing` →
controlla che il file di token sia montato e `GOOGLE_OAUTH_TOKEN_PATH` impostato;
`auth_invalid`/`auth_expired` → rigenera il token con lo script di setup; `folder_not_found` →
l'id è errato o la cartella non è stata creata dall'app (usa quella creata dallo script);
`permission_denied` → verifica i permessi dell'account sulla cartella; `api_disabled` → abilita la
Google Drive API nel progetto Google Cloud; `quota_exceeded` → Drive pieno o limite di richieste.

In cima alla pagina il riquadro **Ultimo backup** mostra data, origine (manuale o all'avvio), esito
locale e, se presente, l'upload su Drive, con l'avviso del motivo se Drive è stato saltato o è
fallito. Riguarda solo la sessione corrente del backend: dopo un riavvio dice "Nessun backup in
questa sessione".

### Retention (rotazione automatica)

Ad ogni backup (manuale o all'avvio), viene applicata una rotazione automatica sia in locale sia
su Drive: si mantengono solo le **`backup_retention`** coppie `.db`+`.xlsx` più recenti (default:
`12`); le coppie più vecchie oltre questo numero vengono cancellate automaticamente. Il valore si
cambia in **Impostazioni** → «Backup» → «Numero di backup da conservare» (vale dal backup
successivo); come valore iniziale esiste anche la variabile d'ambiente `BACKUP_RETENTION`, ma la
scelta salvata in Impostazioni ha la precedenza.

### Restore

**Attenzione: operazione distruttiva e irreversibile.** Il restore sovrascrive completamente il
database live con il contenuto del file di backup scelto. Tutti i dati inseriti dopo la data di
quel backup vengono persi.

Per effettuare un restore:

```
POST /backup/restore
Content-Type: application/json

{
  "filename": "portfolio_backup_20260715_093000.db",
  "confirm": true
}
```

(Il nome del file è un esempio inventato: usa uno di quelli restituiti da `GET /backup`.)

Punti importanti:

- **`filename`** deve corrispondere esattamente a uno dei file `.db` elencati da `GET /backup`
  (formato `portfolio_backup_YYYYMMDD_HHMMSS.db`). Il file viene letto **solo dalla cartella
  locale `/backups`** — il restore non legge mai da Google Drive (Drive è solo una copia di
  sicurezza off-site, la fonte del restore è sempre la copia locale).
- **`confirm: true` è obbligatorio.** Se lo ometti (o lo imposti a `false`), l'endpoint risponde
  con errore `400` e non tocca nulla. Questo campo esiste apposta come "freno a mano" esplicito:
  ti costringe a dichiarare consapevolmente che vuoi sovrascrivere il database live prima che
  l'operazione venga eseguita.
- Se il filename indicato non esiste tra i backup locali, l'endpoint risponde `404` senza
  modificare il database.

**Prima di confermare, verifica con attenzione il timestamp nel nome del file** (`GET /backup` per
consultare l'elenco): una volta eseguito, il restore **non può essere annullato** — l'unico modo
per tornare indietro è, se esiste, un restore successivo da un backup ancora più vecchio (con la
stessa perdita di dati nel frattempo). Dopo il ripristino, il sistema riallinea automaticamente
anche la replica read-only usata da Metabase, così la dashboard torna coerente con il nuovo stato
del database.

---

## Interfaccia React

L'app espone una SPA React (servita dallo stesso container FastAPI, nessuna porta separata) raggiungibile
dalla root del backend (es. `http://localhost:8000/`). Affianca Metabase senza sostituirla: stesso backend,
ma letture **live** sul database (non sulla replica read-only usata da Metabase), così i dati mostrati sono
sempre aggiornati all'ultima modifica.

### Pagine disponibili

Il menu laterale ha nove voci. Ogni pagina ha qui sotto la sua sezione.

| Pagina | URL | Scopo |
|---|---|---|
| Dashboard | `/` | KPI e grafici riepilogativi sui dati live. |
| Transazioni | `/transazioni` | Elenco paginato con filtri avanzati, inserimento manuale, modifica e cancellazione. |
| Import | `/import` | Caricamento file mensile "My Finance" e import storico (dry-run + commit). |
| Categorie pending | `/categorie-pending` | Assegnazione manuale delle categorie non riconosciute durante l'import. |
| Conti | `/conti` | Elenco conti con rinomina del nome visualizzato, unione di due conti ed eliminazione di un conto senza transazioni. |
| Backup | `/backup-restore` | Esito dell'ultimo backup, backup manuale, test di Google Drive, elenco backup e restore, «Zona pericolosa». |
| Assistente AI | `/assistente-ai` | Domande in linguaggio naturale sui propri dati (solo lettura), con conversazioni salvate in locale e riprendibili. |
| Finanza | `/finanza` | PAC, contributo al risparmio, obiettivi di risparmio, simulatore PAC, scenario e consigli AI (con avviso). |
| Impostazioni | `/impostazioni` | L'unico punto di configurazione dell'app: tutte le preferenze (vedi la sezione dedicata). |

### Dashboard (`/`)

Mostra i dati **live**, ricalcolati sul database a ogni apertura della pagina (non sulla replica di
Metabase). Dall'alto verso il basso:

- il selettore **«Ultimi 12 mesi» / «Tutto»** (scelta nell'indirizzo della pagina, `?period=all`):
  con **«Tutto»** i pannelli coprono tutto lo storico fino al mese corrente e il **Cash flow** è
  mostrato **per anno** (barre entrate e uscite affiancate, netto a linea); con 12 mesi resta mensile.
  Le transazioni datate oltre la fine del mese corrente restano fuori da tutti i pannelli, anche con
  «Tutto»;
- quattro schede riassuntive: **Entrate**, **Uscite**, **Netto**, **Tasso di risparmio**;
- **Saldo cumulato**: entrate meno uscite, cumulate mese su mese; con «12 mesi» gli ultimi 12 mesi,
  con «Tutto» dall'inizio dello storico;
- **Cash flow**: entrate, uscite e netto. Con «12 mesi» è mensile (ultimi 12 mesi); con «Tutto» è
  **per anno** (barre entrate e uscite affiancate, netto a linea). Un anno in corso è parziale;
- **Spesa per categoria**: grafico a ciambella con le prime 6 categorie più «Altro», nella finestra
  scelta nel selettore;
- **Trend risparmio**: (entrate − uscite) / entrate per ogni mese, nella finestra scelta nel
  selettore; resta mensile anche con «Tutto»;
- **Confronto mese su mese**: spese per categoria dell'ultimo mese che ha transazioni contro il
  precedente (non il mese del calendario, quindi un mese ancora vuoto non svuota il pannello). È una
  **tabella**: Categoria · importo del mese corrente · importo del mese precedente (ognuno con una
  mini-barra, nascosta sugli schermi stretti) · Δ € · Δ %. Le righe sono ordinate per importo
  maggiore dei due mesi; si vedono le prime 8 categorie più una riga «Altre categorie (n)» che le
  somma, e «Mostra tutte» / «Mostra meno» apre o chiude l'elenco. Aumento di spesa in rosso, calo in
  verde, sempre con il segno + / −. Una categoria assente nel mese precedente è «nuova»; una spesa
  azzerata nel mese corrente è «−100%»;
- **Saldo per conto**: saldo attuale di ciascun conto.

I dati arrivano da `GET /insights/panels` e `GET /insights`. I grafici seguono il tema chiaro/scuro
scelto in Impostazioni. Sono complementari alle card di Metabase, non le sostituiscono.

### Transazioni (`/transazioni`)

L'elenco è paginato (50 righe per pagina, pulsanti «Precedente»/«Successiva»). Sopra la tabella:

- **Filtri**, applicati lato server da `GET /transactions`: Mese, Dal / Al, Tipo (Uscite o Entrate),
  Categoria, Conto, Importo min / max, Tag e **Cerca**, una ricerca full-text su commento, tag,
  categoria grezza e conto. Si possono combinare; «Cancella filtri» li azzera. Cambiare un filtro
  riporta alla prima pagina.
- **I filtri vivono nell'indirizzo della pagina**: puoi salvare tra i preferiti una combinazione, e
  il pulsante «indietro» del browser ripercorre le pagine dei risultati.
- **Nuova transazione**: il pulsante accanto al titolo apre il form (Data, Importo, Valuta, Tipo,
  Categoria, Conto, Commento, Tag); la transazione è registrata con origine «Manuale». Se esiste
  già una transazione con gli stessi dati stabili (data, importo, categoria, conto, tipo) il form
  mostra la «gemella» e chiede se inserire comunque («Inserisci comunque»); una data nel futuro va
  confermata («Confermi la data?»).

Da ogni riga si può:

- **Modificare** commento, tag e categoria (unici campi editabili: gli altri, compresi quelli usati
  per riconoscere i duplicati, non si modificano da interfaccia);
- **Eliminare** la transazione (operazione distruttiva, vedi «Conferme a 2 step» più sotto).

### Import (`/import`)

Due sezioni, che usano gli stessi endpoint descritti in «Import mensile My Finance» e «Migrazione
storico»:

Ogni sezione ha in cima il riquadro «Requisiti del file». Gli errori di ogni operazione compaiono in
chiaro sotto i pulsanti, mai come testo tecnico.

- **Import My Finance (mensile)**. Requisiti: file `.xlsx` esportato da My Finance, con i fogli
  «Spese» ed «Entrate» e, in riga 2 di ognuno, le colonne «Data e ora», «Categoria», «Conto»,
  «Importo in valuta predefinita». Di norma un export copre un solo mese: con più mesi il test mostra
  un avviso, non un errore.
  1. Scegli il file e premi **«Test import»**: legge il file e mostra, senza scrivere nulla, mese,
     righe nuove, righe già presenti, righe scartate, spese ed entrate «nel file» e «che verrebbero
     aggiunte» (due numeri distinti), i **possibili doppioni dal master sheet** (righe nuove che
     coincidono con una transazione dello storico già importata: esclusi dalla selezione di default) e
     le categorie da associare. Se il file non va, «Test non superato» elenca i motivi.
  2. **«Importa»** si abilita solo dopo un Test superato sullo stesso file (stessi byte; se scegli
     un altro file il Test va rifatto) e con almeno una riga selezionata (vedi «Scegliere cosa
     importare»). Apre una conferma con mese, righe, spese ed entrate selezionate: «Annulla» o «Importa».
  3. Il Test è una **fotografia**: l'**import reale resta l'autorità**. Se nel frattempo cambiano i
     dati (per esempio unisci due conti), l'esito dell'import può differire dal Test.
- **Import storico (master sheet)**. Requisiti: file `.xlsx` del master sheet, con un foglio
  per anno (nome di 4 cifre, es. «2091»). Si importano tutti i fogli-anno uguali o successivi
  all'«Anno minimo import storico» (Impostazioni), in un solo passaggio; quelli precedenti sono
  elencati come ignorati nel report.
  Intestazioni in riga 1, marcatori dei mesi, righe delle spese e righe «Totale %» per la quadratura.
  1. **«Dry-run»** mostra l'anteprima (periodo, righe, spese ed entrate, righe saltate, quadratura
     mensile in sezioni apribili) e non scrive nulla.
  2. **«Commit»** si abilita solo dopo un Dry-run superato sullo stesso file, e chiede una **conferma**
     con periodo, righe, spese ed entrate prima di scrivere. Per tornare indietro serve un restore da
     backup.
  3. Il Dry-run **legge i tuoi dati in sola lettura** (non scrive nulla) e mostra, per foglio e in
     totale, le righe **nuove**, quelle **già presenti** e i **possibili doppioni da My Finance**
     (chiave: data e importo per le spese; mese e importo per le entrate, vedi «Migrazione storico»).
     I possibili doppioni sono **esclusi dalla selezione di default**; si possono scegliere uno per uno
     (vedi «Scegliere cosa importare» qui sotto). Non serve un ordine fra le due fonti: il controllo
     funziona in entrambe le direzioni. Le «categorie presenti nel file» includono anche categorie che
     hai già associato.
- Le due sezioni scrivono negli stessi dati: mentre una sta importando, i pulsanti dell'altra restano
  disabilitati.

#### Scegliere cosa importare (selezione)

Dopo il Test (My Finance) o il Dry-run (storico) compare sotto l'esito un **albero** Anno > Mese >
Giorno > transazioni, con tutti i livelli chiusi (si aprono con il pulsante di apertura). Ogni livello
ha una casella: spuntandola si selezionano tutte le transazioni che contiene; se ne è spuntata solo
una parte la casella mostra «–» (stato misto).

- **Default**: sono selezionate le righe nuove; i **possibili doppioni** (badge «possibile doppione»)
  no. L'etichetta dice da dove vengono: «My Finance» nello storico, «master sheet» in My Finance.
- **Scorciatoie**: «Tutto», «Solo spese», «Solo entrate» sostituiscono la selezione e **non includono
  mai i possibili doppioni**; «Nessuna» la svuota. Spuntare invece un anno, un mese o un giorno
  seleziona anche i doppioni che contiene: il contatore «doppioni selezionati» lo rende visibile.
- **Contatori sempre visibili**: «Selezionate 12 di 15 transazioni», spese ed entrate con importo,
  doppioni selezionati. Esempio inventato: marzo 2091 con 3 spese e 1 entrata; scegli «Solo spese» e
  il riepilogo passa a «Selezionate 3 di 4».
- **Import/Commit** resta disabilitato con selezione vuota; la conferma riporta righe, spese ed
  entrate selezionate. Se alcune righe selezionate non risultano più importabili (per esempio già
  presenti nel frattempo), l'esito lo segnala.
- **Tastiera** (l'albero è un unico punto di Tab: Tab entra e esce):
  - Freccia giù / Freccia su: nodo visibile successivo / precedente;
  - Freccia destra: apre un gruppo (se è già aperto, va al primo figlio);
  - Freccia sinistra: chiude un gruppo aperto (altrimenti va al genitore);
  - Home / Fine: primo / ultimo nodo visibile;
  - Spazio o Invio: spuntano il nodo, gruppo o transazione.

  Il triangolo ▸ / ▾ di apertura si usa con il mouse. Le aree cliccabili sono alte almeno 24 px.

### Categorie pending (`/categorie-pending`)

Elenca le categorie viste in un import e non ancora mappate (colonne Fonte, Nome sorgente, Assegna a
categoria). Scrivi il nome della categoria canonica, esistente o nuova, e premi «Assegna»: tutte le
transazioni con quel nome vengono aggiornate e gli import futuri lo riconoscono da soli. A elenco
vuoto compare «Nessuna categoria in coda.».

### Conti (`/conti`)

Mostra l'elenco dei conti con il nome sorgente (quello che arriva dall'import) e il nome visualizzato.
«Rinomina» imposta un nome visualizzato personalizzato (`display_name`) per etichette più leggibili in
dashboard e nell'elenco transazioni; il nome sorgente resta sempre visibile e non viene alterato. Due
conti si possono unire e un conto senza transazioni si può eliminare: passi, conseguenze e
annullamento sono nella sezione «Operazioni sui dati» più sotto.

### Backup (`/backup-restore`)

Dall'alto verso il basso:

- **Ultimo backup**: data, origine, esito locale e su Drive (solo per la sessione corrente);
- **Backup ora**: avvia subito un backup manuale;
- **Google Drive** → «Test connessione Drive»: prova di scrittura reale, vedi «Test di connessione a
  Google Drive»;
- **Backup disponibili**: elenco delle coppie `.db`/`.xlsx` locali, con «Restore» e conferma a 2 step;
- **Zona pericolosa** (riquadro rosso): «Elimina un mese» e «Azzera tutti i dati», entrambi con
  backup preventivo, vedi «Operazioni sui dati».

Il funzionamento di backup, retention e restore è nella sezione «Backup e ripristino» sopra.

### Assistente AI (`/assistente-ai`)

Campo di testo per la domanda, pulsante «Chiedi», elenco delle conversazioni salvate a sinistra,
«Nuova conversazione» e «Azzera storico». Sotto ogni risposta la voce «Strumenti usati» mostra da
quali dati è stata costruita. È opzionale e disattivata finché non configuri un provider: tutto, dal
funzionamento al modello «Automatico», alla privacy, è nella sezione «Query AI in linguaggio
naturale» più sotto.

### Finanza (`/finanza`)

Pagina per il PAC e gli obiettivi di risparmio. Usa solo i dati dell'app. Le categorie che la
alimentano le scegli tu in **Impostazioni** → «Finanza»; senza categorie configurate la pagina lo segnala
e rimanda lì.

- **Perimetro.** Due liste di categorie: **Finance +** (entrate finanziarie) e **Finance −** (versamenti,
  per esempio il PAC). Una categoria sta in una sola lista. Le transazioni senza categoria assegnata non
  entrano nei calcoli e sono contate a parte. Un movimento di tipo incoerente (per esempio una Finance −
  di entrata) non entra nei calcoli: il conteggio compare come avviso, con il link alle transazioni.
- **Contributo al risparmio.** Per ogni mese: versamenti Finance − (in valore assoluto) più entrate
  Finance +. Versamenti, entrate e contributo sono mostrati separati. Le card indicano il mese corrente, la
  media del contributo sugli ultimi 3 e 12 mesi chiusi e il tasso di risparmio sui 12 mesi chiusi; il
  grafico mostra gli ultimi 12 mesi chiusi.
- **PAC.** Statistiche su quota investita, costanza dei versamenti, versamento medio e mediano, capacità di
  risparmio e PAC sostenibile. Con pochi mesi di dati alcuni valori restano vuoti.
- **Simulatore PAC (ipotesi tua).** Inserisci importo mensile, anni (da 1 a 50) e rendimento annuo. Il
  rendimento lo scegli tu (predefinito 0): l'app non stima rendimenti. Il risultato mostra quanto versi in
  totale e il valore proiettato, anno per anno. Il campo importo parte precompilato con il PAC sostenibile
  arrotondato all'euro per difetto; sotto 1 € resta vuoto. È una simulazione, non una previsione.
- **Obiettivi (strumento del PAC).** Crei un obiettivo con titolo, importo da raggiungere, data di inizio
  (facoltativa: senza, si parte da oggi) e scadenza (facoltativa). Lo stato indica: **Raggiunto**;
  **Stima** con il mese previsto, al ritmo attuale; **Non raggiungibile al ritmo attuale**; **Dati
  insufficienti** (servono almeno 3 mesi con movimenti Finance). Tutti gli obiettivi usano lo stesso
  contributo: l'app non lo ripartisce tra obiettivi.
- **Scenario: riduci una spesa.** Scegli una categoria di spesa (non una di Finanza) e una percentuale di
  riduzione. L'app mostra la media mensile della spesa, il risparmio mensile che otterresti, il tasso di
  risparmio prima e dopo e, per ogni obiettivo, il mese previsto prima e dopo. Le categorie di sola entrata
  non sono proposte.
- **Consigli AI.** «Genera consigli» chiede all'assistente un commento sui numeri già calcolati: non parte
  mai da solo. Se hai una simulazione PAC, la usa come contesto. All'assistente arrivano solo totali, nomi
  di categorie e titoli degli obiettivi, mai le singole transazioni, i commenti o i conti. Richiede un
  provider AI configurato (altrimenti compare «Consigli AI non disponibili: l'AI non è configurata.»). I
  consigli non indicano prodotti, titoli o fondi. In fondo a ogni risposta compare sempre l'avviso
  **«Indicazioni generali basate sui tuoi dati, non è consulenza finanziaria.»**

### Impostazioni (`/impostazioni`)

L'unico punto di configurazione esposto all'utente: nessun'altra pagina ha un proprio pannello di
impostazioni. Sezioni e campi:

- **Aspetto**: tema chiaro, scuro o di sistema;
- **Dashboard esterne**: URL di Metabase (usato solo come destinazione del link);
- **Parametri ETL**: anno minimo dell'import storico;
- **Backup**: numero di backup da conservare e backup automatico all'avvio;
- **AI**: turni massimi di cronologia, **Modello** (con «Automatico») e «Verifica modelli»;
- **Data e ora**: fuso orario (nome IANA, per esempio `Europe/Rome`);
- **Finanza**: due liste di categorie, **Finance +** (entrate finanziarie) e **Finance −** (versamenti, per
  esempio il PAC). Una categoria non può stare in entrambe; vedi «Finanza» sopra.

«Salva impostazioni» salva tutto insieme; se un valore non è valido non viene salvato nulla e il
messaggio compare accanto al campo. Sotto ogni campo è indicato quando la modifica ha effetto
(subito, dal prossimo backup, al riavvio...). Chiavi, token e identificativi di risorse private
(per esempio la chiave dell'assistente AI) **non compaiono mai come campo**: si forniscono come variabili
d'ambiente (vedi [SECURITY.md](SECURITY.md)) e la pagina mostra solo se sono configurati o no.

### Conferme a 2 step per azioni distruttive

Le operazioni irreversibili — eliminazione di una transazione, restore di un backup e (con finestre dedicate, vedi «Operazioni sui dati») cancellazione di un mese, azzeramento, unione o eliminazione di un conto, azzeramento dello storico chat — richiedono sempre
una conferma esplicita a due passaggi in UI (ADR-0019 punto 6, a specchio del `confirm: true` obbligatorio
già imposto lato backend su `/backup/restore`, ADR-0018 punto 5): un primo clic sul pulsante rosso
("Elimina" / "Restore") apre una finestra di dialogo con il dettaglio dell'operazione (data/importo/categoria
per la transazione, timestamp per il backup) e un avviso esplicito di non reversibilità; solo un secondo
clic, dentro la finestra di dialogo, esegue effettivamente la chiamata. In qualunque momento si può annullare
senza effetti.

### Operazioni sui dati: conti, mesi, azzeramento (e come si annullano)

Quattro operazioni cambiano molti dati in un colpo solo: **unione di due conti** ed **eliminazione di un
conto** (pagina Conti, `/conti`), **cancellazione di un mese** e **azzeramento dei dati** (pagina Backup,
`/backup-restore`, riquadro rosso "Zona pericolosa"). Hanno tutte la stessa forma: una finestra di dialogo
con le conseguenze, un pulsante rosso di conferma, un **backup preventivo** fatto prima di scrivere, e
nessuna modifica se quel backup fallisce.

> [!NOTE]
> Il backup preventivo è la tua rete di sicurezza: il suo timestamp compare nel messaggio di esito e
> serve per annullare l'operazione con un restore (vedi «Come si annulla», sotto).

> [!WARNING]
> Queste operazioni cancellano o ricollocano molti dati in un colpo solo e **non hanno un
> «annulla»**: l'unica via di ritorno è il restore del backup preventivo.

**Unire due conti** (`/conti`)

1. Sulla riga del conto da far sparire (la *sorgente*) scegli il conto che resta (il *target*) nel menu
   "Scegli conto…" e premi "Unisci in…" (resta spento finché non scegli un target).
2. La finestra elenca le conseguenze: le transazioni della sorgente passano al target; il nome sorgente
   diventa un *alias* del target, quindi un import futuro con quel nome finisce sul target e non crea di
   nuovo il doppione; l'eventuale nome visualizzato della sorgente si perde; gli alias già presenti sulla
   sorgente passano al target.
3. Conferma con "Unisci". Il messaggio di esito riporta il timestamp del backup preventivo.

Le transazioni non vengono ricalcolate né duplicate: gli identificativi usati per riconoscere i duplicati
non cambiano, quindi ricaricare lo stesso file di prima non reinserisce nulla.

**Eliminare un conto** (`/conti`): il pulsante "Elimina" è attivo solo sui conti **senza transazioni**
(sugli altri è spento: per quelli si usa l'unione). Eliminare toglie anche gli alias del conto; un import
futuro con quei nomi creerà un conto nuovo. Se nel frattempo il conto ha ricevuto una transazione, la
richiesta viene rifiutata (errore con il conteggio) e non cambia nulla.

**Cancellare un mese** (`/backup-restore` → Zona pericolosa → "Elimina un mese")

1. Scegli il mese e premi "Anteprima": vedi il totale delle transazioni e la ripartizione per tipo
   (Uscite/Entrate) e per origine (My Finance, Storico, Manuale).
2. Premi "Elimina N transazioni di AAAA-MM" (spento se il mese è vuoto) e conferma nella finestra.
3. Se tra l'anteprima e la conferma il numero di transazioni è cambiato, l'operazione viene rifiutata, la
   finestra mostra i conteggi aggiornati e va confermata di nuovo.

**Azzerare tutti i dati** (`/backup-restore` → Zona pericolosa → "Azzera i dati…"): si conferma scrivendo
`AZZERA` (maiuscolo, esatto: con `azzera` il pulsante resta spento). Vengono cancellati transazioni, batch
di import, mappa categorie, categorie pending e categorie. **Restano** conti, alias, impostazioni, chat e obiettivi di risparmio.

**Come si annulla.** Il backup preventivo è la via d'uscita, e il suo timestamp compare nel messaggio di
esito:

1. In `/backup-restore`, nell'elenco "Backup disponibili", trova quel timestamp (il più recente è in cima).
2. Premi "Restore" sulla sua riga e conferma.

Il restore riporta il database **esattamente** a quel momento: perde tutto ciò che è cambiato **dopo**,
non solo l'operazione da annullare (import, modifiche, transazioni manuali, chat fatte nel frattempo;
l'alias creato da un'unione sparisce insieme al resto). Il backup fa tornare lo schema all'ultima versione
(ADR-0034) e la replica di Metabase viene riallineata. Se dopo l'operazione hai lavorato ancora, valuta se ti
conviene rifare a mano ciò che è stato perso.

> [!WARNING]
> **I backup preventivi contano nella retention.** Non vengono ruotati quando li crei, ma ogni backup
> manuale (o all'avvio) conserva solo le `backup_retention` coppie più recenti **di tutta la cartella
> `backups/`**, preventivi compresi. Il valore si legge e si cambia in Impostazioni (`/impostazioni`;
> il default è `12`). Esempio con un valore basso, `3`: dopo un'unione, una cancellazione di mese e un
> azzeramento hai tre preventivi; il successivo "Backup ora" crea la quarta coppia e **cancella la più
> vecchia**, cioè il preventivo dell'unione. Se vuoi poter annullare un'operazione, prima di fare un
> backup manuale o riavviare con "backup all'avvio" attivo, o alzi `backup_retention`, o copi altrove
> la coppia `.db`/`.xlsx` che ti serve. I preventivi restano solo in locale: non vengono caricati su
> Google Drive.

### Rispetto a Metabase

L'interfaccia React non sostituisce Metabase: sono due UI parallele e indipendenti sullo stesso backend
FastAPI (ADR-0004, ADR-0019). Metabase, quando è accesa (opzionale, spenta di default; si accende con `docker compose --profile metabase up -d`), legge dalla replica read-only del database (rigenerata a fine
operazione, non in continuo) ed è pensata per l'esplorazione dashboard/BI più avanzata; l'interfaccia React legge invece
sempre i dati live e aggiunge tutte le funzioni di scrittura descritte sopra (inserimento, modifica e
cancellazione di transazioni, categorie pending, gestione dei conti, backup e restore, operazioni sui
dati) che Metabase, essendo solo di lettura, non offre.

---

## Query AI in linguaggio naturale

Puoi fare domande in italiano sulle tue finanze e ricevere una risposta calcolata a partire dai
tuoi dati reali, non generata a memoria dal modello.

### Come attivarla

La funzione è **disattivata di default**. Per accenderla, imposta in `.env` (mai nel repository)
tre variabili:

- `AI_PROVIDER` — il provider AI da usare (oggi supportato solo `gemini`);
- `AI_API_KEY` — la tua chiave personale del provider scelto, ottenibile dal sito del provider
  stesso;
- `AI_MODEL` — l'identificativo del modello (es. una linea "flash-lite"), con un default già
  impostato. Una volta attiva la funzione, il modello si sceglie anche da
  **Impostazioni** (vedi «Scegliere il modello», sotto): la scelta salvata lì vale più di `AI_MODEL`.

La chiave è **tua**: il progetto non fornisce né usa una chiave propria, e la spesa/uso del
provider è a tuo carico secondo le condizioni d'uso che accetti registrandoti. Se `AI_PROVIDER` è
vuoto o la chiave manca, l'assistente resta semplicemente disattivo: il resto dell'app funziona
esattamente come sempre.

### Come si usa

Dal menu apri la pagina **Assistente AI** (`/assistente-ai`). Scrivi la domanda nel campo di testo
e premi "Chiedi". Dentro una conversazione puoi fare domande di seguito ("e il mese prima?"): le
ultime coppie domanda/risposta vengono rinviate al provider insieme alla nuova domanda, così il
contesto non va ripetuto. Per cambiare argomento premi "Nuova conversazione".

### Mentre aspetti la risposta

Una domanda può richiedere da pochi secondi a un paio di minuti, perché l'assistente può leggere i
dati in più passaggi. Finché aspetti vedi la domanda, un contatore dei secondi e una frase che
cambia con il tempo ("Analisi in corso…", poi "Sto ancora lavorando…", "Le domande ampie richiedono
più passaggi…" e così via). Una piccola indicazione compare anche nel menu laterale, quindi puoi
cambiare pagina: la risposta arriva comunque e la ritrovi in **Assistente AI**. Finché una domanda è
in corso il pulsante "Chiedi" è disabilitato in tutta l'app, così non se ne avviano due insieme.

Ogni domanda finisce con un esito visibile, mai in silenzio:

- **Risposta**: compare sotto la domanda, con il nome del modello che l'ha data.
- **«Servizio AI momentaneamente non disponibile, riprova tra poco.»** (errore 503): il provider è
  sovraccarico o non raggiungibile in questo momento. Non è un difetto dell'app né dei tuoi dati:
  riprova fra poco, oppure scegli "Automatico" (vedi sotto).
- **«La domanda ha superato il tempo massimo di attesa…»** (errore 504): il server si è fermato dopo
  circa due minuti e mezzo. Riprova, anche con una domanda più stretta (per esempio un solo mese).
- **«Nessuna risposta entro 3 minuti…»**: la pagina smette di aspettare. Il testo della domanda torna
  nel campo e puoi rifarla; se la risposta arriva dopo, compare un avviso che dice di non rifarla e
  un link per aprire la conversazione.
- Se l'AI risponde non disponibile: riprova più tardi o scegli un altro modello in **Impostazioni** (`/impostazioni`).

### Data e fuso orario

A ogni domanda l'app dice al provider **la data di oggi e il giorno della settimana**, calcolati nel
tuo fuso orario, così "questo mese" o "ieri" significano ciò che intendi tu. Non viene inviato altro
della tua ora o della tua posizione. Il fuso si cambia da **Impostazioni** → «Data e ora» → «Fuso
orario» (nome IANA, per esempio `Europe/Rome`, che è il valore predefinito); un nome non valido viene
rifiutato con un messaggio accanto al campo e non viene salvato. Vale dalla domanda successiva e anche
per la finestra della dashboard.

### Scegliere il modello

In **Impostazioni** → «AI» il menu «Modello» propone:

- **Automatico** (consigliato): prova i modelli gratuiti in ordine e passa al successivo se quello
  in uso è sovraccarico o non risponde in tempo. Per ogni risposta la pagina mostra quale modello ha risposto.
- un modello preciso dell'elenco: l'app usa sempre e solo quello. Il modello in uso è indicato con
  «(in uso)» anche se nel frattempo è uscito dall'elenco.
- i modelli nuovi scoperti presso Google, mostrati in fondo come **«(da verificare)»** e non
  selezionabili finché non superano la verifica.

**In produzione l'elenco parte dai soli modelli di base**: gli altri modelli di Google entrano nel
menu solo con «Verifica modelli», mai in automatico.

**«Verifica modelli»** ricontrolla, con una breve prova ciascuno, tutti i modelli elencati da
Google. Dopo la verifica una riga riassume gli esiti e ogni modello ha il suo testo:

- **aggiunto all'elenco**: un modello nuovo che risponde entra nel menu e nella catena di
  "Automatico" (anche uno prima escluso che è tornato disponibile);
- **confermato, resta nell'elenco**: già in elenco e ancora funzionante;
- **non più utilizzabile, tolto dall'elenco**: Google lo rifiuta in modo definitivo (non esiste più, o
  non è utilizzabile con questo piano o con l'app); esce dal menu e da "Automatico", anche se era di
  base;
- **nessuna risposta, mantenuto**: un modello già in elenco che in questo momento non risponde
  (servizio sovraccarico) resta dov'è;
- **Google non ha risposto (servizio sovraccarico): riprova più tardi**: un modello nuovo che non ha
  risposto resta "da verificare".

La verifica **consuma quota** del tuo piano (alcune chiamate di prova per ogni modello): usala di rado, quando cerchi
un modello nuovo o dopo un periodo di disservizi. Può durare fino a circa due minuti: non chiudere la
pagina. Una sola verifica alla volta; se ne parte una seconda, risponde subito che una è già in
corso. Gli esiti si salvano in un file nei dati dell'app (non nel database né nel repository).

### Piano gratuito: cosa aspettarsi

Con una chiave del piano **gratuito** di Google le quote dei modelli "Flash" sono basse e il
provider è spesso sovraccarico nelle ore di punta: gli errori 503 di cui sopra sono normali, e
"Automatico" serve proprio a questo.

> [!WARNING]
> Per i servizi **non a pagamento** di Google, i dati inviati (le tue domande e i risultati letti dal
> database) possono essere usati per migliorare i loro prodotti. Se non ti sta bene, usa una chiave a
> pagamento o lascia l'assistente disattivato. Dettagli nella «Nota privacy» più sotto.

### Conversazioni e storico

Ogni conversazione viene salvata **sul tuo disco** (`data/portfolio.db`) e compare nella colonna a
sinistra, con titolo e data dell'ultimo messaggio:

- **Riprendere** una conversazione: cliccala nell'elenco. L'indirizzo della pagina diventa
  `/assistente-ai?sessione=<id>`, quindi puoi anche salvarlo tra i preferiti. La conversazione
  sopravvive al riavvio del container.
- **Eliminare** una conversazione: la ✕ accanto al titolo, senza conferma.
- **Azzerare tutto**: "Azzera storico" cancella tutte le conversazioni e i messaggi, dopo una
  conferma a due passaggi. Non si può annullare. **Attenzione**: l'azzeramento agisce solo sul
  database in uso; i backup già creati e la replica di Metabase possono conservare ancora le chat
  (dettagli in [SECURITY.md](SECURITY.md)).
- Se una conversazione non esiste più (per esempio dopo un restore da un backup precedente) compare
  un avviso e parte una conversazione nuova.
- Se compare l'avviso «Risposta parziale: raggiunto il limite di passaggi di analisi», l'assistente
  ha esaurito i passaggi concessi e risponde con quello che ha letto fin lì: restringi la domanda e
  controlla gli strumenti usati prima di fidarti del numero.

**Quanta memoria ha.** Il numero di coppie rinviate a ogni domanda si regola da **Impostazioni**
(`/impostazioni`, voce «Turni massimi di cronologia», default 6; `0` = nessuna memoria, ogni domanda
indipendente). Più è alto, più dati escono verso il provider a ogni domanda.

Per un uso diretto via riga di comando (o da script) l'endpoint `POST /ai/query` è raggiungibile
con `curl`: il comando è in «Comandi utili da CLI», in fondo.

### Cosa puoi chiedere

L'assistente legge transazioni, conti, categorie e aggregazioni già calcolate dal database.
Esempi di domande realistiche:

- "Quanto ho speso a marzo?"
- "Quali sono le mie entrate totali quest'anno?"
- "Quanto ho speso in alimentari negli ultimi 3 mesi?"
- "Qual è il saldo del conto principale?"
- "Quali sono le categorie di spesa più alte del 2026?"
- "Trovami le transazioni sopra i 200 euro sul conto corrente a gennaio."

### La traccia dei tool: perché è sempre disponibile

Sotto la risposta trovi sempre la voce «Strumenti usati (N)», **chiusa** per non occupare spazio:
cliccala per aprirla e vedere il nome di ogni tool chiamato, gli argomenti (filtri) usati e un
riassunto del risultato. Non è un dettaglio tecnico opzionale:
i modelli linguistici possono sbagliare l'aritmetica o interpretare male un filtro, quindi ogni
numero che vedi in risposta deve restare **ricontrollabile** — puoi verificare da quali dati e con
quali filtri è stata costruita la risposta, invece di doverti fidare a scatola chiusa.

### Garanzia: sola lettura

L'assistente **non può mai scrivere** sul database. Tutti i tool disponibili (`list_transactions`,
`get_insights`, `get_accounts`, `get_categories`) eseguono solo letture: nessuno di essi può
inserire, modificare o cancellare transazioni, conti o categorie. Se in futuro verrà introdotta una
funzione di scrittura assistita da AI, sarà un'altra fase del progetto, con una decisione
documentata a parte e approvazione umana esplicita per ogni modifica.

### Nota privacy

Quando invii una domanda, il backend può interrogare il database e passare i risultati al
provider AI per costruire la risposta. Questi risultati possono includere le **note libere che hai
scritto tu** nei campi commento e tag delle transazioni (utile per rispondere a domande tipo
"quanto ho speso per il regalo di X", ma può contenere dettagli personali). Questo invio avviene
**solo quando premi "Chiedi"**, mai in background o in automatico (fa eccezione "Verifica modelli",
che parla con Google solo quando la premi). Per il dettaglio completo su
cosa esce dalla rete locale, verso chi e come rendere il flusso più restrittivo, vedi
[SECURITY.md](SECURITY.md).

### Se non è configurata

Se provi a usare l'assistente senza aver impostato `AI_PROVIDER`/`AI_API_KEY`/`AI_MODEL`, ricevi un
errore esplicito e comprensibile invece di un malfunzionamento silenzioso o un crash. Il resto
dell'applicazione (transazioni, insight, backup, dashboard) continua a funzionare senza alcuna
limitazione: l'assistente AI è un componente opzionale, non una dipendenza del resto del sistema.

---

## Comandi utili da CLI

```bash
# Health check backend
curl http://localhost:8000/health

# Log dei container (utile per diagnosticare avvio lento/errori)
docker compose logs -f backend
docker compose logs -f metabase   # solo con il profilo metabase acceso

# Stato/salute dei container
docker compose ps

# Migrazioni Alembic (dentro il container backend)
docker compose exec backend alembic upgrade head
docker compose exec backend alembic revision -m "descrizione"   # ogni schema change (ADR-0003)

# Riavvio dopo modifiche al codice
docker compose up -d --build

# Query AI via CLI (se configurata, vedi sopra)
curl -X POST http://localhost:8000/ai/query \
  -H "Content-Type: application/json" \
  -d '{"question": "Quanto ho speso questo mese?"}'
```
