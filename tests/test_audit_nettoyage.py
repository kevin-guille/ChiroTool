"""Nettoyage et sa vérification (audit du 2026-12-18, constats 1, 31, 32,
43, 49, tests T1 et T4).

Chaque test construit une petite nuit dans un dossier temporaire : WAV
factices (le nettoyage ne lit que les noms), tableur d'observations au
format Vigie-Chiro. Aucun Suivi réel n'est touché.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

HEADERS = ["nom du fichier", "temps_debut", "temps_fin", "frequence_mediane",
           "tadarida_taxon", "tadarida_probabilite", "tadarida_taxon_autre",
           "observateur_taxon", "observateur_probabilite",
           "validateur_taxon", "validateur_probabilite"]

THR = {"chiros": 0.5, "orthos": 0.5, "micromam": 0.5, "oiseaux": 0.5}

NIGHT = "20250903_site212097_Z3_Pass2_enr07"
PREFIX = "Car212097-2025-Pass2-Z3-SMU03126_20250903_"


def raw_name(i: int) -> str:
    """Nom d'un WAV brut renommé (avant TE×10)."""
    return f"{PREFIX}22{i:02d}00.wav"


def te_name(i: int) -> str:
    """Nom de la première tranche TE×10 du brut ``i`` (suffixe ``_000``)."""
    return f"{PREFIX}22{i:02d}00_000.wav"


def touch_wavs(folder: Path, names) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_bytes(b"RIFFxxxxWAVE")


def write_obs(session: Path, rows, name="participation-abc-observations.xlsx"):
    """``rows`` : tuples (fichier, tadarida_taxon, proba[, obs_taxon[, val_taxon]])."""
    import openpyxl
    session.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEADERS)
    for r in rows:
        fn, taxon, proba = r[0], r[1], r[2]
        obs = r[3] if len(r) > 3 else ""
        val = r[4] if len(r) > 4 else ""
        ws.append([fn, 1.0, 2.0, 45.0, taxon, proba, "", obs, "", val, ""])
    path = session / name
    wb.save(path)
    return path


def clean(session: Path, **kw):
    from cleanup import cleanup_session
    kw.setdefault("thresholds", THR)
    kw.setdefault("disabled", set())
    kw.setdefault("silent_policy", "delete")
    kw.setdefault("dry_run", False)
    return cleanup_session(session, **kw)


@pytest.fixture
def no_suivi(tmp_path, monkeypatch):
    """Le Suivi pointe vers un fichier absent : rien de réel n'est écrit."""
    import suivi
    missing = tmp_path / "_pas_de_suivi" / "Suivi analyse Chiros 2025.xlsx"
    monkeypatch.setattr(suivi, "_default_path", lambda year=None: missing)
    return missing


def _meta():
    from datetime import datetime
    from naming import SessionMeta
    return SessionMeta(date_debut=datetime(2025, 9, 3), n_site_tadarida="212097",
                       n_point_fixe="Z3", n_passage=2, n_enregistreur=7,
                       n_serie="SMU03126", nom_contrat="Contrat")


def run_phase(session: Path, **kw):
    from pipeline import run_phase_cleanup
    args = dict(thresholds=THR, disabled=set(), silent_policy="delete",
                unknown_action="keep", dry_run=False, force=False)
    args.update(kw)
    return run_phase_cleanup(session, **args)


# =========================================================================
# 1 : le nettoyage vise le miroir TE×10 du scan, jamais les bruts au hasard
# =========================================================================

