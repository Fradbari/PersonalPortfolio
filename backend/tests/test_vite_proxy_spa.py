"""Le chiavi del proxy di sviluppo di Vite non devono collidere con le route SPA (ADR-0033).

Il matching del proxy di Vite e' "path.startsWith(chiave)": una chiave uguale a una route SPA,
o prefisso di una di esse, fa intercettare dal proxy un reload diretto della pagina, che finisce
al backend (404) invece che al fallback SPA. `test_spa_routing.py` copre il lato produzione
(`SPA_ROUTES` vs endpoint registrati); questo file copre il lato sviluppo (`vite.config.ts`).

L'unica eccezione ammessa e' `/backup` -> `/backup-restore`, e solo se la voce `/backup` ha il
`bypass` che esclude esattamente `/backup-restore`.

Il file `frontend/vite.config.ts` non e' nell'immagine backend: il test fa skip se manca.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.main import SPA_ROUTES

VITE_CONFIG = Path(__file__).resolve().parents[2] / "frontend" / "vite.config.ts"

# (chiave del proxy, route SPA) ammessi come prefisso, solo con bypass sulla route.
_PREFIX_EXCEPTIONS = {("/backup", "/backup-restore")}


def _strip_comments(src: str) -> str:
    """Toglie commenti `/* */` e commenti `//` a riga intera (le URL `http://` stanno in
    stringhe a meta' riga, non vengono toccate)."""
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$", "", src)


def _proxy_entries(src: str) -> dict[str, str]:
    """Mappa chiave -> testo del valore, per le chiavi di primo livello del blocco `proxy: {...}`."""
    src = _strip_comments(src)
    m = re.search(r"\bproxy\s*:\s*\{", src)
    assert m, "blocco `proxy: {` non trovato in vite.config.ts"
    start = m.end()  # subito dopo la graffa di apertura
    depth = 1
    end = None
    for i in range(start, len(src)):
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    assert end is not None, "blocco `proxy` non chiuso"
    block = src[start:end]

    # Posizioni di primo livello (profondita' 0 dentro il blocco) delle chiavi `'/x':`.
    depth_at = []
    d = 0
    for ch in block:
        depth_at.append(d)
        if ch in "{(":
            d += 1
        elif ch in "})":
            d -= 1
    key_re = re.compile(r"""['"](/[^'"]*)['"]\s*:""")
    hits = [mt for mt in key_re.finditer(block) if depth_at[mt.start()] == 0]
    entries: dict[str, str] = {}
    for idx, mt in enumerate(hits):
        value_end = hits[idx + 1].start() if idx + 1 < len(hits) else len(block)
        entries[mt.group(1)] = block[mt.end():value_end]
    return entries


@pytest.fixture(scope="module")
def proxy_entries() -> dict[str, str]:
    if not VITE_CONFIG.is_file():
        pytest.skip("frontend/vite.config.ts non disponibile (es. dentro l'immagine backend)")
    return _proxy_entries(VITE_CONFIG.read_text(encoding="utf-8"))


def test_data_is_proxied(proxy_entries):
    assert "/data" in proxy_entries


def test_proxy_extraction_sees_the_known_keys(proxy_entries):
    # Guardia sull'estrazione: se la regex smettesse di vedere le chiavi, i test di collisione
    # passerebbero a vuoto.
    assert {"/transactions", "/accounts", "/backup", "/settings", "/data"} <= set(proxy_entries)


def test_no_proxy_key_collides_with_a_spa_route(proxy_entries):
    collisions = []
    for key in proxy_entries:
        for route in sorted(SPA_ROUTES):
            if route == key:
                collisions.append(f"{key} == {route} (path esatto)")
            elif route.startswith(key) and (key, route) not in _PREFIX_EXCEPTIONS:
                collisions.append(f"{key} e' prefisso di {route}")
    assert not collisions, collisions


def test_backup_prefix_exception_requires_bypass_on_backup_restore(proxy_entries):
    for key, route in _PREFIX_EXCEPTIONS:
        if key not in proxy_entries:
            continue
        value = proxy_entries[key]
        assert "bypass" in value, f"{key} e' prefisso di {route} ma manca il bypass"
        assert re.search(rf"""['"]{re.escape(route)}['"]""", value), (
            f"il bypass di {key} non nomina {route}"
        )
