# Piano `metabase-optional` — Blocco 3 (14.6): Metabase opzionale, spenta di default

- Branch: `metabase-optional`, da `master` dopo la 14.5; blocco 14.6; non cambia `app.version`
- Data: 2026-11-25
- ADR: **ADR-0041** (`Proposed` nella sessione di piano, `Accepted` in T3 dopo la review finale)
- Metodo: `superpowers:subagent-driven-development`, review dopo ogni task
- Schema: **nessuna** revision. Codice backend: **nessuna** modifica. `phase` e `app.version`
  **invariati** (il backend non cambia)

## 1. Contesto

La dashboard React di F13 copre le quattro card native di F3; Metabase resta utile solo per SQL ad
hoc, domande salvate, drill-down ed export arbitrari. È il servizio più pesante del compose (JVM,
`-Xmx1g`, `mem_limit: 2g`) e il rischio principale sul Pi 4 (ADR-0025, P1/P2). ADR-0041 la rende
opzionale: `docker compose up -d` avvia solo il backend, `--profile metabase` la riaccende. La replica
read-only resta (ADR-0004/0017) e il debito 7 è già chiuso dal Blocco 1.

## 2. Stato verificato (letto il 2026-11-25, da riconfermare in T0)

- `docker-compose.yml`: servizio `metabase` (immagine `metabase/metabase:v0.62.4`,
  `container_name: pp-metabase`, porta `${METABASE_PORT:-3000}`, bind mount `./replica:/replica:ro` e
  `./metabase-data:/metabase-data`, `JAVA_OPTS: -Xmx1g`, `mem_limit: 2g`, `depends_on: backend`,
  healthcheck con `start_period: 900s`). Nessun `profiles`. Commenti da aggiornare: commento di testata del file e commento di sezione sopra il servizio `metabase` ("Metabase: Fase 3").
- Il backend non dipende da Metabase: nessun `depends_on` verso `metabase`, nessun test del backend
  legge `docker-compose.yml`.
- `metabase_url` è un'impostazione di `/settings` (`frontend/src/pages/Settings.tsx`, campo
  "URL Metabase"); nessuna pagina mostra un collegamento a Metabase.
