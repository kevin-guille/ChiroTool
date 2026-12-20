"""
tests/test_e2e_portail.py : parcours de bout en bout contre un portail simulé.

Le vrai client HTTP (``vigiechiro_api.VigieChiroClient``) parle à
``tests/fake_portal.py``, un serveur local en mémoire. Les phases du
pipeline, les fils de la fenêtre de suivi (``gui_runner``), Vérifier /
Réparer, la Sync API du registre et l'envoi des identifications (méthodes
de la vue de validation appelées sur un objet factice, sans fenêtre)
tournent sans simulation côté ChiroTool.

Nuit synthétique : WAV PCM 384 kHz générés, carré fictif 999001, point
Z5, enregistreur 2MU99001. Aucun accès réseau hors 127.0.0.1.
"""

from __future__ import annotations

import gc
import time
import types
import wave
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

from tests.fake_portal import FakePortal, OTHER_PROTOCOLE_ID

SITE = "999001"
POINT = "Z5"
SERIE = "2MU99001"
START = datetime(2026, 6, 24, 21, 30, 0)
THRESHOLDS = {"chiros": 0.5, "orthos": 0.5, "micromam": 0.5, "oiseaux": 0.5}


# ---------------------------------------------------------------------------
# Portail, monde et nuit synthétique
# ---------------------------------------------------------------------------

@pytest.fixture
def portal(monkeypatch):
    """Portail simulé démarré, client du projet pointé dessus.

    Les attentes (relances, délais entre deux lectures d'état) sont
    supprimées : ``time.sleep`` ne dort plus, les durées sont notées.
    """
    import vigiechiro_api
    p = FakePortal().start()
    monkeypatch.setattr(vigiechiro_api.VigieChiroClient.__init__,
                        "__defaults__", (p.base_url, 10, "foreground"))
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(var, "127.0.0.1,localhost")
    p.sleeps = []
    monkeypatch.setattr(time, "sleep", lambda s: p.sleeps.append(s))
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture
def world(portal, tmp_path, monkeypatch):
    """Observateur, carré 999001 avec son point Z5, Suivi vide, campagne."""
    me, token = portal.add_user("observatrice")
    site = portal.add_site(SITE, me, lat=46.5, lon=4.5, localites=[
        portal.localite(POINT, 46.5, 4.5)])
    campagne = tmp_path / "Campagne test"
    campagne.mkdir()
    suivi = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
    monkeypatch.setattr("suivi._default_path", lambda year=None: suivi)
    return SimpleNamespace(portal=portal, me=me, token=token, site=site,
                           campagne=campagne, suivi=suivi, tmp=tmp_path)


SUIVI_HEADERS = [
    "Nom contrat", "CP", "Date début (JJ/MM/AAAA)", "Date de fin (JJ/MM/AAAA)",
    "Emplacement", "Couverture nuageuse", "Vent (km/h)",
    "Températures (°C)\n[début-fin]", "N° site TADARIDA", "N° point fixe",
    "N° passage", "N° enregistreur", "N° Série", "N° Micro", "Etat",
    "Tadarida", "Lupas + Kaleidoscope", "Tcgmt fichier", "Vérification",
    "Vérificateur", "Commentaires", "Etat d'avancement",
]


