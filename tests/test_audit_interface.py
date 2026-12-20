"""Audit de l'interface du 2026-12-18, lot G (constats G1 à G12, D3, D10,
dossier Ghosts des anciennes versions).

Les fenêtres ne sont jamais créées : les méthodes sont appelées sur des
objets factices (``SimpleNamespace``). Aucun appel réseau.
"""

from __future__ import annotations

import inspect
import wave
from datetime import datetime
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------

def _bind(cls, fake, *names):
    """Lie à ``fake`` les méthodes de ``cls`` qui existent (les autres sont
    ignorées : sur l'ancien code, le test échoue sur son assertion)."""
    for name in names:
        fn = vars(cls).get(name)
        if inspect.isfunction(fn):
            setattr(fake, name, MethodType(fn, fake))
    return fake


def _bind_all(cls, fake):
    """Lie toutes les méthodes définies dans ``cls`` (pas celles de Tk)."""
    for name, fn in vars(cls).items():
        if inspect.isfunction(fn) and name not in fake.__dict__:
            setattr(fake, name, MethodType(fn, fake))
    return fake


class _Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


def _real_wav(path: Path, seconds: float = 0.2, sr: int = 384000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * int(sr * seconds))
    return path


def _meta(point="Z5", site="130286", passage=2):
    from naming import SessionMeta
    return SessionMeta(
        date_debut=datetime(2026, 6, 24, 21, 0), n_site_tadarida=site,
        n_point_fixe=point, n_passage=passage, n_enregistreur=23,
        n_serie="2MU08016", nom_contrat="ASF")


RENAMED = "Car130286-2026-Pass2-Z5-2MU08016_20260624_210000.wav"
TE_SLICE = "Car130286-2026-Pass2-Z5-2MU08016_20260624_210000_000.wav"


def _interrupted_night(tmp_path: Path, *, te10_was_done=False) -> Path:
    """Nuit renommée dont l'expansion a été coupée (PC éteint)."""
    from manifest import Manifest
    sess = tmp_path / "20260624_site130286_Z5_Pass2_enr23"
    _real_wav(sess / RENAMED)
    _real_wav(sess / "Data_k" / TE_SLICE, sr=38400)
    m = Manifest.load_or_create(sess)
    m.record_action("rename")
    if te10_was_done:
        m.record_action("te10")
    m.record_action("te10", status="in_progress")
    m.save(sess)
    return sess


@pytest.fixture
def no_suivi(tmp_path, monkeypatch):
    monkeypatch.setattr("suivi._default_path",
                        lambda year=None: tmp_path / "absent.xlsx")


@pytest.fixture
def verify_ok(monkeypatch):
    from verify import VerifyResult

    def _ok(*a, **k):
        return VerifyResult(verdict="PASS", phase="test")

    monkeypatch.setattr("pipeline.verify_rename", _ok)
    monkeypatch.setattr("pipeline.verify_te10", _ok)


# ---------------------------------------------------------------------------
# G1 : TE×10 interrompu
# ---------------------------------------------------------------------------

