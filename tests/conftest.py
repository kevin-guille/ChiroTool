"""Configuration pytest : ajoute le dossier parent au path, isole la config."""

import sys
from pathlib import Path

import pytest

# Permet à `tests/` d'importer les modules du dossier `_tool/`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _isolated_appdata(tmp_path_factory, monkeypatch):
    """Aucun test n'écrit dans la vraie config de l'utilisateur.

    ``gui_config.config_dir()`` lit APPDATA à chaque appel : on le redirige
    vers un dossier temporaire (journal, cache des sites, point actif…).
    Un test peut encore le changer avec ``monkeypatch.setenv``.
    """
    monkeypatch.setenv("APPDATA", str(tmp_path_factory.mktemp("appdata")))
    # Caches volumineux (tuiles, tableurs) : %LOCALAPPDATA%.
    monkeypatch.setenv("LOCALAPPDATA",
                       str(tmp_path_factory.mktemp("localappdata")))
