import path from 'path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Target del proxy di sviluppo: un'unica costante per tutte le chiavi. Default = backend di
// produzione (8000); per puntare a uno stack separato (es. pp-debt su 8001):
//   PP_PROXY_TARGET=http://localhost:8001 npm run dev
// Niente prefisso VITE_: vite.config.ts gira in Node e legge process.env direttamente,
// mentre le variabili VITE_* verrebbero esposte al bundle client.
const PROXY_TARGET = process.env.PP_PROXY_TARGET ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    proxy: {
      '/transactions': PROXY_TARGET,
      '/accounts': PROXY_TARGET,
      '/insights': PROXY_TARGET,
      '/categories': PROXY_TARGET,
      // DEBT-04: il bare '/import' collideva con la pagina SPA "/import" (stesso
      // path esatto) — un reload diretto veniva intercettato dal proxy e inoltrato
      // al backend, che non ha un handler GET "/import" esatto -> 404 invece della
      // SPA. Fix: nessun endpoint reale e' mai bare "/import" (sempre
      // "/import/my-finance" o "/import/historical/*"), quindi proxare solo i
      // sotto-path specifici elimina la collisione senza perdere copertura API.
      '/import/my-finance': PROXY_TARGET,
      '/import/historical': PROXY_TARGET,
      // '/backup': la collisione di path ESATTO con la pagina SPA non esiste piu' da
      // quando questa e' su '/backup-restore' (ADR-0033). Resta pero' una collisione di
      // PREFISSO: il matching di Vite e' "path.startsWith(chiave)", quindi la chiave
      // '/backup' come stringa semplice intercetterebbe anche '/backup-restore' (che
      // inizia per '/backup') e la instraderebbe erroneamente al backend invece di
      // lasciarla al fallback SPA di Vite. bypass esclude solo quell'esatta route SPA
      // (confronto sul PATHNAME, quindi anche '/backup-restore?x=1' resta alla SPA);
      // l'endpoint reale e i suoi sotto-path ('/backup', '/backup/restore') passano
      // regolarmente al backend.
      '/backup': {
        target: PROXY_TARGET,
        bypass: (req) => ((req.url ?? '').split('?')[0] === '/backup-restore' ? req.url : undefined),
      },
      '/settings': PROXY_TARGET,
      '/health': PROXY_TARGET,
      // '/ai': prefisso API per POST /ai/query (F6). La pagina SPA e' su
      // '/assistente-ai', stringa diversa che non inizia per '/ai' (il secondo
      // carattere e' 's', non 'i') -> nessuna collisione per prefisso come in
      // ADR-0022, non serve il pattern bypass usato per '/backup'.
      '/ai': PROXY_TARGET,
      // '/data': prefisso API per GET/DELETE /data/months/{ym} e POST /data/reset
      // (data-ops, ADR-0038). Nessuna route SPA inizia per '/data' (le pagine sono in
      // italiano, ADR-0033) -> nessuna collisione di path esatto ne' di prefisso, non
      // serve il pattern bypass. Un test backend (test_vite_proxy_spa.py) lo verifica.
      '/data': PROXY_TARGET,
      // '/finance': API della pagina "/finanza". Non e' un prefisso di "/finanza"
      // ('financ' vs 'finanz') -> nessuna collisione, niente bypass.
      '/finance': PROXY_TARGET,
    },
  },
  build: { outDir: 'dist' },
})
