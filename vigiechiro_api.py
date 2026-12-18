"""
vigiechiro_api.py : client Python **lecture + écriture** pour l'API Vigie-Chiro.

Base URL : https://vigiechiro.herokuapp.com
Source  : https://github.com/Scille/vigiechiro-api (backend Eve/Flask)

Authentification : HTTP Basic avec ``token`` comme username et mot de passe
vide. Le token (32 caractères alphanumériques majuscules) est obtenu après
login OAuth sur le portail, et accessible dans le localStorage du navigateur
sous la clé ``auth-session-token``.

Lecture :
  - ping / me, list_sites / get_site, list_protocoles
  - list_participations / get_participation (inclut l'état de traitement)
  - download_file (/fichiers/<id>/acces), iter_donnees (observations Tadarida)
  - iter_taxons (référentiel des taxons acceptés à l'envoi)

Écriture :
  - create_participation
  - upload_wav (single + multipart S3), trigger_compute, wait_for_completion
  - add_localite / update_site_localites (PUT puis relecture), POST /sites (carré STOC)
  - push_observation : renvoie l'identification observateur (PATCH d'une donnée)

Robustesse :
  - retry léger sur erreurs réseau transitoires
  - exceptions claires : TokenExpiredError, NetworkError, ApiError
  - timeouts configurables
  - pagination Eve transparente (itérateur)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")

# PyInstaller --windowed : sys.stdout peut être None (pas de console).
# On guard pour éviter AttributeError au démarrage du .exe.
if sys.stdout is not None and getattr(sys.stdout, "encoding", None):
    if sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            if sys.stderr is not None:
                sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

try:
    import requests
    from requests.auth import HTTPBasicAuth
except ImportError:
    requests = None  # type: ignore
    HTTPBasicAuth = None  # type: ignore


DEFAULT_BASE_URL = "https://vigiechiro.herokuapp.com/api/v1"
try:
    from version import GITHUB_REPO_URL as _REPO_URL, __version__ as _APP_VERSION
except Exception:                       # exécution isolée du module
    _APP_VERSION, _REPO_URL = "?", "https://github.com/kevin-guille/ChiroTool"
USER_AGENT = f"ChiroTool/{_APP_VERSION} (+{_REPO_URL})"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ApiError(Exception):
    """Erreur API générique (4xx / 5xx autres que 401)."""


class FetchCancelled(Exception):
    """Lecture paginée interrompue par l'utilisateur."""


class TokenExpiredError(ApiError):
    """Token invalide ou expiré (HTTP 401)."""


class NetworkError(ApiError):
    """Erreur réseau (timeout, DNS, connexion refusée, etc.)."""


# ---------------------------------------------------------------------------
# Helpers de sérialisation pour l'API Eve
# ---------------------------------------------------------------------------

# Noms anglais des jours/mois pour le format RFC 1123 (forcés indépendamment
# de la locale du système — sinon python-eve refuse les dates en français
# type "Lun, 19 mai 2026 ...").
_DAYS_RFC = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_MONTHS_RFC = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _request_never_sent(exc) -> bool:
    """True si la requête n'a sûrement pas atteint le serveur.

    Délai de connexion dépassé, connexion refusée, nom introuvable (DNS,
    Wi-Fi coupé) : relancer une création est alors sans risque de doublon.
    Une connexion coupée après l'envoi, ou un délai de lecture, reste
    ambiguë.
    """
    import requests
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if not isinstance(exc, requests.exceptions.ConnectionError):
        return False
    try:
        from urllib3.exceptions import NameResolutionError, NewConnectionError
        never = (NewConnectionError, NameResolutionError)
    except ImportError:
        from urllib3.exceptions import NewConnectionError
        never = (NewConnectionError,)
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, never):
            return True
        reason = getattr(cur, "reason", None)
        if isinstance(reason, never):
            return True
        nxt = cur.args[0] if getattr(cur, "args", None) else None
        cur = nxt if isinstance(nxt, BaseException) else (
            reason if isinstance(reason, BaseException) else cur.__cause__)
    return False


# Collections du portail dont le segment suivant est un identifiant.
_ID_COLLECTIONS = frozenset({"sites", "participations", "donnees", "fichiers"})
_OBJECT_ID_RE = re.compile(r"[0-9a-fA-F]{24}")
_ROUTE_WORD_RE = re.compile(r"[a-z_]+")
_OBS_INDEX_RE = re.compile(r"[0-9]+")


def _check_api_path(method: str, path: str) -> None:
    """Refuse, avant tout envoi, un chemin d'API dont un identifiant est mal formé.

    Les identifiants viennent parfois du disque (manifest, ``.sync.json``,
    registre importé d'un autre poste). requests résout ``..`` et coupe au
    ``?`` ou au ``#`` : ``/participations/../sites/<id>/compute`` partirait
    vers une autre route, avec le jeton de l'utilisateur. Seuls passent les
    mots de route, un ObjectId (24 caractères hexadécimaux, seul admis juste
    après une collection) et le numéro d'une observation.
    """
    segs = path.split("/")
    ok = segs[0] == ""
    for i in range(1, len(segs)):
        if not ok:
            break
        seg = segs[i]
        if i == 2 and segs[1] in _ID_COLLECTIONS:
            ok = _OBJECT_ID_RE.fullmatch(seg) is not None
        elif i == 4 and segs[1] == "donnees" and segs[3] == "observations":
            ok = _OBS_INDEX_RE.fullmatch(seg) is not None
        else:
            ok = (_ROUTE_WORD_RE.fullmatch(seg) is not None
                  or _OBJECT_ID_RE.fullmatch(seg) is not None)
    if not ok:
        shown = path if len(path) <= 120 else path[:117] + "..."
        raise ValueError(
            f"identifiant Vigie-Chiro invalide, requête non envoyée : "
            f"{method} {shown!r}. Un identifiant du portail compte 24 "
            "caractères hexadécimaux. Vérifie le manifest, le .sync.json "
            "ou le registre d'où il vient.")


def _s3_error_text(err, signed_url: str) -> str:
    """Erreur d'un échange avec S3, sans l'URL signée.

    Le texte d'une exception requests recopie l'URL avec
    ``X-Amz-Credential`` et ``X-Amz-Signature``. Ce texte finit dans
    ``chirotool.log``, souvent collé dans une issue publique. On ne garde
    que le type de l'exception et l'hôte. Nos propres ``ApiError`` ne
    portent qu'un code HTTP : elles passent telles quelles.
    """
    if isinstance(err, ApiError):
        return str(err)
    from urllib.parse import urlparse
    try:
        host = urlparse(signed_url).hostname or "?"
    except ValueError:
        host = "?"
    return f"{type(err).__name__} vers {host}"


def _s3_error_code(body: str | None) -> str:
    """Code d'erreur S3 (``<Code>AccessDenied</Code>``), sans le reste.

    Le corps d'un refus S3 peut recopier la requête signée
    (``CanonicalRequest``, ``SignatureProvided``).
    """
    m = re.search(r"<Code>([A-Za-z0-9.]{1,64})</Code>", body or "")
    return m.group(1) if m else ""


def treatment_error_summary(traitement) -> str | None:
    """Cause courte d'un traitement Tadarida en échec, ou None.

    Le serveur range la trace Python complète dans ``traitement.message``.
    On garde la dernière ligne non vide (l'exception), tronquée.
    """
    if not isinstance(traitement, dict):
        return None
    etat = str(traitement.get("etat") or "").upper()
    msg = traitement.get("message")
    if etat not in ("ERREUR", "ERROR") or not msg:
        return None
    lines = [line.strip() for line in str(msg).splitlines() if line.strip()]
    if not lines:
        return None
    last = lines[-1]
    return last if len(last) <= 300 else last[:297] + "..."


def _to_rfc1123(dt: datetime) -> str:
    """Sérialise un datetime au format RFC 1123 (attendu par Eve / Vigie-Chiro).

    Exemple : 'Tue, 19 May 2026 19:00:00 GMT'

    On utilise strftime EN ANGLAIS via une table manuelle, pour ne pas dépendre
    de ``locale.LC_TIME`` (qui peut être français côté Windows BE).
    """
    if dt is None:
        raise ValueError("datetime requis pour la sérialisation RFC 1123")
    return (
        f"{_DAYS_RFC[dt.weekday()]}, "
        f"{dt.day:02d} {_MONTHS_RFC[dt.month]} {dt.year:04d} "
        f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d} GMT"
    )


def _validated_meteo(meteo: dict) -> dict:
    """Enums vent/couverture + T° entières, avant POST/PATCH participation."""
    try:
        from vigiechiro_enums import vent_options, couverture_options
        vent_ok = set(vent_options())
        cov_ok = set(couverture_options())
    except Exception:
        vent_ok, cov_ok = set(), set()
    if "vent" in meteo and vent_ok and meteo["vent"] not in vent_ok:
        raise ValueError(
            f"meteo.vent invalide : {meteo['vent']!r}. "
            f"Attendu : {sorted(vent_ok)}")
    if "couverture" in meteo and cov_ok and meteo["couverture"] not in cov_ok:
        raise ValueError(
            f"meteo.couverture invalide : {meteo['couverture']!r}. "
            f"Attendu : {sorted(cov_ok)}")
    for k in ("temperature_debut", "temperature_fin"):
        if k in meteo and meteo[k] is not None:
            if not isinstance(meteo[k], int):
                raise TypeError(
                    f"meteo.{k} doit être un entier (reçu "
                    f"{type(meteo[k]).__name__} : {meteo[k]!r})")
    return meteo


class NotFoundError(ApiError):
    """Ressource introuvable (HTTP 404)."""


class ForbiddenError(ApiError):
    """Action interdite (HTTP 403) — p.ex. pas propriétaire de la donnée."""
    status_code = 403


class ValidationError(ApiError):
    """Payload rejeté par le backend (HTTP 422) — champ manquant/inconnu,
    valeur d'enum invalide."""
    status_code = 422


def is_upload_already_done_error(exc: BaseException) -> bool:
    """True si POST /fichiers est refusé parce que ce titre est déjà finalisé.

    Message Eve observé (nuit RN88 430776, 2026-09) :
    ``HTTP 409 ... {"_errors":"upload is already done"}``.

    Ce n'est **pas** un échec d'envoi à reprendre : la fiche fichier existe
    et elle est finalisée (``disponible``). Le serveur ne répond 409 que dans
    ce cas, sur ``POST /fichiers`` comme sur la finalisation
    ``POST /fichiers/<id>``. Si le PUT S3 a été coupé après le POST, la fiche
    n'est pas finalisée : le serveur renvoie la même fiche (201) avec une
    nouvelle URL signée, et l'envoi reprend.
    """
    text = str(exc or "").lower()
    if "already done" in text:
        return True
    return "409" in text and "upload is already" in text


# Valeurs de confiance observateur acceptées par le backend (enum confirmé sur
# Scille/vigiechiro-api, resources/donnees.py). Doit rester aligné avec
# CONFIDENCE_VALUES côté GUI (gui_validation.py).
OBSERVATEUR_PROBABILITES = ("SUR", "PROBABLE", "POSSIBLE")


# ---------------------------------------------------------------------------
# Données
# ---------------------------------------------------------------------------

