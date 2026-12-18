"""
build_checks.py : contrôles faits par ``ChiroTool.spec`` avant de construire l'exe.

Pas importé par l'application. Testable seul.

- L'extension Rust embarquée doit venir du ``rust_ext/src/lib.rs`` actuel :
  ``chirotool_fast.source_hash()`` (empreinte FNV-1a 64 bits des octets de
  ``lib.rs`` au moment du build, ``include_bytes!``) doit valoir celle du
  fichier sur disque. Sinon le build est refusé. Un build sans Rust se
  demande explicitement (``CHIROTOOL_BUILD_NO_RUST=1``) : l'extension n'est
  alors pas embarquée.
"""

from __future__ import annotations

import os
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
