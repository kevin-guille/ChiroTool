"""
tests/fake_portal.py : portail Vigie-Chiro simulé pour les tests de bout en bout.

Serveur HTTP local (127.0.0.1, port libre, un fil par requête) avec un état
en mémoire. Il sert les routes que ``vigiechiro_api.VigieChiroClient``
appelle vraiment, et les envois S3 (simple et en plusieurs parts) dont il
donne lui-même les URL signées. Le vrai client HTTP du projet lui parle :
rien n'est simulé côté ChiroTool.

Comportements repris du serveur public (Scille/vigiechiro-api) :

- authentification HTTP Basic, nom d'utilisateur = jeton (401 sinon) ;
- pagination Eve : ``_items`` et ``_meta.total``, au plus 100 par page
  (422 au delà) ;
- dates attendues en RFC 1123 à l'écriture (422 en ISO 8601), rendues en
  ISO 8601 à la lecture ; relations rendues développées (``expend``) ;
- ``POST /fichiers`` : nom de WAV Point Fixe contrôlé, fiche reprise tant
  qu'elle n'est pas finalisée, 409 « upload is already done » ensuite ;
- ``POST /participations/<id>/compute`` : propriétaire seulement, 400 si
  un traitement est déjà planifié ou en cours ; le traitement supprime
  toutes les données de la participation puis les recrée avec de nouveaux
  identifiants (``reset_pjs_state``) ;
- ``DELETE /participations/<id>`` : administrateur seulement ;
- ``PATCH /donnees/<id>/observations/<n>`` : 404 sur une donnée supprimée
  ou un index hors bornes, 403 hors propriétaire, deux champs ensemble ;
- ``PUT /sites/<id>/localites`` : liste remplacée, ``If-Match`` relevé
  mais ignoré (comme le vrai serveur), dates d'habitat en RFC 1123.

Le traitement Tadarida est simulé : chaque WAV finalisé devient une
donnée, avec les observations que le test a prévues pour son nom
(``portal.tadarida``). Les fautes (coupure, code d'erreur, réponse
perdue, jeton qui expire) s'injectent avec ``portal.fail(...)``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

PF_PROTOCOLE_ID = "54bd090f1d41c8103bad6252"
OTHER_PROTOCOLE_ID = "54bd090f1d41c8103bad6253"
API_PREFIX = "/api/v1"
RFC1123 = "%a, %d %b %Y %H:%M:%S GMT"
WAV_MIMES = ("audio/wav", "audio/x-wav")

# validate_donnee_name (resources/donnees.py), branche Point Fixe.
_PF_NAME_RE = re.compile(
    r"^Car.+-[0-9]{4}-Pass[0-9]{1,2}-(([A-H][12])|(Z[1-9][0-9]*))-.*"
    r"[0-9]{8}_[0-9]{6}_[0-9]{3}$")
_TITRE_RE = re.compile(r"^[a-zA-Z0-9_\-.]+$")
_OID = r"(?P<id>[0-9a-f]{24})"
DROP = object()


class Abort(Exception):
    """Réponse d'erreur au format du serveur : ``{"_errors": ...}``."""

    def __init__(self, status: int, errors: Any = None):
        super().__init__(status, errors)
        self.status = status
        self.errors = errors


@dataclass
class Fault:
    """Faute injectée sur les requêtes qui correspondent.

    ``skip`` : requêtes concernées laissées passer d'abord. ``times`` :
    nombre de déclenchements. ``status`` : code renvoyé sans traiter.
    ``drop`` : connexion fermée sans réponse, avant traitement.
    ``lost_response`` : requête traitée, puis connexion fermée sans
    réponse (le serveur a agi, le client ne le sait pas). ``before`` :
    fonction appelée au déclenchement, puis la requête suit son cours.
    """
    method: str
    pattern: re.Pattern
    status: int | None = None
    drop: bool = False
    lost_response: bool = False
    times: int = 1
    skip: int = 0
    body: Any = None
    before: Callable[[], None] | None = None
    seen: int = 0
    fired: int = 0


@dataclass
class Seen:
    """Une requête reçue, pour les vérifications des tests."""
    method: str
    path: str
    query: dict
    json: Any
    headers: dict
    user: str | None = None
    status: int | None = None


@dataclass
class _State:
    users: dict = field(default_factory=dict)
    tokens: dict = field(default_factory=dict)
    sites: dict = field(default_factory=dict)
    cells: dict = field(default_factory=dict)
    participations: dict = field(default_factory=dict)
    fichiers: dict = field(default_factory=dict)
    donnees: dict = field(default_factory=dict)
    taxons: dict = field(default_factory=dict)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)


