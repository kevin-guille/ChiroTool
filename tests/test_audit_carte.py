"""Audit carte : ajout de point sur le portail, fenêtre d'ajout, recherche.

Constats N3 (a, b, c), G8, G9 et S1. Le portail est simulé. Aucun test de
ce fichier ne sort sur le réseau : toute connexion de socket y est refusée.
"""

from __future__ import annotations

import copy
import json
import re
import socket
import threading
from datetime import datetime
from types import MethodType, SimpleNamespace

import pytest

import vigiechiro_api
from vigiechiro_api import ApiError, ForbiddenError, VigieChiroClient

SITE_ID = "5a1b2c3d4e5f60718293a4b5"
TOKEN = "A" * 32

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_RFC1123_RE = re.compile(
    r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun), (\d{2}) (%s) (\d{4}) "
    r"(\d{2}):(\d{2}):(\d{2}) GMT" % "|".join(_MONTHS))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def _refuse(*_a, **_k):
        raise AssertionError("un test a tenté une connexion réseau")
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)


# ---------------------------------------------------------------------------
# Portail simulé : GET /sites/<id> et PUT /sites/<id>/localites
# ---------------------------------------------------------------------------

def _parse_rfc1123(value):
    """Lecture du serveur (``DATE_FORMAT``), sans dépendre de la locale."""
    m = _RFC1123_RE.fullmatch(value) if isinstance(value, str) else None
    if not m:
        raise ValueError(value)
    dt = datetime(int(m.group(4)), _MONTHS.index(m.group(3)) + 1,
                  int(m.group(2)), int(m.group(5)), int(m.group(6)),
                  int(m.group(7)))
    if _DAYS[dt.weekday()] != m.group(1):
        raise ValueError(value)
    return dt


class _Resp:
    def __init__(self, status, data=None, text=None):
        self.status_code = status
        self.text = text if text is not None else (
            json.dumps(data) if data is not None else "")
        self.content = self.text.encode()
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return json.loads(self.text)


def _loc(nom, lat, lon, habitats=None):
    loc = {"nom": nom,
           "geometries": {"type": "GeometryCollection", "geometries": [
               {"type": "Point", "coordinates": [lat, lon]}]},
           "representatif": False}
    if habitats is not None:
        loc["habitats"] = habitats
    return loc


class FakePortal:
    """Imite ``vigiechiro/resources/sites.py`` (commit 5e924b1).

    Le GET renvoie les dates en ISO 8601 (``MongoJsonEncoder``). Le PUT
    revalide chaque localité : champ inconnu refusé, ``habitats[].date``
    seulement en RFC 1123. If-Match est ignoré. Un carré verrouillé
    répond 403 à son propriétaire.
    """

    LOC_FIELDS = {"nom", "coordonnee", "geometries", "representatif", "habitats"}
    HAB_FIELDS = {"date", "stoc_principal", "stoc_secondaire"}

    def __init__(self, localites, *, verrouille=False):
        self.localites = localites          # stockage : dates en datetime
        self.verrouille = verrouille
        self.calls = []
        self.after_put = None               # autre poste qui écrit juste après
        self.fail_next_get = False

    def _doc(self):
        def conv(o):
            if isinstance(o, datetime):
                return o.isoformat()
            if isinstance(o, dict):
                return {k: conv(v) for k, v in o.items()}
            if isinstance(o, list):
                return [conv(v) for v in o]
            return o
        return {"_id": SITE_ID, "_etag": "etag-1",
                "titre": "Vigiechiro - Point Fixe-212097",
                "localites": conv(self.localites)}

    def puts(self):
        return [kw["json"]["localites"] for m, _p, kw in self.calls if m == "PUT"]

    def request(self, method, url, **kwargs):
        path = url.split("/api/v1", 1)[1]
        self.calls.append((method, path, kwargs))
        if method == "GET" and path == f"/sites/{SITE_ID}":
            if self.fail_next_get:
                self.fail_next_get = False
                return _Resp(400, text="Bad Request")
            return _Resp(200, self._doc())
        if method == "PUT" and path == f"/sites/{SITE_ID}/localites":
            if self.verrouille:
                return _Resp(403, text="<title>403 Forbidden</title>")
            errors, stored = {}, []
            for i, loc in enumerate(kwargs["json"]["localites"]):
                for k in set(loc) - self.LOC_FIELDS:
                    errors[f"localites.{i}.{k}"] = "unknown field"
                new = dict(loc)
                if "habitats" in loc:
                    new["habitats"] = []
                    for j, hab in enumerate(loc["habitats"]):
                        for k in set(hab) - self.HAB_FIELDS:
                            errors[f"localites.{i}.habitats.{j}.{k}"] = "unknown field"
                        hab = dict(hab)
                        try:
                            hab["date"] = _parse_rfc1123(hab.get("date"))
                        except ValueError:
                            errors[f"localites.{i}.habitats.{j}.date"] = \
                                "must be of datetime type"
                        new["habitats"].append(hab)
                stored.append(new)
            if errors:
                return _Resp(422, {"_errors": errors})
            self.localites = stored
            hook, self.after_put = self.after_put, None
            if hook:
                hook(self)
            return _Resp(200, self._doc())
        return _Resp(404, {})