def _make_suivi(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "2026"
    ws.append(SUIVI_HEADERS)
    f2 = wb.create_sheet("Feuil2")
    f2.append(["Enregistreurs", "Marque", "Modèle", "N° Série enregistreur",
               "N° série micro"])
    f2.append([23, "Wildlife Acoustics", "SM4BAT", SERIE, "MIC9901"])
    wb.save(path)
    return path


def _suivi_rows(path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path)
    try:
        ws = wb["2026"]
        head = [c.value for c in ws[1]]
        return [dict(zip(head, [c.value for c in row]))
                for row in ws.iter_rows(min_row=2) if any(c.value for c in row)]
    finally:
        wb.close()


def _write_wav(path: Path, seconds: float, sr: int = 384000, seed: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * seconds)
    # Signal non nul et propre à chaque fichier (octets comparés après envoi).
    pattern = bytes((seed * 7 + i * 13) % 251 for i in range(512))
    data = (pattern * (2 * n // len(pattern) + 1))[:2 * n]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)


def raw_night(campagne: Path, name: str = "SD1 nuit 24 juin", *,
              n_short: int = 6, long_s: float | None = 5.5) -> Path:
    """Dossier tel qu'il sort de la carte SD : noms bruts de l'enregistreur."""
    sess = campagne / name
    for i in range(n_short):
        t = START + timedelta(minutes=9 * i)
        _write_wav(sess / f"{SERIE}_{t:%Y%m%d_%H%M%S}.wav", 0.1, seed=i + 1)
    if long_s:
        t = START + timedelta(hours=3)
        _write_wav(sess / f"{SERIE}_{t:%Y%m%d_%H%M%S}.wav", long_s, seed=99)
    return sess


def night_meta(point: str = POINT, date: datetime = START):
    from naming import SessionMeta
    return SessionMeta(date_debut=date, n_site_tadarida=SITE,
                       n_point_fixe=point, n_passage=2, n_enregistreur=23,
                       n_serie=SERIE, nom_contrat="Contrat test")


def participation_payload(date: datetime = START) -> dict:
    """Ce que le formulaire de participation remet à l'envoi."""
    return {
        "date_debut": date, "date_fin": date + timedelta(hours=9),
        "point": POINT,
        "meteo": {"temperature_debut": 18, "temperature_fin": 11,
                  "vent": "FAIBLE", "couverture": "0-25"},
        "configuration": {"detecteur_enregistreur_type": "SM4BAT",
                          "detecteur_enregistreur_serie": SERIE},
        "commentaire": "nuit de test",
    }


def prepared_night(world, name: str = "SD1 nuit 24 juin", **kw) -> Path:
    """Nuit brute passée par Préparer (renommage, TE×10, vérification)."""
    from pipeline import run_phase_prep
    sess = raw_night(world.campagne, name, **kw)
    out = run_phase_prep(sess, night_meta(), dry_run=False, force=False)
    assert out.get("error") is None, out
    return Path(out["final_session_path"])


def data_k_names(sess: Path) -> list[str]:
    return sorted(p.name for p in (sess / "Data_k").glob("*.wav"))


def stem(name: str) -> str:
    return name.rsplit(".", 1)[0]


def _log():
    lines: list[str] = []
    return lines, lines.append


# ---------------------------------------------------------------------------
# Vue de validation sans fenêtre
# ---------------------------------------------------------------------------

class _Fake:
    """Instance factice : attributs donnés, méthodes réelles de la classe."""

    def __init__(self, cls, **attrs):
        self.__dict__["_cls"] = cls
        self.__dict__.update(attrs)

    def __getattr__(self, name):
        attr = getattr(self.__dict__["_cls"], name)
        if callable(attr):
            return types.MethodType(attr, self)
        return attr


class _Recorder:
    def __init__(self):
        self.calls: list[dict] = []

    def configure(self, **kw):
        self.calls.append(kw)


def validation_view(sess: Path, xlsx: Path, monkeypatch, shown: list):
    """Vue de validation chargée sur le tableur, boîtes de dialogue relevées."""
    import gui_validation
    from gui_validation import ValidationView
    for kind in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(
            gui_validation.messagebox, kind,
            lambda title, msg, _k=kind, **k: shown.append((_k, msg)))
    afters: list = []
    fake = _Fake(
        ValidationView, session_path=sess, xlsx_path=xlsx, initiales="KG",
        headers=[], rows=[], col_idx={}, row_keys={}, sync_state={},
        filtered_indexes=[], mappable=False, _participation_id=None,
        _pushing=False, _sidecar_entries=[], _taxon_index={}, _dirty=False,
        header_info=_Recorder(), stats_lbl=_Recorder(), send_btn=_Recorder(),
        save_btn=_Recorder(), _save_btn_fg="gray",
        tree=SimpleNamespace(selection=lambda: (), exists=lambda iid: False),
        bell=lambda: None, title=lambda *a: None,
        _compute_wav_presence=lambda: None, _on_filters_changed=lambda: None,
        _refresh_stats=lambda: None,
        after=lambda ms, fn, *args: afters.append((fn, args)))
    fake.afters = afters
    fake._load_xlsx()
    return fake


def push(fake) -> tuple:
    """Envoie ce qui est envoyable, applique le résultat. Rend les arguments
    passés à ``_on_push_done``."""
    targets = fake._rows_to_push()
    fake.afters.clear()
    fake._push_worker(fake.token, targets)
    assert len(fake.afters) == 1
    fn, args = fake.afters[0]
    fn(*args)
    return args


def row_of(fake, name_stem: str, taxon: str | None = None) -> int:
    ci = fake.col_idx
    for i, r in enumerate(fake.rows):
        if stem(str(r[ci["nom du fichier"]])) == name_stem and (
                taxon is None or r[ci["tadarida_taxon"]] == taxon):
            return i
    raise KeyError(name_stem)


# ---------------------------------------------------------------------------
# Parcours complet
# ---------------------------------------------------------------------------

def _tadarida_plan(names: list[str]) -> dict:
    """Résultat Tadarida prévu pour chaque tranche de Data_k.

    a : Pippip 0.92 (gardé)          b : Nyclei 0.30 (bas, validé à la main)
    c : bruit (supprimé)             d : Pippip 0.20 + Barbar 0.80 (règle OU)
    e : silencieux (supprimé)        f : Tetvir 0.40 (supprimé)
    tranches 5 s : Eptser 0.70 puis silencieuse
    """
    long_t = START + timedelta(hours=3)
    longs = sorted(stem(n) for n in names if f"_{long_t:%Y%m%d_%H%M}" in n)
    a, b, c, d, e, f = sorted(stem(n) for n in names if stem(n) not in longs)
    plan = {a: [("Pippip", 0.92)], b: [("Nyclei", 0.30)], c: [("noise", 0.9)],
            d: [("Pippip", 0.20), ("Barbar", 0.80)], e: [],
            f: [("Tetvir", 0.40)], longs[0]: [("Eptser", 0.70)], longs[1]: []}
    roles = dict(a=a, b=b, c=c, d=d, e=e, f=f, g0=longs[0], g1=longs[1])
    return plan, roles


class TestParcoursComplet:
    """Préparer → Envoyer → attendre → télécharger → identifications →
    Nettoyer, avec les fils de la fenêtre de suivi."""

    def test_nuit_de_bout_en_bout(self, world, monkeypatch):
        import gui_runner
        from manifest import Manifest
        from verify import verify_cleanup
        portal = world.portal

        # Préparer :
        raw = raw_night(world.campagne)
        lines, log = _log()
        prep = gui_runner.run_prep(raw, night_meta())(log)
        assert prep.get("error") is None, lines
        sess = Path(prep["final_session_path"])
        assert sess.name == f"20260624_site{SITE}_{POINT}_Pass2_enr23"
        names = data_k_names(sess)
        # 6 nuits courtes, 1 de 5,5 s coupée en deux tranches de 5 s brutes.
        assert len(names) == 8
        prefix = f"Car{SITE}-2026-Pass2-{POINT}-{SERIE}_"
        assert all(n.startswith(prefix) and n.endswith("_000.wav") for n in names)
        long_t = START + timedelta(hours=3)
        assert f"{prefix}{long_t:%Y%m%d_%H%M%S}_000.wav" in names
        assert f"{prefix}{long_t + timedelta(seconds=5):%Y%m%d_%H%M%S}_000.wav" in names
        for n in names:
            with wave.open(str(sess / "Data_k" / n)) as w:
                assert w.getframerate() == 38400          # fréquence ÷ 10
        m = Manifest.load(sess)
        assert m.flags["renamed"] and m.flags["te10_done"]
        assert [r["Etat"] for r in _suivi_rows(world.suivi)] == ["pré-traitement OK"]

        # Envoyer, attendre, télécharger :
        plan, roles = _tadarida_plan(names)
        portal.tadarida.update(plan)
        lines, log = _log()
        res = gui_runner.run_upload_flow(
            sess, night_meta(), world.token,
            participation_payload=participation_payload())(log)
        assert res.get("error") is None, lines
        parts = portal.participations_of(world.site["_id"])
        assert len(parts) == 1
        p = parts[0]
        pid = p["_id"]
        assert p["point"] == POINT
        assert p["date_debut"] == START
        assert p["meteo"] == {"temperature_debut": 18, "temperature_fin": 11,
                              "vent": "FAIBLE", "couverture": "0-25"}
        assert p["configuration"]["detecteur_enregistreur_serie"] == SERIE
        files = portal.wav_files(pid)
        assert sorted(f["titre"] for f in files) == names
        assert all(f["disponible"] for f in files)
        for f in files:                       # octets reçus = octets envoyés
            assert portal.s3[f["s3_id"]] == (sess / "Data_k" / f["titre"]).read_bytes()
        assert portal.compute_calls == [pid]
        assert p["traitement"]["etat"] == "FINI"
        xlsx = sess / f"participation-{pid}-observations.xlsx"
        assert Path(res["path"]) == xlsx and xlsx.is_file()
        assert res["n_contacts"] == 7 and res["n_files"] == 8
        assert res["n_silent_files"] == 2
        m = Manifest.load(sess)
        assert m.flags["uploaded"] and m.flags["analyzed"]
        assert m.meta["vigiechiro_participation_id"] == pid

        # Identifications :
        shown: list = []
        fake = validation_view(sess, xlsx, monkeypatch, shown)
        fake.token = world.token
        assert fake.mappable and len(fake.row_keys) == 7
        i_a = row_of(fake, roles["a"])
        i_b = row_of(fake, roles["b"])
        fake._apply_to_row(i_a, "Pippip", "PROBABLE")
        fake._apply_to_row(i_b, "Nyclei", "SUR")
        assert fake._rows_to_push() == sorted([i_a, i_b])
        args = push(fake)
        results, fatal, bilan_err, stopped = args[0], args[1], args[2], args[5]
        assert fatal is None and bilan_err is None and stopped is None
        assert {r[0] for r in results.values()} == {"synced"}
        by_titre = {d["titre"]: d for d in portal.donnees_of(pid)}
        obs_a = by_titre[roles["a"]]["observations"][0]
        obs_b = by_titre[roles["b"]]["observations"][0]
        assert obs_a["observateur_taxon"] == portal.taxon_id("Pippip")
        assert obs_a["observateur_probabilite"] == "PROBABLE"
        assert obs_b["observateur_taxon"] == portal.taxon_id("Nyclei")
        assert obs_b["observateur_probabilite"] == "SUR"
        patches = portal.calls("PATCH", r"^/donnees/")
        # Deux envois sans bilan, puis un dernier qui relance le bilan.
        assert [bool(c.query.get("no_bilan")) for c in patches] == [True, True, False]
        assert portal.bilan_runs == [pid]
        assert shown[-1][0] == "showinfo"
        saved = sess / f"participation-{pid}-observations_KG.xlsx"
        assert fake.xlsx_path == saved and saved.is_file()
        # Rouvert plus tard : les deux lignes restent envoyées.
        again = validation_view(sess, saved, monkeypatch, [])
        assert sorted(v["state"] for v in again.sync_state.values()) == ["synced"] * 2
        assert again._rows_to_push() == []

        # Nettoyer :
        settings = SimpleNamespace(
            threshold_chiros=0.5, threshold_orthos=0.5, threshold_micromam=0.5,
            threshold_oiseaux=0.5, silent_policy="delete", unknown_action="keep")
        lines, log = _log()
        out = gui_runner.run_cleanup(sess, night_meta(), settings)(log)
        assert not out.get("errors"), lines
        assert Path(out["observations_input"]) == saved   # identifications lues
        left = {stem(n) for n in data_k_names(sess)}
        assert left == {roles["a"], roles["b"], roles["d"], roles["g0"]}
        assert out["n_deleted"] == 4
        m = Manifest.load(sess)
        assert m.flags["cleaned"]
        assert m.last_action("cleanup").status == "ok"
        assert verify_cleanup(sess, observations=saved).ok
        rows = _suivi_rows(world.suivi)
        assert rows[0]["Etat"] == "nettoyé"
        assert "4 gardés, 4 supprimés" in rows[0]["Commentaires"]

        # Relances, rien n'est refait :
        n_post = len(portal.calls("POST", r"^/fichiers$"))
        n_donnees = len(portal.calls("GET", r"/donnees$"))
        lines, log = _log()
        res2 = gui_runner.run_upload_flow(sess, night_meta(), world.token)(log)
        assert res2.get("error") is None, lines
        assert "déjà présent" in res2["skipped"]          # tableur gardé
        assert len(portal.calls("POST", r"^/fichiers$")) == n_post
        assert len(portal.calls("GET", r"/donnees$")) == n_donnees
        assert portal.compute_calls == [pid]
        out2 = gui_runner.run_cleanup(sess, night_meta(), settings)(log)
        assert any("déjà nettoyé" in w for w in out2.get("warnings") or [])
        assert "n_deleted" not in out2
        m = Manifest.load(sess)
        assert len([a for a in m.actions if a.type == "cleanup"]) == 1
        assert {stem(n) for n in data_k_names(sess)} == left

    def test_advance_en_une_passe(self, world):
        """Orchestrateur de la ligne de commande : les cinq phases."""
        import pipeline
        raw = raw_night(world.campagne, "nuit advance", n_short=4, long_s=None)
        world.portal.tadarida_default = [("Pippip", 0.9)]
        res = pipeline.advance(
            raw, night_meta(), thresholds=THRESHOLDS, disabled=set(),
            silent_policy="keep", unknown_action="keep", use_api=True,
            token=world.token, dry_run=False, force=False, poll_interval=1)
        assert res.errors == []
        assert res.phases_done == ["prep", "upload", "wait", "fetch", "cleanup"]
        sess = res.final_session_path
        pid = world.portal.participations_of(world.site["_id"])[0]["_id"]
        assert (sess / f"participation-{pid}-observations.xlsx").is_file()
        assert len(data_k_names(sess)) == 4


# ---------------------------------------------------------------------------
# Reprises : envoi coupé, jeton expiré, réseau, doublon
# ---------------------------------------------------------------------------

def _upload(sess, token, **kw):
    from pipeline import run_phase_upload
    return run_phase_upload(sess, night_meta(), dry_run=False, token=token,
                            participation_payload=participation_payload(), **kw)


class TestReprises:

    def test_envoi_coupe_puis_repris(self, world):
        """Un WAV refusé par S3 (3 essais) : pas d'analyse, pas de drapeau.
        La relance n'envoie que ce qui manque, puis lance l'analyse une fois."""
        from manifest import Manifest
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        names = data_k_names(sess)
        victim = names[2]
        portal.fail("PUT", rf"^/s3/.*/{victim}$", status=503, times=3)
        out = _upload(sess, world.token, max_workers=1)
        assert "1/6 WAV" in out["error"]
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        assert portal.compute_calls == []
        m = Manifest.load(sess)
        assert not m.flags["uploaded"]
        assert m.last_action("upload").status == "partial"
        on_portal = {f["titre"]: f for f in portal.wav_files(pid)}
        assert on_portal[victim]["disponible"] is False
        assert sum(f["disponible"] for f in on_portal.values()) == 5

        n_before = len(portal.calls("POST", r"^/fichiers$"))
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        resumed = [s for s in out["steps"] if s.get("step") == "resume_upload"]
        assert resumed and resumed[0]["already_uploaded"] == 5
        sent_again = portal.calls("POST", r"^/fichiers$")[n_before:]
        assert [c.json["titre"] for c in sent_again] == [victim]
        files = portal.wav_files(pid)
        assert len(files) == 6 and all(f["disponible"] for f in files)
        assert portal.compute_calls == [pid]
        assert len(portal.participations_of(world.site["_id"])) == 1
        assert Manifest.load(sess).flags["uploaded"]

    def test_crash_apres_creation_doublon_evite(self, world):
        """Participation créée et deux WAV partis, puis ChiroTool fermé avant
        d'écrire le manifest : la relance reprend la même participation."""
        from manifest import Manifest
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        names = data_k_names(sess)
        p = portal.add_participation(world.site, world.me, point=POINT,
                                     date_debut=START)
        for n in names[:2]:
            portal.add_uploaded_file(p, n, (sess / "Data_k" / n).read_bytes())
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        assert portal.calls("POST", r"^/sites/[0-9a-f]+/participations$") == []
        assert len(portal.participations_of(world.site["_id"])) == 1
        assert Manifest.load(sess).meta["vigiechiro_participation_id"] == p["_id"]
        sent = [c.json["titre"] for c in portal.calls("POST", r"^/fichiers$")]
        assert sorted(sent) == names[2:]
        # Formulaire repoussé sur la participation reprise.
        assert p["meteo"]["temperature_debut"] == 18
        assert portal.compute_calls == [p["_id"]]

    def test_nuit_d_un_autre_observateur_pas_reprise(self, world):
        """Même carré, point et jour, mais un autre compte : nouvelle
        participation sur le compte qui envoie."""
        portal = world.portal
        other, _tok = portal.add_user("autre")
        theirs = portal.add_participation(world.site, other, point=POINT,
                                          date_debut=START)
        sess = prepared_night(world, long_s=None)
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        parts = portal.participations_of(world.site["_id"])
        assert len(parts) == 2
        mine = [x for x in parts if x["_id"] != theirs["_id"]][0]
        assert mine["observateur"] == world.me["_id"]
        assert portal.wav_files(theirs["_id"]) == []

    def test_jeton_expire_pendant_l_envoi(self, world):
        """Le jeton expire après deux WAV : le lot s'arrête, rien n'est
        marqué envoyé ; avec un nouveau jeton la nuit reprend."""
        from manifest import Manifest
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"^/fichiers$", skip=2,
                    before=lambda: portal.expire_token(world.token))
        out = _upload(sess, world.token, max_workers=1)
        assert out.get("stop_batch") is True
        assert "jeton" in out["error"].lower()
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        assert portal.compute_calls == []
        assert not Manifest.load(sess).flags["uploaded"]
        # Après le 401, aucun autre WAV n'est tenté.
        assert len(portal.calls("POST", r"^/fichiers$")) == 3

        token2 = portal.new_token(world.me)
        out = _upload(sess, token2)
        assert out.get("error") is None, out
        assert len(portal.wav_files(pid)) == 6
        assert portal.compute_calls == [pid]

    def test_jeton_expire_avant_le_listing(self, world):
        """Participation connue, jeton déjà mort : arrêt du lot, aucun envoi."""
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"^/fichiers$", status=503, times=99)
        _upload(sess, world.token, max_workers=1)     # crée la participation
        portal.clear_faults()
        portal.expire_token(world.token)
        n = len(portal.requests)
        out = _upload(sess, world.token)
        assert out.get("stop_batch") is True
        assert all(r.status == 401 for r in portal.requests[n:])

    def test_reponse_perdue_a_la_creation(self, world):
        """Le portail crée la participation mais la réponse se perd : la
        nuit la retrouve au lieu d'en créer une seconde."""
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"^/sites/[0-9a-f]+/participations$",
                    lost_response=True)
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        assert len(portal.calls("POST", r"^/sites/[0-9a-f]+/participations$")) == 1
        parts = portal.participations_of(world.site["_id"])
        assert len(parts) == 1
        assert len(portal.wav_files(parts[0]["_id"])) == 6

    def test_reponse_perdue_au_lancement_de_l_analyse(self, world):
        """Lancement pris en compte, réponse perdue : l'état relu dit
        PLANIFIE, la nuit est envoyée et l'analyse n'est pas relancée."""
        from manifest import Manifest
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"/compute$", lost_response=True)
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        assert portal.compute_calls == [pid]
        assert len(portal.calls("POST", r"/compute$")) == 1
        assert Manifest.load(sess).flags["uploaded"]

    def test_portail_injoignable(self, world, monkeypatch):
        """Aucune connexion possible : erreur réseau typée, rien d'écrit."""
        import socket
        import vigiechiro_api
        from manifest import Manifest
        sess = prepared_night(world, long_s=None)
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{s.getsockname()[1]}/api/v1"
        s.close()
        monkeypatch.setattr(vigiechiro_api.VigieChiroClient.__init__,
                            "__defaults__", (dead, 0.1, "foreground"))
        with pytest.raises(vigiechiro_api.NetworkError):
            _upload(sess, world.token)
        m = Manifest.load(sess)
        assert not m.flags["uploaded"]
        assert "vigiechiro_participation_id" not in m.meta
        assert world.portal.participations_of(world.site["_id"]) == []

    def test_listing_en_echec_ne_vaut_pas_tout_envoye(self, world):
        """La liste des WAV déjà reçus ne répond pas : tout est envoyé,
        rien n'est déclaré déjà présent."""
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("GET", r"/pieces_jointes$", status=500, times=99)
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        assert len(portal.calls("POST", r"^/fichiers$")) == 6
        assert sorted(f["titre"] for f in portal.wav_files(pid)) == data_k_names(sess)
        assert portal.compute_calls == [pid]

    # Le classeur en écriture seule abandonné par l'exception est fermé par
    # le ramasse-miettes : avertissement d'openpyxl, sans effet.
    @pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
    def test_coupure_pendant_le_telechargement(self, world):
        """Réseau coupé en lisant les observations : erreur réseau, pas de
        tableur partiel ; la relance télécharge tout."""
        import vigiechiro_api
        from pipeline import run_phase_fetch, run_phase_wait
        portal = world.portal
        portal.ticks_to_finish = 1
        sess = prepared_night(world, long_s=None)
        names = data_k_names(sess)
        portal.tadarida.update({stem(n): [("Pippip", 0.9)] for n in names})
        assert _upload(sess, world.token).get("error") is None
        assert run_phase_wait(sess, world.token, poll_interval=1)["final_state"] == "FINI"
        portal.fail("GET", r"/donnees$", drop=True, times=99)
        with pytest.raises(vigiechiro_api.NetworkError):
            run_phase_fetch(sess, world.token)
        gc.collect()                  # avertissement émis ici, pas plus loin
        assert not list(sess.glob("participation-*.xlsx"))
        portal.clear_faults()
        res = run_phase_fetch(sess, world.token)
        assert res["n_contacts"] == 6