- Documenti attivi che descrivono Metabase come sempre accesa o che danno il comando di avvio:
  `CLAUDE.md` (sezione Stack e "Comandi"), `docs/GETTING_STARTED.md` (sezione di avvio e tabella dei
  servizi), `docs/USER_GUIDE.md`, `docs/RASPBERRY-PI.md` (comando standard e misura P1/P2),
  `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `README.md`, `.claude/agents/dashboard-agent.md`,
  commento di testata di `frontend/src/pages/Dashboard.tsx`. Piani e spec storici in `docs/superpowers/`
  **non** si aggiornano.

## 3. Decisioni finali (ADR-0041)

1. `profiles: ["metabase"]` sul servizio `metabase`; il resto del servizio identico.
2. Replica e refresh invariati.
3. `metabase_url` invariata in `/settings`; UI invariata.
4. ADR-0025 Modello A: "Metabase spenta" diventa il default su ogni host; P1 e P2 chiusi **per
   scelta**; il protocollo di misura vale per chi accende il profilo.
5. ADR-0030 p.8 realizzato: dashboard React come superficie analitica di default.
6. Transizione in produzione con `--profile metabase stop` + `rm -f`, solo con l'ok dell'utente;
   `./metabase-data` resta sull'host.

## 4. Task

Nessuno stack di prova: il backend non cambia, e le verifiche del compose sono statiche. Comandi
`config` solo nelle forme `--quiet`, `--services` o con estrazione di un campo (il `config` completo
stamperebbe le variabili d'ambiente risolte). `<scratch>`: directory temporanea fuori dal repo e
fuori da qualunque cartella sincronizzata da OneDrive (debito 18), cancellata a fine blocco (T3).
Nessun accesso al DB vivo in tutto il blocco.

### T0 — Branch e verifiche di partenza [main]

`git switch -c metabase-optional`. Salvare nella scratch la forma attuale del servizio, senza
variabili del backend:

```bash
docker compose config --format json | python -c "import json,sys; s=json.load(sys.stdin)['services']['metabase']; print(json.dumps(s, sort_keys=True))" > <scratch>/metabase-before.json
```

Verifica: `git status --short` vuoto; `docker compose config --services` → `backend` e `metabase`;
`cd backend && python -m pytest -q` verde (numero registrato).

### T1 — Profilo Compose [dashboard-agent]

File: `docker-compose.yml`. `profiles: ["metabase"]` sul servizio `metabase`; commenti di testata
del file e di sezione del servizio aggiornati: avvio standard senza Metabase, `--profile metabase` per
accenderla, dashboard salvate in `./metabase-data`.

Verifica:

```bash
docker compose config --quiet
docker compose config --services                       # atteso: solo backend
docker compose --profile metabase config --services    # attesi: backend e metabase
docker compose --profile metabase config --format json | python -c "import json,sys; s=json.load(sys.stdin)['services']['metabase']; s.pop('profiles', None); print(json.dumps(s, sort_keys=True))" > <scratch>/metabase-after.json
```

`<scratch>/metabase-before.json` e `<scratch>/metabase-after.json` identici (confronto con `diff`):
il servizio cambia solo per `profiles`.

### T2 — Documentazione [dashboard-agent]

File: `CLAUDE.md` (Stack, "Comandi"), `docs/GETTING_STARTED.md` (presupposto: pp-metabase healthy),
`docs/USER_GUIDE.md`, `docs/RASPBERRY-PI.md` (checklist: si aspetta pp-metabase healthy),
`docs/ARCHITECTURE.md` (stack, F3, punti aperti P1/P2 di F7), `docs/SECURITY.md` (solo se descrive la
porta 3000 come sempre esposta), `README.md` (diagramma Mermaid e tabella dei servizi), `docs/README.md`,
`.claude/agents/README.md`, `.claude/agents/dashboard-agent.md`, `.claude/agents/react-ui-agent.md`,
`.github/copilot-instructions.md`, commento di testata di `frontend/src/pages/Dashboard.tsx`.

Regola di ricerca per il perimetro completo: `git grep -l -i metabase -- '*.md'`, escludendo
`docs/superpowers/` e `docs/DECISIONS.md` (storici). `backend/README.md` e `frontend/README.md` non
citano Metabase: restano fuori salvo match.

- Ovunque Metabase sia descritta come sempre accesa: "opzionale, spenta di default; si accende con
  `docker compose --profile metabase up -d`".
- `docs/RASPBERRY-PI.md`: il comando standard resta `docker compose up -d --build` (ADR-0024 p.1); la
  misura di P1/P2 si fa solo accendendo il profilo, e la raccomandazione "fermare Metabase" diventa il
  default.
- `docs/ARCHITECTURE.md`: P1 e P2 chiusi per scelta (ADR-0041 p.4), non per misura.

Verifica: `git grep -n -i "metabase" -- CLAUDE.md README.md docs/GETTING_STARTED.md docs/USER_GUIDE.md docs/RASPBERRY-PI.md docs/SECURITY.md docs/ARCHITECTURE.md .claude/agents/dashboard-agent.md`
riletto dal main: nessuna frase residua che dia Metabase per sempre accesa;
`cd frontend && npm run build` (il commento di `Dashboard.tsx` non cambia il bundle).

## 5. Review finale, ADR e gate

### T3 — Review finale e ADR

Whole-branch su `git diff master...HEAD`, con il tool `Agent` e **`model: "opus"`**. Prescrizioni:
servizio `metabase` invariato salvo `profiles`; nessun file del backend toccato; replica e refresh
intatti; nessun documento storico riscritto; nessun riferimento a `.env` o ai secret. Dopo la review:
**ADR-0041 → `Accepted`**; `CLAUDE.md` (fase corrente) e prompt di ripresa allineati.

### Gate finali

1. `git diff --stat master -- backend/` vuoto; suite pytest verde con lo stesso numero di T0.
2. `docker compose config --quiet` senza errori; `--services` con e senza profilo come in T1.
3. `cd frontend && npm run build` pulito.
4. `git add -A`, poi `git grep -i patrimon -- '*.py' '*.ts' '*.tsx'` → nessun match.
5. `git grep -E "GOOGLE_API_KEY|GEMINI_API_KEY"` → solo occorrenze dentro un divieto.

**STOP**: merge, push e qualunque comando sullo stack di produzione solo con l'ok esplicito
dell'utente.

### Merge e transizione del container in produzione

Merge `--no-ff` su `master` solo con l'ok dell'utente; nessun push salvo richiesta.

**Transizione (avvertenza):** dopo il merge, `docker compose stop` / `docker compose down` senza
`--profile metabase` **NON** ferma `pp-metabase`. Lo stop e il rm dei passi 1-2 si fanno quindi subito
dopo il merge, prima di qualunque rebuild.

Poi, **solo con l'ok dell'utente**:

1. `docker compose --profile metabase stop metabase`
2. `docker compose --profile metabase rm -f metabase`
3. verifica: `docker ps -a --filter name=pp-metabase` vuoto; `pp-backend` in esecuzione con
   `RestartCount` invariato (il backend non si riavvia); `/health` = 200; la cartella
   `./metabase-data` esiste ancora (si controlla solo la presenza, senza leggerne il contenuto).

Prova facoltativa di riaccensione, solo su richiesta dell'utente: `docker compose --profile metabase
up -d`, healthcheck `healthy`, dashboard salvate presenti, poi di nuovo i passi 1-2.

## 6. Vincoli

`.env`, `.env.example` e `secrets/`: mai letti, scritti o nominati dagli agenti. `docker compose
config` mai in forma completa. CLI docker (niente MCP). I subagent non hanno shell: comandi, build e
gate li esegue il main. Nessuna modifica al backend né allo schema. `./metabase-data` mai cancellata.
Niente heredoc: `Write`/`Edit`. Dubbi → STOP e chiedi.

## 7. Prompt di avvio EXEC

```
Personal Portfolio, Blocco 3 `metabase-optional`. Fonte di verità: CLAUDE.md. Piano:
docs/superpowers/plans/metabase-optional-plan.md; ADR-0041 in docs/DECISIONS.md (Proposed).