@pytest.fixture
def client_for(monkeypatch):
    def _make(portal):
        client = VigieChiroClient(TOKEN)
        monkeypatch.setattr(client.session, "request", portal.request)
        return client
    return _make


# ---------------------------------------------------------------------------
# N3 (a) : If-Match ignoré, relecture après le PUT
# ---------------------------------------------------------------------------

class TestAddLocaliteConcurrence:

    def test_normal_add_reads_puts_then_rereads(self, client_for):
        portal = FakePortal([_loc("Z1", 47.0, 5.0)])
        client_for(portal).add_localite(SITE_ID, "Z2", 47.01, 5.01)
        assert [(m, p) for m, p, _k in portal.calls] == [
            ("GET", f"/sites/{SITE_ID}"),
            ("PUT", f"/sites/{SITE_ID}/localites"),
            ("GET", f"/sites/{SITE_ID}")]
        assert [loc["nom"] for loc in portal.localites] == ["Z1", "Z2"]

    def test_point_lost_by_a_later_write_is_reported(self, client_for):
        portal = FakePortal([_loc("Z1", 47.0, 5.0)])
        before = copy.deepcopy(portal.localites)
        # L'autre poste avait lu le carré avant notre écriture.
        portal.after_put = lambda p: setattr(
            p, "localites", before + [_loc("Z9", 47.03, 5.03)])
        with pytest.raises(ApiError, match="un autre ajout a eu lieu en même temps"):
            client_for(portal).add_localite(SITE_ID, "Z2", 47.01, 5.01)

    def test_same_name_added_elsewhere_is_reported(self, client_for):
        # Deux postes proposent le même nom suivant (Z2) au même moment.
        portal = FakePortal([_loc("Z1", 47.0, 5.0)])
        before = copy.deepcopy(portal.localites)
        portal.after_put = lambda p: setattr(
            p, "localites", before + [_loc("Z2", 46.5, 4.5)])
        with pytest.raises(ApiError, match="vérifier les points du carré"):
            client_for(portal).add_localite(SITE_ID, "Z2", 47.01, 5.01)

    def test_point_read_before_and_now_missing_is_reported(self, client_for):
        portal = FakePortal([_loc("Z1", 47.0, 5.0), _loc("Z2", 47.01, 5.01)])
        portal.after_put = lambda p: setattr(
            p, "localites", [loc for loc in p.localites if loc["nom"] != "Z1"])
        with pytest.raises(ApiError, match="Z1"):
            client_for(portal).add_localite(SITE_ID, "Z3", 47.02, 5.02)

    def test_reread_failure_says_the_point_was_sent(self, client_for):
        portal = FakePortal([_loc("Z1", 47.0, 5.0)])
        portal.after_put = lambda p: setattr(p, "fail_next_get", True)
        with pytest.raises(ApiError, match="envoyé.*vérifier les points du carré"):
            client_for(portal).add_localite(SITE_ID, "Z2", 47.01, 5.01)


# ---------------------------------------------------------------------------
# N3 (b) : dates des habitats relues en ISO, renvoyées en RFC 1123
# ---------------------------------------------------------------------------