# ---------------------------------------------------------------------------
# Attente du traitement
# ---------------------------------------------------------------------------

class TestAttente:

    def test_traitement_en_erreur(self, world):
        from pipeline import run_phase_wait
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"/compute$", status=503)    # pas de lancement
        _upload(sess, world.token)
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        portal.processing_error[pid] = (
            "Traceback (most recent call last):\n  File x\n"
            "RuntimeError: tadaridaC a échoué\n")
        out = _upload(sess, world.token)                 # reprise : lancement
        assert out.get("error") is None, out
        res = run_phase_wait(sess, world.token, poll_interval=60)
        assert res["final_state"] == "ERREUR"
        assert res["treatment_message"] == "RuntimeError: tadaridaC a échoué"
        assert "tadaridaC" in res["error"]

    def test_jeton_expire_pendant_l_attente(self, world):
        """401 pendant l'attente : erreur de jeton tout de suite, pas trois
        heures de lectures ; la nuit n'est pas marquée analysée."""
        import vigiechiro_api
        from manifest import Manifest
        from pipeline import run_phase_wait
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        assert _upload(sess, world.token).get("error") is None
        portal.expire_token(world.token)
        n = len(portal.requests)
        with pytest.raises(vigiechiro_api.TokenExpiredError):
            run_phase_wait(sess, world.token, poll_interval=60)
        assert len(portal.requests) - n == 1
        assert not Manifest.load(sess).flags["analyzed"]

    def test_lecture_d_etat_en_echec_puis_fin(self, world):
        """Une lecture d'état en 500 pendant l'attente : on attend la
        suivante, sans relances en rafale."""
        from pipeline import run_phase_wait
        portal = world.portal
        portal.ticks_to_finish = 3
        sess = prepared_night(world, long_s=None)
        assert _upload(sess, world.token).get("error") is None
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        portal.fail("GET", rf"^/participations/{pid}$", status=500, times=2)
        res = run_phase_wait(sess, world.token, poll_interval=60)
        assert res == {"phase": "wait", "final_state": "FINI"}


