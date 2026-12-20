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
- Aucun chemin personnel du poste de build (``C:\\Users\\<nom>``) ne doit
  finir dans l'exe : ni dans l'extension Rust avant le build, ni dans
  l'exe construit (``python build_checks.py --scan-exe <exe>``, lancé par
  ``build_exe.ps1``).
"""

from __future__ import annotations

import os
import subprocess
import sys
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
        "build_exe.ps1 recompile l'extension depuis ce dépôt (sans chemin "
        "personnel) et l'installe dans .venv-build.\n"
        f"Ou construire sans Rust : {NO_RUST_ENV}=1 (TE×10 en Python seul).")


def personal_markers(env=None) -> list[str]:
    """Chemins du poste de build qui ne doivent jamais finir dans l'exe.

    Le dossier personnel (``USERPROFILE``) sous ses deux écritures, et
    ``\\Users\\<nom>`` pour un chemin sur un autre disque. Le nom seul n'est
    pas cherché : un nom court (« user ») se trouve partout dans le code.
    """
    env = os.environ if env is None else env
    out: list[str] = []
    home = str(env.get("USERPROFILE") or "").strip().rstrip("\\/")
    user = str(env.get("USERNAME") or "").strip()
    if home:
        out += [home, home.replace("\\", "/")]
    if user:
        out += [f"\\Users\\{user}\\", f"/Users/{user}/"]
    seen, uniq = set(), []
    for m in out:
        if m.lower() not in seen:
            seen.add(m.lower())
            uniq.append(m)
    return uniq


def find_personal_paths(data: bytes, markers) -> list[str]:
    """Marqueurs présents dans ``data`` (UTF-8 ou UTF-16, casse ignorée)."""
    low = bytes(data).lower()
    found = []
    for m in markers:
        for enc in ("utf-8", "utf-16-le"):
            if m.lower().encode(enc) in low:
                found.append(m)
                break
    return found


def exe_personal_paths(exe: Path, markers) -> list[str]:
    """Entrées de l'exe PyInstaller où figure un chemin personnel.

    Lit l'exe brut, chaque entrée de l'archive (décompressée), et chaque
    module Python de l'archive PYZ. Retourne ``["<entrée> : <marqueur>"]``.
    """
    import tempfile
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    exe = Path(exe)
    hits = [f"(exe) : {m}" for m in find_personal_paths(exe.read_bytes(), markers)]
    car = CArchiveReader(str(exe))
    for name in car.toc:
        try:
            data = car.extract(name)
        except Exception:
            continue
        if not isinstance(data, (bytes, bytearray)):
            continue
        hits += [f"{name} : {m}" for m in find_personal_paths(data, markers)]
        if not name.lower().endswith(".pyz"):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            pyz_path = Path(tmp) / "archive.pyz"
            pyz_path.write_bytes(data)
            pyz = ZlibArchiveReader(str(pyz_path))
            for mod in pyz.toc:
                try:
                    raw = pyz.extract(mod, raw=True)
                except Exception:
                    continue
                if isinstance(raw, (bytes, bytearray)):
                    hits += [f"{name}/{mod} : {m}"
                             for m in find_personal_paths(raw, markers)]
    return hits


def _extension_files(mod) -> list[Path]:
    """Fichiers binaires de l'extension importée (``.pyd`` / ``.so``)."""
    where = getattr(mod, "__file__", None)
    if not where:
        return []
    folder = Path(where).parent
    return sorted(p for p in folder.iterdir()
                  if p.suffix.lower() in (".pyd", ".so") and p.is_file())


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
    markers = personal_markers(env)
    for binary in _extension_files(mod):
        leaked = find_personal_paths(binary.read_bytes(), markers)
        if leaked:
            raise SystemExit(
                f"Build refusé : l'extension {binary.name} contient un chemin "
                f"personnel du poste ({leaked[0]}). La compiler avec "
                "build_exe.ps1, qui retire ces chemins (--remap-path-prefix).")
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


def main(argv=None) -> int:
    """``python build_checks.py --scan-exe <exe>`` : 0 si l'exe ne contient
    aucun chemin personnel du poste, 1 sinon (entrées nommées)."""
    import argparse
    ap = argparse.ArgumentParser(description="Contrôles de build ChiroTool")
    ap.add_argument("--scan-exe", type=Path, required=True)
    args = ap.parse_args(argv)
    markers = personal_markers()
    if not markers:
        print("Contrôle des chemins personnels impossible : USERPROFILE vide.")
        return 1
    hits = exe_personal_paths(args.scan_exe, markers)
    if hits:
        print(f"[ECHEC] {len(hits)} chemin(s) personnel(s) dans l'exe :")
        for h in hits[:20]:
            print(f"  {h}")
        return 1
    print("Aucun chemin personnel dans l'exe.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
