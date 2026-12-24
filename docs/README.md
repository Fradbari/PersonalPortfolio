# Documentazione — Personal Portfolio

Indice dei documenti del progetto. Per una panoramica (cos'è, stack, avvio rapido, limiti noti) parti
dal [README del repository](../README.md).

| File | Descrizione | Quando consultarlo |
|------|-------------|---------------------|
| [../README.md](../README.md) | Panoramica del progetto, avvio rapido, mappa dei documenti, limiti noti, privacy | Per la prima volta che apri il repository |
| [GETTING_STARTED.md](GETTING_STARTED.md) | Guida avvio da zero: prerequisiti, docker compose (con diagramma del primo avvio), primo accesso, problemi comuni | Al primo setup del progetto |
| [USER_GUIDE.md](USER_GUIDE.md) | Guida funzionale con indice: come usare ogni funzionalità e ogni pagina dell'interfaccia (import, dashboard, backup, operazioni sui dati, assistente AI, impostazioni) | Per capire come usare una funzionalità specifica |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Piano architetturale, mappa fasi, stato avanzamento vivo, prompt di ripresa sviluppo | Prima di riprendere il lavoro o capire il quadro d'insieme |
| [DECISIONS.md](DECISIONS.md) | Registro ADR (Architecture Decision Records) — perché ogni scelta tecnica è stata presa | Quando serve capire il «perché» dietro una scelta tecnica |
| [SECURITY.md](SECURITY.md) | Policy secret/credenziali, hook pre-commit, dati personali nel repository pubblico, **campi sensibili nella UI** (whitelist/blacklist `/settings`), flusso dei dati verso il provider AI | Prima di gestire secret, esporre una configurazione in interfaccia o modificare l'enforcement |
| [RASPBERRY-PI.md](RASPBERRY-PI.md) | Runbook deploy Raspberry Pi 4 arm64 (Fase 7, non ancora validata su hardware) | Quando si esegue il deploy/validazione su hardware Raspberry Pi |

Fuori da `docs/`:

| File | Descrizione |
|------|-------------|
| [../frontend/README.md](../frontend/README.md) | Sviluppo del frontend: comandi, proxy di sviluppo, mappa delle route, convenzioni |
| [../backend/README.md](../backend/README.md) | Sviluppo del backend: struttura, endpoint per router, flusso di `/ai/query` |
| [../CLAUDE.md](../CLAUDE.md) | Regole non negoziabili del progetto e istruzioni per l'assistente di sviluppo |

## docs/superpowers/

Contiene i plans/specs storici, uno per fase. Non serve dettagliarli qui: vedi
[superpowers/README.md](superpowers/README.md) per l'indice. Piano del blocco 14.4 (import con dry-run,
confronto mese su mese): [superpowers/plans/ux-import-dashboard-plan.md](superpowers/plans/ux-import-dashboard-plan.md).
Piano del blocco 14.5 (import storico multi-foglio, selettore periodo della dashboard, cash flow annuale,
selezione delle transazioni nell'import, doppioni tra fonti): [superpowers/plans/storico-anni-dashboard-plan.md](superpowers/plans/storico-anni-dashboard-plan.md).

## Stato

Versione `0.1.0-phase14.5` (fase 14). Il backend, l'interfaccia, il backup, la chat AI con storico e le
operazioni sui dati sono completi. La roadmap F8-F14 è organizzata in tre blocchi: i Blocchi 1
(`data-ops`) e 2 (`ai-chat-ux`) sono chiusi e mergiati su `master`, come i blocchi `ux-import-dashboard`
(14.4) e `storico-anni-dashboard` (14.5, mergiato su `master` il 2026-12-08); il Blocco 3 (`metabase-optional`,
Metabase spenta di default) è chiuso sul branch, in attesa di merge. F7 (Raspberry Pi arm64) è parcheggiata in attesa
dell'hardware, non è bloccante.

Lo stato vivo, i debiti tecnici aperti e il prompt di ripresa sono in
[ARCHITECTURE.md](ARCHITECTURE.md): è lì, non qui, che si aggiorna.