class TestCleanupTargetsTe10Mirror:

    def test_campaign_level_mirror_is_cleaned_and_raws_untouched(self, tmp_path):
        """Miroir ``<campagne>/Data_k/<nuit>`` : c'est lui qui est nettoyé.
        Avant, la nuit sans ``Data_k`` local se rabattait sur ses bruts, tous
        « silencieux », et la 2e confirmation les supprimait."""
        camp = tmp_path / "Contrat"
        night = camp / NIGHT
        touch_wavs(night, [raw_name(i) for i in range(3)])
        mirror = camp / "Data_k" / NIGHT
        touch_wavs(mirror, [te_name(i) for i in range(4)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9),
                          (te_name(2), "noise", 0.9), (te_name(3), "Pippip", 0.9)])

        out = clean(night, allow_mass_delete=True)

        assert not out["errors"], out["errors"]
        assert Path(out["wav_dir"]) == mirror.resolve()
        for i in range(3):
            assert (night / raw_name(i)).is_file()
        assert (mirror / te_name(0)).is_file()
        assert (mirror / te_name(3)).is_file()
        assert not (mirror / te_name(1)).exists()
        assert not (mirror / te_name(2)).exists()
        assert out["n_deleted"] == 2

    def test_local_te10_named_mirror_is_preferred_over_raw_data(self, tmp_path):
        """Miroir local d'un autre nom connu du scan (``te10``) : préféré à
        ``Data/``."""
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data", [raw_name(i) for i in range(2)])
        touch_wavs(night / "te10", [te_name(0), te_name(1)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)])

        out = clean(night, allow_mass_delete=True)

        assert not out["errors"], out["errors"]
        assert Path(out["wav_dir"]).name == "te10"
        assert (night / "Data" / raw_name(0)).is_file()
        assert (night / "Data" / raw_name(1)).is_file()
        assert (night / "te10" / te_name(0)).is_file()
        assert not (night / "te10" / te_name(1)).exists()

    def test_no_name_in_tableur_is_refused_even_with_mass_delete(self, tmp_path):
        """``Data_k`` supprimé à la main : seuls les bruts restent, aucun de
        leurs noms n'est dans le tableur. Refus, même après la 2e
        confirmation, et rien n'est écrit."""
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data", [raw_name(i) for i in range(3)])
        write_obs(night, [(te_name(i), "noise", 0.9) for i in range(3)])

        out = clean(night, allow_mass_delete=True)

        assert out["errors"]
        msg = " ".join(out["errors"])
        assert str((night / "Data").resolve()) in msg
        assert "aucun" in msg.lower()
        assert out.get("n_deleted", 0) == 0
        for i in range(3):
            assert (night / "Data" / raw_name(i)).is_file()
        assert not (night / "_stats_before_cleanup.json").exists()
        assert not list(night.glob("*_cleanup.xlsx"))

    def test_no_name_in_tableur_is_refused_in_simulation(self, tmp_path):
        """La simulation de l'interface doit déjà refuser."""
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data", [raw_name(i) for i in range(3)])
        write_obs(night, [(te_name(i), "noise", 0.9) for i in range(3)])

        out = clean(night, dry_run=True)

        assert out["errors"]

    def test_tableur_of_another_night_is_refused(self, tmp_path):
        """Tableur d'une autre nuit : tout ``Data_k`` serait parti."""
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(i) for i in range(4)])
        other = "Car212097-2025-Pass2-Z4-SMU03126_20250904_220000_000.wav"
        write_obs(night, [(other, "noise", 0.9)])

        out = clean(night, allow_mass_delete=True)

        assert out["errors"]
        for i in range(4):
            assert (night / "Data_k" / te_name(i)).is_file()

    def test_folder_named_in_tableur_is_still_cleaned(self, tmp_path):
        """Cas légitime : pas de miroir, mais le tableur porte les noms des
        WAV de la nuit (fichiers envoyés tels quels)."""
        night = tmp_path / "Contrat" / NIGHT
        names = [te_name(i) for i in range(4)]
        touch_wavs(night, names)
        write_obs(night, [(names[0], "Pippip", 0.9), (names[1], "noise", 0.9),
                          (names[2], "Pippip", 0.9), (names[3], "noise", 0.9)])

        out = clean(night)

        assert not out["errors"], out["errors"]
        assert out["n_deleted"] == 2
        assert (night / names[0]).is_file() and (night / names[2]).is_file()
        assert not (night / names[1]).exists() and not (night / names[3]).exists()

    def test_simulation_reports_folder_and_matched_count(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        data_k = night / "Data_k"
        touch_wavs(data_k, [te_name(i) for i in range(5)])
        write_obs(night, [(te_name(i), "Pippip", 0.9) for i in range(4)])

        out = clean(night, dry_run=True)

        assert not out["errors"], out["errors"]
        stats = out["stats"]
        assert Path(stats["wav_dir"]) == data_k.resolve()
        assert stats["files"]["on_disk_in_xlsx"] == 4
        assert stats["files"]["total_wav_on_disk"] == 5

    def test_confirmation_shows_folder_and_matched_count(self, tmp_path,
                                                         monkeypatch):
        import gui_app
        asked = []
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda title, msg, **k: asked.append(msg) or False)
        settings = SimpleNamespace(
            threshold_chiros=0.5, threshold_orthos=0.5,
            threshold_micromam=0.5, threshold_oiseaux=0.5,
            silent_policy="delete", unknown_action="keep")
        fake = SimpleNamespace(settings=settings, _run_dialogs={},
                               _refuse_if_this_night_is_running=lambda s: False)
        folder = tmp_path / "Contrat" / "Data_k" / NIGHT
        stats = {"wav_dir": str(folder),
                 "files": {"total_wav_on_disk": 5, "on_disk_in_xlsx": 4,
                           "planned_deleted": 1, "bytes_to_delete": 0}}
        s = SimpleNamespace(name=NIGHT, path=tmp_path / "Contrat" / NIGHT)

        gui_app.ChiroToolApp._confirm_and_run_cleanup(fake, s, None, stats)

        assert len(asked) == 1
        assert str(folder) in asked[0]
        assert "4 sur 5" in asked[0]


