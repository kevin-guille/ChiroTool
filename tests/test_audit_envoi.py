"""Audit du 2026-12-18, lot C : envoi au portail.

Client du portail simulé : aucune requête réseau. Chaque classe porte le
numéro du constat de l'audit.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


SUMMARY_HEADER = (
    "DATE,TIME,LAT,NS,LON,EW,POWER(V),TEMP(C),#FSFILES,#ZCFILES,#SCRUBBED\n")


def _summary_line(day: str, clock: str, temp: float) -> str:
    return f"{day},{clock},45.0,N,5.0,E,4.1,{temp},1,0,0\n"


def _wav(folder: Path, *, site="130286", point="Z5", passage=2,
         stamp="20260624_210000", suffix="_000") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    name = (f"Car{site}-2026-Pass{passage}-{point}-2MU08016_"
            f"{stamp}{suffix}.wav")
    (folder / name).write_bytes(b"RIFF")
    return name


def _meta(*, site="130286", point="Z5", passage=2,
          date_debut=datetime(2026, 6, 24, 21, 0)):
    from naming import SessionMeta
    return SessionMeta(
        date_debut=date_debut, n_site_tadarida=site, n_point_fixe=point,
        n_passage=passage, n_enregistreur=23, n_serie="2MU08016",
        nom_contrat="ASF")


def _write_manifest(session: Path, *, meta: dict | None = None,
                    flags: dict | None = None, actions=None) -> None:
    from manifest import Manifest
    session.mkdir(parents=True, exist_ok=True)
    m = Manifest.load_or_create(session)
    if meta:
        m.set_meta(**meta)
    for a in actions or []:
        m.record_action(a["type"], params=a.get("params"),
                        status=a.get("status", "ok"))
    # Après les actions : record_action pose ses propres drapeaux.
    for k, v in (flags or {}).items():
        m.flags[k] = v
    m.save(session)


class _Portal:
    """Portail simulé. Toute méthode non prévue lève : pas de réseau."""

    def __init__(self, *, etat="", sites=None, listing=None,
                 upload_error=None):
        self.etat = etat
        self.sites = dict(sites or {})
        self.listing = listing
        self.upload_error = upload_error
        self.created: list[tuple[str, dict]] = []
        self.uploaded: list[str] = []
        self.triggered: list[str] = []
        self.site_lookups: list[str] = []
        self.downloads: list[tuple[str, str]] = []

    def install(self, monkeypatch):
        from vigiechiro_api import VigieChiroClient
        portal = self

        def no_network(self, *a, **k):
            raise AssertionError(f"requête réseau inattendue : {a}")

        monkeypatch.setattr(VigieChiroClient, "_request", no_network)
        monkeypatch.setattr(VigieChiroClient, "me",
                            lambda self: {"_id": "moi"})
        monkeypatch.setattr(VigieChiroClient, "iter_site_participations",
                            lambda self, site_id, **k: iter(()))
        monkeypatch.setattr(VigieChiroClient, "iter_participations",
                            lambda self, **k: iter(()))

        def find_site_by_numero(self, numero):
            portal.site_lookups.append(str(numero))
            site_id = portal.sites.get(str(numero))
            if site_id is None:
                return None
            return SimpleNamespace(id=site_id, numero=str(numero))

        def create_participation(self, site_id, **kwargs):
            portal.created.append((site_id, kwargs))
            return {"_id": f"P{len(portal.created)}"}

        def list_participation_files(self, pid, progress=None):
            if isinstance(portal.listing, Exception):
                raise portal.listing
            return list(portal.listing or [])

        def upload_wav(self, pid, path, on_progress=None, **k):
            portal.uploaded.append(Path(path).name)
            if portal.upload_error is not None:
                raise portal.upload_error
            return {"_id": "f", "titre": Path(path).name}

        def trigger_compute(self, pid):
            portal.triggered.append(pid)
            return {}

        def download(self, pid, dst, on_progress=None):
            portal.downloads.append((pid, Path(dst).name))
            Path(dst).write_bytes(b"PK")
            return {"n_files": 1, "n_contacts": 3}

        monkeypatch.setattr(VigieChiroClient, "find_site_by_numero",
                            find_site_by_numero)
        monkeypatch.setattr(VigieChiroClient, "create_participation",
                            create_participation)
        monkeypatch.setattr(VigieChiroClient, "list_participation_files",
                            list_participation_files)
        monkeypatch.setattr(VigieChiroClient, "upload_wav", upload_wav)
        monkeypatch.setattr(VigieChiroClient, "trigger_compute",
                            trigger_compute)
        monkeypatch.setattr(VigieChiroClient, "participation_status",
                            lambda self, pid: {"etat": portal.etat})
        monkeypatch.setattr(VigieChiroClient,
                            "download_observations_as_xlsx", download)
        return self


# ---------------------------------------------------------------------------
# #4 : envoi groupé, Summary cumulatif
# ---------------------------------------------------------------------------

class TestBatchSummaryIsBoundedByTheNight:
    """Sans listing des WAV, le Summary est borné par la date de la méta."""

    def _night(self, tmp_path, lines: list[str],
               date_debut="2026-06-24T21:00:00") -> Path:
        sess = tmp_path / "nuit"
        _wav(sess / "Data_k")
        (sess / "SM4BAT_Summary.txt").write_text(
            SUMMARY_HEADER + "".join(lines), encoding="utf-8")
        _write_manifest(sess, meta={
            "date_debut": date_debut, "n_site_tadarida": "130286",
            "n_point_fixe": "Z5", "n_passage": 2, "n_serie": "2MU08016"})
        return sess

    def _cumulative(self) -> list[str]:
        # Carte SD non formatée : du 10 au 25 juin.
        return [
            _summary_line("2026-06-10", "19:00:00", 25.0),
            _summary_line("2026-06-11", "06:00:00", 14.0),
            _summary_line("2026-06-17", "20:00:00", 22.0),
            _summary_line("2026-06-18", "05:30:00", 13.0),
            _summary_line("2026-06-24", "20:30:00", 19.0),
            _summary_line("2026-06-25", "05:45:00", 12.0),
        ]

    def test_only_the_night_of_the_wavs_is_sent(self, tmp_path):
        from chiro_core import recording_conditions_for_upload
        sess = self._night(tmp_path, self._cumulative())
        got = recording_conditions_for_upload(sess, None)
        assert got["date_debut"] == datetime(2026, 6, 24, 20, 30)
        assert got["date_fin"] == datetime(2026, 6, 25, 5, 45)
        assert got["meteo"]["temperature_debut"] == 19
        assert got["meteo"]["temperature_fin"] == 12

    def test_night_absent_from_summary_sends_nothing_invented(self, tmp_path):
        from chiro_core import recording_conditions_for_upload
        sess = self._night(tmp_path, self._cumulative()[:4])
        got = recording_conditions_for_upload(sess, None)
        assert got.get("date_debut") is None
        assert got.get("date_fin") is None
        assert not (got.get("meteo") or {}).get("temperature_debut")
        assert not (got.get("meteo") or {}).get("temperature_fin")

    def test_first_wav_after_midnight_belongs_to_the_evening(self, tmp_path):
        from chiro_core import recording_conditions_for_upload
        sess = self._night(tmp_path, self._cumulative(),
                           date_debut="2026-06-25T00:40:00")
        got = recording_conditions_for_upload(sess, None)
        assert got["date_debut"] == datetime(2026, 6, 24, 20, 30)

    def test_single_night_summary_is_unchanged(self, tmp_path):
        from chiro_core import recording_conditions_for_upload
        sess = self._night(tmp_path, self._cumulative()[4:],
                           date_debut="2026-06-24T00:00:00")
        got = recording_conditions_for_upload(sess, None)
        assert got["date_debut"] == datetime(2026, 6, 24, 20, 30)
        assert got["date_fin"] == datetime(2026, 6, 25, 5, 45)
        assert got["meteo"]["temperature_debut"] == 19


# ---------------------------------------------------------------------------
# #36 : n° de série de l'enregistreur dans le lot
# ---------------------------------------------------------------------------

class TestBatchSendsTheRecorderSerial:
    def test_serial_from_the_meta(self, tmp_path, monkeypatch):
        from chiro_core import recording_conditions_for_upload

        class _Mat:
            modele = "SM4BAT-FS"
            micro_modele = None
            hauteur_m = None
            stereo = False
            micro2_modele = None

            def is_empty(self):
                return False

        monkeypatch.setattr("materiels.find_by_id", lambda mats, i: _Mat())
        monkeypatch.setattr("materiels.load_materiels", lambda: [])
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={"n_serie": "SMU03126",
                                    "n_enregistreur": 7})
        got = recording_conditions_for_upload(sess, 7)
        cfg = got["configuration"]
        assert cfg["detecteur_enregistreur_type"] == "SM4BAT-FS"
        assert cfg["detecteur_enregistreur_serie"] == "SMU03126"

    def test_serial_saved_by_the_form_wins(self, tmp_path):
        from chiro_core import recording_conditions_for_upload
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={
            "n_serie": "SMU03126",
            "participation_payload": {
                "detecteur_enregistreur_type": "SM4BAT-FS",
                "detecteur_enregistreur_serie": "SMU99999"}})
        got = recording_conditions_for_upload(sess, None)
        assert got["configuration"]["detecteur_enregistreur_serie"] == (
            "SMU99999")


# ---------------------------------------------------------------------------
# #5 : identifiant de carré d'un autre n°
# ---------------------------------------------------------------------------

class TestSquareIdFollowsTheSquareNumber:
    def _night(self, tmp_path, *, site_meta: dict) -> Path:
        sess = tmp_path / "nuit"
        _wav(sess / "Data_k", site="130287")
        _write_manifest(sess, meta={
            "n_site_tadarida": "130287", "n_point_fixe": "Z5",
            "n_passage": 2, **site_meta})
        return sess

    def test_stale_id_without_number_is_resolved_again(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        # Point de la carte pris sur 130286, carré corrigé ensuite à la main.
        sess = self._night(
            tmp_path, site_meta={"vigiechiro_site_id": "site_130286"})
        portal = _Portal(sites={"130287": "site_130287"}).install(
            monkeypatch)
        res = run_phase_upload(sess, _meta(site="130287"), dry_run=False,
                               token="x" * 32, max_workers=1)
        assert not res.get("error"), res
        assert [c[0] for c in portal.created] == ["site_130287"]
        meta = Manifest.load(sess).meta
        assert meta["vigiechiro_site_id"] == "site_130287"
        assert meta["vigiechiro_site_numero"] == "130287"

    def test_stale_id_with_another_number_is_resolved_again(
            self, tmp_path, monkeypatch):
        from pipeline import run_phase_upload
        sess = self._night(tmp_path, site_meta={
            "vigiechiro_site_id": "site_130286",
            "vigiechiro_site_numero": "130286"})
        portal = _Portal(sites={"130287": "site_130287"}).install(
            monkeypatch)
        run_phase_upload(sess, _meta(site="130287"), dry_run=False,
                         token="x" * 32, max_workers=1)
        assert [c[0] for c in portal.created] == ["site_130287"]

    def test_id_of_the_same_number_is_reused_without_lookup(
            self, tmp_path, monkeypatch):
        from pipeline import run_phase_upload
        sess = self._night(tmp_path, site_meta={
            "vigiechiro_site_id": "site_carte",
            "vigiechiro_site_numero": "130287"})
        portal = _Portal(sites={}).install(monkeypatch)
        run_phase_upload(sess, _meta(site="130287"), dry_run=False,
                         token="x" * 32, max_workers=1)
        assert portal.site_lookups == []
        assert [c[0] for c in portal.created] == ["site_carte"]

    def test_map_point_stores_its_square_number(self, monkeypatch):
        import gui_app
        import gui_map
        from manifest import Manifest
        from point_selection import PointSelection
        monkeypatch.setattr(gui_map, "load_active_point", lambda: None)
        m = Manifest()
        meta = _meta(site="130286", point="Z4")
        meta._point_selection = PointSelection(
            site_numero="130286", point_code="Z4", lat=47.1, lon=4.9,
            site_id="site_z4", provenance="created")
        gui_app.ChiroToolApp._merge_point_selection_into_manifest(m, meta)
        assert m.meta["vigiechiro_site_id"] == "site_z4"
        assert m.meta["vigiechiro_site_numero"] == "130286"

    def test_alignment_drops_the_stored_number_with_the_id(self):
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        m = Manifest(session_id="n")
        m.meta.update(n_site_tadarida="130287", n_point_fixe="Z5",
                      n_passage=2, vigiechiro_site_id="s",
                      vigiechiro_site_numero="130287")
        align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2})
        assert "vigiechiro_site_id" not in m.meta
        assert "vigiechiro_site_numero" not in m.meta


# ---------------------------------------------------------------------------
# #9 : tableur d'une autre participation
# ---------------------------------------------------------------------------

class TestTableOfAnotherParticipation:
    def test_fetch_is_not_skipped_by_another_participation(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_fetch
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={"vigiechiro_participation_id": "P_NEW"})
        (sess / "participation-P_OLD-observations.xlsx").write_bytes(b"PK")
        portal = _Portal().install(monkeypatch)
        res = run_phase_fetch(sess, token="x" * 32)
        assert not res.get("skipped"), res
        assert portal.downloads == [
            ("P_NEW", "participation-P_NEW-observations.xlsx")]
        assert Manifest.load(sess).flags["analyzed"] is True

    def test_fetch_still_skips_the_table_of_this_participation(
            self, tmp_path, monkeypatch):
        from pipeline import run_phase_fetch
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={"vigiechiro_participation_id": "P_NEW"})
        (sess / "participation-P_NEW-observations_KG.xlsx").write_bytes(b"PK")
        portal = _Portal().install(monkeypatch)
        res = run_phase_fetch(sess, token="x" * 32)
        assert res.get("skipped")
        assert portal.downloads == []

    def test_analysed_night_with_old_table_fetches_the_new_one(
            self, tmp_path, monkeypatch):
        from pipeline import run_phase_upload, upload_followup
        sess = tmp_path / "nuit"
        _wav(sess / "Data_k")
        _write_manifest(sess, meta={
            "vigiechiro_site_id": "s", "vigiechiro_site_numero": "130286",
            "vigiechiro_participation_id": "P_NEW",
            "vigiechiro_participation_date": "2026-06-24"})
        (sess / "participation-P_OLD-observations.xlsx").write_bytes(b"PK")
        _Portal(etat="TERMINE").install(monkeypatch)
        monkeypatch.setattr(
            "vigiechiro_api.VigieChiroClient.get_participation",
            lambda self, pid: SimpleNamespace(
                raw={"_id": pid, "observateur": {"_id": "moi"}}))
        res = run_phase_upload(sess, _meta(), dry_run=False, token="x" * 32)
        step = next(s for s in res["steps"]
                    if s.get("step") == "skip_wav_listing")
        assert step["has_xlsx"] is False
        assert upload_followup(res) == "fetch"

    def _aligned_night(self, tmp_path) -> Path:
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={
            "n_site_tadarida": "130287", "n_point_fixe": "Z5",
            "n_passage": 2, "vigiechiro_participation_id": "P_OLD"},
            flags={"uploaded": True, "analyzed": True})
        (sess / "participation-P_OLD-observations.xlsx").write_bytes(b"PK")
        m = Manifest.load(sess)
        changed = align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2})
        assert "participation de l'ancien carré écartée" in changed
        m.save(sess)
        return sess

    def test_repair_does_not_reread_a_discarded_participation(self, tmp_path):
        from repair import (
            diagnose_and_repair_session, participation_id_for_session)
        sess = self._aligned_night(tmp_path)
        assert participation_id_for_session(sess) is None

        class _NoPortal:
            def __getattr__(self, name):
                raise AssertionError(f"appel au portail inattendu : {name}")

        report = diagnose_and_repair_session(
            sess, apply=True, client=_NoPortal())
        assert report["participation_id"] is None
        assert report["not_uploaded"] is True
        assert report["has_xlsx"] is False
        from manifest import Manifest
        assert not Manifest.load(sess).meta.get("vigiechiro_participation_id")

    def test_repair_ignores_an_id_dropped_before_this_fix(self, tmp_path):
        """Manifest aligné par une version précédente : seule l'histoire
        des actions garde la trace de l'ancienne participation."""
        from repair import participation_id_for_session
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={"n_site_tadarida": "130286"}, actions=[
            {"type": "upload", "params": {"participation_id": "P_OLD"}},
            {"type": "fetch_observations",
             "params": {"participation_id": "P_OLD"}},
        ], flags={"uploaded": False, "analyzed": False})
        (sess / "participation-P_OLD-observations.xlsx").write_bytes(b"PK")
        assert participation_id_for_session(sess) is None

    def test_table_without_any_history_is_still_recovered(self, tmp_path):
        from repair import participation_id_for_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        (sess / "participation-P_X-observations.xlsx").write_bytes(b"PK")
        assert participation_id_for_session(sess) == "P_X"