class TestAddLocaliteHabitats:

    def test_square_with_habitats_accepts_a_new_point(self, client_for):
        hab = {"date": datetime(2019, 4, 2, 10, 11, 12, 345000),
               "stoc_principal": {"subdivision1": ""}}
        portal = FakePortal([_loc("Z1", 47.0, 5.0, habitats=[hab])])
        client_for(portal).add_localite(SITE_ID, "Z2", 47.01, 5.01)
        sent = portal.puts()[0]
        assert sent[0]["habitats"][0]["date"] == "Tue, 02 Apr 2019 10:11:12 GMT"
        # Rien d'autre ne change dans la localité relue.
        assert sent[0]["habitats"][0]["stoc_principal"] == {"subdivision1": ""}
        assert sent[0]["geometries"] == _loc("Z1", 47.0, 5.0)["geometries"]
        assert set(sent[0]) == {"nom", "geometries", "representatif", "habitats"}
        assert [loc["nom"] for loc in portal.localites] == ["Z1", "Z2"]

    def test_conversion_is_utc_and_leaves_input_untouched(self):
        read = [{"nom": "Z1", "representatif": True, "habitats": [
            {"date": "2019-04-02T12:11:12+02:00"},
            {"date": "Tue, 02 Apr 2019 10:11:12 GMT"},
            {"date": "2019-04-02T10:11:12"}]},
            {"nom": "Z2"}]
        snapshot = copy.deepcopy(read)
        out = VigieChiroClient._localites_for_put(read)
        assert [h["date"] for h in out[0]["habitats"]] == [
            "Tue, 02 Apr 2019 10:11:12 GMT"] * 3
        assert out[0]["representatif"] is True and out[1] == {"nom": "Z2"}
        assert read == snapshot

    def test_conversion_ignores_the_french_locale(self, monkeypatch):
        import locale
        try:
            old = locale.setlocale(locale.LC_TIME)
            locale.setlocale(locale.LC_TIME, "French_France.1252")
        except locale.Error:
            pytest.skip("locale française absente")
        try:
            out = VigieChiroClient._localites_for_put(
                [{"nom": "Z1", "habitats": [{"date": "2026-05-19T19:00:00"}]}])
        finally:
            locale.setlocale(locale.LC_TIME, old)
        assert out[0]["habitats"][0]["date"] == "Tue, 19 May 2026 19:00:00 GMT"


# ---------------------------------------------------------------------------
# Fenêtre d'ajout de point (sans fenêtre Tk : faux « self »)
# ---------------------------------------------------------------------------

class _Widget:
    def __init__(self):
        self.kw = {}

    def configure(self, **kw):
        self.kw.update(kw)


class _Var:
    def __init__(self, value):
        self.value = value
        self.threads = []

    def get(self):
        self.threads.append(threading.current_thread())
        return self.value


class _HeldThread:
    """Remplace ``threading.Thread`` : garde la cible sans la lancer."""
    started: list = []

    def __init__(self, target=None, args=(), daemon=None, **_kw):
        self.target, self.args = target, args

    def start(self):
        _HeldThread.started.append(self)


def _wizard(monkeypatch, *, raises=None):
    import gui_site_wizard as w

    seen = {}

    class FakeClient:
        def __init__(self, token):
            seen["token"] = token

        def add_localite(self, site_id, nom, lat, lon, *, representatif=False):
            seen["args"] = (site_id, nom, lat, lon, representatif)
            if raises is not None:
                raise raises

    monkeypatch.setattr(vigiechiro_api, "VigieChiroClient", FakeClient)
    monkeypatch.setattr(w, "load_token", lambda: TOKEN)
    _HeldThread.started = []
    monkeypatch.setattr(w, "threading", SimpleNamespace(Thread=_HeldThread))

    confirmed, destroyed, after_calls = [], [], []
    fake = SimpleNamespace(
        sites=[{"id": SITE_ID, "numero": "212097", "is_mine": False,
                "points": [{"nom": "Z1", "lat": 47.0, "lon": 5.0}]}],
        err_lbl=_Widget(), status_lbl=_Widget(),
        validate_btn=_Widget(), cancel_btn=_Widget(),
        name_var=_Var("z2"), lat_var=_Var("47.01"), lon_var=_Var("5,01"),
        repr_var=_Var(True),
        on_confirm=lambda **kw: confirmed.append(kw),
        after=lambda ms, fn=None: after_calls.append((ms, fn)),
        destroy=lambda: destroyed.append(True),
    )
    fake._site_menu_index = lambda: 0
    for name in ("_on_error", "_on_success", "_on_close_request"):
        if hasattr(w.AddPointWizard, name):
            setattr(fake, name, MethodType(getattr(w.AddPointWizard, name), fake))

    def run_worker():
        """Lance le fil de travail retenu, puis ses rappels sur ce fil."""
        (held,) = _HeldThread.started
        t = threading.Thread(target=held.target, args=held.args)
        t.start()
        t.join(5)
        for ms, fn in list(after_calls):
            if ms == 0:
                fn()

    return SimpleNamespace(w=w, fake=fake, seen=seen, confirmed=confirmed,
                           destroyed=destroyed, run_worker=run_worker)