# =========================================================================
# 31 : _stats_before_cleanup.json seulement après la suppression
# =========================================================================

class TestStatsSnapshotOnlyAfterDeletion:

    def _blocked_night(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        names = [te_name(i) for i in range(6)]
        touch_wavs(night / "Data_k", names)
        write_obs(night, [(n, "Pippip", 0.1) for n in names])   # sous le seuil
        return night

    def test_blocked_by_guard_writes_no_snapshot(self, tmp_path):
        from chiro_core import analyze_session
        night = self._blocked_night(tmp_path)

        out = clean(night)

        assert out["errors"] and out["n_deleted"] == 0
        assert list(night.glob("*_cleanup.xlsx"))            # pour l'inspection
        assert not (night / "_stats_before_cleanup.json").exists()
        assert analyze_session(night).flag_cleaned is False

    def test_simulation_writes_nothing(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0), te_name(1)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)])

        out = clean(night, dry_run=True)

        assert out["stats"]["files"]["planned_deleted"] == 1
        assert not (night / "_stats_before_cleanup.json").exists()
        assert not list(night.glob("*_cleanup.xlsx"))
        assert (night / "Data_k" / te_name(1)).is_file()

    def test_done_cleanup_writes_snapshot(self, tmp_path):
        from chiro_core import analyze_session
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0), te_name(1)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)])

        out = clean(night)

        assert not out["errors"]
        snap = json.loads((night / "_stats_before_cleanup.json")
                          .read_text(encoding="utf-8"))
        assert snap["files"]["planned_deleted"] == 1
        assert analyze_session(night).flag_cleaned is True

    def test_snapshot_left_by_a_blocked_run_is_not_a_cleaned_night(self, tmp_path):
        """Nuit déjà touchée par l'ancien comportement : le fichier existe,
        mais le manifest dit « pas nettoyé »."""
        from chiro_core import analyze_session
        from manifest import Manifest
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0)])
        m = Manifest.load_or_create(night)
        m.save(night)
        (night / "_stats_before_cleanup.json").write_text("{}", encoding="utf-8")

        assert analyze_session(night).flag_cleaned is False

        m.flags["cleaned"] = True
        m.save(night)
        assert analyze_session(night).flag_cleaned is True


# =========================================================================
# 32 : drapeau cleaned et vérification indépendante
# =========================================================================