# ---------------------------------------------------------------------------
# #35 : lot relancé, nuits déjà envoyées sans tableur
# ---------------------------------------------------------------------------

class TestRelaunchedBatchFollowsSentNights:
    def _sent(self, tmp_path, *, table: str | None) -> Path:
        sess = tmp_path / "nuit"
        _wav(sess / "Data_k")
        _write_manifest(sess, meta={"vigiechiro_participation_id": "P1"},
                        flags={"uploaded": True})
        if table:
            (sess / table).write_bytes(b"PK")
        return sess

    def test_sent_night_without_table_goes_to_phase_two(self, tmp_path):
        from pipeline import batch_needs_wait_fetch, run_phase_upload
        sess = self._sent(tmp_path, table=None)
        res = run_phase_upload(sess, _meta(), dry_run=False, token="x" * 32)
        assert res["skipped"]
        assert batch_needs_wait_fetch({"session": "n", "result": res})

    def test_sent_night_with_its_table_stays_out(self, tmp_path):
        from pipeline import batch_needs_wait_fetch, run_phase_upload
        sess = self._sent(tmp_path, table="participation-P1-observations.xlsx")
        res = run_phase_upload(sess, _meta(), dry_run=False, token="x" * 32)
        assert not batch_needs_wait_fetch({"session": "n", "result": res})

    def test_table_of_another_participation_does_not_count(self, tmp_path):
        from pipeline import batch_needs_wait_fetch, run_phase_upload
        sess = self._sent(tmp_path, table="participation-P0-observations.xlsx")
        res = run_phase_upload(sess, _meta(), dry_run=False, token="x" * 32)
        assert batch_needs_wait_fetch({"session": "n", "result": res})

    def test_other_rows_keep_their_rule(self):
        from pipeline import batch_needs_wait_fetch
        assert batch_needs_wait_fetch({"result": {"phase": "upload"}})
        assert not batch_needs_wait_fetch({"error": "x"})
        assert not batch_needs_wait_fetch({"result": {"error": "x"}})
        assert not batch_needs_wait_fetch(
            {"result": {"skipped": "token absent"}})
        assert not batch_needs_wait_fetch({"result": {
            "skipped": "déjà uploadé selon le manifest",
            "already_uploaded": True}})

    def test_batch_window_sends_the_night_to_phase_two(
            self, tmp_path, monkeypatch):
        import gui_app
        import gui_runner
        captured = {}

        class _Dialog:
            def __init__(self, master, **kw):
                captured.update(kw)

        monkeypatch.setattr(gui_runner, "RunDialog", _Dialog)
        followed: list[str] = []
        sess = self._sent(tmp_path, table=None)
        from pipeline import run_phase_upload
        result = run_phase_upload(sess, _meta(), dry_run=False,
                                  token="x" * 32)
        fake = SimpleNamespace(
            _run_dialogs={}, _after_phase_done=lambda r: None,
            _after_phase_failed=lambda err: None,
            _run_phase_for=lambda s, phase, log, progress: result,
            _run_waits_in_parallel=lambda pending, log, progress, _log:
                followed.extend(e["session"] for e in pending),
        )
        night = SimpleNamespace(name="nuit", path=sess)
        gui_app.ChiroToolApp._run_batch_serial(fake, "upload", [night])
        captured["worker"](lambda line: None)
        assert followed == ["nuit"]