PRIMA DI TUTTO riconferma lo stato (§2 del piano): servizio metabase senza profiles, backend
indipendente da Metabase. Se non corrisponde → STOP.

ESEGUI con superpowers:subagent-driven-development, review dopo ogni task:
- T0 branch `metabase-optional`, forma attuale del servizio metabase salvata nella scratch
- T1 profiles: ["metabase"] nel compose; servizio identico salvo profiles (diff JSON)
- T2 documentazione attiva (elenco nel piano); piani e spec storici non si toccano
- T3 review finale con Agent model "opus", ADR-0041 → Accepted, gate 1-5

REGOLE
- nessuna modifica a backend, schema, version o phase
- replica read-only e refresh invariati; metabase_url invariata
- docker compose config solo con --quiet, --services o estrazione di un campo
- I subagent non hanno shell: comandi, build e gate li esegui tu
- ./metabase-data mai cancellata; DB vivo mai toccato
- <scratch> fuori dal repo e da OneDrive (debito 18), cancellata a fine blocco
- .env, .env.example, secrets/: mai letti né nominati; niente heredoc (Write/Edit)

STOP finale: niente merge, push o comandi sullo stack di produzione (stop/rm di pp-metabase)
senza ok esplicito. Dubbi → STOP e chiedi.
```
