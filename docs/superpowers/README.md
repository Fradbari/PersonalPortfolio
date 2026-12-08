# Superpowers — Archivio Spec & Piani

Archivio storico di spec e piano implementativo per fase, prodotto dal workflow
Subagent-Driven Development (SDD).

## Convenzione naming

- **Spec**: `{data}-{fase}-{nome}-design.md` (`docs/superpowers/specs/`)
- **Piano implementativo**: `{data}-{fase}-{nome}.md` (`docs/superpowers/plans/`)

## Indice per fase

| Fase | Spec | Piano | Stato |
|------|------|-------|-------|
| F4 — Backup automation | [2026-07-14-backup-automation-design.md](specs/2026-07-14-backup-automation-design.md) | [2026-07-14-backup-automation.md](plans/2026-07-14-backup-automation.md) | ☑ |
| F5 — UI React | [2026-07-15-f5-react-ui-design.md](specs/2026-07-15-f5-react-ui-design.md) | [2026-07-15-f5-react-ui.md](plans/2026-07-15-f5-react-ui.md) | ☑ |
| F6 — AI NL query | [2026-07-18-f6-ai-nl-query-design.md](specs/2026-07-18-f6-ai-nl-query-design.md) | [2026-07-18-f6-ai-nl-query.md](plans/2026-07-18-f6-ai-nl-query.md) | ☑ |
| F7 — Raspberry arm64 | [2026-07-20-f7-raspberry-arm64-design.md](specs/2026-07-20-f7-raspberry-arm64-design.md) | [2026-07-20-f7-raspberry-arm64.md](plans/2026-07-20-f7-raspberry-arm64.md) | ◐ parcheggiata, attesa hardware |
| Roadmap F8-F14 | [2026-07-21-f8-f14-roadmap-design.md](specs/2026-07-21-f8-f14-roadmap-design.md) | — | ☑ |
| Blocco A — F8-F9 | [2026-07-21-f8-f9-detail-spec.md](specs/2026-07-21-f8-f9-detail-spec.md) | [f8-f9-implementation-plan.md](plans/f8-f9-implementation-plan.md) | ☑ |
| Blocco B — F11-F13 | [2026-07-25-f11-f12-f13-detail-spec.md](specs/2026-07-25-f11-f12-f13-detail-spec.md) | [f11-f12-f13-implementation-plan.md](plans/f11-f12-f13-implementation-plan.md) | ☑ |
| Blocco C — F10+F14 | [2026-10-14-f10-f14-detail-spec.md](specs/2026-10-14-f10-f14-detail-spec.md) | [f10-f14-implementation-plan.md](plans/f10-f14-implementation-plan.md) | ☑ chiuso e mergiato (`c18a86c`) |
| Blocco 14.4 — ux-import-dashboard | (ADR-0042) | [ux-import-dashboard-plan.md](plans/ux-import-dashboard-plan.md) | ☑ chiuso e mergiato (`c5be4be`) |
| Blocco 14.5 — storico-anni-dashboard | (ADR-0043) | [storico-anni-dashboard-plan.md](plans/storico-anni-dashboard-plan.md) | ☑ chiuso e mergiato su `master` (`dc3c838`, 2026-12-08): import storico multi-foglio, selettore periodo dashboard («12 mesi» / «Tutto») e cash flow annuale, selezione transazioni nell'import, doppioni tra fonti; ADR-0043 `Accepted` |

## Nota

Questi documenti sono lo storico immutabile della fase al momento della progettazione:
**non vanno aggiornati retroattivamente**. Lo stato vivo del progetto è mantenuto in
[docs/ARCHITECTURE.md](../ARCHITECTURE.md).

Per la guida funzionale d'uso di ogni fase (F1-F6) vedi [docs/USER_GUIDE.md](../USER_GUIDE.md); per
l'avvio del progetto [docs/GETTING_STARTED.md](../GETTING_STARTED.md).

Le fasi F0, F1, F2, F3 e F-DEBT non hanno spec/piano in questo archivio: sono fasi
precedenti all'adozione del workflow SDD o gestite con modalità diverse.