def _parse_rfc1123(value, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise Abort(422, {field_name: "must be of datetime type"})
    try:
        return datetime.strptime(value, RFC1123)
    except ValueError:
        raise Abort(422, {field_name: "must be of datetime type"}) from None


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _etag(doc: dict) -> str:
    raw = json.dumps({k: v for k, v in doc.items() if k != "_etag"},
                     sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def _haversine(la1, lo1, la2, lo2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = math.radians(la2 - la1), math.radians(lo2 - lo1)
    a = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


class FakePortal:
    """Portail simulé. ``start()`` puis ``base_url`` pour le client."""

    def __init__(self):
        self.lock = threading.RLock()
        self.st = _State()
        self._seq = 0
        self.protocoles = [
            {"_id": PF_PROTOCOLE_ID, "titre": "Vigiechiro - Point Fixe",
             "type_site": "POINT_FIXE"},
            {"_id": OTHER_PROTOCOLE_ID, "titre": "Vigiechiro - Routier",
             "type_site": "ROUTIER"},
        ]
        self.s3: dict[str, bytes] = {}
        self.s3_parts: dict[tuple[str, int], tuple[bytes, str]] = {}
        self.requests: list[Seen] = []
        self.faults: list[Fault] = []
        # Traitement : nombre de lectures de la participation avant la fin.
        self.ticks_to_finish = 2
        self._pending: dict[str, int] = {}
        # {nom sans extension: [(code taxon, probabilité), ...]}
        self.tadarida: dict[str, list[tuple[str, float]]] = {}
        # Observations d'un nom absent de ``tadarida`` (None : silencieux).
        self.tadarida_default: list[tuple[str, float]] | None = None
        # {participation: trace} : le traitement finit en ERREUR.
        self.processing_error: dict[str, str] = {}
        self.compute_calls: list[str] = []
        self.bilan_runs: list[str] = []
        self.on_localites_put: Callable[[dict], None] | None = None
        self.server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._routes = self._build_routes()
        for code in ("Pippip", "Pipkuh", "Nyclei", "Barbar", "Eptser",
                     "Myosp", "Tetvir", "Erirub", "noise"):
            self.add_taxon(code)

    # Cycle de vie :

    def start(self) -> "FakePortal":
        portal = self

        class Handler(_Handler):
            pass
        Handler.portal = portal
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={"poll_interval": 0.05},
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    @property
    def root(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def base_url(self) -> str:
        return self.root + API_PREFIX

    # Fabrique de données :

    def new_id(self, kind: int = 0) -> str:
        with self.lock:
            self._seq += 1
            return f"{kind:08x}{self._seq:016x}"

    def add_user(self, pseudo: str, role: str = "Observateur",
                 token: str | None = None) -> tuple[dict, str]:
        uid = self.new_id(0x0B5)
        user = {"_id": uid, "pseudo": pseudo, "email": f"{pseudo}@exemple.test",
                "role": role, "donnees_publiques": False,
                "protocoles": [{"protocole": {"_id": PF_PROTOCOLE_ID},
                                "valide": True}]}
        token = token or uuid.uuid4().hex.upper()
        with self.lock:
            self.st.users[uid] = user
            self.st.tokens[token] = uid
        return user, token

    def new_token(self, user: dict) -> str:
        token = uuid.uuid4().hex.upper()
        with self.lock:
            self.st.tokens[token] = user["_id"]
        return token

    def expire_token(self, token: str) -> None:
        with self.lock:
            self.st.tokens.pop(token, None)

    def add_taxon(self, code: str) -> dict:
        tid = self.new_id(0x7A0)
        tx = {"_id": tid, "libelle_court": code, "libelle_long": f"{code} (test)"}
        with self.lock:
            self.st.taxons[tid] = tx
        return tx

    def taxon_id(self, code: str) -> str:
        for t in self.st.taxons.values():
            if t["libelle_court"] == code:
                return t["_id"]
        raise KeyError(code)

    def add_cell(self, numero: str, lat: float, lon: float) -> dict:
        cid = self.new_id(0x6C1)
        cell = {"_id": cid, "numero": str(numero),
                "centre": {"type": "Point", "coordinates": [lon, lat]}}
        with self.lock:
            self.st.cells[cid] = cell
        return cell

    def add_site(self, numero: str, owner: dict, *, lat: float = 46.0,
                 lon: float = 4.0, localites: list | None = None,
                 protocole: str = PF_PROTOCOLE_ID) -> dict:
        cell = self.add_cell(numero, lat, lon)
        sid = self.new_id(0x517)
        titre = ("Vigiechiro - Point Fixe" if protocole == PF_PROTOCOLE_ID
                 else "Vigiechiro - Routier") + f"-{numero}"
        site = {"_id": sid, "titre": titre, "protocole": protocole,
                "observateur": owner["_id"], "grille_stoc": cell["_id"],
                "localites": list(localites or []), "verrouille": False,
                "_created": _now(), "_updated": _now()}
        site["_etag"] = _etag(site)
        with self.lock:
            self.st.sites[sid] = site
        return site

    @staticmethod
    def localite(nom: str, lat: float, lon: float, habitats=None) -> dict:
        loc = {"nom": nom,
               "geometries": {"type": "GeometryCollection",
                              "geometries": [{"type": "Point",
                                              "coordinates": [lat, lon]}]},
               "representatif": False}
        if habitats is not None:
            loc["habitats"] = habitats
        return loc

    def add_participation(self, site: dict, owner: dict, *, point: str,
                          date_debut: datetime, etat: str | None = None,
                          date_fin: datetime | None = None) -> dict:
        """Participation déjà présente sur le portail (créée ailleurs)."""
        pid = self.new_id(0x9A7)
        p = {"_id": pid, "site": site["_id"], "observateur": owner["_id"],
             "protocole": site["protocole"], "point": point,
             "date_debut": date_debut, "date_fin": date_fin,
             "_created": _now(), "_updated": _now()}
        if etat:
            p["traitement"] = {"etat": etat, "date_debut": _now()}
        p["_etag"] = _etag(p)
        with self.lock:
            self.st.participations[pid] = p
        return p

    def add_uploaded_file(self, participation: dict, titre: str,
                          data: bytes = b"RIFF", *, disponible: bool = True) -> dict:
        """Fiche WAV déjà envoyée (finalisée ou non) sur une participation."""
        fid = self.new_id(0xF1C)
        s3_id = f"wav/pa-{participation['_id']}/{titre}"
        f = {"_id": fid, "titre": titre, "mime": "audio/wav",
             "proprietaire": participation["observateur"],
             "disponible": disponible, "lien_participation": participation["_id"],
             "s3_id": s3_id}
        with self.lock:
            self.st.fichiers[fid] = f
            if disponible:
                self.s3[s3_id] = data
        return f

    # Injection de fautes :

    def fail(self, method: str, pattern: str, *, status: int | None = None,
             drop: bool = False, lost_response: bool = False, times: int = 1,
             skip: int = 0, body: Any = None,
             before: Callable[[], None] | None = None) -> Fault:
        fault = Fault(method.upper(), re.compile(pattern), status=status,
                      drop=drop, lost_response=lost_response, times=times,
                      skip=skip, body=body, before=before)
        with self.lock:
            self.faults.append(fault)
        return fault

    def clear_faults(self) -> None:
        with self.lock:
            self.faults.clear()

    def _match_fault(self, method: str, path: str) -> Fault | None:
        for f in self.faults:
            if f.method not in (method, "*") or not f.pattern.search(path):
                continue
            f.seen += 1
            if f.seen <= f.skip or f.fired >= f.times:
                continue
            f.fired += 1
            return f
        return None

    # Consultation pour les tests :

    def calls(self, method: str, pattern: str) -> list[Seen]:
        rx = re.compile(pattern)
        return [r for r in self.requests
                if r.method == method and rx.search(r.path)]

    def participations_of(self, site_id: str) -> list[dict]:
        return [p for p in self.st.participations.values()
                if p["site"] == site_id]

    def wav_files(self, pid: str) -> list[dict]:
        return [f for f in self.st.fichiers.values()
                if f.get("lien_participation") == pid and f["mime"] in WAV_MIMES]

    def donnees_of(self, pid: str) -> list[dict]:
        return [d for d in self.st.donnees.values() if d["participation"] == pid]

    # Traitement Tadarida simulé :

    def process_now(self, pid: str) -> None:
        """Fin du traitement : données supprimées puis recréées."""
        with self.lock:
            p = self.st.participations[pid]
            self._pending.pop(pid, None)
            if pid in self.processing_error:
                p["traitement"] = {"etat": "ERREUR", "date_debut": _now(),
                                   "date_fin": _now(),
                                   "message": self.processing_error[pid]}
                return
            # reset_pjs_state : toutes les données de la participation partent.
            for did in [d["_id"] for d in self.donnees_of(pid)]:
                del self.st.donnees[did]
            n_obs = 0
            for f in sorted(self.wav_files(pid), key=lambda x: x["titre"]):
                if not f.get("disponible"):
                    continue
                base = f["titre"].rsplit(".", 1)[0]
                obs = []
                planned = self.tadarida.get(base, self.tadarida_default or [])
                for i, (code, proba) in enumerate(planned):
                    obs.append({
                        "temps_debut": round(0.5 + i, 3),
                        "temps_fin": round(1.25 + i, 3),
                        "frequence_mediane": 45.0 + i,
                        "tadarida_taxon": self.taxon_id(code),
                        "tadarida_probabilite": proba,
                        "tadarida_taxon_autre": [
                            {"taxon": self.taxon_id("Pipkuh"),
                             "probabilite": 0.05}],
                    })
                n_obs += len(obs)
                did = self.new_id(0xD07)
                self.st.donnees[did] = {
                    "_id": did, "titre": base, "participation": pid,
                    "proprietaire": p["observateur"], "publique": False,
                    "observations": obs, "_created": _now()}
            p["traitement"] = {"etat": "FINI", "date_debut": _now(),
                               "date_fin": _now()}
            p["bilan"] = {"problemes": 0, "chiropteres": [], "autre": [],
                          "orthopteres": [], "n_obs": n_obs}

    def _tick(self, pid: str) -> None:
        left = self._pending.get(pid)
        if left is None:
            return
        left -= 1
        if left <= 0:
            self.process_now(pid)
        else:
            self._pending[pid] = left
            p = self.st.participations[pid]
            p["traitement"] = {"etat": "EN_COURS", "date_debut": _now()}

    # Rendu des documents :

    def _user_out(self, uid) -> dict | str:
        u = self.st.users.get(uid)
        if not u:
            return uid
        return {"_id": u["_id"], "pseudo": u["pseudo"],
                "donnees_publiques": u["donnees_publiques"]}

    def _taxon_out(self, tid):
        t = self.st.taxons.get(tid)
        return {"_id": t["_id"], "libelle_court": t["libelle_court"]} if t else tid

    def _site_out(self, s: dict) -> dict:
        out = {k: _iso(v) for k, v in s.items()}
        out["observateur"] = self._user_out(s["observateur"])
        cell = self.st.cells.get(s.get("grille_stoc"))
        if cell:
            out["grille_stoc"] = {"_id": cell["_id"], "numero": cell["numero"]}
        out["localites"] = json.loads(json.dumps(s.get("localites") or []))
        return out

    def _participation_out(self, p: dict, *, drop: tuple = ()) -> dict:
        out = {k: _iso(v) for k, v in p.items() if v is not None}
        out["observateur"] = self._user_out(p["observateur"])
        site = self.st.sites.get(p["site"])
        out["site"] = ({"_id": site["_id"], "titre": site["titre"],
                        "protocole": site["protocole"]} if site else p["site"])
        out["protocole"] = {"_id": p["protocole"]}
        if isinstance(p.get("traitement"), dict):
            out["traitement"] = {k: _iso(v) for k, v in p["traitement"].items()}
        for key in drop:
            out.pop(key, None)
        return out

    def _donnee_out(self, d: dict) -> dict:
        out = {k: _iso(v) for k, v in d.items()
               if k not in ("participation", "proprietaire")}
        obs_out = []
        for o in d["observations"]:
            oo = dict(o)
            oo["tadarida_taxon"] = self._taxon_out(o["tadarida_taxon"])
            oo["tadarida_taxon_autre"] = [
                {"taxon": self._taxon_out(a["taxon"]),
                 "probabilite": a["probabilite"]}
                for a in o.get("tadarida_taxon_autre") or []]
            if o.get("observateur_taxon"):
                oo["observateur_taxon"] = self._taxon_out(o["observateur_taxon"])
            obs_out.append(oo)
        out["observations"] = obs_out
        return out

    @staticmethod
    def _paginate(items: list, q: dict) -> dict:
        try:
            max_results = int(q.get("max_results", 20))
            page = int(q.get("page", 1))
        except ValueError:
            raise Abort(422, "Invalid max_results and/or page params") from None
        if page < 1:
            raise Abort(422, "page params must be > 0")
        if max_results > 100:
            raise Abort(422, "max_results params must be < 100")
        skip = (page - 1) * max_results
        return {"_items": items[skip:skip + max_results],
                "_meta": {"max_results": max_results, "total": len(items),
                          "page": page}}

    # Aiguillage :

    def _build_routes(self):
        r = []

        def add(method, pattern, fn):
            r.append((method, re.compile("^" + pattern + "$"), fn))
        add("GET", r"/moi", self.r_moi)
        add("GET", r"/moi/sites", self.r_my_sites)
        add("GET", r"/moi/participations", self.r_my_participations)
        add("GET", r"/(moi/)?protocoles", self.r_protocoles)
        add("GET", r"/sites", self.r_sites)
        add("POST", r"/sites", self.r_create_site)
        add("GET", rf"/sites/{_OID}", self.r_site)
        add("PUT", rf"/sites/{_OID}/localites", self.r_put_localites)
        add("GET", rf"/sites/{_OID}/participations", self.r_site_participations)
        add("POST", rf"/sites/{_OID}/participations", self.r_create_participation)
        add("GET", rf"/participations/{_OID}", self.r_participation)
        add("PATCH", rf"/participations/{_OID}", self.r_edit_participation)
        add("DELETE", rf"/participations/{_OID}", self.r_delete_participation)
        add("POST", rf"/participations/{_OID}/compute", self.r_compute)
        add("GET", rf"/participations/{_OID}/pieces_jointes", self.r_pieces_jointes)
        add("PUT", rf"/participations/{_OID}/pieces_jointes", self.r_put_pieces_jointes)
        add("GET", rf"/participations/{_OID}/donnees", self.r_donnees)
        add("PATCH", rf"/donnees/{_OID}/observations/(?P<idx>[0-9]+)",
            self.r_patch_observation)
        add("POST", r"/fichiers", self.r_create_fichier)
        add("PUT", rf"/fichiers/{_OID}/multipart", self.r_multipart_part)
        add("POST", rf"/fichiers/{_OID}", self.r_finalise_fichier)
        add("DELETE", rf"/fichiers/{_OID}", self.r_delete_fichier)
        add("GET", r"/taxons", self.r_taxons)
        add("GET", r"/grille_stoc/cercle", self.r_grille_cercle)
        return r

    def dispatch(self, method: str, target: str, headers: dict, body: bytes):
        """Traite une requête. Rend ``(code, en-têtes, corps)`` ou ``DROP``."""
        parts = urlsplit(target)
        q = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        path = parts.path
        try:
            payload = json.loads(body) if body and path.startswith(API_PREFIX) else None
        except ValueError:
            payload = None
        is_s3 = path.startswith("/s3/")
        api_path = path[len(API_PREFIX):] if path.startswith(API_PREFIX) else path
        seen = Seen(method, api_path, q, payload,
                    {k.lower(): v for k, v in headers.items()})
        with self.lock:
            self.requests.append(seen)
            fault = self._match_fault(method, api_path)
        if fault is not None:
            if fault.before is not None:
                fault.before()
            if fault.drop:
                seen.status = "drop"
                return DROP
            if fault.status is not None:
                seen.status = fault.status
                body_out = fault.body if fault.body is not None else {
                    "_errors": f"erreur simulée {fault.status}"}
                return fault.status, {}, body_out
        try:
            with self.lock:
                if is_s3:
                    status, out, extra = self._s3(method, path, q, body)
                else:
                    user = self._auth(headers)
                    seen.user = user["_id"]
                    status, out, extra = self._route(method, api_path, q,
                                                     payload, headers, user)
        except Abort as a:
            status, out, extra = a.status, {"_errors": a.errors}, {}
        seen.status = status
        if fault is not None and fault.lost_response:
            seen.status = "lost"
            return DROP
        return status, extra, out

    def _auth(self, headers: dict) -> dict:
        auth = headers.get("Authorization") or headers.get("authorization") or ""
        if not auth.startswith("Basic "):
            raise Abort(401, "authentification requise")
        try:
            raw = base64.b64decode(auth[6:]).decode("utf-8")
        except ValueError:
            raise Abort(401, "authentification requise") from None
        token = raw.split(":", 1)[0]
        uid = self.st.tokens.get(token)
        if uid is None:
            raise Abort(401, "jeton invalide")
        return self.st.users[uid]

    def _route(self, method, path, q, payload, headers, user):
        for m, rx, fn in self._routes:
            if m != method:
                continue
            match = rx.match(path)
            if match:
                res = fn(user=user, q=q, payload=payload, headers=headers,
                         **match.groupdict())
                if isinstance(res, tuple):
                    return res
                return 200, res, {}
        raise Abort(404, f"route inconnue : {method} {path}")

    # S3 :

    def _s3(self, method, path, q, body):
        if method != "PUT":
            raise Abort(405, "méthode S3 non prise en charge")
        key = path[len("/s3/"):]
        if "Signature" not in q:
            return 403, "<Error><Code>AccessDenied</Code></Error>", {}
        etag = hashlib.md5(body).hexdigest()
        if "partNumber" in q:
            self.s3_parts[(q["uploadId"], int(q["partNumber"]))] = (body, etag)
        else:
            self.s3[key] = body
        return 200, b"", {"ETag": f'"{etag}"'}

    # Routes, utilisateur, protocoles, taxons :

    def r_moi(self, user, **_):
        return dict(user)

    def r_protocoles(self, q, **_):
        return self._paginate(list(self.protocoles), q)

    def r_taxons(self, q, **_):
        return self._paginate(list(self.st.taxons.values()), q)

    # Routes, sites :

    def _site_or_404(self, sid) -> dict:
        site = self.st.sites.get(sid)
        if site is None:
            raise Abort(404, f"`{sid}` is not a valid sites resource")
        return site

    def _filtered_sites(self, q, sites):
        out = []
        for s in sites:
            if q.get("protocole") and s["protocole"] != q["protocole"]:
                continue
            if q.get("grille_stoc") and s.get("grille_stoc") != q["grille_stoc"]:
                continue
            if q.get("q") and q["q"].lower() not in s["titre"].lower():
                continue
            out.append(self._site_out(s))
        return out

    def r_my_sites(self, user, q, **_):
        mine = [s for s in self.st.sites.values()
                if s["observateur"] == user["_id"]]
        return self._paginate(self._filtered_sites(q, mine), q)

    def r_sites(self, q, **_):
        return self._paginate(self._filtered_sites(q, self.st.sites.values()), q)

    def r_site(self, id, **_):
        return self._site_out(self._site_or_404(id))

    def r_create_site(self, user, payload, **_):
        payload = dict(payload or {})
        cell = self.st.cells.get(payload.pop("grille_stoc", None))
        proto = payload.pop("protocole", None)
        payload.pop("commentaire", None)
        if payload:
            raise Abort(422, {k: "unknown field" for k in payload})
        if cell is None or proto != PF_PROTOCOLE_ID:
            raise Abort(422, {"grille_stoc": "invalid"})
        titre = f"Vigiechiro - Point Fixe-{cell['numero']}"
        if any(s["titre"] == titre for s in self.st.sites.values()):
            raise Abort(422, {"titre": "value already exists"})
        sid = self.new_id(0x517)
        site = {"_id": sid, "titre": titre, "protocole": proto,
                "observateur": user["_id"], "grille_stoc": cell["_id"],
                "localites": [], "verrouille": False,
                "_created": _now(), "_updated": _now()}
        site["_etag"] = _etag(site)
        self.st.sites[sid] = site
        return 201, self._site_out(site), {}

    def r_put_localites(self, id, user, payload, **_):
        site = self._site_or_404(id)
        if not isinstance(payload, dict) or "localites" not in payload:
            raise Abort(422, {"localites": "missing field"})
        if set(payload) - {"localites"}:
            raise Abort(422, {k: "unknown field" for k in set(payload) - {"localites"}})
        is_owner = site["observateur"] == user["_id"]
        if user["role"] != "Administrateur":
            if is_owner and site.get("verrouille"):
                raise Abort(403)
            if not is_owner and not any(
                    p["protocole"]["_id"] == site["protocole"] and p["valide"]
                    for p in user.get("protocoles") or []):
                raise Abort(403)
        allowed = {"nom", "geometries", "representatif", "habitats"}
        stored = json.loads(json.dumps(payload["localites"]))
        for loc in stored:
            extra = set(loc) - allowed
            if extra:
                raise Abort(422, {k: "unknown field" for k in extra})
            for hab in loc.get("habitats") or []:
                if "date" in hab:
                    # Stockée en date, relue en ISO 8601 (encodeur du serveur).
                    hab["date"] = _parse_rfc1123(
                        hab["date"], "habitats.date").isoformat()
        site["localites"] = stored
        site["_updated"] = _now()
        site["_etag"] = _etag(site)
        if self.on_localites_put is not None:
            self.on_localites_put(site)
            site["_etag"] = _etag(site)
        return self._site_out(site)

    # Routes, participations :

    def _participation_or_404(self, pid) -> dict:
        p = self.st.participations.get(pid)
        if p is None:
            raise Abort(404, f"`{pid}` is not a valid participations resource")
        return p

    @staticmethod
    def _check_owner(p: dict, user: dict) -> None:
        if user["role"] != "Administrateur" and user["_id"] != p["observateur"]:
            raise Abort(403)

    @staticmethod
    def _checked_fields(payload: dict, allowed: set) -> dict:
        unknown = set(payload) - allowed
        if unknown:
            raise Abort(422, {k: "unknown field" for k in unknown})
        out = dict(payload)
        for k in ("date_debut", "date_fin"):
            if k in out:
                out[k] = _parse_rfc1123(out[k], k)
        meteo = out.get("meteo")
        if meteo is not None:
            if not isinstance(meteo, dict):
                raise Abort(422, {"meteo": "must be of dict type"})
            if meteo.get("vent") not in (None, "NUL", "FAIBLE", "MOYEN", "FORT"):
                raise Abort(422, {"meteo": {"vent": "unallowed value"}})
            if meteo.get("couverture") not in (None, "0-25", "25-50", "50-75",
                                               "75-100"):
                raise Abort(422, {"meteo": {"couverture": "unallowed value"}})
            for k in ("temperature_debut", "temperature_fin"):
                if k in meteo and not isinstance(meteo[k], int):
                    raise Abort(422, {"meteo": {k: "must be of integer type"}})
        cfg = out.get("configuration")
        if cfg is not None and not (
                isinstance(cfg, dict) and all(isinstance(v, str) for v in cfg.values())):
            raise Abort(422, {"configuration": "values must be strings"})
        return out

    def r_my_participations(self, user, q, **_):
        mine = [self._participation_out(p, drop=("observateur", "protocole",
                                                 "messages", "logs", "bilan"))
                for p in self.st.participations.values()
                if p["observateur"] == user["_id"]]
        return self._paginate(mine, q)

    def r_site_participations(self, id, q, **_):
        self._site_or_404(id)
        items = [self._participation_out(p, drop=("protocole", "site", "messages",
                                                  "logs", "bilan"))
                 for p in self.participations_of(id)]
        return self._paginate(items, q)

    def r_create_participation(self, id, user, payload, **_):
        site = self.st.sites.get(id)
        if site is None:
            raise Abort(422, {"site": "no site with this id"})
        fields = self._checked_fields(
            payload or {}, {"date_debut", "date_fin", "commentaire", "meteo",
                            "configuration", "point"})
        if "date_debut" not in fields:
            raise Abort(422, {"date_debut": "required field"})
        pid = self.new_id(0x9A7)
        p = {"_id": pid, "site": id, "observateur": user["_id"],
             "protocole": site["protocole"], **fields,
             "_created": _now(), "_updated": _now()}
        p["_etag"] = _etag(p)
        self.st.participations[pid] = p
        return 201, self._participation_out(p), {}

    def r_participation(self, id, **_):
        p = self._participation_or_404(id)
        self._tick(id)
        return self._participation_out(p)

    def r_edit_participation(self, id, user, payload, **_):
        p = self._participation_or_404(id)
        self._check_owner(p, user)
        fields = self._checked_fields(
            payload or {}, {"date_debut", "date_fin", "commentaire", "meteo",
                            "configuration", "bilan", "point"})
        p.update(fields)
        p["_updated"] = _now()
        p["_etag"] = _etag(p)
        return self._participation_out(p)

    def r_delete_participation(self, id, user, **_):
        if user["role"] != "Administrateur":
            raise Abort(403)
        self._participation_or_404(id)
        del self.st.participations[id]
        return 204, b"", {}

    def r_compute(self, id, user, **_):
        p = self._participation_or_404(id)
        self._check_owner(p, user)
        etat = (p.get("traitement") or {}).get("etat")
        if etat in ("EN_COURS", "PLANIFIE"):
            raise Abort(400, {"etat": f"Already {etat}"})
        self.compute_calls.append(id)
        p["traitement"] = {"etat": "PLANIFIE", "date_planification": _now()}
        if self.ticks_to_finish <= 0:
            self.process_now(id)
        else:
            self._pending[id] = self.ticks_to_finish
        return {}

    def r_pieces_jointes(self, id, user, q, **_):
        p = self._participation_or_404(id)
        if user["role"] not in ("Administrateur", "Validateur") \
                and user["_id"] != p["observateur"]:
            raise Abort(403)
        files = [f for f in self.st.fichiers.values()
                 if f.get("lien_participation") == id]
        if q.get("wav") in ("true", "True", "1"):
            files = [f for f in files if f["mime"] in WAV_MIMES]
        items = [{k: v for k, v in f.items()
                  if k not in ("proprietaire", "lien_participation",
                               "lien_donnee", "lien_protocole")}
                 for f in files]
        return self._paginate(items, q)

    def r_put_pieces_jointes(self, id, user, payload, **_):
        p = self._participation_or_404(id)
        self._check_owner(p, user)
        ids = (payload or {}).get("pieces_jointes")
        if not isinstance(ids, list):
            raise Abort(422, {"pieces_jointes": "required field"})
        for fid in ids:
            f = self.st.fichiers.get(fid)
            if f is None:
                raise Abort(422, {"pieces_jointes": {fid: "Invalid ObjectId"}})
            f["lien_participation"] = id
        self.compute_calls.append(id)
        p["traitement"] = {"etat": "PLANIFIE", "date_planification": _now()}
        self._pending[id] = max(1, self.ticks_to_finish)
        return {}

    # Routes, données et observations :

    def r_donnees(self, id, user, q, **_):
        self._participation_or_404(id)
        items = [self._donnee_out(d) for d in self.donnees_of(id)
                 if d["publique"] or d["proprietaire"] == user["_id"]
                 or user["role"] in ("Administrateur", "Validateur")]
        return self._paginate(items, q)

    def r_patch_observation(self, id, idx, user, q, payload, **_):
        d = self.st.donnees.get(id)
        if d is None:
            raise Abort(404, f"`{id}` is not a valid donnees resource")
        idx = int(idx)
        if len(d["observations"]) <= idx:
            raise Abort(404, f"Cannot retrieve observation {idx} of donnee {id}")
        payload = dict(payload or {})
        obs = d["observations"][idx]
        updates = {}
        if "observateur_taxon" in payload:
            if d["proprietaire"] != user["_id"]:
                raise Abort(403)
            if "observateur_probabilite" not in payload:
                raise Abort(422, {"observateur_probabilite": "missing field"})
            conf = payload.pop("observateur_probabilite")
            tid = payload.pop("observateur_taxon")
            if conf not in ("SUR", "PROBABLE", "POSSIBLE"):
                raise Abort(422, {"observateur_probabilite": "unallowed value"})
            if tid not in self.st.taxons:
                raise Abort(422, {"observateur_taxon": "value not found"})
            updates.update(observateur_taxon=tid, observateur_probabilite=conf)
        if "validateur_taxon" in payload:
            if user["role"] not in ("Administrateur", "Validateur"):
                raise Abort(403)
            payload.pop("validateur_taxon")
            payload.pop("validateur_probabilite", None)
        if payload:
            raise Abort(422, {k: "unknown field" for k in payload})
        obs.update(updates)
        if not q.get("no_bilan"):
            self.bilan_runs.append(d["participation"])
        return self._donnee_out(d)

    # Routes, fichiers :

    def _signed(self, s3_id: str, extra: str = "") -> str:
        return (f"{self.root}/s3/{s3_id}?{extra}AWSAccessKeyId=FAUX"
                f"&Expires=9999999999&Signature=signature-factice")

    def r_create_fichier(self, user, payload, **_):
        payload = dict(payload or {})
        if "titre" not in payload:
            raise Abort(422, {"titre": "missing field"})
        titre = payload.pop("titre")
        if not _TITRE_RE.match(titre):
            raise Abort(422, {"titre": "string contains forbidden characters"})
        ext = titre.rsplit(".", 1)[-1].lower() if "." in titre else ""
        if ext != "wav":
            raise Abort(422, {"titre": "unknown file type"})
        multipart = payload.pop("multipart", False)
        lien_participation = payload.pop("lien_participation", None)
        if payload:
            raise Abort(422, {k: "unknown field" for k in payload})
        if not _PF_NAME_RE.match(titre.rsplit(".", 1)[0]):
            raise Abort(422, {"titre": "invalid name " + titre})
        doc = {"titre": titre, "mime": "audio/wav", "proprietaire": user["_id"],
               "disponible": False}
        if lien_participation:
            doc["lien_participation"] = lien_participation
            doc["s3_id"] = f"wav/pa-{lien_participation}/{titre}"
        else:
            doc["s3_id"] = f"wav/{titre}"
        if multipart:
            doc["s3_upload_multipart_id"] = uuid.uuid4().hex
        exists = next((f for f in self.st.fichiers.values()
                       if f.get("s3_id") == doc["s3_id"]), None)
        if exists is not None:
            if exists.get("disponible"):
                raise Abort(409, "upload is already done")
            inserted = exists
        else:
            doc["_id"] = self.new_id(0xF1C)
            self.st.fichiers[doc["_id"]] = doc
            inserted = doc
        out = dict(inserted)
        if not multipart:
            out["s3_signed_url"] = self._signed(inserted["s3_id"])
        return 201, out, {}

    def _fichier_or_404(self, fid) -> dict:
        f = self.st.fichiers.get(fid)
        if f is None:
            raise Abort(404, f"`{fid}` is not a valid fichiers resource")
        return f

    def r_multipart_part(self, id, user, payload, **_):
        payload = dict(payload or {})
        part = payload.pop("part_number", None)
        if payload:
            raise Abort(422, {k: "unknown field" for k in payload})
        if not part:
            raise Abort(422, {"part_number": "missing field"})
        f = self._fichier_or_404(id)
        if f["proprietaire"] != user["_id"]:
            raise Abort(403)
        if "s3_upload_multipart_id" not in f:
            raise Abort(422, "not a multipart")
        return {"s3_signed_url": self._signed(
            f["s3_id"], f"partNumber={part}&uploadId={f['s3_upload_multipart_id']}&")}

    def r_finalise_fichier(self, id, user, payload, **_):
        f = self._fichier_or_404(id)
        if user["role"] != "Administrateur" and f["proprietaire"] != user["_id"]:
            raise Abort(403)
        if f.get("disponible"):
            raise Abort(409, "upload is already done")
        if "s3_upload_multipart_id" in f:
            if not isinstance(payload, dict) or "parts" not in payload:
                raise Abort(422, "missing field parts")
            data = b""
            for part in sorted(payload["parts"], key=lambda x: x.get("part_number", 0)):
                if set(part) != {"part_number", "etag"}:
                    raise Abort(422, "invalid parts list")
                stored = self.s3_parts.get((f["s3_upload_multipart_id"],
                                            int(part["part_number"])))
                if stored is None or stored[1] != part["etag"]:
                    raise Abort(500, "S3 InvalidPart")
                data += stored[0]
            self.s3[f["s3_id"]] = data
        f["disponible"] = True
        return dict(f)

    def r_delete_fichier(self, id, user, **_):
        f = self._fichier_or_404(id)
        if f["proprietaire"] != user["_id"]:
            raise Abort(403)
        if f.get("disponible"):
            raise Abort(422, "cannot cancel file once upload is done")
        del self.st.fichiers[id]
        return 204, b"", {}

    # Routes, grille STOC :

    def r_grille_cercle(self, q, **_):
        try:
            lat, lon, r = float(q["lat"]), float(q["lng"]), float(q["r"])
        except (KeyError, ValueError):
            raise Abort(422, "lat, lng et r requis") from None
        items = []
        for c in self.st.cells.values():
            clon, clat = c["centre"]["coordinates"]
            if _haversine(lat, lon, clat, clon) <= r:
                items.append(dict(c))
        return {"_items": items, "_meta": {"total": len(items)}}


class _Handler(BaseHTTPRequestHandler):
    portal: FakePortal = None  # type: ignore[assignment]

    def log_message(self, *args):     # pas de bruit dans la sortie des tests
        pass

    def _serve(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        res = self.portal.dispatch(self.command, self.path,
                                   dict(self.headers.items()), body)
        if res is DROP:
            self.close_connection = True
            return
        status, extra, out = res
        if isinstance(out, (bytes, bytearray)):
            data, ctype = bytes(out), "application/octet-stream"
        elif isinstance(out, str):
            data, ctype = out.encode("utf-8"), "application/xml"
        else:
            data = json.dumps(out, default=str).encode("utf-8")
            ctype = "application/json"
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if status != 204 and data:
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve
