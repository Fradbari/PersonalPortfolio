# Frontend — Personal Portfolio

Interfaccia React del progetto (8 pagine: Dashboard, Transazioni, Import, Categorie pending, Conti,
Backup, Assistente AI, Impostazioni). Questo file riguarda **solo lo sviluppo del frontend**: per
usare l'app vedi [../docs/USER_GUIDE.md](../docs/USER_GUIDE.md), per avviarla
[../docs/GETTING_STARTED.md](../docs/GETTING_STARTED.md), per il quadro d'insieme il
[README](../README.md) del repository.

In produzione il frontend **non gira standalone**: l'immagine Docker del backend lo compila
(`npm ci && npm run build`) e FastAPI lo serve sulla stessa porta 8000
([ADR-0019](../docs/DECISIONS.md)). La porta 5173 esiste solo in sviluppo.

## Stack

React 19, TypeScript, Vite, TanStack Query, React Router, Tailwind **v3**, Recharts 3, Radix UI
(alert dialog). Lint con Oxlint.

## Sviluppo locale

Serve Node.js. Il dev server inoltra le chiamate API a un backend già in esecuzione (di default
quello di `docker compose up -d` su `http://localhost:8000`).

```bash
cd frontend
npm install            # oppure npm ci, per installare esattamente le versioni del lockfile
npm run dev            # dev server con hot-reload su http://localhost:5173
npm run build          # controllo dei tipi (tsc -b) + build di produzione in dist/
npm run lint           # Oxlint
npm run preview        # serve localmente la build
```

Non c'è uno script di test del frontend: i test automatici sono nel backend (`pytest`).

**Proxy di sviluppo.** `vite.config.ts` inoltra al backend i percorsi API (`/transactions`,
`/accounts`, `/insights`, `/categories`, `/import/...`, `/backup/...`, `/settings`, `/ai`, ...).
Per puntare a un altro backend, per esempio uno stack di prova su un'altra porta:

```bash
PP_PROXY_TARGET=http://localhost:8001 npm run dev
```

### Mappa delle route

Definite in `src/App.tsx`; ogni pagina è in `src/pages/`. Gli endpoint sono quelli chiamati dalla
pagina (elenco completo per router in [../backend/README.md](../backend/README.md)).

| Route | Componente | Endpoint principali |
|---|---|---|
| `/` | `Dashboard.tsx` | `GET /insights/panels` (più `GET /insights` per il saldo per conto); selettore «Ultimi 12 mesi» / «Tutto» in `?period=all` |
| `/transazioni` | `Transactions.tsx` | `GET` `POST /transactions` (`POST` = form manuale), `PUT` `DELETE /transactions/{id}`, `GET /categories`, `GET /accounts` |
| `/import` | `Import.tsx` (parti condivise in `components/import/ImportParts.tsx`) | `POST /import/my-finance`, `POST /import/my-finance/dry-run`, `POST /import/historical/dry-run`, `POST /import/historical/commit` |
| `/categorie-pending` | `CategoriesPending.tsx` | `GET /categories/pending`, `POST /categories/pending/{id}/resolve` |
| `/conti` | `Accounts.tsx` | `GET /accounts/overview`, `PATCH` `DELETE /accounts/{id}`, `POST /accounts/{id}/merge` |
| `/backup-restore` | `Backup.tsx` | `GET` `POST /backup`, `GET /backup/last`, `POST /backup/gdrive-test`, `POST /backup/restore`, `GET` `DELETE /data/months/{ym}`, `POST /data/reset` |
| `/assistente-ai` | `AiAssistant.tsx` | `POST /ai/query`, `GET` `DELETE /ai/sessions`, `GET` `DELETE /ai/sessions/{id}` |
| `/impostazioni` | `Settings.tsx` | `GET` `PUT /settings`, `GET /ai/models`, `POST /ai/models/verify` |

**Routing.** Nessuna route dell'interfaccia può avere lo stesso percorso esatto di un endpoint API
(ADR-0033): le pagine hanno nomi italiani (`/transazioni`, `/impostazioni`, `/backup-restore`...), gli
endpoint inglesi. Se aggiungi una pagina, aggiorna anche `SPA_ROUTES` in `backend/app/main.py` e
l'elenco del proxy in `vite.config.ts`: un test backend (`test_vite_proxy_spa.py`) controlla che non
ci siano collisioni.

## Convenzioni

- **Temi (ADR-0026).** `darkMode: 'class'` e token semantici CSS in `src/index.css` (`:root` +
  `.dark`, formato HSL triplo, sintassi Tailwind v3): `--background`, `--foreground`, `--card`,
  `--muted`, `--border`, `--primary`, `--destructive`, `--success`, `--chart-1 … --chart-5`. Si usano
  utility semantiche (`bg-background`, `text-foreground`, `border-border`), **mai colori hardcoded**.
  `ThemeProvider` gestisce `light | dark | system`; uno script inline in `index.html` applica la
  classe prima del bundle, per evitare il lampo bianco al reload.