class TestVerifyCleanup:

    def test_case_divergence_passes_verification(self, tmp_path, no_suivi):
        """Le nettoyage apparie sans tenir compte de la casse : la
        vérification aussi."""
        from manifest import Manifest
        night = tmp_path / "Contrat" / NIGHT
        disk = ["2MU08078_20250903_220000_000.wav", "2MU08078_20250903_220100_000.wav",
                "2MU08078_20250903_220200_000.wav"]
        touch_wavs(night / "Data_k", disk)
        write_obs(night, [(disk[0].lower(), "Pippip", 0.9),
                          (disk[1].lower(), "Pippip", 0.9),
                          (disk[2].lower(), "noise", 0.9)])

        res = run_phase(night)

        assert not res["errors"], res["errors"]
        m = Manifest.load(night)
        assert m.last_action("cleanup").status == "ok", m.last_action("cleanup")
        assert m.is_done("cleanup")

    def test_campaign_level_mirror_passes_verification(self, tmp_path, no_suivi):
        from manifest import Manifest
        camp = tmp_path / "Contrat"
        night = camp / NIGHT
        night.mkdir(parents=True)
        mirror = camp / "Data_k" / NIGHT
        touch_wavs(mirror, [te_name(i) for i in range(3)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "Pippip", 0.9),
                          (te_name(2), "noise", 0.9)])

        res = run_phase(night)

        assert not res["errors"], res["errors"]
        assert Manifest.load(night).last_action("cleanup").status == "ok"

    def test_verify_without_folder_uses_the_cleaned_mirror(self, tmp_path):
        from verify import verify_cleanup
        camp = tmp_path / "Contrat"
        night = camp / NIGHT
        night.mkdir(parents=True)
        mirror = camp / "Data_k" / NIGHT
        touch_wavs(mirror, [te_name(0), te_name(1)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)])
        assert not clean(night)["errors"]

        assert verify_cleanup(night).ok

    def test_verify_detects_a_missing_kept_wav(self, tmp_path):
        from verify import verify_cleanup
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(i) for i in range(3)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "Pippip", 0.9),
                          (te_name(2), "noise", 0.9)])
        assert not clean(night)["errors"]
        assert verify_cleanup(night).ok

        (night / "Data_k" / te_name(1)).unlink()
        r = verify_cleanup(night)

        assert r.verdict == "FAIL"
        assert r.stats["kept_missing_on_disk"] == 1

    def test_failed_verification_clears_cleaned_flag(self, tmp_path, no_suivi,
                                                     monkeypatch):
        import pipeline
        from manifest import Manifest
        from verify import VerifyResult
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0), te_name(1), te_name(2)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "Pippip", 0.9),
                          (te_name(2), "noise", 0.9)])

        def failing(session, *a, **k):
            r = VerifyResult(verdict="FAIL", phase="cleanup")
            r.add(False, "1 WAV 'kept' absents du disque")
            return r
        real_verify = pipeline.verify_cleanup
        monkeypatch.setattr(pipeline, "verify_cleanup", failing)

        res = run_phase(night)

        m = Manifest.load(night)
        assert m.last_action("cleanup").status == "verify_failed"
        assert not m.is_done("cleanup")
        assert any("verify_failed" in w for w in res["warnings"])

        # La relance n'est plus refusée comme « déjà nettoyé ».
        monkeypatch.setattr(pipeline, "verify_cleanup", real_verify)
        res2 = run_phase(night)
        assert not any("déjà nettoyé" in w for w in res2["warnings"])
        assert Manifest.load(night).is_done("cleanup")


# =========================================================================
# 43 : classeurs lus en lecture seule refermés
# =========================================================================

class _WorkbookSpy:
    def __init__(self, monkeypatch, module):
        import openpyxl
        self.closed: list[bool] = []
        real = openpyxl.load_workbook
        spy = self

        def load(*a, **k):
            wb = real(*a, **k)
            if not k.get("read_only"):
                return wb
            flag = [False]
            spy.closed.append(flag)
            real_close = wb.close

            def close():
                flag[0] = True
                real_close()
            wb.close = close
            return wb
        monkeypatch.setattr(module, "load_workbook", load)


class TestWorkbooksClosed:

    def test_cleanup_reader_closes_workbook(self, tmp_path, monkeypatch):
        import openpyxl
        from cleanup import _read_observations
        path = write_obs(tmp_path, [(te_name(0), "Pippip", 0.9)])
        spy = _WorkbookSpy(monkeypatch, openpyxl)

        headers, rows = _read_observations(path)

        assert headers[0] == "nom du fichier" and len(rows) == 1
        assert spy.closed and all(f[0] for f in spy.closed)

    def test_verify_cleanup_closes_workbook(self, tmp_path, monkeypatch):
        import openpyxl
        from verify import verify_cleanup
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0), te_name(1)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)])
        assert not clean(night)["errors"]
        spy = _WorkbookSpy(monkeypatch, openpyxl)

        verify_cleanup(night)

        assert spy.closed and all(f[0] for f in spy.closed)


# =========================================================================
# 49 : journal de campagne même sans Suivi
# =========================================================================