class TestAddPointWizard:

    def test_repr_var_is_read_on_the_tk_thread(self, monkeypatch):
        """G8 : le fil de travail ne lit plus ``repr_var``."""
        ctx = _wizard(monkeypatch)
        ctx.w.AddPointWizard._on_validate(ctx.fake)
        ctx.run_worker()
        assert ctx.seen["args"] == (SITE_ID, "Z2", 47.01, 5.01, True)
        assert ctx.fake.repr_var.threads
        assert set(ctx.fake.repr_var.threads) == {threading.main_thread()}

    def test_close_is_ignored_while_the_point_is_created(self, monkeypatch):
        """G8 : la croix ne ferme pas pendant l'appel au portail."""
        ctx = _wizard(monkeypatch)
        ctx.w.AddPointWizard._on_validate(ctx.fake)
        ctx.w.AddPointWizard._on_close_request(ctx.fake)
        assert ctx.destroyed == []
        ctx.run_worker()
        # Succès : le point est retenu par la carte, la croix ferme à nouveau.
        assert ctx.confirmed and ctx.confirmed[0]["point_name"] == "Z2"
        assert ctx.confirmed[0]["is_mine"] is False
        ctx.w.AddPointWizard._on_close_request(ctx.fake)
        assert ctx.destroyed == [True]

    def test_close_works_again_after_an_error(self, monkeypatch):
        ctx = _wizard(monkeypatch, raises=ApiError("HTTP 500"))
        ctx.w.AddPointWizard._on_validate(ctx.fake)
        ctx.run_worker()
        assert ctx.fake.validate_btn.kw["state"] == "normal"
        ctx.w.AddPointWizard._on_close_request(ctx.fake)
        assert ctx.destroyed == [True]

    def test_forbidden_shows_a_clear_message(self, monkeypatch):
        """N3 (c) : 403 du portail (carré verrouillé, droits)."""
        ctx = _wizard(monkeypatch, raises=ForbiddenError(
            "HTTP 403 sur PUT /sites/x/localites : <title>403 Forbidden</title>"))
        ctx.w.AddPointWizard._on_validate(ctx.fake)
        ctx.run_worker()
        text = ctx.fake.err_lbl.kw["text"]
        assert "carré verrouillé, ou droits insuffisants sur ce carré" in text
        assert "MNHN" in text and "Vigie-Chiro" in text
        assert "HTTP" not in text and "Forbidden" not in text
        assert ctx.confirmed == []

    def test_other_errors_keep_their_text(self, monkeypatch):
        ctx = _wizard(monkeypatch, raises=ValueError(
            "le point 'Z2' existe déjà dans ce site"))
        ctx.w.AddPointWizard._on_validate(ctx.fake)
        ctx.run_worker()
        assert "existe déjà" in ctx.fake.err_lbl.kw["text"]

    def test_forbidden_from_the_real_client_reaches_the_window(self, client_for):
        """N3 (c) : le client lève bien ForbiddenError sur un carré verrouillé."""
        portal = FakePortal([_loc("Z1", 47.0, 5.0)], verrouille=True)
        with pytest.raises(ForbiddenError):
            client_for(portal).add_localite(SITE_ID, "Z2", 47.01, 5.01)


# ---------------------------------------------------------------------------
# G9 : second clic pendant la résolution du carré
# ---------------------------------------------------------------------------