# ---------------------------------------------------------------------------
# #37 : fenêtre réellement envoyée, dans le journal
# ---------------------------------------------------------------------------

class TestSentWindowIsLogged:
    def test_default_hours_are_written_in_the_log(
            self, tmp_path, monkeypatch, capsys):
        from pipeline import run_phase_upload
        sess = tmp_path / "nuit"
        _wav(sess / "Data_k")
        _write_manifest(sess, meta={"vigiechiro_site_id": "s",
                                    "vigiechiro_site_numero": "130286"})
        portal = _Portal().install(monkeypatch)
        res = run_phase_upload(
            sess, _meta(date_debut=datetime(2026, 6, 24)), dry_run=False,
            token="x" * 32, max_workers=1,
            participation_payload={"meteo": {"temperature_debut": 18}})
        out = capsys.readouterr().out
        line = next(ln for ln in out.splitlines() if "fenêtre envoyée" in ln)
        assert "2026-06-24 20:00" in line and "2026-06-25 06:00" in line
        assert "par défaut" in line
        assert "T° début 18" in line and "T° fin non renseignée" in line
        assert "\u2014" not in line and "\u2013" not in line
        step = next(s for s in res["steps"]
                    if s.get("step") == "participation_window")
        assert step["default_start"] is True and step["default_end"] is True
        assert portal.created[0][1]["date_debut"] == datetime(
            2026, 6, 24, 20, 0)

    def test_known_hours_are_not_called_default(
            self, tmp_path, monkeypatch, capsys):
        from pipeline import run_phase_upload
        sess = tmp_path / "nuit"
        _wav(sess / "Data_k")
        _write_manifest(sess, meta={"vigiechiro_site_id": "s",
                                    "vigiechiro_site_numero": "130286"})
        _Portal().install(monkeypatch)
        run_phase_upload(
            sess, _meta(), dry_run=False, token="x" * 32, max_workers=1,
            participation_payload={
                "date_debut": datetime(2026, 6, 24, 21, 5),
                "date_fin": datetime(2026, 6, 25, 5, 50)})
        out = capsys.readouterr().out
        line = next(ln for ln in out.splitlines() if "fenêtre envoyée" in ln)
        assert "2026-06-24 21:05" in line and "2026-06-25 05:50" in line
        assert "par défaut" not in line