# ---------------------------------------------------------------------------
# Envoi en plusieurs parts
# ---------------------------------------------------------------------------

class TestMultipart:

    def test_wav_envoyes_en_parts(self, world, monkeypatch):
        import vigiechiro_api
        portal = world.portal
        monkeypatch.setattr(vigiechiro_api.VigieChiroClient.upload_wav,
                            "__defaults__", (None, 32 * 1024))
        sess = prepared_night(world, long_s=None)
        out = _upload(sess, world.token)
        assert out.get("error") is None, out
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        for f in portal.wav_files(pid):
            local = (sess / "Data_k" / f["titre"]).read_bytes()
            assert "s3_upload_multipart_id" in f
            assert portal.s3[f["s3_id"]] == local
        # 76 800 octets de son + en-tête : 3 parts de 32 Kio par WAV.
        assert len(portal.calls("PUT", r"/multipart$")) == 3 * 6
        finals = [c for c in portal.calls("POST", r"^/fichiers/[0-9a-f]+$")]
        assert all(len(c.json["parts"]) == 3 for c in finals)

    def test_part_refusee_abandonne_la_fiche(self, world, tmp_path):
        from vigiechiro_api import ApiError, VigieChiroClient
        portal = world.portal
        p = portal.add_participation(world.site, world.me, point=POINT,
                                     date_debut=START)
        wav = tmp_path / f"Car{SITE}-2026-Pass2-{POINT}-{SERIE}_20260624_213000_000.wav"
        _write_wav(wav, 0.1, sr=38400)
        portal.fail("PUT", r"^/s3/", status=403)
        client = VigieChiroClient(world.token)
        with pytest.raises(ApiError, match="refusée HTTP 403"):
            client.upload_wav(p["_id"], wav, multipart_threshold=4096)
        assert len(portal.calls("DELETE", r"^/fichiers/")) == 1
        assert portal.wav_files(p["_id"]) == []          # pas de fiche orpheline
        res = client.upload_wav(p["_id"], wav, multipart_threshold=4096)
        assert res["multipart"] is True
        assert portal.s3[portal.wav_files(p["_id"])[0]["s3_id"]] == wav.read_bytes()

    def test_finalisation_deja_faite(self, world, tmp_path):
        """Réponse de finalisation perdue : la relance reçoit 409, c'est un
        succès, pas un fichier à renvoyer."""
        from vigiechiro_api import VigieChiroClient
        portal = world.portal
        p = portal.add_participation(world.site, world.me, point=POINT,
                                     date_debut=START)
        wav = tmp_path / f"Car{SITE}-2026-Pass2-{POINT}-{SERIE}_20260624_213000_000.wav"
        _write_wav(wav, 0.05, sr=38400)
        portal.fail("POST", r"^/fichiers/[0-9a-f]+$", lost_response=True)
        res = VigieChiroClient(world.token).upload_wav(p["_id"], wav)
        assert res["_id"] and not res.get("already_done")
        assert len(portal.calls("POST", r"^/fichiers/[0-9a-f]+$")) == 2
        res2 = VigieChiroClient(world.token).upload_wav(p["_id"], wav)
        assert res2["already_done"] is True


