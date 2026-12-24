// frontend/src/App.tsx
import { useEffect, useRef, useState } from 'react'
import { Route, Routes } from 'react-router-dom'
import { AiPendingDot, Sidebar } from './components/Sidebar'
import { Accounts } from './pages/Accounts'
import { AiAssistant } from './pages/AiAssistant'
import { Backup } from './pages/Backup'
import { CategoriesPending } from './pages/CategoriesPending'
import { Dashboard } from './pages/Dashboard'
import { Finance } from './pages/Finance'
import { Import } from './pages/Import'
import { Settings } from './pages/Settings'
import { Transactions } from './pages/Transactions'

export default function App() {
  // Menu a scomparsa, usato solo sotto `md`.
  const [menuOpen, setMenuOpen] = useState(false)
  const menuButtonRef = useRef<HTMLButtonElement>(null)
  const sidebarRef = useRef<HTMLElement>(null)

  useEffect(() => {
    if (!menuOpen) return
    const button = menuButtonRef.current
    sidebarRef.current?.querySelector('a')?.focus()

    const close = () => setMenuOpen(false)
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close()
    }
    // Stesso valore del breakpoint `md` di Tailwind: allargando la finestra col
    // pannello aperto lo stato si azzera, altrimenti `main` resterebbe inerte.
    const desktop = window.matchMedia('(min-width: 768px)')

    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('popstate', close)
    desktop.addEventListener('change', close)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('popstate', close)
      desktop.removeEventListener('change', close)
      // Da `md` in su il bottone è nascosto e focus() non ha effetto: il focus
      // resta sulla voce della sidebar, che rimane visibile.
      button?.focus()
    }
  }, [menuOpen])

  return (
    <div className="flex h-dvh flex-col bg-background">
      <header className="flex shrink-0 items-center gap-3 border-b bg-card px-4 py-2 md:hidden">
        <button
          type="button"
          ref={menuButtonRef}
          aria-expanded={menuOpen}
          aria-controls="sidebar-nav"
          onClick={() => setMenuOpen((open) => !open)}
          className="rounded border px-3 py-2 text-sm text-foreground hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          Menu
          <AiPendingDot />
        </button>
        <h1 className="min-w-0 truncate text-lg font-semibold">Personal Portfolio</h1>
      </header>
      <div className="relative flex min-h-0 flex-1">
        {menuOpen ? (
          <div
            aria-hidden="true"
            className="absolute inset-0 z-30 bg-background/80 md:hidden"
            onClick={() => setMenuOpen(false)}
          />
        ) : null}
        <Sidebar ref={sidebarRef} open={menuOpen} onClose={() => setMenuOpen(false)} />
        {/* `inert` a menu aperto: il focus da tastiera non raggiunge il contenuto coperto. */}
        <main inert={menuOpen} className="min-w-0 flex-1 overflow-y-auto p-6">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/transazioni" element={<Transactions />} />
            <Route path="/import" element={<Import />} />
            <Route path="/categorie-pending" element={<CategoriesPending />} />
            <Route path="/conti" element={<Accounts />} />
            <Route path="/finanza" element={<Finance />} />
            <Route path="/backup-restore" element={<Backup />} />
            <Route path="/assistente-ai" element={<AiAssistant />} />
            <Route path="/impostazioni" element={<Settings />} />
          </Routes>
        </main>
      </div>
    </div>
  )
}