# ---------------------------------------------------------------------------
# #38 : hauteur de micro non saisie
# ---------------------------------------------------------------------------

class _Var:
    def __init__(self, master=None, value=None, **kw):
        self._value = "" if value is None else value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class TestMicrophoneHeightIsNotInvented:
    def test_materiel_without_height_sends_none(self, tmp_path, monkeypatch):
        """Un matériel ajouté depuis l'accueil, ou d'un materiels.json sans
        hauteur, n'en reçoit pas une de 2 m (ni formulaire, ni lot)."""
        import json
        import materiels as mm
        from chiro_core import (collect_local_participation_fields,
                                collect_wizard_prefill)
        assert mm.Materiel(id=7).hauteur_m is None
        path = tmp_path / "materiels.json"
        path.write_text(json.dumps({"schema_version": 1, "materiels": [
            {"id": 7, "modele": "SM4BAT FS", "micro_modele": "SMX-U1"}]}),
            encoding="utf-8")
        monkeypatch.setattr(mm, "_materiels_path", lambda: path)
        assert mm.load_materiels()[0].hauteur_m is None
        sess = tmp_path / "nuit"
        sess.mkdir()
        pre = collect_wizard_prefill(sess, n_enregistreur=7,
                                     allow_wav_listing=False,
                                     apply_cache=False)
        assert pre.get("micro0_modele") == "SMX-U1"
        assert "micro0_hauteur" not in pre
        _write_manifest(sess, meta={"n_enregistreur": 7})
        cfg = collect_local_participation_fields(sess).get(
            "configuration") or {}
        assert cfg.get("micro0_hauteur") in (None, "")

    def test_height_fields_start_empty(self, monkeypatch):
        from unittest.mock import MagicMock
        import gui_participation_wizard as gpw
        fake_ctk = MagicMock()
        fake_ctk.StringVar = _Var
        fake_ctk.BooleanVar = _Var
        monkeypatch.setattr(gpw, "ctk", fake_ctk)
        w = gpw.ParticipationWizard.__new__(gpw.ParticipationWizard)
        w.meta = _meta()
        w.grid_columnconfigure = lambda *a, **k: None
        w.grid_rowconfigure = lambda *a, **k: None
        gpw.ParticipationWizard._build_ui(w)
        assert w.mic0_h_var.get() == ""
        assert w.mic1_h_var.get() == ""

    def _wizard(self, tmp_path, *, height: str):
        import gui_participation_wizard as gpw
        w = gpw.ParticipationWizard.__new__(gpw.ParticipationWizard)
        w.session_path = tmp_path / "nuit"
        w.session_path.mkdir()
        w.meta = _meta()
        w._prefill = {}
        errors: list[str] = []
        w.err_lbl = SimpleNamespace(
            configure=lambda **k: errors.append(k.get("text", "")))
        values = {
            "date_debut_var": "2026-06-24 21:00",
            "date_fin_var": "2026-06-25 06:00",
            "temp_deb_var": "", "temp_fin_var": "",
            "vent_label_var": gpw._UNSET, "cov_label_var": gpw._UNSET,
            "det_var": "SM4BAT-FS", "det_other_var": "",
            "mic0_var": gpw._UNSET, "mic0_other_var": "",
            "mic0_h_var": height,
            "mic1_var": "", "mic1_other_var": "", "mic1_h_var": "",
        }
        for name, value in values.items():
            setattr(w, name, _Var(value=value))
        w.stereo_var = _Var(value=False)
        w.comment_txt = SimpleNamespace(get=lambda *a: "")
        w.destroy = lambda: None
        return w, errors

    def test_empty_height_is_not_sent(self, tmp_path):
        w, errors = self._wizard(tmp_path, height="")
        w._on_validate()
        assert not [e for e in errors if e], errors
        assert w.result is not None
        assert "micro0_hauteur" not in w.result["configuration"]

    def test_typed_height_is_sent(self, tmp_path):
        w, errors = self._wizard(tmp_path, height="3,5")
        w._on_validate()
        assert w.result["configuration"]["micro0_hauteur"] == "3.5"