class _InlineThread:
    def __init__(self, target=None, args=(), daemon=None, **_kw):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class TestMapClickWhileResolving:

    def _panel(self, monkeypatch, resolving):
        import gui_map
        held = []
        monkeypatch.setattr(gui_map, "threading", SimpleNamespace(
            Thread=lambda target=None, **_k: SimpleNamespace(
                start=lambda: held.append(target))))
        placed, deleted, cleared = [], [], []
        first = SimpleNamespace(delete=lambda: deleted.append(True))
        panel = SimpleNamespace(
            _carre_resolving=resolving,
            _add_point_marker=first,
            _clear_carre_points=lambda: cleared.append(True),
            map=SimpleNamespace(set_marker=lambda lat, lon, **k: (
                placed.append((lat, lon)) or SimpleNamespace(delete=lambda: None))),
            status_lbl=_Widget(),
        )
        return gui_map, panel, first, placed, deleted, held

    def test_second_click_does_not_move_the_marker(self, monkeypatch):
        gui_map, panel, first, placed, deleted, held = self._panel(
            monkeypatch, resolving=True)
        gui_map.MapPanel._on_map_click_add_point(panel, (47.5, 5.5))
        assert placed == [] and deleted == [] and held == []
        assert panel._add_point_marker is first

    def test_first_click_places_marker_and_resolves(self, monkeypatch):
        gui_map, panel, first, placed, deleted, held = self._panel(
            monkeypatch, resolving=False)
        gui_map.MapPanel._on_map_click_add_point(panel, (47.5, 5.5))
        assert placed == [(47.5, 5.5)] and deleted == [True]
        assert panel._carre_resolving is True and len(held) == 1


# ---------------------------------------------------------------------------
# S1 : pas de Nominatim pendant la frappe
# ---------------------------------------------------------------------------

class _GeoResp:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


class TestSearchNominatimPolicy:

    @pytest.fixture
    def geo(self, monkeypatch):
        import gui_map
        state = SimpleNamespace(geo=[], status=200, nominatim=[])

        class S:
            def get(self, url, params=None, timeout=None):
                return _GeoResp(state.geo, status=state.status)

        def fake_nominatim(q, limit=7, **_k):
            state.nominatim.append(q)
            return [{"display_name": f"{q}, Côte-d'Or, France",
                     "lat": "47.1", "lon": "5.2"}]

        monkeypatch.setattr(gui_map, "_geo_session", lambda: S())
        monkeypatch.setattr(gui_map, "_nominatim_cache", {})
        monkeypatch.setattr(gui_map, "nominatim_search", fake_nominatim)
        monkeypatch.setattr(gui_map, "threading",
                            SimpleNamespace(Thread=_InlineThread))
        return gui_map, state

    def _typing_panel(self, text, shown):
        return SimpleNamespace(
            search_var=_Var(text), _autocomplete_after=None, _last_query="",
            after=lambda ms, fn: fn(),
            _show_suggestions=lambda q, data: shown.append((q, data)))

    @pytest.mark.parametrize("status", [200, 503])
    def test_typing_never_calls_nominatim(self, geo, status):
        gui_map, state = geo
        state.status = status
        shown = []
        panel = self._typing_panel("Lieu-dit du Bois", shown)
        gui_map.MapPanel._fetch_suggestions(panel)
        assert state.nominatim == []
        assert shown == [("Lieu-dit du Bois", [])]

    def test_typing_still_suggests_communes(self, geo):
        gui_map, state = geo
        state.geo = [{"nom": "Dijon", "codesPostaux": ["21000"],
                      "centre": {"coordinates": [5.04, 47.32]},
                      "departement": {"code": "21", "nom": "Côte-d'Or"}}]
        shown = []
        gui_map.MapPanel._fetch_suggestions(self._typing_panel("Dijo", shown))
        assert shown[0][1][0]["short"].startswith("Dijon")
        assert state.nominatim == []

    def test_enter_or_button_still_uses_nominatim(self, geo):
        gui_map, state = geo
        moves = []
        panel = SimpleNamespace(
            search_var=_Var("Lieu-dit du Bois"),
            _close_suggestions=lambda: None,
            status_lbl=_Widget(),
            after=lambda ms, fn: fn(),
            map=SimpleNamespace(set_position=lambda la, lo: moves.append((la, lo)),
                                set_zoom=lambda z: None),
        )
        gui_map.MapPanel._on_search(panel)
        assert state.nominatim == ["Lieu-dit du Bois"]
        assert moves == [(47.1, 5.2)]
