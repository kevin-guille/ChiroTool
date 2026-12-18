"""
gui_map.py — panneau cartographique pour ChiroTool.

Utilise ``tkintermapview`` (widget carte basé sur OpenStreetMap).

Fonctionnalités :
  - Affiche les sites du compte et les carrés d'autres observateurs où le
    compte a un point ou une participation. Les sites connus s'affichent
    tout de suite (``map_sites_cache.json``, lié au jeton), puis sont
    actualisés en arrière-plan.
  - Markers cliquables avec fiche récapitulative (historique des nuits).
  - Mode FOCUS (nuit sélectionnée) et mode choix de point (formulaire de
    métadonnées, rayon 5 km).
  - Création de carré (grille STOC) et ajout ou réutilisation de point.
  - Fonds OSM, IGN, Esri, OpenTopoMap. Tuiles gardées sur disque
    (``map_cache.db``, voir ``tile_cache.py``).

Hors périmètre : dessin des carrés 2 × 2 km, édition de points existants.
"""

from __future__ import annotations

import logging

import threading
from pathlib import Path
from tkinter import messagebox
from typing import Any

# `threading` utilisé par search/load_sites

import customtkinter as ctk

try:
    import tkintermapview
except ImportError:
    tkintermapview = None  # type: ignore

from credentials import load_token
from gui_config import config_dir


# Fonds de carte disponibles (server_url, max_zoom)
# IGN Géoportail : fonds de référence pour tout naturaliste français.
# Usage public libre sur data.geopf.fr (WMTS essentiels). Couches :
#   - ORTHOIMAGERY.ORTHOPHOTOS : photos aériennes haute résolution
#   - GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2 : carte topographique IGN (Scan25 équivalent)
TILE_SERVERS = {
    # URL canonique (politique d'usage OSM). Le sous-domaine a.tile n'est
    # plus le point d'entrée supporté. Le téléchargement identifie ChiroTool :
    # le User-Agent de la librairie (« TkinterMapView ») est refusé, OSM
    # renvoie alors une image « Access blocked » (en-tête x-blocked).
    "OSM (OpenStreetMap)": (
        "https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19),
    "IGN · Photos aériennes": (
        "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
        "&LAYER=ORTHOIMAGERY.ORTHOPHOTOS&STYLE=normal&FORMAT=image/jpeg"
        "&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}", 19),
    "IGN · Plan topo": (
        "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
        "&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&FORMAT=image/png"
        "&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}", 18),
    "Satellite (Esri)": (
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        19),
    "OpenTopoMap (topo)": (
        "https://a.tile.opentopomap.org/{z}/{x}/{y}.png", 17),
}

# Défaut : OSM standard. Mieux caché, rendu plus rapide, tuiles plus légères
# que l'IGN (qui reste dispo dans le menu pour qui en a besoin ponctuellement).
# Retour utilisateur terrain : IGN Plan topo sature la bande passante pendant
# les zoom/dezoom, incompatible avec un usage "navigation fluide".
DEFAULT_TILE = "OSM (OpenStreetMap)"

# Mention de licence, affichée sur la carte. Obligatoire pour les tuiles OSM.
TILE_ATTRIBUTION = {
    "OSM (OpenStreetMap)": "© OpenStreetMap",
    "IGN · Photos aériennes": "© IGN",
    "IGN · Plan topo": "© IGN",
    "Satellite (Esri)": "© Esri",
    "OpenTopoMap (topo)": "© OpenStreetMap, OpenTopoMap",
}

# Zoom en dessous duquel on agrège les points en clusters
CLUSTER_ZOOM_THRESHOLD = 12
# Taille d'une cellule de grille en pixels écran (plus grand = clusters plus agressifs)
CLUSTER_GRID_PIXELS = 70

# -- Client Nominatim centralisé -------------------------------------------
# Politique Nominatim : 1 req/s max, User-Agent identifiant l'app avec contact.
# Sans ça, IP potentiellement bannie (app distribuée à plusieurs BE = risque).
# Cf. https://operations.osmfoundation.org/policies/nominatim/
try:
    from version import __version__ as _APP_VERSION, GITHUB_REPO_URL as _REPO_URL
    NOMINATIM_UA = f"ChiroTool/{_APP_VERSION} (+{_REPO_URL})"
except Exception:
    NOMINATIM_UA = "ChiroTool (+https://github.com/kevin-guille/ChiroTool)"
NOMINATIM_MIN_INTERVAL_S = 1.05  # petit buffer de sécurité au-dessus de 1 s

# Tuiles : même identification que Nominatim. OSM bloque les User-Agent
# génériques (librairie, python-requests) et sert une PNG « Access blocked »
# en HTTP 200 avec l'en-tête x-blocked. Il ne faut pas l'afficher.
_TILE_TIMEOUT_S = 20


def tile_response_blocked(status_code: int, headers) -> bool:
    """Vrai si OSM (ou un autre serveur) a renvoyé la tuile d'interdiction."""
    if status_code >= 400:
        return True
    if not headers:
        return False
    return bool(headers.get("x-blocked"))


def _tile_session():
    """Session HTTP du fil courant (connexion réutilisée). Point d'appui des tests."""
    from tile_cache import thread_session
    return thread_session(NOMINATIM_UA)


def fetch_map_tile(url: str) -> bytes:
    """Télécharge une tuile en s'identifiant comme ChiroTool.

    Connexion réutilisée par fil, nombre de téléchargements simultanés
    limité par serveur (``tile_cache.host_slots``). Lève
    ``requests.HTTPError`` si le serveur refuse (403, ou HTTP 200 avec
    l'en-tête ``x-blocked``). L'appelant ne doit pas afficher ce contenu.
    """
    import requests
    from tile_cache import host_slots
    with host_slots(url):
        response = _tile_session().get(
            url,
            headers={"User-Agent": NOMINATIM_UA},
            timeout=_TILE_TIMEOUT_S,
        )
    try:
        if tile_response_blocked(response.status_code, response.headers):
            raise requests.HTTPError(
                f"tuile refusee HTTP {response.status_code}",
                response=response,
            )
        return response.content
    finally:
        response.close()


def _request_map_tile(self, zoom: int, x: int, y: int, db_cursor=None):
    """Remplace ``TkinterMapView.request_image``.

    1. Tuile en cache disque et de moins de 7 jours : servie sans réseau.
    2. Sinon téléchargée (``fetch_map_tile``), puis écrite sur disque.
    3. Réseau indisponible, erreur du serveur ou image illisible : une tuile
       en cache, même ancienne, est servie. 429 et 5xx ne sont pas
       mémorisés (la case sera redemandée).
    Une tuile refusée (« Access blocked ») n'est jamais affichée ni écrite.
    ``db_cursor`` (curseur de la bibliothèque) n'est plus utilisé : la
    lecture passe par ``tile_cache``, sur la même table.
    """
    import io

    import requests
    from PIL import Image, ImageTk, UnidentifiedImageError

    key = f"{zoom}{x}{y}"
    server = self.tile_server
    overlay = getattr(self, "overlay_tile_server", None)
    cache = None
    cached = None
    if overlay is None:
        try:
            from tile_cache import cache_for
            cache = cache_for(getattr(self, "database_path", None))
            if cache is not None:
                cached = cache.get(zoom, x, y, server)
        except Exception:
            cache, cached = None, None

    def _photo(data: bytes):
        image = Image.open(io.BytesIO(data))
        if not self.running:
            return self.empty_tile_image
        image_tk = ImageTk.PhotoImage(image)
        self.tile_image_cache[key] = image_tk
        return image_tk

    db_only = getattr(self, "use_database_only", False)
    if cached is not None and (cached[1] or db_only):
        try:
            return _photo(cached[0])
        except Exception:
            cached = None          # tuile illisible : on la retélécharge
    if db_only:
        return self.empty_tile_image

    try:
        url = (server
               .replace("{x}", str(x))
               .replace("{y}", str(y))
               .replace("{z}", str(zoom)))
        data = fetch_map_tile(url)
        image = Image.open(io.BytesIO(data))

        if overlay is not None:
            url = (overlay
                   .replace("{x}", str(x))
                   .replace("{y}", str(y))
                   .replace("{z}", str(zoom)))
            image_overlay = Image.open(io.BytesIO(fetch_map_tile(url)))
            image = image.convert("RGBA")
            image_overlay = image_overlay.convert("RGBA")
            if image_overlay.size is not (self.tile_size, self.tile_size):
                resample = getattr(Image, "LANCZOS", Image.Resampling.LANCZOS)
                image_overlay = image_overlay.resize(
                    (self.tile_size, self.tile_size), resample)
            image.paste(image_overlay, (0, 0), image_overlay)
        elif cache is not None:
            cache.put(zoom, x, y, server, data,
                      max_zoom=getattr(self, "max_zoom", 19) or 19)

        if not self.running:
            return self.empty_tile_image
        image_tk = ImageTk.PhotoImage(image)
        self.tile_image_cache[key] = image_tk
        return image_tk

    except (UnidentifiedImageError, requests.HTTPError) as e:
        # Une tuile ancienne déjà sur disque reste la meilleure image.
        if cached is not None:
            try:
                return _photo(cached[0])
            except Exception:
                pass
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status in (429, 500, 502, 503, 504):
            # Serveur saturé ou en panne : erreur passagère, la case sera
            # redemandée (pas de tuile vide mémorisée).
            return self.empty_tile_image
        # Refus stable (« Access blocked », 403, 404) ou contenu illisible :
        # tuile vide mémorisée, pour ne pas marteler le serveur.
        self.tile_image_cache[key] = self.empty_tile_image
        return self.empty_tile_image
    except Exception:
        # Réseau indisponible ou lent : une tuile ancienne vaut mieux que
        # rien. Sans cache, la case reste vide et sera redemandée.
        if cached is not None:
            try:
                return _photo(cached[0])
            except Exception:
                pass
        return self.empty_tile_image


def _install_map_tile_client() -> None:
    """Branche le client tuiles sur le widget, une seule fois."""
    if tkintermapview is None:
        return
    current = tkintermapview.TkinterMapView.request_image
    if getattr(current, "_chirotool_tiles", False):
        return
    _request_map_tile._chirotool_tiles = True  # type: ignore[attr-defined]
    tkintermapview.TkinterMapView.request_image = _request_map_tile


_install_map_tile_client()


def _points_from_raw(raw: dict) -> list[dict]:
    """Extrait les points [{nom, lat, lon}] d'un site brut de l'API.

    ATTENTION : Vigie-Chiro stocke [lat, lon] (ordre NON-STANDARD GeoJSON qui
    attendrait [lon, lat]). Validé par recoupement avec le portail. Ne pas
    « corriger » (cf vigiechiro_api.py côté écriture).
    """
    pts: list[dict] = []
    for loc in raw.get("localites") or []:
        for g in (loc.get("geometries") or {}).get("geometries", []):
            if g.get("type") != "Point":
                continue
            coords = g.get("coordinates") or []
            if len(coords) >= 2:
                pts.append({
                    "nom": loc.get("nom", "?"),
                    "lat": float(coords[0]),
                    "lon": float(coords[1]),
                })
    return pts


def site_entry_from_raw(raw: dict | None, *, is_mine: bool = False
                        ) -> dict | None:
    """Site brut du portail vers l'entrée lue par la carte."""
    import re
    if not isinstance(raw, dict) or not raw.get("_id"):
        return None
    titre = raw.get("titre") or ""
    m = re.search(r"-(\d{5,6})\s*$", titre)
    return {
        "id": raw.get("_id"),
        "numero": m.group(1).zfill(6) if m else None,
        "titre": titre,
        "points": _points_from_raw(raw),
        "is_mine": bool(is_mine),
    }


def square_centre_from_raw(raw: dict | None) -> tuple[float, float] | None:
    """Centre de la maille STOC du carré (``grille_stoc.centre``), ou None."""
    try:
        coords = raw["grille_stoc"]["centre"]["coordinates"]
        lon, lat = float(coords[0]), float(coords[1])
    except (TypeError, KeyError, IndexError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _external_sites_path():
    """Fichier mémorisant les carrés d'AUTRES observateurs où l'utilisateur a
    ajouté un point (l'API /moi/sites ne les liste pas → il faut les re-fetch
    par id pour qu'ils restent visibles sur la carte)."""
    from gui_config import config_dir
    return config_dir() / "external_sites.json"


def _load_external_site_ids() -> list[str]:
    try:
        import json
        p = _external_sites_path()
        if p.is_file():
            return [str(x) for x in json.loads(p.read_text(encoding="utf-8")) if x]
    except Exception:
        pass
    return []


def site_ids_from_participations(participations) -> list[str]:
    """Ids de carré portés par des participations (dict ``site`` ou chaîne)."""
    out: list[str] = []
    seen: set[str] = set()
    for item in participations or []:
        if not isinstance(item, dict):
            continue
        site_ref = item.get("site")
        if isinstance(site_ref, dict):
            sid = str(site_ref.get("_id") or "")
        else:
            sid = str(site_ref) if site_ref else ""
        if sid and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def foreign_square_ids(own_ids, participation_ids, remembered_ids) -> list[str]:
    """Carrés à recharger : mémorisés d'abord, puis ceux de mes participations.

    Exclut les carrés déjà listés comme miens, et les doublons. N'écrit rien.
    """
    own = {str(x) for x in (own_ids or []) if x}
    out: list[str] = []
    seen: set[str] = set()
    for raw in list(remembered_ids or []) + list(participation_ids or []):
        sid = str(raw) if raw else ""
        if not sid or sid in own or sid in seen:
            continue
        seen.add(sid)
        out.append(sid)
    return out


def _remember_external_site_id(site_id: str) -> None:
    try:
        import json
        ids = _load_external_site_ids()
        if site_id and site_id not in ids:
            ids.append(site_id)
            _external_sites_path().write_text(json.dumps(ids), encoding="utf-8")
    except Exception:
        pass


# -- Cache des sites (affichage immédiat) -----------------------------------
# Les sites et points du compte sont gardés sur le poste. À l'ouverture de
# la carte, ils s'affichent tout de suite, puis sont actualisés en
# arrière-plan. Le cache est lié au jeton (empreinte, jamais le jeton) : un
# autre compte sur le même poste ne voit pas ces points.

SITES_CACHE_MAX_AGE_DAYS = 30


def _sites_cache_path():
    from gui_config import config_dir
    return config_dir() / "map_sites_cache.json"


def token_fingerprint(token: str | None) -> str:
    """Empreinte courte du jeton (le jeton lui-même n'est jamais écrit)."""
    import hashlib
    if not token:
        return ""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def save_sites_cache(token: str | None, sites: list[dict]) -> None:
    import json
    import time
    fp = token_fingerprint(token)
    if not fp:
        return
    try:
        path = _sites_cache_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(
            {"token": fp, "saved_at": time.time(), "sites": sites},
            ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        logging.getLogger("chirotool.map").exception("cache des sites")


def load_sites_cache(token: str | None, *, now: float | None = None
                     ) -> list[dict] | None:
    """Sites en cache pour ce jeton, ou None (autre jeton, trop vieux, absent)."""
    import json
    import time
    fp = token_fingerprint(token)
    if not fp:
        return None
    try:
        path = _sites_cache_path()
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("token") != fp:
        return None
    age = (now if now is not None else time.time()) - float(data.get("saved_at") or 0)
    if age > SITES_CACHE_MAX_AGE_DAYS * 86400:
        return None
    sites = data.get("sites")
    return sites if isinstance(sites, list) else None


def add_point_to_sites(sites: list[dict], *, site_id: str, numero,
                       point_name: str, lat: float, lon: float,
                       is_mine: bool) -> list[dict]:
    """Ajoute un point créé à la liste en mémoire, sans recharger le portail.

    Le carré existe : le point y est ajouté s'il n'y est pas déjà. Sinon une
    entrée de carré est créée. Retourne la liste (modifiée en place).
    """
    name = (point_name or "").strip()
    for s in sites:
        if s.get("id") == site_id:
            pts = s.setdefault("points", [])
            if not any((p.get("nom") or "").upper() == name.upper() for p in pts):
                pts.append({"nom": name, "lat": float(lat), "lon": float(lon)})
            return sites
    digits = "".join(c for c in str(numero or "") if c.isdigit())
    sites.append({
        "id": site_id,
        "numero": digits.zfill(6) if digits else None,
        "titre": "",
        "points": [{"nom": name, "lat": float(lat), "lon": float(lon)}],
        "is_mine": bool(is_mine),
    })
    return sites


# -- Point actif (continuité carte → wizard meta) ---------------------------
# Dernier point créé ou réutilisé sur la carte. Le wizard de métadonnées
# s'en sert pour préremplir carré + point (y compris sites d'autres obs.,
# absents de /moi/sites et donc de list_my_recent_points).

ACTIVE_POINT_MAX_AGE_DAYS = 7


def _active_point_path():
    from gui_config import config_dir
    return config_dir() / "active_point.json"


def save_active_point(*, site_id: str, numero: str | None, point: str,
                      lat: float | None = None, lon: float | None = None,
                      is_mine: bool = True,
                      source: str = "create") -> dict:
    """Persiste le point de travail courant. Retourne le dict écrit."""
    from datetime import datetime
    import json

    num = ""
    if numero is not None and str(numero).strip():
        digits = "".join(c for c in str(numero) if c.isdigit())
        num = digits.zfill(6) if digits else str(numero).strip()

    payload = {
        "site_id": site_id or "",
        "numero": num,
        "point": (point or "").strip().upper(),
        "lat": float(lat) if lat is not None else None,
        "lon": float(lon) if lon is not None else None,
        "is_mine": bool(is_mine),
        "source": source if source in ("create", "reuse") else "create",
        "selected_at": datetime.now().isoformat(timespec="seconds"),
    }
    _active_point_path().write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def load_active_point() -> dict | None:
    """Charge le point actif, ou None si absent/invalide."""
    try:
        import json
        p = _active_point_path()
        if not p.is_file():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if not (data.get("point") or data.get("numero")):
            return None
        return data
    except Exception:
        return None


def clear_active_point() -> bool:
    """Oublie le point actif. True si un fichier a été effacé."""
    try:
        p = _active_point_path()
        if p.is_file():
            p.unlink()
            return True
    except Exception:
        pass
    return False


def active_point_matches(ap: dict | None, site, point) -> bool:
    """True si ``ap`` désigne ce carré et ce point (casse, zéros ignorés)."""
    if not ap:
        return False

    def _num(v) -> str:
        digits = "".join(c for c in str(v or "") if c.isdigit())
        return digits.zfill(6) if digits else ""

    return (_num(ap.get("numero")) == _num(site)
            and str(ap.get("point") or "").strip().upper()
            == str(point or "").strip().upper())


def active_point_is_fresh(ap: dict | None, *,
                          max_age_days: int = ACTIVE_POINT_MAX_AGE_DAYS,
                          now=None) -> bool:
    """True si ``ap`` a un selected_at récent (défaut < 7 jours)."""
    if not ap:
        return False
    ts = ap.get("selected_at") or ""
    if not ts:
        return False
    try:
        from datetime import datetime, timedelta
        selected = datetime.fromisoformat(str(ts).replace("Z", ""))
        ref = now if now is not None else datetime.now()
        return (ref - selected) <= timedelta(days=max_age_days)
    except Exception:
        return False


def should_prefill_from_active(
    prefill_site: str | None,
    prefill_point: str | None,
    active: dict | None,
    *,
    max_age_days: int = ACTIVE_POINT_MAX_AGE_DAYS,
    now=None,
) -> bool:
    """Décide si le wizard meta doit préremplir depuis active_point.

    Seulement si le carré ET le point sont vides. Un carré connu sans point
    (ou l'inverse) ne reçoit rien : le point actif d'un autre carré, ou un
    autre point du même carré, se mélangeait à la saisie de cette nuit.
    """
    if not active_point_is_fresh(active, max_age_days=max_age_days, now=now):
        return False
    site_ok = bool(prefill_site and str(prefill_site).strip())
    point_ok = bool(prefill_point and str(prefill_point).strip())
    return not site_ok and not point_ok


def active_point_as_recent(ap: dict) -> dict:
    """Normalise active_point vers le shape des entrées « Points récents »."""
    return {
        "numero": ap.get("numero") or "",
        "site_id": ap.get("site_id") or "",
        "point": ap.get("point") or "",
        "lat": ap.get("lat"),
        "lon": ap.get("lon"),
        "updated": ap.get("selected_at") or "",
        "is_mine": bool(ap.get("is_mine", True)),
        "is_active": True,
        "source": ap.get("source") or "create",
    }


def merge_recent_points(mine: list[dict], external: list[dict],
                        active: dict | None, *,
                        max_total: int = 20,
                        max_age_days: int = ACTIVE_POINT_MAX_AGE_DAYS,
                        now=None) -> list[dict]:
    """Fusionne points API (miens + externes) avec le point actif en tête.

    Déduplication par (numero, point) — l'entrée active gagne si conflit.
    Les points non-frais hors active restent listés (récents API).
    """
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def _key(p: dict) -> tuple[str, str]:
        num = str(p.get("numero") or "").strip()
        digits = "".join(c for c in num if c.isdigit())
        if digits:
            num = digits.zfill(6)
        pt = str(p.get("point") or "").strip().upper()
        return (num, pt)

    def _add(p: dict) -> None:
        k = _key(p)
        if not k[0] and not k[1]:
            return
        if k in seen:
            return
        seen.add(k)
        out.append(p)

    if active_point_is_fresh(active, max_age_days=max_age_days, now=now):
        _add(active_point_as_recent(active))  # type: ignore[arg-type]

    for p in mine or []:
        row = dict(p)
        row.setdefault("is_mine", True)
        row.setdefault("is_active", False)
        _add(row)

    for p in external or []:
        row = dict(p)
        row["is_mine"] = False
        row.setdefault("is_active", False)
        _add(row)

    return out[:max_total]


_nominatim_lock = threading.Lock()
_nominatim_last_call = [0.0]  # [ts] — mutable closure-friendly
_nominatim_cache: dict[tuple, list[dict]] = {}  # (query_normalized, limit) → results
_nominatim_cache_max = 128


def nominatim_search(query: str, *, limit: int = 7, timeout: float = 8.0) -> list[dict]:
    """Recherche Nominatim respectant les règles d'usage (1 req/s, UA, cache).

    - Cache mémoire LRU-like (simple dict borné) pour éviter les allers-retours
      quand l'utilisateur efface et retape la même chaîne.
    - Verrou global pour sérialiser les requêtes à 1 req/s, évite la bannière.
    - Exceptions réseau propagées au caller (qui décide d'afficher/ignorer).
    """
    import time
    import requests
    key = (query.strip().lower(), limit)
    if key in _nominatim_cache:
        return _nominatim_cache[key]
    with _nominatim_lock:
        # Attente minimale entre deux appels
        elapsed = time.monotonic() - _nominatim_last_call[0]
        if elapsed < NOMINATIM_MIN_INTERVAL_S:
            time.sleep(NOMINATIM_MIN_INTERVAL_S - elapsed)
        try:
            r = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": query, "format": "json", "limit": limit,
                         "countrycodes": "fr", "addressdetails": 0,
                         "accept-language": "fr"},
                headers={"User-Agent": NOMINATIM_UA},
                timeout=timeout,
            )
            _nominatim_last_call[0] = time.monotonic()
            r.raise_for_status()
            data = r.json()
        except Exception:
            # On garde la fenêtre de rate-limit à jour même en cas d'erreur
            _nominatim_last_call[0] = time.monotonic()
            raise
    # Cache (borné). Éviction FIFO naïve quand plein.
    if len(_nominatim_cache) >= _nominatim_cache_max:
        try:
            _nominatim_cache.pop(next(iter(_nominatim_cache)))
        except StopIteration:
            pass
    _nominatim_cache[key] = data
    return data


_reverse_cache: dict[tuple, str] = {}

# Découpage administratif officiel (geo.api.gouv.fr, Etalab) : 40 à 60 ms
# par recherche contre 1 à 3 s pour Nominatim, sans la limite d'une
# requête par seconde. Nominatim reste le secours (lieux-dits, panne).
GEO_API_COMMUNES = "https://geo.api.gouv.fr/communes"
_geo_session_holder: list = []
_geo_lock = threading.Lock()


def _geo_session():
    import requests
    with _geo_lock:
        if not _geo_session_holder:
            s = requests.Session()
            s.headers["User-Agent"] = NOMINATIM_UA
            _geo_session_holder.append(s)
        return _geo_session_holder[0]


def _geo_commune_results(items) -> list[dict]:
    """Réponse geo.api.gouv.fr vers le format lu par la carte
    (``display_name``, ``lat``, ``lon``, ``short``)."""
    out: list[dict] = []
    for c in items or []:
        try:
            lon, lat = (c.get("centre") or {}).get("coordinates")[:2]
        except (TypeError, ValueError):
            continue
        nom = str(c.get("nom") or "").strip()
        if not nom:
            continue
        dep = c.get("departement") or {}
        dep_code = str(dep.get("code") or "").strip()
        dep_nom = str(dep.get("nom") or "").strip()
        cps = c.get("codesPostaux") or []
        cp = str(cps[0]) if cps else ""
        label_dep = f"{dep_nom} ({dep_code})" if dep_nom and dep_code \
            else (dep_nom or dep_code)
        out.append({
            "display_name": ", ".join(x for x in (nom, cp, label_dep, "France") if x),
            "short": "  ·  ".join(x for x in (nom, cp, label_dep) if x),
            "lat": str(lat), "lon": str(lon),
        })
    return out


def commune_search(query: str, *, limit: int = 7,
                   fallback: bool = True) -> list[dict]:
    """Communes par nom ou code postal ; Nominatim si rien ou en panne.

    Même format de résultat que ``nominatim_search``. Exceptions réseau
    propagées seulement si les deux services échouent.

    ``fallback=False`` (saisie en cours) : geo.api.gouv.fr seul. La
    politique d'usage de Nominatim interdit l'autocomplétion, et tous les
    postes partagent le même User-Agent : un blocage les toucherait tous.
    Nominatim ne sert qu'à une recherche explicite (Entrée, Rechercher).
    """
    q = str(query or "").strip()
    if not q:
        return []
    key = ("geo", q.lower(), limit)
    if key in _nominatim_cache:
        return _nominatim_cache[key]
    params = {"fields": "nom,codesPostaux,centre,departement",
              "boost": "population", "limit": limit}
    compact = q.replace(" ", "")
    if compact.isdigit() and len(compact) == 5:
        params["codePostal"] = compact
    else:
        params["nom"] = q
    results: list[dict] = []
    try:
        r = _geo_session().get(GEO_API_COMMUNES, params=params, timeout=4)
        r.raise_for_status()
        results = _geo_commune_results(r.json())
    except Exception:
        results = []
    if not results:
        if not fallback:
            return []
        return nominatim_search(q, limit=limit)
    if len(_nominatim_cache) >= _nominatim_cache_max:
        try:
            _nominatim_cache.pop(next(iter(_nominatim_cache)))
        except StopIteration:
            pass
    _nominatim_cache[key] = results
    return results


def _geo_reverse_commune(lat: float, lon: float) -> str | None:
    try:
        r = _geo_session().get(
            GEO_API_COMMUNES,
            params={"lat": lat, "lon": lon, "fields": "nom"}, timeout=4)
        r.raise_for_status()
        items = r.json() or []
        nom = str((items[0] or {}).get("nom") or "").strip() if items else ""
        return nom or None
    except Exception:
        return None


def reverse_commune(lat: float, lon: float, *, timeout: float = 8.0) -> str | None:
    """Commune (ville/village) depuis des coordonnées via Nominatim reverse.

    Mêmes règles d'usage (1 req/s, User-Agent, cache). Retourne None si
    introuvable ou en cas d'erreur réseau (jamais d'exception propagée).
    """
    import time
    import requests
    key = (round(float(lat), 4), round(float(lon), 4))
    if key in _reverse_cache:
        return _reverse_cache[key]
    # Service officiel d'abord (rapide, France entière), Nominatim ensuite.
    commune = _geo_reverse_commune(lat, lon)
    if commune:
        if len(_reverse_cache) >= _nominatim_cache_max:
            try:
                _reverse_cache.pop(next(iter(_reverse_cache)))
            except StopIteration:
                pass
        _reverse_cache[key] = commune
        return commune
    with _nominatim_lock:
        elapsed = time.monotonic() - _nominatim_last_call[0]
        if elapsed < NOMINATIM_MIN_INTERVAL_S:
            time.sleep(NOMINATIM_MIN_INTERVAL_S - elapsed)
        try:
            r = requests.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"lat": lat, "lon": lon, "format": "jsonv2",
                         "zoom": 10, "addressdetails": 1, "accept-language": "fr"},
                headers={"User-Agent": NOMINATIM_UA},
                timeout=timeout,
            )
            _nominatim_last_call[0] = time.monotonic()
            r.raise_for_status()
            data = r.json()
        except Exception:
            _nominatim_last_call[0] = time.monotonic()
            return None
    addr = (data or {}).get("address") or {}
    commune = (addr.get("city") or addr.get("town") or addr.get("village")
               or addr.get("municipality") or addr.get("hamlet"))
    if commune:
        if len(_reverse_cache) >= _nominatim_cache_max:
            try:
                _reverse_cache.pop(next(iter(_reverse_cache)))
            except StopIteration:
                pass
        _reverse_cache[key] = commune
    return commune