# ---------------------------------------------------------------------------
# #50 : délai d'attente dépassé rendu dans error
# ---------------------------------------------------------------------------

class TestWaitTimeoutIsAnError:
    def test_timeout_is_returned_in_error(self, tmp_path, monkeypatch):
        from pipeline import run_phase_wait
        from vigiechiro_api import VigieChiroClient
        sess = tmp_path / "nuit"
        _write_manifest(sess, meta={"vigiechiro_participation_id": "P1"})

        def wait(self, pid, poll_interval=60, max_wait=0, on_poll=None):
            if on_poll is not None:
                on_poll("EN_COURS", 0)
            raise TimeoutError("traitement toujours pas terminé après 10800s")

        monkeypatch.setattr(VigieChiroClient, "wait_for_completion", wait)
        res = run_phase_wait(sess, token="x" * 32, poll_interval=0)
        assert res["phase"] == "wait"
        assert "10800" in res["error"]
        assert res["final_state"] == "EN_COURS"


# ---------------------------------------------------------------------------
# Reprise d'envoi : listing des fichiers en NetworkError
# ---------------------------------------------------------------------------

class TestResumeListingNetworkError:
    def test_wavs_are_sent_again_and_nothing_is_marked(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        from vigiechiro_api import NetworkError
        sess = tmp_path / "nuit"
        names = [_wav(sess / "Data_k", stamp=f"20260624_21000{i}")
                 for i in range(3)]
        _write_manifest(sess, meta={
            "vigiechiro_site_id": "s", "vigiechiro_site_numero": "130286",
            "vigiechiro_participation_id": "P1",
            "vigiechiro_participation_date": "2026-06-24"})
        portal = _Portal(etat="", listing=NetworkError("réseau coupé"),
                         upload_error=NetworkError("réseau coupé"))
        portal.install(monkeypatch)
        monkeypatch.setattr(
            "vigiechiro_api.VigieChiroClient.get_participation",
            lambda self, pid: SimpleNamespace(
                raw={"_id": pid, "observateur": {"_id": "moi"}}))
        res = run_phase_upload(sess, _meta(), dry_run=False,
                               token="x" * 32, max_workers=1)
        assert sorted(portal.uploaded) == sorted(names)
        assert portal.triggered == []
        assert res.get("error")
        assert not Manifest.load(sess).is_done("upload")


# ---------------------------------------------------------------------------
# S1 (#29) : finalisation relancée après une réponse perdue
# ---------------------------------------------------------------------------

_ALREADY_DONE = '{"_errors":"upload is already done"}'


class _Resp:
    """Réponse HTTP minimale pour ``VigieChiroClient._request``."""

    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self.headers = {"Content-Type": "application/json", **(headers or {})}
        self.text = json.dumps(body) if isinstance(body, dict) else (body or "")
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class TestFinalisationAlreadyDone:
    """Le serveur répond 409 « upload is already done » à une finalisation
    d'une fiche déjà ``disponible`` (fichiers.py:386-387) : la première
    finalisation est passée, seule sa réponse s'est perdue."""

    def _wav(self, tmp_path, size=8):
        wav = tmp_path / "Car130286-2026-Pass2-Z5-2MU08016_20260624_210000_000.wav"
        wav.write_bytes(b"RIFF" + b"\0" * (size - 4))
        return wav

    def test_single_part_lost_response_then_409_is_a_success(
            self, tmp_path, monkeypatch):
        import requests
        from vigiechiro_api import VigieChiroClient
        monkeypatch.setattr("vigiechiro_api.time.sleep", lambda s: None)
        calls = []
        finalise = iter([requests.ReadTimeout("réponse perdue"),
                         _Resp(409, _ALREADY_DONE)])

        def fake(method, url, **kw):
            path = url.split("/api/v1", 1)[-1]
            calls.append((method, path))
            if method == "POST" and path == "/fichiers":
                return _Resp(201, {"_id": "0000000000000000000000f1", "s3_signed_url": "https://s3/u"})
            if method == "POST" and path == "/fichiers/0000000000000000000000f1":
                step = next(finalise)
                if isinstance(step, Exception):
                    raise step
                return step
            raise AssertionError(f"requête inattendue {method} {path}")

        c = VigieChiroClient("A" * 32)
        c.session.request = fake
        monkeypatch.setattr(c, "_put_single_s3", lambda *a, **k: None)
        r = c.upload_wav("P1", self._wav(tmp_path))
        assert r["_id"] == "0000000000000000000000f1"
        assert calls.count(("POST", "/fichiers/0000000000000000000000f1")) == 2

    def test_multipart_409_is_a_success_and_nothing_is_deleted(
            self, tmp_path, monkeypatch):
        import vigiechiro_api
        from vigiechiro_api import ApiError, VigieChiroClient
        calls = []

        def fake_request(method, path, **kw):
            calls.append((method, path))
            if method == "POST" and path == "/fichiers":
                return {"_id": "F2"}
            if method == "PUT" and path == "/fichiers/F2/multipart":
                return {"s3_signed_url": "https://s3/part"}
            if method == "POST" and path == "/fichiers/F2":
                raise ApiError(f"HTTP 409 sur POST /fichiers/F2 : {_ALREADY_DONE}")
            raise AssertionError(f"requête inattendue {method} {path}")

        monkeypatch.setattr(
            vigiechiro_api.requests, "put",
            lambda *a, **k: SimpleNamespace(status_code=200,
                                            headers={"ETag": '"e1"'}))
        c = VigieChiroClient("A" * 32)
        c._request = fake_request
        r = c.upload_wav("P1", self._wav(tmp_path, size=32),
                         multipart_threshold=16)
        assert r["_id"] == "F2"
        assert ("DELETE", "/fichiers/F2") not in calls

    def test_other_finalisation_errors_still_raise(self, tmp_path, monkeypatch):
        from vigiechiro_api import ApiError, VigieChiroClient

        def fake_request(method, path, **kw):
            if path == "/fichiers":
                return {"_id": "F3", "s3_signed_url": "https://s3/u"}
            raise ApiError("HTTP 422 sur POST /fichiers/F3 : invalid")

        c = VigieChiroClient("A" * 32)
        c._request = fake_request
        monkeypatch.setattr(c, "_put_single_s3", lambda *a, **k: None)
        with pytest.raises(ApiError):
            c.upload_wav("P1", self._wav(tmp_path))


# ---------------------------------------------------------------------------
# S2 (#40) : le carré retenu est celui du protocole Point Fixe
# ---------------------------------------------------------------------------

class TestSiteSearchIsPointFixeOnly:
    """Le titre d'un site CARRE ou POINT_FIXE vaut « <protocole>-<numéro> »
    (sites.py:210-217) : un même n° existe dans chaque protocole."""

    PROTOCOLES = [
        {"_id": "PROTO_CARRE", "type_site": "CARRE",
         "titre": "Vigiechiro - Pedestre"},
        {"_id": "PROTO_PF", "type_site": "POINT_FIXE",
         "titre": "Vigiechiro - Point Fixe"},
    ]
    CARRE = {"_id": "S_CARRE", "titre": "Vigiechiro - Pedestre-130286",
             "protocole": "PROTO_CARRE"}
    PF = {"_id": "S_PF", "titre": "Vigiechiro - Point Fixe-130286",
          "protocole": "PROTO_PF"}

    def _client(self, *, mine, everyone, server_filters=True):
        from vigiechiro_api import VigieChiroClient
        calls = []

        def fake_request(method, path, params=None, **kw):
            params = dict(params or {})
            calls.append((method, path, params))
            if path == "/protocoles":
                return {"_items": self.PROTOCOLES}
            if path in ("/moi/sites", "/sites"):
                items = mine if path == "/moi/sites" else everyone
                if server_filters and "protocole" in params:
                    items = [s for s in items
                             if s["protocole"] == params["protocole"]]
                return {"_items": items, "_meta": {"total": len(items)}}
            raise AssertionError(f"requête inattendue {method} {path}")

        c = VigieChiroClient("A" * 32)
        c._request = fake_request
        return c, calls

    def test_own_square_of_another_protocol_is_not_taken(self):
        c, calls = self._client(mine=[self.CARRE],
                                everyone=[self.CARRE, self.PF])
        site = c.find_site_by_numero("130286")
        assert site is not None and site.id == "S_PF"
        listings = [p for _m, path, p in calls
                    if path in ("/moi/sites", "/sites")]
        assert listings and all(p.get("protocole") == "PROTO_PF"
                                for p in listings)

    def test_server_ignoring_the_filter_is_checked_client_side(self):
        c, _calls = self._client(mine=[self.CARRE],
                                 everyone=[self.CARRE, self.PF],
                                 server_filters=False)
        site = c.find_site_by_numero("130286")
        assert site is not None and site.id == "S_PF"

    @pytest.mark.parametrize("error", ["network", "token"])
    def test_failed_global_search_is_not_no_square(self, error):
        """Réseau coupé ou jeton expiré pendant la recherche globale :
        l'erreur remonte, jamais « aucun carré, créez-le » (audit 40)."""
        from vigiechiro_api import NetworkError, TokenExpiredError
        exc = (NetworkError("réseau coupé") if error == "network"
               else TokenExpiredError("jeton expiré"))
        c, _calls = self._client(mine=[], everyone=[])
        inner = c._request

        def failing(method, path, params=None, **kw):
            if path == "/sites":
                raise exc
            return inner(method, path, params=params, **kw)

        c._request = failing
        with pytest.raises(type(exc)):
            c.find_site_by_numero("130286")

    def test_no_point_fixe_square_gives_none(self):
        c, _calls = self._client(mine=[self.CARRE], everyone=[self.CARRE],
                                 server_filters=False)
        assert c.find_site_by_numero("130286") is None
