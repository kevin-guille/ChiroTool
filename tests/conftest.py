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


@pytest.fixture(autouse=True)
def _isolated_suivi(tmp_path_factory, monkeypatch):
    """Aucun test n'écrit dans le vrai Suivi de l'utilisateur.

    Sans Suivi dans les préférences ni dans le dossier courant,
    ``suivi._resolve_workspace_root`` prend le dossier parent du code : sur
    le poste du développeur, celui du vrai « Suivi analyse Chiros AAAA.xlsx ».
    Le dossier de travail est donc un dossier temporaire vide. Un test qui
    a besoin d'un Suivi remplace toujours ``suivi._default_path``.
    """
    import suivi
    workspace = tmp_path_factory.mktemp("workspace")
    monkeypatch.setattr(suivi, "_resolve_workspace_root", lambda: workspace)


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Aucun test ne sort sur le réseau (portail, GitHub, OSM, geo.api).

    Toute résolution de nom ou connexion vers un hôte non local est
    refusée, et le test échoue même si le code a rattrapé l'erreur : un
    test qui parle au vrai portail sans le dire serait un faux vert.
    """
    import socket

    attempts: list[str] = []
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def _where() -> str:
        # Appel du projet le plus proche : dit quel code a voulu sortir.
        import traceback
        root = str(Path(__file__).resolve().parent.parent)
        frames = [f"{Path(f.filename).name}:{f.lineno} {f.name}"
                  for f in traceback.extract_stack()[:-2]
                  if f.filename.startswith(root)
                  and "conftest" not in f.filename]
        return " < ".join(reversed(frames[-4:])) or "?"

    def _host_of(address) -> str:
        if isinstance(address, tuple) and address:
            return str(address[0])
        return str(address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if name not in _LOCAL_HOSTS:
            attempts.append(f"{name} ({_where()})")
            raise socket.gaierror(f"réseau coupé pendant les tests : {name}")
        return real_getaddrinfo(host, *args, **kwargs)

    def guarded_connect(self, address):
        host = _host_of(address)
        if self.family in (socket.AF_INET, socket.AF_INET6) \
                and host not in _LOCAL_HOSTS:
            attempts.append(f"{host} ({_where()})")
            raise OSError(f"réseau coupé pendant les tests : {host}")
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    yield
    assert not attempts, f"accès réseau tenté pendant le test : {attempts}"
