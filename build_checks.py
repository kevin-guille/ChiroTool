"""
build_checks.py : contrôles faits par ``ChiroTool.spec`` avant de construire l'exe.

Pas importé par l'application. Testable seul.

- L'extension Rust embarquée doit venir du ``rust_ext/src/lib.rs`` actuel :
  ``chirotool_fast.source_hash()`` (empreinte FNV-1a 64 bits des octets de
  ``lib.rs`` au moment du build, ``include_bytes!``) doit valoir celle du
  fichier sur disque. Sinon le build est refusé. Un build sans Rust se
  demande explicitement (``CHIROTOOL_BUILD_NO_RUST=1``) : l'extension n'est
  alors pas embarquée.
- La ressource de version de l'exe porte le commit d'où il vient.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

NO_RUST_ENV = "CHIROTOOL_BUILD_NO_RUST"

_FNV_OFFSET = 0xcbf29ce484222325
_FNV_PRIME = 0x100000001b3


def fnv1a_64(data: bytes) -> int:
    """FNV-1a 64 bits, le même calcul que ``fnv1a_64`` dans ``lib.rs``."""
    h = _FNV_OFFSET
    for byte in data:
        h ^= byte
        h = (h * _FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
    return h


def rust_source_hash(lib_rs: Path) -> int:
    """Empreinte des octets de ``lib.rs`` tels que sur disque."""
    return fnv1a_64(Path(lib_rs).read_bytes())


def _rebuild_hint(lib_rs: Path) -> str:
    return (
        "Reconstruire et installer la roue depuis ce dépôt :\n"
        f"  cd {Path(lib_rs).parent.parent}\n"
        "  maturin build --release\n"
        "  pip install --user --force-reinstall <roue de target/wheels>\n"
        f"Ou construire sans Rust : {NO_RUST_ENV}=1 (TE×10 en Python seul).")


def rust_extension_to_embed(lib_rs: Path, *, env=None, import_module=None) -> bool:
    """True : embarquer ``chirotool_fast``. False : build sans Rust demandé.

    Lève ``SystemExit`` avec un message clair si l'extension est absente,
    n'a pas ``source_hash`` (avant 0.2.1) ou ne vient pas de ``lib_rs``.
    """
    env = os.environ if env is None else env
    if str(env.get(NO_RUST_ENV, "")).strip() == "1":
        return False
    if import_module is None:
        import importlib
        import_module = importlib.import_module
    try:
        mod = import_module("chirotool_fast")
    except ImportError:
        raise SystemExit(
            "Build refusé : l'extension Rust chirotool_fast n'est pas installée.\n"
            + _rebuild_hint(lib_rs)) from None
    if not hasattr(mod, "source_hash"):
        raise SystemExit(
            "Build refusé : l'extension chirotool_fast installée "
            f"({getattr(mod, '__version__', '?')}) n'a pas source_hash : "
            "impossible de savoir de quel lib.rs elle vient.\n"
            + _rebuild_hint(lib_rs))
    want = rust_source_hash(lib_rs)
    got = int(mod.source_hash())
    if got != want:
        raise SystemExit(
            "Build refusé : l'extension chirotool_fast installée ne vient pas "
            f"du lib.rs actuel (empreinte {got:016x}, attendu {want:016x}).\n"
            + _rebuild_hint(lib_rs))
    return True


def git_commit(repo: Path) -> tuple[str | None, bool]:
    """(commit HEAD, arbre modifié). (None, False) hors git ou sans git.

    « Modifié » ne compte que les fichiers suivis
    (``git status --porcelain --untracked-files=no``).
    """
    def _git(*args):
        return subprocess.run(
            ["git", *args], cwd=str(repo), capture_output=True, text=True,
            check=True).stdout.strip()
    try:
        sha = _git("rev-parse", "HEAD")
        dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.CalledProcessError):
        return None, False
    return (sha or None), dirty


def commit_comment(sha: str | None, dirty: bool) -> str:
    """Texte du champ ``Comments`` de la ressource de version (ASCII)."""
    if not sha:
        return "commit inconnu"
    return f"commit {sha}" + (" (modifications locales)" if dirty else "")


def version_info_text(version: str, comments: str) -> str:
    """Ressource VERSIONINFO lue par PyInstaller (``version=``)."""
    nums = (version.split("-")[0].split(".") + ["0", "0", "0", "0"])[:4]
    vt = tuple(int(x) for x in nums)
    dotted = ".".join(str(x) for x in vt)
    return (
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={vt}, prodvers={vt},\n"
        "    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable('040c04b0', [\n"
        f"        StringStruct('Comments', {comments!r}),\n"
        "        StringStruct('CompanyName', 'Kevin Guille'),\n"
        "        StringStruct('FileDescription', 'ChiroTool - traitement Vigie-Chiro Point Fixe (chiropteres)'),\n"
        f"        StringStruct('FileVersion', '{dotted}'),\n"
        "        StringStruct('InternalName', 'ChiroTool'),\n"
        "        StringStruct('LegalCopyright', '(c) 2026 Kevin Guille - Licence MIT'),\n"
        "        StringStruct('OriginalFilename', 'ChiroTool.exe'),\n"
        "        StringStruct('ProductName', 'ChiroTool'),\n"
        f"        StringStruct('ProductVersion', '{dotted}')\n"
        "      ])\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct('Translation', [0x040c, 1200])])\n"
        "  ]\n"
        ")\n"
    )