@dataclass
class Site:
    id: str
    numero: str | None = None
    protocole_id: str | None = None
    observateur_id: str | None = None
    commentaire: str | None = None
    localites: list[dict] = field(default_factory=list)  # points avec géom
    grille_stoc_id: str | None = None
    date_creation: datetime | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict) -> "Site":
        # Le n° site Tadarida (utilisé dans le nom CarXXXXXX) est suffixé au titre,
        # ex : "Vigiechiro - Point Fixe-250887"  →  numero = "250887"
        numero = d.get("numero") or d.get("numero_site")
        if not numero and d.get("titre"):
            import re
            m = re.search(r"-(\d{5,6})\s*$", str(d["titre"]))
            if m:
                numero = m.group(1).zfill(6)  # 045945 si département 04
        return cls(
            id=str(d.get("_id") or d.get("id") or ""),
            numero=str(numero).strip() if numero else None,
            protocole_id=_id_of(d.get("protocole")),
            observateur_id=_id_of(d.get("observateur")),
            commentaire=d.get("commentaire"),
            localites=d.get("localites") or [],
            grille_stoc_id=_id_of(d.get("grille_stoc")),
            date_creation=_parse_dt(d.get("_created") or d.get("date_creation")),
            raw=d,
        )

    def point_coordinates(self, point_name: str) -> tuple[float, float] | None:
        """Retourne (lat, lon) du point `point_name` (ex 'Z1') s'il existe."""
        for loc in self.localites:
            if loc.get("nom") == point_name:
                for g in (loc.get("geometries") or {}).get("geometries", []):
                    if g.get("type") == "Point" and len(g.get("coordinates", [])) >= 2:
                        return float(g["coordinates"][0]), float(g["coordinates"][1])
        return None


@dataclass
class Participation:
    id: str
    site_id: str | None = None
    observateur_id: str | None = None
    protocole_id: str | None = None
    date_debut: datetime | None = None
    date_fin: datetime | None = None
    point: str | None = None
    commentaire: str | None = None
    traitement_etat: str | None = None   # 'PLANIFIE' / 'EN_COURS' / 'TERMINE' / ...
    traitement_date: datetime | None = None
    bilan: dict | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict) -> "Participation":
        traitement = d.get("traitement") or {}
        return cls(
            id=str(d.get("_id") or d.get("id") or ""),
            site_id=_id_of(d.get("site")),
            observateur_id=_id_of(d.get("observateur")),
            protocole_id=_id_of(d.get("protocole")),
            date_debut=_parse_dt(d.get("date_debut")),
            date_fin=_parse_dt(d.get("date_fin")),
            point=d.get("point"),
            commentaire=d.get("commentaire"),
            traitement_etat=traitement.get("etat"),
            traitement_date=_parse_dt(traitement.get("date_planification")
                                       or traitement.get("date_debut")),
            bilan=d.get("bilan"),
            raw=d,
        )


def _id_of(x: Any) -> str | None:
    if x is None:
        return None
    if isinstance(x, dict):
        return str(x.get("_id") or x.get("id") or "") or None
    return str(x) or None


def _parse_dt(v: Any) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        # ISO 8601 avec offset (+00:00, -05:00) : fromisoformat gère
        s = v.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            pass
        # Formats plus exotiques (RFC 1123 notamment)
        for fmt in (
            "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S", "%a, %d %b %Y %H:%M:%S GMT",
            "%Y-%m-%d",
        ):
            try:
                return datetime.strptime(v, fmt)
            except ValueError:
                continue
    return None


# ---------------------------------------------------------------------------
# Sidecar de synchro des observations (mapping ligne xlsx → donnée serveur)
# ---------------------------------------------------------------------------

# Suffixe de sauvegarde de la vue de validation : ``<xlsx>_<initiales>.xlsx``.
# Les initiales sont 1 à 5 lettres. Sert au fallback canonique de résolution
# du sidecar (le sidecar d'origine porte le stem SANS ce suffixe).
_INITIALS_SUFFIX_RE = re.compile(r"^(?P<base>.+)_[A-Za-z]{1,5}$")
_OBSERVATIONS_MARK = "-observations"
_INITIALS_TAIL_RE = re.compile(r"(?:_[A-Za-z]{1,5})+")


def _initials_token(initiales: str | None) -> str:
    """1 à 5 lettres. Le reste (espaces, chiffres) est ignoré."""
    letters = re.sub(r"[^A-Za-z]", "", str(initiales or ""))
    return letters[:5]


def observations_base_stem(stem: str) -> str:
    """Retire une chaîne d'initiales collée après ``-observations``.

    ``participation-<id>-observations_AB_AC`` redevient
    ``participation-<id>-observations``. Un suffixe qui n'est pas des
    initiales (``_cleanup``, 7 lettres) reste en place.
    """
    s = str(stem or "")
    idx = s.lower().rfind(_OBSERVATIONS_MARK)
    if idx < 0:
        return s
    base_end = idx + len(_OBSERVATIONS_MARK)
    tail = s[base_end:]
    if tail and _INITIALS_TAIL_RE.fullmatch(tail):
        return s[:base_end]
    return s


def observations_initials_depth(stem: str) -> int:
    """0 : tableur téléchargé. 1 : une paire d'initiales. 2+ : empilement."""
    s = str(stem or "")
    base = observations_base_stem(s)
    if base == s:
        return 0
    return s[len(base):].count("_")


def observations_validation_stem(stem: str, initiales: str | None) -> str:
    """Nom unique de la copie de validation, sans empiler les suffixes.

    Quelle que soit la copie ouverte (``_AB``, ``_AB_AC``…), le résultat
    est ``<tableur téléchargé>_<initiales>``.
    """
    base = observations_base_stem(stem)
    ini = _initials_token(initiales)
    if not ini:
        return base
    return f"{base}_{ini}"


def pick_observations_xlsx(paths, initiales: str | None = None):
    """Choisit le tableur à ouvrir.

    Une copie à initiales simples gagne sur le téléchargement brut, pour
    garder les identifications déjà saisies. Une chaîne ``_AB_AC`` n'est
    reprise que s'il n'existe rien de plus simple.
    """
    files: list[Path] = []
    for raw in paths or []:
        path = Path(raw)
        try:
            if path.is_file():
                files.append(path)
        except OSError:
            continue
    if not files:
        return None

    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    clean = [p for p in files if observations_initials_depth(p.stem) <= 1]
    pool = clean or files
    ini = _initials_token(initiales)
    if ini:
        mine = [
            p for p in pool
            if observations_initials_depth(p.stem) == 1
            and p.stem == observations_validation_stem(p.stem, ini)
        ]
        if mine:
            return max(mine, key=_mtime)
    validated = [p for p in pool if observations_initials_depth(p.stem) == 1]
    if validated:
        return max(validated, key=_mtime)
    return max(pool, key=_mtime)


def stacked_observation_copies(folder, base_stem: str) -> list[Path]:
    """xlsx ``…_AB_AC`` (deux suffixes ou plus) du même tableur, dans ``folder``."""
    folder = Path(folder)
    found: list[Path] = []
    try:
        children = list(folder.iterdir())
    except OSError:
        return found
    for path in children:
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        if path.suffix.lower() != ".xlsx":
            continue
        if "_cleanup" in path.name.lower():
            continue
        if observations_base_stem(path.stem) != base_stem:
            continue
        if observations_initials_depth(path.stem) >= 2:
            found.append(path)
    return found


def _sidecar_path(xlsx_path) -> Path:
    """Chemin du sidecar de synchro associé à un xlsx d'observations.

    ``participation-xxx-observations.xlsx`` → ``…-observations.sync.json``.
    """
    return Path(xlsx_path).with_suffix(".sync.json")


