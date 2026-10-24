"""Hook pre-commit (`.githooks/pre-commit`): il blocco non deve dipendere dalla dimensione del file.

Il caso che conta è il marcatore **in testa** a un file grande: `grep -q` esce alla prima riga
utile, `git show` (a monte della pipe) riceve SIGPIPE e termina con 141; con `set -o pipefail`
quel 141 diventava lo stato della pipeline e il file **non** veniva bloccato.

Il marcatore si compone a runtime e non compare mai come letterale quotato in questo file:
`backend/tests/` non è tra le eccezioni dell'hook, quindi un letterale renderebbe il test
stesso incommittabile.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".githooks" / "pre-commit"

# Compone a runtime il marcatore del refresh token in forma di chiave JSON quotata, che l'hook cerca.
MARKER = '"refresh' + '_token"'

_BASH = shutil.which("bash")
_GIT = shutil.which("git")

pytestmark = [
    pytest.mark.skipif(_GIT is None, reason="git non trovato nel PATH"),
    pytest.mark.skipif(_BASH is None, reason="bash non trovato nel PATH"),
    # `bash` che risolve a System32 è la shim WSL: altra macchina, altri path, esiti non confrontabili.
    pytest.mark.skipif(
        _BASH is not None and "system32" in _BASH.lower(),
        reason="bash risolve alla shim WSL di System32",
    ),
    # Nell'immagine Docker `parents[2]` non porta a `.githooks`: senza l'hook non c'e' nulla da provare.
    pytest.mark.skipif(not HOOK.exists(), reason=".githooks/pre-commit non presente (immagine Docker)"),
]

# Più grande della capacità di una pipe (64 KB): serve perché `git show` abbia ancora dati da
# scrivere quando `grep -q` ha già chiuso la lettura.
BIG_FILLER = ("x" * 79 + "\n") * 4000  # ~320 KB


def _run_hook(tmp_path: Path, files: dict[str, str]) -> subprocess.CompletedProcess:
    """Crea un repo git in `tmp_path`, mette in stage `files` e lancia l'hook."""
    subprocess.run([_GIT, "init", "-q"], cwd=tmp_path, check=True)
    hooks_dir = tmp_path / ".githooks"
    hooks_dir.mkdir()
    hook_copy = hooks_dir / "pre-commit"
    hook_copy.write_bytes(HOOK.read_bytes())
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8", newline="\n")
    subprocess.run([_GIT, "add", *files], cwd=tmp_path, check=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        [_BASH, ".githooks/pre-commit"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )


def test_marker_at_head_of_large_file_is_blocked(tmp_path):
    """Rosso→verde: marcatore nelle prime righe di un file > 64 KB (SIGPIPE di `git show`)."""
    content = f'{{ {MARKER}: "x" }}\n' + BIG_FILLER
    result = _run_hook(tmp_path, {"big_head.txt": content})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "big_head.txt" in result.stdout


def test_marker_at_tail_of_large_file_is_blocked(tmp_path):
    """Non-regressione: in coda `grep` legge tutto, nessun SIGPIPE; blocca già con la pipe."""
    content = BIG_FILLER + f'{{ {MARKER}: "x" }}\n'
    result = _run_hook(tmp_path, {"big_tail.txt": content})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "big_tail.txt" in result.stdout


def test_legitimate_file_passes(tmp_path):
    """Non-regressione: un file legittimo non viene bloccato."""
    result = _run_hook(tmp_path, {"ok.txt": "contenuto innocuo\n" + BIG_FILLER})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "BLOCKED" not in result.stdout
