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
- **Componenti UI.** La CLI shadcn non è inizializzata (nessun `components.json`): i componenti
  nuovi si portano a mano in `src/components/ui/`, come già `button.tsx` e `alert-dialog.tsx`.
  Tailwind resta alla v3.
- **Filtri nell'URL.** Lo stato dei filtri della pagina Transazioni vive in `useSearchParams` e
  alimenta la `queryKey` di TanStack Query: niente `useState` parallelo all'URL, che divergerebbe al
  primo «indietro» del browser. Ogni combinazione di filtri è un permalink.
- **Impostazioni.** `/impostazioni` (dati da `GET/PUT /settings`) è l'unico punto di configurazione
  esposto all'utente: nessun'altra pagina costruisce un proprio pannello di impostazioni. I secret
  compaiono solo come badge «configurato / non configurato», **mai come campo di input**. Accanto a
  ogni campo va indicato quando la modifica ha effetto (subito o al riavvio).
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