# ---------------------------------------------------------------------------
# Identifications et participation recalculée
# ---------------------------------------------------------------------------

def _analysed_night(world, monkeypatch):
    """Nuit envoyée, analysée et téléchargée ; vue de validation ouverte."""
    from pipeline import run_phase_fetch, run_phase_wait
    portal = world.portal
    portal.ticks_to_finish = 1
    sess = prepared_night(world, long_s=None)
    names = data_k_names(sess)
    portal.tadarida.update({stem(n): [("Pippip", 0.6), ("Nyclei", 0.4)]
                            for n in names})
    assert _upload(sess, world.token).get("error") is None
    assert run_phase_wait(sess, world.token, poll_interval=1)["final_state"] == "FINI"
    res = run_phase_fetch(sess, world.token)
    shown: list = []
    fake = validation_view(sess, Path(res["path"]), monkeypatch, shown)
    fake.token = world.token
    pid = portal.participations_of(world.site["_id"])[0]["_id"]
    return sess, names, fake, shown, pid


class TestIdentifications:

    def test_deux_taxons_d_un_meme_son(self, world, monkeypatch):
        """Deux contacts du même WAV, même début et même fin : chacun part
        sur son index natif."""
        portal = world.portal
        sess, names, fake, shown, pid = _analysed_night(world, monkeypatch)
        assert len(fake.row_keys) == 12
        i1 = row_of(fake, stem(names[0]), "Pippip")
        i2 = row_of(fake, stem(names[0]), "Nyclei")
        fake._apply_to_row(i1, "Pippip", "SUR")
        fake._apply_to_row(i2, "Myosp", "POSSIBLE")
        push(fake)
        d = {x["titre"]: x for x in portal.donnees_of(pid)}[stem(names[0])]
        o1, o2 = d["observations"]
        assert (o1["observateur_taxon"], o1["observateur_probabilite"]) == (
            portal.taxon_id("Pippip"), "SUR")
        assert (o2["observateur_taxon"], o2["observateur_probabilite"]) == (
            portal.taxon_id("Myosp"), "POSSIBLE")

    def test_participation_recalculee(self, world, monkeypatch):
        """Le traitement est relancé sur le portail : les données sont
        recréées avec d'autres identifiants. L'envoi suivant reçoit 404,
        s'arrête, et aucune ligne n'est marquée envoyée."""
        from pipeline import run_phase_fetch
        portal = world.portal
        sess, names, fake, shown, pid = _analysed_night(world, monkeypatch)
        i0 = row_of(fake, stem(names[0]), "Pippip")
        fake._apply_to_row(i0, "Pippip", "SUR")
        push(fake)
        assert fake.sync_state[fake.row_keys[i0]]["state"] == "synced"

        portal.process_now(pid)                   # relance sur le portail
        i1 = row_of(fake, stem(names[1]), "Pippip")
        i2 = row_of(fake, stem(names[2]), "Pippip")
        fake._apply_to_row(i1, "Pippip", "SUR")
        fake._apply_to_row(i2, "Pippip", "PROBABLE")
        n_patch = len(portal.calls("PATCH", r"^/donnees/"))
        n_shown = len(shown)
        args = push(fake)
        results, stopped = args[0], args[5]
        assert stopped                                  # lot arrêté, dit
        assert not any(r[0] == "synced" for r in results.values())
        new_patches = portal.calls("PATCH", r"^/donnees/")[n_patch:]
        assert [c.status for c in new_patches] == [404]  # arrêt au premier
        assert portal.bilan_runs == [pid]                # pas de bilan relancé
        for i in (i1, i2):
            assert fake.sync_state.get(fake.row_keys[i], {}).get("state") != "synced"
        assert shown[n_shown:] and shown[-1][0] == "showwarning"
        # Aucune observation recréée ne porte d'identification.
        assert not any(o.get("observateur_taxon")
                       for d in portal.donnees_of(pid) for o in d["observations"])

        # Tableur retéléchargé : l'envoi repart sur les nouvelles données.
        res = run_phase_fetch(sess, world.token, force=True)
        fresh = validation_view(sess, Path(res["path"]), monkeypatch, [])
        fresh.token = world.token
        fresh._apply_to_row(row_of(fresh, stem(names[1]), "Pippip"), "Pippip", "SUR")
        args = push(fresh)
        assert args[5] is None
        assert [r[0] for r in args[0].values()] == ["synced"]

    @pytest.mark.xfail(strict=True, reason=(
        "constat E2E : après une relance du traitement sur le portail, "
        "l'interface ne permet pas de retélécharger un tableur déjà présent "
        "(Réparer : « xlsx déjà présent ») et la copie _KG garde son "
        "appariement périmé : chaque envoi suivant reçoit 404. Décision "
        "produit attendue."))
    def test_recalcul_puis_retelechargement_par_l_interface(
            self, world, monkeypatch):
        """Ce que l'utilisateur peut faire après le message « retéléchargez » :
        Vérifier / Réparer, puis rouvrir la validation. L'envoi doit repartir."""
        from gui_validation import find_observations_xlsx
        from repair import diagnose_and_repair_session
        portal = world.portal
        sess, names, fake, shown, pid = _analysed_night(world, monkeypatch)
        fake._apply_to_row(row_of(fake, stem(names[0]), "Pippip"), "Pippip", "SUR")
        push(fake)
        portal.process_now(pid)                   # relance sur le portail

        view = validation_view(sess, find_observations_xlsx(sess, "KG"),
                               monkeypatch, shown)
        view.token = world.token
        view._apply_to_row(row_of(view, stem(names[1]), "Pippip"), "Pippip", "SUR")
        assert push(view)[5]                      # arrêté : données recréées

        diagnose_and_repair_session(sess, world.token, apply=True)
        view = validation_view(sess, find_observations_xlsx(sess, "KG"),
                               monkeypatch, shown)
        view.token = world.token
        view._apply_to_row(row_of(view, stem(names[1]), "Pippip"), "Pippip", "SUR")
        args = push(view)
        assert args[5] is None
        assert [r[0] for r in args[0].values()] == ["synced"]

    def test_sans_sidecar_appariement_a_l_envoi(self, world, monkeypatch):
        """Tableur reçu sans fichier d'appariement : l'envoi relit les
        données de la participation pour retrouver chaque ligne."""
        portal = world.portal
        sess, names, fake, shown, pid = _analysed_night(world, monkeypatch)
        side = fake.xlsx_path.with_suffix(".sync.json")
        side.unlink()
        bare = validation_view(sess, fake.xlsx_path, monkeypatch, shown)
        bare.token = world.token
        assert not bare.mappable and bare._participation_id == pid
        i = row_of(bare, stem(names[3]), "Nyclei")
        bare._apply_to_row(i, "Nyclei", "PROBABLE")
        args = push(bare)
        assert [r[0] for r in args[0].values()] == ["synced"]
        d = {x["titre"]: x for x in portal.donnees_of(pid)}[stem(names[3])]
        assert d["observations"][1]["observateur_probabilite"] == "PROBABLE"
        assert bare.mappable and len(bare.row_keys) == 12


