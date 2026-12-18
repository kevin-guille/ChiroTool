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