class TestCleanupCampaignLog:

    def _night(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0), te_name(1), te_name(2)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "Pippip", 0.9),
                          (te_name(2), "noise", 0.9)])
        return night

    def _events(self, night):
        log = night.parent / "_campaign_log.jsonl"
        if not log.is_file():
            return []
        return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def test_logged_without_suivi_file(self, tmp_path, no_suivi):
        night = self._night(tmp_path)

        res = run_phase(night, meta=_meta())

        assert not res["errors"], res["errors"]
        assert not no_suivi.exists()
        ev = [e for e in self._events(night) if e["phase"] == "cleanup"]
        assert len(ev) == 1
        assert ev[0]["session"] == NIGHT
        assert ev[0]["stats"]["deleted"] == 1 and ev[0]["stats"]["kept"] == 2

    def test_logged_without_meta(self, tmp_path, no_suivi):
        night = self._night(tmp_path)

        run_phase(night)

        assert [e for e in self._events(night) if e["phase"] == "cleanup"]

    def test_not_logged_in_simulation_or_when_already_cleaned(self, tmp_path,
                                                             no_suivi):
        night = self._night(tmp_path)
        run_phase(night, dry_run=True)
        assert not [e for e in self._events(night) if e["phase"] == "cleanup"]

        run_phase(night)
        run_phase(night)          # « déjà nettoyé » : rien de neuf
        assert len([e for e in self._events(night)
                    if e["phase"] == "cleanup"]) == 1


# =========================================================================
# Mutants survivants : run_phase_cleanup, validations, silencieux, garde
# =========================================================================

class TestRunPhaseCleanupEndToEnd:

    def test_deletes_records_and_verifies(self, tmp_path, no_suivi):
        from manifest import Manifest
        night = tmp_path / "Contrat" / NIGHT
        data_k = night / "Data_k"
        touch_wavs(data_k, [te_name(i) for i in range(4)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(0), "noise", 0.9),
                          (te_name(1), "noise", 0.9), (te_name(2), "Pippip", 0.2),
                          (te_name(3), "Nyclei", 0.7)])

        res = run_phase(night, meta=_meta())

        assert res["phase"] == "cleanup"
        assert not res["errors"], res["errors"]
        assert res["n_deleted"] == 2
        assert sorted(p.name for p in data_k.iterdir()) == [te_name(0), te_name(3)]
        m = Manifest.load(night)
        a = m.last_action("cleanup")
        assert a.status == "ok"
        assert a.stats["wav_deleted"] == 2 and a.stats["wav_kept"] == 2
        assert m.is_done("cleanup")
        assert m.stats_before_cleanup["files"]["planned_deleted"] == 2
        assert (night / "_stats_before_cleanup.json").is_file()