# ---------------------------------------------------------------------------
# Vérifier / Réparer
# ---------------------------------------------------------------------------

class TestReparer:

    def test_analyse_jamais_lancee_puis_tableur(self, world):
        """WAV tous reçus, analyse jamais lancée : Réparer la lance sur
        confirmation, puis télécharge le tableur une fois l'analyse finie."""
        from manifest import Manifest
        from repair import diagnose_and_repair_session
        portal = world.portal
        portal.ticks_to_finish = 1
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"/compute$", status=503)
        out = _upload(sess, world.token)
        assert "lancement de l'analyse" in out["error"]
        pid = portal.participations_of(world.site["_id"])[0]["_id"]

        dry = diagnose_and_repair_session(sess, world.token)
        assert dry["coverage_ok"] and "trigger_compute" in dry["suggested_actions"]
        assert portal.compute_calls == []
        rep = diagnose_and_repair_session(sess, world.token, apply=True,
                                          allow_trigger=True, confirm_trigger=True)
        assert "trigger_compute" in rep["applied_actions"], rep
        assert portal.compute_calls == [pid]

        rep = diagnose_and_repair_session(sess, world.token, apply=True)
        assert rep["traitement_etat"] == "FINI"
        assert "fetch_xlsx" in rep["applied_actions"], rep
        assert (sess / f"participation-{pid}-observations.xlsx").is_file()
        m = Manifest.load(sess)
        assert m.flags["uploaded"] and m.flags["analyzed"]

    def test_listing_indisponible_sonde_409(self, world):
        """Liste des fichiers en panne : la sonde POST /fichiers confirme
        (409) que les WAV sont reçus, et l'analyse part."""
        from repair import diagnose_and_repair_session
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"/compute$", status=503)
        _upload(sess, world.token)
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        portal.fail("GET", r"/pieces_jointes$", status=500, times=99)
        rep = diagnose_and_repair_session(sess, world.token, apply=True,
                                          allow_trigger=True, confirm_trigger=True)
        assert rep["registration_via"] == "409_probe", rep
        assert portal.compute_calls == [pid]
        assert len(portal.wav_files(pid)) == 6       # la sonde n'a rien laissé

    def test_sonde_absente_ne_lance_rien(self, world):
        """Rien n'est reçu et la liste est en panne : la sonde crée puis
        supprime sa fiche, et l'analyse ne part pas."""
        from repair import diagnose_and_repair_session
        portal = world.portal
        sess = prepared_night(world, long_s=None)
        portal.fail("POST", r"^/fichiers$", status=503, times=99)
        _upload(sess, world.token, max_workers=1)
        portal.clear_faults()
        pid = portal.participations_of(world.site["_id"])[0]["_id"]
        portal.fail("GET", r"/pieces_jointes$", status=500, times=99)
        rep = diagnose_and_repair_session(sess, world.token, apply=True,
                                          allow_trigger=True, confirm_trigger=True)
        assert "trigger_compute" not in rep["applied_actions"]
        assert portal.compute_calls == []
        assert portal.wav_files(pid) == []
        assert len(portal.calls("DELETE", r"^/fichiers/")) >= 1


