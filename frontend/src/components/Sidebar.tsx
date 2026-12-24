// frontend/src/components/Sidebar.tsx
import { useMutationState } from '@tanstack/react-query'
import type { Ref } from 'react'
import { NavLink } from 'react-router-dom'

const links = [
  { to: '/', label: 'Dashboard' },
  { to: '/transazioni', label: 'Transazioni' },
  { to: '/import', label: 'Import' },
  { to: '/categorie-pending', label: 'Categorie pending' },
  { to: '/conti', label: 'Conti' },
  { to: '/finanza', label: 'Finanza' },
  { to: '/backup-restore', label: 'Backup' },
  { to: '/assistente-ai', label: 'Assistente AI' },
  { to: '/impostazioni', label: 'Impostazioni' },
]

// Domanda AI in corso (ADR-0040 p.4): stessa chiave e stesso `status` della
// mutazione in AiAssistant.tsx, così l'indicatore vale in tutta l'app. Sotto
// `md` il menu è chiuso, quindi l'indicatore compare anche sul bottone "Menu".
export function AiPendingDot() {
  const aiPending =
    useMutationState({
      filters: { mutationKey: ['ai', 'query'], status: 'pending' },
    }).length > 0

  if (!aiPending) return null

  return (
    <>
      <span
        aria-hidden="true"
        className="ml-2 inline-block h-2 w-2 rounded-full bg-current align-middle motion-safe:animate-pulse"
      />
      <span className="sr-only">domanda in corso</span>
    </>
  )
}

interface SidebarProps {
  // Ha effetto solo sotto `md`: da `md` in su la sidebar è sempre visibile.
  open: boolean
  onClose: () => void
  ref?: Ref<HTMLElement>
}

export function Sidebar({ open, onClose, ref }: SidebarProps) {
  // Chiuso sotto `md` = `hidden` (display: none): le voci escono anche
  // dall'ordine di Tab e dall'albero di accessibilità.
  return (
    <nav
      id="sidebar-nav"
      ref={ref}
      className={`${
        open ? 'absolute inset-y-0 left-0 z-40 block shadow-lg' : 'hidden'
      } w-56 shrink-0 overflow-y-auto border-r bg-card p-4 md:static md:block md:shadow-none`}
    >
      <h1 className="mb-6 hidden text-lg font-semibold md:block">Personal Portfolio</h1>
      <ul className="space-y-1">
        {links.map((link) => (
          <li key={link.to}>
            <NavLink
              to={link.to}
              end={link.to === '/'}
              onClick={onClose}
              className={({ isActive }) =>
                `block rounded px-3 py-2 text-sm ${
                  isActive ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'
                }`
              }
            >
              {link.label}
              {link.to === '/assistente-ai' ? <AiPendingDot /> : null}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  )
}
