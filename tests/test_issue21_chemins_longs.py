"""Issue #21 : chemin trop long pour Windows, signalé avant Préparer.

Une nuit dans un dossier profond (partage réseau) : une fois renommée,
les fichiers de Data_k dépassent 259 caractères et Windows refuse de les
créer si les chemins longs ne sont pas activés. La préparation s'arrêtait
en cours de route. Elle est maintenant signalée avant tout renommage.
"""

from __future__ import annotations

import sys
import types
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from naming import SessionMeta


def _meta():
    return SessionMeta(
        date_debut=datetime(2026, 6, 19, 21, 30), n_site_tadarida="212097",
        n_point_fixe="Z3", n_passage=2, n_enregistreur=7, n_serie="SMU03126")


def _session(tmp_path, depth: int) -> Path:
    """Dossier de nuit dont le parent fait ``depth`` caractères de plus."""
    return tmp_path / ("p" * depth) / "nuit_brute"


class TestCheminLePlusLong:

    def test_fichier_temporaire_de_la_derniere_tranche(self, tmp_path):
        from chiro_core import prep_longest_path
        session = tmp_path / "Contrat" / "nuit_brute"
        attendu = (tmp_path / "Contrat" / "20260619_site212097_Z3_Pass2_enr07"
                   / "Data_k"
                   / "Car212097-2026-Pass2-Z3-SMU03126_20000101_000000_000_000.wav.tmp")
        assert prep_longest_path(session, _meta()) == len(str(attendu))

    def test_meta_incomplete(self, tmp_path):
        from chiro_core import long_path_problem, prep_longest_path
        meta = SessionMeta(date_debut=datetime(2026, 6, 19))
        assert prep_longest_path(tmp_path / "n", meta) is None
        assert long_path_problem(tmp_path / "n", meta, long_paths=False) is None


class TestProbleme:

    def test_chemin_court_rien_a_signaler(self, tmp_path):
        from chiro_core import long_path_problem
        assert long_path_problem(tmp_path / "Contrat" / "n", _meta(),
                                 long_paths=False) is None

    def test_chemin_long_signale(self, tmp_path):
        from chiro_core import (WINDOWS_PATH_LIMIT, long_path_problem,
                                prep_longest_path)
        session = _session(tmp_path, 200)
        n = prep_longest_path(session, _meta())
        assert n > WINDOWS_PATH_LIMIT
        msg = long_path_problem(session, _meta(), long_paths=False)
        assert msg and f"{n} caractères" in msg and "259" in msg
        assert "chemin court" in msg
        assert "\u2014" not in msg and "\u2013" not in msg

    def test_chemins_longs_actives_rien_a_signaler(self, tmp_path):
        from chiro_core import long_path_problem
        assert long_path_problem(_session(tmp_path, 200), _meta(),
                                 long_paths=True) is None

    def test_limite_exacte(self, tmp_path):
        from chiro_core import (WINDOWS_PATH_LIMIT, long_path_problem,
                                prep_longest_path)
        base = prep_longest_path(_session(tmp_path, 1), _meta())
        pile = _session(tmp_path, 1 + WINDOWS_PATH_LIMIT - base)
        assert prep_longest_path(pile, _meta()) == WINDOWS_PATH_LIMIT
        assert long_path_problem(pile, _meta(), long_paths=False) is None
        plus_un = _session(tmp_path, 2 + WINDOWS_PATH_LIMIT - base)
        assert long_path_problem(plus_un, _meta(), long_paths=False)


class TestReglageWindows:

    def _winreg(self, value=None, error=None):
        mod = types.ModuleType("winreg")
        mod.HKEY_LOCAL_MACHINE = object()

        class _Key:
            def __enter__(self):
                if error:
                    raise error
                return self

            def __exit__(self, *a):
                return False
        mod.OpenKey = lambda root, sub: _Key()
        mod.QueryValueEx = lambda key, name: (value, 4)
        return mod

    @pytest.mark.parametrize("value, error, attendu", [
        (1, None, True),
        (0, None, False),
        (None, FileNotFoundError(2, "absent"), False),
    ])
    def test_lu_dans_le_registre(self, monkeypatch, value, error, attendu):
        import chiro_core
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setitem(sys.modules, "winreg", self._winreg(value, error))
        assert chiro_core.windows_long_paths_enabled() is attendu

    def test_hors_windows(self, monkeypatch):
        import chiro_core
        monkeypatch.setattr(sys, "platform", "linux")
        assert chiro_core.windows_long_paths_enabled() is True


class TestPreparer:

    def test_lot_ignore_la_nuit_avant_tout_renommage(self, tmp_path,
                                                     monkeypatch):
        import chiro_core
        import gui_app
        import pipeline
        monkeypatch.setattr(chiro_core, "windows_long_paths_enabled",
                            lambda: False)

        def _jamais(*a, **kw):
            raise AssertionError("Préparer ne doit pas démarrer")
        monkeypatch.setattr(pipeline, "run_phase_prep", _jamais)
        s = SimpleNamespace(path=_session(tmp_path, 200), name="nuit_brute")
        fake = SimpleNamespace(_resolve_meta_for_batch=lambda st: _meta())
        logs = []
        out = gui_app.ChiroToolApp._run_phase_for(
            fake, s, "prep", logs.append, None)
        assert out == {"skipped": "chemin trop long pour Windows"}
        assert any("chemin trop long" in line and "Session ignorée" in line
                   for line in logs)
        assert pipeline.classify_batch_row({"result": out}) == "skipped"

    def test_nuit_seule_averti_dans_la_confirmation(self, tmp_path,
                                                    monkeypatch):
        import chiro_core
        import gui_app
        monkeypatch.setattr(chiro_core, "windows_long_paths_enabled",
                            lambda: False)
        asked = []

        def _ask(title, text):
            asked.append(text)
            return False                      # l'utilisateur annule
        monkeypatch.setattr(gui_app.messagebox, "askyesno", _ask)
        s = SimpleNamespace(path=_session(tmp_path, 200), name="nuit_brute")
        fake = SimpleNamespace(
            _refuse_if_this_night_is_running=lambda st: False,
            _resolve_meta_interactive=lambda st: _meta(),
            _files_identity_ok=lambda st, m, **kw: True,
            _prep_action_lines=lambda st, m: ["renommage", "TE×10"],
        )
        gui_app.ChiroToolApp._run_prep(fake, s)
        assert len(asked) == 1
        assert "⚠ Chemin trop long pour Windows" in asked[0]
        assert "Continuer ?" in asked[0]