# ---------------------------------------------------------------------------
# Sync API du registre
# ---------------------------------------------------------------------------

class TestSyncApi:

    def _world(self, world):
        from registry import Registry
        portal = world.portal
        me = world.me
        site = world.site
        other_site = portal.add_site("999002", me, protocole=OTHER_PROTOCOLE_ID)
        day = datetime(2026, 7, 1, 21, 0)
        p_linked = portal.add_participation(site, me, point="Z1", date_debut=day,
                                            etat="FINI")
        p_fuzzy = portal.add_participation(site, me, point="Z6",
                                           date_debut=day, etat="EN_COURS")
        p_down = portal.add_participation(site, me, point="Z2",
                                          date_debut=day, etat="PLANIFIE")
        p_ghost = portal.add_participation(site, me, point="Z9",
                                           date_debut=day, etat="FINI")
        portal.add_participation(other_site, me, point="Z1", date_debut=day,
                                 etat="FINI")
        # Assez de nuits pour lire plusieurs pages en parallèle.
        for k in range(150):
            portal.add_participation(site, me, point="Z3",
                                     date_debut=day - timedelta(days=k + 1))
        reg = Registry(world.tmp / "espace")
        base = {"n_site_tadarida": SITE, "date_debut": "2026-07-01",
                "n_passage": 1, "nom_contrat": "Contrat test"}
        reg.upsert_session({**base, "id": "nuit_liee", "n_point_fixe": "Z1",
                            "vigiechiro_participation_id": p_linked["_id"],
                            "uploaded": 1})
        reg.upsert_session({**base, "id": "nuit_floue", "n_point_fixe": "Z6"})
        reg.upsert_session({**base, "id": "nuit_avancee", "n_point_fixe": "Z2",
                            "vigiechiro_participation_id": p_down["_id"],
                            "uploaded": 1, "analyzed": 1})
        reg.upsert_session({**base, "id": "nuit_locale", "n_point_fixe": "Z4"})
        ids = dict(linked=p_linked["_id"], fuzzy=p_fuzzy["_id"],
                   down=p_down["_id"], ghost=p_ghost["_id"])
        return reg, ids

    def test_apercu_puis_application(self, world):
        reg, ids = self._world(world)
        try:
            before = {s["id"]: dict(s) for s in reg.all_sessions()}
            res = reg.sync_from_api(world.token, apply_changes=False)
            assert res["errors"] == []
            assert res["total_fetched"] == 155
            assert res["other_protocols"] == 1
            # Aperçu : rien n'est écrit.
            assert {s["id"]: dict(s) for s in reg.all_sessions()} == before
            ghosts = {g["participation_id"] for g in res["ghosts"]}
            assert ids["ghost"] in ghosts and len(ghosts) == 151
            assert ids["fuzzy"] not in ghosts and ids["linked"] not in ghosts
            upd = {u["id"]: u["_full_changes"] for u in res["updates"]}
            assert upd["nuit_liee"]["analyzed"] == 1
            assert upd["nuit_liee"]["source"] == "synced"
            assert upd["nuit_floue"]["vigiechiro_participation_id"] == ids["fuzzy"]
            assert upd["nuit_floue"]["uploaded"] == 1
            assert "analyzed" not in upd["nuit_floue"]
            assert "analyzed" not in upd["nuit_avancee"]
            assert upd["nuit_avancee"]["api_etat"] == "PLANIFIE"
            assert "nuit_locale" not in upd

            reg.apply_sync_result(res)
            rows = {s["id"]: s for s in reg.all_sessions()}
            assert rows["nuit_liee"]["analyzed"] == 1
            assert rows["nuit_liee"]["source"] == "synced"
            assert rows["nuit_floue"]["source"] == "synced"
            assert rows["nuit_floue"]["vigiechiro_participation_id"] == ids["fuzzy"]
            assert rows["nuit_floue"]["uploaded"] == 1
            assert rows["nuit_floue"]["analyzed"] == 0
            assert rows["nuit_avancee"]["analyzed"] == 1      # jamais rétrogradé
            assert rows["nuit_locale"]["source"] == "local"
            ghost = rows[f"ghost_{ids['ghost']}"]
            assert ghost["source"] == "server" and ghost["analyzed"] == 1
            assert ghost["n_point_fixe"] == "Z9" and ghost["n_site_tadarida"] == SITE

            # Seconde Sync : plus rien à changer pour les nuits locales.
            res2 = reg.sync_from_api(world.token)
            assert not [u for u in res2["updates"]
                        if u["id"] in ("nuit_liee", "nuit_floue", "nuit_avancee")]
        finally:
            reg.close()

    def test_jeton_expire(self, world):
        reg, _ids = self._world(world)
        try:
            world.portal.expire_token(world.token)
            res = reg.sync_from_api(world.token)
            assert res["errors"] and res["updates"] == [] and res["ghosts"] == []
            assert all(s["source"] == "local" for s in reg.all_sessions())
        finally:
            reg.close()