- **Grafici.** Nessun grafico dichiara colori propri: tutti usano `src/lib/chart-config.ts`. Un
  `stroke="#..."` in una modifica è un difetto.
- **Pagina Import (ADR-0042).** `components/import/ImportParts.tsx` raccoglie le parti di sola vista
  (errore in chiaro, dialog di conferma, riepilogo, elenchi): la UI non mostra mai JSON grezzo né testo
  d'eccezione, solo il `detail`/`reasons` fissato dal backend.
- **Selezione delle transazioni (ADR-0043).** `components/import/SelectionTree.tsx` è l'albero
  Anno > Mese > Giorno condiviso dai due import (My Finance e storico), alimentato da `selectable_rows`
  del dry-run. Segue il pattern WAI-ARIA `tree`: `ul[role=tree]`, `li[role=treeitem]` con `aria-checked`
  (`true`, `false`, `mixed`) e `aria-expanded` solo sui gruppi, `ul[role=group]` per i figli. Tastiera:
  frecce su/giù per spostarsi, → e ← per espandere, comprimere o risalire di livello, `Home`/`End` per
  il primo e l'ultimo elemento visibile, `Invio` o `Spazio` per (de)selezionare. Le scorciatoie «Tutto»,
  «Uscite», «Entrate» e «Nessuna» sostituiscono la selezione.
- **Logica dell'albero (`lib/selection-tree.ts`).** Funzioni pure, senza React: `buildTree` costruisce
  l'albero dalle righe, `defaultSelection` seleziona le righe che non sono possibili doppioni (`overlap: false`),
  `checkState` e `toggleIds` gestiscono lo stato a tre valori dei gruppi, `shortcutSelection` applica le
  scorciatoie, `selectionTotals` calcola i totali della selezione e `visibleNodes` restituisce i nodi visibili.
  Il componente è solo vista: la selezione inviata al commit è l'elenco di `id` (`selected_ids`), che il
  backend ricontrolla.
- **Aggregazione annuale (`lib/aggregate-by-year.ts`).** `aggregateByYear` somma i punti mensili del Cash flow
  per anno (chiave `YYYY-MM`, nessun `Date`, somme in centesimi interi) ed è usata con il periodo «Tutto»
  (`period=all`). Restituisce lista vuota se non ci sono dati, senza anni inventati. `cashFlowDomain` calcola il
  dominio dell'asse. Le convenzioni dei segni sono quelle di `GET /insights/panels`.
- **Periodo della dashboard.** Lo stato sta nell'URL (`?period=all`, assente = ultimi 12 mesi) e alimenta la
  `queryKey` di TanStack Query, come i filtri di Transazioni. «Tutto» chiede `/insights/panels?months=600`
  (massimo ammesso dal backend), mentre il Cash flow passa alla vista annuale.
- **Confronto mese su mese.** La logica (delta € e %, casi `new`/`cleared`) è pura in
  `src/lib/month-over-month.ts`; `MonthOverMonthPanel.tsx` è solo vista. Il contratto di
  `/insights/panels` non cambia.
- **Componenti UI.** La CLI shadcn non è inizializzata (nessun `components.json`): i componenti
  nuovi si portano a mano in `src/components/ui/`, come già `button.tsx` e `alert-dialog.tsx`.
  Tailwind resta alla v3.
- **Filtri nell'URL.** Lo stato dei filtri della pagina Transazioni vive in `useSearchParams` e
  alimenta la `queryKey` di TanStack Query: niente `useState` parallelo all'URL, che divergerebbe al
  primo «indietro» del browser. Ogni combinazione di filtri è un permalink.
- **Impostazioni.** `/impostazioni` (dati da `GET/PUT /settings`) è l'unico punto di configurazione
  esposto all'utente: nessun'altra pagina costruisce un proprio pannello di impostazioni. I secret
  compaiono solo come badge «configurato / non configurato», **mai come campo di input**. Accanto a
  ogni campo va indicato quando la modifica ha effetto: **subito**, **dal prossimo backup** o **al
  riavvio** (come descritto nella sezione «Impostazioni» di
  [../docs/USER_GUIDE.md](../docs/USER_GUIDE.md)).
- **Nomenclatura.** Il dato disponibile è un **saldo cumulato** di entrate e uscite: nel database non
  esistono asset né passività, quindi nessuna etichetta, tooltip o titolo deve suggerire di più.
- **Operazioni distruttive** (eliminare una transazione, restore, azzeramento...) passano da una
  conferma a 2 step con `alert-dialog`.

## Lint: regole con type-awareness (facoltativo)

Per attivare le regole di lint che usano i tipi, installa `oxlint-tsgolint` e modifica
`.oxlintrc.json`:

```json
{
  "$schema": "./node_modules/oxlint/configuration_schema.json",
  "plugins": ["react", "typescript", "oxc"],
  "options": {
    "typeAware": true
  },
  "rules": {
    "react/rules-of-hooks": "error",
    "react/only-export-components": ["warn", { "allowConstantExport": true }]
  }
}
```

Elenco completo delle regole: [documentazione Oxlint](https://oxc.rs/docs/guide/usage/linter/rules).
