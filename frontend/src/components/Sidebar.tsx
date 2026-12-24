// frontend/src/components/Sidebar.tsx
import { useMutationState } from '@tanstack/react-query'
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

export function Sidebar() {
  // Domanda AI in corso (ADR-0040 p.4): stessa chiave e stesso `status` della
  // mutazione in AiAssistant.tsx, così l'indicatore vale in tutta l'app.
  const aiPending =
    useMutationState({
      filters: { mutationKey: ['ai', 'query'], status: 'pending' },
    }).length > 0

  return (
    <nav className="w-56 shrink-0 border-r bg-card p-4">
      <h1 className="mb-6 text-lg font-semibold">Personal Portfolio</h1>
      <ul className="space-y-1">
        {links.map((link) => (
          <li key={link.to}>
            <NavLink
              to={link.to}
              end={link.to === '/'}
              className={({ isActive }) =>
                `block rounded px-3 py-2 text-sm ${
                  isActive ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'
                }`
              }
            >
              {link.label}
              {link.to === '/assistente-ai' && aiPending ? (
                <>
                  <span
                    aria-hidden="true"
                    className="ml-2 inline-block h-2 w-2 rounded-full bg-current align-middle motion-safe:animate-pulse"
                  />
                  <span className="sr-only">domanda in corso</span>
                </>
              ) : null}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  )
}