class TestHumanValidationWithoutProbability:

    def test_validated_contacts_are_kept_without_probability(self, tmp_path):
        """Validateur ou observateur sans probabilité : leur taxon décide,
        le seuil Tadarida ne s'applique plus."""
        night = tmp_path / "Contrat" / NIGHT
        data_k = night / "Data_k"
        touch_wavs(data_k, [te_name(i) for i in range(4)])
        write_obs(night, [
            (te_name(0), "noise", 0.95, "", "Pippip"),     # validateur
            (te_name(1), "Pippip", 0.10, "Pippip", ""),   # observateur
            (te_name(2), "noise", 0.95),
            (te_name(3), "Pippip", 0.90),
        ])

        out = clean(night)

        assert not out["errors"], out["errors"]
        assert (data_k / te_name(0)).is_file()
        assert (data_k / te_name(1)).is_file()
        assert not (data_k / te_name(2)).exists()
        assert (data_k / te_name(3)).is_file()

    def test_validator_wins_over_observer(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        data_k = night / "Data_k"
        touch_wavs(data_k, [te_name(i) for i in range(4)])
        write_obs(night, [
            (te_name(0), "Pippip", 0.95, "Pippip", "noise"),   # validateur : bruit
            (te_name(1), "Pippip", 0.95),
            (te_name(2), "Pippip", 0.95),
            (te_name(3), "Pippip", 0.95),
        ])

        out = clean(night)

        assert not out["errors"], out["errors"]
        assert not (data_k / te_name(0)).exists()
        assert out["n_deleted"] == 1


class TestSilentPolicy:

    def _night(self, tmp_path, name):
        night = tmp_path / name / NIGHT
        data_k = night / "Data_k"
        touch_wavs(data_k, [te_name(i) for i in range(5)])
        write_obs(night, [(te_name(i), "Pippip", 0.9) for i in range(4)])
        return night, data_k

    def test_delete_policy_removes_wav_absent_from_tableur(self, tmp_path):
        night, data_k = self._night(tmp_path, "A")
        out = clean(night, silent_policy="delete")
        assert out["n_deleted"] == 1
        assert not (data_k / te_name(4)).exists()

    def test_keep_policy_keeps_wav_absent_from_tableur(self, tmp_path):
        night, data_k = self._night(tmp_path, "B")
        out = clean(night, silent_policy="keep")
        assert out["n_deleted"] == 0
        assert (data_k / te_name(4)).is_file()


class TestAlreadyCleaned:

    def test_second_run_is_refused_unless_forced(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        data_k = night / "Data_k"
        touch_wavs(data_k, [te_name(i) for i in range(4)])
        write_obs(night, [(te_name(i), "Pippip", 0.9) for i in range(4)])
        assert not clean(night)["errors"]

        touch_wavs(data_k, [te_name(9)])             # WAV hors tableur
        out = clean(night)
        assert any("déjà nettoyé" in w for w in out["warnings"])
        assert "n_deleted" not in out
        assert (data_k / te_name(9)).is_file()

        out = clean(night, force=True)
        assert out["n_deleted"] == 1
        assert not (data_k / te_name(9)).exists()


class TestMassDeleteGuardBoundary:

    def _night(self, tmp_path, n_kept, n_noise):
        night = tmp_path / f"k{n_kept}n{n_noise}" / NIGHT
        names = [te_name(i) for i in range(n_kept + n_noise)]
        touch_wavs(night / "Data_k", names)
        write_obs(night, [(n, "Pippip", 0.9) for n in names[:n_kept]]
                  + [(n, "noise", 0.9) for n in names[n_kept:]])
        return night

    def test_exactly_80_percent_is_allowed(self, tmp_path):
        night = self._night(tmp_path, 1, 4)           # 4/5 = 80 %
        out = clean(night)
        assert not out["errors"], out["errors"]
        assert out["n_deleted"] == 4

    def test_above_80_percent_is_blocked(self, tmp_path):
        night = self._night(tmp_path, 1, 5)           # 5/6 = 83 %
        out = clean(night)
        assert out["errors"]
        assert out["n_deleted"] == 0
        assert len(list((night / "Data_k").glob("*.wav"))) == 6


# =========================================================================
# S5 : participation FINI sans aucun contact (analyse en échec côté portail)
# =========================================================================

class TestTableurWithoutAnyContact:
    """Le portail lance Tadarida derrière ``| tee`` : un échec d'analyse
    peut finir FINI, chaque WAV non analysé sortant sans observation. Un
    tableur sans aucun contact ne doit pas faire supprimer la nuit."""

    def _night(self, tmp_path, rows):
        night = tmp_path / "Contrat" / NIGHT
        names = [te_name(i) for i in range(3)]
        touch_wavs(night / "Data_k", names)
        write_obs(night, rows(names))
        return night, names

    def _assert_refused(self, night, names, out):
        assert out["errors"]
        msg = " ".join(out["errors"]).lower()
        assert "aucun contact" in msg
        assert "portail" in msg
        assert out.get("n_deleted", 0) == 0
        for n in names:
            assert (night / "Data_k" / n).is_file()
        assert not (night / "_stats_before_cleanup.json").exists()
        assert not list(night.glob("*_cleanup.xlsx"))

    def test_header_only_tableur_is_refused_even_with_mass_delete(self, tmp_path):
        night, names = self._night(tmp_path, lambda names: [])
        out = clean(night, allow_mass_delete=True)
        self._assert_refused(night, names, out)

    def test_rows_without_taxon_are_refused_even_with_mass_delete(self, tmp_path):
        night, names = self._night(
            tmp_path, lambda names: [(n, "", None) for n in names[:2]])
        out = clean(night, allow_mass_delete=True, unknown_action="delete")
        self._assert_refused(night, names, out)

    def test_refused_in_simulation(self, tmp_path):
        night, names = self._night(tmp_path, lambda names: [])
        out = clean(night, dry_run=True)
        assert out["errors"]
        assert "aucun contact" in " ".join(out["errors"]).lower()

    def test_noise_only_tableur_is_still_a_contact(self, tmp_path):
        """Au moins un contact (même du bruit) : comportement inchangé."""
        night, names = self._night(
            tmp_path, lambda names: [(n, "noise", 0.9) for n in names])
        out = clean(night, allow_mass_delete=True)
        assert not out["errors"], out["errors"]
        assert out["n_deleted"] == 3