# ---------------------------------------------------------------------------
# Carte : résoudre un carré, ajouter un point
# ---------------------------------------------------------------------------

class TestAjoutPoint:

    def _carre_d_autrui(self, world):
        portal = world.portal
        owner, _tok = portal.add_user("proprietaire")
        hab = {"date": "Mon, 01 Jun 2026 00:00:00 GMT", "type": "prairie"}
        site = portal.add_site("999003", owner, lat=45.0, lon=5.0)
        # Enregistré comme le ferait le portail : date relue en ISO 8601.
        loc = portal.localite("A1", 45.0, 5.0, habitats=[
            {**hab, "date": "2026-06-01T00:00:00"}])
        site["localites"] = [loc]
        return site

    def test_resolution_puis_ajout(self, world):
        from vigiechiro_api import VigieChiroClient
        portal = world.portal
        site = self._carre_d_autrui(world)
        client = VigieChiroClient(world.token)
        info = client.resolve_carre(45.0005, 5.0005)
        assert info["exists"] and not info["is_mine"]
        assert info["owner"] == "proprietaire"
        assert info["grille"]["numero"] == "999003"
        assert [p["nom"] for p in info["points"]] == ["A1"]
        etag = site["_etag"]
        client.add_localite(site["_id"], "Z7", 45.001, 5.002)
        put = portal.calls("PUT", r"/localites$")
        assert len(put) == 1 and put[0].headers.get("if-match") == etag
        sent = put[0].json["localites"]
        assert sent[0]["habitats"][0]["date"] == "Mon, 01 Jun 2026 00:00:00 GMT"
        noms = [loc["nom"] for loc in site["localites"]]
        assert noms == ["A1", "Z7"]
        assert site["localites"][1]["geometries"]["geometries"][0][
            "coordinates"] == [45.001, 5.002]

    def test_nom_deja_pris(self, world):
        from vigiechiro_api import VigieChiroClient
        site = self._carre_d_autrui(world)
        with pytest.raises(ValueError, match="existe déjà"):
            VigieChiroClient(world.token).add_localite(site["_id"], "a1", 45.0, 5.0)
        assert world.portal.calls("PUT", r"/localites$") == []

    def test_ajout_simultane_detecte(self, world):
        """Un autre poste écrit juste après nous (dernier qui écrit gagne) :
        le point disparu est signalé."""
        from vigiechiro_api import ApiError, VigieChiroClient
        portal = world.portal
        site = self._carre_d_autrui(world)

        def other_writer(s):
            s["localites"] = [loc for loc in s["localites"] if loc["nom"] != "Z7"]
            s["localites"].append(portal.localite("Z8", 45.01, 5.01))
        portal.on_localites_put = other_writer
        with pytest.raises(ApiError, match="Z7 absent"):
            VigieChiroClient(world.token).add_localite(site["_id"], "Z7", 45.001, 5.002)

    def test_creation_de_carre(self, world):
        from vigiechiro_api import VigieChiroClient
        portal = world.portal
        cell = portal.add_cell("999004", 44.0, 3.0)
        client = VigieChiroClient(world.token)
        info = client.resolve_carre(44.0, 3.0)
        assert info["grille"]["_id"] == cell["_id"] and not info["exists"]
        site = client.create_pointfixe_site(cell["_id"])
        assert site["titre"].endswith("-999004")
        found = client.find_site_by_numero("999004")
        assert found is not None and found.id == site["_id"]