def _write_json_atomic(path, data) -> None:
    """Écrit un JSON de façon atomique (tmp + replace) en UTF-8."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    tmp.replace(path)


def load_observation_sidecar(xlsx_path) -> dict:
    """Charge le sidecar ``<stem>.sync.json`` associé à un xlsx d'observations.

    Deux blocs : ``entries`` (mapping natif écrit à l'export) et ``sync``
    (état de synchro par observation). Résolution robuste :

      1. sidecar direct ``<stem>.sync.json`` ;
      2. **fallback canonique** : si le stem se termine par ``_<initiales>``
         (fichier sauvegardé par la vue de validation), retente sur le stem
         d'origine — le mapping ``entries`` vit sous le nom téléchargé.

    Ne lève jamais : renvoie ``{"entries": [], "sync": {}}`` si rien n'est
    lisible (xlsx reçu par mail, ancien, ou sidecar corrompu).
    """
    for c in _sidecar_candidates(xlsx_path):
        try:
            if c.exists():
                with open(c, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("entries", [])
                    data.setdefault("sync", {})
                    return data
        except (OSError, ValueError):
            continue
    return {"entries": [], "sync": {}}


def _sidecar_candidates(xlsx_path) -> list[Path]:
    """Sidecars possibles d'un tableur : le sien, puis celui du tableur
    téléchargé (copie ``_<initiales>``)."""
    p = Path(xlsx_path)
    candidates = [_sidecar_path(p)]
    base = observations_base_stem(p.stem)
    if base != p.stem:
        candidates.append(p.with_name(base + ".sync.json"))
    m = _INITIALS_SUFFIX_RE.match(p.stem)
    if m:
        alt = p.with_name(m.group("base") + ".sync.json")
        if alt not in candidates:
            candidates.append(alt)
    return candidates


def load_portal_titles(xlsx_path) -> list[str] | None:
    """Titres de TOUTES les données de la participation, silencieuses
    comprises, relevés au téléchargement du tableur (#34).

    Le tableur ne liste que les données qui ont des observations : un WAV
    absent du tableur n'est silencieux que si le portail l'a reçu. None :
    sidecar absent ou écrit avant ce relevé (on ne sait pas).
    """
    for c in _sidecar_candidates(xlsx_path):
        try:
            if not c.exists():
                continue
            with open(c, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        titres = data.get("titres") if isinstance(data, dict) else None
        if isinstance(titres, list):
            return [str(t) for t in titres if t]
    return None


def _taxon_short(tx: Any) -> str | None:
    """Code court d'un taxon (objet ``{libelle_court, _id}`` ou chaîne)."""
    if tx is None:
        return None
    if isinstance(tx, dict):
        return tx.get("libelle_court") or tx.get("_id")
    return str(tx)


def entries_from_donnees(donnees) -> list[dict]:
    """Construit les « entries » de mapping (donnee_id, index natif 0-based,
    nom_fichier, temps_debut, temps_fin, tadarida_taxon) depuis une liste de
    « donnees » serveur. Le code Tadarida distingue deux taxons d'un même son
    (même fichier, même début, même fin).

    Même forme que le bloc ``entries`` du sidecar → sert à **reconstruire le
    mapping** quand le sidecar est absent (xlsx téléchargé avant cette version),
    en re-fetchant ``/participations/<id>/donnees``.
    """
    entries: list[dict] = []
    for d in donnees:
        did = d.get("_id")
        titre = d.get("titre") or ""
        for obs_index, obs in enumerate(d.get("observations") or []):
            entries.append({
                "donnee_id": did,
                "obs_index": obs_index,
                "nom_fichier": titre,
                "temps_debut": obs.get("temps_debut"),
                "temps_fin": obs.get("temps_fin"),
                "tadarida_taxon": _taxon_short(obs.get("tadarida_taxon")),
            })
    return entries


def save_observation_sidecar(xlsx_path, entries, sync) -> Path:
    """Écrit/actualise le sidecar de synchro sous le stem de ``xlsx_path``.

    Utilisé par la vue de validation à l'enregistrement : le fichier étant
    renommé ``…_<initiales>.xlsx``, on **recopie** le mapping ``entries`` sous le
    nouveau stem (sinon le lien serait perdu au 1er enregistrement) et on y joint
    l'état de synchro courant. Renvoie le chemin du sidecar écrit.
    """
    sidecar = _sidecar_path(xlsx_path)
    data = {"schema": 1, "entries": entries or [], "sync": sync or {}}
    # Titres des données du portail (relevés au téléchargement) : gardés,
    # le nettoyage s'en sert pour ne pas supprimer un WAV jamais envoyé.
    titres = load_portal_titles(xlsx_path)
    if titres is not None:
        data["titres"] = titres
    _write_json_atomic(sidecar, data)
    return sidecar


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

def fichiers_listing_page_done(
    *,
    n_page_items: int,
    n_names_so_far: int,
    meta_total,
    page_size: int = 99,
) -> bool:
    """True s'il ne faut plus demander la page suivante du listing /fichiers.

    Pure / testable. Ne s'arrête PAS quand ``total`` est 0 ou absent (sinon
    une seule page ~99 fichiers → faux manquants en repair).

    ``page_size`` doit rester **< 100** (plafond backend Eve).
    """
    if n_page_items <= 0:
        return True
    try:
        total_i = int(meta_total) if meta_total is not None else 0
    except (TypeError, ValueError):
        total_i = 0
    if total_i > 0 and n_names_so_far >= total_i:
        return True
    if n_page_items < page_size:
        return True
    return False


class VigieChiroClient:
    """Client Vigie-Chiro. Lève les exceptions typées ci-dessus en cas d'erreur.

    Pattern "Retry source-gated" : les requêtes
    ``foreground`` (upload humain qui attend, get_participation direct)
    retry agressivement ; les requêtes ``background`` (polling status,
    fetch régulier) renoncent vite pour ne pas saturer en cas de cascade
    API down.

    Le champ ``source`` est un défaut par instance ; chaque appel peut
    l'override via ``_request(..., source="background")``.
    """

    # Politique de retry par source
    _RETRY_POLICY = {
        "foreground": {"max_retries": 5, "base_backoff": 0.5, "cap": 32.0},
        "background": {"max_retries": 1, "base_backoff": 0.5, "cap": 4.0},
    }

    def __init__(
        self,
        token: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: int = 30,
        source: str = "foreground",
    ):
        if requests is None:
            raise ImportError("le module 'requests' est requis (pip install requests)")
        if not token or len(token) < 16:
            raise ValueError("token invalide (attendu ~32 caractères)")
        if source not in self._RETRY_POLICY:
            raise ValueError(f"source invalide : {source!r} "
                               f"(attendu : {list(self._RETRY_POLICY)})")

        self.token = token
        self.base_url = base_url.rstrip("/")
        # Le token sert d'identifiant HTTP Basic : refuser un base_url en clair
        # (http://) hors localhost, sinon le token partirait non chiffré.
        # On compare l'hôte, pas le texte : « http://hote.exemple/localhost »
        # ou « http://localhost.hote.exemple » ne sont pas locaux.
        from urllib.parse import urlparse
        _url = urlparse(self.base_url)
        if _url.scheme == "http" and _url.hostname not in (
                "localhost", "127.0.0.1", "::1"):
            raise ValueError(
                "base_url non sécurisée : le token Vigie-Chiro voyagerait en "
                "clair. Utilise https:// (http:// n'est toléré que sur localhost).")
        self.timeout = timeout
        self.source = source
        # Index taxon {libelle_court.lower(): _id}, construit paresseusement au
        # 1er resolve_taxon_id (un seul balayage de /taxons, ensuite en cache).
        self._taxon_id_cache: dict[str, str] | None = None

        self.session = requests.Session()
        self.session.auth = HTTPBasicAuth(token, "")
        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        })

    @property
    def max_retries(self) -> int:
        return self._RETRY_POLICY[self.source]["max_retries"]

    @property
    def retry_backoff(self) -> float:
        return self._RETRY_POLICY[self.source]["base_backoff"]

    # -- bas niveau ---------------------------------------------------------

    def _request(self, method: str, path: str, *,
                  source: str | None = None,
                  retry_ambiguous: bool = True, **kwargs) -> Any:
        """
        Appel HTTP avec retry source-gated.

        - ``foreground`` : retry 5× sur erreur réseau + 5xx + 429, backoff
          exponentiel 0.5 → 32 s + jitter 25 %. Respecte ``Retry-After``.
        - ``background`` : retry 1× seulement, pour ne pas amplifier les
          cascades API.
        - ``retry_ambiguous=False`` (création de participation, de site,
          lancement de Tadarida) : on ne relance que si la requête n'a
          sûrement pas été traitée (connexion impossible, 429). Après un
          délai de lecture dépassé ou une erreur 5xx, le serveur a pu créer
          la ressource : relancer ferait un doublon. L'erreur remonte, et
          l'appelant vérifie ce qui existe.
        """
        import random

        effective_source = source or self.source
        policy = self._RETRY_POLICY.get(effective_source, self._RETRY_POLICY["foreground"])
        max_retries = policy["max_retries"]
        base = policy["base_backoff"]
        cap = policy["cap"]

        if path.startswith("http"):
            url = path
        else:
            _check_api_path(method, path)
            url = f"{self.base_url}{path}"
        kwargs.setdefault("timeout", self.timeout)

        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            # Erreurs réseau
            try:
                resp = self.session.request(method, url, **kwargs)
            except requests.RequestException as e:
                last_exc = NetworkError(f"{method} {path} : {e}")
                if not retry_ambiguous and not _request_never_sent(e):
                    raise last_exc
                if attempt < max_retries:
                    delay = min(cap, base * (2 ** attempt))
                    delay *= 1.0 + random.uniform(-0.25, 0.25)   # jitter ±25 %
                    time.sleep(delay)
                    continue
                raise last_exc

            # Codes non-retryables immédiats
            if resp.status_code == 401:
                raise TokenExpiredError("token Vigie-Chiro invalide ou expiré (HTTP 401)")
            if resp.status_code == 404:
                raise NotFoundError(f"ressource introuvable : {method} {path}")

            # 429 / 5xx : retry avec éventuel Retry-After
            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                if not retry_ambiguous and resp.status_code != 429:
                    body = resp.text[:500] if resp.text else ""
                    raise ApiError(
                        f"HTTP {resp.status_code} sur {method} {path} : {body}")
                if attempt < max_retries:
                    ra = resp.headers.get("Retry-After")
                    if ra:
                        try:
                            delay = min(cap, float(ra))
                        except ValueError:
                            delay = base * (2 ** attempt)
                    else:
                        delay = base * (2 ** attempt)
                    delay = min(cap, delay)
                    delay *= 1.0 + random.uniform(-0.25, 0.25)
                    time.sleep(max(0.1, delay))
                    continue
                # Plus de retries → lève
                body = resp.text[:500] if resp.text else ""
                raise ApiError(f"HTTP {resp.status_code} sur {method} {path} : {body}")

            # Autres 4xx : fatal, mais typé pour que l'appelant distingue
            # « payload à corriger » (422) de « pas mes droits » (403).
            if resp.status_code >= 400:
                body = resp.text[:500] if resp.text else ""
                msg = f"HTTP {resp.status_code} sur {method} {path} : {body}"
                if resp.status_code == 403:
                    raise ForbiddenError(msg)
                if resp.status_code == 422:
                    raise ValidationError(msg)
                raise ApiError(msg)

            # Succès
            if resp.status_code == 204 or not resp.content:
                return {}
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype:
                try:
                    return resp.json()
                except ValueError:
                    return {"_raw": resp.text}
            return resp

        # Normalement inatteignable
        raise last_exc or ApiError("échec requête sans exception (bug ?)")

    # -- ping / me ----------------------------------------------------------

    def me(self) -> dict:
        """
        Retourne les informations de l'utilisateur courant (mis en cache : le
        profil ne change pas pendant la vie du client, et certains flux comme
        resolve_carre l'appellent à répétition).
        Tente plusieurs chemins possibles (l'API n'expose pas toujours /moi).
        """
        cached = getattr(self, "_me_cache", None)
        if cached is not None:
            return cached
        errs: list[str] = []
        # Seulement des routes qui désignent l'utilisateur du jeton. L'ancien
        # repli sur /utilisateurs prenait le premier utilisateur d'une liste :
        # le contrôle « participation d'un autre compte » pouvait alors se
        # tromper et créer une participation en double.
        for path in ("/moi", "/utilisateurs/moi"):
            try:
                data = self._request("GET", path)
            except NotFoundError as e:
                errs.append(str(e))
                continue
            if isinstance(data, dict) and (data.get("_id") or "email" in data):
                self._me_cache = data
                return data
        raise ApiError(
            "aucune route 'moi' connue n'a répondu.\n"
            "Routes essayées : " + ", ".join(errs)
        )

    def ping(self) -> bool:
        """Test rapide : True si token valide, False sinon (lève seulement sur erreur réseau).

        ``NetworkError`` remonte : hors réseau, l'interface dit « portail
        injoignable », pas « jeton invalide ».
        """
        try:
            self.me()
            return True
        except TokenExpiredError:
            return False
        except NetworkError:
            raise
        except ApiError:
            # Le token passe mais la route /moi n'existe pas → on teste /sites minimal
            try:
                self._request("GET", "/sites", params={"max_results": 1})
                return True
            except TokenExpiredError:
                return False
            except NetworkError:
                raise
            except ApiError:
                return False

    # -- sites --------------------------------------------------------------

    def iter_sites(
        self,
        page_size: int = 50,
        params: dict | None = None,
        mine_only: bool = False,
    ) -> Iterator[dict]:
        """Itère sur tous les sites accessibles (pagination Eve transparente).

        Si ``mine_only`` : appelle ``/sites/mes-sites`` au lieu de ``/sites``
        (uniquement les sites dont l'utilisateur est observateur).
        """
        path = "/moi/sites" if mine_only else "/sites"
        page = 1
        while True:
            p = {"max_results": page_size, "page": page}
            if params:
                p.update(params)
            data = self._request("GET", path, params=p)
            items = (data.get("_items") or []) if isinstance(data, dict) else []
            if not items:
                break
            for it in items:
                yield it
            meta = data.get("_meta", {}) if isinstance(data, dict) else {}
            total = meta.get("total") or 0
            seen = page * page_size
            if seen >= total:
                break
            page += 1

    def list_sites(self, page_size: int = 50, mine_only: bool = False) -> list[Site]:
        return [Site.from_api(d) for d in self.iter_sites(page_size=page_size, mine_only=mine_only)]

    def list_my_sites(self) -> list[Site]:
        return self.list_sites(mine_only=True)

    def get_site(self, site_id: str) -> Site:
        d = self._request("GET", f"/sites/{site_id}")
        return Site.from_api(d)

    def get_site_raw(self, site_id: str) -> dict:
        """Dict brut du site (localités complètes, _etag, observateur)."""
        return self._request("GET", f"/sites/{site_id}")

    # -- taxons (résolution libelle_court → _id) ----------------------------

    def iter_taxons(self, page_size: int = 99) -> Iterator[dict]:
        """Itère sur le référentiel taxons (pagination Eve ; max_results < 100)."""
        page = 1
        while True:
            data = self._request("GET", "/taxons",
                                  params={"max_results": page_size, "page": page})
            items = (data.get("_items") or []) if isinstance(data, dict) else []
            if not items:
                break
            for it in items:
                yield it
            meta = data.get("_meta", {}) if isinstance(data, dict) else {}
            total = meta.get("total") or 0
            if page * page_size >= total:
                break
            page += 1

    def _build_taxon_index(self) -> dict[str, str]:
        """Construit ``{libelle_court.lower(): _id}`` depuis ``/taxons``.

        En cas de collision de ``libelle_court``, **garde la 1re occurrence** et
        émet un warning — jamais un « dernier gagnant » silencieux qui résoudrait
        vers le mauvais ObjectId.
        """
        index: dict[str, str] = {}
        for t in self.iter_taxons():
            lib = (t.get("libelle_court") or "").strip().lower()
            tid = _id_of(t.get("_id"))
            if not lib or not tid:
                continue
            if lib in index and index[lib] != tid:
                warnings.warn(
                    f"taxon : libelle_court {lib!r} en double "
                    f"(_id {index[lib]} vs {tid}), 1re occurrence conservée",
                    stacklevel=2)
                continue
            index.setdefault(lib, tid)
        return index

    def resolve_taxon_id(self, libelle_court: str) -> str:
        """Résout un ``libelle_court`` MNHN ('barbar') en ObjectId 24-hex.

        - Si l'entrée est **déjà** un ObjectId 24-hex, la renvoie telle quelle
          (couvre le fallback de ``_short()`` quand ``libelle_court`` était absent
          à l'export → l'``_id`` a été stocké dans la colonne observateur_taxon).
        - Sinon mappe via ``/taxons`` (index construit au 1er appel puis caché).
        - Lève ``NotFoundError`` si le libellé est inconnu (jamais silencieux).
        """
        raw = (libelle_court or "").strip()
        if not raw:
            raise ValueError("libelle_court vide")
        if re.fullmatch(r"[0-9a-fA-F]{24}", raw):
            return raw.lower()                        # déjà un ObjectId
        if self._taxon_id_cache is None:
            self._taxon_id_cache = self._build_taxon_index()
        tid = self._taxon_id_cache.get(raw.lower())
        if tid is None:
            raise NotFoundError(
                f"taxon inconnu : {libelle_court!r} (absent de /taxons)")
        return tid

    # -- grille STOC + carrés (création / résolution) -----------------------

    # Protocole Point Fixe (id observé en base ; vérifié au runtime via lookup).
    _POINT_FIXE_PROTOCOLE_ID = "54bd090f1d41c8103bad6252"

    def point_fixe_protocole_id(self) -> str:
        """Id du protocole Point Fixe (lookup + cache, fallback constante)."""
        cached = getattr(self, "_pf_proto_cache", None)
        if cached:
            return cached
        pid = self._POINT_FIXE_PROTOCOLE_ID
        try:
            for p in self.list_protocoles():
                if (p.get("type_site") == "POINT_FIXE"
                        or "point fixe" in (p.get("titre") or "").lower()):
                    pid = p.get("_id") or pid
                    break
        except ApiError:
            pass
        self._pf_proto_cache = pid
        return pid

    def resolve_grille(self, lat: float, lon: float, *,
                       radius_m: float = 1500.0,
                       max_radius_m: float = 8000.0) -> list[dict]:
        """Cellules de la grille STOC proches d'un point (GET /grille_stoc/cercle).

        Retourne une liste triée par distance ::

            [{'_id', 'numero', 'lat', 'lon', 'distance_m'}, ...]

        Le rayon est élargi progressivement tant que rien n'est trouvé.
        Le centre de la grille est en GeoJSON standard [lon, lat].
        """
        import math

        def _haversine(la1, lo1, la2, lo2):
            R = 6371000.0
            p1, p2 = math.radians(la1), math.radians(la2)
            dp, dl = math.radians(la2 - la1), math.radians(lo2 - lo1)
            a = (math.sin(dp / 2) ** 2
                 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
            return 2 * R * math.asin(math.sqrt(a))

        r = radius_m
        while r <= max_radius_m:
            data = self._request("GET", "/grille_stoc/cercle",
                                  params={"lng": lon, "lat": lat, "r": r})
            items = (data.get("_items") or []) if isinstance(data, dict) else []
            if items:
                out = []
                for it in items:
                    c = (it.get("centre") or {}).get("coordinates")
                    if not c or len(c) < 2:
                        continue
                    clon, clat = float(c[0]), float(c[1])
                    out.append({
                        "_id": it.get("_id"),
                        "numero": it.get("numero"),
                        "lat": clat, "lon": clon,
                        "distance_m": _haversine(lat, lon, clat, clon),
                    })
                out.sort(key=lambda x: x["distance_m"])
                if out:
                    return out
            r *= 2
        return []

    def find_pointfixe_site_by_grille(self, grille_id: str) -> dict | None:
        """Site Point Fixe rattaché à cette cellule de grille, ou None.

        Utilise les paramètres dédiés de /sites (``grille_stoc`` + ``protocole``).
        """
        params = {"grille_stoc": grille_id,
                  "protocole": self.point_fixe_protocole_id()}
        for site in self.iter_sites(params=params, page_size=10):
            return site
        return None

    def find_site_by_numero(self, numero: str) -> Site | None:
        """Trouve un site Point Fixe par son numéro Tadarida (ex '690521'),
        qu'il appartienne à l'utilisateur OU à un autre observateur.

        Depuis la v0.2, un observateur peut déposer ses participations sur le
        carré d'un autre observateur : la résolution ne peut donc PLUS se
        limiter à ``mine_only``. Stratégie :
          1. d'abord mes sites (rapide, cas courant) ;
          2. sinon recherche texte globale ``/sites?q=<numero>``.
        Le titre d'un carré vaut « <titre du protocole>-<numéro> » : le même
        n° existe dans chaque protocole. Les deux recherches sont filtrées
        sur le protocole Point Fixe, et un site d'un autre protocole n'est
        jamais retenu.
        Retourne un ``Site`` ou ``None``.
        """
        target = str(numero).strip().zfill(6)
        pf = self.point_fixe_protocole_id()

        def _match(raw):
            site = Site.from_api(raw)
            if site.protocole_id != pf:
                return None
            if site.numero and site.numero.zfill(6) == target:
                return site
            return None

        # 1. mes sites (rapide)
        for s in self.iter_sites(mine_only=True, params={"protocole": pf}):
            hit = _match(s)
            if hit:
                return hit
        # 2. recherche globale (tous observateurs)
        try:
            data = self._request("GET", "/sites",
                                  params={"q": str(numero).strip(),
                                          "protocole": pf,
                                          "max_results": 40})
        except ApiError:
            return None
        items = (data.get("_items") or []) if isinstance(data, dict) else []
        for raw in items:
            hit = _match(raw)
            if hit:
                return hit
        return None

    def list_my_recent_points(self, limit: int = 15) -> list[dict]:
        """Points (localités) de MES carrés, du plus récemment modifié au plus
        ancien — pour pré-remplir vite les métadonnées d'une nuit sans retenir
        le n° de carré ni le noter sur papier à la création.

        Récence = ``_updated`` du site (ajouter/réutiliser un point le met à jour).
        Retourne ``[{numero, site_id, point, lat, lon, updated}]`` (coords en
        [lat, lon] comme stocké par Vigie-Chiro).
        """
        rows: list[dict] = []
        for raw in self.iter_sites(mine_only=True):
            site = Site.from_api(raw)
            updated = raw.get("_updated") or ""
            for loc in raw.get("localites") or []:
                coord = None
                for g in (loc.get("geometries") or {}).get("geometries", []):
                    if g.get("type") == "Point" and len(g.get("coordinates") or []) >= 2:
                        coord = g["coordinates"]
                        break
                rows.append({
                    "numero": site.numero,
                    "site_id": raw.get("_id"),
                    "point": loc.get("nom"),
                    "lat": coord[0] if coord else None,
                    "lon": coord[1] if coord else None,
                    "updated": updated,
                })
        rows.sort(key=lambda r: r["updated"] or "", reverse=True)
        return rows[:limit]

    def resolve_carre(self, lat: float, lon: float) -> dict:
        """Tout ce qu'il faut pour décider d'ajouter un point à un endroit.

        Retourne ::

            {'grille': {numero, _id, distance_m, ...} | None,
             'site': <dict brut du site> | None,
             'exists': bool,
             'is_mine': bool,
             'owner': <nom observateur ou ''>,
             'points': [{nom, lat, lon, representatif}, ...]}

        Lecture seule. Ne crée rien.
        """
        cells = self.resolve_grille(lat, lon)
        grille = cells[0] if cells else None
        result = {"grille": grille, "site": None, "exists": False,
                  "is_mine": False, "owner": "", "points": []}
        if not grille:
            return result
        site = self.find_pointfixe_site_by_grille(grille["_id"])
        if not site:
            return result
        # Recharge le site complet (localités + etag + observateur détaillé)
        full = self.get_site_raw(site.get("_id"))
        result["site"] = full
        result["exists"] = True
        obs = full.get("observateur")
        obs_id = obs.get("_id") if isinstance(obs, dict) else obs
        result["owner"] = obs.get("pseudo") if isinstance(obs, dict) else ""
        try:
            result["is_mine"] = bool(obs_id) and obs_id == self.me().get("_id")
        except ApiError:
            result["is_mine"] = False
        pts = []
        for loc in full.get("localites") or []:
            coord = None
            for g in (loc.get("geometries") or {}).get("geometries", []):
                if g.get("type") == "Point" and len(g.get("coordinates") or []) >= 2:
                    c = g["coordinates"]   # Vigie-Chiro : [lat, lon] (non-standard)
                    coord = (float(c[0]), float(c[1]))
                    break
            pts.append({"nom": loc.get("nom"),
                        "lat": coord[0] if coord else None,
                        "lon": coord[1] if coord else None,
                        "representatif": loc.get("representatif")})
        result["points"] = pts
        return result

    # -- protocoles ---------------------------------------------------------

    def list_protocoles(self, mine_only: bool = False) -> list[dict]:
        path = "/moi/protocoles" if mine_only else "/protocoles"
        data = self._request("GET", path, params={"max_results": 50})
        if isinstance(data, dict):
            return data.get("_items") or []
        return []

    # -- participations -----------------------------------------------------

    def iter_participations(
        self,
        page_size: int = 50,
        params: dict | None = None,
        mine_only: bool = False,
    ) -> Iterator[dict]:
        path = "/moi/participations" if mine_only else "/participations"
        page = 1
        while True:
            p = {"max_results": page_size, "page": page}
            if params:
                p.update(params)
            data = self._request("GET", path, params=p)
            items = (data.get("_items") or []) if isinstance(data, dict) else []
            if not items:
                break
            for it in items:
                yield it
            meta = data.get("_meta", {}) if isinstance(data, dict) else {}
            if page * page_size >= (meta.get("total") or 0):
                break
            page += 1

    def fetch_all_pages(self, path: str, *, page_size: int = 99,
                        workers: int = 4,
                        params: dict | None = None,
                        on_progress=None, cancel=None) -> list[dict]:
        """Toutes les pages d'une liste, les suivantes en parallèle.

        La 1re page donne le total ; les autres sont demandées ``workers``
        à la fois. 1 500 nuits : 16 pages en 4 vagues au lieu de 30 pages
        l'une après l'autre. Ordre des éléments conservé. Une page en
        échec lève l'erreur (pas de liste tronquée sans le dire).

        ``on_progress(n_lus, total)`` : appelé sur le fil appelant après
        chaque page. ``cancel`` (``threading.Event``) : levé, les pages pas
        encore parties sont abandonnées et ``FetchCancelled`` est levée.
        """
        import math
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _cancelled() -> bool:
            return cancel is not None and getattr(
                cancel, "is_set", lambda: False)()

        def _page_once(n: int) -> list[dict]:
            p = {"max_results": page_size, "page": n}
            if params:
                p.update(params)
            data = self._request("GET", path, params=p)
            return (data.get("_items") or []) if isinstance(data, dict) else []

        def _page(n: int) -> list[dict]:
            # Une page en échec fait échouer toute la lecture (pas de liste
            # tronquée) : une seconde tentative, sauf jeton ou droits.
            try:
                return _page_once(n)
            except (TokenExpiredError, ForbiddenError, NotFoundError):
                raise
            except (NetworkError, ApiError):
                if _cancelled():
                    raise
                time.sleep(2.0)
                return _page_once(n)

        p1 = {"max_results": page_size, "page": 1}
        if params:
            p1.update(params)
        first = self._request("GET", path, params=p1)
        items = list((first.get("_items") or []) if isinstance(first, dict) else [])
        meta = (first.get("_meta") or {}) if isinstance(first, dict) else {}
        try:
            total = int(meta.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        if on_progress is not None:
            on_progress(len(items), max(total, len(items)))
        if len(items) < page_size or total <= len(items):
            return items
        n_pages = min(math.ceil(total / page_size), 500)
        if n_pages <= 1:
            return items
        if _cancelled():
            raise FetchCancelled("lecture annulée")
        pages: dict[int, list[dict]] = {}
        n_read = len(items)
        pool = ThreadPoolExecutor(max_workers=max(1, workers))
        try:
            futures = {pool.submit(_page, n): n for n in range(2, n_pages + 1)}
            for fut in as_completed(futures):
                chunk = fut.result()
                pages[futures[fut]] = chunk
                n_read += len(chunk)
                if on_progress is not None:
                    on_progress(n_read, total)
                if _cancelled():
                    for f in futures:
                        f.cancel()
                    raise FetchCancelled("lecture annulée")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        for n in range(2, n_pages + 1):
            items.extend(pages.get(n) or [])
        # Nuits ajoutées pendant la lecture : la dernière page était pleine,
        # on lit les suivantes jusqu'à une page incomplète.
        last = pages.get(n_pages) or []
        n = n_pages
        while len(last) >= page_size and n < 500 and not _cancelled():
            n += 1
            last = _page(n)
            items.extend(last)
            if on_progress is not None:
                on_progress(len(items), max(total, len(items)))
        return items

    def list_participations(self, page_size: int = 50, mine_only: bool = False) -> list[Participation]:
        return [Participation.from_api(d) for d in self.iter_participations(page_size=page_size, mine_only=mine_only)]

    def list_my_participations(self) -> list[Participation]:
        return self.list_participations(mine_only=True)

    def get_participation(self, participation_id: str) -> Participation:
        d = self._request("GET", f"/participations/{participation_id}")
        return Participation.from_api(d)

    def participation_status(self, participation_id: str) -> dict:
        """Raccourci : état du traitement Tadarida, et sa cause en cas d'échec.

        ``message`` : texte d'erreur du serveur quand l'état vaut ERREUR
        (dernière ligne utile de la trace), sinon None.
        """
        p = self.get_participation(participation_id)
        raw = getattr(p, "raw", None) or {}
        traitement = raw.get("traitement") if isinstance(raw, dict) else None
        return {
            "id": p.id,
            "etat": p.traitement_etat,
            "date": p.traitement_date.isoformat() if p.traitement_date else None,
            "has_bilan": p.bilan is not None,
            "message": treatment_error_summary(traitement),
        }

    def iter_site_participations(self, site_id: str,
                                 page_size: int = 99) -> Iterator[dict]:
        """Participations d'un carré, tous observateurs confondus.

        ``GET /sites/<id>/participations`` : quelques nuits par carré, au
        lieu de parcourir toutes celles du compte (16 pages pour 1 500
        nuits). La réponse ne contient pas le champ ``site``.
        """
        page = 1
        seen = 0
        while True:
            data = self._request(
                "GET", f"/sites/{site_id}/participations",
                params={"max_results": page_size, "page": page})
            items = (data or {}).get("_items") or []
            if not items:
                return
            for it in items:
                yield it
            seen += len(items)
            total = ((data or {}).get("_meta") or {}).get("total")
            if len(items) < page_size or (total and seen >= int(total)):
                return
            page += 1

    # -- données / observations --------------------------------------------

    def iter_donnees(
        self,
        participation_id: str,
        page_size: int = 99,  # le backend refuse max_results >= 100
        on_progress=None,
    ) -> Iterator[dict]:
        """
        Itère sur les 'données' d'une participation. Une 'donnée' = un fichier
        WAV avec ses observations (contacts Tadarida).

        Route : /participations/<id>/donnees (la route /donnees seule n'expose
        pas de filtrage par participation côté public).
        """
        page = 1
        seen = 0
        total = None
        while True:
            data = self._request(
                "GET", f"/participations/{participation_id}/donnees",
                params={"max_results": page_size, "page": page},
            )
            items = (data.get("_items") or []) if isinstance(data, dict) else []
            meta = data.get("_meta", {}) if isinstance(data, dict) else {}
            if total is None:
                total = meta.get("total") or 0
            for it in items:
                yield it
                seen += 1
                if on_progress is not None:
                    on_progress(seen, total)
            if not items or seen >= total:
                break
            page += 1

    def download_observations_as_xlsx(
        self,
        participation_id: str,
        dst: Path,
        on_progress=None,
    ) -> dict:
        """
        Produit un fichier .xlsx au format 'participation-<id>-observations.xlsx'
        identique à celui reçu par mail depuis le portail. Utilisable
        directement par ``cleanup.py``.

        Colonnes produites :
          nom du fichier · temps_debut · temps_fin · frequence_mediane ·
          tadarida_taxon · tadarida_probabilite · tadarida_taxon_autre ·
          observateur_taxon · observateur_probabilite ·
          validateur_taxon · validateur_probabilite

        Retourne un dict avec les stats (nb fichiers, nb contacts, path).
        """
        import openpyxl

        from safe_cells import xlsx_safe_row

        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)

        # Mode write_only : les lignes sont streamées sur disque plutôt que
        # gardées en RAM. Pour 10k contacts, RAM pic passe de ~220 MB à <20 MB.
        # L'API est légèrement différente : pas d'accès aléatoire aux cellules
        # mais on ne fait que ws.append() ici → OK.
        wb = openpyxl.Workbook(write_only=True)
        # 31 caractères au plus (limite d'Excel, sinon il propose de
        # « réparer » le classeur). Aucun lecteur ne cherche la feuille par
        # son nom : tous lisent la feuille active.
        ws = wb.create_sheet(title=f"participation-{participation_id[:17]}")
        headers = [
            "nom du fichier", "temps_debut", "temps_fin", "frequence_mediane",
            "tadarida_taxon", "tadarida_probabilite", "tadarida_taxon_autre",
            "observateur_taxon", "observateur_probabilite",
            "validateur_taxon", "validateur_probabilite",
        ]
        ws.append(headers)

        n_files = 0
        n_contacts = 0
        n_silent = 0
        # Mapping natif (sidecar) : pour chaque contact réellement écrit, on
        # mémorise l'identifiant serveur de la donnée + l'index NATIF 0-based de
        # l'observation dans donnee['observations'] (l'ordre exact qu'attend le
        # PATCH /donnees/<id>/observations/<index>). Sans ça, impossible de
        # renvoyer plus tard l'identification validée au bon endroit. On ajoute
        # nom_fichier, temps_debut, temps_fin et le code Tadarida pour un
        # ré-appariement robuste des lignes. Une observation n'a pas
        # d'identifiant propre sur le portail : seul l'index la désigne.
        entries: list[dict] = []
        # Titres de toutes les données, silencieuses comprises (#34) : un
        # WAV absent du tableur et de cette liste n'a jamais été reçu.
        titres: list[str] = []
        row = 1  # ligne 1 = en-têtes ; les contacts commencent à la ligne 2

        _short = _taxon_short

        for donnee in self.iter_donnees(participation_id, on_progress=on_progress):
            n_files += 1
            donnee_id = donnee.get("_id")
            titre = donnee.get("titre") or ""
            if titre:
                titres.append(titre)
            obs_list = donnee.get("observations") or []
            if not obs_list:
                n_silent += 1
                continue
            for obs_index, obs in enumerate(obs_list):
                n_contacts += 1
                row += 1
                entries.append({
                    "row": row,
                    "donnee_id": donnee_id,
                    "obs_index": obs_index,
                    "nom_fichier": titre,
                    "temps_debut": obs.get("temps_debut"),
                    "temps_fin": obs.get("temps_fin"),
                    "tadarida_taxon": _short(obs.get("tadarida_taxon")),
                })
                # tadarida_taxon_autre → "Code1:0.03, Code2:0.02, ..."
                autres_s = ""
                if obs.get("tadarida_taxon_autre"):
                    parts = []
                    for a in obs["tadarida_taxon_autre"]:
                        tx = _short(a.get("taxon"))
                        p = a.get("probabilite")
                        if tx is not None:
                            parts.append(f"{tx}:{p}" if p is not None else tx)
                    autres_s = ", ".join(parts)

                # Texte du portail qui commence par « = » : cellule texte,
                # même chaîne à la relecture (safe_cells).
                ws.append(xlsx_safe_row(ws, [
                    titre,
                    obs.get("temps_debut"),
                    obs.get("temps_fin"),
                    obs.get("frequence_mediane"),
                    _short(obs.get("tadarida_taxon")),
                    obs.get("tadarida_probabilite"),
                    autres_s,
                    _short(obs.get("observateur_taxon")),
                    obs.get("observateur_probabilite"),
                    _short(obs.get("validateur_taxon")),
                    obs.get("validateur_probabilite"),
                ]))

        tmp = dst.with_suffix(dst.suffix + ".tmp")
        wb.save(str(tmp))
        tmp.replace(dst)

        # Sidecar de synchro : l'xlsx reste bit-pour-bit identique au format mail
        # (aucune colonne ajoutée → zéro régression cleanup/validation) ; le
        # mapping serveur vit dans un fichier annexe <stem>.sync.json.
        sidecar = _sidecar_path(dst)
        _write_json_atomic(sidecar, {"schema": 1, "entries": entries, "sync": {},
                                     "titres": titres})

        return {
            "path": str(dst),
            "sidecar": str(sidecar),
            "n_files": n_files,
            "n_contacts": n_contacts,
            "n_silent_files": n_silent,
        }

    def push_observation(
        self,
        donnee_id: str,
        observation_index: int,
        observateur_taxon_id: str,
        observateur_probabilite: str,
        *,
        no_bilan: bool = True,
    ) -> dict:
        """Renvoie/confirme l'identification observateur d'UNE observation.

        ``PATCH /donnees/<id>/observations/<index>`` avec les DEUX champs
        obligatoires ensemble (sinon le backend renvoie 422). Idempotent
        (``$set`` MongoDB), aucun ETag/If-Match.

        ``observateur_taxon_id`` doit être un **ObjectId 24-hex** déjà résolu
        (cf. :meth:`resolve_taxon_id`). ``observateur_probabilite`` ∈
        ``OBSERVATEUR_PROBABILITES``.

        ``no_bilan=True`` (défaut) ajoute ``?no_bilan=true`` pour ne PAS relancer
        le bilan de la participation à chaque appel — en mode batch, le dernier
        appel se fait avec ``no_bilan=False`` pour déclencher le bilan une fois.

        N'envoie **JAMAIS** ``validateur_*`` (réservé rôles MNHN → 403).
        Lève ``ValidationError`` (422), ``ForbiddenError`` (403, pas
        propriétaire) ou ``NotFoundError`` (404, index hors bornes).
        """
        if observateur_probabilite not in OBSERVATEUR_PROBABILITES:
            raise ValueError(
                f"observateur_probabilite invalide : {observateur_probabilite!r} "
                f"(attendu {list(OBSERVATEUR_PROBABILITES)})")
        if not re.fullmatch(r"[0-9a-fA-F]{24}", observateur_taxon_id or ""):
            raise ValueError(
                f"observateur_taxon_id doit être un ObjectId 24-hex, "
                f"reçu {observateur_taxon_id!r}")
        params = {"no_bilan": "true"} if no_bilan else None
        return self._request(
            "PATCH",
            f"/donnees/{donnee_id}/observations/{observation_index}",
            json={
                "observateur_taxon": observateur_taxon_id,
                "observateur_probabilite": observateur_probabilite,
            },
            params=params,
            source="foreground",
        )

    # -- fichiers (download) -----------------------------------------------

    def get_file_url(self, file_id: str) -> str:
        """Retourne l'URL S3 signée pour télécharger le fichier."""
        d = self._request("GET", f"/fichiers/{file_id}/acces",
                          )  # « redirection=false » est lu comme vrai côté serveur
        if isinstance(d, dict) and "s3_signed_url" in d:
            return d["s3_signed_url"]
        raise ApiError(f"réponse inattendue pour /fichiers/{file_id}/acces : {d!r}")

    def list_participation_files(self, participation_id: str,
                                 progress=None) -> list[str]:
        """Retourne la liste des **noms** (``titre``) des fichiers WAV déjà
        uploadés pour une participation donnée.

        Permet la reprise d'upload : si un batch a été interrompu (PC éteint,
        crash, fermeture forcée), un nouvel "Upload + Tadarida" relancé sur la
        même session détecte ces fichiers et ne renvoie que les manquants.

        Stratégie :
          1. ``GET /fichiers?where={"lien_participation":"<id>"}`` — paginé
             avec ``max_results=99`` (**jamais ≥ 100** : le backend Eve refuse).
          2. Si ce champ n'est pas le bon, essai ``participation``.
          3. Fallback : titres via ``/participations/<id>/donnees`` (mêmes
             noms de fichiers que le tableur d'observations).
          4. Si vraiment rien → ``[]`` (reprise = re-upload complet).

        Lève ``NetworkError`` / ``TokenExpiredError`` (pas d'avalement silencieux
        en liste vide) pour que le repair puisse marquer ``listing_ok=False``.
        """
        import json
        # Le backend refuse max_results >= 100 (voir iter_donnees).
        page_size = 99
        last_api_error: Exception | None = None

        # 0. Route du backend qui liste les WAV liés à la participation,
        # AVANT l'analyse Tadarida (``/donnees`` n'existe qu'après).
        # ``GET /fichiers`` n'est pas une route de liste côté serveur.
        try:
            return self._list_wav_titles_via_pieces_jointes(
                participation_id, progress=progress, page_size=page_size)
        except TokenExpiredError:
            raise
        except NetworkError:
            raise
        except ApiError as e:
            # Seule une route absente (404, 405 : serveur plus ancien) passe
            # à l'ancienne chaîne, lente et qui rend des titres sans
            # « .wav ». Un refus ou une panne remonte tel quel.
            if not (isinstance(e, NotFoundError)
                    or str(e).startswith("HTTP 405")):
                raise
            last_api_error = e

        for where_field in ("lien_participation", "participation"):
            try:
                page = 1
                names: list[str] = []
                while page <= 500:
                    if progress is not None:
                        try:
                            progress(len(names), 0, f"portail, page {page}")
                        except Exception:
                            pass
                    params = {
                        "where": json.dumps({where_field: participation_id}),
                        "max_results": page_size, "page": page,
                    }
                    resp = self._request("GET", "/fichiers", params=params,
                                          source="background")
                    items = (resp or {}).get("_items") or []
                    if not items:
                        break
                    for it in items:
                        name = it.get("titre") or it.get("nom") \
                            or it.get("filename")
                        if name:
                            names.append(str(name))
                    meta = (resp or {}).get("_meta") or {}
                    if progress is not None:
                        try:
                            total_meta = int(meta.get("total") or 0)
                            progress(len(names), total_meta or len(names),
                                     f"portail, page {page}")
                        except Exception:
                            pass
                    if fichiers_listing_page_done(
                            n_page_items=len(items),
                            n_names_so_far=len(names),
                            meta_total=meta.get("total"),
                            page_size=page_size,
                    ):
                        break
                    page += 1
                if names:
                    return names
                # Champ accepté mais 0 fichier → ne pas essayer d'autres
                # noms de champs (évite un double parcours vide).
                # On tentera le fallback donnees ci-dessous.
                break
            except TokenExpiredError:
                raise
            except NetworkError:
                raise
            except ApiError as e:
                # Schéma / filtre invalide → essayer le champ suivant
                last_api_error = e
                continue

        # Fallback robuste : les « données » portent le titre WAV et sont
        # listables même si le filtre /fichiers échoue.
        try:
            names_d = self._list_file_titles_via_donnees(participation_id)
            if names_d:
                return names_d
        except TokenExpiredError:
            raise
        except NetworkError:
            raise
        except Exception:
            pass

        # Vraiment 0 fichier (ou listing inaccessible) — [] pour la reprise
        # d'upload complète. last_api_error conservé pour debug éventuel.
        _ = last_api_error
        return []

    def _list_wav_titles_via_pieces_jointes(self, participation_id: str, *,
                                            progress=None,
                                            page_size: int = 99) -> list[str]:
        """Titres des WAV envoyés (``pieces_jointes?wav=true``, disponibles).

        Un fichier dont l'envoi n'a pas été finalisé (``disponible`` faux)
        n'est pas compté : il sera renvoyé. Ne passer que ``wav=true`` :
        côté serveur, une valeur fausse part dans une branche erronée.
        """
        names: list[str] = []
        seen: set[str] = set()
        page = 1
        while page <= 500:
            resp = self._request(
                "GET", f"/participations/{participation_id}/pieces_jointes",
                params={"wav": "true", "max_results": page_size, "page": page},
                source="background")
            items = (resp or {}).get("_items") or []
            for it in items:
                name = it.get("titre")
                if name and it.get("disponible", True) and name not in seen:
                    seen.add(name)
                    names.append(str(name))
            meta = (resp or {}).get("_meta") or {}
            if progress is not None:
                try:
                    progress(len(names), int(meta.get("total") or 0) or len(names),
                             f"portail, page {page}")
                except Exception:
                    pass
            if not items or len(items) < page_size:
                break
            total = meta.get("total")
            if total and page * page_size >= int(total):
                break
            page += 1
        return names

    def _list_file_titles_via_donnees(self, participation_id: str) -> list[str]:
        """Titres WAV via ``/participations/<id>/donnees`` (fallback listing)."""
        names: list[str] = []
        seen: set[str] = set()
        for d in self.iter_donnees(participation_id):
            titre = d.get("titre") or d.get("nom") or ""
            if titre and titre not in seen:
                seen.add(str(titre))
                names.append(str(titre))
        return names

    # -- WRITE : modification de sites -------------------------------------

    def update_site_localites(
        self,
        site_id: str,
        localites: list[dict],
        etag: str | None = None,
    ) -> dict:
        """
        PUT /sites/<id>/localites — remplace la liste des localités du site.

        ``localites`` : liste de dicts de la forme ::

            {"nom": "Z1",
             "geometries": {
                 "type": "GeometryCollection",
                 "geometries": [
                     {"type": "Point",
                      "coordinates": [lat, lon]}
                 ]
             },
             "representatif": false,
             "habitats": [...]}         # optionnel, dates en RFC 1123

        Un champ hors du schéma serveur (``sites.py``) est refusé (422).

        Si ``etag`` est fourni, il part en ``If-Match``, mais le serveur
        l'ignore sur cette route (``set_localite`` ne le lit pas) : ce n'est
        pas une protection contre deux écritures simultanées. Le dernier
        qui écrit gagne. ``add_localite`` relit donc le site après le PUT.
        """
        headers = {}
        if etag:
            headers["If-Match"] = etag
        return self._request(
            "PUT", f"/sites/{site_id}/localites",
            json={"localites": localites},
            headers=headers or None,
        )

    @staticmethod
    def _localites_for_put(localites: list[dict]) -> list[dict]:
        """Localités relues par GET, prêtes à repartir dans le PUT.

        Le GET renvoie ``habitats[].date`` en ISO 8601 (encodeur JSON du
        serveur), mais le PUT revalide chaque localité et n'accepte une date
        qu'en RFC 1123 (``DATE_FORMAT`` du serveur) : sans conversion, un
        carré dont un point a des habitats refusait tout nouveau point (422).

        Seule cette date change, en UTC et en anglais quelle que soit la
        locale du poste. Rien n'est retiré : le serveur ôte à la lecture
        tout champ hors schéma, le GET ne renvoie donc aucun champ que le
        PUT refuserait comme inconnu. La liste lue n'est pas modifiée.
        """
        from datetime import timezone

        def _rfc1123(value: str) -> str:
            try:
                dt = datetime.fromisoformat(value)
            except ValueError:
                return value        # déjà en RFC 1123, ou inconnu : inchangé
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return _to_rfc1123(dt)

        out: list[dict] = []
        for loc in localites:
            if not isinstance(loc, dict) or not isinstance(loc.get("habitats"), list):
                out.append(loc)
                continue
            habitats = []
            for hab in loc["habitats"]:
                if isinstance(hab, dict) and isinstance(hab.get("date"), str):
                    hab = {**hab, "date": _rfc1123(hab["date"])}
                habitats.append(hab)
            out.append({**loc, "habitats": habitats})
        return out

    def add_localite(
        self,
        site_id: str,
        nom: str,
        lat: float,
        lon: float,
        *,
        representatif: bool = False,
    ) -> dict:
        """
        Ajoute une nouvelle localité au site.

        Relit les localités existantes juste avant l'écriture, ajoute la
        nouvelle, et fait un PUT avec la liste complète (contrat de
        l'endpoint).

        Le serveur ignore ``If-Match`` sur cette route : deux ajouts
        simultanés sur le même carré font perdre un point, sans erreur.
        Après le PUT, le site est donc relu : le nouveau point (nom et
        coordonnées) et tous les points lus avant doivent y être, sinon
        ``ApiError``.

        Lève ``ValueError`` si ``nom`` existe déjà dans le site.
        """
        site = self._request("GET", f"/sites/{site_id}")
        existing = list(site.get("localites") or [])
        for loc in existing:
            if (loc.get("nom") or "").strip().upper() == nom.strip().upper():
                raise ValueError(
                    f"le point '{nom}' existe déjà dans ce site")

        new_loc = {
            "nom": nom,
            "geometries": {
                "type": "GeometryCollection",
                "geometries": [{
                    "type": "Point",
                    # Vigie-Chiro stocke [lat, lon] (ordre observé en lecture)
                    "coordinates": [lat, lon],
                }],
            },
            "representatif": bool(representatif),
        }
        etag = site.get("_etag")
        result = self.update_site_localites(
            site_id, self._localites_for_put(existing) + [new_loc], etag=etag)

        # Relecture : un autre poste a pu écrire entre notre lecture et
        # notre PUT, ou juste après (le dernier qui écrit gagne).
        try:
            after = self._request("GET", f"/sites/{site_id}")
        except ApiError as e:
            raise ApiError(
                f"point {nom} envoyé, mais le carré n'a pas pu être relu "
                f"({e}) : vérifier les points du carré avant de recommencer"
            ) from e

        def _key(loc) -> str:
            return (str(loc.get("nom") or "").strip().upper()
                    if isinstance(loc, dict) else "")

        def _at_sent_place(loc: dict) -> bool:
            geoms = loc.get("geometries")
            points = geoms.get("geometries") if isinstance(geoms, dict) else None
            for g in points or []:
                c = g.get("coordinates") if isinstance(g, dict) else None
                try:
                    return (abs(float(c[0]) - float(lat)) < 1e-7
                            and abs(float(c[1]) - float(lon)) < 1e-7)
                except (TypeError, ValueError, IndexError):
                    return False
            return False

        found = {_key(loc): loc for loc in (after.get("localites") or [])
                 if _key(loc)}
        lost = [str(loc.get("nom")).strip() for loc in existing
                if _key(loc) and _key(loc) not in found]
        mine = found.get(nom.strip().upper())
        problems = []
        if mine is None:
            problems.append(f"point {nom} absent")
        elif not _at_sent_place(mine):
            problems.append(f"point {nom} à d'autres coordonnées")
        if lost:
            problems.append("points disparus : " + ", ".join(lost))
        if problems:
            raise ApiError(
                "un autre ajout a eu lieu en même temps sur ce carré : "
                "vérifier les points du carré (" + " ; ".join(problems) + ")")
        return result

    def create_pointfixe_site(self, grille_id: str,
                              *, commentaire: str | None = None) -> dict:
        """POST /sites — crée le carré Point Fixe rattaché à cette cellule.

        Le serveur génère automatiquement le titre (« Vigiechiro - Point
        Fixe-<numero> ») et fixe l'observateur (= utilisateur courant). On
        n'envoie donc que ``protocole`` + ``grille_stoc``.

        ATTENTION : écriture dans la base nationale, irréversible côté
        Observateur (suppression réservée aux administrateurs). L'appelant
        DOIT avoir confirmé avec l'utilisateur, et vérifié que le carré
        n'existe pas déjà (titre unique → un doublon serait refusé).
        """
        payload = {"protocole": self.point_fixe_protocole_id(),
                   "grille_stoc": grille_id}
        if commentaire:
            payload["commentaire"] = commentaire
        return self._request("POST", "/sites", json=payload, source="foreground",
                             retry_ambiguous=False)

    # -- WRITE : création / upload (v1c) -----------------------------------

    def create_participation(
        self,
        site_id: str,
        *,
        date_debut: datetime,
        date_fin: datetime,
        point: str,
        meteo: dict | None = None,
        configuration: dict | None = None,
        commentaire: str | None = None,
    ) -> dict:
        """
        POST /sites/<site_id>/participations — crée une participation vide
        (sans fichiers). Le traitement Tadarida n'est PAS lancé à ce stade.

        Args:
          site_id          : ObjectId du site Vigie-Chiro (ex '66ab2f58e4f...')
          date_debut       : datetime de pose du boîtier
          date_fin         : datetime de relève
          point            : code du point dans le site (ex 'Z1')
          meteo            : {temperature_debut, temperature_fin, vent, couverture}
                             vent ∈ {'NUL','FAIBLE','MOYEN','FORT'}
                             couverture ∈ {'0-25','25-50','50-75','75-100'}
          configuration    : {detecteur_enregistreur_type, micro0_hauteur, ...}
          commentaire      : note libre

        Returns: dict (réponse API avec _id de la nouvelle participation)
        """
        # IMPORTANT : l'API Eve de Vigie-Chiro attend les dates au format
        # RFC 1123 ("Wed, 19 May 2026 19:00:00 GMT"), pas en ISO 8601.
        # Avec de l'ISO, le serveur renvoie HTTP 422 :
        #   "date_debut: must be of datetime type"
        # Voir Eve docs : app.config['DATE_FORMAT'] = '%a, %d %b %Y %H:%M:%S GMT'
        # On considère le datetime saisi comme exprimé en heure locale et on
        # l'envoie tel quel avec le marqueur GMT (le serveur stocke en UTC
        # mais retransmet en RFC 1123 — cohérent avec ce que fait le
        # frontend JS officiel).
        payload: dict[str, Any] = {
            "date_debut": _to_rfc1123(date_debut),
            "date_fin": _to_rfc1123(date_fin),
            "point": point,
        }
        if meteo:
            payload["meteo"] = _validated_meteo(meteo)
        if configuration:
            payload["configuration"] = configuration
        if commentaire:
            payload["commentaire"] = commentaire
        return self._request("POST", f"/sites/{site_id}/participations",
                             json=payload, retry_ambiguous=False)

    def edit_participation(
        self,
        participation_id: str,
        *,
        date_debut: datetime | None = None,
        date_fin: datetime | None = None,
        point: str | None = None,
        meteo: dict | None = None,
        configuration: dict | None = None,
        commentaire: str | None = None,
    ) -> dict:
        """PATCH /participations/<id> : meteo, matériel, dates déjà saisis."""
        payload: dict[str, Any] = {}
        if date_debut is not None:
            payload["date_debut"] = _to_rfc1123(date_debut)
        if date_fin is not None:
            payload["date_fin"] = _to_rfc1123(date_fin)
        if point:
            payload["point"] = point
        if meteo:
            payload["meteo"] = _validated_meteo(meteo)
        if configuration:
            payload["configuration"] = configuration
        if commentaire is not None:
            payload["commentaire"] = commentaire
        if not payload:
            return {}
        return self._request(
            "PATCH", f"/participations/{participation_id}", json=payload)

    def upload_wav(
        self,
        participation_id: str,
        path: Path,
        on_progress=None,
        multipart_threshold: int = 5 * 1024 * 1024,
    ) -> dict:
        """
        Upload d'un WAV vers Vigie-Chiro.

        Workflow (d'après issue #34 + fichiers.py) :
          1. POST /fichiers        → crée l'entrée + URL S3 signée
          2. PUT vers S3 (signée)  → upload binaire (single part ou multipart)
          3. POST /fichiers/<id>   → finalise

        Pour les fichiers <= ``multipart_threshold`` (5 MB par défaut) on fait
        un upload single-part (plus simple, plus rapide). Au-delà on bascule
        en multipart.

        Retourne le dict fichier final (avec _id, _etag, titre).
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        size = path.stat().st_size
        use_multipart = size > multipart_threshold

        # 1. création de l'entrée
        body = {
            "titre": path.name,
            "multipart": use_multipart,
            "lien_participation": participation_id,
        }
        try:
            meta = self._request("POST", "/fichiers", json=body)
        except ApiError as e:
            if is_upload_already_done_error(e):
                # Fiche déjà finalisée (retry après coupure, listing /fichiers
                # 403, etc.). Ne pas re-PUT. L'appelant peut lancer Tadarida.
                return {
                    "_id": None,
                    "titre": path.name,
                    "size": size,
                    "multipart": use_multipart,
                    "already_done": True,
                }
            raise
        file_id = meta.get("_id") or meta.get("id")
        if not file_id:
            shown = {k: v for k, v in meta.items() if k != "s3_signed_url"}
            raise ApiError(f"réponse POST /fichiers sans _id : {shown}")

        if not use_multipart:
            # 2. upload single-part
            url = meta.get("s3_signed_url")
            if not url:
                raise ApiError(f"s3_signed_url manquante dans réponse : {meta}")
            self._put_single_s3(url, path, on_progress=on_progress)
            # 3. finalisation
            self._finalise_upload(file_id, {})
        else:
            # Multipart : on découpe en chunks de multipart_threshold
            self._upload_multipart(file_id, path, chunk_size=multipart_threshold,
                                   on_progress=on_progress)

        return {"_id": file_id, "titre": path.name, "size": size,
                "multipart": use_multipart}

    def _finalise_upload(self, file_id: str, body: dict) -> None:
        """``POST /fichiers/<id>`` : la fiche devient ``disponible``.

        Relancée après une réponse perdue, la finalisation reçoit 409
        « upload is already done » : la première est passée, la fiche est
        finalisée. C'est un succès, pas un fichier à renvoyer.
        """
        try:
            self._request("POST", f"/fichiers/{file_id}", json=body)
        except ApiError as e:
            if not is_upload_already_done_error(e):
                raise

    def probe_titre_registered(self, participation_id: str, titre: str) -> str:
        """Sonde si un nom WAV est déjà enregistré sur la participation.

        POST /fichiers **sans** PUT S3 :
          - ``registered`` : HTTP 409 ``upload is already done``
          - ``absent``     : création OK, la fiche sonde est **supprimée**
          - ``unknown``    : 401/403/422/réseau, on ne conclut pas

        Sert à Vérifier/Réparer quand ``GET /fichiers`` est en 403 (S3
        AccessDenied) et que ``/donnees`` est encore vide (Tadarida jamais
        lancée).
        """
        try:
            meta = self._request(
                "POST", "/fichiers",
                json={
                    "titre": titre,
                    "multipart": False,
                    "lien_participation": participation_id,
                },
            )
        except ApiError as e:
            if is_upload_already_done_error(e):
                return "registered"
            return "unknown"
        except Exception:
            return "unknown"
        file_id = None
        if isinstance(meta, dict):
            file_id = meta.get("_id") or meta.get("id")
        if file_id:
            try:
                self._request("DELETE", f"/fichiers/{file_id}")
            except Exception:
                pass
            return "absent"
        return "unknown"

    def _put_single_s3(self, signed_url: str, path: Path, on_progress=None,
                        max_retries: int = 3) -> None:
        """PUT binaire vers URL S3 signée, avec retry sur erreur réseau/5xx.

        Le body est relu DEPUIS LE DÉBUT à chaque tentative (un reader streamé
        consommé ne peut pas être rejoué — on ré-ouvre le fichier).
        """
        import time as _time
        size = path.stat().st_size
        last_err = None
        for attempt in range(max_retries):
            uploaded = 0

            class _Reader:
                def __init__(self, p):
                    self._f = p.open("rb")
                def read(self, n=-1):
                    chunk = self._f.read(n if n > 0 else 65536)
                    nonlocal uploaded
                    uploaded += len(chunk)
                    if on_progress is not None:
                        on_progress(uploaded, size)
                    return chunk
                def __len__(self):
                    return size
                def close(self):
                    self._f.close()

            reader = _Reader(path)
            try:
                resp = requests.put(
                    signed_url, data=reader, timeout=self.timeout * 10,
                    headers={"Content-Length": str(size),
                             "Content-Type": "audio/wav"})
                if resp.status_code in (200, 201):
                    return  # succès
                # 4xx (URL expirée/refusée) : inutile de retry
                if 400 <= resp.status_code < 500:
                    code = _s3_error_code(resp.text)
                    raise ApiError(
                        f"upload S3 refusé (HTTP {resp.status_code})"
                        + (f" : {code}" if code else ""))
                last_err = ApiError(f"upload S3 HTTP {resp.status_code}")
            except (requests.RequestException,) as e:
                last_err = e
            finally:
                reader.close()
            # Backoff avant retry
            if attempt < max_retries - 1:
                _time.sleep(1.5 * (attempt + 1))
        raise ApiError(f"upload S3 échoué après {max_retries} tentatives : "
                       f"{_s3_error_text(last_err, signed_url)}")

    def _upload_multipart(self, file_id: str, path: Path, chunk_size: int,
                          on_progress=None) -> None:
        """Upload multipart S3 : un PUT par part, puis POST finalize avec etags.

        En cas d'échec d'une part, on tente d'abandonner proprement l'upload
        multipart côté serveur (DELETE) pour ne pas laisser de parts orphelines,
        puis on propage l'erreur. La part elle-même est retryée 3× avant
        d'abandonner.
        """
        import time as _time
        size = path.stat().st_size
        parts: list[dict] = []
        uploaded = 0
        try:
            with path.open("rb") as f:
                part_number = 1
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    resp = self._request("PUT", f"/fichiers/{file_id}/multipart",
                                         json={"part_number": part_number})
                    url = resp.get("s3_signed_url")
                    if not url:
                        raise ApiError(
                            f"s3_signed_url manquante pour part {part_number}")
                    # Upload de la part avec retry
                    etag = None
                    last_err = None
                    for attempt in range(3):
                        try:
                            r = requests.put(
                                url, data=chunk, timeout=self.timeout * 5,
                                headers={"Content-Length": str(len(chunk))})
                            if r.status_code in (200, 201):
                                etag = r.headers.get("ETag", "").strip('"')
                                break
                            if 400 <= r.status_code < 500:
                                raise ApiError(
                                    f"part {part_number} refusée HTTP {r.status_code}")
                            last_err = ApiError(
                                f"part {part_number} HTTP {r.status_code}")
                        except requests.RequestException as e:
                            last_err = e
                        if attempt < 2:
                            _time.sleep(1.5 * (attempt + 1))
                    if etag is None:
                        raise ApiError(
                            f"upload part {part_number} échoué après 3 tentatives : "
                            f"{_s3_error_text(last_err, url)}")
                    parts.append({"part_number": part_number, "etag": etag})
                    uploaded += len(chunk)
                    if on_progress is not None:
                        on_progress(uploaded, size)
                    part_number += 1
            # Finalisation
            self._finalise_upload(file_id, {"parts": parts})
        except Exception:
            # Abandon de l'upload multipart pour ne pas laisser de parts
            # orphelines côté serveur (best-effort, ne masque pas l'erreur).
            try:
                self._request("DELETE", f"/fichiers/{file_id}")
            except Exception:
                pass
            raise

    def trigger_compute(self, participation_id: str) -> dict:
        """Lance le traitement Tadarida côté serveur.
        POST /participations/<id>/compute."""
        return self._request("POST", f"/participations/{participation_id}/compute",
                             retry_ambiguous=False)

    def wait_for_completion(
        self,
        participation_id: str,
        poll_interval: int = 60,
        max_wait: int = 3 * 3600,
        on_poll=None,
    ) -> str:
        """
        Bloque jusqu'à ce que l'état du traitement soit 'TERMINE' (ou 'FINI'),
        ou jusqu'à ``max_wait`` secondes.

        Chaque poll utilise source=background → pas de retry agressif.
        Si l'API tousse temporairement, on attend juste le prochain poll
        plutôt que d'amplifier la cascade.

        Retourne l'état final. Lève TimeoutError si dépasse max_wait.
        """
        elapsed = 0
        etat = ""
        while elapsed < max_wait:
            try:
                d = self._request("GET", f"/participations/{participation_id}",
                                    source="background")
                traitement = (d.get("traitement") or {}) if isinstance(d, dict) else {}
                etat = traitement.get("etat") or ""
                self.last_treatment_message = treatment_error_summary(traitement)
            except TokenExpiredError:
                # Token expiré : propager immédiatement, ne pas boucler 3h.
                # L'utilisateur doit re-saisir son token avant de reprendre.
                raise
            except NetworkError:
                etat = "(poll network error)"
            except ApiError:
                etat = "(poll api error)"
            if on_poll is not None:
                on_poll(etat, elapsed)
            if etat in ("TERMINE", "FINI", "ERROR", "ERREUR"):
                return etat
            time.sleep(poll_interval)
            elapsed += poll_interval
        raise TimeoutError(
            f"traitement toujours pas terminé après {max_wait}s "
            f"(dernier état : {etat!r})"
        )

    def download_file(self, file_id: str, dst: Path, chunk_size: int = 1 << 16) -> Path:
        """Télécharge un fichier via l'URL signée, streaming sur disque."""
        url = self.get_file_url(file_id)
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".part")
        try:
            with requests.get(url, stream=True, timeout=self.timeout) as r:
                r.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in r.iter_content(chunk_size):
                        if chunk:
                            f.write(chunk)
            tmp.replace(dst)
        except requests.RequestException as e:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            # « from None » : la trace ne recopie pas l'exception d'origine
            # (et son URL signée).
            raise NetworkError(
                f"échec téléchargement {file_id} : {_s3_error_text(e, url)}"
            ) from None
        return dst


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _load_token_from_args_or_storage(arg_token: str | None) -> str:
    if arg_token:
        # Déprécié : exposé dans l'historique shell / la liste des process.
        from credentials import prompt_token
        return prompt_token(arg_token)
    from credentials import load_token
    tok = load_token()
    if not tok:
        raise SystemExit(
            "❌ aucun token enregistré. Enregistre-le (saisie masquée) avec :\n"
            "   python vigiechiro_api.py save-token\n"
            "ou via la variable d'environnement VIGIECHIRO_TOKEN."
        )
    return tok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--token", help="token Vigie-Chiro (sinon chargé depuis le stockage)")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)

    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ping", help="valide le token")
    sub.add_parser("me", help="infos utilisateur")
    p_sites = sub.add_parser("sites", help="liste des sites")
    p_sites.add_argument("--mine", action="store_true", help="uniquement mes sites")

    p_site = sub.add_parser("site", help="détail d'un site")
    p_site.add_argument("id")

    p_proto = sub.add_parser("protocoles", help="liste des protocoles")
    p_proto.add_argument("--mine", action="store_true")

    p_parts = sub.add_parser("participations", help="liste des participations")
    p_parts.add_argument("--mine", action="store_true")

    p_part = sub.add_parser("participation", help="détail d'une participation")
    p_part.add_argument("id")

    p_obs = sub.add_parser("observations", help="télécharge les observations d'une participation en xlsx")
    p_obs.add_argument("id")
    p_obs.add_argument("--out", type=Path, default=None,
                       help="chemin de sortie (défaut : participation-<id>-observations.xlsx dans le dossier courant)")

    p_save = sub.add_parser(
        "save-token",
        help="enregistre un token dans le stockage sécurisé (saisie masquée)")
    p_save.add_argument(
        "token", nargs="?", default=None,
        help="DÉPRÉCIÉ. Laisse vide : le token sera demandé en saisie masquée "
             "(ou via un pipe / la variable VIGIECHIRO_TOKEN). Le passer ici "
             "l'expose dans l'historique du shell.")

    sub.add_parser("delete-token", help="efface le token du stockage sécurisé")
    sub.add_parser("storage", help="affiche le backend de stockage utilisé")

    p_carre = sub.add_parser(
        "resolve-carre",
        help="résout le carré Point Fixe d'un point GPS (lecture seule)")
    p_carre.add_argument("lat", type=float)
    p_carre.add_argument("lon", type=float)

    args = ap.parse_args()

    # Commandes qui ne nécessitent pas de client
    if args.cmd == "save-token":
        from credentials import prompt_token, save_token
        backend = save_token(prompt_token(args.token))
        print(f"✓ token enregistré ({backend})")
        return 0
    if args.cmd == "delete-token":
        from credentials import delete_token
        ok = delete_token()
        print("✓ token effacé" if ok else "(aucun token trouvé)")
        return 0
    if args.cmd == "storage":
        from credentials import storage_backend
        print(f"Backend : {storage_backend()}")
        return 0

    token = _load_token_from_args_or_storage(args.token)
    try:
        client = VigieChiroClient(token, base_url=args.base_url)
    except (ValueError, ImportError) as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2

    try:
        if args.cmd == "ping":
            ok = client.ping()
            print("✓ token valide" if ok else "✗ token invalide / expiré")
            return 0 if ok else 1

        if args.cmd == "me":
            import json as _json
            print(_json.dumps(client.me(), indent=2, ensure_ascii=False, default=str))
            return 0

        if args.cmd == "sites":
            n = 0
            for s in client.list_sites(mine_only=getattr(args, "mine", False)):
                n += 1
                pts = len(s.localites)
                print(f"  {s.id}  num={s.numero or '?':<8}  {pts} point(s)  "
                      f"proto={s.protocole_id}")
            print(f"\nTotal : {n} site(s)")
            return 0

        if args.cmd == "site":
            s = client.get_site(args.id)
            import json as _json
            print(_json.dumps(s.raw, indent=2, ensure_ascii=False, default=str))
            return 0

        if args.cmd == "resolve-carre":
            r = client.resolve_carre(args.lat, args.lon)
            g = r["grille"]
            if not g:
                print("Aucune cellule de grille STOC à cet endroit.")
                return 0
            print(f"Carré n°{g['numero']}  (centre à {g['distance_m']:.0f} m du point)")
            if r["exists"]:
                print(f"  → existe déjà · propriétaire : {r['owner'] or '?'} "
                      f"· à toi : {r['is_mine']}")
                pts = ", ".join(p["nom"] for p in r["points"]) or "(aucun)"
                print(f"  → {len(r['points'])} point(s) : {pts}")
            else:
                print("  → n'existe pas encore (créable)")
            return 0

        if args.cmd == "protocoles":
            for p in client.list_protocoles(mine_only=getattr(args, "mine", False)):
                print(f"  {p.get('_id')}  {p.get('titre') or p.get('nom')}")
            return 0

        if args.cmd == "participations":
            n = 0
            for p in client.list_participations(mine_only=getattr(args, "mine", False)):
                n += 1
                dd = p.date_debut.strftime("%Y-%m-%d") if p.date_debut else "?"
                print(f"  {p.id}  {dd}  site={p.site_id}  "
                      f"point={p.point}  état={p.traitement_etat}")
            print(f"\nTotal : {n} participation(s)")
            return 0

        if args.cmd == "participation":
            p = client.get_participation(args.id)
            import json as _json
            print(_json.dumps(p.raw, indent=2, ensure_ascii=False, default=str))
            return 0

        if args.cmd == "observations":
            out = args.out or Path.cwd() / f"participation-{args.id}-observations.xlsx"

            last_print = [0]
            def _progress(seen, total):
                import time as _t
                now = _t.monotonic()
                if now - last_print[0] > 0.5 or seen == total:
                    last_print[0] = now
                    pct = (seen / total * 100) if total else 0
                    print(f"\r  progress : {seen}/{total} fichiers ({pct:.1f}%)", end="", flush=True)

            print(f"Téléchargement → {out}")
            res = client.download_observations_as_xlsx(args.id, out, on_progress=_progress)
            print(f"\n✓ {res['n_files']} fichiers parsés  ·  {res['n_contacts']} contacts écrits  "
                  f"·  {res['n_silent_files']} silencieux")
            print(f"✓ {res['path']}")
            return 0
    except TokenExpiredError as e:
        print(f"❌ {e}\nRelance : se reconnecter au portail et refaire 'save-token'.", file=sys.stderr)
        return 2
    except NetworkError as e:
        print(f"❌ réseau : {e}", file=sys.stderr)
        return 3
    except ApiError as e:
        print(f"❌ API : {e}", file=sys.stderr)
        return 4

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