class TestTe10Interrompu:

    def test_prep_marque_l_expansion_en_cours_puis_la_remplace(
            self, tmp_path, monkeypatch, no_suivi, verify_ok):
        from manifest import Manifest
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit"
        _real_wav(sess / "brut.wav")
        seen = {}

        def fake_te10(src, dst, *a, **k):
            m = Manifest.load(sess)
            last = m.last_action("te10") if m else None
            seen["status"] = last.status if last else None
            seen["flag"] = bool(m and m.flags.get("te10_done"))
            _real_wav(Path(dst) / "a_000.wav", sr=38400)
            return {"n_source_wavs": 1, "n_planned_segments": 1,
                    "written": 1, "skipped": 0, "errors": 0}

        monkeypatch.setattr("rename.rename_session", lambda s, *a, **k: {
            "final_session_path": str(s), "errors": [], "executed": True})
        monkeypatch.setattr("te10.process_folder", fake_te10)
        out = run_phase_prep(sess, _meta(), dry_run=False, force=False)

        assert out.get("error") is None
        # Pendant l'expansion : la marque est sur le disque.
        assert seen == {"status": "in_progress", "flag": False}
        # À la fin : une seule action te10, au statut final.
        m = Manifest.load(sess)
        te = [a for a in m.actions if a.type == "te10"]
        assert [a.status for a in te] == ["ok"]
        assert m.is_done("te10")

    def test_expansion_coupee_laisse_la_marque(self, tmp_path, monkeypatch,
                                               no_suivi):
        from chiro_core import analyze_session
        from manifest import Manifest
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit"
        _real_wav(sess / "brut.wav")

        def coupure(src, dst, *a, **k):
            _real_wav(Path(dst) / "a_000.wav", sr=38400)   # Data_k partiel
            raise RuntimeError("coupure de courant")

        monkeypatch.setattr("rename.rename_session", lambda s, *a, **k: {
            "final_session_path": str(s), "errors": []})
        monkeypatch.setattr("te10.process_folder", coupure)
        with pytest.raises(RuntimeError):
            run_phase_prep(sess, _meta(), dry_run=False, force=False)
        m = Manifest.load(sess)
        assert m.last_action("te10").status == "in_progress"
        assert not m.is_done("te10")
        st = analyze_session(sess)
        assert getattr(st, "flag_te10_interrupted", False) is True
        assert st.flag_te10_done is False

    def test_echec_du_moteur_n_est_pas_une_interruption(
            self, tmp_path, monkeypatch, no_suivi):
        from chiro_core import analyze_session
        from manifest import Manifest
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit"
        _real_wav(sess / "brut.wav")
        monkeypatch.setattr("rename.rename_session", lambda s, *a, **k: {
            "final_session_path": str(s), "errors": []})
        monkeypatch.setattr("te10.process_folder",
                            lambda *a, **k: {"error": "disque plein"})
        out = run_phase_prep(sess, _meta(), dry_run=False, force=False)
        assert "disque plein" in out["error"]
        m = Manifest.load(sess)
        assert m.last_action("te10").status == "error"
        assert getattr(analyze_session(sess), "flag_te10_interrupted",
                       False) is False

    def test_scan_nuit_interrompue(self, tmp_path):
        from chiro_core import analyze_session
        import gui_app
        st = analyze_session(_interrupted_night(tmp_path))
        assert st.flag_renamed is True
        assert getattr(st, "flag_te10_interrupted", False) is True
        assert st.flag_te10_done is False
        assert gui_app.ChiroToolApp._next_step_name(None, st) == "prep"
        parts = getattr(gui_app, "_session_flag_parts", lambda s: [])(st)
        assert "TE×10 interrompu" in parts

    def test_nuit_sans_marque_inchangee(self, tmp_path):
        """Préparée avant cette version, ou expansée hors de ChiroTool."""
        from chiro_core import analyze_session
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _real_wav(sess / RENAMED)
        _real_wav(sess / "Data_k" / TE_SLICE, sr=38400)
        st = analyze_session(sess)
        assert st.flag_te10_done is True
        assert getattr(st, "flag_te10_interrupted", False) is False
        m = Manifest.load_or_create(sess)
        m.record_action("rename")
        m.record_action("te10", status="error")
        m.save(sess)
        st = analyze_session(sess)
        assert st.flag_te10_done is True
        assert getattr(st, "flag_te10_interrupted", False) is False

    def test_reprise_non_refusee_comme_deja_preparee(
            self, tmp_path, monkeypatch, no_suivi, verify_ok):
        from pipeline import run_phase_prep
        sess = _interrupted_night(tmp_path, te10_was_done=True)
        calls = []

        def fake_te10(src, dst, *a, **k):
            calls.append(src)
            return {"n_source_wavs": 1, "n_planned_segments": 1,
                    "written": 0, "skipped": 1, "errors": 0}

        monkeypatch.setattr("rename.rename_session", lambda s, *a, **k: {
            "final_session_path": str(s), "errors": [],
            "warnings": ["déjà renommé"]})
        monkeypatch.setattr("te10.process_folder", fake_te10)
        out = run_phase_prep(sess, _meta(), dry_run=False, force=False)
        assert not out.get("already_done")
        assert calls, "l'expansion doit reprendre"

    def test_bouton_preparer_reprend(self, tmp_path, monkeypatch):
        import gui_app
        sess = _interrupted_night(tmp_path, te10_was_done=True)
        asked = []
        monkeypatch.setattr(gui_app.messagebox, "showinfo",
                            lambda title, *a, **k: asked.append(title))
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda title, *a, **k: asked.append(title))
        fake = SimpleNamespace(
            _run_dialogs={},
            _refuse_if_this_night_is_running=lambda s: False,
            _resolve_meta_interactive=lambda s: _meta(),
            _files_identity_ok=lambda *a, **k: True,
            _prep_action_lines=lambda s, m: [],
        )
        gui_app.ChiroToolApp._run_prep(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert "Nuit déjà préparée" not in asked
        assert "Confirmer la préparation" in asked

    def test_upload_refuse_dans_le_pipeline(self, tmp_path):
        from pipeline import run_phase_upload
        sess = _interrupted_night(tmp_path)
        out = run_phase_upload(sess, _meta(), dry_run=False, token="T" * 32)
        assert "interrompu" in out["error"]
        assert "Préparer" in out["error"]

    def test_upload_refuse_dans_l_interface(self, tmp_path, monkeypatch):
        import gui_app
        sess = _interrupted_night(tmp_path)
        shown = []
        for name in ("showinfo", "showwarning", "showerror"):
            monkeypatch.setattr(gui_app.messagebox, name,
                                lambda title, msg, **k: shown.append(msg))
        monkeypatch.setattr(gui_app, "load_token", lambda: "T" * 32)

        def _no_meta(s):
            raise AssertionError("l'envoi ne doit pas commencer")

        fake = SimpleNamespace(
            _run_dialogs={},
            _refuse_if_this_night_is_running=lambda s: False,
            _reveal_run_dialog=lambda key: False,
            _resolve_meta_interactive=_no_meta,
        )
        _bind(gui_app.ChiroToolApp, fake, "_dialog_alive", "_is_batch_dialog")
        gui_app.ChiroToolApp._run_upload(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert shown and "Préparer" in shown[0]
        assert fake._run_dialogs == {}


# ---------------------------------------------------------------------------
# D3 : WAV déjà en expansion de temps
# ---------------------------------------------------------------------------

class TestWavDejaExpanses:

    def test_preparer_ne_reexpanse_pas(self, tmp_path, monkeypatch, no_suivi):
        monkeypatch.setattr("te10.RUST_ENGINE", False)
        from pipeline import run_phase_prep
        sess = tmp_path / "Contrat_1" / "nuit_kaleido"
        names = [f"2MU05451_20260519_{t}_000.wav" for t in ("203704", "203800")]
        for n in names:
            _real_wav(sess / n, seconds=1.0, sr=38400)
        out = run_phase_prep(sess, _meta(point="Z6", site="260155",
                                         passage=1),
                             dry_run=False, force=False)
        assert "déjà en TE×10" in (out.get("error") or "")
        assert not (sess / "Data_k").exists()
        assert sorted(p.name for p in sess.glob("*.wav")) == names

    def test_meme_predicat_que_le_scan(self, tmp_path):
        import chiro_core
        assert chiro_core.rates_look_time_expanded([38400, 38400, 384000])
        assert not chiro_core.rates_look_time_expanded([384000, 384000, 38400])
        assert chiro_core.rates_look_time_expanded([60_000])
        assert chiro_core.rates_look_time_expanded([]) is None
        raw = tmp_path / "raw"
        _real_wav(raw / "a.wav")
        assert chiro_core.wav_dir_looks_time_expanded(raw) is False
        assert chiro_core.analyze_session(raw).looks_time_expanded is False

    def test_bruts_toujours_expanses(self, tmp_path, monkeypatch, no_suivi):
        monkeypatch.setattr("te10.RUST_ENGINE", False)
        from pipeline import run_phase_prep
        sess = tmp_path / "camp" / "nuit"
        _real_wav(sess / "2MU08016_20260624_213000.wav")
        out = run_phase_prep(sess, _meta(), dry_run=False, force=False)
        final = Path(out["final_session_path"])
        assert list((final / "Data_k").glob("*.wav"))


# ---------------------------------------------------------------------------
# G2, G11 : fenêtre de suivi
# ---------------------------------------------------------------------------

def _fake_run_dialog(**kw):
    import gui_runner
    calls: list = []
    fake = SimpleNamespace(
        _done=False, _backgrounded=False, _modal=True, result={},
        on_done=None, on_error=None, _title_text="Préparation · nuit",
        _kind="local", _progress_label="",
        textbox=SimpleNamespace(configure=lambda **k: None,
                                insert=lambda *a: None, see=lambda *a: None),
        background_btn=SimpleNamespace(grid_remove=lambda: None),
        status_lbl=SimpleNamespace(
            configure=lambda **k: calls.append(("status", k.get("text")))),
        close_btn=SimpleNamespace(configure=lambda **k: None),
        winfo_exists=lambda: True,
        winfo_viewable=lambda: 0,
        deiconify=lambda: calls.append("deiconify"),
        lift=lambda: calls.append("lift"),
        focus_force=lambda: None,
        grab_set=lambda: calls.append("grab_set"),
        grab_release=lambda: None,
        withdraw=lambda: calls.append("withdraw"),
        destroy=lambda: calls.append("destroy"),
    )
    fake.__dict__.update(kw)
    _bind_all(gui_runner.RunDialog, fake)
    return fake, calls


class TestFenetreDeSuivi:

    def test_fin_en_arriere_plan_remontre_la_fenetre(self):
        fake, calls = _fake_run_dialog(_backgrounded=True)
        fake._on_finish_ok()
        assert "deiconify" in calls
        assert "grab_set" not in calls        # pas de prise de la souris
        assert fake._backgrounded is False

    def test_exception_en_arriere_plan_remontre_la_fenetre(self):
        fake, calls = _fake_run_dialog(_backgrounded=True)
        fake._on_finish_err("Traceback\nRuntimeError: boom")
        assert "deiconify" in calls

    def test_fin_au_premier_plan_inchangee(self):
        fake, calls = _fake_run_dialog()
        fake._on_finish_ok()
        assert "deiconify" not in calls

    def test_exception_rafraichit_l_ecran(self):
        got = []
        fake, calls = _fake_run_dialog(on_error=got.append)
        fake._on_finish_err("Traceback\nOSError: disque débranché")
        assert got and "disque débranché" in got[0]
        # L'erreur reste affichée.
        assert any(c[0] == "status" and "disque débranché" in c[1]
                   for c in calls if isinstance(c, tuple))

    def test_reveal_montre_une_fenetre_terminee_cachee(self):
        import gui_app
        shown = []
        dlg = SimpleNamespace(
            _done=True, _backgrounded=True, winfo_exists=lambda: True,
            winfo_viewable=lambda: 0, reveal=lambda: shown.append("reveal"),
            destroy=lambda: shown.append("destroy"))
        for key in ("prep:X", "batch:upload"):
            fake = SimpleNamespace(_run_dialogs={key: dlg})
            _bind(gui_app.ChiroToolApp, fake, "_is_batch_dialog")
            assert gui_app.ChiroToolApp._reveal_run_dialog(fake, key) is True
            assert key in fake._run_dialogs
        assert shown == ["reveal", "reveal"]

    def test_reveal_fenetre_terminee_visible_inchangee(self):
        import gui_app
        shown = []
        dlg = SimpleNamespace(
            _done=True, _backgrounded=False, winfo_exists=lambda: True,
            winfo_viewable=lambda: 1, reveal=lambda: shown.append("reveal"),
            destroy=lambda: shown.append("destroy"))
        fake = SimpleNamespace(_run_dialogs={"X": dlg})
        _bind(gui_app.ChiroToolApp, fake, "_is_batch_dialog")
        assert gui_app.ChiroToolApp._reveal_run_dialog(fake, "X") is False
        assert shown == ["destroy"]

    def test_preparer_branche_le_rafraichissement_sur_erreur(
            self, tmp_path, monkeypatch):
        import gui_app
        sess = tmp_path / "nuit"
        _real_wav(sess / "brut.wav")
        made = []

        class _Dlg:
            def __init__(self, *a, **k):
                made.append(k)

        monkeypatch.setattr(gui_app, "RunDialog", _Dlg)
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda *a, **k: True)
        refreshed = []
        fake = SimpleNamespace(
            _run_dialogs={},
            _refuse_if_this_night_is_running=lambda s: False,
            _resolve_meta_interactive=lambda s: _meta(),
            _files_identity_ok=lambda *a, **k: True,
            _prep_action_lines=lambda s, m: [],
            _merge_point_selection_into_manifest=lambda m, meta: None,
            _persist_recording_conditions=lambda m, meta: None,
            _after_phase_done=lambda r: refreshed.append(r),
        )
        _bind(gui_app.ChiroToolApp, fake, "_after_phase_failed")
        gui_app.ChiroToolApp._run_prep(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert made and callable(made[0].get("on_error"))
        made[0]["on_error"]("RuntimeError: boom")
        assert refreshed == [{}]


# ---------------------------------------------------------------------------
# G3 : fermer ChiroTool avec une vue Valider ouverte
# ---------------------------------------------------------------------------

class TestFermetureAvecValider:

    class _View:
        def __init__(self, accept):
            self.accept = accept
            self.alive = True
            self.asked = 0

        def winfo_exists(self):
            return self.alive

        def _on_close(self):
            self.asked += 1
            if self.accept:
                self.alive = False

    def _app(self, monkeypatch, views):
        import gui_app
        monkeypatch.setattr(gui_app, "ValidationView", self._View)
        saved, destroyed = [], []
        monkeypatch.setattr(gui_app, "save_settings", saved.append)
        fake = SimpleNamespace(
            settings=object(), winfo_children=lambda: list(views),
            _busy_run_dialogs=lambda: [],
            destroy=lambda: destroyed.append(1))
        _bind(gui_app.ChiroToolApp, fake, "_close_validation_views")
        return fake, saved, destroyed

    def test_annuler_garde_l_application_ouverte(self, monkeypatch):
        import gui_app
        view = self._View(accept=False)
        fake, saved, destroyed = self._app(monkeypatch, [view])
        gui_app.ChiroToolApp._on_close(fake)
        assert view.asked == 1
        assert destroyed == [] and saved == []

    def test_vue_fermee_puis_application(self, monkeypatch):
        import gui_app
        view = self._View(accept=True)
        fake, saved, destroyed = self._app(monkeypatch, [view])
        gui_app.ChiroToolApp._on_close(fake)
        assert view.asked == 1
        assert destroyed == [1]


# ---------------------------------------------------------------------------
# G4 : export de nuits connu des autres traitements
# ---------------------------------------------------------------------------

class TestExportReserve:

    def test_export_enregistre_sa_fenetre(self, tmp_path, monkeypatch):
        import gui_export_wizard
        import gui_runner
        from export_sessions import ExportPlan, ExportSessionSpec
        made = []

        class _Dlg:
            def __init__(self, *a, **k):
                made.append(self)

        monkeypatch.setattr(gui_runner, "RunDialog", _Dlg)
        app = SimpleNamespace(_run_dialogs={})
        n1, n2 = tmp_path / "n1", tmp_path / "n2"
        wiz = SimpleNamespace(
            master=app, withdraw=lambda: None,
            result={"specs": [ExportSessionSpec(session_path=n1),
                              ExportSessionSpec(session_path=n2)]})
        plan = ExportPlan(dest_root=str(tmp_path / "usb"))
        gui_export_wizard.ExportSessionsWizard._launch_export(wiz, plan)
        dlg = made[0]
        keys = {k for k, v in app._run_dialogs.items() if v is dlg}
        assert str(n1) in keys and str(n2) in keys
        assert any(k.startswith("export:") for k in keys)

    def test_export_n_ecrase_pas_un_traitement_en_cours(
            self, tmp_path, monkeypatch):
        import gui_export_wizard
        import gui_runner
        from export_sessions import ExportPlan, ExportSessionSpec
        monkeypatch.setattr(gui_runner, "RunDialog",
                            lambda *a, **k: SimpleNamespace())
        upload = SimpleNamespace(_done=False, winfo_exists=lambda: True)
        n1 = tmp_path / "n1"
        app = SimpleNamespace(_run_dialogs={str(n1): upload})
        wiz = SimpleNamespace(
            master=app, withdraw=lambda: None,
            result={"specs": [ExportSessionSpec(session_path=n1)]})
        gui_export_wizard.ExportSessionsWizard._launch_export(
            wiz, ExportPlan(dest_root=str(tmp_path / "usb")))
        assert app._run_dialogs[str(n1)] is upload

    def test_deuxieme_export_refuse(self, monkeypatch):
        import gui_export_wizard
        shown = []
        running = SimpleNamespace(
            _done=False, _backgrounded=True, winfo_exists=lambda: True,
            reveal=lambda: shown.append("reveal"))
        app = SimpleNamespace(_run_dialogs={"export:D:/usb": running})

        def _no_wizard(*a, **k):
            raise AssertionError("pas de second assistant")

        monkeypatch.setattr(gui_export_wizard, "ExportSessionsWizard",
                            _no_wizard)
        monkeypatch.setattr(gui_export_wizard.messagebox, "showinfo",
                            lambda *a, **k: shown.append("info"))
        out = gui_export_wizard.open_export_sessions_wizard(
            app, registry=None)
        assert out is None
        assert shown

    def test_nettoyer_refuse_pendant_l_export(self, tmp_path, monkeypatch):
        import gui_app
        n1 = tmp_path / "n1"
        export = SimpleNamespace(_done=False, _backgrounded=False,
                                 winfo_exists=lambda: True)
        fake = SimpleNamespace(
            _run_dialogs={"export:x": export, str(n1): export},
            _NIGHT_KEY_PREFIXES=gui_app.ChiroToolApp._NIGHT_KEY_PREFIXES)
        _bind(gui_app.ChiroToolApp, fake, "_running_dialog_for",
              "_dialog_alive")
        monkeypatch.setattr(gui_app.messagebox, "showinfo",
                            lambda *a, **k: None)
        s = gui_app.SessionState(path=n1, name="n1", campaign="c")
        assert gui_app.ChiroToolApp._refuse_if_this_night_is_running(
            fake, s) is True
        assert export in gui_app.ChiroToolApp._busy_run_dialogs(fake)


# ---------------------------------------------------------------------------
# G6 : Métadonnées pendant un traitement de la même nuit
# ---------------------------------------------------------------------------

def test_metadonnees_refusees_pendant_un_traitement(tmp_path, monkeypatch):
    import gui_app

    def _no_wizard(*a, **k):
        raise AssertionError("le formulaire ne doit pas s'ouvrir")

    monkeypatch.setattr(gui_app, "open_wizard", _no_wizard)
    fake = SimpleNamespace(_refuse_if_this_night_is_running=lambda s: True)
    gui_app.ChiroToolApp._edit_meta(fake, gui_app.SessionState(
        path=tmp_path, name="nuit", campaign="c"))


# ---------------------------------------------------------------------------
# G7 : tester le jeton hors réseau, jeton collé
# ---------------------------------------------------------------------------

GOOD = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"


class TestJeton:

    def test_ping_laisse_remonter_le_reseau(self):
        from vigiechiro_api import NetworkError, VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def boom(*a, **k):
            raise NetworkError("GET /moi : connexion impossible")

        c.me = boom
        c._request = boom
        with pytest.raises(NetworkError):
            c.ping()

    def test_ping_jeton_expire_reste_faux(self):
        from vigiechiro_api import TokenExpiredError, VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def dead(*a, **k):
            raise TokenExpiredError("401")

        c.me = dead
        c._request = dead
        assert c.ping() is False

    def test_nettoyage_du_jeton(self):
        import credentials
        assert credentials.clean_token(f'  "{GOOD}"\n') == GOOD
        assert credentials.clean_token(f"'{GOOD}'") == GOOD
        assert credentials.clean_token(f"« {GOOD} »") == GOOD
        assert credentials.clean_token(f"{GOOD[:16]} {GOOD[16:]}") == GOOD
        assert credentials.token_format_ok(GOOD)
        assert not credentials.token_format_ok("abc")
        assert not credentials.token_format_ok(GOOD.lower())

    def _thread_sync(self, monkeypatch, module):
        class _T:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                self.target()

        monkeypatch.setattr(module.threading, "Thread", _T)

    def _client_offline(self, monkeypatch):
        from vigiechiro_api import NetworkError

        class _Client:
            def __init__(self, token, *a, **k):
                pass

            def ping(self):
                raise NetworkError("GET /moi : connexion impossible")

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", _Client)

    def test_preferences_hors_reseau(self, monkeypatch):
        import gui_preferences
        self._thread_sync(monkeypatch, gui_preferences)
        self._client_offline(monkeypatch)
        status = []
        fake = SimpleNamespace(
            token_var=_Var(GOOD),
            token_status_lbl=SimpleNamespace(
                configure=lambda **k: status.append(k.get("text"))),
            after=lambda ms, fn: fn(), winfo_exists=lambda: True)
        gui_preferences.PreferencesDialog._on_test_token(fake)
        assert "injoignable" in status[-1]
        assert "invalide" not in status[-1]

    def test_assistant_hors_reseau(self, monkeypatch):
        import gui_onboarding
        self._thread_sync(monkeypatch, gui_onboarding)
        self._client_offline(monkeypatch)
        status = []
        fake = SimpleNamespace(
            token_var=_Var(GOOD), token_validated=None,
            token_status_lbl=SimpleNamespace(
                configure=lambda **k: status.append(k.get("text"))),
            after=lambda ms, fn: fn(), winfo_exists=lambda: True)
        gui_onboarding.OnboardingWizard._on_test_token_step(fake)
        assert "injoignable" in status[-1]

    def _prefs(self, monkeypatch, token, rows=None, initiales=""):
        import gui_preferences
        saved = {"token": [], "settings": [], "materiels": []}
        errors = []
        monkeypatch.setattr(gui_preferences, "load_token", lambda: None)
        monkeypatch.setattr(gui_preferences, "save_token",
                            saved["token"].append)
        monkeypatch.setattr(gui_preferences, "save_settings",
                            saved["settings"].append)
        monkeypatch.setattr(gui_preferences, "save_materiels",
                            saved["materiels"].append)
        monkeypatch.setattr(gui_preferences, "storage_backend",
                            lambda: "keyring")
        monkeypatch.setattr(gui_preferences.messagebox, "showerror",
                            lambda title, msg, **k: errors.append(msg))
        monkeypatch.setattr(gui_preferences.messagebox, "showwarning",
                            lambda title, msg, **k: errors.append(msg))
        destroyed = []
        fake = SimpleNamespace(
            token_var=_Var(token),
            token_status_lbl=SimpleNamespace(configure=lambda **k: None),
            settings=SimpleNamespace(),
            theme_var=_Var("system"), remember_ws_var=_Var(True),
            threshold_sliders={k: (_Var(0.5),) for k in
                               ("chiros", "orthos", "micromam", "oiseaux")},
            silent_var=_Var("keep"), unknown_var=_Var("keep"),
            chirosurf_var=_Var(""), initiales_var=_Var(initiales),
            on_apply=None,
            master=SimpleNamespace(after=lambda ms, fn: None),
            destroy=lambda: destroyed.append(1),
            _materiel_rows=rows or [], _materiels=[],
        )
        _bind_all(gui_preferences.PreferencesDialog, fake)
        return fake, saved, errors, destroyed

    def test_preferences_nettoient_le_jeton(self, monkeypatch):
        import gui_preferences
        fake, saved, errors, destroyed = self._prefs(
            monkeypatch, f'  "{GOOD}"\n')
        gui_preferences.PreferencesDialog._on_save(fake)
        assert saved["token"] == [GOOD]
        assert destroyed == [1]

    def test_preferences_refusent_un_jeton_mal_forme(self, monkeypatch):
        import gui_preferences
        fake, saved, errors, destroyed = self._prefs(monkeypatch, "abc")
        gui_preferences.PreferencesDialog._on_save(fake)
        assert saved["token"] == [] and saved["settings"] == []
        assert errors and "32" in errors[0]
        assert destroyed == []

    def test_assistant_refuse_un_jeton_mal_forme(self, monkeypatch):
        import gui_onboarding
        saved, rendered = [], []
        monkeypatch.setattr(gui_onboarding, "save_token", saved.append)
        status = []
        fake = SimpleNamespace(
            current_step=0, token_var=_Var("pas un jeton"),
            token_status_lbl=SimpleNamespace(
                configure=lambda **k: status.append(k.get("text"))),
            _render_step=rendered.append)
        _bind(gui_onboarding.OnboardingWizard, fake, "_save_token_step")
        gui_onboarding.OnboardingWizard._on_next(fake)
        assert saved == [] and rendered == []
        assert status and "32" in status[-1]

    def test_assistant_nettoie_le_jeton(self, monkeypatch):
        import gui_onboarding
        saved, rendered = [], []
        monkeypatch.setattr(gui_onboarding, "save_token", saved.append)
        fake = SimpleNamespace(
            current_step=0, token_var=_Var(f'"{GOOD}" '),
            token_status_lbl=SimpleNamespace(configure=lambda **k: None),
            _render_step=rendered.append)
        _bind(gui_onboarding.OnboardingWizard, fake, "_save_token_step")
        gui_onboarding.OnboardingWizard._on_next(fake)
        assert saved == [GOOD] and rendered == [1]


# ---------------------------------------------------------------------------
# Initiales de la copie validée, dans Préférences
# ---------------------------------------------------------------------------

class TestInitialesPreferences:

    def _save(self, monkeypatch, text):
        import gui_preferences
        fake, saved, errors, destroyed = TestJeton()._prefs(
            monkeypatch, "", initiales=text)
        gui_preferences.PreferencesDialog._on_save(fake)
        return fake, saved, errors, destroyed

    def test_saisie_mise_en_majuscules(self, monkeypatch):
        fake, saved, errors, destroyed = self._save(monkeypatch, " kg ")
        assert errors == [] and destroyed == [1]
        assert fake.settings.validation_initiales == "KG"

    def test_vide_redevient_devine(self, monkeypatch):
        fake, saved, errors, destroyed = self._save(monkeypatch, "")
        assert errors == [] and fake.settings.validation_initiales is None

    @pytest.mark.parametrize("text", ["K G", "KÉ", "K1", "ABCDEF", "_KG"])
    def test_saisie_refusee_rien_enregistre(self, monkeypatch, text):
        fake, saved, errors, destroyed = self._save(monkeypatch, text)
        assert saved["settings"] == [] and saved["token"] == []
        assert errors and "1 à 5 lettres" in errors[0]
        assert destroyed == []

    def test_la_validation_reprend_les_initiales_saisies(self, tmp_path):
        """Valider lit la valeur des préférences avant toute devinette."""
        import gui_app
        from types import SimpleNamespace
        fake = SimpleNamespace(settings=SimpleNamespace(
            validation_initiales="AB"))
        assert gui_app.ChiroToolApp._guess_initiales(fake, tmp_path) == "AB"


# ---------------------------------------------------------------------------
# G12 : Mes matériels
# ---------------------------------------------------------------------------

def _mat_row(mid, modele=""):
    keys = ("marque_var", "modele_var", "serie_var", "notes_var",
            "mic_mod_var", "mic_serie_var", "hauteur_var", "mic2_mod_var",
            "mic2_serie_var")
    row = {k: _Var("") for k in keys}
    row["id_var"] = _Var(mid)
    row["modele_var"] = _Var(modele)
    row["stereo_var"] = _Var(False)
    return row


class TestMateriels:

    def _save(self, monkeypatch, rows):
        import gui_preferences
        fake, saved, errors, destroyed = TestJeton()._prefs(
            monkeypatch, "", rows=rows)
        gui_preferences.PreferencesDialog._on_save(fake)
        return saved, errors, destroyed

    def test_numero_non_entier_refuse(self, monkeypatch):
        saved, errors, destroyed = self._save(
            monkeypatch, [_mat_row("1"), _mat_row("2b", "SM4BAT")])
        assert saved["materiels"] == [] and saved["settings"] == []
        assert errors and "ligne 2" in errors[0] and "2b" in errors[0]
        assert destroyed == []

    def test_numero_en_double_refuse(self, monkeypatch):
        saved, errors, destroyed = self._save(
            monkeypatch, [_mat_row("3"), _mat_row("4"), _mat_row(" 3 ")])
        assert saved["materiels"] == []
        assert errors and "3" in errors[0] and "ligne 1" in errors[0] \
            and "ligne 3" in errors[0]

    def test_parc_valide_enregistre(self, monkeypatch):
        saved, errors, destroyed = self._save(
            monkeypatch, [_mat_row("1"), _mat_row("2")])
        assert [m.id for m in saved["materiels"][0]] == [1, 2]
        assert errors == [] and destroyed == [1]


# ---------------------------------------------------------------------------
# D10 : « Ouvrir les préférences ? » depuis une fenêtre secondaire
# ---------------------------------------------------------------------------

def test_ouvrir_les_preferences_vise_la_fenetre_principale(tmp_path,
                                                          monkeypatch):
    import gui_validation
    wav = _real_wav(tmp_path / "a.wav")
    sent = []
    root = SimpleNamespace(
        event_generate=lambda ev: sent.append(("principale", ev)))
    parent = SimpleNamespace(
        event_generate=lambda ev: sent.append(("secondaire", ev)),
        _root=lambda: root)
    monkeypatch.setattr(gui_validation.messagebox, "askyesno",
                        lambda *a, **k: True)
    assert gui_validation.launch_chirosurf(None, wav, parent=parent) is False
    assert sent == [("principale", "<<OpenPreferences>>")]


# ---------------------------------------------------------------------------
# G10 : Retirer du registre
# ---------------------------------------------------------------------------

class TestRetirerDuRegistre:

    def _panel(self, monkeypatch, yesno=True, choice="archive"):
        import gui_registry
        calls, asked = [], []
        reg = SimpleNamespace(
            delete_session=lambda sid: calls.append(("delete", sid)),
            archive_session=lambda sid: calls.append(("archive", sid)))
        monkeypatch.setattr(
            gui_registry.messagebox, "askyesno",
            lambda title, msg, **k: asked.append(msg) or yesno)
        # Oui / Non posés sur Archiver / Retirer : refusé, et aucune
        # vraie boîte de dialogue ne doit s'ouvrir pendant les tests.
        monkeypatch.setattr(
            gui_registry.messagebox, "askyesnocancel",
            lambda *a, **k: pytest.fail("question Oui / Non ambiguë"))

        def _ask(master, *, title, prompt, options):
            asked.append(prompt)
            asked.append([label for label, _v, _i in options])
            return choice
        monkeypatch.setattr(gui_registry, "_ask_format", _ask)
        panel = SimpleNamespace(registry=reg,
                                _apply_filters=lambda: calls.append("refresh"))
        return panel, calls, asked

    @pytest.mark.parametrize("extra", [
        {"commentaires": "batterie faible"},
        {"vigiechiro_participation_id": "P1"},
        {"source": "server"},
        {"custom_fields": '{"Client": "ASF"}'},
    ])
    def test_ligne_precieuse_propose_d_archiver(self, monkeypatch, extra):
        import gui_registry
        panel, calls, asked = self._panel(monkeypatch, choice="archive")
        gui_registry.RegistryPanel._remove_entry(panel, {"id": "N1", **extra})
        assert ("archive", "N1") in calls
        assert ("delete", "N1") not in calls
        assert "Archivée" in asked[0]
        assert asked[1] == ["Archiver", "Retirer quand même"]

    def test_ligne_precieuse_retirer_quand_meme(self, monkeypatch):
        import gui_registry
        panel, calls, asked = self._panel(monkeypatch, choice="delete")
        gui_registry.RegistryPanel._remove_entry(
            panel, {"id": "N1", "commentaires": "x"})
        assert ("delete", "N1") in calls
        assert "commentaire" in asked[0]

    def test_ligne_precieuse_annuler(self, monkeypatch):
        import gui_registry
        panel, calls, asked = self._panel(monkeypatch, choice=None)
        gui_registry.RegistryPanel._remove_entry(
            panel, {"id": "N1", "commentaires": "x"})
        assert calls == []

    def test_ligne_vide_inchangee(self, monkeypatch):
        import gui_registry
        panel, calls, asked = self._panel(monkeypatch, yesno=True)
        gui_registry.RegistryPanel._remove_entry(
            panel, {"id": "N1", "commentaires": "", "custom_fields": "{}"})
        assert calls == [("delete", "N1"), "refresh"]


# ---------------------------------------------------------------------------
# Dossier Ghosts/ des anciennes versions
# ---------------------------------------------------------------------------

class TestGhosts:

    def _ghost(self, ws: Path) -> Path:
        d = ws / "Ghosts" / "130286_Z5_2026-06-24"
        d.mkdir(parents=True)
        (d / "participation-P1-observations.xlsx").write_bytes(b"x")
        return d

    def test_tableurs_des_nuits_du_portail_ignores(self, tmp_path):
        from chiro_core import walk_sessions
        ws = tmp_path / "ws"
        self._ghost(ws)
        night = ws / "Contrat" / "nuit"
        _real_wav(night / "a.wav")
        assert walk_sessions(ws) == [night.resolve()]

    def test_ghosts_avec_des_wav_reste_scanne(self, tmp_path):
        from chiro_core import walk_sessions
        ws = tmp_path / "ws"
        ghost = self._ghost(ws)
        night = ws / "Ghosts" / "nuit"
        _real_wav(night / "Data" / "a.wav")
        found = walk_sessions(ws)
        assert night.resolve() in found and ghost.resolve() in found

    def test_ghosts_hors_racine_inchange(self, tmp_path):
        from chiro_core import walk_sessions
        ws = tmp_path / "ws"
        ghost = self._ghost(ws / "Contrat")
        assert walk_sessions(ws) == [ghost.resolve()]


class TestExportPngSansPillow:
    """Le test de présence de Pillow n'importe plus de noms inutilisés ;
    le message reste le même quand Pillow manque."""

    @pytest.mark.parametrize("absent", [
        ModuleNotFoundError("No module named 'PIL'"),   # paquet absent
        None,                                           # sous-module absent
    ])
    def test_pillow_absent(self, monkeypatch, absent):
        import importlib.util
        import gui_activity
        shown = []
        monkeypatch.setattr(gui_activity.messagebox, "showerror",
                            lambda t, m, **k: shown.append(("error", t)))
        monkeypatch.setattr(gui_activity.messagebox, "showinfo",
                            lambda t, m, **k: shown.append(("info", t)))

        def fake(name, *a, **k):
            if isinstance(absent, Exception):
                raise absent
            return absent
        monkeypatch.setattr(importlib.util, "find_spec", fake)
        view = SimpleNamespace(_aggregated=None, _sel_nights=[], _sel_taxons=[])
        gui_activity.ActivityPanel._on_export_png(view)
        assert shown == [("error", "Export PNG impossible")]

    def test_pillow_present(self, monkeypatch):
        import gui_activity
        shown = []
        monkeypatch.setattr(gui_activity.messagebox, "showinfo",
                            lambda t, m, **k: shown.append(("info", t)))
        view = SimpleNamespace(_aggregated=None, _sel_nights=[], _sel_taxons=[])
        gui_activity.ActivityPanel._on_export_png(view)
        assert shown == [("info", "Rien à exporter")]
