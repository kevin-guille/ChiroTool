"""
tile_cache.py : cache disque et téléchargement des tuiles de carte.

Sans interface, testable seul. Utilisé par ``gui_map._request_map_tile``.

Avant : une connexion HTTPS neuve par tuile (environ 1,4 s, contre 24 ms
avec une connexion réutilisée), jusqu'à 25 téléchargements simultanés, et
aucune tuile gardée d'un lancement à l'autre (``map_cache.db`` restait vide).

Ici :
  - une session HTTP par fil (connexion réutilisée) ;
  - au plus 2 téléchargements simultanés vers OpenStreetMap, 4 ailleurs ;
  - chaque tuile est écrite dans ``map_cache.db``, dans la table ``tiles``
    que ``tkintermapview`` sait lire (mêmes colonnes que son chargeur hors
    ligne). La date de téléchargement est dans une table à part ;
  - une tuile de moins de 7 jours est servie depuis le disque. Plus
    vieille, elle est retéléchargée, et resservie telle quelle si le
    réseau manque ou si le serveur répond une erreur.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from urllib.parse import urlparse

_log = logging.getLogger("chirotool.tiles")

TILE_MAX_AGE_S = 7 * 24 * 3600     # OSM : max-age ~1 j + stale-while-revalidate 7 j
TILE_CACHE_MAX = 20000             # ~20 Ko la tuile OSM : de l'ordre de 400 Mo
TILE_TIMEOUT_S = 20

_SCHEMA = (
    # Tables de tkintermapview (chargeur hors ligne), à l'identique.
    """CREATE TABLE IF NOT EXISTS server (
        url VARCHAR(300) PRIMARY KEY NOT NULL,
        max_zoom INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tiles (
        zoom INTEGER NOT NULL,
        x INTEGER NOT NULL,
        y INTEGER NOT NULL,
        server VARCHAR(300) NOT NULL,
        tile_image BLOB NOT NULL,
        CONSTRAINT fk_server FOREIGN KEY (server) REFERENCES server (url),
        CONSTRAINT pk_tiles PRIMARY KEY (zoom, x, y, server))""",
    # Table ChiroTool : date de téléchargement (âge de la tuile).
    """CREATE TABLE IF NOT EXISTS chirotool_tile_fetch (
        zoom INTEGER NOT NULL,
        x INTEGER NOT NULL,
        y INTEGER NOT NULL,
        server VARCHAR(300) NOT NULL,
        fetched_at REAL NOT NULL,
        PRIMARY KEY (zoom, x, y, server))""",
)


class TileCache:
    """Tuiles sur disque, partagées entre les fils de la carte.

    Une seule connexion SQLite protégée par un verrou. Une base illisible
    désactive le cache (la carte continue, en téléchargeant).
    """

    def __init__(self, path, *, max_age_s: float = TILE_MAX_AGE_S):
        self.path = str(path)
        self.max_age_s = max_age_s
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._broken = False

    def _connect(self) -> sqlite3.Connection | None:
        if self._broken:
            return None
        if self._conn is None:
            try:
                conn = sqlite3.connect(self.path, timeout=5,
                                       check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                # Cache : pas de synchronisation disque à chaque tuile. En WAL,
                # la base reste cohérente ; une coupure perd au pire les
                # dernières tuiles (retéléchargées). Gros gain sur disque USB.
                conn.execute("PRAGMA synchronous=NORMAL")
                for sql in _SCHEMA:
                    conn.execute(sql)
                conn.commit()
                self._conn = conn
            except sqlite3.Error:
                _log.exception("cache des tuiles illisible : %s", self.path)
                self._broken = True
                return None
        return self._conn

    def get(self, zoom: int, x: int, y: int, server: str,
            now: float | None = None) -> tuple[bytes, bool] | None:
        """``(octets, encore_frais)`` ou None si la tuile n'est pas en cache.

        Une tuile posée par le chargeur hors ligne de la bibliothèque n'a pas
        de date : elle compte comme fraîche (pack voulu par l'utilisateur).
        """
        with self._lock:
            conn = self._connect()
            if conn is None:
                return None
            try:
                row = conn.execute(
                    "SELECT t.tile_image, f.fetched_at FROM tiles t "
                    "LEFT JOIN chirotool_tile_fetch f ON f.zoom=t.zoom "
                    "AND f.x=t.x AND f.y=t.y AND f.server=t.server "
                    "WHERE t.zoom=? AND t.x=? AND t.y=? AND t.server=?",
                    (zoom, x, y, server)).fetchone()
            except sqlite3.Error:
                _log.exception("lecture du cache des tuiles")
                return None
        if row is None:
            return None
        data, fetched_at = row
        if fetched_at is None:
            return bytes(data), True
        age = (now if now is not None else time.time()) - float(fetched_at)
        return bytes(data), age < self.max_age_s

    def put(self, zoom: int, x: int, y: int, server: str, data: bytes,
            *, max_zoom: int = 19, now: float | None = None) -> None:
        with self._lock:
            conn = self._connect()
            if conn is None:
                return
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO server (url, max_zoom) VALUES (?, ?)",
                    (server, int(max_zoom)))
                conn.execute(
                    "INSERT OR REPLACE INTO tiles "
                    "(zoom, x, y, server, tile_image) VALUES (?, ?, ?, ?, ?)",
                    (zoom, x, y, server, sqlite3.Binary(data)))
                conn.execute(
                    "INSERT OR REPLACE INTO chirotool_tile_fetch "
                    "(zoom, x, y, server, fetched_at) VALUES (?, ?, ?, ?, ?)",
                    (zoom, x, y, server, now if now is not None else time.time()))
                conn.commit()
            except sqlite3.Error:
                _log.exception("écriture du cache des tuiles")

    def prune(self, max_tiles: int = TILE_CACHE_MAX) -> int:
        """Retire les tuiles téléchargées les plus anciennes au-delà du plafond.

        Les tuiles du chargeur hors ligne (sans date) ne sont pas touchées.
        Retourne le nombre de tuiles retirées.
        """
        with self._lock:
            conn = self._connect()
            if conn is None:
                return 0
            try:
                n = conn.execute(
                    "SELECT COUNT(*) FROM chirotool_tile_fetch").fetchone()[0]
                extra = int(n) - int(max_tiles)
                if extra <= 0:
                    return 0
                old = conn.execute(
                    "SELECT zoom, x, y, server FROM chirotool_tile_fetch "
                    "ORDER BY fetched_at ASC LIMIT ?", (extra,)).fetchall()
                conn.executemany(
                    "DELETE FROM tiles WHERE zoom=? AND x=? AND y=? AND server=?",
                    old)
                conn.executemany(
                    "DELETE FROM chirotool_tile_fetch "
                    "WHERE zoom=? AND x=? AND y=? AND server=?", old)
                conn.commit()
                return len(old)
            except sqlite3.Error:
                _log.exception("nettoyage du cache des tuiles")
                return 0

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None


_caches: dict[str, TileCache] = {}
_caches_lock = threading.Lock()


def cache_for(path) -> TileCache | None:
    """Cache partagé pour ce fichier. None si aucun chemin (pas de disque)."""
    if not path:
        return None
    key = str(path)
    with _caches_lock:
        cache = _caches.get(key)
        if cache is None:
            cache = TileCache(key)
            _caches[key] = cache
        return cache


# -- Téléchargement ----------------------------------------------------------

_local = threading.local()
_slots: dict[str, threading.BoundedSemaphore] = {}
_slots_lock = threading.Lock()

# OSM demande peu de connexions simultanées par client.
_HOST_SLOTS = {"tile.openstreetmap.org": 2}
_DEFAULT_SLOTS = 4


def host_slots(url: str) -> threading.BoundedSemaphore:
    """Nombre de téléchargements simultanés autorisés vers ce serveur."""
    host = (urlparse(url).hostname or "").lower()
    with _slots_lock:
        sem = _slots.get(host)
        if sem is None:
            sem = threading.BoundedSemaphore(
                _HOST_SLOTS.get(host, _DEFAULT_SLOTS))
            _slots[host] = sem
        return sem


def thread_session(user_agent: str):
    """Session HTTP du fil courant : la connexion est réutilisée.

    Une session par fil plutôt qu'une partagée : avec 25 fils de
    chargement, aucune session n'a à être protégée par un verrou.
    """
    import requests
    sess = getattr(_local, "session", None)
    if sess is None:
        sess = requests.Session()
        _local.session = sess
    sess.headers["User-Agent"] = user_agent
    return sess