class MapPanel(ctk.CTkFrame):
    """Panneau carte intégrable dans la GUI."""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)

        if tkintermapview is None:
            self._build_missing_widget()
            return

        self._sites_loaded = False
        self._sites_cache: list[dict] = []
        self._markers: list = []
        self._polygons: list = []
        self._current_focus: str | None = None
        self._add_point_mode = False
        self._add_point_marker = None
        self._pick_mode = False
        self._pick_on_result = None
        self._pick_on_cancel = None
        self._focus_markers: list = []
        # FOCUS « Voir sur la carte » : ne pas laisser load_sites_async
        # recentrer sur toute la métropole et effacer le highlight.
        self._focus_state: dict | None = None
        self._focus_session_ref = None          # SessionState | path-like
        self._focus_campaign_paths: list = []
        self._carre_preview_markers: list = []   # points du carré résolu (aperçu)
        # Registre optionnel pour colorer les markers selon l'état des sites.
        # Alimenté via set_registry() par gui_app au changement de workspace.
        self._registry = None
        self._site_states_cache: dict[str, str] = {}
        # Fiche récap overlay ouverte au clic sur un marker
        self._point_popup: ctk.CTkFrame | None = None
        self._point_popup_bind_id: str | None = None
        # Cache des participations API (indexé par site_id), peuplé au 1er
        # chargement des sites. Permet à la fiche récap d'afficher l'historique
        # même sans avoir lancé « Sync API » explicitement dans le Registre.
        self._api_participations_by_site: dict[str, list[dict]] = {}

        self._build_ui()

    def set_registry(self, registry) -> None:
        """Injecte une Registry pour enrichir le rendu (couleur markers).

        Appelé par gui_app.ChiroToolApp au changement de workspace. None = pas
        d'enrichissement (markers bleu par défaut).
        """
        self._registry = registry
        self._site_states_cache.clear()
        # Re-render si des markers sont déjà posés
        if self._sites_cache:
            try:
                self._render_markers()
            except Exception:
                pass

    def _state_for_site(self, site: dict) -> str:
        """Retourne l'état agrégé du site : 'done' / 'in_progress' / 'idle'.

        - 'done'        : au moins 1 participation TERMINE cette année
        - 'in_progress' : participation EN_COURS ou PLANIFIE
        - 'idle'        : aucune participation connue → site "à travailler"
        """
        numero = site.get("numero") or ""
        if not numero or self._registry is None:
            return "idle"
        if numero in self._site_states_cache:
            return self._site_states_cache[numero]
        state = "idle"
        try:
            from datetime import datetime
            year = datetime.now().year
            lock = getattr(self._registry, "_lock", None)
            with (lock if lock is not None else threading.Lock()):
                conn = self._registry._get_conn()
                rows = conn.execute(
                    "SELECT api_etat, date_debut FROM sessions "
                    "WHERE n_site_tadarida=? AND api_etat IS NOT NULL",
                    (numero,),
                ).fetchall()
            etats_this_year = []
            for r in rows:
                d = r["date_debut"] or ""
                # On tolère les dates ISO ou "YYYY-MM-DD..."
                if d[:4] == str(year):
                    etats_this_year.append(r["api_etat"])
            if any(e in ("TERMINE", "FINI") for e in etats_this_year):
                state = "done"
            elif any(e in ("EN_COURS", "PLANIFIE") for e in etats_this_year):
                state = "in_progress"
        except Exception:
            state = "idle"
        self._site_states_cache[numero] = state
        return state

    # -- UI -----------------------------------------------------------------

    def _build_missing_widget(self):
        """Affiche un message d'erreur si tkintermapview manque."""
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        msg = ctk.CTkLabel(
            self,
            text=("La carte nécessite le module tkintermapview.\n"
                  "Installe-le avec :\n\n"
                  "    pip install tkintermapview"),
            font=ctk.CTkFont(size=13),
            justify="center",
        )
        msg.grid(row=0, column=0)

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Barre de contrôle
        ctrl = ctk.CTkFrame(self, fg_color="transparent")
        ctrl.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        ctrl.grid_columnconfigure(4, weight=1)

        ctk.CTkLabel(ctrl, text="Fond :",
                      font=ctk.CTkFont(size=11)).grid(row=0, column=0, padx=(0, 4))

        self.tile_var = ctk.StringVar(value=DEFAULT_TILE)
        tile_menu = ctk.CTkOptionMenu(
            ctrl, variable=self.tile_var, width=220, height=28,
            values=list(TILE_SERVERS.keys()),
            command=self._on_tile_change,
        )
        tile_menu.grid(row=0, column=1, padx=(0, 8))

        self.reload_btn = ctk.CTkButton(
            ctrl, text="⟳ Recharger sites", height=28, width=140,
            command=self._on_reload_sites,
        )
        self.reload_btn.grid(row=0, column=2, padx=(0, 8))

        self.add_point_btn = ctk.CTkButton(
            ctrl, text="➕ Ajouter un point", height=28, width=160,
            command=self._toggle_add_point_mode,
        )
        self.add_point_btn.grid(row=0, column=3, padx=(0, 8))

        # Boutons de navigation rapide : recentrer sur la France / tous mes sites.
        # Utiles quand l'utilisateur s'est perdu en zoomant très loin.
        self.home_btn = ctk.CTkButton(
            ctrl, text="🏠", height=28, width=36,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            hover_color=("gray75", "gray35"),
            command=self._view_france,
        )
        self.home_btn.grid(row=0, column=5, padx=(0, 4))

        self.fit_sites_btn = ctk.CTkButton(
            ctrl, text="📍 Mes sites", height=28, width=100,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            hover_color=("gray75", "gray35"),
            command=self._view_all_sites,
        )
        self.fit_sites_btn.grid(row=0, column=6, padx=(0, 0))

        # Seconde ligne : recherche d'adresse/commune avec autocomplétion
        self.search_var = ctk.StringVar()
        self.search_entry = ctk.CTkEntry(
            ctrl, textvariable=self.search_var, height=28,
            placeholder_text="🔍  Commune (suggestions après 3 lettres), "
                               "adresse ou lieu-dit : Entrée",
        )
        self.search_entry.grid(row=1, column=0, columnspan=4,
                                 sticky="ew", padx=(0, 8), pady=(4, 0))
        self.search_entry.bind("<Return>", lambda e: self._on_search())
        # Autocomplétion des communes (geo.api.gouv.fr seul) : déclenche
        # après saisie (debounce 250 ms). Nominatim : Entrée ou Rechercher.
        self.search_var.trace_add("write", self._on_search_type)
        self._autocomplete_after = None
        self._last_query = ""

        self.search_btn = ctk.CTkButton(
            ctrl, text="Rechercher", height=28, width=110,
            command=self._on_search,
        )
        self.search_btn.grid(row=1, column=4, sticky="w", pady=(4, 0))

        # Dropdown d'autocomplétion (créé à la demande, positionné sur la carte)
        self.suggestions_box: ctk.CTkFrame | None = None

        self.status_lbl = ctk.CTkLabel(
            ctrl, text="(pas de sites chargés)",
            font=ctk.CTkFont(size=10),
            text_color=("gray40", "gray60"),
            anchor="e",
        )
        self.status_lbl.grid(row=0, column=4, sticky="e", padx=(8, 0))

        # Carte (pas de corner_radius : bug avec fg transparent du parent)
        from gui_config import cache_file
        cache_path = cache_file("map_cache.db")
        self.map = tkintermapview.TkinterMapView(
            self, corner_radius=0,
            database_path=str(cache_path),
        )
        self.map.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))

        def _prune_tiles(path=str(cache_path)):
            try:
                from tile_cache import cache_for
                cache = cache_for(path)
                if cache is not None:
                    cache.prune()
            except Exception:
                logging.getLogger("chirotool.tiles").exception("plafond du cache")
        threading.Thread(target=_prune_tiles, daemon=True).start()

        self.attrib_lbl = ctk.CTkLabel(
            self.map, text="",
            font=ctk.CTkFont(size=9),
            fg_color=("#ffffff", "#1c1c1c"),
            text_color=("#333333", "#dddddd"),
            corner_radius=3,
        )

        # Position par défaut : centre de la France métropolitaine
        self.map.set_position(46.8, 2.4)
        self.map.set_zoom(6)
        # Appliquer le tile server par défaut
        self._on_tile_change(DEFAULT_TILE)

    # -- Tiles --------------------------------------------------------------

    def _on_tile_change(self, choice: str):
        url, max_zoom = TILE_SERVERS.get(choice, TILE_SERVERS[DEFAULT_TILE])
        try:
            self.map.set_tile_server(url, max_zoom=max_zoom)
        except Exception:
            pass
        text = TILE_ATTRIBUTION.get(choice, "")
        if not hasattr(self, "attrib_lbl"):
            return
        self.attrib_lbl.configure(text=text)
        if text:
            self.attrib_lbl.place(relx=1.0, rely=1.0, x=-8, y=-8, anchor="se")
            self.attrib_lbl.lift()
        else:
            self.attrib_lbl.place_forget()

    # -- Chargement des sites ----------------------------------------------

    def load_sites_async(self, *, force: bool = False):
        """Affiche les sites connus tout de suite, puis les actualise.

        Les sites en cache (même jeton) sont dessinés immédiatement. Le
        portail est relu en arrière-plan. Le résultat remplace le cache
        sans recentrer une carte déjà affichée. Jeton expiré : les points
        en cache restent, et la barre d'état le dit.
        """
        if self._sites_loaded and not force:
            return
        self._sites_loaded = True
        # Chaque chargement a un numéro. Une réponse arrivée après un
        # chargement plus récent est ignorée : sinon un point créé entre
        # deux actualisations pouvait disparaître de la carte.
        self._sites_load_seq = getattr(self, "_sites_load_seq", 0) + 1
        seq = self._sites_load_seq
        token = load_token()
        shown_from_cache = False
        if token and not self._sites_cache:
            cached = load_sites_cache(token)
            if cached:
                self._on_sites_loaded(cached)
                shown_from_cache = True
        recenter = not (shown_from_cache or self._sites_cache)
        self.status_lbl.configure(
            text=("actualisation des sites…" if not recenter
                  else "chargement des sites…"),
            text_color=("gray40", "gray60"))

        def _own_sites_ready(own):
            # Premier lancement (rien en cache) : les points du compte
            # s'affichent sans attendre l'historique des nuits.
            if not recenter:
                return
            try:
                self.after(0, lambda: self._on_own_sites_early(own, seq))
            except Exception:
                pass

        def _worker():
            try:
                sites = self._fetch_sites(token, on_own_sites=_own_sites_ready)
            except Exception as e:
                from vigiechiro_api import TokenExpiredError
                log = logging.getLogger("chirotool.map")
                if isinstance(e, TokenExpiredError):
                    # 6. Ne parler du cache que s'il y a des points affichés.
                    msg = ("jeton Vigie-Chiro expiré : Préférences, API "
                           "Vigie-Chiro."
                           + (" Les points affichés viennent du cache."
                              if self._sites_cache else ""))
                    log.warning("chargement des sites : jeton expiré")
                else:
                    msg = (f"portail injoignable ({e}). Les points affichés "
                           "viennent du cache." if self._sites_cache
                           else f"chargement impossible : {e}")
                    log.exception("chargement des sites")
                self.after(0, lambda m=msg: self.status_lbl.configure(
                    text=m, text_color=("#cf222e", "#f85149")))
                return
            self.after(0, lambda: self._on_sites_refreshed(
                sites, recenter, seq=seq, token=token))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_own_sites_early(self, own: list[dict], seq: int) -> None:
        """Dessine les carrés du compte avant la fin du chargement.

        Ignoré si un chargement plus récent a eu lieu ou si des points sont
        déjà affichés. Rien n'est écrit dans le cache : seul le résultat
        complet l'est (``_on_sites_refreshed``).
        """
        if seq != getattr(self, "_sites_load_seq", seq):
            return
        if self._sites_cache or not own:
            return
        try:
            self._on_sites_loaded(own)
            # Le résultat complet ne recentrera pas une carte déjà montrée.
            self._early_shown_seq = seq
            self.status_lbl.configure(
                text="historique des nuits en cours de chargement…",
                text_color=("gray40", "gray60"))
        except Exception:
            logging.getLogger("chirotool.map").exception("affichage anticipé")

    def _on_sites_refreshed(self, sites: list[dict], recenter: bool, *,
                            seq: int | None = None,
                            token: str | None = None) -> None:
        """Résultat du portail. Redessine seulement si quelque chose a changé.

        Sur le fil de l'interface. Un résultat dépassé par un chargement
        plus récent est ignoré, et n'est pas écrit dans le cache disque.
        """
        if seq is not None and seq != getattr(self, "_sites_load_seq", seq):
            return
        if seq is not None and getattr(self, "_early_shown_seq", None) == seq:
            recenter = False
        if token:
            save_sites_cache(token, sites)
        if sites == self._sites_cache:
            n_pts = sum(len(s.get("points") or []) for s in sites)
            self.status_lbl.configure(
                text=f"{len(sites)} site(s) · {n_pts} point(s)",
                text_color=("gray40", "gray60"))
            return
        self._site_states_cache.clear()
        self._on_sites_loaded(sites, recenter=recenter)

    def _fetch_sites(self, token: str | None = None, *,
                     on_own_sites=None) -> list[dict]:
        """
        Retourne une liste de dicts avec :
            {id, numero, titre, protocole, points: [{nom, lat, lon}, ...]}

        Lève ``TokenExpiredError`` (jeton expiré) et les erreurs réseau :
        l'appelant garde alors les points en cache et le dit.

        ``on_own_sites(sites)`` : appelé (sur ce fil) dès que les carrés du
        compte sont lus, avant l'historique des nuits et les carrés des
        autres observateurs. Les pages sont lues 4 à la fois, et
        l'historique est lu pendant que les sites arrivent.
        """
        if token is None:
            token = load_token()
        if not token:
            # Fallback : à partir des manifests connus dans le workspace courant
            return self._fetch_from_manifests()

        from concurrent.futures import ThreadPoolExecutor
        from vigiechiro_api import VigieChiroClient
        client = VigieChiroClient(token)
        out = []
        import re

        def _all(path):
            fetch = getattr(client, "fetch_all_pages", None)
            if callable(fetch):
                return fetch(path, page_size=99, workers=4)
            if path == "/moi/sites":
                return list(client.iter_sites(mine_only=True))
            return list(client.iter_participations(mine_only=True))

        def _one(ext_id):
            try:
                return ext_id, client.get_site_raw(ext_id)
            except Exception:
                return ext_id, None

        pool = ThreadPoolExecutor(max_workers=4)
        try:
            return self._fetch_sites_with(
                client, pool, _all, _one, re, out, on_own_sites)
        finally:
            pool.shutdown(wait=False)

    def _fetch_sites_with(self, client, pool, _all, _one, re, out,
                          on_own_sites) -> list[dict]:
        # L'historique des nuits (le plus long) part tout de suite, avec les
        # carrés étrangers déjà connus ; les sites du compte en même temps.
        parts_future = pool.submit(_all, "/moi/participations")
        remembered = list(_load_external_site_ids())
        ext_futures = {ext_id: pool.submit(_one, ext_id)
                       for ext_id in remembered}
        for raw in _all("/moi/sites"):
            titre = raw.get("titre") or ""
            m = re.search(r"-(\d{5,6})\s*$", titre)   # n° Tadarida depuis le titre
            out.append({
                "id": raw.get("_id") or "",
                "numero": m.group(1).zfill(6) if m else None,
                "titre": titre,
                "points": _points_from_raw(raw),
                "is_mine": True,
            })
        if on_own_sites is not None:
            try:
                on_own_sites([dict(s) for s in out])
            except Exception:
                pass

        # Récupère aussi les participations de l'utilisateur pour nourrir
        # les fiches récap au clic sur un marker. Mis en cache indexé
        # par site_id pour retrouver vite. Sans ça, la fiche dirait
        # "aucune nuit enregistrée" alors que le site a bien un
        # historique côté serveur (mais pas encore dans le registre local).
        by_site: dict[str, list[dict]] = {}
        try:
            for p in parts_future.result():
                site_ref = p.get("site")
                # "site" peut être soit un string (ObjectId) soit un dict
                # embedded selon l'état de la réponse Eve
                if isinstance(site_ref, dict):
                    sid = site_ref.get("_id") or ""
                else:
                    sid = str(site_ref) if site_ref else ""
                if not sid:
                    continue
                by_site.setdefault(sid, []).append(p)
        except Exception:
            # Fetch participations non critique : la carte marche
            # sans (on tombera sur le fallback registre local).
            pass

        # Carrés d'autres observateurs. /moi/sites ne les liste pas.
        # On recharge par id : ceux déjà mémorisés, et ceux où j'ai une
        # participation. Pas d'écriture du fichier à chaque affichage.
        # Affecté en une fois : une fiche ouverte pendant le chargement ne
        # lit plus un historique à moitié rempli.
        self._api_participations_by_site = by_site
        own_ids = {s["id"] for s in out}
        flat_parts = [
            p for parts in self._api_participations_by_site.values()
            for p in parts
        ]
        ext_ids = foreign_square_ids(
            own_ids,
            site_ids_from_participations(flat_parts),
            remembered)

        # Un appel par carré, 4 à la fois. Les carrés déjà mémorisés sont
        # partis au début ; un carré devenu le mien n'est pas affiché deux
        # fois (foreign_square_ids l'écarte).
        for ext_id in ext_ids:
            if ext_id not in ext_futures:
                ext_futures[ext_id] = pool.submit(_one, ext_id)
        fetched = [ext_futures[ext_id].result() for ext_id in ext_ids]
        for ext_id, raw in fetched:
            if not raw:
                continue
            titre = raw.get("titre") or ""
            m = re.search(r"-(\d{5,6})\s*$", titre)
            out.append({
                "id": raw.get("_id") or ext_id,
                "numero": m.group(1).zfill(6) if m else None,
                "titre": titre,
                "points": _points_from_raw(raw),
                "is_mine": False,
            })
        return out

    def _fetch_from_manifests(self) -> list[dict]:
        """Tente de récupérer les sites depuis les manifests + API sans points GPS."""
        # Sans token ni accès local fiable, on retourne vide
        # (dans une vraie v2, on pourrait extraire depuis raw des manifests qui
        # ont vigiechiro_site_id mémorisé et refaire un get_site avec token)
        return []

    # -- Markers ------------------------------------------------------------

    def _clear_markers(self):
        # Ferme le popup ouvert : il pointait potentiellement vers un marker
        # qui va être détruit, l'overlay resterait orphelin sinon.
        try:
            self._close_point_popup()
        except Exception:
            pass
        for m in self._markers:
            try:
                m.delete()
            except Exception:
                pass
        self._markers.clear()
        # Marqueurs FOCUS (campagne + highlight) — sinon orphelins après re-render
        for m in getattr(self, "_focus_markers", []) or []:
            try:
                m.delete()
            except Exception:
                pass
        self._focus_markers = []
        for p in self._polygons:
            try:
                p.delete()
            except Exception:
                pass
        self._polygons.clear()

    # -- Clustering --------------------------------------------------------

    def _flat_points(self) -> list[tuple[float, float, dict, dict]]:
        """Aplatit self._sites_cache en liste (lat, lon, site, point)."""
        out = []
        for site in self._sites_cache:
            for pt in site["points"]:
                out.append((pt["lat"], pt["lon"], site, pt))
        return out

    def _compute_clusters(self, zoom: int) -> tuple[list, list]:
        """Retourne (clusters, singletons).

        - clusters  : [(lat_cent, lon_cent, n, [points_in_cluster])]
        - singletons: [(lat, lon, site, point)] — quand n=1 ou zoom ≥ seuil
        """
        points = self._flat_points()
        if zoom >= CLUSTER_ZOOM_THRESHOLD or len(points) < 20:
            # Pas de clustering : tous les points en singletons
            return [], points

        # Grid en degrés selon le zoom (taille de cellule ∝ 2^(-zoom))
        # À zoom 6 : ~1.4° par cellule ; à zoom 10 : ~0.09° ; à zoom 11 : ~0.04°
        # Formule simplifiée : cellule_deg = CLUSTER_GRID_PIXELS × 360 / (256 × 2^zoom)
        cell_deg = CLUSTER_GRID_PIXELS * 360.0 / (256.0 * (2 ** zoom))

        buckets: dict[tuple[int, int], list] = {}
        for lat, lon, site, pt in points:
            key = (int(lat / cell_deg), int(lon / cell_deg))
            buckets.setdefault(key, []).append((lat, lon, site, pt))

        clusters: list = []
        singletons: list = []
        for _key, items in buckets.items():
            if len(items) == 1:
                singletons.append(items[0])
            else:
                avg_lat = sum(i[0] for i in items) / len(items)
                avg_lon = sum(i[1] for i in items) / len(items)
                clusters.append((avg_lat, avg_lon, len(items), items))
        return clusters, singletons

    def _render_markers(self, *, precomputed: tuple | None = None):
        """Dessine les markers selon le zoom courant (singletons + clusters).

        ``precomputed`` : si fourni, évite de recalculer les clusters (gain
        sur gros volumes). Passé par _check_zoom après vérification signature.
        """
        # Choix de point centré sur une commune : le filtre 5 km reste
        # appliqué quand le zoom change ou que les sites arrivent.
        center = getattr(self, "_pick_center", None)
        if getattr(self, "_pick_mode", False) and center:
            self._apply_pick_radius_filter(*center)
            return
        self._clear_markers()
        if precomputed is not None:
            clusters, singletons = precomputed
        else:
            try:
                zoom = int(self.map.zoom)
            except Exception:
                zoom = 10
            clusters, singletons = self._compute_clusters(zoom)

        # Gestion des labels :
        # - Zoom "fort" (>= 11) : labels toujours visibles (utilisateur est en
        #   vue locale, peu de points à l'écran, label lisible)
        # - Zoom "moyen" (8-10) : labels visibles si pas trop denses (< 40
        #   singletons retournés par le clustering)
        # - Zoom "faible" (< 8) : labels cachés pour ne pas surcharger la vue
        #   France/région (les pastilles colorées suffisent, infos dispos au clic)
        try:
            zoom_now = int(self.map.zoom)
        except Exception:
            zoom_now = 10
        if zoom_now >= 11:
            hide_labels = False
        elif zoom_now >= 8:
            hide_labels = len(singletons) > 40
        else:
            hide_labels = True

        # Markers singletons — coloration selon l'état du site cette année :
        #   done        → vert (participation TERMINE)
        #   in_progress → orange (EN_COURS ou PLANIFIE)
        #   idle        → bleu (site disponible, pas encore travaillé cette année)
        state_colors = {
            "done":        ("#2ea043", "#1a6e2b", "#0f4419"),   # vert
            "in_progress": ("#f2a93b", "#a0651c", "#6a400c"),   # orange
            "idle":        ("#1f6feb", "#0d419d", "#0d419d"),   # bleu (défaut)
        }
        # Carré appartenant à un AUTRE observateur (point ajouté par l'utilisateur) :
        # violet, pour le distinguer de ses propres carrés.
        external_c = ("#8957e5", "#5a2ca0", "#3d1e6d")
        focus = getattr(self, "_focus_state", None)
        # Focus « Voir sur la carte » : rose vif + ★ (distinct de bleu/vert/orange)
        focus_c = ("#e11d48", "#9f1239", "#be123c")
        focus_drawn = False  # un seul pin au point de la nuit (pas d'overlay empilé)

        for lat, lon, site, pt in singletons:
            is_mine = site.get("is_mine", True)
            is_focus = self._is_focus_point(site, pt, lat, lon, focus)
            if is_focus:
                focus_drawn = True
            if hide_labels and not is_focus:
                title = ""  # pas de texte : rendu beaucoup plus rapide
            elif is_focus:
                # Un seul libellé court (évite superposer ★ NUIT + #carré · Zx)
                title = self._focus_marker_title(pt.get("nom"), focus)
            else:
                title = f"{pt['nom']}"
                if site.get("numero"):
                    title = f"#{site['numero']} · {pt['nom']}"
                if not is_mine:
                    title += "  (autre obs.)"
            if is_focus:
                circle_c, outside_c, text_c = focus_c
            elif not is_mine:
                circle_c, outside_c, text_c = external_c
            else:
                state = self._state_for_site(site)
                circle_c, outside_c, text_c = state_colors.get(
                    state, state_colors["idle"])
            marker = self.map.set_marker(
                lat, lon,
                text=title,
                marker_color_circle=circle_c,
                marker_color_outside=outside_c,
                text_color=text_c,
                # Callback clic : ouvre la fiche récap du point.
                # tkintermapview passe le marker en 1er argument, on capture
                # site+pt via défaut de lambda pour éviter la late-binding.
                command=lambda _m, s=site, p=pt: self._show_point_popup(s, p),
            )
            self._markers.append(marker)

        # Markers clusters (orange, avec nombre)
        for lat, lon, n, items in clusters:
            cluster_marker = self.map.set_marker(
                lat, lon,
                text=f"● {n} points",
                marker_color_circle="#e67e22",
                marker_color_outside="#a35014",
                text_color="#7a3c0e",
                command=lambda m, la=lat, lo=lon: self._on_cluster_click(la, lo),
            )
            self._markers.append(cluster_marker)

        # Autres points du contrat (gris), sans re-dessiner le pin FOCUS
        if focus:
            self._draw_campaign_markers_only(
                float(focus["lat"]), float(focus["lon"]),
                focus.get("campaign") or [],
            )
            if not focus_drawn:
                # Point hors cache API (ex. autre obs.) : un seul pin rose
                self._draw_single_focus_pin(
                    float(focus["lat"]), float(focus["lon"]),
                    self._focus_marker_title(
                        focus.get("point"), focus),
                )

    def _is_focus_point(self, site: dict, pt: dict, lat: float, lon: float,
                        focus: dict | None) -> bool:
        """True si ce marker est le point de la nuit en FOCUS."""
        if not focus:
            return False
        fnum = str(focus.get("numero") or "").strip()
        fpt = str(focus.get("point") or "").strip().upper()
        snum = str(site.get("numero") or "").strip()
        pnom = str(pt.get("nom") or "").strip().upper()
        if fnum and fpt and snum and pnom:
            if (fnum.zfill(6) == snum.zfill(6) or fnum == snum) and fpt == pnom:
                return True
        try:
            return (abs(float(lat) - float(focus["lat"])) < 1e-4
                    and abs(float(lon) - float(focus["lon"])) < 1e-4)
        except (TypeError, ValueError, KeyError):
            return False

    def _focus_marker_title(self, point_code, focus: dict | None) -> str:
        """Libellé unique lisible pour le pin FOCUS (pas de double ligne)."""
        code = str(point_code or (focus or {}).get("point") or "·").strip().upper()
        n = int((focus or {}).get("n_nights") or 1)
        if n > 1:
            return f"★ {code} · {n} nuits"
        return f"★ {code}"

    def _on_sites_loaded(self, sites: list[dict], recenter: bool = True):
        self._sites_cache = sites

        total_points = sum(len(s["points"]) for s in sites)

        # Si un FOCUS session est en cours, ne PAS recadrer sur toute la
        # métropole (c'était le bug « Voir sur la carte » → France entière).
        # On re-résout éventuellement les coords via le cache API fraîchement chargé.
        if self._focus_session_ref is not None:
            self._resolve_focus_from_session(self._focus_session_ref,
                                            self._focus_campaign_paths)

        if self._focus_state:
            if not (recenter is False and getattr(
                    self, "_current_focus", None) == (
                    float(self._focus_state["lat"]),
                    float(self._focus_state["lon"]))):
                try:
                    self.map.set_position(
                        float(self._focus_state["lat"]),
                        float(self._focus_state["lon"]),
                    )
                    self.map.set_zoom(15)
                except Exception:
                    pass
            self._render_markers()
            self._schedule_zoom_watch()
            lbl = self._focus_state.get("label") or "point"
            self.status_lbl.configure(
                text=f"📍 {lbl}  ·  {len(sites)} site(s) chargé(s)",
                text_color=("#e11d48", "#fb7185"),
            )
            return

        lats = [pt["lat"] for s in sites for pt in s["points"]]
        lons = [pt["lon"] for s in sites for pt in s["points"]]

        # Auto-centrer sur l'ensemble AVANT de dessiner (pour que le clustering
        # utilise le bon zoom), hors mode FOCUS. Pas pendant un choix de
        # point centré sur une commune, ni à l'actualisation d'une carte
        # déjà affichée (l'utilisateur a pu la déplacer).
        if (recenter and lats and lons
                and not getattr(self, "_pick_center", None)):
            avg_lat = sum(lats) / len(lats)
            avg_lon = sum(lons) / len(lons)
            self.map.set_position(avg_lat, avg_lon)
            if len(lats) == 1:
                self.map.set_zoom(14)
            else:
                span = max(max(lats) - min(lats), max(lons) - min(lons))
                if span < 0.01:    self.map.set_zoom(14)
                elif span < 0.1:   self.map.set_zoom(12)
                elif span < 1:     self.map.set_zoom(9)
                elif span < 5:     self.map.set_zoom(7)
                else:              self.map.set_zoom(6)

        self._render_markers()
        self._schedule_zoom_watch()

        if sites:
            self.status_lbl.configure(
                text=f"{len(sites)} site(s) · {total_points} point(s)",
                text_color=("gray40", "gray60"),
            )
        else:
            self.status_lbl.configure(
                text="aucun site chargé (token API absent ou pas de sites)",
                text_color=("gray40", "gray60"),
            )

    # -- Watcher du zoom : re-clusterise quand le zoom change --------------
    #
    # Stratégie anti-lag (pour les comptes avec 250+ sites) :
    # 1. Poll à 400ms pour détecter un zoom "en cours" (intervalle moins
    #    gourmand qu'un 250ms serré)
    # 2. Re-render UNIQUEMENT quand le zoom se stabilise (pas de changement
    #    pendant 3 ticks consécutifs ≈ 1.2s stable). Retour utilisateur :
    #    le zoom/dezoom rapide saturait la bande passante avec des requêtes
    #    de tuiles + re-render markers — on attend maintenant franchement
    #    l'arrêt avant de bouger.
    # 3. Skip si la signature de clustering reste identique entre 2 niveaux
    #    de zoom voisins.
    # Résultat : pendant que l'utilisateur dézoome activement, zéro re-render.
    # Le re-render se fait une seule fois après relâchement prolongé.

    def _schedule_zoom_watch(self):
        """Démarre la boucle de surveillance du zoom, une seule fois.

        Chaque chargement de sites en relançait une de plus : après quelques
        ajouts de points, plusieurs boucles recalculaient les regroupements.
        """
        if getattr(self, "_zoom_watch_on", False):
            return
        self._zoom_watch_on = True
        if not hasattr(self, "_last_rendered_zoom"):
            self._last_rendered_zoom = None
            self._last_observed_zoom = None
            self._zoom_stable_ticks = 0
            self._last_cluster_signature: tuple | None = None
        self.after(400, self._check_zoom)

    def _check_zoom(self):
        """Appelé périodiquement : re-rend quand le zoom se stabilise."""
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        if not self._sites_cache:
            self.after(250, self._check_zoom)
            return
        try:
            zoom = int(self.map.zoom)
        except Exception:
            zoom = 0

        # Détection de stabilité : le zoom doit rester identique 3 ticks de suite
        if zoom == self._last_observed_zoom:
            self._zoom_stable_ticks += 1
        else:
            self._zoom_stable_ticks = 0
            self._last_observed_zoom = zoom

        # Déclenche le re-render uniquement si :
        #  - zoom stabilisé (≥ 3 ticks au même niveau, ~1.2s)
        #  - ET différent du dernier niveau effectivement rendu
        if (self._zoom_stable_ticks >= 3
                and zoom != self._last_rendered_zoom):
            # Avant le render lourd, vérifie si la signature de clustering a
            # réellement changé. Deux zooms voisins peuvent donner les mêmes
            # buckets → inutile de détruire/recréer tous les markers.
            try:
                clusters, singletons = self._compute_clusters(zoom)
                sig = (
                    zoom < CLUSTER_ZOOM_THRESHOLD,
                    len(singletons),
                    len(clusters),
                    tuple(round(la, 2) for la, _lo, _n, _i in clusters[:20]),
                )
            except Exception:
                sig = (zoom,)

            if sig != self._last_cluster_signature:
                self._last_cluster_signature = sig
                try:
                    self._render_markers(precomputed=(clusters, singletons))
                except TypeError:
                    # Fallback si on n'accepte pas le kwarg
                    self._render_markers()
                except Exception:
                    pass
            self._last_rendered_zoom = zoom

        try:
            self.after(400, self._check_zoom)
        except Exception:
            pass

    def _on_cluster_click(self, lat: float, lon: float):
        """Clic sur un cluster → zoom in à la position."""
        try:
            current_zoom = int(self.map.zoom)
        except Exception:
            current_zoom = 10
        # Zoom d'1 cran à la fois pour animation douce
        new_zoom = min(19, current_zoom + 2)
        self.map.set_position(lat, lon)
        self.map.set_zoom(new_zoom)

    # -- Fiche récap au clic sur un marker ---------------------------------

    def _show_point_popup(self, site: dict, pt: dict):
        """Affiche une fiche overlay avec l'historique du point.

        Implémentation : CTkToplevel sans bordure (overrideredirect). C'est
        une *vraie* fenêtre OS, garantie au-dessus du canvas de la carte
        sans bataille de z-order. Essayé précédemment avec place() dans un
        CTkFrame : non-visible sous tkintermapview qui dessine par-dessus.
        """
        # Ferme l'éventuel popup précédent
        self._close_point_popup()

        popup = ctk.CTkToplevel(self)
        popup.overrideredirect(True)   # pas de barre de titre système
        popup.attributes("-topmost", True)  # reste au-dessus

        # Positionnement : collé en haut-gauche de la zone carte.
        # Hauteur suffisante pour header + liste + bouton bas toujours visible.
        try:
            mx = self.map.winfo_rootx()
            my = self.map.winfo_rooty()
        except Exception:
            mx, my = self.winfo_rootx(), self.winfo_rooty()
        # Hauteur ajustée au contenu en fin de construction (plus de grand
        # cadre vide ni de défilement pour deux nuits).
        popup.geometry(f"400x200+{mx + 14}+{my + 14}")

        # Cadre interne pour avoir l'apparence CTk (bordure, radius)
        frame = ctk.CTkFrame(
            popup, corner_radius=8,
            fg_color=("white", "gray18"),
            border_width=1,
            border_color=("gray70", "gray35"),
        )
        frame.pack(fill="both", expand=True, padx=0, pady=0)
        frame.grid_columnconfigure(0, weight=1)
        # La zone historique (row 6) s'étend ; le bouton (row 7) reste collé bas.
        frame.grid_rowconfigure(6, weight=1)
        self._point_popup = popup
        self._point_popup_frame = frame

        # --- Header (tous les enfants sont ajoutés dans `frame` pour qu'ils
        #     bénéficient du style CTk et du fill; popup = Toplevel nue)
        header = ctk.CTkFrame(frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 0))
        header.grid_columnconfigure(0, weight=1)

        # Nom du contrat : priorité au nom_contrat du registre local (le plus
        # parlant pour un BE, ex: "Contrat Isle d'Abeau ZAC"), fallback sur le
        # commentaire de la 1ère participation API, fallback sur le titre
        # Vigiechiro nettoyé ("Point Fixe" générique).
        contrat_label = self._resolve_contract_label(site, pt)

        title = f"📍 {pt['nom']}"
        if site.get("numero"):
            title += f"  ·  carré {site['numero']}"
        ctk.CTkLabel(
            header,
            text=title,
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            header, text="✕", width=28, height=24,
            fg_color="transparent",
            text_color=("gray40", "gray60"),
            hover_color=("gray90", "gray28"),
            command=self._close_point_popup,
        ).grid(row=0, column=1, sticky="e", padx=(6, 0))

        # Sous-titre : contrat + n° site
        # Sous-titre : contrat + n° site. La ligne des coordonnées est à part
        # pour supporter le clic-copier (hint au hover).
        info_row = ctk.CTkFrame(frame, fg_color="transparent")
        info_row.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
        info_row.grid_columnconfigure(0, weight=1)
        if contrat_label and contrat_label != "(site)":
            ctk.CTkLabel(
                info_row, text=contrat_label,
                font=ctk.CTkFont(size=11),
                text_color=("gray35", "gray65"),
                anchor="w", justify="left", wraplength=230,
            ).grid(row=0, column=0, sticky="w")

        # Coordonnées cliquables (copie dans le presse-papier)
        try:
            coords_text = f"📋 {float(pt['lat']):.5f}, {float(pt['lon']):.5f}"
            coords_raw = f"{float(pt['lat']):.5f}, {float(pt['lon']):.5f}"
        except Exception:
            coords_text = ""
            coords_raw = ""
        if coords_text:
            coords_lbl = ctk.CTkLabel(
                info_row, text=coords_text,
                font=ctk.CTkFont(family="Consolas", size=10),
                text_color=("gray50", "gray55"),
                anchor="e", cursor="hand2",
            )
            coords_lbl.grid(row=0, column=1, sticky="e", padx=(6, 0))

            def _copy_coords(_e=None, text=coords_raw, lbl=coords_lbl):
                try:
                    self.clipboard_clear()
                    self.clipboard_append(text)
                    self.update_idletasks()  # flush clipboard sans re-entrer l'event loop
                    lbl.configure(text=f"✓  copié : {text}")
                    lbl.after(1500, lambda: lbl.configure(
                        text=f"📋 {text}"))
                except Exception:
                    pass

            coords_lbl.bind("<Button-1>", _copy_coords)

        # --- Historique (sessions du registre + cache API)
        sessions = self._get_point_history(site, pt)

        sep = ctk.CTkFrame(frame, height=1, fg_color=("gray80", "gray30"))
        sep.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 4))

        # Total, dernière nuit et saison en cours : une seule ligne (repliée
        # si trop longue). Ex : « 🌙 3 nuits · dernière 2026-06-24 ·
        # Saison 2026 : Pass1 ✓ · Pass2 à faire ».
        summary = self._format_history_summary(sessions)
        season_info = self._format_current_season(sessions)
        if season_info and sessions:
            summary = f"{summary} · {season_info}"
        ctk.CTkLabel(
            frame, text=summary,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w", justify="left", wraplength=370,
        ).grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 4))

        if sessions:
            # Une ligne par nuit (~26 px). Défilement seulement au-delà de
            # 10 nuits : en dessous, tout est visible d'un coup.
            years = {str(s.get("date_debut") or "????")[:4] for s in sessions}
            approx_h = 26 * len(sessions) + 20 * len(years)
            # Place disponible sous l'en-tête (~190 px) : au-delà, la liste
            # défile au lieu d'être coupée (petit écran, bandeaux affichés).
            try:
                _scale = float(popup._get_window_scaling()) or 1.0
                room_list = int(self.map.winfo_height() / _scale) - 220
            except Exception:
                room_list = 400
            if len(sessions) > 10 or approx_h > max(120, room_list):
                body_container = ctk.CTkScrollableFrame(
                    frame, fg_color="transparent",
                    height=max(120, min(300, approx_h, room_list)))
            else:
                # height=1 : sans ça, CTkFrame garde 200 px de hauteur
                # minimale et laisse un vide sous la liste.
                body_container = ctk.CTkFrame(frame, fg_color="transparent",
                                              height=1)
            body_container.grid(row=6, column=0, sticky="nsew", padx=6, pady=(0, 2))
            body_container.grid_columnconfigure(0, weight=1)

            # Grouping par année : header "══ 2025 ══" entre chaque bloc
            current_year: str | None = None
            row_idx = 0
            for s in sessions:
                year = str(s.get("date_debut") or "????")[:4]
                if year != current_year:
                    current_year = year
                    self._build_year_header(body_container, row_idx, year)
                    row_idx += 1
                self._build_session_row(body_container, row_idx, s)
                row_idx += 1
        else:
            ctk.CTkLabel(
                frame,
                text="(aucune session enregistrée localement pour ce point)",
                font=ctk.CTkFont(size=11, slant="italic"),
                text_color=("gray50", "gray60"),
                anchor="w", wraplength=350,
            ).grid(row=6, column=0, sticky="nsew", padx=10, pady=(0, 4))

        # Footer fixe : toujours visible sous la zone scroll (ne plus couper)
        footer = ctk.CTkFrame(frame, fg_color="transparent")
        footer.grid(row=7, column=0, sticky="ew", padx=10, pady=(4, 10))
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            footer,
            text="★  Utiliser pour la prochaine préparation",
            height=30,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=("#2ea043", "#238636"),
            hover_color=("#258038", "#1b6828"),
            command=lambda s=site, p=pt: self._activate_point_for_prepare(s, p),
        ).grid(row=0, column=0, sticky="ew")

        # Rendu robuste sur Windows : withdraw + configure + deiconify évite
        # les fenêtres fantômes à (0,0) en mode overrideredirect.
        try:
            popup.update_idletasks()
            # Hauteur = contenu, plafonnée à la hauteur de la carte.
            try:
                # winfo_* rend des pixels réels ; geometry() de CTk les
                # multiplie par l'échelle Windows (125 %…) : on divise.
                try:
                    scale = float(popup._get_window_scaling()) or 1.0
                except Exception:
                    scale = 1.0
                need = int(frame.winfo_reqheight() / scale) + 2
                room = int(self.map.winfo_height() / scale) - 28
                height = max(160, min(need, room if room > 200 else need))
                popup.geometry(f"400x{height}+{mx + 14}+{my + 14}")
                popup.update_idletasks()
            except Exception:
                pass
            popup.deiconify()
            popup.lift()
            popup.focus_force()
        except Exception:
            pass

        # --- Fermeture par clic ailleurs sur la carte + Échap
        #
        # IMPORTANT : on retarde l'attachement des binds de 300 ms, car le
        # clic qui vient d'ouvrir le popup se propage ENCORE pendant qu'on
        # construit la fenêtre. S'il atterrit sur `<Button-1>` du canvas
        # maintenant, le handler de fermeture se déclenche juste après la
        # création → popup invisible parce que fermé immédiatement.
        def _attach_close_handlers():
            if self._point_popup is None:
                return
            try:
                self._point_popup_bind_id = self.map.canvas.bind(
                    "<Button-1>", self._on_map_click_outside_popup, add="+")
            except Exception:
                self._point_popup_bind_id = None
            try:
                self._point_popup_esc_id = self.winfo_toplevel().bind(
                    "<Escape>", lambda _e: self._close_point_popup(), add="+")
            except Exception:
                self._point_popup_esc_id = None

        self.after(300, _attach_close_handlers)

    def _activate_point_for_prepare(self, site: dict, pt: dict) -> None:
        """Mémorise le point cliqué comme active_point (suite → wizard meta)."""
        is_mine = bool(site.get("is_mine", True))
        site_id = site.get("id") or ""
        if site_id and not is_mine:
            _remember_external_site_id(site_id)
        try:
            la = float(pt["lat"]) if pt.get("lat") is not None else None
            lo = float(pt["lon"]) if pt.get("lon") is not None else None
        except (TypeError, ValueError):
            la = lo = None
        try:
            save_active_point(
                site_id=site_id,
                numero=site.get("numero"),
                point=pt.get("nom") or "",
                lat=la, lon=lo,
                is_mine=is_mine,
                source="reuse",
            )
        except Exception as e:
            messagebox.showerror(
                "Point actif",
                f"Impossible de mémoriser le point :\n{e}")
            return

        # Mode PICK depuis le wizard meta
        if la is not None and lo is not None and self._maybe_complete_pick_from_point(
                site_id=site_id, point_name=pt.get("nom") or "",
                lat=la, lon=lo, numero=site.get("numero"),
                is_mine=is_mine, provenance="reuse"):
            self._close_point_popup()
            return

        num = site.get("numero") or "?"
        name = pt.get("nom") or "?"
        self.status_lbl.configure(
            text=(f"✓ Point #{num} · '{name}' actif : "
                  f"dépose les WAV puis « Préparer »"),
            text_color=("#2ea043", "#3fb950"),
        )
        messagebox.showinfo(
            "Point actif",
            f"Point « {name} » du carré #{num} est maintenant le point "
            f"actif.\n\n"
            f"Prochaine étape :\n"
            f"  1. Dépose tes WAV dans un dossier de session\n"
            f"  2. Scanner → sélectionner la session\n"
            f"  3. « ▶ Préparer » : le carré et le point seront "
            f"préremplis dans l'assistant de métadonnées.",
        )
        self._close_point_popup()

    def _resolve_contract_label(self, site: dict, pt: dict) -> str:
        """Retourne le libellé humain du site pour le header de la fiche."""
        numero = site.get("numero") or ""
        point_name = (pt.get("nom") or "").upper()

        # 1. Registre local : le nom_contrat est le vrai nom "business" saisi
        # par le BE dans son Suivi ou dans le wizard (ex: "Contrat X - ZAC Y").
        if self._registry is not None and numero:
            try:
                conn = self._registry._get_conn()
                row = conn.execute(
                    "SELECT nom_contrat FROM sessions "
                    "WHERE n_site_tadarida=? AND UPPER(n_point_fixe)=? "
                    "AND nom_contrat IS NOT NULL AND nom_contrat<>'' "
                    "ORDER BY date_debut DESC LIMIT 1",
                    (numero, point_name),
                ).fetchone()
                if row and row["nom_contrat"]:
                    return row["nom_contrat"]
            except Exception:
                pass

        # 2. Commentaire d'une participation API (souvent renseigné)
        site_id = site.get("id") or ""
        for p in self._api_participations_by_site.get(site_id, []):
            c = (p.get("commentaire") or "").strip()
            if c and len(c) <= 80:  # on skip les commentaires trop longs
                return c

        # 3. Fallback : titre Vigiechiro nettoyé
        titre = site.get("titre") or ""
        try:
            import re
            cleaned = re.sub(r"\s*-\s*\d{5,6}\s*$", "", titre).strip()
            cleaned = re.sub(r"^\s*Vigiechiro\s*-\s*", "", cleaned).strip()
            if cleaned:
                return cleaned
        except Exception:
            pass
        return "(site)"

    def _get_point_history(self, site: dict, pt: dict) -> list[dict]:
        """Retourne l'historique d'un (site, point) en fusionnant :

        1. le registre SQLite local (sessions avec fichiers WAV traités)
        2. le cache API `_api_participations_by_site` (peuplé au chargement
           de la carte, inclut les participations que l'utilisateur n'a pas
           encore synchronisées explicitement dans le Registre)

        Les doublons sont fusionnés par `vigiechiro_participation_id`. La liste
        est triée par date décroissante.
        """
        numero = site.get("numero") or ""
        point_name = (pt.get("nom") or "").upper()

        # 1. Registre local (priorité : il a les infos enr, série, état local)
        local_sessions: list[dict] = []
        seen_pids: set[str] = set()
        if self._registry is not None and numero:
            try:
                conn = self._registry._get_conn()
                rows = conn.execute(
                    "SELECT date_debut, n_passage, n_enregistreur, n_serie, "
                    "api_etat, nom_contrat, canonical_name, n_site_tadarida, "
                    "vigiechiro_participation_id, source "
                    "FROM sessions "
                    "WHERE n_site_tadarida=? AND UPPER(n_point_fixe)=? "
                    "ORDER BY date_debut DESC",
                    (numero, point_name),
                ).fetchall()
                for r in rows:
                    d = dict(r)
                    local_sessions.append(d)
                    pid = d.get("vigiechiro_participation_id")
                    if pid:
                        seen_pids.add(pid)
            except Exception:
                pass

        # 2. Cache API pour ce site (via site_id : valeur 'id' dans notre dict)
        site_id = site.get("id") or ""
        api_extras: list[dict] = []
        for p in self._api_participations_by_site.get(site_id, []):
            pid = p.get("_id") or ""
            if pid in seen_pids:
                continue  # déjà dans le registre local
            api_point = (p.get("point") or "").upper()
            if api_point != point_name:
                continue
            # Normalise le format pour partager le même affichage
            traitement = p.get("traitement") or {}
            config = p.get("configuration") or {}
            api_extras.append({
                "date_debut": p.get("date_debut") or "",
                "date_fin": p.get("date_fin") or "",
                "n_passage": p.get("numero_passage")
                             or p.get("n_passage"),
                "n_enregistreur": None,  # inconnu côté API (libre)
                "n_serie": config.get("detecteur_enregistreur_serie"),
                "api_etat": traitement.get("etat"),
                "nom_contrat": None,
                "canonical_name": f"[API] {p.get('date_debut', '?')[:10]}",
                "n_site_tadarida": numero,
                "vigiechiro_participation_id": pid,
                "source": "server",
                # Champs supplémentaires que la fiche peut afficher
                "_api_detecteur": config.get("detecteur_enregistreur_type"),
                "_api_micro0": config.get("micro0_modele"),
                "_api_meteo": p.get("meteo") or {},
                "_api_commentaire": p.get("commentaire"),
            })

        # Fusion + tri décroissant par date_debut
        all_sessions = local_sessions + api_extras
        all_sessions.sort(key=lambda s: str(s.get("date_debut") or ""),
                           reverse=True)
        return all_sessions

    def _format_history_summary(self, sessions: list[dict]) -> str:
        """Une ligne : '3 nuits · dernière : 2025-07-12'."""
        n = len(sessions)
        if n == 0:
            return "Aucune nuit enregistrée"
        last = sessions[0].get("date_debut") or ""
        last_short = str(last)[:10] if last else "?"
        word = "nuit" if n == 1 else "nuits"
        return f"🌙 {n} {word} · dernière {last_short}"

    def _format_current_season(self, sessions: list[dict]) -> str:
        """Bilan de la saison en cours : Pass1 / Pass2 faits ou manquants.

        Protocole Vigie-Chiro Point Fixe = 2 passages par an (juin + juillet
        typiquement). On regarde uniquement l'année courante. Si rien cette
        année, on indique "Saison YYYY : aucune nuit". Sinon : pour chaque
        passage observé, ✓ ; pour les passages 1 et 2 manquants, "à faire".
        """
        from datetime import datetime
        year_now = datetime.now().year
        this_year = [s for s in sessions
                       if str(s.get("date_debut") or "")[:4] == str(year_now)]
        if not this_year:
            return f"Saison {year_now} : aucune nuit"

        # Passages faits cette année (set de n_passage ; on ignore les None)
        passes_done: set[int] = set()
        for s in this_year:
            p = s.get("n_passage")
            if p is not None:
                try:
                    passes_done.add(int(p))
                except (TypeError, ValueError):
                    pass

        parts = [f"Saison {year_now} :"]
        if not passes_done:
            # Nuits cette année mais passages inconnus (API qui ne renvoie
            # pas numero_passage par ex) → on affiche juste le nombre.
            n = len(this_year)
            parts.append(f"{n} nuit(s)")
            return "  ".join(parts)
        # Affichage Pass1/Pass2 (les plus courants). On affiche aussi les autres
        # passages observés (Pass3+ sont rares mais possibles).
        for p in (1, 2):
            if p in passes_done:
                parts.append(f"Pass{p} ✓")
            else:
                parts.append(f"Pass{p} à faire")
        extras = sorted(passes_done - {1, 2})
        for p in extras:
            parts.append(f"Pass{p} ✓")
        return f"{parts[0]} " + ", ".join(parts[1:])

    def _build_year_header(self, parent, row_idx: int, year: str):
        """Séparateur visuel entre les blocs d'années dans l'historique."""
        hdr = ctk.CTkLabel(
            parent,
            text=f"─── {year} ───",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=("gray45", "gray55"),
            anchor="w",
        )
        hdr.grid(row=row_idx, column=0, sticky="ew",
                   padx=6, pady=(4 if row_idx > 0 else 0, 0))

    def _build_session_row(self, parent, idx: int, s: dict):
        """Une ligne de l'historique (date + passage + enr + état).

        Interactions :
        - clic sur la ligne → ouvre la session dans le Registre (si callback
          défini via set_on_open_in_registry)
        - bouton ⌄ → déplie/replie les conditions météo de la nuit
        """
        card = ctk.CTkFrame(parent, fg_color=("gray96", "gray17"), corner_radius=4)
        card.grid(row=idx, column=0, sticky="ew", padx=4, pady=1)
        card.grid_columnconfigure(2, weight=1)

        # Couleur de pastille selon état
        etat = (s.get("api_etat") or "").upper()
        if etat in ("TERMINE", "FINI"):
            dot_color = ("#2ea043", "#3fb950")
            dot = "●"
        elif etat in ("EN_COURS", "PLANIFIE"):
            dot_color = ("#f2a93b", "#d29922")
            dot = "●"
        elif etat in ("ERROR", "ERREUR"):
            dot_color = ("#cf222e", "#f85149")
            dot = "●"
        else:
            dot_color = ("gray60", "gray45")
            dot = "○"

        ctk.CTkLabel(
            card, text=dot, width=20,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=dot_color,
        ).grid(row=0, column=0, padx=(6, 2), pady=1, sticky="w")

        # Ligne 1 : date · Pass<N> (toujours visible si connu, sinon juste date).
        date_s = str(s.get("date_debut") or "?")[:10]
        pass_n = s.get("n_passage")
        if pass_n is not None:
            try:
                pass_txt = f"Pass{int(pass_n)}"
            except (TypeError, ValueError):
                pass_txt = f"Pass{pass_n}"
            date_line = f"{date_s} · {pass_txt}"
        else:
            date_line = date_s
        title_lbl = ctk.CTkLabel(
            card, text=date_line,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w", cursor="hand2", height=20,
        )
        title_lbl.grid(row=0, column=1, sticky="w", pady=1)

        # Bouton chevron ⌄ si météo dépliable
        meteo = s.get("_api_meteo") or {}
        has_meteo = bool(meteo and any(
            meteo.get(k) is not None
            for k in ("vent", "couverture", "temperature_debut", "temperature_fin")))
        meteo_frame_holder = {"frame": None}

        def _toggle_meteo():
            if meteo_frame_holder["frame"] is None:
                mf = ctk.CTkFrame(card, fg_color="transparent")
                mf.grid(row=1, column=1, columnspan=3, sticky="ew",
                          padx=(0, 8), pady=(0, 3))
                ctk.CTkLabel(
                    mf, text=self._format_meteo_line(meteo),
                    font=ctk.CTkFont(size=10),
                    text_color=("gray35", "gray70"),
                    anchor="w", justify="left", wraplength=280,
                ).pack(anchor="w")
                meteo_frame_holder["frame"] = mf
            else:
                try:
                    meteo_frame_holder["frame"].destroy()
                except Exception:
                    pass
                meteo_frame_holder["frame"] = None

        if has_meteo:
            chev = ctk.CTkButton(
                card, text="⌄ météo", width=56, height=18,
                font=ctk.CTkFont(size=9),
                fg_color="transparent",
                text_color=("gray40", "gray60"),
                hover_color=("gray90", "gray28"),
                command=_toggle_meteo,
            )
            chev.grid(row=0, column=3, sticky="e", padx=(2, 4), pady=1)

        # Ligne 2 : matériel
        mat_info = self._format_materiel(
            s.get("n_enregistreur"), s.get("n_serie"))
        if not mat_info:
            bits: list[str] = []
            if s.get("_api_detecteur"):
                bits.append(str(s["_api_detecteur"]))
            if s.get("_api_micro0"):
                bits.append(f"+ {s['_api_micro0']}")
            if bits:
                mat_info = " ".join(bits)
        if s.get("source") == "server":
            if mat_info:
                mat_info += "  · serveur"
            else:
                mat_info = "portail seulement"
        if mat_info or etat:
            tail = []
            if mat_info:
                tail.append(mat_info)
            if etat and etat not in ("TERMINE", "FINI"):
                tail.append(f"({etat})")
            info_lbl = ctk.CTkLabel(
                card, text="  ·  ".join(tail),
                font=ctk.CTkFont(size=10),
                text_color=("gray40", "gray65"),
                anchor="w", justify="left", cursor="hand2", height=20,
                wraplength=220,
            )
            # Même ligne que la date : une nuit = une ligne.
            info_lbl.grid(row=0, column=2, sticky="w", padx=(8, 0), pady=1)
        else:
            info_lbl = None

        # Clic sur la ligne → ouvre la session dans le Registre (si callback)
        # La carte reçoit son clic — on bind sur les labels pour ne pas
        # interférer avec le bouton chevron.
        def _on_open(_e=None, sess=s):
            cb = getattr(self, "_on_open_in_registry_cb", None)
            if cb is None:
                return
            try:
                cb(sess)
            except Exception:
                pass

        for w in (card, title_lbl):
            try:
                w.bind("<Button-1>", _on_open)
            except Exception:
                pass
        if info_lbl is not None:
            try:
                info_lbl.bind("<Button-1>", _on_open)
            except Exception:
                pass

    def _format_meteo_line(self, meteo: dict) -> str:
        """Formate la météo d'une nuit pour affichage sous la ligne session."""
        if not meteo:
            return ""
        parts = []
        vent = meteo.get("vent")
        if vent:
            parts.append(f"💨 vent {str(vent).lower()}")
        couv = meteo.get("couverture")
        if couv:
            parts.append(f"☁ {couv}")
        t1 = meteo.get("temperature_debut")
        t2 = meteo.get("temperature_fin")
        if t1 is not None and t2 is not None:
            parts.append(f"🌡 {t1}° → {t2}°")
        elif t1 is not None:
            parts.append(f"🌡 {t1}°")
        return "  ·  ".join(parts) if parts else "(pas de météo renseignée)"

    def set_on_open_in_registry(self, callback) -> None:
        """Injecte un callback invoqué au clic sur une ligne de session.

        callback reçoit le dict session complet (avec canonical_name,
        nom_contrat, date_debut, etc.). Appelé typiquement par gui_app.py
        pour basculer sur l'onglet Registre et filtrer dessus.
        """
        self._on_open_in_registry_cb = callback

    def _format_materiel(self, n_enr, n_serie) -> str:
        """Retourne une string compacte ex: '#7 SM4BAT (S4U04784) + SMX-U1'."""
        if n_enr is None and not n_serie:
            return ""
        try:
            from materiels import find_by_id, find_by_serial, load_materiels
            mats = load_materiels()
            m = None
            if n_enr is not None:
                try:
                    m = find_by_id(mats, int(n_enr))
                except (TypeError, ValueError):
                    m = None
            if m is None and n_serie:
                m = find_by_serial(mats, str(n_serie))
        except Exception:
            m = None

        parts: list[str] = []
        if n_enr is not None:
            parts.append(f"#{n_enr}")
        if m and m.modele:
            parts.append(m.modele)
        elif n_serie:
            parts.append(str(n_serie))
        if m and m.micro_modele:
            parts.append(f"+ {m.micro_modele}")
        return " ".join(parts)

    def _on_map_click_outside_popup(self, _event):
        """Ferme le popup au clic carte — mais ignore les clics sur le popup lui-même."""
        if self._point_popup is None:
            return
        # Si le clic est dans les bounds du popup, on ne ferme pas
        try:
            x = _event.x_root
            y = _event.y_root
            px = self._point_popup.winfo_rootx()
            py = self._point_popup.winfo_rooty()
            pw = self._point_popup.winfo_width()
            ph = self._point_popup.winfo_height()
            if px <= x <= px + pw and py <= y <= py + ph:
                return
        except Exception:
            pass
        self._close_point_popup()

    def _close_point_popup(self):
        """Ferme la fiche récap (si ouverte) et retire les binds."""
        if self._point_popup is not None:
            try:
                self._point_popup.destroy()
            except Exception:
                pass
            self._point_popup = None
        # Détache le bind canvas
        if self._point_popup_bind_id:
            try:
                self.map.canvas.unbind("<Button-1>", self._point_popup_bind_id)
            except Exception:
                pass
            self._point_popup_bind_id = None
        if hasattr(self, "_point_popup_esc_id") and self._point_popup_esc_id:
            try:
                self.winfo_toplevel().unbind(
                    "<Escape>", self._point_popup_esc_id)
            except Exception:
                pass
            self._point_popup_esc_id = None

    def _on_reload_sites(self):
        """Recharge tous les sites et sort du mode FOCUS (vue d'ensemble)."""
        self.clear_focus()
        self.load_sites_async(force=True)

    # -- Recherche d'adresse / commune avec autocomplétion -----------------

    def _on_search_type(self, *_):
        """Debounce puis lance l'autocomplétion."""
        if self._autocomplete_after is not None:
            try:
                self.after_cancel(self._autocomplete_after)
            except Exception:
                pass
        self._autocomplete_after = self.after(250, self._fetch_suggestions)

    def _fetch_suggestions(self):
        query = self.search_var.get().strip()
        self._autocomplete_after = None
        if len(query) < 3 or query == self._last_query:
            return
        self._last_query = query

        def _worker(q):
            try:
                # Pendant la frappe : jamais Nominatim (voir commune_search).
                data = commune_search(q, limit=7, fallback=False)
            except Exception:
                data = []
            # Retour UI sur le thread principal
            try:
                self.after(0, lambda: self._show_suggestions(q, data))
            except (RuntimeError, Exception):
                pass  # fenêtre fermée pendant la requête

        threading.Thread(target=_worker, args=(query,), daemon=True).start()

    def _show_suggestions(self, query: str, results: list[dict]):
        # Si l'utilisateur a déjà continué à taper, on ignore
        if query != self.search_var.get().strip():
            return
        self._close_suggestions()
        if not results:
            return

        # Position du dropdown juste sous la search_entry
        self.update_idletasks()
        try:
            x = self.search_entry.winfo_x()
            y = self.search_entry.winfo_y() + self.search_entry.winfo_height()
            w = self.search_entry.winfo_width()
        except Exception:
            return

        box = ctk.CTkFrame(
            self, fg_color=("white", "gray18"),
            border_width=1, border_color=("gray70", "gray35"),
            corner_radius=6,
            width=max(w, 480), height=240,
        )
        box.place(x=x, y=y + 2)
        box.pack_propagate(False)
        box.grid_propagate(False)
        box.grid_columnconfigure(0, weight=1)

        for i, res in enumerate(results[:7]):
            name = res.get("display_name", "?")
            try:
                lat = float(res.get("lat")); lon = float(res.get("lon"))
            except (TypeError, ValueError):
                continue
            # Format compact : commune en premier, puis département / pays
            parts = [p.strip() for p in name.split(",")]
            if res.get("short"):
                short = res["short"]
            elif len(parts) >= 3:
                short = f"{parts[0]}  ·  {parts[-3] if len(parts) >= 3 else ''}  ·  {parts[-1].strip()}"
            else:
                short = name
            btn = ctk.CTkButton(
                box, text=short, anchor="w", height=30,
                fg_color="transparent",
                text_color=("gray15", "gray90"),
                hover_color=("gray90", "gray28"),
                command=lambda la=lat, lo=lon, n=name: self._select_suggestion(la, lo, n),
            )
            btn.grid(row=i, column=0, sticky="ew", padx=2, pady=1)

        self.suggestions_box = box

    def _close_suggestions(self):
        if self.suggestions_box is not None:
            try:
                self.suggestions_box.destroy()
            except Exception:
                pass
            self.suggestions_box = None

    def _select_suggestion(self, lat: float, lon: float, name: str):
        self._close_suggestions()
        # Normaliser le champ de recherche avec le 1er fragment du display_name
        short = name.split(",")[0].strip()
        self.search_var.set(short)
        # Bouger la carte avec zoom approprié
        self.map.set_position(lat, lon)
        self.map.set_zoom(13)
        self.status_lbl.configure(
            text=f"📍 {short}",
            text_color=("gray40", "gray60"),
        )
        if getattr(self, "_pick_mode", False):
            self._apply_pick_radius_filter(lat, lon)

    def _apply_pick_radius_filter(self, lat: float, lon: float) -> None:
        """En mode pick : points dans 5 km (D10), y compris un carré d'autrui.

        Un carré où j'ai une participation reste sélectionnable. Les miens
        sont verts, les autres violets. Le rayon ne sert pas à masquer les
        points du carré en cours de création (autre chemin).
        """
        from point_selection import PICK_RADIUS_KM, filter_points_within_radius
        self._pick_center = (lat, lon)
        flat = []
        for s in self._sites_cache or []:
            for pt in s.get("points") or []:
                if pt.get("lat") is None or pt.get("lon") is None:
                    continue
                flat.append({
                    "site": s, "pt": pt,
                    "lat": pt["lat"], "lon": pt["lon"],
                })
        near = filter_points_within_radius(
            flat, center_lat=lat, center_lon=lon, radius_km=PICK_RADIUS_KM)
        # Re-render : clear markers puis marqueurs filtrés seulement
        self._clear_markers()
        for item in near:
            s, pt = item["site"], item["pt"]
            if s.get("is_mine", True):
                circle_c, outside_c, text_c = "#2ea043", "#1b6828", "#1b6828"
            else:
                circle_c, outside_c, text_c = "#8957e5", "#5a2ca0", "#5a2ca0"
            try:
                mk = self.map.set_marker(
                    float(pt["lat"]), float(pt["lon"]),
                    text=str(pt.get("nom") or ""),
                    marker_color_circle=circle_c,
                    marker_color_outside=outside_c,
                    text_color=text_c,
                    command=lambda _c=None, site=s, point=pt: self._show_point_popup(site, point),
                )
                # store for cleanup
                if not hasattr(self, "_markers"):
                    self._markers = []
                self._markers.append(mk)
            except Exception:
                pass
        self.status_lbl.configure(
            text=(f"📍 {len(near)} point(s) à moins de {PICK_RADIUS_KM:.0f} km : "
                  f"clic marqueur ou ➕ Ajouter un point"),
            text_color=("#1f6feb", "#58a6ff"),
        )

    def _on_search(self):
        """Recherche explicite (Entrée ou clic bouton). Prend le 1er résultat."""
        query = self.search_var.get().strip()
        if not query:
            return
        self._close_suggestions()
        self.status_lbl.configure(
            text=f"🔍 recherche : {query}…",
            text_color=("gray40", "gray60"),
        )

        def _worker():
            try:
                data = commune_search(query, limit=1)
            except Exception as e:
                msg = f"✗ recherche impossible : {e}"
                logging.getLogger("chirotool.map").warning(msg)
                self.after(0, lambda m=msg: self.status_lbl.configure(
                    text=m, text_color=("#cf222e", "#f85149")))
                return
            if not data:
                self.after(0, lambda: self.status_lbl.configure(
                    text=f"✗ '{query}' introuvable",
                    text_color=("#cf222e", "#f85149")))
                return
            res = data[0]
            try:
                lat = float(res["lat"]); lon = float(res["lon"])
            except (KeyError, ValueError):
                return
            name = res.get("display_name", query)

            def _apply():
                self.map.set_position(lat, lon)
                self.map.set_zoom(13)
                short = name.split(",")[0].strip()
                self.status_lbl.configure(
                    text=f"📍 {short}",
                    text_color=("gray40", "gray60"),
                )
                if getattr(self, "_pick_mode", False):
                    self._apply_pick_radius_filter(lat, lon)
            try:
                self.after(0, _apply)
            except (RuntimeError, Exception):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    # -- Navigation rapide --------------------------------------------------

    def _view_france(self):
        """Recentre la carte sur la France métropolitaine."""
        self.clear_focus()
        try:
            self.map.set_position(46.8, 2.4)
            self.map.set_zoom(6)
        except Exception:
            pass
        if self._sites_cache:
            try:
                self._render_markers()
            except Exception:
                pass

    def _view_all_sites(self):
        """Cadre la carte pour montrer tous les sites de l'utilisateur."""
        self.clear_focus()
        if not self._sites_cache:
            # Pas de sites : fallback sur la France
            self._view_france()
            return
        lats: list[float] = []
        lons: list[float] = []
        for s in self._sites_cache:
            for p in s.get("points") or []:
                lat = p.get("lat")
                lon = p.get("lon")
                if lat is not None and lon is not None:
                    lats.append(float(lat))
                    lons.append(float(lon))
        if not lats:
            self._view_france()
            return
        avg_lat = sum(lats) / len(lats)
        avg_lon = sum(lons) / len(lons)
        # Calcule le zoom en fonction de la dispersion
        span = max(max(lats) - min(lats), max(lons) - min(lons))
        if len(lats) == 1 or span < 0.01:
            zoom = 14
        elif span < 0.1:
            zoom = 12
        elif span < 1:
            zoom = 9
        elif span < 5:
            zoom = 7
        else:
            zoom = 6
        try:
            self.map.set_position(avg_lat, avg_lon)
            self.map.set_zoom(zoom)
        except Exception:
            pass
        try:
            self._render_markers()
        except Exception:
            pass

    # -- Mode "ajouter un point" -------------------------------------------

    def _toggle_add_point_mode(self):
        """Active/désactive le mode clic = nouveau point."""
        if self._add_point_mode:
            self._exit_add_point_mode()
            return
        # Activer
        token = load_token()
        if not token:
            from tkinter import messagebox
            if messagebox.askyesno(
                "Token API requis",
                "L'ajout de point nécessite un token Vigie-Chiro.\n"
                "Ouvrir les préférences pour en ajouter un ?"):
                self.winfo_toplevel().event_generate("<<OpenPreferences>>")
            return
        # NB : on n'exige plus d'avoir déjà des sites à soi — le clic résout le
        # carré via l'API (qu'il existe chez un autre observateur ou pas encore).

        self._add_point_mode = True
        self.add_point_btn.configure(
            text="✖ Annuler ajout",
            fg_color=("#cf222e", "#b42318"),
            hover_color=("#b42318", "#961f17"),
        )
        self.status_lbl.configure(
            text="→ Clique sur la carte à l'emplacement du point  (Échap pour annuler)",
            text_color=("#cf222e", "#f85149"),
        )
        # Curseur crosshair sur le canvas : feedback visuel immédiat qu'on est
        # en mode capture.
        try:
            self.map.canvas.configure(cursor="crosshair")
        except Exception:
            pass
        # Bind ESC pour sortir rapidement du mode
        self._add_esc_bind = self.winfo_toplevel().bind(
            "<Escape>", lambda _e: self._exit_add_point_mode(), add="+")
        # Installer le handler de clic
        self.map.add_left_click_map_command(self._on_map_click_add_point)

    def _exit_add_point_mode(self):
        if not self._add_point_mode:
            return  # déjà sorti (évite re-entrance via ESC)
        self._add_point_mode = False
        self.add_point_btn.configure(
            text="➕ Ajouter un point",
            fg_color=("#3b8ed0", "#1f6aa5"),
            hover_color=("#36719f", "#144870"),
        )
        self.status_lbl.configure(
            text=f"{len(self._sites_cache)} site(s) chargé(s)",
            text_color=("gray40", "gray60"),
        )
        # Retirer le curseur crosshair
        try:
            self.map.canvas.configure(cursor="")
        except Exception:
            pass
        # Retirer le bind ESC
        try:
            if hasattr(self, "_add_esc_bind") and self._add_esc_bind:
                self.winfo_toplevel().unbind("<Escape>", self._add_esc_bind)
                self._add_esc_bind = None
        except Exception:
            pass
        # Retirer le marker temporaire éventuel
        if self._add_point_marker:
            try:
                self._add_point_marker.delete()
            except Exception:
                pass
            self._add_point_marker = None
        # Retirer l'aperçu des points du carré
        self._clear_carre_points()
        # Retire le handler en forçant un set (tkintermapview n'expose pas de
        # remove, mais un nouveau add écrase les précédents)
        try:
            self.map.add_left_click_map_command(lambda _c: None)
        except Exception:
            pass

    def _on_map_click_add_point(self, coords):
        """Callback de clic en mode ajout. ``coords`` = (lat, lon)."""
        # Une résolution est déjà en cours (anti double-clic) : ne rien
        # bouger, sinon le marqueur part en B alors que le formulaire
        # s'ouvre avec les coordonnées du premier clic.
        if getattr(self, "_carre_resolving", False):
            return
        try:
            lat, lon = float(coords[0]), float(coords[1])
        except Exception:
            return
        # Nouveau clic : on retire l'aperçu de points du carré précédent
        self._clear_carre_points()
        # Marker temporaire (point rouge pour distinguer)
        if self._add_point_marker:
            try:
                self._add_point_marker.delete()
            except Exception:
                pass
        self._add_point_marker = self.map.set_marker(
            lat, lon,
            text="Nouveau point",
            marker_color_circle="#cf222e",
            marker_color_outside="#961f17",
            text_color="#961f17",
        )
        # Résolution asynchrone du carré (cellule grille STOC) AVANT d'ouvrir le
        # wizard : trouve le carré quel qu'en soit le propriétaire, ou détecte
        # qu'il faut le créer.
        self._carre_resolving = True
        self.status_lbl.configure(
            text="⏳ Résolution du carré (grille STOC)…",
            text_color=("gray40", "gray70"),
        )

        def _worker():
            res, err = None, None
            try:
                from vigiechiro_api import VigieChiroClient
                client = VigieChiroClient(load_token())
                res = client.resolve_carre(lat, lon)
            except Exception as e:
                err = str(e)
            finally:
                self._carre_resolving = False
            self.after(0, lambda: self._on_carre_resolved(lat, lon, res, err))

        threading.Thread(target=_worker, daemon=True).start()

    # -- Résolution / création de carré (nouveau flux v0.2) -----------------

    def _build_target_site(self, raw_site: dict, points: list, numero,
                           *, is_mine: bool = True) -> dict:
        """Construit le dict 'site' attendu par AddPointWizard."""
        return {
            "id": raw_site.get("_id") or "",
            "numero": str(numero).zfill(6) if numero else None,
            "titre": raw_site.get("titre", ""),
            "is_mine": bool(is_mine),
            "points": [
                {"nom": p["nom"], "lat": p["lat"], "lon": p["lon"]}
                for p in (points or []) if p.get("lat") is not None
            ],
        }

    def _draw_carre_points(self, points: list, is_mine):
        """Dessine sur la carte les points existants du carré résolu (aperçu).

        Permet de VOIR un éventuel point proche à réutiliser, y compris ceux des
        autres observateurs (non chargés par défaut car la carte n'affiche que
        tes propres sites). Couleur verte si à toi, orange sinon.
        """
        self._clear_carre_points()
        if is_mine:
            circle, outside, txt = "#2ea043", "#1b6828", "#1b6828"
        else:
            circle, outside, txt = "#e8a23a", "#7a5a24", "#7a5a24"
        for p in points or []:
            if p.get("lat") is None or p.get("lon") is None:
                continue
            try:
                m = self.map.set_marker(
                    float(p["lat"]), float(p["lon"]),
                    text=p.get("nom") or "?",
                    marker_color_circle=circle,
                    marker_color_outside=outside,
                    text_color=txt,
                )
                self._carre_preview_markers.append(m)
            except Exception:
                pass

    def _clear_carre_points(self):
        for m in self._carre_preview_markers:
            try:
                m.delete()
            except Exception:
                pass
        self._carre_preview_markers = []

    def _open_add_wizard(self, lat: float, lon: float, target: dict):
        from gui_site_wizard import AddPointWizard
        wiz = AddPointWizard(
            self.winfo_toplevel(),
            lat=lat, lon=lon,
            sites=self._sites_cache,
            on_confirm=self._on_add_point_confirmed,
            target_site=target,
        )
        self.wait_window(wiz)
        self._exit_add_point_mode()

    def _on_carre_resolved(self, lat, lon, res, err):
        from tkinter import messagebox
        if err or res is None:
            messagebox.showerror(
                "Résolution impossible",
                f"Impossible de déterminer le carré à cet endroit :\n{err}")
            self._exit_add_point_mode()
            return
        grille = res.get("grille")
        if not grille:
            messagebox.showwarning(
                "Hors grille STOC",
                "Aucune cellule de la grille nationale STOC (2×2 km) à cet "
                "endroit. Le protocole Point Fixe ne s'applique qu'au "
                "territoire couvert par cette grille.")
            self._exit_add_point_mode()
            return
        numero = grille.get("numero")

        if res.get("exists"):
            target = self._build_target_site(
                res["site"], res["points"], numero,
                is_mine=bool(res.get("is_mine")),
            )
            # Aperçu visuel : dessine les points du carré (dont ceux des autres)
            self._draw_carre_points(res["points"], res.get("is_mine"))
            if not res.get("is_mine"):
                owner = res.get("owner") or "un autre observateur"
                messagebox.showinfo(
                    "Carré déjà existant",
                    f"Le carré n°{numero} existe déjà "
                    f"(propriétaire : {owner}).\n\n"
                    "Tu peux y ajouter ton propre point d'écoute, ou réutiliser "
                    "un point existant s'il est au même endroit.\n\n"
                    "→ Tu restes propriétaire de ta nuit d'enregistrement ; "
                    "la paternité du carré n'est pas modifiée.")
            self._open_add_wizard(lat, lon, target)
            return

        # Carré inexistant → proposer la création
        if not messagebox.askyesno(
                "Créer le carré ?",
                f"Le carré n°{numero} n'existe pas encore sur Vigie-Chiro.\n\n"
                "Le créer maintenant ? (tu en deviendras le propriétaire, et "
                "tu pourras y placer tes points)\n\n"
                "⚠️ Action définitive : un carré ne peut pas être supprimé par "
                "un observateur (seul un administrateur le peut)."):
            self._exit_add_point_mode()
            return
        self._create_carre_then_wizard(lat, lon, grille.get("_id"), numero)

    def _create_carre_then_wizard(self, lat, lon, grille_id, numero):
        self.status_lbl.configure(
            text=f"⏳ Création du carré n°{numero}…",
            text_color=("gray40", "gray70"))

        def _worker():
            new_site, err = None, None
            try:
                from vigiechiro_api import VigieChiroClient
                new_site = VigieChiroClient(load_token()).create_pointfixe_site(grille_id)
            except Exception as e:
                err = str(e)
            self.after(0, lambda: self._on_carre_created(lat, lon, new_site, numero, err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_carre_created(self, lat, lon, new_site, numero, err):
        from tkinter import messagebox
        if err or not new_site:
            messagebox.showerror(
                "Échec création du carré",
                f"Le carré n°{numero} n'a pas pu être créé :\n{err}")
            self._exit_add_point_mode()
            return
        self.status_lbl.configure(
            text=f"✓ Carré n°{numero} créé",
            text_color=("#2ea043", "#3fb950"))
        target = self._build_target_site(new_site, [], numero)
        self._open_add_wizard(lat, lon, target)

    def _on_add_point_confirmed(self, *, site_id: str, point_name: str,
                                  lat: float, lon: float,
                                  reused: bool = False,
                                  numero: str | None = None,
                                  is_mine: bool | None = None):
        """Callback quand le wizard a validé (création API) ou réutilisé un point.

        - Persiste toujours ``active_point`` (continuité → wizard meta).
        - Mémorise les sites externes aussi en cas de *reuse* (bug P0 fix).
        - Cas création : recharge les sites (le nouveau point apparaît).
        - Cas réutilisation : ouvre la fiche récap du point.
        """
        site_info = next(
            (s for s in self._sites_cache if s.get("id") == site_id), None)

        if numero is None and site_info:
            numero = site_info.get("numero")
        if is_mine is None and site_info is not None:
            is_mine = bool(site_info.get("is_mine", True))
        if is_mine is None:
            # Fallback : présent dans le cache « miens » ?
            own_ids = {
                s.get("id") for s in self._sites_cache
                if s.get("is_mine", True)
            }
            is_mine = bool(site_id and site_id in own_ids)

        # Sites d'autres observateurs : re-fetch carte + wizard (create ET reuse)
        if site_id and not is_mine:
            _remember_external_site_id(site_id)

        try:
            save_active_point(
                site_id=site_id or "",
                numero=numero,
                point=point_name,
                lat=lat, lon=lon,
                is_mine=bool(is_mine),
                source="reuse" if reused else "create",
            )
        except Exception:
            pass

        # Mode PICK (wizard meta) : retourne le PointSelection et stoppe ici
        if self._maybe_complete_pick_from_point(
                site_id=site_id, point_name=point_name,
                lat=lat, lon=lon, numero=numero,
                is_mine=bool(is_mine),
                provenance="reuse" if reused else "create"):
            return

        num_disp = ""
        if numero:
            digits = "".join(c for c in str(numero) if c.isdigit())
            num_disp = digits.zfill(6) if digits else str(numero)
        where = f"#{num_disp} · " if num_disp else ""
        suite = (
            f"✓ Point {where}'{point_name}' actif : "
            f"dépose les WAV puis « Préparer »"
        )

        if not reused:
            # Le point apparaît tout de suite. Le portail est relu ensuite
            # en arrière-plan, sans recentrer la carte.
            add_point_to_sites(
                self._sites_cache, site_id=site_id, numero=numero,
                point_name=point_name, lat=lat, lon=lon,
                is_mine=bool(is_mine))
            self._site_states_cache.clear()
            self._render_markers()
            self.load_sites_async(force=True)
            self.status_lbl.configure(
                text=suite,
                text_color=("#2ea043", "#3fb950"),
            )
            return

        # Réutilisation : fiche récap comme un clic marker
        target_site = None
        target_pt = None
        for site in self._sites_cache:
            if site.get("id") == site_id:
                for p in site.get("points") or []:
                    if (p.get("nom") or "").upper() == (point_name or "").upper():
                        target_site = site
                        target_pt = p
                        break
                if target_site:
                    break
        # Hors cache (ex. point d'un autre obs. résolu à l'instant) : fiche mini
        if target_site is None:
            target_site = {
                "id": site_id,
                "numero": num_disp or numero,
                "is_mine": bool(is_mine),
                "points": [],
            }
            target_pt = {
                "nom": point_name,
                "lat": lat, "lon": lon,
            }
        if target_site and target_pt:
            try:
                self.map.set_position(float(target_pt["lat"]),
                                       float(target_pt["lon"]))
                self.map.set_zoom(15)
            except Exception:
                pass
            self.after(150, lambda: self._show_point_popup(target_site, target_pt))
        self.status_lbl.configure(
            text=suite,
            text_color=("#2ea043", "#3fb950"),
        )

    # -- Focus programmable (appelé depuis la sidebar) ---------------------

    def clear_focus(self) -> None:
        """Annule le mode FOCUS (ex. clic France / tous les sites)."""
        self._focus_state = None
        self._focus_session_ref = None
        self._focus_campaign_paths = []
        self._current_focus = None
        for m in getattr(self, "_focus_markers", []) or []:
            try:
                m.delete()
            except Exception:
                pass
        self._focus_markers = []

    def focus_on_session(self, session, *, force: bool = True,
                         campaign_session_paths: list | None = None,
                         allow_fetch: bool = True):
        """Centre la carte sur une session (SPEC §2 — mode FOCUS).

        Priorité coords : manifest (D8) → active_point → cache API → campagne.
        Mémorise l'état pour survivre à ``load_sites_async`` (qui sinon
        recentrait sur toute la métropole et effaçait le highlight).
        """
        self._focus_session_ref = session
        self._focus_campaign_paths = list(campaign_session_paths or [])
        ok = self._resolve_focus_from_session(session, self._focus_campaign_paths)
        if not ok:
            # Ne pas laisser le ★ de la nuit précédente pendant la recherche.
            self._focus_state = None
            self._current_focus = None
            try:
                self._clear_focus_marker_overlays()
            except Exception:
                pass
            # Le carré de la nuit n'est pas sur la carte (carré d'un autre
            # observateur, ou pas encore chargé) : une requête au portail,
            # pour cette nuit seulement.
            if allow_fetch and self._fetch_focus_site_async(session):
                self.status_lbl.configure(
                    text="📍 recherche du point de cette nuit sur le portail…",
                    text_color=("gray40", "gray60"))
                return
            self.status_lbl.configure(
                text="📍 Coordonnées inconnues : chargement des sites, "
                     "ou choisissez le point une fois sur la carte",
                text_color=("#bf8700", "#d29922"),
            )
            return
        self._show_focus(force=force)

    def _show_focus(self, *, force: bool = True, tries: int = 0) -> None:
        """Centre la carte sur ``_focus_state``.

        Juste après le passage à l'onglet Carte, le widget n'a pas encore sa
        taille : centrer à ce moment place la vue au mauvais endroit. On
        attend qu'il soit affiché (2 s au plus).
        """
        if not self._focus_state:
            return
        try:
            width = int(self.map.winfo_width())
        except Exception:
            width = 2
        if width <= 1 and tries < 40:
            self.after(50, lambda: self._show_focus(force=force,
                                                    tries=tries + 1))
            return
        lat = float(self._focus_state["lat"])
        lon = float(self._focus_state["lon"])
        if not force and self._current_focus == (lat, lon):
            return

        self._current_focus = (lat, lon)
        try:
            self.map.set_position(lat, lon)
            self.map.set_zoom(int(self._focus_state.get("zoom") or 15))
        except Exception:
            pass

        # Re-dessine si des marqueurs existent déjà (sites déjà en cache)
        if self._sites_cache:
            self._render_markers()
        else:
            self._draw_focus_markers(
                lat, lon,
                self._focus_state.get("label") or "★",
                self._focus_state.get("campaign") or [],
            )

        label = self._focus_state.get("label") or "point"
        self.status_lbl.configure(
            text=f"📍 {label}  ({lat:.4f}, {lon:.4f})",
            text_color=("#e11d48", "#fb7185"),
        )

    def _fetch_focus_site_async(self, session) -> bool:
        """Lit sur le portail le carré de la nuit, puis centre dessus.

        Une ou deux requêtes, au clic, pour une seule nuit (jamais pour tout
        l'historique). Le carré est ajouté aux points de la carte et retenu
        pour les chargements suivants. Point absent du portail : centre du
        carré. Retourne False si rien ne permet de chercher.
        """
        from pathlib import Path as _P
        from manifest import Manifest
        path = _P(getattr(session, "path", None) or session)
        m = Manifest.load(path)
        meta = (m.meta if m else None) or {}
        site_id = str(meta.get("vigiechiro_site_id") or "").strip()
        numero = str(meta.get("n_site_tadarida") or "").strip()
        point = str(meta.get("n_point_fixe") or "").strip().upper()
        token = load_token()
        if not token or not (site_id or numero):
            return False

        def _worker():
            raw = None
            err = None
            try:
                from vigiechiro_api import VigieChiroClient
                client = VigieChiroClient(token)
                if site_id:
                    try:
                        raw = client.get_site_raw(site_id)
                    except Exception:
                        raw = None
                if raw is None and numero:
                    found = client.find_site_by_numero(numero)
                    raw = getattr(found, "raw", None) if found else None
            except Exception as e:
                err = str(e)
            try:
                self.after(0, lambda: self._on_focus_site_fetched(
                    session, raw, numero, point, err))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _on_focus_site_fetched(self, session, raw, numero, point,
                               err) -> None:
        if self._focus_session_ref is not session:
            return   # une autre nuit a été demandée entre-temps
        entry = site_entry_from_raw(raw)
        if entry is None:
            self.status_lbl.configure(
                text=(f"📍 carré {numero} introuvable sur le portail"
                      + (f" ({err})" if err else "")),
                text_color=("#bf8700", "#d29922"))
            return
        sites = list(self._sites_cache or [])
        known = {s.get("id"): s for s in sites}
        if entry["id"] in known:
            known[entry["id"]]["points"] = entry["points"]
        else:
            sites.append(entry)
            # Retenu comme carré d'un autre observateur seulement si mes
            # carrés sont connus (sinon, au premier lancement, mon propre
            # carré serait noté étranger).
            mine_known = any(s.get("is_mine") for s in self._sites_cache or [])
            self._sites_cache = sites
            if mine_known:
                try:
                    _remember_external_site_id(entry["id"])
                except Exception:
                    pass
        if self._resolve_focus_from_session(session,
                                            self._focus_campaign_paths):
            self._show_focus(force=True)
            return
        # Identifiant de carré périmé dans le manifest (carré retrouvé par
        # son numéro) : le point est cherché directement dans la réponse.
        for pt in entry.get("points") or []:
            if str(pt.get("nom") or "").upper() == point:
                from pathlib import Path as _P
                self._focus_state = {
                    "lat": float(pt["lat"]), "lon": float(pt["lon"]),
                    "label": f"{point} · carré {numero}",
                    "campaign": [], "numero": numero, "point": point,
                    "session_name": _P(getattr(session, "path", None)
                                       or session).name,
                    "n_nights": 1,
                }
                self._show_focus(force=True)
                return
        centre = square_centre_from_raw(raw)
        if centre is None:
            self.status_lbl.configure(
                text=f"📍 point {point} absent du carré {numero} sur le portail",
                text_color=("#bf8700", "#d29922"))
            return
        from pathlib import Path as _P
        self._focus_state = {
            "lat": centre[0], "lon": centre[1],
            "label": f"carré {numero}, point {point} absent du portail",
            "campaign": [], "numero": numero, "point": point,
            "session_name": _P(getattr(session, "path", None)
                               or session).name,
            "n_nights": 1,
            "zoom": 13,
        }
        self._show_focus(force=True)

    def _resolve_focus_from_session(self, session, campaign_paths) -> bool:
        """Calcule ``_focus_state`` depuis manifest / active / cache / campagne.

        Retourne True si des coords sont disponibles.
        """
        from pathlib import Path
        from manifest import Manifest
        from point_selection import (
            resolve_focus_coords,
            campaign_points_from_sessions,
        )

        path = getattr(session, "path", None) or session
        path = Path(path)
        m = Manifest.load(path)
        meta = m.meta if m else None
        try:
            ap = load_active_point()
        except Exception:
            ap = None

        campaign: list[dict] = []
        if campaign_paths:
            try:
                campaign = campaign_points_from_sessions(campaign_paths)
            except Exception:
                campaign = []

        resolved = resolve_focus_coords(
            manifest_meta=meta,
            active=ap,
            sites_cache=self._sites_cache or [],
            campaign_points=campaign,
        )
        if not resolved:
            return False

        lat, lon, label = resolved
        numero = (meta or {}).get("n_site_tadarida") if meta else None
        point = (meta or {}).get("n_point_fixe") if meta else None
        # Nb de nuits du contrat sur ce même point (pour libellé « · N nuits »)
        n_nights = 1
        try:
            n_nights = sum(
                1 for p in campaign
                if abs(float(p.get("lat", 0)) - float(lat)) < 1e-4
                and abs(float(p.get("lon", 0)) - float(lon)) < 1e-4
            ) or 1
            # campaign_points déduplique déjà par point : compter via sessions
            if campaign_paths and n_nights <= 1:
                n_nights = self._count_nights_at_point(
                    campaign_paths, numero, point)
        except Exception:
            n_nights = 1
        self._focus_state = {
            "lat": float(lat),
            "lon": float(lon),
            "label": label,
            "campaign": campaign,
            "numero": numero,
            "point": point,
            "session_name": path.name,
            "n_nights": max(1, int(n_nights)),
        }
        return True

    def _count_nights_at_point(self, campaign_paths, numero, point) -> int:
        """Compte les sessions (nuits) du dossier sur le même carré/point."""
        from pathlib import Path
        from manifest import Manifest
        from point_selection import _norm_site
        n = 0
        num = _norm_site(numero)
        pt = str(point or "").strip().upper()
        for sp in campaign_paths or []:
            try:
                m = Manifest.load(Path(sp))
                if not m or not m.meta:
                    continue
                if (_norm_site(m.meta.get("n_site_tadarida")) == num
                        and str(m.meta.get("n_point_fixe") or "").upper() == pt):
                    n += 1
            except Exception:
                continue
        return max(1, n)

    def _clear_focus_marker_overlays(self) -> None:
        for m in getattr(self, "_focus_markers", []) or []:
            try:
                m.delete()
            except Exception:
                pass
        self._focus_markers = []

    def _draw_campaign_markers_only(
            self, lat: float, lon: float, campaign: list[dict]) -> None:
        """Autres points GPS du contrat (gris), **sans** re-piner le FOCUS.

        Déduplique par coordonnées : N nuits sur le même point = 1 pastille
        grise (le FOCUS porte déjà le libellé « · N nuits »).
        """
        self._clear_focus_marker_overlays()
        seen: set[tuple[float, float]] = set()
        for p in campaign or []:
            try:
                pla, plo = float(p["lat"]), float(p["lon"])
            except (TypeError, ValueError, KeyError):
                continue
            if abs(pla - lat) < 1e-4 and abs(plo - lon) < 1e-4:
                continue  # c'est le point focus — déjà dessiné
            key = (round(pla, 5), round(plo, 5))
            if key in seen:
                continue
            seen.add(key)
            try:
                # Sans texte : évite le bruit ; le clic principal reste sur les
                # marqueurs API. Pastille grise discrète pour contexte contrat.
                mk = self.map.set_marker(
                    pla, plo,
                    text="",
                    marker_color_circle="#94a3b8",
                    marker_color_outside="#64748b",
                    text_color="#475569",
                )
                self._focus_markers.append(mk)
            except Exception:
                pass

    def _draw_single_focus_pin(self, lat: float, lon: float, title: str) -> None:
        """Un seul pin FOCUS si le point n'est pas dans le cache API."""
        try:
            mk = self.map.set_marker(
                lat, lon,
                text=title or "★",
                marker_color_circle="#e11d48",
                marker_color_outside="#9f1239",
                text_color="#9f1239",
            )
            self._focus_markers.append(mk)
        except Exception:
            pass

    def _draw_focus_markers(self, lat: float, lon: float, label: str,
                            campaign: list[dict]) -> None:
        """Compat : campagne grise + pin si besoin (hors rendu principal)."""
        self._draw_campaign_markers_only(lat, lon, campaign)
        title = self._focus_marker_title(
            (self._focus_state or {}).get("point"),
            self._focus_state,
        )
        self._draw_single_focus_pin(lat, lon, title)

    # -- Mode PICK (wizard meta → retour PointSelection) --------------------

    def enter_pick_mode(self, on_result, on_cancel=None):
        """Entre en mode sélection de point pour le wizard (SPEC P2).

        ``on_result(PointSelection)`` / ``on_cancel()`` appelés une fois.
        """
        self._pick_on_result = on_result
        self._pick_on_cancel = on_cancel
        self._pick_mode = True
        self.status_lbl.configure(
            text="→ Mode choix de point : recherche commune, clic marqueur, "
                 "ou ➕ Ajouter un point (rayon 5 km)",
            text_color=("#1f6feb", "#58a6ff"),
        )
        # ESC annule le pick (en plus de l'add-point)
        try:
            self._pick_esc_bind = self.winfo_toplevel().bind(
                "<Escape>", lambda _e: self.cancel_pick_mode(), add="+")
        except Exception:
            self._pick_esc_bind = None

    def cancel_pick_mode(self):
        cb = getattr(self, "_pick_on_cancel", None)
        self._exit_pick_mode_state()
        if cb:
            try:
                cb()
            except Exception:
                pass

    def _exit_pick_mode_state(self):
        self._pick_mode = False
        self._pick_center = None
        self._pick_on_result = None
        self._pick_on_cancel = None
        try:
            if getattr(self, "_pick_esc_bind", None):
                self.winfo_toplevel().unbind("<Escape>", self._pick_esc_bind)
                self._pick_esc_bind = None
        except Exception:
            pass
        # Restaure les marqueurs complets (le filtre 5 km avait réduit la vue)
        try:
            if self._sites_cache:
                self._render_markers()
            n = len(self._sites_cache or [])
            self.status_lbl.configure(
                text=f"{n} site(s) chargé(s)" if n else "carte",
                text_color=("gray40", "gray60"),
            )
        except Exception:
            pass

    def _complete_pick(self, selection) -> None:
        """Termine le pick avec un PointSelection et notifie le wizard."""
        cb = getattr(self, "_pick_on_result", None)
        self._exit_pick_mode_state()
        if cb:
            try:
                cb(selection)
            except Exception:
                pass

    def _maybe_complete_pick_from_point(
            self, *, site_id: str, point_name: str,
            lat: float, lon: float, numero: str | None,
            is_mine: bool, provenance: str) -> bool:
        """Si mode pick actif, complète et retourne True (appelant skip default)."""
        if not getattr(self, "_pick_mode", False):
            return False
        from point_selection import PointSelection, format_point_label
        # Commune seulement si déjà connue : l'interroger ici bloquait
        # l'interface jusqu'à 8 s (Nominatim, verrou partagé).
        commune = _reverse_cache.get((round(float(lat), 4), round(float(lon), 4)))
        prov = provenance
        if provenance == "reuse":
            prov = "mine" if is_mine else "other"
        elif provenance == "create":
            prov = "created"
        sel = PointSelection(
            site_numero=str(numero or ""),
            point_code=point_name,
            lat=lat, lon=lon,
            site_id=site_id or "",
            provenance=prov,
            commune=commune,
        )
        try:
            save_active_point(
                site_id=site_id or "",
                numero=numero,
                point=point_name,
                lat=lat, lon=lon,
                is_mine=is_mine,
                source="reuse" if provenance == "reuse" else "create",
            )
        except Exception:
            pass
        self._complete_pick(sel)
        return True
