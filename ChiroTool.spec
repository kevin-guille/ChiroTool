# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec pour ChiroTool.

Produit un `.exe` unique portable (~36 MB) incluant :
  - l'interpréteur Python 3.13 embarqué
  - tous nos modules (gui_*, pipeline, vigiechiro_api, te10, etc.)
  - chirotool_fast.pyd (extension Rust, ×2 sur TE×10 NVMe)
  - openpyxl, requests, keyring, customtkinter, tkintermapview
  - Tcl/Tk pour Tkinter
  - SpeciesListComplete.csv (754 taxons MNHN)
  - icône applicative (si présente)

Build : build_exe.ps1 (venv .venv-build aux versions figées de
requirements-build.txt, extension Rust recompilée sans chemin du poste,
exe relu par build_checks.py --scan-exe).
Sortie : dist/<version>/ChiroTool.exe

Mode par défaut : `--onefile --windowed` (un seul exe, pas de console).
Pour iterer vite en dev, passer `--onedir` via `pyinstaller --onedir ChiroTool.spec`.
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# -- Données embarquées --
datas = []

# CustomTkinter : themes JSON + assets
datas += collect_data_files("customtkinter")
# tkintermapview : assets (markers par défaut, etc.)
datas += collect_data_files("tkintermapview")
# Notre table taxons officielle
datas += [("SpeciesListComplete.csv", ".")]
# Référentiel d'activité Vigie-Chiro Point Fixe (Bas et al. 2020, contacts/nuit)
# — national + déclinaisons saison/région/habitat (généré par build_activity_ref.py)
datas += [("activity_ref_PF.csv", ".")]
# Snapshot des taxons acceptés par l'API (autocomplétion/validation de la saisie)
datas += [("taxons_vigiechiro.csv", ".")]
# Icône — embarquée aussi dans les datas pour l'accéder en runtime via
# sys._MEIPASS (fenêtre principale appelle iconbitmap au démarrage).
datas += [("icon.ico", ".")]

# Contrôles avant build (build_checks.py)
import sys as _sys
if str(SPECPATH) not in _sys.path:
    _sys.path.insert(0, str(SPECPATH))
import build_checks as _checks

# Extension Rust : embarquée seulement si elle vient du rust_ext/src/lib.rs
# actuel (chirotool_fast.source_hash()). Sinon le build est refusé.
# CHIROTOOL_BUILD_NO_RUST=1 : build sans Rust, extension non embarquée.
_embed_rust = _checks.rust_extension_to_embed(
    Path(SPECPATH) / "rust_ext" / "src" / "lib.rs")
if not _embed_rust:
    print("ChiroTool.spec : build sans l'extension Rust "
          f"({_checks.NO_RUST_ENV}=1), TE×10 en Python seul.")

# -- Hidden imports --
# Modules utilisés via importlib ou en dynamique (à déclarer explicitement)
hidden = [
    "keyring.backends.Windows",   # backend keyring Windows
    "win32timezone",        # sous-dépendance keyring
    "PIL.ImageTk",          # pastilles de synchro (gouttière validation)
    "tile_cache",           # cache des tuiles, importé dans gui_map (fonctions)
]
if _embed_rust:
    hidden.append("chirotool_fast")   # extension Rust
# Tous les sous-modules tkintermapview (certains sont chargés dynamiquement)
hidden += collect_submodules("tkintermapview")

block_cipher = None

a = Analysis(
    ["gui_app.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # On n'a pas besoin de ces modules lourds
        "tkinter.test",
        "unittest",
        "pytest",
        "pandas",      # pas utilisé (openpyxl suffit)
        "numpy",       # pas utilisé directement
        "scipy",
        "matplotlib",
    ] + ([] if _embed_rust else ["chirotool_fast"]),   # te10 l'importe
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

# -- Métadonnées d'éditeur Windows (resource VERSIONINFO) --------------------
# Rendent le binaire « légitime » (clic droit → Propriétés → Détails) et un peu
# moins suspect pour les heuristiques antivirus. Auteur = Kevin Guille (projet
# personnel).
# La version est générée depuis version.py pour rester toujours synchronisée.
# Le champ Comments porte le commit d'où vient l'exe (build_exe.ps1 refuse
# déjà un arbre modifié ; un build direct le signale dans ce champ).
from version import __version__ as _APP_VER
_commit, _dirty = _checks.git_commit(Path(SPECPATH))
_version_file = Path(SPECPATH) / "build_version_info.txt"
_version_file.write_text(
    _checks.version_info_text(
        _APP_VER, _checks.commit_comment(_commit, _dirty)),
    encoding="utf-8",
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ChiroTool",
    version=str(_version_file),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,             # UPX complique la distribution + antivirus false positives
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,         # windowed : pas de console noire au lancement
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="icon.ico",       # icône applicative custom (cercle bleu + chiro)
)
