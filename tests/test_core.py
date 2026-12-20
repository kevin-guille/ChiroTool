"""
tests/test_core.py — tests unitaires des modules logique pure.

Couverture :
  - naming       : validate_meta, canonical_session_dirname,
                   vigiechiro_wav_prefix, compute_new_wav_name
  - taxons       : classify_taxon (tous les groupes + fallback prefix)
  - cleanup      : decide_contact (toutes les branches)
  - manifest     : save/load idempotence, flags, Action(status)
  - registry     : upsert, thread-safety, batch commit, migration
  - repair       : coverage pure, suggestions, dry-run/apply, garde-fous
  - export_sessions : plan/run, options Data/Data_k, dry-run, structure
  - walk_sessions : Data_k n'est pas une session (réintégration export USB)

Ces modules sont les plus "à risque" : une régression y corrompt des
données (renommage incohérent, cleanup trop aggressif, etc.). Tests
légers, rapides (< 2s au total), sans réseau, sans GUI.

Run :  pytest -q tests/
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest


def _issue3_sample(name: str) -> Path:
    """Fichier d'exemple de l'issue #3. ``samples/`` reste local (non
    publié) : sans lui, les tests qui le lisent se sautent."""
    base = Path(__file__).resolve().parent.parent / "samples"
    for folder in sorted(base.glob("issue3_*")):
        if (folder / name).is_file():
            return folder / name
    return base / "issue3" / name


_TITLEY_LOG = Path(__file__).resolve().parent / "fixtures" / "titley_log_overnight.csv"


def _aggregate_files(paths, **kwargs):
    """Comme l'onglet Activité : chaque tableur chargé, puis agrégé."""
    from activity_graph import aggregate_loaded_tables, load_observation_table
    loaded = []
    for p in paths:
        pair = load_observation_table(Path(p))
        if pair is not None:
            loaded.append((Path(p), pair[0], pair[1]))
    return aggregate_loaded_tables(loaded, **kwargs)


# =========================================================================
# naming
# =========================================================================

class TestNaming:
    def _make_meta(self, **kwargs):
        from naming import SessionMeta
        defaults = dict(
            date_debut=datetime(2025, 9, 3),
            n_site_tadarida="212097",
            n_point_fixe="Z3",
            n_passage=2,
            n_enregistreur=7,
            n_serie="SMU03126",
            nom_contrat="TestContrat",
        )
        defaults.update(kwargs)
        return SessionMeta(**defaults)

    def test_validate_meta_ok(self):
        from naming import validate_meta
        errs = validate_meta(self._make_meta())
        assert errs == [], f"attendait [] mais reçu {errs}"

    def test_validate_meta_missing_date(self):
        from naming import validate_meta
        errs = validate_meta(self._make_meta(date_debut=None))
        assert any("date_debut" in e for e in errs)

    def test_validate_meta_missing_site(self):
        from naming import validate_meta
        errs = validate_meta(self._make_meta(n_site_tadarida=None))
        assert any("n_site_tadarida" in e for e in errs)

    def test_validate_meta_bad_point(self):
        from naming import validate_meta
        # Point "99" sans lettre → invalide
        errs = validate_meta(self._make_meta(n_point_fixe="99"))
        assert len(errs) > 0

    def test_canonical_session_dirname(self):
        from naming import canonical_session_dirname
        name = canonical_session_dirname(self._make_meta())
        assert name == "20250903_site212097_Z3_Pass2_enr07"

    def test_canonical_session_dirname_uppercase_point(self):
        from naming import canonical_session_dirname
        name = canonical_session_dirname(self._make_meta(n_point_fixe="z3"))
        # Normalisé en majuscules
        assert "_Z3_" in name

    def test_canonical_session_dirname_invalid_raises(self):
        from naming import canonical_session_dirname
        with pytest.raises(ValueError):
            canonical_session_dirname(self._make_meta(n_site_tadarida=None))

    def test_canonical_session_enr_padding(self):
        """n_enregistreur doit être zéro-paddé à 2 chiffres."""
        from naming import canonical_session_dirname
        name = canonical_session_dirname(self._make_meta(n_enregistreur=3))
        assert name.endswith("_enr03")

    def test_vigiechiro_wav_prefix(self):
        from naming import vigiechiro_wav_prefix
        pref = vigiechiro_wav_prefix(self._make_meta())
        assert pref == "Car212097-2025-Pass2-Z3-SMU03126"

    def test_compute_new_wav_name_with_timestamp(self):
        """Fichier brut SM4BAT → nom canonique Vigie-Chiro."""
        from naming import compute_new_wav_name
        meta = self._make_meta()
        new = compute_new_wav_name(meta, "S4U04784_20250903_210523.wav")
        # Le nouveau nom doit commencer par le préfixe canonique + timestamp
        assert new is not None
        assert "Car212097-2025-Pass2-Z3-SMU03126" in new
        assert "_20250903_210523" in new

    def test_compute_new_wav_name_already_canonical(self):
        """Fichier déjà au nom canonique → retourne le même nom (skip silencieux)."""
        from naming import compute_new_wav_name
        meta = self._make_meta()
        original = "Car212097-2025-Pass2-Z3-SMU03126_20250903_210523_000.wav"
        new = compute_new_wav_name(meta, original)
        assert new == original

    def test_compute_new_wav_name_unreadable(self):
        """Fichier sans timestamp parseable → None."""
        from naming import compute_new_wav_name
        meta = self._make_meta()
        assert compute_new_wav_name(meta, "garbage_no_date.wav") is None


class TestRememberWorkspace:
    def test_disabled_keeps_session_path_skips_recents(self, tmp_path):
        from gui_config import Settings, remember_workspace
        s = Settings(remember_last_workspace=False)
        remember_workspace(str(tmp_path), s)
        assert Path(s.last_workspace) == tmp_path.resolve()
        assert s.recent_workspaces == []

    def test_enabled_updates_recents(self, tmp_path):
        from gui_config import Settings, remember_workspace
        s = Settings(remember_last_workspace=True)
        remember_workspace(str(tmp_path), s)
        assert s.last_workspace is not None
        assert s.recent_workspaces[0] == s.last_workspace


# =========================================================================
# taxons
# =========================================================================

class TestTaxons:
    def test_classify_noise(self):
        from taxons import classify_taxon
        assert classify_taxon("noise") == "noise"
        assert classify_taxon("Noise") == "noise"  # case-insensitive
        assert classify_taxon("NOISE") == "noise"

    def test_classify_chiro_codes(self):
        from taxons import classify_taxon
        # Codes taxons chiros classiques
        # (on teste les préfixes de fallback car la table MNHN peut être absente en CI)
        assert classify_taxon("Pippip") in ("chiros",)  # Pipistrellus pipistrellus
        assert classify_taxon("Nycnoc") in ("chiros",)  # Nyctalus noctula
        assert classify_taxon("Myodau") in ("chiros",)  # Myotis daubentonii

    def test_classify_ortho(self):
        from taxons import classify_taxon
        # Orthoptères (préfixe T...)
        assert classify_taxon("Tetvir") in ("orthos",)  # Tettigonia viridissima
        assert classify_taxon("Yposp") in ("orthos",)

    def test_classify_unknown(self):
        from taxons import classify_taxon
        assert classify_taxon("ZZZnon_existant") == "unknown"
        assert classify_taxon(None) == "unknown"
        assert classify_taxon("") == "unknown"

    def test_classify_empty_and_none(self):
        from taxons import classify_taxon
        assert classify_taxon(None) == "unknown"


# =========================================================================
# cleanup.decide_contact
# =========================================================================

class TestCleanupDecision:
    def _thresholds(self):
        return {"chiros": 0.5, "orthos": 0.5, "micromam": 0.5, "oiseaux": 0.5}

    def test_noise_always_deleted(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("noise", 0.9,
                                    self._thresholds(), disabled=set())
        assert g == "noise"
        assert d == "deleted_noise"

    def test_chiro_above_threshold_kept(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("Pippip", 0.8,
                                    self._thresholds(), disabled=set())
        assert g == "chiros"
        assert d == "kept"

    def test_chiro_below_threshold_deleted(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("Pippip", 0.3,
                                    self._thresholds(), disabled=set())
        assert g == "chiros"
        assert d == "deleted_low_confidence"

    def test_chiro_exactly_at_threshold_kept(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("Pippip", 0.5,
                                    self._thresholds(), disabled=set())
        # >= seuil → conservé
        assert d == "kept"

    def test_group_disabled(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("Pippip", 0.9,
                                    self._thresholds(), disabled={"chiros"})
        assert d == "deleted_group_disabled"

    def test_proba_none_kept_by_default(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("Pippip", None,
                                    self._thresholds(), disabled=set())
        assert d == "kept"

    def test_unknown_taxon_keep_default(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("ZZZ_inconnu", 0.9,
                                    self._thresholds(), disabled=set(),
                                    unknown_action="keep")
        assert g == "unknown"
        assert d == "kept"

    def test_unknown_taxon_delete_optional(self):
        from cleanup import decide_contact
        g, d, _r = decide_contact("ZZZ_inconnu", 0.9,
                                    self._thresholds(), disabled=set(),
                                    unknown_action="delete")
        assert d == "deleted_unknown_group"


# =========================================================================
# manifest
# =========================================================================

class TestManifest:
    def test_save_load_roundtrip(self, tmp_path):
        from manifest import Manifest
        session = tmp_path / "session1"
        session.mkdir()
        m = Manifest.load_or_create(session)
        m.canonical_name = "20250903_site212097_Z3_Pass2_enr07"
        m.set_meta(n_site_tadarida="212097", n_point_fixe="Z3")
        m.save(session)
        assert (session / "_session_manifest.json").is_file()

        # Reload
        m2 = Manifest.load(session)
        assert m2 is not None
        assert m2.canonical_name == "20250903_site212097_Z3_Pass2_enr07"
        assert m2.meta.get("n_site_tadarida") == "212097"

    def test_idempotence_flag(self, tmp_path):
        """Un flag mis à True reste True après save/load."""
        from manifest import Manifest
        session = tmp_path / "session2"
        session.mkdir()
        m = Manifest.load_or_create(session)
        m.flags["renamed"] = True
        m.save(session)

        m2 = Manifest.load(session)
        assert m2.flags.get("renamed") is True
        assert m2.is_done("rename")

    def test_action_status_failure_not_done(self, tmp_path):
        """Une action avec status != 'ok' ne doit pas être considérée done."""
        from manifest import Manifest
        session = tmp_path / "session3"
        session.mkdir()
        m = Manifest.load_or_create(session)
        # Action échouée : flag ne doit pas passer à True
        m.record_action("rename", status="error", tool_version="test")
        m.save(session)
        # L'implémentation gère ça via flags (qui ne passe à True que sur "ok")
        assert m.flags.get("renamed", False) is False

    def test_partial_upload_not_done(self, tmp_path):
        """Régression reprise d'upload : une action 'partial' NE DOIT PAS marquer
        l'étape comme faite (sinon le 2e clic court-circuite l'upload et les WAV
        manquants ne repartent jamais)."""
        from manifest import Manifest
        session = tmp_path / "sess_partial"
        session.mkdir()
        m = Manifest.load_or_create(session)
        m.record_action("upload", status="partial", tool_version="test")
        assert m.flags.get("uploaded", False) is False
        assert m.is_done("upload") is False            # le bug corrigé
        # une fois l'upload complet réussi → l'étape est faite
        m.record_action("upload", status="ok", tool_version="test")
        assert m.is_done("upload") is True

    def test_is_done_unknown_type_needs_ok(self, tmp_path):
        """Type sans flag dédié : seule une action 'ok' compte comme faite."""
        from manifest import Manifest
        session = tmp_path / "sess_unknown"
        session.mkdir()
        m = Manifest.load_or_create(session)
        m.record_action("customstep", status="partial", tool_version="test")
        assert m.is_done("customstep") is False
        m.record_action("customstep", status="ok", tool_version="test")
        assert m.is_done("customstep") is True


# =========================================================================
# export_sessions — plan + run (portable Data/Data_k + meta)
# =========================================================================

class TestExportSessions:
    def _make_session(self, root: Path, name: str, *, with_data=True,
                      with_data_k=True, sibling_data_k=False):
        """Crée une mini-session sous root/<campagne>/<name>/."""
        camp = root / "MonContrat"
        session = camp / name
        session.mkdir(parents=True)
        (session / "_session_manifest.json").write_text(
            '{"schema_version": 1, "flags": {"uploaded": true}}', encoding="utf-8")
        (session / "participation-abc-observations.xlsx").write_bytes(b"PK\x03\x04xlsx")
        (session / "participation-abc-observations.sync.json").write_text(
            '{"entries":[]}', encoding="utf-8")
        (session / "_stats_before_cleanup.json").write_text("{}", encoding="utf-8")
        (session / "SMU_Summary.txt").write_text(
            "DATE,TIME,LAT,LON,TEMP\n", encoding="utf-8")
        if with_data:
            data = session / "Data"
            data.mkdir()
            (data / "raw1.wav").write_bytes(b"R" * 100)
            (data / "raw2.wav").write_bytes(b"R" * 200)
        if with_data_k and not sibling_data_k:
            dk = session / "Data_k"
            dk.mkdir()
            (dk / "seg_000.wav").write_bytes(b"K" * 50)
            (dk / "seg_001.wav").write_bytes(b"K" * 60)
        if sibling_data_k:
            sdk = camp / "Data_k" / name
            sdk.mkdir(parents=True)
            (sdk / "sib_000.wav").write_bytes(b"S" * 40)
        chi = session / "ChiroSurf_nuits" / "nuit1"
        chi.mkdir(parents=True)
        (chi / "note.txt").write_text("surf", encoding="utf-8")
        return session

    def test_plan_meta_and_data_k_default(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export
        session = self._make_session(tmp_path, "20250903_site212097_Z3_Pass2_enr07")
        dest = tmp_path / "usb"
        dest.mkdir()
        plan = plan_export(
            [ExportSessionSpec(session_path=session)],  # data_k=True, data=False
            dest, stamp="20260101_120000",
        )
        kinds = {f.kind for f in plan.files}
        assert "meta" in kinds
        assert "data_k" in kinds
        assert "data" not in kinds
        assert "chirosurf" in kinds
        rels = {f.rel_dst for f in plan.files}
        assert any(r.endswith("_session_manifest.json") for r in rels)
        assert any("/Data_k/" in r or r.endswith("Data_k/seg_000.wav")
                   or "Data_k/seg_000.wav" in r for r in rels)
        assert not any("/Data/" in r.replace("\\", "/") and "raw" in r for r in rels)
        assert plan.estimated_bytes > 0
        assert plan.dest_root.endswith("ChiroTool_export_20260101_120000")

    def test_plan_include_data(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export
        session = self._make_session(tmp_path, "sess_data")
        plan = plan_export(
            [ExportSessionSpec(session_path=session, include_data=True,
                               include_data_k=False)],
            tmp_path / "out", stamp="t1",
        )
        kinds = {f.kind for f in plan.files}
        assert "data" in kinds
        assert "data_k" not in kinds
        assert any("Data/raw1.wav" in f.rel_dst.replace("\\", "/") for f in plan.files)

    @pytest.mark.parametrize("where", ["", "Data"])
    @pytest.mark.parametrize("include_data", [False, True])
    def test_plan_takes_the_titley_log(self, tmp_path, where, include_data):
        """Le log Titley donne heures et températures à l'envoi : il part
        avec la nuit, à sa place, une seule fois (audit 44)."""
        import shutil
        from export_sessions import ExportSessionSpec, plan_export
        session = self._make_session(tmp_path, "sess_titley")
        shutil.copyfile(_TITLEY_LOG, session / where / "log_2026-08-21.csv")
        plan = plan_export(
            [ExportSessionSpec(session_path=session,
                               include_data=include_data)],
            tmp_path / "out", stamp="t3",
        )
        rels = [f.rel_dst.replace("\\", "/") for f in plan.files]
        expected = "/".join(p for p in (where, "log_2026-08-21.csv") if p)
        assert sum(r.endswith("/" + expected) for r in rels) == 1
        assert sum(r.endswith("log_2026-08-21.csv") for r in rels) == 1

    def test_plan_ignores_a_csv_that_is_not_a_titley_log(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export
        session = self._make_session(tmp_path, "sess_csv")
        (session / "log_notes.csv").write_text("a;b\n1;2\n", encoding="utf-8")
        plan = plan_export([ExportSessionSpec(session_path=session)],
                           tmp_path / "out", stamp="t4")
        assert not any(f.rel_dst.endswith("log_notes.csv") for f in plan.files)

    def test_plan_sibling_data_k_normalized(self, tmp_path):
        """Source campagne/Data_k/<session>/ → export .../<session>/Data_k/."""
        from export_sessions import ExportSessionSpec, plan_export
        session = self._make_session(
            tmp_path, "sess_sib", with_data_k=False, sibling_data_k=True,
        )
        plan = plan_export(
            [ExportSessionSpec(session_path=session, include_data_k=True)],
            tmp_path / "out", stamp="t2",
        )
        rels = [f.rel_dst.replace("\\", "/") for f in plan.files if f.kind == "data_k"]
        assert rels
        assert all("/Data_k/" in r for r in rels)
        assert any(r.endswith("sib_000.wav") for r in rels)

    def test_dry_run_writes_nothing(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export, run_export
        session = self._make_session(tmp_path, "sess_dry")
        dest = tmp_path / "usb"
        dest.mkdir()
        plan = plan_export(
            [ExportSessionSpec(session_path=session)], dest, stamp="dry1",
        )
        root = Path(plan.dest_root)
        res = run_export(plan, dry_run=True)
        assert res["dry_run"] is True
        assert res["n_copied"] == 0
        assert not root.exists()  # rien créé en dry-run

    def test_run_export_structure_and_manifest(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export, run_export
        import json
        session = self._make_session(tmp_path, "sess_run")
        dest = tmp_path / "usb"
        dest.mkdir()
        plan = plan_export(
            [ExportSessionSpec(session_path=session, include_data=False,
                               include_data_k=True)],
            dest, stamp="run1",
        )
        progress_calls = []

        def prog(done, total, label):
            progress_calls.append((done, total, label))

        res = run_export(plan, dry_run=False, progress=prog)
        assert res["n_errors"] == 0
        assert res["n_copied"] > 0
        root = Path(plan.dest_root)
        assert (root / "EXPORT_README.txt").is_file()
        assert (root / "export_manifest.json").is_file()
        man = json.loads((root / "export_manifest.json").read_text(encoding="utf-8"))
        assert man["schema"] == 1
        assert man["totals"]["n_copied"] == res["n_copied"]
        # Arborescence relative campagne/session
        sess_dir = root / "MonContrat" / "sess_run"
        assert (sess_dir / "_session_manifest.json").is_file()
        assert (sess_dir / "Data_k" / "seg_000.wav").is_file()
        assert not (sess_dir / "Data").exists()
        assert (sess_dir / "ChiroSurf_nuits" / "nuit1" / "note.txt").is_file()
        assert progress_calls  # progress appelé

    def test_collision_session_names(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export
        # Deux sessions même nom sous campagnes différentes → rel uniques
        s1 = self._make_session(tmp_path / "a", "SameName")
        # force même nom sous autre parent
        camp2 = tmp_path / "b" / "AutreContrat"
        s2 = camp2 / "SameName"
        s2.mkdir(parents=True)
        (s2 / "_session_manifest.json").write_text("{}", encoding="utf-8")
        plan = plan_export(
            [
                ExportSessionSpec(session_path=s1, campaign="C1"),
                ExportSessionSpec(session_path=s2, campaign="C1"),  # même campagne forcée
            ],
            tmp_path / "out", stamp="col",
        )
        rels = {s["rel_path"] for s in plan.sessions}
        assert len(rels) == 2  # SameName et SameName_2

    def test_wizard_group_helpers(self):
        """Helpers du wizard (groupement contrats) sans ouvrir de GUI."""
        from gui_export_wizard import _group_sessions, _session_label, _fmt_bytes
        groups = _group_sessions([
            {"nom_contrat": "Alpha", "date_debut": "2025-09-01",
             "n_point_fixe": "Z1", "n_passage": 1, "canonical_name": "n1"},
            {"campaign": "BetaCamp", "date_debut": "2025-08-01",
             "n_point_fixe": "Z2", "n_passage": 2, "id": "n2"},
        ])
        assert "Alpha" in groups
        assert "BetaCamp" in groups
        lbl = _session_label(groups["Alpha"][0])
        assert "Z1" in lbl and "Pass1" in lbl
        assert "MB" in _fmt_bytes(2_000_000) or "KB" in _fmt_bytes(2_000_000)


# =========================================================================
# walk_sessions / export USB Data_k-only (réintégration autre PC)
# =========================================================================

class TestWalkSessionsDataK:
    """Export Data_k-only : le scan ne doit pas prendre Data_k pour la session."""

    def _wav(self, path: Path, sr: int = 38400, frames: int = 50):
        import wave
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"\x01\x02" * frames)

    def _site(self, camp: Path, name: str, *, part_id="piddeadbeef", n_wav=2):
        session = camp / name
        session.mkdir(parents=True)
        dk = session / "Data_k"
        dk.mkdir()
        for i in range(n_wav):
            self._wav(
                dk / f"Car430176-2026-Pass2-Z1-SMU9_20260803_21000{i}_000.wav"
            )
        (session / "SM4_Summary.txt").write_text(
            "DATE,TIME,LAT,LON,TEMP\n", encoding="utf-8")
        (session / f"participation-{part_id}-observations.xlsx").write_bytes(
            b"PK\x03\x04xlsx")
        (session / "_session_manifest.json").write_text(
            '{"schema_version": 1, "meta": {'
            f'"vigiechiro_participation_id": "{part_id}"'
            '}, "flags": {"renamed": true, "te10_done": true, '
            '"uploaded": true, "analyzed": true}}',
            encoding="utf-8",
        )
        return session

    def test_walk_does_not_treat_data_k_as_session(self, tmp_path):
        from chiro_core import walk_sessions
        camp = tmp_path / "RN88"
        sess = self._site(camp, "20260803_site430176_Z1_Pass2_enr10")
        found = walk_sessions(tmp_path)
        assert found == [sess.resolve()]
        assert all(p.name != "Data_k" for p in found)

    def test_analyze_finds_xlsx_and_counts_data_k_wavs(self, tmp_path):
        from chiro_core import analyze_session
        camp = tmp_path / "RN88"
        sess = self._site(camp, "20260803_site430176_Z1_Pass2_enr10")
        s = analyze_session(sess)
        assert s.path == sess.resolve()
        assert s.name == sess.name
        assert s.campaign == "RN88"
        assert s.n_wav == 2
        assert s.n_wav_vigiechiro == 2
        assert s.has_observations_xlsx
        assert s.has_summary_txt
        assert s.flag_analyzed
        assert s.flag_renamed
        assert s.flag_te10_done
        assert s.has_data_k_mirror

    def test_analyze_data_k_path_remaps_to_parent(self, tmp_path):
        from chiro_core import analyze_session
        camp = tmp_path / "RN88"
        sess = self._site(camp, "20260803_site430176_Z1_Pass2_enr10")
        s = analyze_session(sess / "Data_k")
        assert s.path == sess.resolve()
        assert s.name == sess.name
        assert s.has_observations_xlsx
        assert s.flag_analyzed

    def test_export_roundtrip_scan_sees_xlsx(self, tmp_path):
        from chiro_core import analyze_session, walk_sessions
        from export_sessions import ExportSessionSpec, plan_export, run_export
        camp = tmp_path / "src" / "RN88"
        sess = self._site(camp, "20260803_site430176_Z1_Pass2_enr10")
        dest = tmp_path / "usb"
        dest.mkdir()
        plan = plan_export(
            [ExportSessionSpec(session_path=sess, include_data=False,
                               include_data_k=True)],
            dest, stamp="reint",
        )
        res = run_export(plan, dry_run=False)
        assert res["n_errors"] == 0
        export_root = Path(plan.dest_root)
        found = walk_sessions(export_root)
        assert len(found) == 1
        assert found[0].name == sess.name
        assert found[0].name != "Data_k"
        s = analyze_session(found[0])
        assert s.flag_analyzed
        assert s.has_observations_xlsx
        assert s.n_wav == 2

    def test_sibling_data_k_not_promoted_to_campaign(self, tmp_path):
        """campagne/Data_k/<session>/ ne doit pas faire de la campagne une session."""
        from chiro_core import walk_sessions
        camp = tmp_path / "MonContrat"
        sess = camp / "nuit1"
        sess.mkdir(parents=True)
        (sess / "Data").mkdir()
        self._wav(sess / "Data" / "raw.wav", sr=384000)
        sib = camp / "Data_k" / "nuit1"
        sib.mkdir(parents=True)
        self._wav(sib / "seg_000.wav")
        found = walk_sessions(tmp_path)
        assert found == [sess.resolve()]
        assert all(p.name != "Data_k" for p in found)

    def test_cleaned_session_found_via_manifest(self, tmp_path):
        """Plus aucun WAV (nettoyage) : le manifest suffit à retrouver la nuit."""
        from chiro_core import walk_sessions, analyze_session
        sess = tmp_path / "camp" / "nuit_clean"
        sess.mkdir(parents=True)
        (sess / "_session_manifest.json").write_text(
            '{"schema_version": 1, "flags": {"cleaned": true, "analyzed": true}}',
            encoding="utf-8",
        )
        (sess / "participation-abc-observations.xlsx").write_bytes(b"PK")
        found = walk_sessions(tmp_path)
        assert found == [sess.resolve()]
        s = analyze_session(sess)
        assert s.flag_analyzed
        assert s.n_wav == 0

    def test_repair_on_data_k_path_finds_participation_id(self, tmp_path):
        from repair import diagnose_and_repair_session
        camp = tmp_path / "RN88"
        sess = self._site(camp, "20260803_site430176_Z1_Pass2_enr10",
                          part_id="abc123pid")
        report = diagnose_and_repair_session(
            sess / "Data_k", token=None, apply=False, client=None,
        )
        assert report["participation_id"] == "abc123pid"
        assert report["has_xlsx"] is True
        assert Path(report["session"]) == sess.resolve()
        assert report["local_wav_count"] == 2

    def test_repair_recovers_id_from_xlsx_filename(self, tmp_path):
        from repair import (
            diagnose_and_repair_session,
            participation_id_from_observations_name,
        )
        assert participation_id_from_observations_name(
            "participation-deadbeef-observations.xlsx"
        ) == "deadbeef"
        sess = tmp_path / "nuit"
        sess.mkdir()
        (sess / "Data_k").mkdir()
        self._wav(sess / "Data_k" / "a.wav")
        (sess / "participation-fromfileid-observations.xlsx").write_bytes(b"PK")
        (sess / "_session_manifest.json").write_text(
            '{"schema_version": 1, "meta": {}, "flags": {}}', encoding="utf-8")
        report = diagnose_and_repair_session(
            sess, token=None, apply=False, client=None,
        )
        assert report["participation_id"] == "fromfileid"
        assert any("relu depuis" in n for n in (report.get("notes") or []))


class TestBatchRowClassify:
    def test_skipped_is_not_ok(self):
        from pipeline import classify_batch_row
        assert classify_batch_row({
            "session": "n15",
            "result": {"skipped": "métadonnées incomplètes (saisie wizard requise)"},
        }) == "skipped"
        assert classify_batch_row({"session": "n1", "result": {"phase": "prep"}}
                                  ) == "ok"
        assert classify_batch_row({"session": "n2", "error": "boom"}) == "error"
        assert classify_batch_row({
            "session": "n3", "result": {"error": "rename a échoué"},
        }) == "error"
        assert classify_batch_row({
            "session": "n4", "result": {"errors": ["aucun WAV"]},
        }) == "error"
        assert classify_batch_row({
            "session": "n5",
            "result": {"skipped": "déjà préparée", "already_done": True},
        }) == "ok"
        assert classify_batch_row({
            "session": "n6",
            "result": {"skipped": "déjà uploadé selon le manifest",
                       "already_uploaded": True},
        }) == "sent"

    def test_bilan_counts_already_sent_apart(self):
        """Lot Upload relancé : une nuit déjà envoyée n'est pas « ignorée »."""
        from pipeline import batch_bilan_lines
        lines = batch_bilan_lines([
            {"session": "nuit_envoyee",
             "result": {"skipped": "déjà uploadé selon le manifest",
                        "already_uploaded": True}},
            {"session": "nuit_neuve", "result": {"phase": "upload"}},
        ], total=2)
        text = "\n".join(lines)
        assert "1/2 OK, 1 déjà envoyée(s), 0 erreur(s)" in text
        assert "ignorée" not in text

    def test_bilan_names_ignored_nights(self):
        from pipeline import batch_bilan_lines
        lines = batch_bilan_lines([
            {"session": "nuit_sans_passage",
             "result": {"skipped": "métadonnées incomplètes (saisie wizard requise)"}},
            {"session": "nuit_faite",
             "result": {"skipped": "déjà préparée", "already_done": True}},
            {"session": "nuit_vide",
             "result": {"error": "Data_k ne contient aucun WAV. La préparation n'est pas un succès."}},
        ], total=3)
        text = "\n".join(lines)
        assert "nuit_sans_passage" in text
        assert "métadonnées incomplètes" in text
        assert "Nuits ignorées :" in text
        assert "nuit_vide" in text
        assert "Nuits en erreur :" in text
        assert "nuit_faite" not in text
        assert "1/3 OK, 1 ignorée(s), 1 erreur(s)" in text


class TestFinishUploadWithTrigger:
    """Branche all_already_present / trigger : toujours record_action, jamais
    de flag posé en silence si le compute échoue."""

    class _ClientOK:
        def participation_status(self, pid):
            return {"etat": None}

        def trigger_compute(self, pid):
            return {"ok": True}

    class _ClientFail:
        def participation_status(self, pid):
            return {"etat": None}

        def trigger_compute(self, pid):
            raise RuntimeError("HTTP 503 compute down")

    @pytest.mark.parametrize("etat", ["PLANIFIE", "EN_COURS", "TERMINE", "FINI"])
    def test_resume_does_not_retrigger(self, tmp_path, etat):
        from manifest import Manifest
        from pipeline import _finish_upload_with_trigger

        class Client:
            def participation_status(self, pid):
                return {"etat": etat}

            def trigger_compute(self, pid):
                raise AssertionError("nuit déjà lancée")

        result = _finish_upload_with_trigger(
            Client(), Manifest.load_or_create(tmp_path), tmp_path,
            {"phase": "upload", "steps": []}, part_id="pid", stats={})
        assert "error" not in result
        assert result["steps"][0]["etat"] == etat
        assert result["steps"][0]["skipped"]
        m2 = Manifest.load(tmp_path)
        assert m2.is_done("upload")
        last = m2.last_action("upload")
        assert last is not None
        assert last.stats.get("trigger_skipped") == etat

    def test_status_failure_does_not_trigger(self, tmp_path):
        from manifest import Manifest
        from pipeline import _finish_upload_with_trigger

        class Client:
            def participation_status(self, pid):
                raise RuntimeError("lecture impossible")

            def trigger_compute(self, pid):
                raise AssertionError("état inconnu")

        result = _finish_upload_with_trigger(
            Client(), Manifest.load_or_create(tmp_path), tmp_path,
            {"phase": "upload", "steps": []}, part_id="pid", stats={})
        assert "lecture impossible" in result["error"]
        assert not Manifest.load(tmp_path).is_done("upload")

    def test_trigger_ok_sets_uploaded_via_record_action(self, tmp_path):
        from manifest import Manifest
        from pipeline import _finish_upload_with_trigger

        session = tmp_path / "sess_ok"
        session.mkdir()
        m = Manifest.load_or_create(session)
        out: dict = {"phase": "upload", "steps": []}

        result = _finish_upload_with_trigger(
            self._ClientOK(), m, session, out,
            part_id="pid1",
            stats={"n_wavs": 3, "uploaded_now": 0, "already_present": 3,
                   "failed": 0, "all_already_present": True},
            notes_prefix="3 déjà présents (reprise)",
        )

        assert "error" not in result
        assert any(s.get("step") == "trigger_compute" and not s.get("error")
                   for s in result["steps"])
        m2 = Manifest.load(session)
        assert m2 is not None
        assert m2.flags.get("uploaded") is True
        assert m2.is_done("upload") is True
        last = m2.last_action("upload")
        assert last is not None
        assert last.status == "ok"
        assert last.stats.get("trigger_ok") is True
        assert last.stats.get("all_already_present") is True
        # Pas de mutation manuelle hors record_action : une seule action upload
        assert sum(1 for a in m2.actions if a.type == "upload") == 1

    def test_trigger_fail_no_uploaded_flag_error_surfaced(self, tmp_path):
        from manifest import Manifest
        from pipeline import _finish_upload_with_trigger

        session = tmp_path / "sess_fail"
        session.mkdir()
        m = Manifest.load_or_create(session)
        out: dict = {"phase": "upload", "steps": []}

        result = _finish_upload_with_trigger(
            self._ClientFail(), m, session, out,
            part_id="pid2",
            stats={"n_wavs": 5, "uploaded_now": 0, "already_present": 5,
                   "failed": 0, "all_already_present": True},
            notes_prefix="5 déjà présents (reprise)",
        )

        assert result.get("error")
        assert "trigger" in result["error"].lower() or "Tadarida" in result["error"]
        assert any(s.get("step") == "trigger_compute" and s.get("error")
                   for s in result["steps"])
        m2 = Manifest.load(session)
        assert m2 is not None
        assert m2.flags.get("uploaded") is False
        assert m2.is_done("upload") is False   # relance / repair possibles
        last = m2.last_action("upload")
        assert last is not None
        assert last.status == "error"
        assert last.stats.get("trigger_ok") is False
        assert "503" in (last.notes or "")


class TestPassageGuard:
    """Un Pass déjà écrit n'est pas remplacé. Les noms bruts restent renommables."""

    def _meta(self, n_passage: int):
        from naming import SessionMeta
        return SessionMeta(
            date_debut=datetime(2022, 7, 21), n_site_tadarida="430658",
            n_point_fixe="Z1", n_passage=n_passage, n_enregistreur=5,
            n_serie="24F319", nom_contrat="T")

    def test_refuses_to_rewrite_pass2_as_pass1(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        name = "Car430658-2022-Pass2-Z1-24F319_20220721_033014.wav"
        (sess / name).write_bytes(b"RIFF")
        res = rename_session(sess, self._meta(1), dry_run=False,
                             rename_folder=False, force=False)
        assert res.get("passage_conflict") is True
        assert res["executed"] == 0
        assert (sess / name).exists()

    def test_same_pass_is_not_a_conflict(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        name = "Car430658-2022-Pass2-Z1-24F319_20220721_033014.wav"
        (sess / name).write_bytes(b"RIFF")
        res = rename_session(sess, self._meta(2), dry_run=False,
                             rename_folder=False, force=False)
        assert not res.get("passage_conflict")
        assert not res.get("errors"), res.get("errors")
        assert res["executed"] == 0
        assert res["skipped_same_name"] == 1
        assert (sess / name).exists()

    def test_force_still_rewrites(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        src = "Car430658-2022-Pass2-Z1-24F319_20220721_033014.wav"
        dst = "Car430658-2022-Pass1-Z1-24F319_20220721_033014.wav"
        (sess / src).write_bytes(b"RIFF")
        res = rename_session(sess, self._meta(1), dry_run=False,
                             rename_folder=False, force=True)
        assert not res.get("passage_conflict")
        assert not res.get("errors"), res.get("errors")
        assert res["executed"] == 1
        assert not (sess / src).exists()
        assert (sess / dst).exists()

    def test_raw_name_still_renames(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        (sess / "20220721_033014.wav").write_bytes(b"RIFF")
        res = rename_session(sess, self._meta(1), dry_run=False,
                             rename_folder=False, force=False)
        assert not res.get("passage_conflict")
        assert not res.get("errors"), res.get("errors")
        assert res["executed"] == 1
        assert (sess / "Car430658-2022-Pass1-Z1-24F319_20220721_033014.wav").exists()

    def test_mixed_pass_numbers_refuse(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        a = "Car430658-2022-Pass1-Z1-24F319_20220721_033014.wav"
        b = "Car430658-2022-Pass2-Z1-24F319_20220721_033114.wav"
        (sess / a).write_bytes(b"RIFF")
        (sess / b).write_bytes(b"RIFF")
        res = rename_session(sess, self._meta(1), dry_run=False,
                             rename_folder=False, force=False)
        assert res.get("passage_conflict") is True
        assert res["executed"] == 0
        assert (sess / a).exists() and (sess / b).exists()


class TestEmptyDataKIsNotUploaded:
    def _meta(self):
        from naming import SessionMeta
        return SessionMeta(
            date_debut=datetime(2022, 7, 21), n_site_tadarida="430658",
            n_point_fixe="Z1", n_passage=2, n_enregistreur=5,
            n_serie="24F319", nom_contrat="T")

    def test_empty_data_k_is_an_error_before_any_client(self, tmp_path):
        from manifest import Manifest
        from pipeline import run_phase_upload
        session = tmp_path / "sess"
        (session / "Data_k").mkdir(parents=True)
        res = run_phase_upload(session, self._meta(), dry_run=False, token="nope")
        assert "aucun WAV" in res.get("error", "")
        assert not res.get("stop_batch")
        # Rien n'est écrit : pas de participation, pas de nuit marquée envoyée.
        loaded = Manifest.load(session)
        assert loaded is None or not loaded.is_done("upload")

    def _ready(self, tmp_path, n_wav: int):
        from manifest import Manifest
        session = tmp_path / "sess"
        data_k = session / "Data_k"
        data_k.mkdir(parents=True)
        for i in range(n_wav):
            (data_k / f"f{i}.wav").write_bytes(b"RIFF")
        m = Manifest.load_or_create(session)
        m.set_meta(
            vigiechiro_site_id="site1",
            # Identifiant résolu pour ce carré : l'Upload le reprend.
            vigiechiro_site_numero="430658",
            vigiechiro_participation_id="part1",
            vigiechiro_participation_date="2022-07-21",
        )
        m.save(session)
        return session

    def test_listing_token_expired_stops_and_does_not_mark_sent(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        from vigiechiro_api import TokenExpiredError, VigieChiroClient
        session = self._ready(tmp_path, 1)

        def boom(self, pid):
            raise TokenExpiredError("token Vigie-Chiro invalide ou expiré")

        def unreadable(self, pid):
            # Le contrôle de propriétaire ne doit pas appeler le portail
            # ici, ni conclure qu'il faut créer une autre participation.
            raise TokenExpiredError("token Vigie-Chiro invalide ou expiré")

        monkeypatch.setattr(VigieChiroClient, "get_participation", unreadable)
        monkeypatch.setattr(VigieChiroClient, "list_participation_files", boom)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16)
        assert res.get("stop_batch") is True
        assert "expir" in res.get("error", "").lower()
        loaded = Manifest.load(session)
        assert not loaded.is_done("upload")
        assert loaded.meta.get("vigiechiro_participation_id") == "part1"

    def test_token_expired_mid_upload_does_not_send_the_rest(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        from vigiechiro_api import TokenExpiredError, VigieChiroClient
        session = self._ready(tmp_path, 3)
        calls: list[str] = []

        def listed(self, pid):
            return []

        def upload_wav(self, pid, wav):
            calls.append(wav.name)
            raise TokenExpiredError("token Vigie-Chiro invalide ou expiré")

        def unreadable(self, pid):
            raise TokenExpiredError("token Vigie-Chiro invalide ou expiré")

        def participation_status(self, participation_id):
            return {"etat": "EN_COURS"}

        monkeypatch.setattr(VigieChiroClient, "get_participation", unreadable)
        monkeypatch.setattr(VigieChiroClient, "participation_status",
                            participation_status)
        monkeypatch.setattr(VigieChiroClient, "list_participation_files", listed)
        monkeypatch.setattr(VigieChiroClient, "upload_wav", upload_wav)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        assert calls == ["f0.wav"]
        assert res.get("stop_batch") is True
        loaded = Manifest.load(session)
        assert not loaded.is_done("upload")
        assert loaded.meta.get("vigiechiro_participation_id") == "part1"

    def _patch_upload_client(self, monkeypatch, *, get_participation,
                             create=None):
        from vigiechiro_api import VigieChiroClient
        uploaded: list[tuple] = []

        def me(self):
            return {"_id": "colleague"}

        def iter_participations(self, mine_only=True, page_size=50, params=None):
            return iter(())

        def iter_site_participations(self, site_id, *args, **kwargs):
            # Recherche d'une participation déjà créée avant d'en créer une :
            # sans ce faux, le test interrogeait le vrai portail.
            return iter(())

        def create_participation(self, site_id, **kwargs):
            if create is not None:
                return create(site_id, **kwargs)
            raise AssertionError("création inattendue")

        def list_participation_files(self, participation_id, progress=None):
            uploaded.append(("list", participation_id))
            return []

        def upload_wav(self, participation_id, path, on_progress=None, **kwargs):
            uploaded.append(("wav", participation_id, Path(path).name))
            return {"_id": "f", "titre": Path(path).name}

        def participation_status(self, participation_id):
            return {"etat": "PLANIFIE"}

        monkeypatch.setattr(VigieChiroClient, "me", me)
        monkeypatch.setattr(VigieChiroClient, "get_participation", get_participation)
        monkeypatch.setattr(VigieChiroClient, "iter_participations", iter_participations)
        monkeypatch.setattr(VigieChiroClient, "iter_site_participations",
                            iter_site_participations)
        monkeypatch.setattr(VigieChiroClient, "create_participation", create_participation)
        monkeypatch.setattr(VigieChiroClient, "list_participation_files",
                            list_participation_files)
        monkeypatch.setattr(VigieChiroClient, "upload_wav", upload_wav)
        monkeypatch.setattr(VigieChiroClient, "participation_status",
                            participation_status)
        return uploaded

    def test_foreign_participation_id_is_replaced(self, tmp_path, monkeypatch):
        """Export : l'id de l'expéditeur ne doit pas bloquer l'envoi."""
        from types import SimpleNamespace
        from manifest import Manifest
        from pipeline import run_phase_upload

        session = self._ready(tmp_path, 1)

        def get_participation(self, pid):
            return SimpleNamespace(
                raw={"_id": pid, "observateur": {"_id": "kevin"}},
            )

        def create(site_id, **kwargs):
            return {"_id": "part-colleague"}

        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=get_participation, create=create)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        steps = [s.get("step") for s in res.get("steps") or []]
        assert "drop_foreign_participation" in steps
        assert ("wav", "part-colleague", "f0.wav") in uploaded
        assert Manifest.load(session).meta["vigiechiro_participation_id"] == (
            "part-colleague"
        )
        assert not res.get("error")

    def test_missing_participation_is_replaced(self, tmp_path, monkeypatch):
        """404 : l'identifiant stocké n'existe pas pour ce jeton."""
        from vigiechiro_api import NotFoundError
        from manifest import Manifest
        from pipeline import run_phase_upload

        session = self._ready(tmp_path, 1)

        def get_participation(self, pid):
            raise NotFoundError("ressource introuvable")

        def create(site_id, **kwargs):
            return {"_id": "part-new"}

        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=get_participation, create=create)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        steps = [s.get("step") for s in res.get("steps") or []]
        assert "drop_foreign_participation" in steps
        assert ("wav", "part-new", "f0.wav") in uploaded
        assert Manifest.load(session).meta["vigiechiro_participation_id"] == (
            "part-new"
        )
        assert not res.get("error")

    def test_unreadable_participation_is_kept(self, tmp_path, monkeypatch):
        """Un trou de réseau ne doit pas créer une deuxième participation."""
        from pipeline import run_phase_upload

        session = self._ready(tmp_path, 1)

        def get_participation(self, pid):
            raise OSError("offline")

        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=get_participation)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        steps = [s.get("step") for s in res.get("steps") or []]
        assert "drop_foreign_participation" not in steps
        assert ("wav", "part1", "f0.wav") in uploaded
        assert not res.get("error")

    def _owner_get(self):
        from types import SimpleNamespace

        def get_participation(self, pid):
            return SimpleNamespace(
                raw={"_id": pid, "observateur": {"_id": "colleague"}},
            )

        return get_participation

    def test_terminal_night_does_not_list_wavs(self, tmp_path, monkeypatch):
        """TERMINE ou FINI : pas de listing, pas d'envoi. Tableur manquant : fetch."""
        from manifest import Manifest
        from pipeline import run_phase_upload, upload_followup
        from vigiechiro_api import VigieChiroClient

        session = self._ready(tmp_path, 3)
        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=self._owner_get())

        def status(self, pid):
            return {"etat": "fini"}

        monkeypatch.setattr(VigieChiroClient, "participation_status", status)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        kinds = [item[0] for item in uploaded]
        assert "list" not in kinds
        assert "wav" not in kinds
        assert res.get("already_analyzed") is True
        assert res.get("skip_wait") is True
        assert res.get("fetch_without_wait") is True
        assert upload_followup(res) == "fetch"
        assert not res.get("error")
        loaded = Manifest.load(session)
        assert not loaded.is_done("upload")
        assert loaded.meta.get("vigiechiro_participation_id") == "part1"

    def test_terminal_night_with_xlsx_skips_fetch(self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload, upload_followup
        from vigiechiro_api import VigieChiroClient

        session = self._ready(tmp_path, 2)
        (session / "participation-part1-observations.xlsx").write_bytes(b"PK")
        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=self._owner_get())

        def status(self, pid):
            return {"etat": "TERMINE"}

        monkeypatch.setattr(VigieChiroClient, "participation_status", status)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        kinds = [item[0] for item in uploaded]
        assert "list" not in kinds
        assert "wav" not in kinds
        assert res.get("fetch_skipped") is True
        assert upload_followup(res) == "done"
        assert Manifest.load(session).is_done("upload")

    def test_unreadable_status_still_lists_files(self, tmp_path, monkeypatch):
        """Un état illisible n'est pas une nuit déjà analysée."""
        from pipeline import run_phase_upload
        from vigiechiro_api import VigieChiroClient

        session = self._ready(tmp_path, 1)
        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=self._owner_get())

        def status(self, pid):
            raise OSError("offline")

        monkeypatch.setattr(VigieChiroClient, "participation_status", status)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        assert ("list", "part1") in uploaded
        assert ("wav", "part1", "f0.wav") in uploaded
        assert not res.get("already_analyzed")
        assert not res.get("stop_batch")

    def test_status_token_expired_stops_before_listing(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        from vigiechiro_api import TokenExpiredError, VigieChiroClient

        session = self._ready(tmp_path, 2)
        uploaded = self._patch_upload_client(
            monkeypatch, get_participation=self._owner_get())

        def status(self, pid):
            raise TokenExpiredError("token Vigie-Chiro invalide ou expiré")

        monkeypatch.setattr(VigieChiroClient, "participation_status", status)
        res = run_phase_upload(
            session, self._meta(), dry_run=False, token="x" * 16, max_workers=1)
        kinds = [item[0] for item in uploaded]
        assert "list" not in kinds
        assert "wav" not in kinds
        assert res.get("stop_batch") is True
        assert "expir" in res.get("error", "").lower()
        loaded = Manifest.load(session)
        assert not loaded.is_done("upload")
        assert loaded.meta.get("vigiechiro_participation_id") == "part1"


# =========================================================================
# taxons + cleanup intégration (règle OR WAV)
# =========================================================================

class TestCleanupFileDecision:
    """La règle OR : un WAV est gardé dès qu'UN contact est kept.

    Sur un vrai ``cleanup_session`` : WAV factices dans ``Data_k`` et tableur
    d'observations (la règle n'est pas recodée dans le test)."""

    _HEADERS = ["nom du fichier", "temps_debut", "temps_fin", "frequence_mediane",
                "tadarida_taxon", "tadarida_probabilite", "tadarida_taxon_autre",
                "observateur_taxon", "observateur_probabilite",
                "validateur_taxon", "validateur_probabilite"]
    _MIXED = "Car212097-2025-Pass2-Z3-SMU03126_20250903_220000_000.wav"
    _NOISE = "Car212097-2025-Pass2-Z3-SMU03126_20250903_220100_000.wav"

    def _clean(self, tmp_path):
        import openpyxl
        from cleanup import cleanup_session
        session = tmp_path / "20250903_site212097_Z3_Pass2_enr07"
        data_k = session / "Data_k"
        data_k.mkdir(parents=True)
        for fn in (self._MIXED, self._NOISE):
            (data_k / fn).write_bytes(b"RIFFxxxxWAVE")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(self._HEADERS)
        contacts = ([(self._MIXED, "Pippip", 0.9)]
                    + [(self._MIXED, "noise", 0.9)] * 3
                    + [(self._NOISE, "noise", 0.9)] * 3)
        for fn, taxon, proba in contacts:
            ws.append([fn, 1.0, 2.0, 45.0, taxon, proba, "", "", "", "", ""])
        wb.save(session / "participation-abc-observations.xlsx")
        out = cleanup_session(
            session, thresholds={"chiros": 0.5, "orthos": 0.5,
                                 "micromam": 0.5, "oiseaux": 0.5},
            disabled=set(), silent_policy="delete", dry_run=False)
        assert not out["errors"], out["errors"]
        return out, data_k

    def test_or_rule_keeps_file_with_one_chiro(self, tmp_path):
        """Un WAV avec 1 Pippip à 0,9 et 3 noise → gardé."""
        out, data_k = self._clean(tmp_path)
        assert (data_k / self._MIXED).is_file()

    def test_or_rule_deletes_file_with_only_noise(self, tmp_path):
        out, data_k = self._clean(tmp_path)
        assert not (data_k / self._NOISE).exists()
        assert out["n_deleted"] == 1


# =========================================================================
# registry
# =========================================================================

class TestRegistry:
    def test_apply_sync_result_does_not_need_the_api(self, tmp_path):
        from registry import Registry
        r = Registry(tmp_path)
        try:
            result = {
                "total_fetched": 2,
                "updates": [],
                "ghosts": [{
                    "participation_id": "abc",
                    "site_id": "site",
                    "site_numero": "430001",
                    "point": "Z1",
                    "date_debut": "2026-08-01",
                    "etat": "FINI",
                }],
                "unchanged": [],
                "errors": [],
            }
            r.apply_sync_result(result)
            rows = r.all_sessions(include_archived=True)
            ghost = next(s for s in rows if s["id"] == "ghost_abc")
            assert ghost["api_etat"] == "FINI"
            assert ghost["vigiechiro_participation_id"] == "abc"
            assert ghost["source"] == "server"
        finally:
            r.close()

    def test_sync_cancel_stops_before_the_end(self, tmp_path, monkeypatch):
        """Vrai ``fetch_all_pages`` (seul chemin de la Sync), portail
        simulé à 500 nuits : l'annulation arrête la lecture après la
        première page et rien n'est écrit."""
        import threading
        from registry import Registry
        import vigiechiro_api

        pages: list[int] = []

        class _Client(vigiechiro_api.VigieChiroClient):
            def _request(self, method, path, params=None, **kw):
                assert path == "/moi/participations"
                n = params["page"]
                pages.append(n)
                size = params["max_results"]
                start = (n - 1) * size
                items = [{"_id": f"p{i}", "site": {}, "point": "",
                          "date_debut": "", "traitement": {}}
                         for i in range(start, min(start + size, 500))]
                return {"_items": items, "_meta": {"total": 500}}

        monkeypatch.setattr(vigiechiro_api, "VigieChiroClient", _Client)
        cancel = threading.Event()
        seen: list[int] = []

        def on_progress(n, _total):
            seen.append(n)
            if n >= 30:
                cancel.set()

        r = Registry(tmp_path)
        try:
            result = r.sync_from_api(
                "x" * 32, on_progress=on_progress,
                apply_changes=False, cancel=cancel,
            )
            assert result["errors"] == ["synchronisation annulée"]
            assert result["total_fetched"] == 0
            assert result["updates"] == [] and result["ghosts"] == []
            assert pages == [1]              # pages 2 à 6 jamais demandées
            assert seen == [99]
            assert r.all_sessions(include_archived=True) == []
        finally:
            r.close()

    def test_fresh_create_empty(self, tmp_path):
        from registry import Registry
        r = Registry(tmp_path)
        try:
            assert r.list_sessions() == []
            assert r.all_sessions(include_archived=True) == []
            assert r.stats()["total"] == 0
        finally:
            r.close()

    def test_upsert_inserted_then_updated(self, tmp_path):
        from registry import Registry
        r = Registry(tmp_path)
        try:
            action1 = r.upsert_session({
                "id": "test_session_1",
                "canonical_name": "20250903_site212097_Z3_Pass2_enr07",
                "nom_contrat": "Contrat A",
            })
            assert action1 == "inserted"

            action2 = r.upsert_session({
                "id": "test_session_1",
                "canonical_name": "20250903_site212097_Z3_Pass2_enr07",
                "nom_contrat": "Contrat A",
            })
            assert action2 == "updated"
        finally:
            r.close()

    def test_thread_safe_upsert(self, tmp_path):
        """Upsert depuis un autre thread ne doit pas lever ProgrammingError."""
        import threading

        from registry import Registry
        r = Registry(tmp_path)
        try:
            results = []
            def worker():
                try:
                    a = r.upsert_session({
                        "id": "cross_thread",
                        "canonical_name": "cross",
                    })
                    results.append(("ok", a))
                except Exception as e:
                    results.append(("err", str(e)))
            t = threading.Thread(target=worker)
            t.start()
            t.join()
            assert results == [("ok", "inserted")]
        finally:
            r.close()

    def test_batch_feed_from_scan(self, tmp_path):
        """feed_from_scan doit être transactionnel (pas 1 commit/session)."""
        from registry import Registry
        r = Registry(tmp_path)
        try:
            # Simule un SessionState-like via dict
            states = [
                {"name": f"session_{i}", "path": f"/tmp/session_{i}",
                 "campaign": "TestCamp", "n_wav": i, "total_bytes": i * 1000}
                for i in range(10)
            ]
            result = r.feed_from_scan(states)
            assert result["inserted"] == 10
            assert result["updated"] == 0
            # Re-feed → tout en update
            result2 = r.feed_from_scan(states)
            assert result2["inserted"] == 0
            assert result2["updated"] == 10
        finally:
            r.close()


# =========================================================================
# materiels
# =========================================================================

class TestMateriels:
    def test_save_load_roundtrip(self, tmp_path, monkeypatch):
        import materiels as mm
        # Redirige le stockage vers un tempdir
        fake_path = tmp_path / "materiels.json"
        monkeypatch.setattr(mm, "_materiels_path", lambda: fake_path)

        ms = [
            mm.Materiel(id=1, marque="WA", modele="SM4BAT",
                         serie_enr="S4U001", micro_modele="SMX-U1"),
            mm.Materiel(id=7, marque="Audiomoth", serie_enr="AM007"),
        ]
        mm.save_materiels(ms)
        assert fake_path.is_file()

        loaded = mm.load_materiels()
        assert len(loaded) == 2
        assert loaded[0].id == 1
        assert loaded[0].modele == "SM4BAT"
        assert loaded[1].id == 7

    def test_find_by_id_and_serial(self, tmp_path, monkeypatch):
        import materiels as mm
        monkeypatch.setattr(mm, "_materiels_path",
                            lambda: tmp_path / "materiels.json")
        ms = [
            mm.Materiel(id=7, serie_enr="S4U04784", modele="SM4BAT"),
        ]
        mm.save_materiels(ms)
        loaded = mm.load_materiels()
        assert mm.find_by_id(loaded, 7).modele == "SM4BAT"
        assert mm.find_by_id(loaded, 99) is None
        assert mm.find_by_serial(loaded, "S4U04784").id == 7
        assert mm.find_by_serial(loaded, "s4u04784").id == 7  # case-insensitive

    def test_save_empty_refuses_to_overwrite(self, tmp_path, monkeypatch):
        """Le garde-fou anti-effacement : save([]) ne doit pas écraser
        une liste existante sauf si allow_clear=True."""
        import materiels as mm
        fake_path = tmp_path / "materiels.json"
        monkeypatch.setattr(mm, "_materiels_path", lambda: fake_path)

        # 1. On sauvegarde 2 matériels
        ms = [mm.Materiel(id=1, modele="SM4BAT"),
              mm.Materiel(id=7, modele="Audiomoth")]
        mm.save_materiels(ms)
        assert len(mm.load_materiels()) == 2

        # 2. Tentative d'écraser par []: REFUS
        mm.save_materiels([])
        assert len(mm.load_materiels()) == 2, \
            "liste vide ne doit PAS écraser une liste non-vide"

        # 3. Suppression explicite : OK
        mm.save_materiels([], allow_clear=True)
        assert len(mm.load_materiels()) == 0

    def test_save_creates_backup(self, tmp_path, monkeypatch):
        """save_materiels doit créer un .bak avant écrasement."""
        import materiels as mm
        fake_path = tmp_path / "materiels.json"
        monkeypatch.setattr(mm, "_materiels_path", lambda: fake_path)

        mm.save_materiels([mm.Materiel(id=1, modele="A")])
        # Second save → .bak créé
        mm.save_materiels([mm.Materiel(id=1, modele="B")])
        bak = fake_path.with_suffix(fake_path.suffix + ".bak")
        assert bak.is_file()

    def test_next_free_id(self):
        import materiels as mm
        ms = [mm.Materiel(id=1), mm.Materiel(id=3), mm.Materiel(id=5)]
        assert mm.next_free_id(ms) == 2
        assert mm.next_free_id(ms, start=4) == 4
        assert mm.next_free_id(ms, start=5) == 6

    def test_empty_materiel(self):
        import materiels as mm
        m = mm.Materiel(id=1)
        assert m.is_empty() is True
        m2 = mm.Materiel(id=2, modele="Test")
        assert m2.is_empty() is False


# =========================================================================
# rename : auto-cicatrisation des doublons de casse (régression v0.3.1)
# =========================================================================

class TestRenameAutoHeal:
    """Garde-fou contre la régression « Terminé avec erreurs » :

    un run de prep interrompu peut laisser, pour un même timestamp, la source
    (casse minuscule) ET sa cible canonique déjà renommée, byte-identiques.
    Le re-run NE DOIT PAS bloquer toute la session : la source redondante est
    mise en quarantaine, la cible conservée. Un vrai conflit (contenu
    différent) doit en revanche TOUJOURS bloquer (zéro écrasement).
    """

    def _meta(self):
        from naming import SessionMeta
        return SessionMeta(
            date_debut=datetime(2025, 9, 3), n_site_tadarida="212097",
            n_point_fixe="Z3", n_passage=2, n_enregistreur=7,
            n_serie="SMU03126", nom_contrat="T",
        )

    def _wav(self, path: Path, frames: int = 100):
        import wave
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(384000)
            w.writeframes(b"\x01\x02" * frames)

    def test_identical_existing_target_is_quarantined(self, tmp_path):
        import shutil

        from naming import compute_new_wav_name
        from rename import rename_session
        meta = self._meta()
        sess = tmp_path / "rawsess"
        sess.mkdir()
        # 1 fichier brut qui se renomme proprement
        self._wav(sess / "SMU03126_20250903_210000.wav")
        # 1 fichier brut (casse minuscule) dont la cible canonique existe DÉJÀ,
        # identique → doublon résiduel à cicatriser
        src_dup = sess / "smu03126_20250903_210523.wav"
        self._wav(src_dup)
        canon = compute_new_wav_name(meta, src_dup.name)
        assert canon is not None
        shutil.copy(src_dup, sess / canon)   # cible identique pré-existante

        res = rename_session(sess, meta, dry_run=False, rename_folder=False)

        assert not res.get("errors"), f"ne doit pas bloquer : {res.get('errors')}"
        assert res.get("quarantined", 0) == 1
        assert (sess / "_doublons_casse").is_dir()
        assert not src_dup.exists(), "la source redondante doit être déplacée"
        assert (sess / canon).is_file(), "la cible canonique doit être conservée"

    def test_different_existing_target_blocks(self, tmp_path):
        from naming import compute_new_wav_name
        from rename import rename_session
        meta = self._meta()
        sess = tmp_path / "rawsess2"
        sess.mkdir()
        src = sess / "smu03126_20250903_210523.wav"
        self._wav(src, frames=100)
        canon = compute_new_wav_name(meta, src.name)
        self._wav(sess / canon, frames=50)   # cible DIFFÉRENTE → vrai conflit

        res = rename_session(sess, meta, dry_run=False, rename_folder=False)

        assert res.get("errors"), "un conflit réel (contenu différent) doit bloquer"
        assert src.exists(), "la source ne doit pas être touchée en cas de conflit"


# =========================================================================
# synthesis : récap par espèce d'une nuit
# =========================================================================

class TestSynthesis:
    HEADERS = ["nom du fichier", "tadarida_taxon", "observateur_taxon"]

    def _rows(self):
        return [
            ["f1.wav", "Pippip", None],      # Tadarida chiros
            ["f1.wav", "Pippip", None],      # même espèce, même fichier
            ["f2.wav", "Nycnoc", "Pippip"],  # validé Pippip → écrase Nycnoc
            ["f3.wav", "noise", None],       # bruit
            ["f4.wav", None, None],          # aucune espèce → ignoré
            ["f5.wav", "", ""],              # vide → ignoré
        ]

    def test_counts_and_totals(self):
        from synthesis import compute_night_synthesis
        res = compute_night_synthesis(self.HEADERS, self._rows())
        by_taxon = {s["taxon"]: s for s in res["species"]}

        # Pippip : 3 contacts (2 Tadarida + 1 validé), 2 fichiers (f1, f2)
        assert by_taxon["Pippip"]["n_contacts"] == 3
        assert by_taxon["Pippip"]["n_fichiers"] == 2
        assert by_taxon["Pippip"]["validated"] is True
        assert by_taxon["Pippip"]["groupe"] == "chiros"

        # Nycnoc écrasé par la validation observateur → absent
        assert "Nycnoc" not in by_taxon

        # noise compté à part
        assert by_taxon["noise"]["n_contacts"] == 1

        assert res["total_contacts"] == 4          # 3 Pippip + 1 noise
        assert res["total_fichiers"] == 3          # f1, f2, f3
        assert res["by_group"]["chiros"] == 3
        assert res["by_group"]["noise"] == 1

    def test_sorted_desc(self):
        from synthesis import compute_night_synthesis
        res = compute_night_synthesis(self.HEADERS, self._rows())
        counts = [s["n_contacts"] for s in res["species"]]
        assert counts == sorted(counts, reverse=True)

    def test_missing_columns_graceful(self):
        from synthesis import compute_night_synthesis
        res = compute_night_synthesis(["a", "b"], [[1, 2], [3, 4]])
        assert res["species"] == []
        assert res["total_contacts"] == 0
        assert res["total_fichiers"] == 0

    def test_empty_rows(self):
        from synthesis import compute_night_synthesis
        res = compute_night_synthesis(self.HEADERS, [])
        assert res["total_contacts"] == 0


# =========================================================================
# validation : filtrage pur + menu taxons dynamique
# =========================================================================

class TestValidationFilters:
    CI = {"nom du fichier": 0, "tadarida_taxon": 1,
          "tadarida_probabilite": 2, "observateur_taxon": 3}

    def _rows(self):
        # [fichier, tadarida, proba, observateur]
        return [
            ["f1.wav", "Pippip", 0.9, None],
            ["f2.wav", "Pippip", 0.3, None],
            ["f3.wav", "Nycnoc", 0.8, None],
            ["f4.wav", "barbar", 0.2, "barbar"],   # patrimonial + validé
            ["f5.wav", "noise", 0.95, None],
        ]

    def test_proba_filter(self):
        from gui_validation import row_passes_filters as rp
        r = ["f", "Pippip", 0.3, None]
        assert rp(r, self.CI, proba_min=0.0) is True
        assert rp(r, self.CI, proba_min=0.5) is False

    def test_taxon_filter(self):
        from gui_validation import row_passes_filters as rp
        r = ["f", "Pippip", 0.9, None]
        assert rp(r, self.CI, taxon_filter="Pippip") is True
        assert rp(r, self.CI, taxon_filter="Nycnoc") is False
        assert rp(r, self.CI, taxon_filter="Tous") is True

    def test_chiros_only(self):
        from gui_validation import row_passes_filters as rp
        assert rp(["f", "Pippip", 0.9, None], self.CI, only_chiros=True) is True
        assert rp(["f", "noise", 0.9, None], self.CI, only_chiros=True) is False

    def test_hide_cleaned(self):
        from gui_validation import row_passes_filters as rp
        r = ["f", "Pippip", 0.9, None]
        assert rp(r, self.CI, hide_cleaned=True, wav_present=True) is True
        assert rp(r, self.CI, hide_cleaned=True, wav_present=False) is False
        assert rp(r, self.CI, hide_cleaned=False, wav_present=False) is True

    def test_only_unvalidated(self):
        from gui_validation import row_passes_filters as rp
        assert rp(["f", "Pippip", 0.9, "Pippip"], self.CI,
                  only_unvalidated=True) is False
        assert rp(["f", "Pippip", 0.9, None], self.CI,
                  only_unvalidated=True) is True

    def test_only_observer_taxon(self):
        from gui_validation import row_passes_filters as rp
        assert rp(["f", "Pippip", 0.9, "Pippip"], self.CI,
                  only_observer_taxon=True) is True
        assert rp(["f", "Pippip", 0.9, None], self.CI,
                  only_observer_taxon=True) is False
        assert rp(["f", "Pippip", 0.9, ""], self.CI,
                  only_observer_taxon=True) is False
        # Les deux filtres opposés : rien ne passe
        assert rp(["f", "Pippip", 0.9, "Pippip"], self.CI,
                  only_unvalidated=True, only_observer_taxon=True) is False

    def test_only_patrimonial(self):
        from gui_validation import row_passes_filters as rp, PATRIMONIAL_CODES
        assert rp(["f", "barbar", 0.9, None], self.CI, only_patrimonial=True,
                  patrimonial_codes=PATRIMONIAL_CODES) is True
        assert rp(["f", "Pippip", 0.9, None], self.CI, only_patrimonial=True,
                  patrimonial_codes=PATRIMONIAL_CODES) is False

    def test_eligible_taxons_all(self):
        from gui_validation import eligible_taxons
        t = eligible_taxons(self._rows(), self.CI, proba_min=0.0)
        assert set(t) == {"Pippip", "Nycnoc", "barbar", "noise"}

    def test_eligible_taxons_reflects_proba(self):
        from gui_validation import eligible_taxons
        # proba ≥ 0.5 : barbar (0.2) et Pippip/f2 (0.3) sortent ; Pippip reste (f1=0.9)
        t = eligible_taxons(self._rows(), self.CI, proba_min=0.5)
        assert set(t) == {"Pippip", "Nycnoc", "noise"}
        assert "barbar" not in t

    def test_eligible_taxons_reflects_hide_cleaned(self):
        from gui_validation import eligible_taxons
        # f3 (Nycnoc) supprimé au nettoyage → disparaît de la liste
        wav_present = [True, True, False, True, True]
        t = eligible_taxons(self._rows(), self.CI, hide_cleaned=True,
                            wav_present=wav_present)
        assert "Nycnoc" not in t
        assert "Pippip" in t

    def test_eligible_taxons_observer_only(self):
        from gui_validation import eligible_taxons
        t = eligible_taxons(self._rows(), self.CI, only_observer_taxon=True)
        assert t == ["barbar"]

    def test_sort_proba_desc_missing_last(self):
        from gui_validation import sort_filtered_indexes
        ci = {"tadarida_probabilite": 0, "nom du fichier": 1}
        rows = [[0.2, "a"], [0.9, "b"], [None, "c"], [0.5, "d"]]
        out = sort_filtered_indexes([0, 1, 2, 3], rows, ci, "tad_proba",
                                    descending=True)
        assert out == [1, 3, 0, 2]          # 0.9, 0.5, 0.2, puis manquant

    def test_sort_taxon_asc(self):
        from gui_validation import sort_filtered_indexes
        ci = {"tadarida_taxon": 0}
        rows = [["Pippip"], ["barbar"], ["Nycnoc"]]
        out = sort_filtered_indexes([0, 1, 2], rows, ci, "tad_taxon")
        assert out == [1, 2, 0]              # barbar, Nycnoc, Pippip

    def test_count_observer_progress(self):
        from gui_validation import count_observer_progress
        headers = ["nom du fichier", "tadarida_taxon", "observateur_taxon"]
        rows = [
            ["a", "pippip", "pippip"],
            ["b", "noise", ""],
            ["c", "barbar", None],
            [None, None, None],
        ]
        d = count_observer_progress(headers, rows)
        assert d["n_total"] == 3
        assert d["n_validated"] == 1

    def test_issue3_vu_coherent_with_synthesis(self):
        """_Vu issue #3 : synthèse « validés seulement » = compteur observateur."""
        from chirosurf_nights import read_csv
        from synthesis import compute_night_synthesis
        from gui_validation import count_observer_progress
        sample = _issue3_sample("Nuit_1-observations_Vu.csv")
        if not sample.is_file():
            import pytest
            pytest.skip("samples issue #3 absents")
        headers, rows = read_csv(sample)
        c = count_observer_progress(headers, rows)
        s_all = compute_night_synthesis(headers, rows)
        s_vo = compute_night_synthesis(headers, rows, validated_only=True)
        assert c["n_total"] == 8000
        assert c["n_validated"] == 16
        assert s_all["validated_contacts"] == 16
        assert s_vo["total_contacts"] == 16
        assert s_all["total_contacts"] == 8000


# =========================================================================
# activity_graph : cascade des filtres (site → point → passage → nuit)
# =========================================================================

class TestActivityCascade:
    def _agg(self):
        # clé = (site, point, passage, night, taxon) -> bins
        return {
            ("212097", "Z1", 1, "2026-06-01", "Pippip"): [1],
            ("212097", "Z2", 1, "2026-06-01", "Nycnoc"): [1],
            ("212097", "Z1", 2, "2026-06-02", "Pippip"): [1],
            ("999999", "A1", 1, "2026-05-01", "Barbar"): [1],
        }

    def test_no_selection_all_options(self):
        from activity_graph import cascade_options
        o = cascade_options(self._agg())
        assert o["sites"] == ["212097", "999999"]
        assert set(o["points"]) == {"Z1", "Z2", "A1"}
        assert o["passages"] == [1, 2]
        assert o["nights"] == ["2026-05-01", "2026-06-01", "2026-06-02"]

    def test_cascade_by_site(self):
        from activity_graph import cascade_options
        o = cascade_options(self._agg(), sel_sites={"212097"})
        assert set(o["points"]) == {"Z1", "Z2"}     # A1 exclu (autre site)
        assert o["passages"] == [1, 2]
        assert o["nights"] == ["2026-06-01", "2026-06-02"]  # 2026-05-01 exclu

    def test_cascade_by_site_and_point(self):
        from activity_graph import cascade_options
        o = cascade_options(self._agg(), sel_sites={"212097"}, sel_points={"Z1"})
        # passages/nuits limités à Z1 du site 212097
        assert o["passages"] == [1, 2]
        assert o["nights"] == ["2026-06-01", "2026-06-02"]

    def test_cascade_full_chain(self):
        from activity_graph import cascade_options
        o = cascade_options(self._agg(), sel_sites={"212097"},
                            sel_points={"Z1"}, sel_passages={1})
        # Z1 + passage 1 => uniquement la nuit du 2026-06-01
        assert o["nights"] == ["2026-06-01"]

    def test_placeholder_ordering(self):
        from activity_graph import cascade_options
        agg = {
            ("212097", "Z1", 1, "2026-06-01", "Pippip"): [1],
            ("?", "?", None, "2026-06-01", "noise"): [1],
        }
        o = cascade_options(agg)
        assert o["sites"] == ["212097", "?"]          # "?" repoussé en fin


class TestActivityAggregate:
    HEADERS = ["nom du fichier", "tadarida_taxon", "observateur_taxon",
               "validateur_taxon"]

    def _fname(self, hms="210000"):
        return f"Car212097-2026-Pass1-Z1-SMU03126_20260821_{hms}.wav"

    def test_empty_mnhn_vu_still_overrides_xlsx_night(self):
        from activity_graph import aggregate_loaded_tables
        headers = ["nom du fichier", "tadarida_taxon",
                   "tadarida_probabilite", "observateur_taxon"]
        fname = self._fname()
        loaded = [
            (Path("night_Vu.csv"), headers, [[fname, "Pippip", .95, ""]]),
            (Path("participation-a-observations.xlsx"), headers,
             [[fname, "Pippip", .95, "Pippip"]]),
        ]
        assert aggregate_loaded_tables(loaded, use_mnhn=True) == {}

    def test_observer_taxon_groups_under_observer_code(self):
        from activity_graph import aggregate_rows
        rows = [
            [self._fname(), "Nycnoc", "Nyclas", None],
            [self._fname("210500"), "Pippip", None, None],
        ]
        all_t = aggregate_rows(self.HEADERS, rows, bin_minutes=30)
        taxons = {k[-1] for k in all_t}
        assert "Nyclas" in taxons
        assert "Nycnoc" not in taxons  # observateur prime
        obs_only = aggregate_rows(
            self.HEADERS, rows, bin_minutes=30, use_observer_taxon=True)
        assert {k[-1] for k in obs_only} == {"Nyclas"}

    def test_chiros_only_drops_noise(self):
        from activity_graph import aggregate_rows
        rows = [
            [self._fname(), "Pippip", None, None],
            [self._fname("211000"), "noise", None, None],
        ]
        out = aggregate_rows(
            self.HEADERS, rows, bin_minutes=30, chiros_only=True)
        assert {k[-1] for k in out} == {"Pippip"}

    def test_human_validated_accepts_observateur(self):
        from activity_graph import aggregate_rows
        rows = [
            [self._fname(), "Nycnoc", "Nyclas", None],
            [self._fname("211000"), "Pippip", None, None],
        ]
        out = aggregate_rows(
            self.HEADERS, rows, bin_minutes=30, use_only_validated=True)
        assert {k[-1] for k in out} == {"Nyclas"}

    def test_mnhn_counts_match_synthesis(self):
        from activity_graph import aggregate_rows
        from synthesis import compute_mnhn_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                   "observateur_taxon"]

        def fname(i):
            total = 21 * 3600 + i
            h, rem = divmod(total, 3600)
            m, s = divmod(rem, 60)
            return (f"Car212097-2026-Pass1-Z1-SMU03126_20260821_"
                    f"{h:02d}{m:02d}{s:02d}.wav")

        rows = ([[fname(0), "Nyclei", 0.95, "Nyclei"]]
                + [[fname(1 + i), "Nyclei", 0.95, ""] for i in range(70)]
                + [[fname(71 + i), "Nyclei", 0.85, ""] for i in range(7)]
                + [[fname(78 + i), "Nyclei", 0.40, ""] for i in range(24)])
        syn = compute_mnhn_synthesis(headers, rows)
        out = aggregate_rows(headers, rows, bin_minutes=30, use_mnhn=True)
        assert sum(sum(b) for b in out.values()) == syn["total_contacts"]
        assert syn["total_contacts"] == 71

        rows[71][3] = "Nyclei"
        syn = compute_mnhn_synthesis(headers, rows)
        out = aggregate_rows(headers, rows, bin_minutes=30, use_mnhn=True)
        assert syn["total_contacts"] == 102
        assert sum(sum(b) for b in out.values()) == 102
        assert {k[-1] for k in out} == {"Nyclei"}

    def test_min_tadarida_keeps_human_ids(self):
        from activity_graph import aggregate_rows
        headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                   "observateur_taxon", "validateur_taxon"]
        rows = [
            [self._fname(), "Pippip", 0.9, "", ""],
            [self._fname("211000"), "Pippip", 0.2, "", ""],
            [self._fname("212000"), "Barbar", 0.1, "Barbar", ""],
            [self._fname("213000"), "Nyclei", "", "", "Nyclei"],
            [self._fname("214000"), "Pipnat", None, "", ""],
            [self._fname("215000"), "Myodau", "0,8", "", ""],
        ]
        out = aggregate_rows(
            headers, rows, bin_minutes=60, min_tadarida_prob=0.5)
        assert {k[-1] for k in out} == {"Pippip", "Barbar", "Nyclei", "Myodau"}
        out50 = aggregate_rows(
            headers, rows, bin_minutes=60, min_tadarida_prob=50)
        assert {k[-1] for k in out50} == {"Pippip", "Barbar", "Nyclei", "Myodau"}

    def test_min_tadarida_does_not_change_vu_reread(self):
        from activity_graph import aggregate_rows
        headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                   "observateur_taxon"]

        def fname(i):
            total = 21 * 3600 + i
            h, rem = divmod(total, 3600)
            m, s = divmod(rem, 60)
            return (f"Car212097-2026-Pass1-Z1-SMU03126_20260821_"
                    f"{h:02d}{m:02d}{s:02d}.wav")

        rows = ([[fname(0), "Nyclei", 0.95, "Nyclei"]]
                + [[fname(1 + i), "Nyclei", 0.95, ""] for i in range(70)]
                + [[fname(71 + i), "Nyclei", 0.85, ""] for i in range(7)]
                + [[fname(78 + i), "Nyclei", 0.40, ""] for i in range(24)])
        plain = aggregate_rows(headers, rows, bin_minutes=30, use_mnhn=True)
        filtered = aggregate_rows(
            headers, rows, bin_minutes=30, use_mnhn=True,
            min_tadarida_prob=0.99)
        assert sum(sum(b) for b in plain.values()) == 71
        assert sum(sum(b) for b in filtered.values()) == 71

    def test_vu_csv_does_not_hide_other_nights(self, tmp_path):
        """Un _Vu nuit 1 ne doit pas faire disparaître la nuit 2 de l'xlsx."""
        import csv
        import openpyxl
        from activity_graph import list_nights
        n1 = self._fname("210000")
        n2 = "Car212097-2026-Pass1-Z1-SMU03126_20260822_210000.wav"
        csv_path = tmp_path / "Nuit_1-observations_Vu.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(self.HEADERS)
            w.writerow([n1, "Pippip", "Pippip", None])
        xlsx = tmp_path / "participation-abc-observations.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(self.HEADERS)
        ws.append([n1, "Pippip", "", ""])
        ws.append([n2, "Barbar", "", ""])
        wb.save(xlsx)
        agg = _aggregate_files([xlsx, csv_path])
        nights = set(list_nights(agg))
        assert "2026-08-21" in nights
        assert "2026-08-22" in nights
        n1_taxons = {k[-1] for k in agg if k[-2] == "2026-08-21"}
        n2_taxons = {k[-1] for k in agg if k[-2] == "2026-08-22"}
        assert n1_taxons == {"Pippip"}
        assert n2_taxons == {"Barbar"}

    def test_synthesis_chiros_only(self):
        from synthesis import compute_night_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "observateur_taxon"]
        rows = [
            ["a.wav", "Pippip", None],
            ["b.wav", "noise", None],
        ]
        res = compute_night_synthesis(headers, rows, chiros_only=True)
        assert [s["taxon"] for s in res["species"]] == ["Pippip"]
        assert res["total_contacts"] == 1

    def test_discover_vu_at_session_root(self, tmp_path):
        """Un _Vu à la racine de session (pas dans chirosurf/) doit être vu."""
        import csv
        import openpyxl
        from activity_graph import (
            discover_activity_sources, aggregate_loaded_tables,
            load_observation_table, list_sites,
        )
        s1 = tmp_path / "20250916_site381079_Z1"
        s2 = tmp_path / "20250916_site381078_Z2"
        s1.mkdir()
        s2.mkdir()
        n1 = "Car381079-2026-Pass1-Z1-SMU03126_20260821_210000.wav"
        n2 = "Car381078-2026-Pass1-Z2-SMU03126_20260821_210000.wav"
        vu = s1 / "Nuit_1-observations_Vu.csv"
        with vu.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(self.HEADERS)
            w.writerow([n1, "Pippip", "Pippip", None])
        xlsx = s2 / "participation-xyz-observations.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(self.HEADERS)
        ws.append([n2, "Barbar", "Barbar", ""])
        wb.save(xlsx)
        found = discover_activity_sources(tmp_path)
        names = {p.name.lower() for p in found}
        assert "nuit_1-observations_vu.csv" in names
        assert "participation-xyz-observations.xlsx" in names
        loaded = []
        for p in found:
            pair = load_observation_table(p)
            assert pair is not None
            loaded.append((p, pair[0], pair[1]))
        agg = aggregate_loaded_tables(loaded)
        assert set(list_sites(agg)) == {"381079", "381078"}

    def test_discover_vu_in_data_k_without_walking_wavs(self, tmp_path):
        """Un _Vu dans Data_k/ est trouvé ; les WAV n'empêchent pas le scan."""
        import csv
        from activity_graph import discover_activity_sources
        dk = tmp_path / "sess" / "Data_k"
        dk.mkdir(parents=True)
        for i in range(20):
            (dk / f"dummy_{i}.wav").write_bytes(b"RIFF")
        vu = dk / "Nuit_1-observations_Vu.csv"
        with vu.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(self.HEADERS)
            w.writerow([self._fname(), "Pippip", "Pippip", None])
        found = discover_activity_sources(tmp_path)
        assert any(p.name.lower().endswith("_vu.csv") for p in found)

    def test_table_cache_rereads_only_when_mtime_changes(self, tmp_path):
        import csv
        from activity_graph import ObservationTableCache, load_observation_table
        p = tmp_path / "Nuit_1-foo_Vu.csv"
        with p.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(self.HEADERS)
            w.writerow([self._fname(), "Pippip", "Pippip", None])
        cache = ObservationTableCache()
        first = cache.load(p)
        assert first is not None
        key = str(p)
        snap = cache._data[key]
        second = cache.load(p)
        assert cache._data[key] is snap
        assert second[0] == first[0]
        with p.open("a", encoding="utf-8", newline="") as f:
            csv.writer(f, delimiter=";").writerow(
                [self._fname("211000"), "Barbar", "Barbar", None])
        third = cache.load(p)
        assert cache._data[key] is not snap
        assert len(third[1]) == 2
        disk = load_observation_table(p)
        assert len(disk[1]) == 2


# =========================================================================
# te10 : robustesse backend Python (statuts, erreurs, pas d'avortement)
# =========================================================================

class TestTe10Robustness:
    def _wav(self, path, frames=100, sr=384000):
        import wave
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"\x01\x02" * frames)

    def test_write_segment_states(self, tmp_path):
        from te10 import write_segment, plan_file
        src = tmp_path / "s_20250101_000000.wav"
        self._wav(src)
        out = tmp_path / "out"
        plans = plan_file(src, out, 10, 5.0)
        assert plans
        st, _ = write_segment(plans[0])
        assert st == "written"
        assert plans[0].dst.is_file()
        st2, _ = write_segment(plans[0])   # existe déjà
        assert st2 == "skipped"

    def test_write_segment_error_never_raises(self, tmp_path):
        """Une source illisible renvoie 'error' — jamais d'exception (sinon tout
        le lot avorterait)."""
        from te10 import write_segment, SegmentPlan
        bad = tmp_path / "bad.wav"
        bad.write_text("pas un wav")
        plan = SegmentPlan(src=bad, dst=tmp_path / "out" / "x_000.wav",
                           start_frame=0, n_frames=10, sr_te=38400)
        st, msg = write_segment(plan)      # ne doit pas lever
        assert st == "error"
        assert not plan.dst.exists()

    def test_process_folder_counts_errors_not_skipped(self, tmp_path):
        """Backend Python : un WAV corrompu est compté en 'errors' (pas 'skipped')
        et n'avorte PAS la session ; le WAV valide est bien produit."""
        from te10 import process_folder
        src = tmp_path / "src"
        src.mkdir()
        self._wav(src / "a_20250101_000000.wav")           # valide
        (src / "b_20250101_000100.wav").write_text("corrompu")  # illisible
        stats = process_folder(src, tmp_path / "out", jobs=1, force_python=True)
        assert stats["written"] >= 1        # le valide est traité malgré l'autre
        assert stats["errors"] >= 1         # le corrompu compté en erreur
        assert stats["engine"] == "python"

    def test_plan_file_splits_15s_wav_not_truncated(self, tmp_path):
        """Un WAV de 15 s raw doit donner 3 segments de 5 s (tout le son, pas
        seulement les 5 premières secondes). Noms distincts (timestamp +5 s)."""
        from te10 import plan_file
        sr = 8000
        src = tmp_path / "s_20250101_120000.wav"
        self._wav(src, frames=15 * sr, sr=sr)
        plans = plan_file(src, tmp_path / "out", 10, 5.0)
        assert len(plans) == 3
        assert [p.n_frames for p in plans] == [5 * sr, 5 * sr, 5 * sr]
        names = [p.dst.name for p in plans]
        assert len(set(names)) == 3
        assert "120000" in names[0]
        assert "120005" in names[1]
        assert "120010" in names[2]
        assert all(n.endswith("_000.wav") for n in names)

    def test_process_folder_writes_all_segments(self, tmp_path):
        from te10 import process_folder
        sr = 8000
        src = tmp_path / "src"
        src.mkdir()
        self._wav(src / "s_20250101_120000.wav", frames=15 * sr, sr=sr)
        out = tmp_path / "out"
        stats = process_folder(src, out, jobs=1, force_python=True)
        assert stats["n_planned_segments"] == 3
        assert stats["written"] == 3
        assert stats["errors"] == 0
        assert len(list(out.glob("*.wav"))) == 3


# =========================================================================
# pipeline : fenetre temporelle de participation (bug date_fin a minuit)
# =========================================================================

class TestParticipationWindow:
    def test_midnight_becomes_night(self):
        from pipeline import _participation_window
        d0, d1 = _participation_window(datetime(2026, 6, 23))   # minuit
        assert d0 == datetime(2026, 6, 23, 20, 0)     # décalé à 20:00
        assert d1 == datetime(2026, 6, 24, 6, 0)      # fin le lendemain 06:00
        assert d1 > d0

    def test_evening_start_ends_next_morning(self):
        from pipeline import _participation_window
        dd = datetime(2026, 6, 23, 21, 30)
        d0, d1 = _participation_window(dd)
        assert d0 == dd
        assert d1 == datetime(2026, 6, 24, 6, 0)

    def test_explicit_date_fin_untouched(self):
        from pipeline import _participation_window
        dd = datetime(2026, 6, 23)
        df = datetime(2026, 6, 24, 5, 0)
        assert _participation_window(dd, df) == (dd, df)

    def test_early_morning_same_day_end(self):
        from pipeline import _participation_window
        dd = datetime(2026, 6, 23, 2, 0)
        d0, d1 = _participation_window(dd)
        assert d0 == dd
        assert d1 == datetime(2026, 6, 23, 6, 0)      # 06:00 le jour même > 02:00
        assert d1 > d0

    def test_end_hour_has_no_seconds_of_the_first_wav(self):
        """Premier WAV à 00:41:10 : fin à 06:00:00, pas 06:00:10."""
        from pipeline import _participation_window
        d0, d1 = _participation_window(datetime(2026, 6, 25, 0, 41, 10, 5))
        assert d0 == datetime(2026, 6, 25, 0, 41, 10, 5)
        assert d1 == datetime(2026, 6, 25, 6, 0)

    def test_none_date_debut(self):
        from pipeline import _participation_window
        assert _participation_window(None) == (None, None)


# =========================================================================
# cleanup : appariement WAV<->xlsx insensible a la casse (regression)
# =========================================================================

class TestCleanupCaseInsensitive:
    def _wav(self, path, frames=50):
        import wave
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(38400)
            w.writeframes(b"\x01\x02" * frames)

    def test_norm_stem_lowercases(self):
        from cleanup import _norm_stem
        assert _norm_stem("2MU08078_X.wav") == _norm_stem("2mu08078_x")

    def test_case_divergent_wav_kept(self, tmp_path):
        """Un WAV dont la casse diffère entre le xlsx et le disque, mais porteur
        d'un contact 'kept', NE DOIT PAS être supprimé (avant : il tombait dans
        silent_files → supprimé avec silent_policy='delete'). 3 WAV pour que le
        divergent soit minoritaire (le garde-fou mass-delete ne le protège pas)."""
        from cleanup import cleanup_session
        session = tmp_path / "sess"
        dk = session / "Data_k"
        dk.mkdir(parents=True)
        self._wav(dk / "a_20250101_210000_000.wav")
        self._wav(dk / "b_20250101_210100_000.wav")
        self._wav(dk / "2MU_20250101_210200_000.wav")     # disque : MAJUSCULES
        csv_path = session / "participation-test-observations.csv"
        csv_path.write_text(
            "nom du fichier,tadarida_taxon,tadarida_probabilite\n"
            "a_20250101_210000_000.wav,Pippip,0.9\n"
            "b_20250101_210100_000.wav,Pippip,0.9\n"
            "2mu_20250101_210200_000.wav,Pippip,0.9\n",   # xlsx : minuscules
            encoding="utf-8",
        )
        res = cleanup_session(
            session,
            thresholds={"chiros": 0.5, "orthos": 0.5,
                        "micromam": 0.5, "oiseaux": 0.5},
            disabled=set(), silent_policy="delete", dry_run=False,
        )
        assert not res.get("errors"), res.get("errors")
        # Les 3 WAV portent un contact kept → aucun ne doit être supprimé.
        assert (dk / "2MU_20250101_210200_000.wav").exists()
        assert (dk / "a_20250101_210000_000.wav").exists()
        assert (dk / "b_20250101_210100_000.wav").exists()


# =========================================================================
# securite : stockage token (fallback) + base_url https
# =========================================================================

class TestCredentialsFallback:
    TOKEN = "ABCD1234ABCD1234ABCD1234ABCD1234"

    def test_fallback_roundtrip_and_not_plaintext(self, tmp_path, monkeypatch):
        import os as _os

        import credentials as cr
        monkeypatch.setattr(cr, "_try_keyring", lambda: None)   # force le fichier
        monkeypatch.setattr(cr, "_fallback_dir", lambda: tmp_path)

        assert cr.save_token(self.TOKEN) == "file"
        assert cr.load_token() == self.TOKEN

        content = (tmp_path / "credentials.json").read_text(encoding="utf-8")
        if _os.name == "nt":
            # Sous Windows, DPAPI doit avoir chiffré : pas de token en clair.
            assert self.TOKEN not in content
            assert "token_dpapi" in content

        assert cr.delete_token() is True
        assert cr.load_token() is None

    def test_legacy_plaintext_still_readable(self, tmp_path, monkeypatch):
        """Compat : un ancien credentials.json en clair reste lisible."""
        import json

        import credentials as cr
        monkeypatch.setattr(cr, "_try_keyring", lambda: None)
        monkeypatch.setattr(cr, "_fallback_dir", lambda: tmp_path)
        (tmp_path / "credentials.json").write_text(
            json.dumps({"token": self.TOKEN}), encoding="utf-8")
        assert cr.load_token() == self.TOKEN


class TestApiBaseUrlSecurity:
    TOKEN = "A" * 32

    def test_rejects_http_non_localhost(self):
        from vigiechiro_api import VigieChiroClient
        with pytest.raises(ValueError):
            VigieChiroClient(self.TOKEN,
                             base_url="http://vigiechiro.example.com/api/v1")

    def test_allows_http_localhost(self):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient(self.TOKEN, base_url="http://localhost:8080/api/v1")
        assert c.base_url.startswith("http://localhost")

    def test_allows_https(self):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient(self.TOKEN,
                             base_url="https://vigiechiro.example.com/api/v1")
        assert c.base_url.startswith("https://")


# =========================================================================
# rename : mode compatible antivirus (_av_safe_pace via variable d'env)
# =========================================================================

class TestAvSafePace:
    def test_env_activation(self, monkeypatch):
        import rename
        # Valeurs explicites via env : prioritaires (independant du marqueur).
        monkeypatch.setenv("CHIROTOOL_AV_SAFE", "1")
        assert rename._av_safe_pace() == (40, 0.25)
        monkeypatch.setenv("CHIROTOOL_AV_SAFE", "25:400")
        assert rename._av_safe_pace() == (25, 0.4)
        monkeypatch.setenv("CHIROTOOL_AV_SAFE", "0")   # desactivation explicite
        assert rename._av_safe_pace() is None


# =========================================================================
# coherence : User-Agent Nominatim derive de version.py
# =========================================================================

class TestNominatimUserAgent:
    def test_ua_reflects_version(self):
        import gui_map
        from version import __version__
        assert gui_map.NOMINATIM_UA.startswith("ChiroTool/")
        assert __version__ in gui_map.NOMINATIM_UA


class TestMapTiles:
    """OSM refuse le User-Agent de tkintermapview (tuile « Access blocked »)."""

    def test_osm_url_is_canonical(self):
        import gui_map
        url, zoom = gui_map.TILE_SERVERS["OSM (OpenStreetMap)"]
        assert url == "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        assert zoom == 19

    def test_widget_uses_chirotool_tile_client(self):
        import tkintermapview
        import gui_map
        assert tkintermapview.TkinterMapView.request_image is gui_map._request_map_tile
        assert gui_map._request_map_tile._chirotool_tiles is True

    def test_fetch_sends_app_user_agent(self, monkeypatch):
        import gui_map
        seen = {}

        class Resp:
            status_code = 200
            headers: dict = {}
            content = b"\x89PNG-ok"

            def close(self):
                seen["closed"] = True

        class Sess:
            # Lot 5 : session HTTP réutilisée par fil (plus requests.get).
            def get(self, url, headers=None, timeout=None):
                seen["url"] = url
                seen["headers"] = headers
                seen["timeout"] = timeout
                return Resp()

        monkeypatch.setattr(gui_map, "_tile_session", lambda: Sess())
        data = gui_map.fetch_map_tile("https://tile.openstreetmap.org/6/32/22.png")
        assert data == b"\x89PNG-ok"
        assert seen["headers"]["User-Agent"] == gui_map.NOMINATIM_UA
        assert "TkinterMapView" not in seen["headers"]["User-Agent"]
        assert seen["closed"] is True

    def test_fetch_rejects_access_blocked_tile(self, monkeypatch):
        import requests
        import gui_map

        class Resp:
            status_code = 200
            headers = {"x-blocked": "Access denied"}
            content = b"blocked-png"

            def close(self):
                pass

        class Sess:
            def get(self, *a, **k):
                return Resp()

        monkeypatch.setattr(gui_map, "_tile_session", lambda: Sess())
        with pytest.raises(requests.HTTPError):
            gui_map.fetch_map_tile("https://tile.openstreetmap.org/6/32/22.png")

    def test_request_image_drops_blocked_tile(self, monkeypatch):
        import gui_map

        class Resp:
            status_code = 200
            headers = {"x-blocked": "Access denied"}
            content = b"blocked-png"

            def close(self):
                pass

        class Sess:
            def get(self, *a, **k):
                return Resp()

        monkeypatch.setattr(gui_map, "_tile_session", lambda: Sess())

        class Dummy:
            tile_server = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
            overlay_tile_server = None
            running = True
            tile_image_cache: dict = {}
            empty_tile_image = "empty"
            tile_size = 256
            use_database_only = False

        dummy = Dummy()
        out = gui_map._request_map_tile(dummy, 6, 32, 22, None)
        assert out == "empty"
        assert dummy.tile_image_cache["63222"] == "empty"


# =========================================================================
# carte : points sur carres d'autres observateurs (sites externes)
# =========================================================================

class TestMapExternalSites:
    def test_points_from_raw_latlon_order(self):
        import gui_map
        raw = {"localites": [
            {"nom": "Z1", "geometries": {"geometries": [
                {"type": "Point", "coordinates": [45.5, 4.2]}]}},   # [lat, lon]
            {"nom": "Z2", "geometries": {"geometries": [
                {"type": "LineString", "coordinates": [[1, 2], [3, 4]]}]}},
        ]}
        pts = gui_map._points_from_raw(raw)
        assert pts == [{"nom": "Z1", "lat": 45.5, "lon": 4.2}]

    def test_external_site_ids_persist(self, tmp_path, monkeypatch):
        import gui_map
        monkeypatch.setattr(gui_map, "_external_sites_path",
                            lambda: tmp_path / "external_sites.json")
        assert gui_map._load_external_site_ids() == []
        gui_map._remember_external_site_id("abc123")
        gui_map._remember_external_site_id("abc123")   # idempotent
        gui_map._remember_external_site_id("def456")
        assert gui_map._load_external_site_ids() == ["abc123", "def456"]

    def test_foreign_square_ids_remembered_then_participations(self):
        import gui_map
        assert gui_map.site_ids_from_participations([
            {"site": {"_id": "aaa"}},
            {"site": "bbb"},
            {"site": "aaa"},
            {"site": ""},
            {"point": "Z1"},
            "nope",
        ]) == ["aaa", "bbb"]
        assert gui_map.foreign_square_ids(
            ["own"],
            ["own", "part", "mem"],
            ["mem", "remembered"],
        ) == ["mem", "remembered", "part"]
        assert gui_map.foreign_square_ids(None, None, None) == []


# =========================================================================
# carte / wizard : point actif (continuité create|reuse → meta)
# =========================================================================

class TestActivePoint:
    def test_save_load_roundtrip(self, tmp_path, monkeypatch):
        import gui_map
        monkeypatch.setattr(gui_map, "_active_point_path",
                            lambda: tmp_path / "active_point.json")
        assert gui_map.load_active_point() is None
        saved = gui_map.save_active_point(
            site_id="sid1", numero="381009", point="z1",
            lat=45.1, lon=5.2, is_mine=False, source="reuse",
        )
        assert saved["point"] == "Z1"
        assert saved["numero"] == "381009"
        assert saved["is_mine"] is False
        assert saved["source"] == "reuse"
        assert saved["selected_at"]
        loaded = gui_map.load_active_point()
        assert loaded is not None
        assert loaded["site_id"] == "sid1"
        assert loaded["point"] == "Z1"
        assert loaded["numero"] == "381009"
        assert loaded["is_mine"] is False

    def test_freshness_window(self, tmp_path, monkeypatch):
        import gui_map
        from datetime import datetime, timedelta
        monkeypatch.setattr(gui_map, "_active_point_path",
                            lambda: tmp_path / "active_point.json")
        now = datetime(2026, 8, 3, 12, 0, 0)
        gui_map.save_active_point(
            site_id="x", numero="123456", point="A1",
            is_mine=True, source="create",
        )
        ap = gui_map.load_active_point()
        # Forcer selected_at pour le test
        ap["selected_at"] = (now - timedelta(days=3)).isoformat(timespec="seconds")
        assert gui_map.active_point_is_fresh(ap, now=now) is True
        ap["selected_at"] = (now - timedelta(days=8)).isoformat(timespec="seconds")
        assert gui_map.active_point_is_fresh(ap, now=now) is False
        assert gui_map.active_point_is_fresh(None) is False

    def test_should_prefill_priority(self):
        """N'écrase pas un guess complet ; comble si site ou point manquant."""
        import gui_map
        from datetime import datetime, timedelta
        now = datetime(2026, 8, 3, 12, 0, 0)
        ap = {
            "numero": "381009", "point": "Z1", "is_mine": False,
            "selected_at": now.isoformat(timespec="seconds"),
        }
        # Session déjà complète → non
        assert gui_map.should_prefill_from_active(
            "111111", "A2", ap, now=now) is False
        # Site seul → non : le point d'un autre carré ne s'y mélange pas
        assert gui_map.should_prefill_from_active(
            "111111", None, ap, now=now) is False
        # Point seul → non
        assert gui_map.should_prefill_from_active(
            None, "Z4", ap, now=now) is False
        # Rien → oui
        assert gui_map.should_prefill_from_active(
            None, None, ap, now=now) is True
        # Actif trop vieux → non même sans meta
        old = dict(ap)
        old["selected_at"] = (now - timedelta(days=10)).isoformat(
            timespec="seconds")
        assert gui_map.should_prefill_from_active(
            None, None, old, now=now) is False

    def test_merge_recent_active_first_and_dedupe(self):
        import gui_map
        from datetime import datetime
        now = datetime(2026, 8, 3, 12, 0, 0)
        ap = {
            "site_id": "ext1", "numero": "381009", "point": "Z1",
            "is_mine": False, "source": "reuse",
            "selected_at": now.isoformat(timespec="seconds"),
            "lat": 45.0, "lon": 5.0,
        }
        mine = [
            {"numero": "212097", "point": "A1", "is_mine": True,
             "updated": "2026-07-01"},
            # Doublon du point actif (même numero/point) — l'actif gagne
            {"numero": "381009", "point": "Z1", "is_mine": True,
             "updated": "2026-07-02"},
        ]
        external = [
            {"numero": "381009", "point": "Z2", "is_mine": False,
             "updated": "2026-06-01"},
        ]
        merged = gui_map.merge_recent_points(mine, external, ap, now=now)
        assert merged[0].get("is_active") is True
        assert merged[0]["numero"] == "381009"
        assert merged[0]["point"] == "Z1"
        # Pas de second 381009/Z1
        keys = [(p["numero"], p["point"]) for p in merged]
        assert keys.count(("381009", "Z1")) == 1
        assert ("212097", "A1") in keys
        assert ("381009", "Z2") in keys
        # Entrées externes marquées
        z2 = next(p for p in merged if p["point"] == "Z2")
        assert z2["is_mine"] is False

    def test_reuse_also_remembers_external(self, tmp_path, monkeypatch):
        """Simule le fix P0 : reuse d'un site non-mien → external_sites + active."""
        import gui_map
        monkeypatch.setattr(gui_map, "_external_sites_path",
                            lambda: tmp_path / "external_sites.json")
        monkeypatch.setattr(gui_map, "_active_point_path",
                            lambda: tmp_path / "active_point.json")
        # Comme _on_add_point_confirmed pour un reuse externe
        site_id = "foreign_site_id"
        is_mine = False
        if site_id and not is_mine:
            gui_map._remember_external_site_id(site_id)
        gui_map.save_active_point(
            site_id=site_id, numero="381009", point="Z1",
            lat=45.0, lon=5.0, is_mine=False, source="reuse",
        )
        assert "foreign_site_id" in gui_map._load_external_site_ids()
        ap = gui_map.load_active_point()
        assert ap["source"] == "reuse"
        assert ap["is_mine"] is False
        assert gui_map.should_prefill_from_active(None, None, ap) is True

    def test_clear_and_match_active_point(self, tmp_path, monkeypatch):
        import gui_map
        monkeypatch.setattr(gui_map, "_active_point_path",
                            lambda: tmp_path / "active_point.json")
        assert gui_map.clear_active_point() is False
        gui_map.save_active_point(site_id="s", numero="21097", point="z4",
                                  lat=45.0, lon=5.0)
        ap = gui_map.load_active_point()
        assert gui_map.active_point_matches(ap, "021097", "Z4") is True
        assert gui_map.active_point_matches(ap, "021097", "Z5") is False
        assert gui_map.active_point_matches(ap, "381009", "Z4") is False
        assert gui_map.active_point_matches(None, "021097", "Z4") is False
        assert gui_map.clear_active_point() is True
        assert gui_map.load_active_point() is None

    def test_validated_night_elsewhere_forgets_active_point(
            self, tmp_path, monkeypatch):
        """Une nuit saisie sur un autre point : le ★ ne revient plus."""
        import gui_map
        from types import SimpleNamespace
        from gui_wizard import SessionMetaWizard
        monkeypatch.setattr(gui_map, "_active_point_path",
                            lambda: tmp_path / "active_point.json")
        gui_map.save_active_point(site_id="s", numero="381009", point="Z4",
                                  lat=45.0, lon=5.0)
        same = SimpleNamespace(n_site_tadarida="381009", n_point_fixe="Z4")
        SessionMetaWizard._forget_active_point_if_other(same)
        assert gui_map.load_active_point() is not None
        other = SimpleNamespace(n_site_tadarida="381009", n_point_fixe="Z5")
        SessionMetaWizard._forget_active_point_if_other(other)
        assert gui_map.load_active_point() is None


# =========================================================================
# version : selection de la release (liste + /latest, anti-cache-obsolete)
# =========================================================================

class TestBestRelease:
    def test_latest_beats_stale_list(self):
        """Cas reel : la LISTE est servie en cache obsolete (max = 0.3.1) mais
        /releases/latest est a jour (0.4.0). Le combine doit renvoyer 0.4.0."""
        from version import _best_release
        candidates = [
            {"tag_name": "v0.3.1", "prerelease": False, "html_url": "u/031"},
            {"tag_name": "V0.3.0", "prerelease": False, "html_url": "u/030"},
            {"tag_name": "v0.4.0", "prerelease": False, "html_url": "u/040"},  # /latest
        ]
        best = _best_release(candidates)
        assert best["tag"] == "v0.4.0"
        assert best["prerelease"] is False

    def test_ignores_drafts(self):
        from version import _best_release
        candidates = [
            {"tag_name": "v0.4.0", "draft": True, "html_url": "u/040"},   # brouillon
            {"tag_name": "v0.3.1", "prerelease": False, "html_url": "u/031"},
        ]
        assert _best_release(candidates)["tag"] == "v0.3.1"

    def test_empty(self):
        from version import _best_release
        assert _best_release([]) is None

    def test_parse_version_0_8_vs_0_7(self):
        from version import parse_version, is_newer
        assert is_newer("v0.8.0", "0.7.2")
        assert not is_newer("0.7.2", "0.8.0")
        assert not is_newer("0.8.0", "0.8.0")
        assert is_newer("0.8.0", "0.8.0-rc.1")
        assert parse_version("v0.8.0") > parse_version("0.7.2")


# =========================================================================
# AudioMoth : format date_time sans serie (issue #1)
# =========================================================================

class TestAudioMoth:
    """Format AudioMoth (issue #1). Validé sur de vrais fichiers CEREMA/TWAV_splitter :
    l'EXPANDÉ `date_time_ms.WAV` est traité ; le BRUT `date_time T.WAV` (déclenché,
    concaténé) est refusé (il doit d'abord être expandé)."""

    def _meta(self):
        from naming import SessionMeta
        return SessionMeta(
            date_debut=datetime(2022, 7, 21), n_site_tadarida="430658",
            n_point_fixe="Z1", n_passage=1, n_enregistreur=5,
            n_serie="24F319", nom_contrat="T")

    # --- format EXPANDÉ (date_time_ms) : traité ---
    def test_expanded_timestamp(self):
        from naming import extract_timestamp_from_name
        ts = extract_timestamp_from_name("20220721_033014_451.WAV")   # avec ms
        assert ts is not None and ts[0] == datetime(2022, 7, 21, 3, 30, 14)
        ts2 = extract_timestamp_from_name("20260615_212501.WAV")      # sans ms
        assert ts2 is not None and ts2[0] == datetime(2026, 6, 15, 21, 25, 1)

    def test_expanded_classified_raw_no_serial(self):
        from chiro_core import classify_wav_name
        from naming import extract_serial_from_name
        assert classify_wav_name("20220721_033014_451.WAV") == "raw"
        assert extract_serial_from_name("20220721_033014_451.WAV") is None

    def test_expanded_canonical_preserves_ms(self):
        from naming import compute_new_wav_name
        new = compute_new_wav_name(self._meta(), "20220721_033014_451.WAV")
        assert new == "Car430658-2022-Pass1-Z1-24F319_20220721_033014_451.wav"

    # --- format BRUT T.WAV : détecté et refusé ---
    def test_raw_twav_detected_not_processed(self):
        from chiro_core import classify_wav_name, is_audiomoth_twav
        from naming import extract_timestamp_from_name
        n = "20260615_212501T.WAV"
        assert is_audiomoth_twav(n) is True
        assert classify_wav_name(n) == "audiomoth_twav"
        assert extract_timestamp_from_name(n) is None   # PAS traité tel quel

    def test_rename_refuses_raw_twav(self, tmp_path):
        from rename import rename_session
        d = tmp_path / "sess" / "Data"
        d.mkdir(parents=True)
        (d / "20260615_212501T.WAV").write_bytes(b"RIFFxxxxWAVE")   # dummy
        res = rename_session(tmp_path / "sess", self._meta(),
                             dry_run=False, rename_folder=False)
        assert res.get("audiomoth_twav_raw") == 1
        assert res.get("errors")                       # refus explicite
        assert (d / "20260615_212501T.WAV").exists()   # non renommé

    def test_wildlife_still_works(self):
        """Non-régression : le format Wildlife (série en tête) reste géré."""
        from naming import compute_new_wav_name, extract_serial_from_name
        assert extract_serial_from_name("2MU08078_20260623_211115.wav") == "2MU08078"
        new = compute_new_wav_name(self._meta(), "2MU08078_20260623_211115.wav")
        assert "_20260623_211115" in new and new.startswith("Car430658-2022-Pass1-Z1-")


# =========================================================================
# Titley Swift / Ranger (issue #4, diagnostic Mickaël 2026-08-27)
# =========================================================================

class TestTitleyNaming:
    def _meta(self):
        from naming import SessionMeta
        return SessionMeta(
            date_debut=datetime(2026, 8, 21), n_site_tadarida="630230",
            n_point_fixe="Z1", n_passage=1, n_enregistreur=5,
            n_serie="SWIFT01", nom_contrat="T")

    def _wav(self, path: Path, frames: int = 100, sr: int = 8000):
        import wave
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"\x01\x02" * frames)

    def test_timestamp_space_and_underscore(self):
        from naming import extract_timestamp_from_name
        ts = extract_timestamp_from_name("2026-08-21 20-45-29.wav")
        assert ts is not None and ts[0] == datetime(2026, 8, 21, 20, 45, 29)
        ts2 = extract_timestamp_from_name("2026-08-21_20-45-29.wav")
        assert ts2 is not None and ts2[0] == datetime(2026, 8, 21, 20, 45, 29)

    def test_timestamp_with_device_prefix(self):
        from naming import extract_serial_from_name, extract_timestamp_from_name
        n = "669178 2026-08-21 20-45-29.wav"
        ts = extract_timestamp_from_name(n)
        assert ts is not None and ts[0] == datetime(2026, 8, 21, 20, 45, 29)
        assert extract_serial_from_name(n) is None  # pas une série Wildlife

    def test_classified_raw(self):
        from chiro_core import classify_wav_name
        assert classify_wav_name("2026-08-21 20-45-29.wav") == "raw"
        assert classify_wav_name("669178_2026-08-21_20-45-29.wav") == "raw"

    def test_compute_new_wav_name(self):
        from naming import compute_new_wav_name
        new = compute_new_wav_name(self._meta(), "2026-08-21 20-45-29.wav")
        assert new is not None
        assert new.startswith("Car630230-2026-Pass1-Z1-SWIFT01_")
        assert "_20260821_204529" in new

    def test_rename_titley_executes(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "swift"
        sess.mkdir()
        self._wav(sess / "2026-08-21 20-45-29.wav")
        res = rename_session(sess, self._meta(), dry_run=False, rename_folder=False)
        assert not res.get("errors"), res.get("errors")
        assert res.get("unreadable") == []
        assert res["executed"] == 1
        leftover = [p.name for p in sess.iterdir() if p.suffix.lower() == ".wav"]
        assert leftover == ["Car630230-2026-Pass1-Z1-SWIFT01_20260821_204529.wav"]

    def test_rename_stops_if_no_name_readable(self, tmp_path):
        from manifest import Manifest
        from rename import rename_session
        sess = tmp_path / "bad"
        sess.mkdir()
        self._wav(sess / "garbage.wav")
        res = rename_session(sess, self._meta(), dry_run=False, rename_folder=False)
        assert res.get("errors")
        assert "Aucun nom de fichier lisible" in res["errors"][0]
        m = Manifest.load(sess)
        assert m is None or not m.is_done("rename")

    @pytest.mark.parametrize("stem", [
        "Car220505-2026-Pass2-Z2-669153_20260830_202905",
        "2026-08-30 20-29-05",
    ])
    def test_rust_process_15s_distinct_names(self, tmp_path, stem):
        import te10
        if not te10.RUST_ENGINE:
            pytest.skip("Extension Rust non disponible")
        src = tmp_path / "raw"
        src.mkdir()
        wav = src / f"{stem}.wav"
        self._wav(wav, frames=15 * 320000, sr=320000)
        dst = tmp_path / "out"
        expected = {p.dst.name for p in te10.plan_file(wav, dst, 10, 5.0)}
        assert len(expected) == 3
        for run in range(2):
            stats = te10.process_folder(src, dst, factor=10, segment_s=5.0,
                                        jobs=1, overwrite=False)
            assert stats["engine"] == "rust"  # Un fallback Python ne valide pas Rust.
            assert stats["n_planned_segments"] == 3
            assert stats["written"] == (3 if run == 0 else 0)
            assert stats["skipped"] == (0 if run == 0 else 3)
            assert stats["errors"] == 0
            assert {p.name for p in dst.glob("*.wav")} == expected

    @pytest.mark.parametrize("duration", [5, 12, 15])
    def test_verify_te10_first_segment_is_enough(self, tmp_path, duration):
        from te10 import plan_file, write_segment
        from verify import verify_te10
        raw = tmp_path / "Data"
        raw.mkdir()
        dst = tmp_path / "Data_k"
        dst.mkdir()
        wav = raw / "Car220505-2026-Pass2-Z2-669153_20260830_202905.wav"
        self._wav(wav, frames=duration * 8000, sr=8000)
        plans = plan_file(wav, dst, 10, 5.0)
        write_segment(plans[0])
        result = verify_te10(tmp_path)
        assert result.ok
        assert result.stats["sources_sans_segment"] == 0

    @pytest.mark.parametrize("raw_subdir", ["", "Data", "wavs"])
    def test_session_te10_mirror_coverage(self, tmp_path, raw_subdir):
        from chiro_core import analyze_session
        from te10 import plan_file, write_segment
        raw = tmp_path / raw_subdir
        raw.mkdir(exist_ok=True)
        dst = tmp_path / "Data_k"
        dst.mkdir()
        wav = raw / "Car220505-2026-Pass2-Z2-669153_20260830_202905.wav"
        self._wav(wav, frames=12 * 8000, sr=8000)
        plans = plan_file(wav, dst, 10, 5.0)
        assert len(plans) == 3
        write_segment(plans[0])
        state = analyze_session(tmp_path)
        assert state.has_data_k_mirror
        assert state.flag_te10_done is True

    def test_te10_coverage_not_required_after_cleanup(self, tmp_path):
        """Après nettoyage, Data_k plus petit que les bruts n'invalide pas TE×10."""
        from chiro_core import analyze_session
        from te10 import plan_file, write_segment
        raw = tmp_path / "Data"
        raw.mkdir()
        dst = tmp_path / "Data_k"
        dst.mkdir()
        wav = raw / "Car220505-2026-Pass2-Z2-669153_20260830_202905.wav"
        self._wav(wav, frames=12 * 8000, sr=8000)
        plans = plan_file(wav, dst, 10, 5.0)
        write_segment(plans[0])  # 1/3 : incomplet, mais déjà nettoyé
        (tmp_path / "_stats_before_cleanup.json").write_text("{}", encoding="utf-8")
        (tmp_path / "participation-abc-observations.xlsx").write_bytes(b"PK")
        s = analyze_session(tmp_path)
        assert s.flag_cleaned
        assert s.flag_analyzed
        assert s.has_data_k_mirror
        assert s.flag_te10_done is True

    def test_session_te10_checks_at_most_three_sources(self, tmp_path, monkeypatch):
        from te10 import plan_file
        import chiro_core
        raw, dst = tmp_path / "wavs", tmp_path / "Data_k"
        raw.mkdir()
        dst.mkdir()
        for i in range(10):
            src = raw / f"raw{i}.wav"
            self._wav(src, frames=(12 if i == 9 else 5) * 8000)
            self._wav(dst / f"segment{i}.wav")
        calls = []
        real = plan_file
        def wrapped(src, out, factor, segment_s):
            calls.append(Path(src).name)
            return real(src, out, factor, segment_s)
        monkeypatch.setattr("te10.plan_file", wrapped)
        state = chiro_core.analyze_session(tmp_path, sample_wav_for_sr=0)
        assert state.has_data_k_mirror
        assert state.flag_te10_done is True
        assert calls == []

    def test_plan_file_titley_15s_distinct_names(self, tmp_path):
        """Défense TE×10 : même sans rename, les 3 tranches ont des noms distincts."""
        from te10 import plan_file
        sr = 8000
        src = tmp_path / "2026-08-21 20-45-29.wav"
        self._wav(src, frames=15 * sr, sr=sr)
        plans = plan_file(src, tmp_path / "out", 10, 5.0)
        assert len(plans) == 3
        names = [p.dst.name for p in plans]
        assert len(set(names)) == 3
        assert "20-45-29" in names[0]
        assert "20-45-34" in names[1]
        assert "20-45-39" in names[2]


# =========================================================================
# Dates Summary vs WAV (Jeanne)
# =========================================================================

class TestWavDatesOverSummary:
    def test_same_night_keeps_summary(self):
        from chiro_core import SummaryInfo, should_prefer_wav_dates
        s = SummaryInfo(
            path=Path("x"),
            start_dt=datetime(2026, 8, 21, 20, 0),
            end_dt=datetime(2026, 8, 22, 6, 0),
        )
        wav = datetime(2026, 8, 21, 20, 45)
        assert should_prefer_wav_dates(s, wav) is False

    def test_other_calendar_day_prefers_wav(self):
        from chiro_core import SummaryInfo, should_prefer_wav_dates
        s = SummaryInfo(
            path=Path("x"),
            start_dt=datetime(2026, 8, 18, 19, 0),
            end_dt=datetime(2026, 8, 22, 6, 0),
        )
        wav = datetime(2026, 8, 21, 20, 45)
        assert should_prefer_wav_dates(s, wav) is True

    def test_long_span_same_start_day_prefers_wav(self):
        from chiro_core import SummaryInfo, should_prefer_wav_dates
        s = SummaryInfo(
            path=Path("x"),
            start_dt=datetime(2026, 8, 21, 0, 0),
            end_dt=datetime(2026, 8, 23, 6, 0),
        )
        wav = datetime(2026, 8, 21, 20, 45)
        assert should_prefer_wav_dates(s, wav) is True

    def test_no_wav_keeps_summary(self):
        from chiro_core import SummaryInfo, should_prefer_wav_dates
        s = SummaryInfo(path=Path("x"), start_dt=datetime(2026, 8, 18, 19, 0))
        assert should_prefer_wav_dates(s, None) is False

    def test_warning_only_on_mismatch(self):
        from chiro_core import SummaryInfo, summary_vs_wav_warning
        same = SummaryInfo(
            path=Path("x"),
            start_dt=datetime(2026, 8, 21, 20, 0),
            end_dt=datetime(2026, 8, 22, 6, 0),
        )
        assert summary_vs_wav_warning(same, datetime(2026, 8, 21, 20, 45)) is None
        cumulated = SummaryInfo(
            path=Path("x"),
            start_dt=datetime(2026, 8, 18, 19, 0),
            end_dt=datetime(2026, 8, 22, 6, 0),
        )
        msg = summary_vs_wav_warning(
            cumulated, datetime(2026, 8, 21, 20, 45),
            datetime(2026, 8, 22, 5, 10))
        assert msg is not None
        assert "WAV" in msg and "SD" in msg

    def test_temps_sliced_to_wav_window(self):
        from chiro_core import SummaryInfo, summary_temps_in_window
        s = SummaryInfo(
            path=Path("x"),
            samples=[
                (datetime(2026, 8, 18, 19, 0), 18.0),
                (datetime(2026, 8, 18, 23, 0), 16.0),
                (datetime(2026, 8, 21, 20, 50), 14.0),
                (datetime(2026, 8, 22, 5, 0), 11.0),
            ],
        )
        t0, t1 = summary_temps_in_window(
            s, datetime(2026, 8, 21, 20, 0), datetime(2026, 8, 22, 6, 0))
        assert t0 == 14.0 and t1 == 11.0

    def test_try_auto_meta_uses_wav_when_summary_spans(self, tmp_path):
        from rename import try_auto_meta
        sess = tmp_path / "jeanne"
        sess.mkdir()
        import wave
        wav = sess / "SMU03126_20260821_204529.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * 10)
        (sess / "SMU03126_Summary.txt").write_text(
            "DATE,TIME,LAT,NS,LON,EW,POWER(V),TEMP(C),#FSFILES,#ZCFILES,#SCRUBBED\n"
            "2026-08-18,19:00:00,45.0,N,5.0,E,4.1,15.0,1,0,0\n"
            "2026-08-22,06:00:00,45.0,N,5.0,E,4.0,12.0,1,0,0\n",
            encoding="utf-8",
        )
        meta, msgs = try_auto_meta(sess)
        assert meta is not None
        assert meta.date_debut is not None
        assert meta.date_debut.date() == datetime(2026, 8, 21).date()
        assert any("WAV" in m or "multi" in m.lower() for m in msgs)

    def test_stale_participation_id(self):
        from pipeline import _participation_id_is_stale
        meta = {
            "vigiechiro_participation_id": "abc",
            "vigiechiro_participation_date": "2026-08-18",
        }
        assert _participation_id_is_stale(meta, datetime(2026, 8, 21, 20, 45)) is True
        assert _participation_id_is_stale(meta, datetime(2026, 8, 18, 19, 0)) is False

    def test_stale_from_payload_only(self):
        from pipeline import _participation_id_is_stale
        meta = {
            "vigiechiro_participation_id": "abc",
            "participation_payload": {"date_debut": "2026-08-18T19:00:00"},
        }
        assert _participation_id_is_stale(meta, datetime(2026, 8, 21, 20, 45)) is True

    def test_no_stored_date_not_stale(self):
        from pipeline import _participation_id_is_stale
        meta = {"vigiechiro_participation_id": "abc"}
        assert _participation_id_is_stale(meta, datetime(2026, 8, 21)) is False


class TestObservationSidecar:
    """Lot 1 — sidecar de synchro (donnee_id + index natif) écrit à l'export.
    L'xlsx reste inchangé ; le mapping serveur vit dans <stem>.sync.json."""

    def _fake_client(self, donnees):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def fake_iter(pid, on_progress=None, **kw):
            for d in donnees:
                yield d
        c.iter_donnees = fake_iter
        return c

    def test_sidecar_maps_native_index(self, tmp_path):
        from vigiechiro_api import load_observation_sidecar
        donnees = [
            {"_id": "d1", "titre": "Car-001_x.wav", "observations": [
                {"_id": "o0", "temps_debut": 1.0, "tadarida_taxon": "pippip"},
                {"_id": "o1", "temps_debut": 2.0, "tadarida_taxon": "barbar"},
                {"_id": "o2", "temps_debut": 3.0, "tadarida_taxon": "nyclei"},
            ]},
            {"_id": "d2", "titre": "Car-002_silent.wav", "observations": []},
        ]
        c = self._fake_client(donnees)
        dst = tmp_path / "participation-abc-observations.xlsx"
        stats = c.download_observations_as_xlsx("abc", dst)
        assert (stats["n_files"], stats["n_contacts"], stats["n_silent_files"]) == (2, 3, 1)
        entries = load_observation_sidecar(dst)["entries"]
        assert len(entries) == 3                       # rien pour la donnée silencieuse
        assert [e["obs_index"] for e in entries] == [0, 1, 2]
        assert [e["donnee_id"] for e in entries] == ["d1", "d1", "d1"]
        assert [e["row"] for e in entries] == [2, 3, 4]   # header=1 → contacts 2,3,4
        assert entries[0]["nom_fichier"] == "Car-001_x.wav"
        assert entries[0]["temps_debut"] == 1.0
        assert load_observation_sidecar(dst)["sync"] == {}

    def test_xlsx_unchanged_11_columns(self, tmp_path):
        import openpyxl
        donnees = [{"_id": "d1", "titre": "f.wav", "observations": [
            {"temps_debut": 1.0, "tadarida_taxon": "pippip"}]}]
        c = self._fake_client(donnees)
        dst = tmp_path / "participation-abc-observations.xlsx"
        c.download_observations_as_xlsx("abc", dst)
        ws = openpyxl.load_workbook(dst).active
        header = [cell.value for cell in next(ws.iter_rows())]
        assert len(header) == 11
        assert header[0] == "nom du fichier"
        assert header[7] == "observateur_taxon"
        assert header[10] == "validateur_probabilite"

    def test_sidecar_canonical_fallback(self, tmp_path):
        """Après sauvegarde en ..._KG.xlsx, le mapping reste résoluble."""
        from vigiechiro_api import load_observation_sidecar
        donnees = [{"_id": "d1", "titre": "f.wav", "observations": [{"temps_debut": 1.0}]}]
        c = self._fake_client(donnees)
        c.download_observations_as_xlsx("abc", tmp_path / "participation-abc-observations.xlsx")
        saved = tmp_path / "participation-abc-observations_KG.xlsx"
        side = load_observation_sidecar(saved)
        assert len(side["entries"]) == 1 and side["entries"][0]["donnee_id"] == "d1"

    def test_sidecar_follows_stacked_initials_back_to_download(self, tmp_path):
        from vigiechiro_api import load_observation_sidecar
        donnees = [{"_id": "d1", "titre": "f.wav", "observations": [{"temps_debut": 1.0}]}]
        c = self._fake_client(donnees)
        c.download_observations_as_xlsx("abc", tmp_path / "participation-abc-observations.xlsx")
        stacked = tmp_path / "participation-abc-observations_AB_AC.xlsx"
        side = load_observation_sidecar(stacked)
        assert side["entries"][0]["donnee_id"] == "d1"

    def test_validation_stem_does_not_stack_initials(self):
        from vigiechiro_api import (
            observations_base_stem, observations_initials_depth,
            observations_validation_stem,
        )
        stacked = "participation-abc-observations_AB_AC"
        assert observations_base_stem(stacked) == "participation-abc-observations"
        assert observations_initials_depth(stacked) == 2
        assert observations_initials_depth("participation-abc-observations_AB") == 1
        assert observations_validation_stem(stacked, "AB") == (
            "participation-abc-observations_AB"
        )
        assert observations_validation_stem(stacked, "KG") == (
            "participation-abc-observations_KG"
        )
        # _cleanup n'est pas une paire d'initiales.
        assert observations_base_stem(
            "participation-abc-observations_cleanup"
        ).endswith("_cleanup")

    def test_pick_skips_stacked_copy_when_a_simple_one_exists(self, tmp_path):
        import os
        import time
        from vigiechiro_api import pick_observations_xlsx, stacked_observation_copies
        base = tmp_path / "participation-abc-observations.xlsx"
        one = tmp_path / "participation-abc-observations_AB.xlsx"
        chain = tmp_path / "participation-abc-observations_AB_AC.xlsx"
        for p in (base, one, chain):
            p.write_bytes(b"PK")
        now = time.time()
        os.utime(base, (now, now - 30))
        os.utime(one, (now, now - 20))
        os.utime(chain, (now, now))  # la chaîne est la plus récente
        assert pick_observations_xlsx(
            [base, one, chain], initiales="AB") == one
        assert pick_observations_xlsx([base, one, chain]) == one
        assert pick_observations_xlsx([chain]) == chain
        stacked = stacked_observation_copies(
            tmp_path, "participation-abc-observations")
        assert stacked == [chain]

    def test_missing_sidecar_tolerated(self, tmp_path):
        from vigiechiro_api import load_observation_sidecar
        assert load_observation_sidecar(tmp_path / "nope.xlsx") == {"entries": [], "sync": {}}


class TestResolveTaxon:
    """Lot 2 — résolution libelle_court → ObjectId + cache + bypass 24-hex."""

    def _client(self, taxons, counter=None):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def fake_iter(page_size=99):
            if counter is not None:
                counter.append(1)
            for t in taxons:
                yield t
        c.iter_taxons = fake_iter
        return c

    def test_maps_case_insensitive(self):
        c = self._client([{"_id": "a" * 24, "libelle_court": "Barbar"}])
        assert c.resolve_taxon_id("barbar") == "a" * 24
        assert c.resolve_taxon_id("BARBAR") == "a" * 24

    def test_cache_single_fetch(self):
        calls = []
        c = self._client([{"_id": "a" * 24, "libelle_court": "pippip"}], counter=calls)
        c.resolve_taxon_id("pippip")
        c.resolve_taxon_id("pippip")
        assert len(calls) == 1                      # /taxons balayé une seule fois

    def test_unknown_raises(self):
        from vigiechiro_api import NotFoundError
        c = self._client([{"_id": "a" * 24, "libelle_court": "pippip"}])
        with pytest.raises(NotFoundError):
            c.resolve_taxon_id("zzzzzz")

    def test_bypass_objectid(self):
        calls = []
        c = self._client([], counter=calls)
        oid = "5aef012345678901234567ab"
        assert c.resolve_taxon_id(oid) == oid
        assert c.resolve_taxon_id(oid.upper()) == oid   # normalisé en minuscule
        assert len(calls) == 0                      # aucun appel /taxons pour un id direct

    def test_collision_keeps_first_and_warns(self):
        c = self._client([
            {"_id": "a" * 24, "libelle_court": "dupdup"},
            {"_id": "b" * 24, "libelle_court": "dupdup"},
        ])
        with pytest.warns(UserWarning):
            assert c.resolve_taxon_id("dupdup") == "a" * 24


class TestPushObservation:
    """Lot 3 — PATCH d'une observation + gardes + typage des erreurs 403/422."""

    def _client(self):
        from vigiechiro_api import VigieChiroClient
        return VigieChiroClient("A" * 32)

    @pytest.mark.parametrize("conf", ["POSSIBLE", "PROBABLE", "SUR"])
    def test_payload_and_params(self, conf):
        c = self._client()
        captured = {}

        def fake_request(method, path, **kw):
            captured.update(method=method, path=path, **kw)
            return {"ok": True}
        c._request = fake_request
        oid = "a" * 24
        c.push_observation("d1", 2, oid, conf)
        assert captured["method"] == "PATCH"
        assert captured["path"] == "/donnees/d1/observations/2"
        assert captured["json"] == {"observateur_taxon": oid, "observateur_probabilite": conf}
        assert "validateur_taxon" not in captured["json"]       # jamais de validateur_*
        assert "validateur_probabilite" not in captured["json"]
        assert captured["params"] == {"no_bilan": "true"}
        assert captured["source"] == "foreground"

    def test_no_bilan_false_triggers_bilan(self):
        c = self._client()
        captured = {}
        c._request = lambda method, path, **kw: captured.update(kw) or {}
        c.push_observation("d1", 0, "a" * 24, "POSSIBLE", no_bilan=False)
        assert captured["params"] is None                       # bilan déclenché

    def test_guard_bad_enum(self):
        c = self._client()
        c._request = lambda *a, **k: {}
        with pytest.raises(ValueError):
            c.push_observation("d1", 0, "a" * 24, "possible")   # minuscule refusée

    def test_guard_bad_id(self):
        c = self._client()
        c._request = lambda *a, **k: {}
        with pytest.raises(ValueError):
            c.push_observation("d1", 0, "barbar", "SUR")        # pas un ObjectId

    def test_request_classifies_403_and_422(self):
        from vigiechiro_api import ForbiddenError, ValidationError

        class FakeResp:
            def __init__(self, code):
                self.status_code, self.text, self.content, self.headers = code, "x", b"x", {}
        for code, exc in ((403, ForbiddenError), (422, ValidationError)):
            c = self._client()
            c.session.request = lambda *a, _c=code, **k: FakeResp(_c)
            with pytest.raises(exc):
                c._request("PATCH", "/donnees/aaaaaaaaaaaaaaaaaaaaaaaa/observations/0", json={})


class TestSyncState:
    """Lot 4 — machine à états de synchro + mapping ligne↔serveur (pur)."""

    def test_is_sendable(self):
        from sync_state import is_sendable
        assert is_sendable("barbar", "SUR")
        assert not is_sendable("barbar", "")      # sans confiance → non envoyable
        assert not is_sendable("", "SUR")

    def test_sync_label(self):
        from sync_state import sync_label, SYNC_SYNCED, SYNC_TO_RETRACT
        assert sync_label(SYNC_SYNCED)             # libellé non vide (tooltip)
        assert sync_label(SYNC_TO_RETRACT)
        assert sync_label(None) is None            # pas d'état → pas d'infobulle
        assert sync_label("bogus") is None

    def test_pending_when_validated_never_pushed(self):
        from sync_state import next_sync_state, SYNC_PENDING
        assert next_sync_state("barbar", "SUR", None) == SYNC_PENDING
        assert next_sync_state("barbar", "SUR", {}) == SYNC_PENDING

    def test_none_when_not_sendable_never_pushed(self):
        from sync_state import next_sync_state
        assert next_sync_state("", "", None) is None
        assert next_sync_state("barbar", "", None) is None    # taxon sans confiance

    def test_synced_and_modified(self):
        from sync_state import next_sync_state, SYNC_SYNCED, SYNC_MODIFIED
        rec = {"pushed_taxon": "barbar", "pushed_conf": "SUR"}
        assert next_sync_state("barbar", "SUR", rec) == SYNC_SYNCED
        assert next_sync_state("pippip", "SUR", rec) == SYNC_MODIFIED
        assert next_sync_state("barbar", "PROBABLE", rec) == SYNC_MODIFIED

    def test_modified_back_to_synced(self):
        from sync_state import next_sync_state, SYNC_SYNCED
        rec = {"pushed_taxon": "barbar", "pushed_conf": "SUR", "state": "modified"}
        assert next_sync_state("barbar", "SUR", rec) == SYNC_SYNCED

    def test_to_retract_when_cleared_after_push(self):
        from sync_state import next_sync_state, SYNC_TO_RETRACT
        rec = {"pushed_taxon": "barbar", "pushed_conf": "SUR"}
        assert next_sync_state("", "", rec) == SYNC_TO_RETRACT
        assert next_sync_state("barbar", "", rec) == SYNC_TO_RETRACT   # non-envoyable

    def test_build_row_key_map(self):
        from sync_state import build_row_key_map
        col_idx = {"nom du fichier": 0, "temps_debut": 1}
        rows = [["f1.wav", 1.0], ["f1.wav", 2.0], ["f2.wav", 0.5]]
        entries = [
            {"donnee_id": "d1", "obs_index": 0, "nom_fichier": "f1.wav", "temps_debut": 1.0},
            {"donnee_id": "d1", "obs_index": 1, "nom_fichier": "f1.wav", "temps_debut": 2.0},
        ]
        row_keys, n_unmapped = build_row_key_map(rows, col_idx, entries)
        assert row_keys == {0: "d1#0", 1: "d1#1"}
        assert n_unmapped == 1                     # f2.wav non présent dans entries

    def test_build_row_key_map_no_entries(self):
        from sync_state import build_row_key_map
        rk, n = build_row_key_map([["f.wav", 1.0]],
                                  {"nom du fichier": 0, "temps_debut": 1}, [])
        assert rk == {} and n == 1

    def test_build_row_key_map_collision_excluded(self):
        """Sécurité anti-corruption : 2 obs partageant (nom, deb, fin) → EXCLUES
        (non mappées) au lieu d'écrire toutes deux sur l'index 0 côté serveur."""
        from sync_state import build_row_key_map
        col_idx = {"nom du fichier": 0, "temps_debut": 1, "temps_fin": 2}
        rows = [["f.wav", 1.0, 2.0], ["f.wav", 1.0, 2.0], ["g.wav", 5.0, 6.0]]
        entries = [
            {"donnee_id": "d1", "obs_index": 0, "nom_fichier": "f.wav", "temps_debut": 1.0, "temps_fin": 2.0},
            {"donnee_id": "d1", "obs_index": 1, "nom_fichier": "f.wav", "temps_debut": 1.0, "temps_fin": 2.0},
            {"donnee_id": "d2", "obs_index": 0, "nom_fichier": "g.wav", "temps_debut": 5.0, "temps_fin": 6.0},
        ]
        row_keys, n_unmapped = build_row_key_map(rows, col_idx, entries)
        assert row_keys == {2: "d2#0"}       # seule la ligne non ambiguë est mappée
        assert n_unmapped == 2

    def test_build_row_key_map_temps_fin_disambiguates(self):
        """Même temps_debut mais temps_fin différent → restent appariables."""
        from sync_state import build_row_key_map
        col_idx = {"nom du fichier": 0, "temps_debut": 1, "temps_fin": 2}
        rows = [["f.wav", 1.0, 2.0], ["f.wav", 1.0, 3.0]]
        entries = [
            {"donnee_id": "d1", "obs_index": 0, "nom_fichier": "f.wav", "temps_debut": 1.0, "temps_fin": 2.0},
            {"donnee_id": "d1", "obs_index": 1, "nom_fichier": "f.wav", "temps_debut": 1.0, "temps_fin": 3.0},
        ]
        row_keys, n_unmapped = build_row_key_map(rows, col_idx, entries)
        assert row_keys == {0: "d1#0", 1: "d1#1"} and n_unmapped == 0


class TestRegistryRollup:
    """Lot 6 — rollup envoi identifications (schéma v3), sans perte pour l'existant."""

    def _reg(self, tmp_path):
        from registry import Registry
        return Registry(tmp_path)

    def _add(self, reg, tmp_path, sid="s1"):
        reg.upsert_session({"id": sid, "canonical_name": sid,
                            "session_path": str(tmp_path / sid)})
        return sid

    def test_columns_default_zero_and_writable(self, tmp_path):
        reg = self._reg(tmp_path)
        sid = self._add(reg, tmp_path)
        row = reg.get_session(sid)
        assert row["ident_pushed"] == 0 and row["ident_total"] == 0
        reg.update_fields(sid, {"ident_pushed": 3, "ident_total": 5})
        row = reg.get_session(sid)
        assert row["ident_pushed"] == 3 and row["ident_total"] == 5

    def test_rescan_does_not_reset_rollup(self, tmp_path):
        reg = self._reg(tmp_path)
        sid = self._add(reg, tmp_path)
        reg.update_fields(sid, {"ident_pushed": 4, "ident_total": 6})
        self._add(reg, tmp_path)                    # re-scan (upsert existant)
        row = reg.get_session(sid)
        assert row["ident_pushed"] == 4 and row["ident_total"] == 6

    def test_migration_idempotent_preserves_data(self, tmp_path):
        from registry import Registry
        reg = self._reg(tmp_path)
        self._add(reg, tmp_path)
        reg2 = Registry(tmp_path)                   # ré-ouverture → migration idempotente
        cols = {r[1] for r in reg2._get_conn().execute("PRAGMA table_info(sessions)")}
        assert {"ident_pushed", "ident_total"} <= cols
        assert reg2.get_session("s1") is not None    # données préservées


class TestActivityReference:
    """Référentiel d'activité Vigie-Chiro (Bas et al. 2020) — combiné + repli."""

    def test_load_real_reference(self):
        from activity_reference import load_reference
        ref = load_reference()
        row = ref[("national", "toutes", "pippip")]   # clé (referentiel, saison, code)
        assert row["q25"] == 13 and row["q98"] == 3737

    def test_classify_boundaries(self):
        from activity_reference import classify
        row = {"q25": 13, "q75": 411, "q98": 3737}
        assert classify(5, row) == "Faible"
        assert classify(13, row) == "Moyenne"        # ≥ Q25
        assert classify(411, row) == "Forte"         # ≥ Q75
        assert classify(3737, row) == "Très forte"   # ≥ Q98

    def test_region_from_dept_and_site(self):
        from activity_reference import region_for_dept, region_for_site
        assert region_for_dept("34") == "Occitanie"
        assert region_for_dept("2A") == "Corse"
        assert region_for_dept("1") == "Auvergne-Rhone-Alpes"   # zero-pad
        assert region_for_site("340123") == "Occitanie"          # 2 premiers = dept
        assert region_for_dept("999") is None

    def test_season_from_date(self):
        from datetime import datetime
        from activity_reference import season_for_date
        assert season_for_date(datetime(2026, 5, 1)) == "printemps"
        assert season_for_date(datetime(2026, 7, 15)) == "ete"
        assert season_for_date(datetime(2026, 10, 1)) == "automne"
        assert season_for_date(datetime(2026, 12, 25)) == "toutes"   # hors fenêtres
        assert season_for_date(None) == "toutes"

    def test_activity_for_real_region(self):
        from activity_reference import load_reference, activity_for
        ref = load_reference()
        a = activity_for("Pippip", 100, ref, saison="automne", region="Occitanie")
        assert a["referentiel"] == "region:Occitanie"   # Occitanie automne = fiable
        assert a["classe"] == "Forte"                    # Q75=87 ≤ 100 < Q98=1999
        assert activity_for("zzzzzz", 10, ref) is None   # code hors référentiel

    def test_fallback_prefers_reliable_national_over_weak_region(self):
        from activity_reference import activity_for
        # région peu fiable ('Faible') vs national fiable : on garde le national.
        ref = {
            ("region:Corse", "automne", "barbar"):
                {"q25": 1, "q75": 5, "q98": 50, "nbocc": 10, "confiance": "Faible"},
            ("national", "automne", "barbar"):
                {"q25": 2, "q75": 16, "q98": 181, "nbocc": 4000, "confiance": "Tres bonne"},
        }
        a = activity_for("barbar", 20, ref, saison="automne", region="Corse")
        assert a["referentiel"] == "national" and a["fiable"] is True

    def test_annotate_synthesis_with_context(self):
        from activity_reference import load_reference, annotate_synthesis
        ref = load_reference()
        synth = {"species": [
            {"taxon": "pippip", "groupe": "chiros", "n_contacts": 5000},
            {"taxon": "noise", "groupe": "noise", "n_contacts": 999},
        ]}
        annotate_synthesis(synth, ref, saison="ete", region="Occitanie")
        assert synth["species"][0]["activite"]["classe"] in (
            "Faible", "Moyenne", "Forte", "Très forte")
        assert synth["species"][1]["activite"] is None   # non-chiro

    def test_missing_reference_degrades(self, tmp_path):
        from activity_reference import load_reference
        assert load_reference(tmp_path / "nope.csv") == {}


class TestSynthesisValidatedTotal:
    """Enrichissement synthèse : contacts validés vs total + richesse."""

    def test_validated_vs_total_and_richesse(self):
        from synthesis import compute_night_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "observateur_taxon"]
        rows = [
            ["f1.wav", "pippip", "pippip"],   # validé
            ["f2.wav", "pippip", ""],          # non validé (Tadarida seul)
            ["f3.wav", "barbar", "barbar"],    # validé
            ["f4.wav", "noise", ""],           # bruit
        ]
        s = compute_night_synthesis(headers, rows)
        assert s["total_contacts"] == 4
        assert s["validated_contacts"] == 2       # f1 + f3
        assert s["richesse_chiros"] == 2           # pippip + barbar
        assert s["richesse_totale"] == 2           # noise exclu

    def test_validated_only_filter(self):
        from synthesis import compute_night_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "observateur_taxon"]
        rows = [
            ["f1.wav", "pippip", "pippip"],   # validé
            ["f2.wav", "pippip", ""],          # Tadarida seul → exclu si validated_only
            ["f3.wav", "barbar", "barbar"],    # validé
        ]
        s = compute_night_synthesis(headers, rows, validated_only=True)
        assert s["total_contacts"] == 2            # seulement f1 + f3
        assert {sp["taxon"] for sp in s["species"]} == {"pippip", "barbar"}
        assert next(sp for sp in s["species"] if sp["taxon"] == "pippip")["n_contacts"] == 1


class TestEntriesFromDonnees:
    """Reconstruction du mapping serveur (fallback xlsx sans sidecar)."""

    def test_entries_from_donnees(self):
        from vigiechiro_api import entries_from_donnees
        donnees = [
            {"_id": "d1", "titre": "f1.wav", "observations": [
                {"_id": "o0", "temps_debut": 1.0, "temps_fin": 2.0},
                {"_id": "o1", "temps_debut": 3.0, "temps_fin": 4.0}]},
            {"_id": "d2", "titre": "f2.wav", "observations": []},
        ]
        e = entries_from_donnees(donnees)
        assert len(e) == 2
        assert e[0] == {"donnee_id": "d1", "obs_index": 0,
                        "nom_fichier": "f1.wav", "temps_debut": 1.0, "temps_fin": 2.0,
                        "tadarida_taxon": None}
        assert e[1]["obs_index"] == 1

    def test_entries_feed_row_key_map(self):
        # bout-en-bout : les entries reconstruites doivent mapper les lignes xlsx
        from vigiechiro_api import entries_from_donnees
        from sync_state import build_row_key_map
        donnees = [{"_id": "d1", "titre": "f1.wav", "observations": [
            {"temps_debut": 1.0, "temps_fin": 2.0}]}]
        entries = entries_from_donnees(donnees)
        rows = [["f1.wav", 1.0, 2.0]]
        col_idx = {"nom du fichier": 0, "temps_debut": 1, "temps_fin": 2}
        rk, n = build_row_key_map(rows, col_idx, entries)
        assert rk == {0: "d1#0"} and n == 0


class TestTaxonIndex:
    """Index /taxons Vigie-Chiro : validation, autocomplétion, code genre."""

    def test_load_and_is_known(self):
        from taxon_index import load_taxon_index, is_known
        idx = load_taxon_index()
        assert is_known("Pleaur", idx) and is_known("plesp", idx)   # casse-insensible
        assert not is_known("zzzzz", idx)
        assert not is_known("Pip35", idx)   # code Tadarida non accepté par le serveur

    def test_canonical_code(self):
        from taxon_index import load_taxon_index, canonical_code
        idx = load_taxon_index()
        assert canonical_code("pleaur", idx) == "Pleaur"
        assert canonical_code("inconnu", idx) is None

    def test_suggest_surfaces_species_and_genus(self):
        from taxon_index import load_taxon_index, suggest
        idx = load_taxon_index()
        codes = {c for c, _ in suggest("orei", idx)}     # recherche par libellé FR
        assert {"Pleaur", "Pleaus", "Plesp"} <= codes    # espèces + genre incertain
        assert suggest("", idx) == []

    def test_genus_code_for_uncertain(self):
        from taxon_index import load_taxon_index, genus_code_for
        idx = load_taxon_index()
        assert genus_code_for("Pleaur", idx) == "Plesp"  # Oreillard indéterminé
        assert genus_code_for("Pleaus", idx) == "Plesp"
        assert genus_code_for("Pippip", idx) == "Pipsp"
        assert genus_code_for("Myodau", idx) == "Myosp"
        assert genus_code_for("Plesp", idx) is None      # déjà un code genre
        assert genus_code_for("Barbar", idx) is None     # genre monospécifique (pas de Barsp)

    def test_missing_snapshot_degrades(self, tmp_path):
        from taxon_index import load_taxon_index
        assert load_taxon_index(tmp_path / "nope.csv") == {}


class TestTokenPrompt:
    """H2 — saisie du token sans l'exposer dans l'historique shell."""

    def test_env_variable(self, monkeypatch):
        from credentials import prompt_token, ENV_TOKEN
        monkeypatch.setenv(ENV_TOKEN, "  ENVTOKEN123  ")
        assert prompt_token() == "ENVTOKEN123"        # trim + priorité env

    def test_arg_is_deprecated_but_works(self, monkeypatch):
        from credentials import prompt_token, ENV_TOKEN
        monkeypatch.delenv(ENV_TOKEN, raising=False)
        with pytest.warns(UserWarning):               # avertit de l'exposition
            assert prompt_token("ARGTOKEN") == "ARGTOKEN"

    def test_interactive_masked_fallback(self, monkeypatch):
        from credentials import prompt_token, ENV_TOKEN
        monkeypatch.delenv(ENV_TOKEN, raising=False)
        # pas d'arg, pas d'env → saisie masquée (injectée pour le test)
        assert prompt_token(_input=lambda: "TYPEDTOKEN") == "TYPEDTOKEN"


class TestResourcePath:
    """resource_path : les CSV embarqués sont trouvés (dev + exe PyInstaller)."""

    def test_bundled_csvs_resolve(self):
        from resources import resource_path
        for name in ("SpeciesListComplete.csv", "activity_ref_PF.csv",
                     "taxons_vigiechiro.csv"):
            assert resource_path(name).is_file(), name

    def test_reference_loaders_still_work(self):
        # les loaders passent maintenant par resource_path → doivent charger
        from activity_reference import load_reference
        from taxon_index import load_taxon_index
        assert load_reference()          # non vide
        assert load_taxon_index()


class TestCleanupMassDeleteGuard:
    """Chemin destructif : garde-fou mass-delete (préserve les WAV par défaut)."""

    _HEADERS = ["nom du fichier", "temps_debut", "temps_fin", "frequence_mediane",
                "tadarida_taxon", "tadarida_probabilite", "tadarida_taxon_autre",
                "observateur_taxon", "observateur_probabilite",
                "validateur_taxon", "validateur_probabilite"]

    def _session(self, tmp_path, name, filenames, taxon, proba):
        import openpyxl
        session = tmp_path / name
        data_k = session / "Data_k"
        data_k.mkdir(parents=True)
        for fn in filenames:
            (data_k / fn).write_bytes(b"RIFFxxxxWAVE")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(self._HEADERS)
        for fn in filenames:
            ws.append([fn, 1.0, 2.0, 45.0, taxon, proba, "", "", "", "", ""])
        wb.save(session / "participation-abc-observations.xlsx")
        return session, data_k

    _THR = {"chiros": 0.5, "orthos": 0.5, "micromam": 0.5, "oiseaux": 0.5}

    def test_blocked_by_default_preserves_wavs(self, tmp_path):
        from cleanup import cleanup_session
        names = [f"f{i}.wav" for i in range(6)]
        session, data_k = self._session(tmp_path, "20250903_site212097_Z3_Pass2_enr07",
                                         names, "pippip", 0.10)   # chiros sous le seuil
        out = cleanup_session(session, thresholds=self._THR, disabled=set(),
                              silent_policy="delete", dry_run=False,
                              allow_mass_delete=False)
        assert out.get("errors")                      # suppression refusée
        assert out.get("n_deleted") == 0
        assert len(list(data_k.glob("*.wav"))) == 6   # WAV intacts

    def test_allowed_executes_deletion(self, tmp_path):
        from cleanup import cleanup_session
        names = [f"g{i}.wav" for i in range(6)]
        session, data_k = self._session(tmp_path, "20250903_site212097_Z3_Pass2_enr08",
                                         names, "pippip", 0.10)
        out = cleanup_session(session, thresholds=self._THR, disabled=set(),
                              silent_policy="delete", dry_run=False,
                              allow_mass_delete=True)   # override explicite
        assert out.get("n_deleted") == 6
        assert len(list(data_k.glob("*.wav"))) == 0


class TestFilterItems:
    """Recherche des filtres graphes : insensible à la casse ET aux accents."""

    def test_empty_query_returns_all(self):
        from activity_graph import filter_items
        items = ["Pippip", "Barbar", "Nyclei"]
        assert filter_items(items, "") == items
        assert filter_items(items, "   ") == items

    def test_case_and_accent_insensitive(self):
        from activity_graph import filter_items
        items = ["Pipistrelle", "Sérotine", "Noctule"]
        assert filter_items(items, "pip") == ["Pipistrelle"]
        assert filter_items(items, "sero") == ["Sérotine"]   # requête sans accent
        assert filter_items(items, "SÉRO") == ["Sérotine"]   # requête accentuée MAJ

    def test_label_fn(self):
        from activity_graph import filter_items
        assert filter_items(["212097", "741131"], "#7",
                            label_fn=lambda s: f"#{s}") == ["741131"]

    def test_no_match(self):
        from activity_graph import filter_items
        assert filter_items(["a", "b"], "zzz") == []


class TestFolderRenameNonFatal:
    """Issue #2 — le renommage du DOSSIER échoue (handle Windows / antivirus) mais
    les WAV sont renommés : ça ne doit PLUS bloquer la nuit, juste avertir."""

    def test_folder_rename_failure_is_non_fatal(self, tmp_path, monkeypatch):
        from datetime import datetime
        from pathlib import Path
        from naming import SessionMeta
        import rename as rename_mod
        from rename import rename_session

        sess = tmp_path / "20260519_raw"
        sess.mkdir()
        for t in ("203704", "203711"):
            (sess / f"SMU05451_20260519_{t}.wav").write_bytes(b"RIFFxxxxWAVE")
        meta = SessionMeta(date_debut=datetime(2026, 5, 19), n_site_tadarida="212097",
                           n_point_fixe="Z6", n_passage=2, n_enregistreur=7,
                           n_serie="SMU05451", nom_contrat="T")

        real_rename = Path.rename

        def fake_rename(self, target):
            if Path(self) == sess:               # échoue UNIQUEMENT sur le dossier
                raise OSError(32, "handle ouvert (simulé)")
            return real_rename(self, target)
        monkeypatch.setattr(Path, "rename", fake_rename)
        monkeypatch.setattr(rename_mod.time, "sleep", lambda *a: None)  # pas d'attente

        out = rename_session(sess, meta, dry_run=False, rename_folder=True)

        assert out["executed"] == 2                    # les 2 WAV sont renommés
        assert not out.get("errors")                    # échec dossier = NON fatal
        assert out.get("folder_rename_failed")          # mais signalé
        assert any("DOSSIER" in w for w in out.get("warnings", []))
        assert out["final_session_path"] == str(sess)   # on garde le chemin réel
        assert list(sess.glob("Car212097-2026-Pass2-Z6-SMU05451_*.wav"))  # WAV canoniques


# =========================================================================
# repair — diagnostic / alignement d'état (une nuit)
# =========================================================================

class TestRepairCoveragePure:
    """Helpers purs : compute_coverage + suggest_actions."""

    def test_coverage_full_match(self):
        from repair import compute_coverage
        cov = compute_coverage(["a.wav", "b.wav"], ["b.wav", "a.wav"])
        assert cov["coverage_ok"] is True
        assert cov["missing_on_server"] == []
        assert cov["extra_on_server"] == []
        assert cov["local_wav_count"] == 2
        assert cov["server_wav_count"] == 2

    def test_coverage_partial_missing(self):
        from repair import compute_coverage
        cov = compute_coverage(["a.wav", "b.wav", "c.wav"], ["a.wav"])
        assert cov["coverage_ok"] is False
        assert cov["missing_on_server"] == ["b.wav", "c.wav"]
        assert cov["extra_on_server"] == []

    def test_coverage_extra_on_server_still_ok(self):
        """Des fichiers en trop côté serveur n'empêchent pas coverage_ok.

        Cas typique post-nettoyage : des centaines de WAV encore en ligne
        mais purgés de Data_k — ce ne sont PAS des manquants d'upload.
        """
        from repair import compute_coverage
        cov = compute_coverage(["a.wav"], ["a.wav", "ghost.wav", "noise.wav"])
        assert cov["coverage_ok"] is True
        assert set(cov["extra_on_server"]) == {"ghost.wav", "noise.wav"}
        assert cov["missing_on_server"] == []

    def test_coverage_name_normalization(self):
        """Casse / extension manquante côté API ne doivent pas créer de faux manquants."""
        from repair import compute_coverage
        cov = compute_coverage(
            ["Car123.WAV", "b.wav"],
            ["car123.wav", "B"],  # B sans .wav
        )
        assert cov["coverage_ok"] is True
        assert cov["missing_on_server"] == []

    def test_coverage_listing_failed(self):
        from repair import compute_coverage
        cov = compute_coverage(["a.wav", "b.wav"], [], listing_ok=False)
        assert cov["coverage_ok"] is False
        assert cov["listing_ok"] is False
        # Pas de faux « à uploader » quand le listing a échoué
        assert cov["missing_on_server"] == []

    def test_format_report_highlights_token_401(self):
        from repair import format_repair_report
        text = format_repair_report({
            "session": "s",
            "participation_id": "p",
            "local_wav_count": 10,
            "server_wav_count": 0,
            "coverage_ok": False,
            "listing_ok": False,
            "listing_error": "token Vigie-Chiro invalide ou expiré (HTTP 401)",
            "missing_on_server": [],
            "extra_on_server": [],
            "local_flags": {},
            "suggested_actions": ["noop"],
            "errors": ["list_participation_files : token … 401"],
            "notes": [],
        })
        assert "non comparable" in text or "ÉCHEC listing" in text
        assert "À uploader" not in text
        assert "Préférences" in text or "token" in text.lower()

    def test_coverage_empty_local(self):
        from repair import compute_coverage
        cov = compute_coverage([], [])
        assert cov["coverage_ok"] is False

    def test_suggest_partial_resume_no_trigger(self):
        from repair import (
            suggest_actions, ACTION_RESUME_UPLOAD, ACTION_TRIGGER,
            ACTION_SET_UPLOADED,
        )
        acts = suggest_actions(
            coverage_ok=False,
            listing_ok=True,
            missing_on_server=["b.wav"],
            traitement_etat=None,
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=True,
        )
        assert ACTION_RESUME_UPLOAD in acts
        assert ACTION_TRIGGER not in acts
        assert ACTION_SET_UPLOADED not in acts

    def test_suggest_full_coverage_set_uploaded_and_trigger(self):
        from repair import (
            suggest_actions, ACTION_SET_UPLOADED, ACTION_TRIGGER, ACTION_FETCH,
        )
        acts = suggest_actions(
            coverage_ok=True,
            listing_ok=True,
            missing_on_server=[],
            traitement_etat="",
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=True,
        )
        assert ACTION_SET_UPLOADED in acts
        assert ACTION_TRIGGER in acts
        assert ACTION_FETCH not in acts

    def test_suggest_termine_sans_xlsx(self):
        from repair import suggest_actions, ACTION_FETCH, ACTION_TRIGGER
        acts = suggest_actions(
            coverage_ok=True,
            listing_ok=True,
            missing_on_server=[],
            traitement_etat="TERMINE",
            has_xlsx=False,
            flag_uploaded=True,
            has_participation_id=True,
        )
        assert ACTION_FETCH in acts
        assert ACTION_TRIGGER not in acts  # déjà terminé

    def test_suggest_en_cours_no_trigger(self):
        from repair import suggest_actions, ACTION_TRIGGER, ACTION_SET_UPLOADED
        acts = suggest_actions(
            coverage_ok=True,
            listing_ok=True,
            missing_on_server=[],
            traitement_etat="EN_COURS",
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=True,
        )
        assert ACTION_SET_UPLOADED in acts
        assert ACTION_TRIGGER not in acts

    def test_suggest_noop_when_aligned(self):
        from repair import suggest_actions, ACTION_NOOP
        acts = suggest_actions(
            coverage_ok=True,
            listing_ok=True,
            missing_on_server=[],
            traitement_etat="TERMINE",
            has_xlsx=True,
            flag_uploaded=True,
            has_participation_id=True,
        )
        assert acts == [ACTION_NOOP]

    def test_suggest_sync_meta_on_finished_night(self):
        from repair import (
            suggest_actions, ACTION_SYNC_META, ACTION_TRIGGER, ACTION_NOOP,
        )
        acts = suggest_actions(
            coverage_ok=True,
            listing_ok=True,
            missing_on_server=[],
            traitement_etat="TERMINE",
            has_xlsx=True,
            flag_uploaded=True,
            has_participation_id=True,
            meta_needs_sync=True,
        )
        assert ACTION_SYNC_META in acts
        assert ACTION_TRIGGER not in acts
        assert ACTION_NOOP not in acts

    def test_suggest_no_participation(self):
        from repair import suggest_actions, ACTION_NOOP
        acts = suggest_actions(
            coverage_ok=False,
            listing_ok=False,
            missing_on_server=[],
            traitement_etat=None,
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=False,
        )
        assert acts == [ACTION_NOOP]

    def test_suggest_listing_failed_stays_noop(self):
        from repair import suggest_actions, ACTION_NOOP, ACTION_TRIGGER
        acts = suggest_actions(
            coverage_ok=False,
            listing_ok=False,
            missing_on_server=[],
            traitement_etat=None,
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=True,
        )
        assert ACTION_TRIGGER not in acts
        assert acts == [ACTION_NOOP]

    def test_suggest_409_registered_triggers_without_listing(self):
        from repair import (
            suggest_actions, ACTION_TRIGGER, ACTION_RESUME_UPLOAD,
            ACTION_SET_UPLOADED,
        )
        acts = suggest_actions(
            coverage_ok=False,
            listing_ok=False,
            missing_on_server=[],
            traitement_etat=None,
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=True,
            files_registered=True,
        )
        assert ACTION_TRIGGER in acts
        assert ACTION_RESUME_UPLOAD not in acts
        assert ACTION_SET_UPLOADED not in acts

    def test_suggest_409_registered_en_cours_no_trigger(self):
        from repair import suggest_actions, ACTION_TRIGGER
        acts = suggest_actions(
            coverage_ok=False,
            listing_ok=False,
            missing_on_server=[],
            traitement_etat="EN_COURS",
            has_xlsx=False,
            flag_uploaded=False,
            has_participation_id=True,
            files_registered=True,
        )
        assert ACTION_TRIGGER not in acts

    def test_pick_probe_names_spread(self):
        from repair import pick_probe_names
        assert pick_probe_names([]) == []
        assert pick_probe_names(["a.wav", "b.wav"]) == ["a.wav", "b.wav"]
        names = [f"f{i}.wav" for i in range(10)]
        sample = pick_probe_names(names, 5)
        assert sample[0] == "f0.wav"
        assert sample[-1] == "f9.wav"
        assert len(sample) == 5


class TestRepairLocalFs:
    def test_list_data_k_and_xlsx(self, tmp_path):
        from repair import list_local_data_k_wavs, find_local_observations_xlsx
        session = tmp_path / "sess"
        dk = session / "Data_k"
        dk.mkdir(parents=True)
        (dk / "a.wav").write_bytes(b"x")
        (dk / "b.WAV").write_bytes(b"x")
        (dk / "note.txt").write_text("nope")
        (session / "participation-abc-observations.xlsx").write_bytes(b"PK")
        (session / "participation-abc-observations_cleanup.xlsx").write_bytes(b"PK")

        names = list_local_data_k_wavs(session)
        assert names == ["a.wav", "b.WAV"] or set(names) == {"a.wav", "b.WAV"}
        xlsx = find_local_observations_xlsx(session)
        assert xlsx is not None
        assert "_cleanup" not in xlsx.name.lower()

    def test_format_repair_report_readable(self):
        from repair import format_repair_report
        text = format_repair_report({
            "session": "/tmp/s",
            "participation_id": "abc",
            "local_wav_count": 2,
            "server_wav_count": 1,
            "missing_on_server": ["b.wav"],
            "extra_on_server": [],
            "coverage_ok": False,
            "listing_ok": True,
            "traitement_etat": "EN_COURS",
            "has_xlsx": False,
            "local_flags": {"uploaded": False},
            "suggested_actions": ["resume_upload_missing"],
            "dry_run": True,
        })
        assert "Diagnostic" in text
        assert "b.wav" in text
        assert "EN_COURS" in text
        assert "dry-run" in text

    def test_format_report_409_probe_is_readable(self):
        from repair import format_repair_report
        text = format_repair_report({
            "session": "s",
            "participation_id": "p",
            "local_wav_count": 361,
            "server_wav_count": 0,
            "coverage_ok": False,
            "listing_ok": False,
            "files_registered": True,
            "registration_via": "409_probe",
            "listing_error": "listing portail indisponible ou vide ; "
                             "fichiers confirmés (code 409, déjà enregistrés)",
            "missing_on_server": [],
            "extra_on_server": [],
            "local_flags": {},
            "suggested_actions": ["trigger_compute"],
            "errors": [],
            "notes": [],
        })
        assert "déjà enregistrés" in text
        assert "code 409" in text
        assert "Tadarida" in text
        assert "0 contact" in text
        assert "À uploader" not in text


class _FakeRepairClient:
    """Client minimal injecté dans diagnose_and_repair_session."""

    def __init__(self, *, etat="TERMINE", files=None, fail_list=False,
                 fail_status=False, fail_trigger=False, fail_fetch=False,
                 probe_result=None, part_raw=None):
        self.etat = etat
        self.files = list(files if files is not None else [])
        self.fail_list = fail_list
        self.fail_status = fail_status
        self.fail_trigger = fail_trigger
        self.fail_fetch = fail_fetch
        self.probe_result = probe_result
        self.part_raw = dict(part_raw or {})
        self.probe_calls = []
        self.trigger_calls = 0
        self.fetch_calls = 0
        self.list_calls = 0
        self.edit_calls = []

    def participation_status(self, participation_id: str) -> dict:
        if self.fail_status:
            raise RuntimeError("status boom")
        return {"id": participation_id, "etat": self.etat, "date": None, "has_bilan": False}

    def list_participation_files(self, participation_id: str, progress=None) -> list[str]:
        self.list_calls += 1
        if self.fail_list:
            raise RuntimeError("list boom")
        return list(self.files)

    def probe_titre_registered(self, participation_id: str, titre: str) -> str:
        self.probe_calls.append(titre)
        if self.probe_result is None:
            return "unknown"
        return self.probe_result

    def trigger_compute(self, participation_id: str) -> dict:
        self.trigger_calls += 1
        if self.fail_trigger:
            raise RuntimeError("trigger boom")
        return {"ok": True}

    def get_participation(self, participation_id: str):
        import types
        raw = dict(self.part_raw)
        raw.setdefault("_id", participation_id)
        return types.SimpleNamespace(id=participation_id, raw=raw)

    def edit_participation(self, participation_id: str, **kwargs) -> dict:
        self.edit_calls.append({"id": participation_id, **kwargs})
        cfg = dict(self.part_raw.get("configuration") or {})
        if kwargs.get("configuration"):
            cfg.update(kwargs["configuration"])
            self.part_raw["configuration"] = cfg
        if kwargs.get("meteo"):
            meteo = dict(self.part_raw.get("meteo") or {})
            meteo.update(kwargs["meteo"])
            self.part_raw["meteo"] = meteo
        if kwargs.get("date_debut") is not None:
            self.part_raw["date_debut"] = kwargs["date_debut"]
        if kwargs.get("date_fin") is not None:
            self.part_raw["date_fin"] = kwargs["date_fin"]
        return {"ok": True}

    def download_observations_as_xlsx(self, participation_id, dst, on_progress=None):
        self.fetch_calls += 1
        if self.fail_fetch:
            raise RuntimeError("fetch boom")
        from pathlib import Path
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"fake-xlsx")
        if on_progress:
            on_progress(1, 1)
        return {"n_files": 1, "n_contacts": 0, "path": str(dst)}


def _session_with_manifest(tmp_path, *, wavs, part_id="pid123", flags=None, xlsx=False):
    from manifest import Manifest
    session = tmp_path / "20250903_site212097_Z3_Pass2_enr07"
    session.mkdir()
    dk = session / "Data_k"
    dk.mkdir()
    for w in wavs:
        (dk / w).write_bytes(b"RIFF")
    m = Manifest.load_or_create(session)
    m.set_meta(vigiechiro_participation_id=part_id)
    if flags:
        for k, v in flags.items():
            m.flags[k] = v
    m.save(session)
    if xlsx:
        (session / f"participation-{part_id}-observations.xlsx").write_bytes(b"PK")
    return session


class TestDiagnoseAndRepairSession:
    def test_empty_listing_with_xlsx_no_mass_reupload(self, tmp_path):
        """Listing 0 + xlsx/cleaned → ne pas proposer re-upload de tout Data_k."""
        from repair import diagnose_and_repair_session, ACTION_RESUME_UPLOAD
        wavs = [f"f{i}.wav" for i in range(25)]
        session = _session_with_manifest(
            tmp_path, wavs=wavs,
            flags={"uploaded": True, "cleaned": True},
            xlsx=True,
        )
        client = _FakeRepairClient(etat="TERMINE", files=[])  # listing vide
        report = diagnose_and_repair_session(
            session, token=None, apply=False, client=client,
        )
        assert client.list_calls == 0
        assert report["coverage_skipped"] is True
        assert ACTION_RESUME_UPLOAD not in report["suggested_actions"]
        assert any("déjà analysée" in n for n in (report.get("notes") or []))

    def test_dry_run_no_file_modification(self, tmp_path):
        from repair import diagnose_and_repair_session
        from manifest import Manifest
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav"], flags={"uploaded": False},
        )
        mtime_before = (session / "_session_manifest.json").stat().st_mtime_ns
        client = _FakeRepairClient(etat="", files=["a.wav", "b.wav"])

        report = diagnose_and_repair_session(
            session, token=None, apply=False, client=client,
        )

        assert report["dry_run"] is True
        assert report["coverage_ok"] is True
        assert "set_uploaded_true" in report["suggested_actions"]
        assert "trigger_compute" in report["suggested_actions"]
        assert report["applied_actions"] == []
        assert client.trigger_calls == 0
        assert client.fetch_calls == 0
        # Manifest inchangé
        mtime_after = (session / "_session_manifest.json").stat().st_mtime_ns
        assert mtime_after == mtime_before
        m = Manifest.load(session)
        assert m.flags.get("uploaded") is False

    def test_partial_coverage_no_set_uploaded_no_trigger(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav", "c.wav"], flags={"uploaded": False},
        )
        client = _FakeRepairClient(etat="", files=["a.wav"])  # b,c manquants

        report = diagnose_and_repair_session(
            session, apply=True, client=client,
            allow_trigger=True, confirm_trigger=True,
        )

        assert report["coverage_ok"] is False
        assert report["missing_on_server"] == ["b.wav", "c.wav"]
        assert "resume_upload_missing" in report["suggested_actions"]
        assert "set_uploaded_true" not in report["suggested_actions"]
        assert "trigger_compute" not in report["suggested_actions"]
        assert client.trigger_calls == 0
        assert "set_uploaded_true" not in report["applied_actions"]
        # resume suggéré mais non exécuté
        assert any(
            s["action"] == "resume_upload_missing" for s in report["skipped_actions"]
        )

    def test_apply_set_uploaded_on_full_coverage(self, tmp_path):
        from repair import diagnose_and_repair_session
        from manifest import Manifest
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": False},
        )
        client = _FakeRepairClient(etat="EN_COURS", files=["a.wav"])

        report = diagnose_and_repair_session(session, apply=True, client=client)

        assert "set_uploaded_true" in report["applied_actions"]
        assert client.trigger_calls == 0  # EN_COURS → pas de trigger
        m = Manifest.load(session)
        assert m.flags.get("uploaded") is True
        types = [a.type for a in m.actions]
        assert "repair" in types

    def test_trigger_requires_double_confirmation(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": True},
        )
        client = _FakeRepairClient(etat="", files=["a.wav"])

        r1 = diagnose_and_repair_session(
            session, apply=True, client=client, allow_trigger=True,
            confirm_trigger=False,
        )
        assert client.trigger_calls == 0
        assert any(s["action"] == "trigger_compute" for s in r1["skipped_actions"])

        diagnose_and_repair_session(
            session, apply=True, client=client, allow_trigger=False,
            confirm_trigger=True,
        )
        assert client.trigger_calls == 0

        r3 = diagnose_and_repair_session(
            session, apply=True, client=client, allow_trigger=True,
            confirm_trigger=True,
        )
        assert client.trigger_calls == 1
        assert "trigger_compute" in r3["applied_actions"]

    def test_termine_sans_xlsx_fetch(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": True}, xlsx=False,
        )
        client = _FakeRepairClient(etat="TERMINE", files=["a.wav"])

        report = diagnose_and_repair_session(
            session, apply=True, client=client, allow_fetch=True,
        )

        assert "fetch_xlsx" in report["suggested_actions"]
        assert "fetch_xlsx" in report["applied_actions"]
        assert client.fetch_calls == 1
        assert client.list_calls == 0
        assert report["has_xlsx"] is True
        xlsx = session / "participation-pid123-observations.xlsx"
        assert xlsx.is_file()

    def test_fetch_disabled(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": True},
        )
        client = _FakeRepairClient(etat="TERMINE", files=["a.wav"])

        report = diagnose_and_repair_session(
            session, apply=True, client=client, allow_fetch=False,
        )
        assert client.fetch_calls == 0
        assert any(s["action"] == "fetch_xlsx" for s in report["skipped_actions"])

    def test_missing_participation_id(self, tmp_path):
        from repair import diagnose_and_repair_session
        from manifest import Manifest
        session = tmp_path / "sess"
        session.mkdir()
        (session / "Data_k").mkdir()
        Manifest.load_or_create(session).save(session)

        report = diagnose_and_repair_session(session, apply=False, client=_FakeRepairClient())
        assert report["participation_id"] is None
        assert any("participation" in e.lower() for e in report["errors"])
        assert report["suggested_actions"] == ["noop"]

    def test_registry_update_targeted(self, tmp_path):
        from repair import diagnose_and_repair_session
        from registry import Registry

        workspace = tmp_path / "ws"
        workspace.mkdir()
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": False},
        )
        reg = Registry(workspace)
        reg.upsert_session({
            "id": session.name,
            "path": str(session),
            "canonical_name": session.name,
            "uploaded": 0,
            "analyzed": 0,
        })
        client = _FakeRepairClient(etat="TERMINE", files=["a.wav"])

        report = diagnose_and_repair_session(
            session, apply=True, client=client, registry=reg,
            allow_fetch=True,
        )
        assert "set_uploaded_true" in report["applied_actions"]
        row = reg.get_session(session.name)
        assert row is not None
        assert int(row["uploaded"]) == 1
        assert int(row["analyzed"]) == 1  # xlsx fetché
        assert row.get("api_etat") == "TERMINE"
        reg.close()

    def test_never_trigger_if_missing_even_with_confirm(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav"], flags={"uploaded": False},
        )
        client = _FakeRepairClient(etat="", files=["a.wav"])

        diagnose_and_repair_session(
            session, apply=True, client=client,
            allow_trigger=True, confirm_trigger=True,
        )
        assert client.trigger_calls == 0

    def test_empty_listing_409_probe_suggests_trigger(self, tmp_path):
        """Liste du portail en échec, sonde 409 → lancer Tadarida est proposé.

        Lot 3 : le diagnostic ne sonde plus le portail (la sonde crée puis
        supprime une fiche). Elle est reportée à l'application.
        """
        from repair import (
            diagnose_and_repair_session, ACTION_TRIGGER, ACTION_RESUME_UPLOAD,
        )
        wavs = [f"f{i}.wav" for i in range(12)]
        session = _session_with_manifest(tmp_path, wavs=wavs, flags={})
        client = _FakeRepairClient(etat="", files=[], fail_list=True, probe_result="registered")
        report = diagnose_and_repair_session(
            session, apply=False, client=client,
        )
        assert client.probe_calls == []
        assert report["probe_deferred"] is True
        assert ACTION_TRIGGER in report["suggested_actions"]
        assert ACTION_RESUME_UPLOAD not in report["suggested_actions"]
        assert client.trigger_calls == 0

    def test_empty_listing_409_probe_runs_at_apply(self, tmp_path):
        """Lancement confirmé : la sonde confirme (code 409), l'analyse part."""
        from repair import diagnose_and_repair_session, ACTION_TRIGGER
        wavs = [f"f{i}.wav" for i in range(12)]
        session = _session_with_manifest(tmp_path, wavs=wavs, flags={})
        client = _FakeRepairClient(etat="", files=[], fail_list=True, probe_result="registered")
        report = diagnose_and_repair_session(
            session, apply=True, client=client,
            allow_trigger=True, confirm_trigger=True,
        )
        assert client.probe_calls
        assert report["probe_deferred"] is False
        assert report["files_registered"] is True
        assert report["registration_via"] == "409_probe"
        assert report["listing_ok"] is False
        assert ACTION_TRIGGER in report["suggested_actions"]
        assert report["missing_on_server"] == []
        assert client.trigger_calls == 1

    def test_probe_skipped_when_trigger_not_confirmed(self, tmp_path):
        """Revue des lots 1 à 4 : sans lancement demandé, pas de sonde
        (elle crée puis supprime une fiche sur le portail)."""
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=[f"f{i}.wav" for i in range(12)], flags={})
        client = _FakeRepairClient(etat="", files=[], fail_list=True, probe_result="registered")
        report = diagnose_and_repair_session(
            session, apply=True, client=client, allow_sync_meta=True)
        assert client.probe_calls == []
        assert client.trigger_calls == 0
        assert any("non faite" in n for n in report["notes"])

    def test_probe_absent_at_apply_does_not_trigger(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=[f"f{i}.wav" for i in range(6)], flags={})
        client = _FakeRepairClient(etat="", files=[], fail_list=True, probe_result="absent")
        report = diagnose_and_repair_session(
            session, apply=True, client=client,
            allow_trigger=True, confirm_trigger=True,
        )
        assert client.probe_calls
        assert client.trigger_calls == 0
        assert any("Reprends l'upload" in n for n in report["notes"])

    def test_empty_listing_409_probe_apply_trigger(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav", "c.wav"], flags={},
        )
        client = _FakeRepairClient(etat="", files=[], fail_list=True, probe_result="registered")
        report = diagnose_and_repair_session(
            session, apply=True, client=client,
            allow_trigger=True, confirm_trigger=True,
        )
        assert client.trigger_calls == 1
        assert "trigger_compute" in report["applied_actions"]
        assert "set_uploaded_true" not in report["applied_actions"]

    def test_finished_night_syncs_missing_serial_without_trigger(self, tmp_path):
        from repair import diagnose_and_repair_session, ACTION_SYNC_META, ACTION_TRIGGER
        from manifest import Manifest
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": True}, xlsx=True,
        )
        m = Manifest.load(session)
        m.set_meta(n_serie="669153")
        m.save(session)
        client = _FakeRepairClient(
            etat="TERMINE", files=["a.wav"],
            part_raw={"configuration": {}, "meteo": {}},
        )
        report = diagnose_and_repair_session(
            session, apply=True, client=client, allow_sync_meta=True,
        )
        assert ACTION_SYNC_META in report["suggested_actions"]
        assert ACTION_TRIGGER not in report["suggested_actions"]
        assert ACTION_SYNC_META in report["applied_actions"]
        assert client.trigger_calls == 0
        assert client.edit_calls
        assert client.part_raw["configuration"]["detecteur_enregistreur_serie"] == "669153"

    def test_refuse_set_uploaded_still_applies_sync(self, tmp_path):
        from repair import diagnose_and_repair_session
        from manifest import Manifest
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": False}, xlsx=True,
        )
        m = Manifest.load(session)
        m.set_meta(n_serie="669153")
        m.save(session)
        client = _FakeRepairClient(etat="TERMINE", files=["a.wav"], part_raw={})
        report = diagnose_and_repair_session(
            session, apply=True, client=client,
            allow_set_uploaded=False, allow_sync_meta=True,
        )
        assert "set_uploaded_true" not in report["applied_actions"]
        assert "sync_participation_meta" in report["applied_actions"]
        m2 = Manifest.load(session)
        assert m2.flags.get("uploaded") is False


class TestParticipationMetaDiff:
    def test_fill_missing_serial_and_keep_server_temps(self):
        from chiro_core import diff_participation_update
        patch = diff_participation_update(
            {
                "date_debut": datetime(2026, 8, 21, 20, 45),
                "meteo": {"temperature_debut": 20, "temperature_fin": 10},
                "configuration": {"detecteur_enregistreur_type": "Anabat Swift"},
            },
            {
                "date_debut": datetime(2026, 8, 21, 20, 39, 5),
                "date_fin": datetime(2026, 8, 22, 7, 41, 32),
                "_from_titley_dates": True,
                "meteo": {"temperature_debut": 19, "temperature_fin": 12},
                "configuration": {
                    "detecteur_enregistreur_type": "Anabat Swift",
                    "detecteur_enregistreur_serie": "669153",
                },
            },
        )
        assert "n° de série" in patch["changes"]
        assert "horaires d'enregistrement" in patch["changes"]
        assert patch["configuration"]["detecteur_enregistreur_serie"] == "669153"
        assert "meteo" not in patch

    def test_only_changes_keeps_serial_drops_dates(self):
        from chiro_core import diff_participation_update
        patch = diff_participation_update(
            {"configuration": {}, "meteo": {}},
            {
                "_from_titley_dates": True,
                "date_debut": datetime(2026, 8, 21, 20, 39, 5),
                "date_fin": datetime(2026, 8, 22, 7, 41, 32),
                "configuration": {"detecteur_enregistreur_serie": "669153"},
            },
            only_changes=["n° de série"],
        )
        assert patch["changes"] == ["n° de série"]
        assert "date_debut" not in patch
        assert patch["configuration"]["detecteur_enregistreur_serie"] == "669153"

    def test_meta_confirm_groups(self):
        from repair import meta_confirm_groups
        groups = meta_confirm_groups(
            ["horaires d'enregistrement", "n° de série", "T° début"]
        )
        titles = [g[0] for g in groups]
        assert "Horaires d'enregistrement" in titles
        assert "Températures" in titles
        assert "Matériel" in titles
        assert "Vent et couverture" not in titles

    def test_upload_sync_merges_server_meteo(self):
        from types import SimpleNamespace
        from pipeline import _sync_participation_fields

        class _Client:
            def __init__(self):
                self.edited = None

            def get_participation(self, pid):
                return SimpleNamespace(raw={
                    "meteo": {"temperature_debut": 20, "vent": "FAIBLE"},
                    "configuration": {"detecteur_enregistreur_type": "Anabat Swift"},
                })

            def edit_participation(self, pid, **kwargs):
                self.edited = kwargs

        client = _Client()
        _sync_participation_fields(client, "pid", {
            "meteo": {"temperature_debut": 16, "temperature_fin": 10},
            "configuration": {"detecteur_enregistreur_serie": "669153"},
        })
        assert client.edited["meteo"]["vent"] == "FAIBLE"
        assert client.edited["meteo"]["temperature_debut"] == 16
        assert client.edited["configuration"]["detecteur_enregistreur_type"] == "Anabat Swift"
        assert client.edited["configuration"]["detecteur_enregistreur_serie"] == "669153"

    @pytest.mark.parametrize("response", ["error", None])
    def test_upload_sync_does_not_patch_when_server_unreadable(self, response):
        from pipeline import _sync_participation_fields

        class Client:
            def get_participation(self, pid):
                if response == "error":
                    raise OSError("offline")
                return response

            def edit_participation(self, *args, **kwargs):
                raise AssertionError("PATCH must not run without server fields")

        with pytest.raises(RuntimeError, match="PATCH annulé"):
            _sync_participation_fields(Client(), "pid", {
                "configuration": {"detecteur_enregistreur_serie": "669153"},
            })

    def test_user_temps_overwrite_server(self):
        from chiro_core import diff_participation_update
        patch = diff_participation_update(
            {"meteo": {"temperature_debut": 19, "temperature_fin": 12}},
            {
                "_temperature_user_set": True,
                "meteo": {"temperature_debut": 16, "temperature_fin": 10},
            },
        )
        assert patch["meteo"]["temperature_debut"] == 16
        assert "T° début" in patch["changes"]

    def test_collect_titley_log(self, tmp_path):
        from shutil import copyfile
        from chiro_core import collect_local_participation_fields
        from manifest import Manifest
        src = _TITLEY_LOG
        if not src.is_file():
            pytest.skip("log Titley fixture absente")
        session = tmp_path / "sess"
        session.mkdir()
        copyfile(src, session / "log_2026-08-21.csv")
        m = Manifest.load_or_create(session)
        m.set_meta(n_serie="669178")
        m.save(session)
        local = collect_local_participation_fields(session)
        assert local["_from_titley_dates"] is True
        assert local["date_debut"] == datetime(2026, 8, 21, 20, 39, 5)
        assert local["meteo"]["temperature_debut"] == 19
        assert local["configuration"]["detecteur_enregistreur_serie"] == "669178"
        assert local["configuration"]["detecteur_enregistreur_type"] == "Anabat Swift"


class TestUploadAlreadyDone:
    def test_detects_eve_409_message(self):
        from vigiechiro_api import ApiError, is_upload_already_done_error
        err = ApiError(
            'HTTP 409 sur POST /fichiers : '
            '{"_errors":"upload is already done",'
            '"_status":"409 Conflict: upload is already done"}'
        )
        assert is_upload_already_done_error(err) is True
        assert is_upload_already_done_error(ApiError("HTTP 403 AccessDenied")) is False
        assert is_upload_already_done_error(ApiError("HTTP 422 invalid name")) is False

    def test_upload_wav_409_counts_as_done(self, tmp_path):
        from vigiechiro_api import VigieChiroClient, ApiError
        c = VigieChiroClient("A" * 32)

        def boom(method, path, **kw):
            raise ApiError(
                'HTTP 409 sur POST /fichiers : '
                '{"_errors":"upload is already done"}'
            )

        c._request = boom  # type: ignore[method-assign]
        wav = tmp_path / "Car430776-2026-Pass1-Z1-SMU03126_20260622_211316_000.wav"
        wav.write_bytes(b"RIFF....")
        r = c.upload_wav("pid", wav)
        assert r["already_done"] is True
        assert r["titre"] == wav.name

    def test_summarize_upload_step_mentions_already_registered(self):
        from pipeline import _summarize_step
        line = _summarize_step({
            "step": "upload_wavs",
            "uploaded": 361,
            "already_done_409": 361,
            "failed": [],
            "n_failed": 0,
        })
        assert "0 envoyés" in line
        assert "361 déjà enregistrés" in line
        assert "0 KO" in line
        skipped = _summarize_step({
            "step": "trigger_compute",
            "skipped": True,
            "reason": "3 échecs d'upload",
        })
        assert "non lancé" in skipped


class _FakeWin:
    def __init__(self, cls_name="CTkToplevel", *, state="normal",
                 exists=True, over=False, modal=False, viewable=None):
        self._state = state
        self._exists = exists
        self._over = over
        self._children = []
        self._chiro_modal = modal
        self._viewable = viewable
        self.deiconify_n = 0
        self.lift_n = 0
        self.grab_n = 0
        self.focus_n = 0
        self.topmost = []
        self.after_fns = []
        # Garde les méthodes : sous-classe nommée, pas une classe vide.
        self.__class__ = type(cls_name, (_FakeWin,), {})

    def winfo_children(self):
        return list(self._children)

    def winfo_exists(self):
        return self._exists

    def winfo_viewable(self):
        if self._viewable is not None:
            return bool(self._viewable)
        return self._exists and self._state == "normal"

    def state(self):
        return self._state

    def overrideredirect(self, v=None):
        if v is None:
            return self._over
        self._over = bool(v)

    def deiconify(self):
        self.deiconify_n += 1
        self._state = "normal"
        self._viewable = True

    def lift(self):
        self.lift_n += 1

    def grab_set(self):
        self.grab_n += 1

    def focus_force(self):
        self.focus_n += 1

    def attributes(self, key, val=None):
        self.topmost.append((key, val))

    def after(self, ms, fn):
        self.after_fns.append((ms, fn))
        return len(self.after_fns)

    def winfo_toplevel(self):
        return self


class TestShowDesktopRestore:
    def test_restores_iconic_modal_and_skips_tooltip(self):
        from gui_windowing import restore_transient_windows
        root = _FakeWin("CTk")
        modal = _FakeWin(state="iconic", modal=True)
        tip = _FakeWin("Toplevel", over=True)
        gone = _FakeWin(state="withdrawn", modal=True)
        root._children = [modal, tip, gone]
        n = restore_transient_windows(root)
        assert n == 1
        assert modal.deiconify_n == 1
        assert modal.grab_n == 1
        assert tip.deiconify_n == 0
        assert gone.deiconify_n == 0

    def test_install_idempotent(self):
        from gui_windowing import install_show_desktop_restore
        binds = []

        class Root:
            def bind(self, seq, fn, add=None):
                binds.append(seq)

            def winfo_children(self):
                return []

        r = Root()
        install_show_desktop_restore(r)
        install_show_desktop_restore(r)
        assert binds.count("<Map>") == 1
        assert binds.count("<FocusIn>") == 1

    def test_bind_modal_marks_and_hooks_root(self):
        from gui_windowing import bind_modal

        class Master:
            def __init__(self):
                self.binds = []

            def bind(self, seq, fn, add=None):
                self.binds.append(seq)

            def winfo_toplevel(self):
                return self

            def winfo_children(self):
                return []

        class Dlg:
            def __init__(self):
                self.trans = None
                self.after_calls = []

            def transient(self, m):
                self.trans = m

            def grab_set(self):
                self.grabbed = True

            def after(self, ms, fn):
                self.after_calls.append((ms, fn))
                fn()
                return 1

        m, d = Master(), Dlg()
        bind_modal(d, m)
        assert d._chiro_modal is True
        assert d.trans is m
        assert getattr(d, "grabbed", False) is True
        assert "<Map>" in m.binds

    def test_watch_restores_hidden_modal_when_root_visible(self):
        from gui_windowing import watch_hidden_modals
        root = _FakeWin("CTk")
        modal = _FakeWin(state="iconic", modal=True)
        root._children = [modal]
        assert watch_hidden_modals(root) is True
        assert modal.deiconify_n == 1
        assert modal.grab_n == 1

    def test_watch_skips_when_root_hidden(self):
        from gui_windowing import watch_hidden_modals
        root = _FakeWin("CTk", state="iconic")
        modal = _FakeWin(state="iconic", modal=True)
        root._children = [modal]
        assert watch_hidden_modals(root) is False
        assert modal.deiconify_n == 0

    def test_promote_swallows_missing_hwnd(self):
        from gui_windowing import promote_to_taskbar
        assert promote_to_taskbar(object()) is False


# =========================================================================
# point_selection + chirosurf_nights (SPEC v0.6 / issue #3)
# =========================================================================

class TestPointSelection:
    def test_haversine_and_radius(self):
        from point_selection import haversine_km, filter_points_within_radius
        # ~111 km per degree latitude
        d = haversine_km(45.0, 5.0, 45.01, 5.0)
        assert 0.5 < d < 2.0
        pts = [{"lat": 45.0, "lon": 5.0}, {"lat": 46.0, "lon": 5.0}]
        near = filter_points_within_radius(
            pts, center_lat=45.0, center_lon=5.0, radius_km=5)
        assert len(near) == 1
        assert near[0]["_distance_km"] < 1

    def test_resolve_focus_manifest_first(self):
        from point_selection import resolve_focus_coords, PointSelection
        meta = {
            "n_site_tadarida": "381009",
            "n_point_fixe": "Z1",
            "point_lat": 45.123,
            "point_lon": 5.678,
        }
        r = resolve_focus_coords(manifest_meta=meta)
        assert r is not None
        lat, lon, label = r
        assert abs(lat - 45.123) < 1e-9
        assert "Z1" in label

        ps = PointSelection(site_numero="1", point_code="z2",
                            lat=1.0, lon=2.0, provenance="other")
        m = ps.to_manifest_meta()
        assert m["n_site_tadarida"] == "000001"
        assert m["n_point_fixe"] == "Z2"
        assert m["point_lat"] == 1.0
        assert "autre" in ps.label_humain.lower() or "obs" in ps.label_humain.lower()

    def test_format_label_human_first(self):
        from point_selection import format_point_label
        lbl = format_point_label("381009", "Z1", commune="Vif")
        assert lbl.startswith("Vif")
        assert "Z1" in lbl
        assert "381009" in lbl


class TestChiroSurfNights:
    def test_split_biological_nights_issue3(self):
        """Fixtures issue #3 : 8000 + 7839 = multi."""
        from chirosurf_nights import (
            read_csv, split_rows_by_biological_night,
        )
        sample = _issue3_sample("multi_nuits-observations.csv")
        if not sample.is_file():
            pytest.skip("samples issue #3 absents")
        headers, rows = read_csv(sample)
        slices = split_rows_by_biological_night(headers, rows)
        assert len(slices) == 2
        assert slices[0].n_contacts == 8000
        assert slices[1].n_contacts == 7839
        assert slices[0].night_date.isoformat() == "2026-07-28"
        assert slices[1].night_date.isoformat() == "2026-07-29"

    def test_naming_d11(self):
        from chirosurf_nights import raw_csv_name, vu_csv_name, origin_stem_from_xlsx_name
        stem = origin_stem_from_xlsx_name(
            "444976eda-participation-6a70-observations.xlsx")
        assert "observations" in stem
        assert raw_csv_name(1, stem) == f"Nuit1_{stem}.csv"
        assert vu_csv_name(1, stem) == f"Nuit1_{stem}_Vu.csv"

    def test_prepare_writes_lazy(self, tmp_path):
        from chirosurf_nights import (
            prepare_chirosurf_nights, list_chirosurf_nights,
        )
        # build mini multi-night xlsx-like via csv then openpyxl path needs xlsx
        # use write_csv + rows_from path via prepare expecting xlsx — write xlsx
        import openpyxl
        session = tmp_path / "sess"
        session.mkdir()
        xlsx = session / "participation-abc-observations.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                    "observateur_taxon", "observateur_probabilite",
                    "temps_debut", "temps_fin", "frequence_mediane",
                    "tadarida_taxon_autre", "validateur_taxon",
                    "validateur_probabilite"])
        # night 1 evening + night 1 morning after midnight
        ws.append(["Car381009-2026-Pass1-Z1-SMU_20260728_220000_000",
                    "Pippip", 0.9, "", "", 0, 1, 40, "", "", ""])
        ws.append(["Car381009-2026-Pass1-Z1-SMU_20260729_020000_000",
                    "Pippip", 0.8, "", "", 0, 1, 40, "", "", ""])
        # night 2
        ws.append(["Car381009-2026-Pass1-Z1-SMU_20260729_220000_000",
                    "Barbar", 0.95, "", "", 0, 1, 30, "", "", ""])
        wb.save(xlsx)

        nights = prepare_chirosurf_nights(session, xlsx)
        assert len(nights) == 2
        assert nights[0].has_raw and nights[0].raw_path.is_file()
        assert nights[0].n_contacts == 2
        assert nights[1].n_contacts == 1
        assert (session / "chirosurf").is_dir()
        # second call does not require force
        nights2 = list_chirosurf_nights(session)
        assert len(nights2) == 2

    def test_biological_night_cuts_at_noon(self):
        from chirosurf_nights import biological_night_key
        assert biological_night_key(
            "Car381009-2026-Pass1-Z1-X_20260717_015900_000.wav") == "2026-07-16"
        assert biological_night_key(
            "Car381009-2026-Pass1-Z1-X_20260717_115959_000.wav") == "2026-07-16"
        assert biological_night_key(
            "Car381009-2026-Pass1-Z1-X_20260717_120000_000.wav") == "2026-07-17"
        assert biological_night_key(
            "Car381009-2026-Pass1-Z1-X_20260716_210000_000.wav") == "2026-07-16"

    def test_overnight_spanning_midnight_is_one_night(self):
        """Une pose 21h → 6h = une nuit bio, pas deux dates calendaires."""
        from chirosurf_nights import split_rows_by_biological_night
        headers = ["nom du fichier", "tadarida_taxon"]
        rows = [
            ["Car381009-2026-Pass1-Z1-X_20260716_210000_000", "Pippip"],
            ["Car381009-2026-Pass1-Z1-X_20260717_000000_000", "Pippip"],
            ["Car381009-2026-Pass1-Z1-X_20260717_063000_000", "Pippip"],
        ]
        slices = split_rows_by_biological_night(headers, rows)
        assert len(slices) == 1
        assert slices[0].n_contacts == 3
        assert slices[0].night_date.isoformat() == "2026-07-16"

    def test_overnight_trailing_junk_still_one_night(self):
        """Tableur xlsx : espace / suffixe ne doit plus tomber en date calendaire."""
        from chirosurf_nights import split_rows_by_biological_night
        headers = ["nom du fichier"]
        rows = [
            ["Car381009-2026-Pass1-Z1-X_20260716_210000_000.wav "],
            ["Car381009-2026-Pass1-Z1-X_20260717_020000_000 extra"],
        ]
        slices = split_rows_by_biological_night(headers, rows)
        assert len(slices) == 1
        assert slices[0].night_date.isoformat() == "2026-07-16"

    def test_unknown_filename_does_not_add_a_night(self):
        from chirosurf_nights import split_rows_by_biological_night
        headers = ["nom du fichier"]
        rows = [
            ["Car381009-2026-Pass1-Z1-X_20260716_210000_000"],
            ["sans_horodatage"],
        ]
        slices = split_rows_by_biological_night(headers, rows)
        assert len(slices) == 1
        assert slices[0].n_contacts == 2

    def test_titley_overnight_is_one_night(self):
        from chirosurf_nights import biological_night_key
        assert biological_night_key("2026-07-16 21-00-00.wav") == "2026-07-16"
        assert biological_night_key("2026-07-17 06-30-00.wav") == "2026-07-16"
        assert biological_night_key("2026-07-17_06-30-00.wav") == "2026-07-16"

    def test_synthesis_night_menu_and_resolve(self):
        from chirosurf_nights import (
            read_csv, split_rows_by_biological_night,
            synthesis_night_menu, resolve_synthesis_table,
        )
        sample = _issue3_sample("multi_nuits-observations.csv")
        if not sample.is_file():
            pytest.skip("samples issue #3 absents")
        headers, rows = read_csv(sample)
        slices = split_rows_by_biological_night(headers, rows)
        menu = synthesis_night_menu(slices, vu_indexes={1})
        keys = [k for k, _l in menu]
        assert keys[0] == 0
        assert 1 in keys and 2 in keys
        assert any("_Vu" in lab for k, lab in menu if k == 1)
        h1, r1, src1, mixed1 = resolve_synthesis_table(
            headers, rows, night_index=1)
        assert not mixed1
        assert len(r1) == 8000
        assert "Nuit 1" in src1
        h0, r0, src0, mixed0 = resolve_synthesis_table(
            headers, rows, night_index=0)
        assert mixed0
        assert len(r0) == 15839

    def test_load_observation_csv_rejects_missing_headers(self, tmp_path):
        from chirosurf_nights import (
            ObservationTableError, load_observation_csv, missing_observation_headers,
        )
        p = tmp_path / "Nuit_1-observations_Vu.csv"
        p.write_text("foo;bar\n1;2\n", encoding="utf-8")
        miss = missing_observation_headers(["foo", "bar"], require_proba=True)
        assert "tadarida_taxon" in miss
        assert "tadarida_probabilite" in miss
        try:
            load_observation_csv(p)
            assert False, "aurait du lever"
        except ObservationTableError as e:
            msg = str(e)
            assert "Nuit_1-observations_Vu.csv" in msg
            assert "colonnes manquantes" in msg

    def test_load_observation_csv_rejects_empty(self, tmp_path):
        from chirosurf_nights import ObservationTableError, load_observation_csv
        p = tmp_path / "vide_Vu.csv"
        p.write_text("", encoding="utf-8")
        try:
            load_observation_csv(p)
            assert False, "aurait du lever"
        except ObservationTableError as e:
            assert "vide_Vu.csv" in str(e)

    def test_resolve_falls_back_message_on_bad_vu(self, tmp_path):
        from chirosurf_nights import (
            ObservationTableError, resolve_synthesis_table,
        )
        headers = ["nom du fichier", "tadarida_taxon", "observateur_taxon",
                   "tadarida_probabilite"]
        rows = [["Car212097-2026-Pass1-Z1-X_20260821_210000.wav",
                 "Pippip", "", "0.9"]]
        bad = tmp_path / "Nuit_1-observations_Vu.csv"
        bad.write_text("pas;les;bonnes;colonnes\n1;2;3;4\n", encoding="utf-8")
        try:
            resolve_synthesis_table(
                headers, rows, night_index=1, vu_path=bad)
            assert False, "aurait du lever"
        except ObservationTableError as e:
            assert "Nuit_1-observations_Vu.csv" in str(e)
        h, r, src, mixed = resolve_synthesis_table(
            headers, rows, night_index=1, vu_path=None)
        assert r == rows
        assert mixed is False

    def test_parse_names_d11_and_issue3(self):
        from chirosurf_nights import parse_chirosurf_csv_name
        assert parse_chirosurf_csv_name(
            "Nuit1_participation-6a5f2ea5178f3d99b4025b84-observations.csv"
        ) == (1, False, "participation-6a5f2ea5178f3d99b4025b84-observations")
        assert parse_chirosurf_csv_name(
            "Nuit1_participation-abc-observations_Vu.csv"
        )[1] is True
        parsed = parse_chirosurf_csv_name(
            "Nuit_1_444976-participation-abc-observations_Vu.csv")
        assert parsed is not None
        assert parsed[0] == 1 and parsed[1] is True
        assert "participation" in parsed[2]
        assert parse_chirosurf_csv_name("Nuit_1-observations_Vu.csv") == (
            1, True, "observations")
        assert parse_chirosurf_csv_name("Nuit_2-observations.csv") == (
            2, False, "observations")
        orphan = parse_chirosurf_csv_name("manuel_Vu.csv")
        assert orphan is not None and orphan[0] is None and orphan[1] is True
        assert parse_chirosurf_csv_name("random.csv") is None

    def test_list_recognizes_issue3_nuit_underscore(self, tmp_path):
        """Issue #7 : ``Nuit_1-observations_Vu.csv`` (fixtures #3) est vu."""
        from shutil import copy2
        from chirosurf_nights import list_chirosurf_nights
        sample = _issue3_sample("Nuit_1-observations_Vu.csv")
        if not sample.is_file():
            pytest.skip("samples issue #3 absents")
        cs = tmp_path / "sess" / "chirosurf"
        cs.mkdir(parents=True)
        copy2(sample, cs / sample.name)
        nights = list_chirosurf_nights(tmp_path / "sess")
        assert len(nights) == 1
        assert nights[0].night_index == 1
        assert nights[0].has_vu
        assert nights[0].vu_path.name == sample.name

    def test_prepare_sees_external_vu(self, tmp_path):
        from shutil import copy2
        from chirosurf_nights import prepare_chirosurf_nights
        import openpyxl
        session = tmp_path / "sess"
        session.mkdir()
        xlsx = session / "participation-abc-observations.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                    "observateur_taxon", "observateur_probabilite",
                    "temps_debut", "temps_fin", "frequence_mediane",
                    "tadarida_taxon_autre", "validateur_taxon",
                    "validateur_probabilite"])
        ws.append(["Car381009-2026-Pass1-Z1-SMU_20260728_220000_000",
                    "Pippip", 0.9, "", "", 0, 1, 40, "", "", ""])
        wb.save(xlsx)
        sample = _issue3_sample("Nuit_1-observations_Vu.csv")
        if not sample.is_file():
            pytest.skip("samples issue #3 absents")
        cs = session / "chirosurf"
        cs.mkdir()
        copy2(sample, cs / "Nuit_1-observations_Vu.csv")
        nights = prepare_chirosurf_nights(session, xlsx)
        assert len(nights) == 1
        assert nights[0].has_vu
        assert nights[0].has_raw

    def test_vu_in_data_k_is_listed_and_harvested(self, tmp_path):
        from chirosurf_nights import (
            list_chirosurf_nights, harvest_vu_sidecars, write_csv,
        )
        session = tmp_path / "sess"
        dk = session / "Data_k"
        dk.mkdir(parents=True)
        headers = ["nom du fichier", "tadarida_taxon"]
        rows = [["Car381009-2026-Pass1-Z1-X_20260728_220000_000", "Pippip"]]
        write_csv(dk / "Nuit_1-observations_Vu.csv", headers, rows)
        nights = list_chirosurf_nights(session)
        assert len(nights) == 1
        assert nights[0].has_vu
        copied = harvest_vu_sidecars(session)
        assert copied
        assert (session / "chirosurf" / "Nuit_1-observations_Vu.csv").is_file()

    def test_launch_stages_csv_next_to_wav(self, tmp_path):
        from chirosurf_nights import (
            write_csv, prepare_chirosurf_launch, find_session_audio_dir,
            count_audio_files,
        )
        session = tmp_path / "sess"
        cs = session / "chirosurf"
        dk = session / "Data_k"
        cs.mkdir(parents=True)
        dk.mkdir()
        (dk / "seg.wav").write_bytes(b"RIFF")
        csv_path = write_csv(
            cs / "Nuit1_participation-abc-observations.csv",
            ["nom du fichier"], [["f.wav"]],
        )
        assert find_session_audio_dir(session) == dk
        assert count_audio_files(dk) == 1
        dest = prepare_chirosurf_launch(session, csv_path)
        assert dest.parent == dk
        assert dest.is_file()
        assert dest.name == csv_path.name

    def test_launch_without_wav_raises(self, tmp_path):
        from chirosurf_nights import write_csv, prepare_chirosurf_launch, \
            ChiroSurfLaunchError
        session = tmp_path / "sess"
        cs = session / "chirosurf"
        cs.mkdir(parents=True)
        csv_path = write_csv(cs / "Nuit1_x.csv", ["h"], [["a"]])
        with pytest.raises(ChiroSurfLaunchError, match="WAV"):
            prepare_chirosurf_launch(session, csv_path)

    def test_audio_dir_prefers_data_k(self, tmp_path):
        from chirosurf_nights import find_session_audio_dir
        session = tmp_path / "sess"
        data = session / "Data"
        dk = session / "Data_k"
        data.mkdir(parents=True)
        dk.mkdir()
        (data / "old.wav").write_bytes(b"x")
        (dk / "te.wav").write_bytes(b"y")
        assert find_session_audio_dir(session) == dk


class TestMnhnSynthesis:
    """Relecture du _Vu : bandes de confiance Tadarida et seuil couvrant 75 % du pool."""

    HEADERS = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
               "observateur_taxon"]

    def _rows(self, specs):
        # specs: (file, tad, proba, obs)
        return [list(s) for s in specs]

    def _by(self, res):
        return {s["taxon"]: s for s in res["species"]}

    def test_proba_bin_edges(self):
        from synthesis import mnhn_proba_bin
        assert mnhn_proba_bin(None) is None
        assert mnhn_proba_bin("") is None
        assert mnhn_proba_bin("x") is None
        assert mnhn_proba_bin(-0.1) is None
        assert mnhn_proba_bin(float("nan")) is None
        assert mnhn_proba_bin(float("inf")) is None
        assert mnhn_proba_bin(0) == 0
        assert mnhn_proba_bin(0.0) == 0
        assert mnhn_proba_bin(0.099) == 0
        assert mnhn_proba_bin(0.1) == 1
        assert mnhn_proba_bin(0.8) == 8
        assert mnhn_proba_bin(0.89) == 8
        assert mnhn_proba_bin(0.9) == 9
        assert mnhn_proba_bin(0.999) == 9
        assert mnhn_proba_bin(1.0) == 9
        assert mnhn_proba_bin("0.85") == 8
        assert mnhn_proba_bin("0,85") == 8

    def test_invalid_proba_counted(self):
        from synthesis import compute_mnhn_synthesis
        rows = [
            ["a", "Pippip", "abc", "Pippip"],
            ["b", "Pippip", "0.99", "Pippip"],
            ["c", "Pippip", "0.99", ""],
        ]
        res = compute_mnhn_synthesis(self.HEADERS, rows)
        assert res["n_proba_invalides"] == 1
        assert self._by(res)["Pippip"]["n_pool"] == 2

    def test_f75_graph_102(self):
        from synthesis import mnhn_f75
        # 71 en 0.9, 7 en 0.8, 24 plus bas → cumul 0.9=71/102 < 75 %, 0.8=78/102.
        bins = [0] * 10
        bins[9] = 71
        bins[8] = 7
        bins[4] = 24
        assert mnhn_f75(bins) == 8
        assert mnhn_f75([0] * 10) is None

    def test_graph_only_09_vs_reached_08(self):
        from synthesis import compute_mnhn_synthesis
        rows = ([["a", "Nyclei", 0.95, "Nyclei"]]
                + [["a", "Nyclei", 0.95, ""] for _ in range(70)]
                + [["a", "Nyclei", 0.85, ""] for _ in range(7)]
                + [["a", "Nyclei", 0.40, ""] for _ in range(24)])
        res = compute_mnhn_synthesis(self.HEADERS, rows)
        sp = self._by(res)["Nyclei"]
        assert sp["n_pool"] == 102
        assert sp["f75"] == 0.8
        assert sp["reached_75"] is False
        assert sp["n_contacts"] == 71

        # rows[0] = 0.95 validé ; rows[1..70] = 0.95 ; rows[71..77] = 0.85
        rows[71][3] = "Nyclei"
        res = compute_mnhn_synthesis(self.HEADERS, rows)
        sp = self._by(res)["Nyclei"]
        assert sp["reached_75"] is True
        assert sp["n_contacts"] == 102

    def test_skip_f75_band_counts_union_not_all(self):
        """D04 conservative : bande F75 sautée → pas ALL, union des bandes."""
        from synthesis import compute_mnhn_synthesis
        rows = ([["f", "Pippip", 0.95, "Pippip"] for _ in range(70)]
                + [["f", "Pippip", 0.85, ""] for _ in range(10)]
                + [["f", "Pippip", 0.75, "Pippip"] for _ in range(20)])
        # Forcer une seule validation en 0.9 et une en 0.7.
        for i, r in enumerate(rows):
            if i not in (0, 80):
                r[3] = ""
        res = compute_mnhn_synthesis(self.HEADERS, rows)
        sp = self._by(res)["Pippip"]
        assert sp["n_pool"] == 100
        assert sp["f75"] == 0.8
        assert sp["reached_75"] is False
        assert sp["n_contacts"] == 90  # 70 + 20, pas les 10 de 0.8

    def test_correction_forced_add_and_observer_only(self):
        from synthesis import compute_mnhn_synthesis
        rows = [
            ["a", "Eptser", 0.98, "MyoGT"],   # correction, MyoGT sans pool
            ["b", "Eptser", 0.95, "Eptser"],  # concordant 0.9
            ["c", "Eptser", 0.95, ""],
            ["d", "Eptser", 0.40, ""],
            ["e", "Pippip", 0.99, "Nyclei"],  # correction vers Nyclei
            ["f", "Nyclei", 0.99, "Nyclei"],  # pool Nyclei, bande 0.9
            ["g", "Nyclei", 0.99, ""],
            ["h", "Nyclei", 0.20, ""],
        ]
        res = compute_mnhn_synthesis(self.HEADERS, rows)
        by = self._by(res)
        assert "Eptser" in by
        # Eptser pool = 3 (b,c,d) ; correction a sortie. F75 : 2/3 en 0.9 < 75 %,
        # 2/3 encore à 0.8... 2/3=66.7%, ALL at bin 0.2 (d). Val bin 9 only.
        assert by["Eptser"]["n_pool"] == 3
        assert by["Eptser"]["reached_75"] is False
        assert by["Eptser"]["n_contacts"] == 2  # bande 0.9 : b+c
        assert by["MyoGT"]["n_contacts"] == 1
        assert by["MyoGT"]["n_pool"] == 0
        assert by["MyoGT"]["n_forced"] == 1
        # Nyclei : pool 2 (f,g ; h in 0.2). e est forcé. val 0.9.
        # cum 0.9 = 2/3 < 75 % → 2 + 1 forcé = 3 si not reached.
        assert by["Nyclei"]["n_pool"] == 3
        assert by["Nyclei"]["n_forced"] == 1
        # 2 en 0.9, 1 en 0.2. F75 = 0.2 (cum 0.9=2/3 < 75 %, 0.2=3/3).
        # val_bins={9}, F75=2 → pas atteint → 2 + 1 forcé = 3
        assert by["Nyclei"]["reached_75"] is False
        assert by["Nyclei"]["n_contacts"] == 3

    def test_unsampled_species_dropped(self):
        from synthesis import compute_mnhn_synthesis
        rows = [
            ["a", "Pippip", 0.99, "Pippip"],
            ["b", "noise", 0.9, ""],
            ["c", "Leppun", 0.8, ""],
        ]
        res = compute_mnhn_synthesis(self.HEADERS, rows)
        assert {s["taxon"] for s in res["species"]} == {"Pippip"}
        assert res["method"] == "mnhn"

    def test_chiros_only_and_sur_probable(self):
        from synthesis import compute_mnhn_synthesis
        rows = [
            ["a", "Pippip", 0.99, "Pippip"],
            ["b", "noise", 0.2, "noise"],
        ]
        res = compute_mnhn_synthesis(self.HEADERS, rows, chiros_only=True)
        assert {s["taxon"] for s in res["species"]} == {"Pippip"}

    def test_iter_contacts_matches_n_contacts(self):
        from synthesis import compute_mnhn_synthesis, iter_mnhn_contacts
        rows = ([["a", "Nyclei", 0.95, "Nyclei"]]
                + [["a", "Nyclei", 0.95, ""] for _ in range(70)]
                + [["a", "Nyclei", 0.85, ""] for _ in range(7)]
                + [["a", "Nyclei", 0.40, ""] for _ in range(24)])
        syn = compute_mnhn_synthesis(self.HEADERS, rows)
        yielded = list(iter_mnhn_contacts(self.HEADERS, rows))
        assert len(yielded) == syn["total_contacts"] == 71
        rows[71][3] = "Nyclei"
        syn = compute_mnhn_synthesis(self.HEADERS, rows)
        yielded = list(iter_mnhn_contacts(self.HEADERS, rows))
        assert len(yielded) == syn["total_contacts"] == 102

    def test_does_not_break_validated_only_contract(self):
        from chirosurf_nights import read_csv
        from synthesis import compute_night_synthesis, compute_mnhn_synthesis
        sample = _issue3_sample("Nuit_1-observations_Vu.csv")
        if not sample.is_file():
            import pytest
            pytest.skip("samples issue #3 absents")
        headers, rows = read_csv(sample)
        s_vo = compute_night_synthesis(headers, rows, validated_only=True)
        assert s_vo["total_contacts"] == 16
        m = compute_mnhn_synthesis(headers, rows)
        assert m["validated_contacts"] == 16
        by = self._by(m)
        assert by["Pippip"]["n_pool"] == 184
        assert by["Pippip"]["reached_75"] is True
        assert by["Pippip"]["n_contacts"] == 184
        assert by["Pipkuh"]["n_pool"] == 106
        assert by["Pipkuh"]["f75"] == 0.6
        assert by["Pipkuh"]["reached_75"] is False
        assert by["Pipkuh"]["n_contacts"] == 73
        assert by["Barbar"]["n_pool"] == 6
        assert by["Barbar"]["reached_75"] is True
        assert by["Barbar"]["n_contacts"] == 6
        assert by["Nyclei"]["n_pool"] == 42
        assert by["Nyclei"]["reached_75"] is False
        assert by["Nyclei"]["n_contacts"] == 9
        assert by["Pleaur"]["n_contacts"] == 1
        assert by["MyoGT"]["n_contacts"] == 1
        assert by["MyoGT"]["n_pool"] == 0
        assert "noise" not in by
        assert m["total_contacts"] > 16
        assert m["total_contacts"] < 8000

    def test_merge_nights_sums(self):
        from synthesis import compute_mnhn_synthesis, merge_night_syntheses
        a = compute_mnhn_synthesis(self.HEADERS, [
            ["a", "Pippip", 0.99, "Pippip"],
        ])
        b = compute_mnhn_synthesis(self.HEADERS, [
            ["b", "Pippip", 0.99, "Pippip"],
            ["c", "Barbar", 0.99, "Barbar"],
        ])
        m = merge_night_syntheses([a, b])
        by = self._by(m)
        assert by["Pippip"]["n_contacts"] == a["species"][0]["n_contacts"] + 1
        assert by["Barbar"]["n_valides"] == 1
        assert by["Pippip"]["reached_75"] is False  # cumul : pas de F75


class TestSynthesisMinProba:
    def test_min_proba_keeps_validated(self):
        from synthesis import compute_night_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                    "observateur_taxon"]
        rows = [
            ["a", "Pippip", "0.9", ""],
            ["b", "Pippip", "0.2", ""],
            ["c", "Barbar", "0.1", "Barbar"],  # validé malgré faible proba
        ]
        res = compute_night_synthesis(headers, rows, min_tadarida_proba=0.5)
        by = {s["taxon"]: s for s in res["species"]}
        assert by["Pippip"]["n_contacts"] == 1
        assert by["Barbar"]["n_contacts"] == 1
        assert res["total_contacts"] == 2


class TestTitleyLog:
    def test_real_log(self):
        from chiro_core import parse_titley_log
        path = _TITLEY_LOG
        info = parse_titley_log(path)
        assert info.device_model == "Anabat Swift"
        assert info.device_id == "669178"
        assert info.start_dt == datetime(2026, 8, 21, 20, 39, 5)
        assert info.end_dt == datetime(2026, 8, 22, 7, 41, 32)
        assert (info.temp_start, info.temp_end) == (19.0, 12.5)
        assert (info.night_start_hm, info.night_end_hm) == ("20:39", "7:41")
        assert info.n_files == 238

    def test_midnight_and_last_pair(self, tmp_path):
        from chiro_core import parse_titley_log
        path = tmp_path / "log.csv"
        path.write_text(
            ",INFO,Power on reset\n"
            "18:00:00,DATE,2026-08-21\n"
            "18:00:00,TIME,18:00:00 +2:00\n"
            "18:00:00,INFO,Anabat Ranger\n"
            "18:00:00,INFO,Recording start\n"
            "18:01:00,INFO,Recording stop\n"
            "20:00:00,TEMP,39\n"
            "23:59:00,POWER,on\n"
            "23:59:00,TEMP,19\n"
            "23:59:05,INFO,Recording start\n"
            "0:01:00,TEMP,12.5\n"
            "0:02:00,INFO,Recording stop\n"
            "11:00:00,TEMP,38\n", encoding="utf-8")
        info = parse_titley_log(path)
        assert info.start_dt == datetime(2026, 8, 21, 23, 59, 5)
        assert info.end_dt == datetime(2026, 8, 22, 0, 2)
        assert (info.temp_start, info.temp_end) == (19, 12.5)

    def test_schedule_fallback_and_discovery(self, tmp_path):
        from chiro_core import parse_titley_log, find_titley_log
        fake = tmp_path / "log_observations.csv"
        fake.write_text("time,EVENT,value\n12:00:00,TEMP,38\n", encoding="utf-8")
        assert parse_titley_log(fake) is None
        assert find_titley_log(tmp_path) is None
        data = tmp_path / "Data"
        data.mkdir()
        path = data / "log_2026-08-21.CSV"
        path.write_text(
            "20:39:00,DATE,2026-08-21\n"
            "20:39:00,POWER,on\n"
            "20:39:00,INFO,Anabat Scout\n"
            "20:39:00,INFO,night mode start 20:39 end 7:41\n"
            "20:39:00,TEMP,19\n"
            "23:00:00,FILE,test.wav\n"
            "7:40:00,TEMP,12.5\n"
            "11:41:00,POWER,on\n"
            "11:41:00,TEMP,38\n"
            "11:41:00,INFO,night mode start 20:37 end 7:43\n", encoding="utf-8")
        info = parse_titley_log(path)
        assert info.start_dt == datetime(2026, 8, 21, 20, 39)
        assert info.end_dt == datetime(2026, 8, 22, 7, 41)
        assert (info.temp_start, info.temp_end) == (19, 12.5)
        assert find_titley_log(tmp_path) == path
        processed = tmp_path / "Data_k"
        processed.mkdir()
        assert find_titley_log(processed) == path

    def test_configuration_serial_without_gui(self):
        from chiro_core import build_participation_configuration
        result = build_participation_configuration("Anabat Swift", "669153")
        assert result == {"detecteur_enregistreur_type": "Anabat Swift",
                          "detecteur_enregistreur_serie": "669153"}
        assert "detecteur_enregistreur_serie" not in build_participation_configuration("Anabat Ranger")
        result = build_participation_configuration("Anabat Swift", "669153", "Autre", 0, "Autre", 2)
        assert result["micro0_hauteur"] == "0"
        assert result["micro1_modele"] == "Autre"
        assert result["micro1_hauteur"] == "2"

    def test_user_temps_not_overwritten_by_summary(self):
        from chiro_core import (
            overlay_participation_cache, temperatures_are_user_set,
            coerce_participation_payload,
        )
        assert temperatures_are_user_set(19, 12, 16, 10) is True
        assert temperatures_are_user_set(19, 12, 19, 12) is False
        assert temperatures_are_user_set(19, 12, None, 12) is True
        pre = {
            "_dates_from_titley": True,
            "date_debut": datetime(2026, 8, 21, 20, 39, 5),
            "date_fin": datetime(2026, 8, 22, 7, 41, 32),
            "temperature_debut": 19,
            "temperature_fin": 12,
        }
        overlay_participation_cache(pre, {
            "date_debut": "2026-08-20T19:00:00",
            "temperature_debut": 16,
            "temperature_fin": 10,
            "temperature_user_set": True,
        })
        assert pre["temperature_debut"] == 16
        assert pre["temperature_fin"] == 10
        assert pre["date_debut"] == datetime(2026, 8, 21, 20, 39, 5)
        pre2 = {"temperature_debut": 19, "temperature_fin": 12,
                "_dates_from_titley": True}
        overlay_participation_cache(pre2, {
            "temperature_fin": 38, "temperature_user_set": False,
        })
        assert pre2["temperature_fin"] == 12
        payload = coerce_participation_payload({
            "date_debut": "2026-08-21T20:39:05",
            "date_fin": "2026-08-22T07:41:32",
            "temperature_debut": 16,
            "temperature_fin": 10,
            "detecteur_enregistreur_type": "Anabat Swift",
            "detecteur_enregistreur_serie": "669153",
            "micro0_modele": "Anabat",
            "micro0_hauteur": "2",
        })
        assert payload["meteo"] == {"temperature_debut": 16, "temperature_fin": 10}
        assert payload["configuration"]["detecteur_enregistreur_serie"] == "669153"
        assert payload["configuration"]["micro0_modele"] == "Anabat"
        nested = coerce_participation_payload({
            "date_debut": datetime(2026, 8, 21, 20, 39, 5),
            "meteo": {"temperature_debut": 16, "temperature_fin": 10},
            "configuration": {"detecteur_enregistreur_type": "Anabat Swift",
                              "detecteur_enregistreur_serie": "669153"},
        })
        assert nested["meteo"]["temperature_debut"] == 16
        assert nested["configuration"]["detecteur_enregistreur_serie"] == "669153"

    def test_resolve_upload_payload_uses_manifest(self):
        from pipeline import _resolve_upload_payload
        pp = _resolve_upload_payload(None, {
            "participation_payload": {
                "temperature_debut": 16,
                "temperature_fin": 10,
                "detecteur_enregistreur_type": "Anabat Swift",
                "detecteur_enregistreur_serie": "669153",
            }
        })
        assert pp["meteo"]["temperature_debut"] == 16
        assert pp["configuration"]["detecteur_enregistreur_serie"] == "669153"
        live = _resolve_upload_payload({
            "meteo": {"temperature_debut": 18, "temperature_fin": 11},
            "configuration": {"detecteur_enregistreur_type": "Anabat Ranger"},
            "date_debut": datetime(2026, 8, 21, 20, 0),
        }, {"participation_payload": {"temperature_debut": 1}})
        assert live["meteo"]["temperature_debut"] == 18

    def test_prefill_titley_over_summary_and_cached_dates(self, tmp_path):
        import json
        import shutil
        from chiro_core import collect_wizard_prefill
        shutil.copyfile(_TITLEY_LOG, tmp_path / "log_2026-08-21.csv")
        (tmp_path / "_session_manifest.json").write_text(json.dumps({
            "schema_version": 1,
            "meta": {
                "participation_payload": {
                    "date_debut": "2026-08-20T19:00:00",
                    "temperature_fin": 16,
                    "temperature_user_set": True,
                }
            },
            "actions": [],
            "flags": {},
        }), encoding="utf-8")
        dk = tmp_path / "Data_k"
        dk.mkdir()
        for i in range(30):
            (dk / f"dummy_{i}.wav").write_bytes(b"")

        pre = collect_wizard_prefill(tmp_path)
        assert pre["date_debut"] == datetime(2026, 8, 21, 20, 39, 5)
        assert pre["date_fin"] == datetime(2026, 8, 22, 7, 41, 32)
        assert pre["temperature_fin"] == 16
        assert pre["detecteur_enregistreur_type"] == "Anabat Swift"
        assert "micro0_modele" not in pre
        assert pre.get("_wav_listed") is False
        assert not pre.get("_dates_from_wav")

    def test_prefill_titley_does_not_list_wavs(self, tmp_path, monkeypatch):
        import shutil
        import chiro_core
        from chiro_core import collect_wizard_prefill
        shutil.copyfile(_TITLEY_LOG, tmp_path / "log_2026-08-21.csv")
        called = {"n": 0}

        def boom(session):
            called["n"] += 1
            raise AssertionError("ne doit pas lister Data_k si le log Titley suffit")

        monkeypatch.setattr(chiro_core, "list_session_wav_names", boom)
        pre = collect_wizard_prefill(tmp_path)
        assert called["n"] == 0
        assert pre["_wav_listed"] is False
        assert pre["_dates_from_titley"] is True


class TestRecordingConditions:
    def test_night_datetimes_overnight_is_not_shifted_later(self):
        from chiro_core import night_datetimes, parse_hhmm
        from pipeline import _participation_window
        day = datetime(2026, 8, 21)
        start, end = night_datetimes(day, parse_hhmm("20:39"), parse_hhmm("7:41"))
        assert start == datetime(2026, 8, 21, 20, 39)
        assert end == datetime(2026, 8, 22, 7, 41)
        assert _participation_window(start, end) == (start, end)

    def test_night_datetimes_same_evening_and_blank(self):
        import pytest
        from chiro_core import night_datetimes, parse_hhmm
        day = datetime(2026, 8, 21)
        start, end = night_datetimes(day, parse_hhmm("20:00"), parse_hhmm("23:00"))
        assert start == datetime(2026, 8, 21, 20, 0)
        assert end == datetime(2026, 8, 21, 23, 0)
        assert night_datetimes(day, None, None) == (None, None)
        assert parse_hhmm("") is None
        with pytest.raises(ValueError):
            parse_hhmm("25:00")
        with pytest.raises(ValueError):
            night_datetimes(day, (20, 0), None)

    def test_user_hours_win_over_titley(self):
        from chiro_core import hours_are_user_set, overlay_participation_cache
        auto_start = datetime(2026, 8, 21, 20, 39, 5)
        auto_end = datetime(2026, 8, 22, 7, 41, 32)
        typed_start = datetime(2026, 8, 21, 20, 39)
        typed_end = datetime(2026, 8, 22, 7, 41)
        assert hours_are_user_set(auto_start, auto_end, typed_start, typed_end) is False
        assert hours_are_user_set(
            auto_start, auto_end, datetime(2026, 8, 21, 21, 0), typed_end) is True
        pre = {
            "_dates_from_titley": True,
            "date_debut": auto_start,
            "date_fin": auto_end,
        }
        overlay_participation_cache(pre, {
            "date_debut": "2026-08-21T21:00:00",
            "date_fin": "2026-08-22T06:30:00",
            "hours_user_set": True,
        })
        assert pre["date_debut"] == datetime(2026, 8, 21, 21, 0)
        assert pre["date_fin"] == datetime(2026, 8, 22, 6, 30)
        assert pre["hours_user_set"] is True

    def test_user_hours_survive_titley_prefill(self, tmp_path):
        import json
        import shutil
        from chiro_core import collect_wizard_prefill
        shutil.copyfile(_TITLEY_LOG, tmp_path / "log_2026-08-21.csv")
        (tmp_path / "_session_manifest.json").write_text(json.dumps({
            "schema_version": 1,
            "meta": {
                "participation_payload": {
                    "date_debut": "2026-08-21T21:00:00",
                    "date_fin": "2026-08-22T06:30:00",
                    "hours_user_set": True,
                    "vent": "FAIBLE",
                }
            },
            "actions": [],
            "flags": {},
        }), encoding="utf-8")
        pre = collect_wizard_prefill(tmp_path, allow_wav_listing=False)
        assert pre["date_debut"] == datetime(2026, 8, 21, 21, 0)
        assert pre["date_fin"] == datetime(2026, 8, 22, 6, 30)
        assert pre["vent"] == "FAIBLE"
        assert pre["_wav_listed"] is False
        assert pre["_auto_date_debut"] == datetime(2026, 8, 21, 20, 39, 5)

    def test_allow_wav_listing_false_does_not_list(self, tmp_path, monkeypatch):
        import chiro_core
        from chiro_core import collect_wizard_prefill
        called = {"n": 0}

        def _count(session):
            called["n"] += 1
            return []

        monkeypatch.setattr(chiro_core, "list_session_wav_names", _count)
        collect_wizard_prefill(tmp_path, allow_wav_listing=False)
        assert called["n"] == 0
        collect_wizard_prefill(tmp_path, allow_wav_listing=True)
        assert called["n"] == 1

    def test_payload_keeps_gear_and_does_not_invent_20h(self):
        from chiro_core import build_conditions_payload, format_condition_span
        assert build_conditions_payload(
            None,
            date_debut=None, date_fin=None,
            temperature_debut=None, temperature_fin=None,
            vent=None, couverture=None,
            temperature_user_set=False, hours_user_set=False,
            had_saved=False,
        ) is None
        wiped = build_conditions_payload(
            {"date_debut": "2026-08-21T21:00:00", "vent": "FORT"},
            date_debut=None, date_fin=None,
            temperature_debut=None, temperature_fin=None,
            vent=None, couverture=None,
            temperature_user_set=False, hours_user_set=False,
            had_saved=True,
        )
        assert wiped == {}
        kept = build_conditions_payload(
            {"detecteur_enregistreur_type": "Anabat Swift", "commentaire": "sec"},
            date_debut=None, date_fin=None,
            temperature_debut=None, temperature_fin=None,
            vent=None, couverture=None,
            temperature_user_set=False, hours_user_set=False,
            had_saved=True,
        )
        assert kept["detecteur_enregistreur_type"] == "Anabat Swift"
        assert kept["commentaire"] == "sec"
        assert "date_debut" not in kept
        saved = build_conditions_payload(
            {"detecteur_enregistreur_type": "Anabat Swift"},
            date_debut=datetime(2026, 8, 21, 21, 0),
            date_fin=datetime(2026, 8, 22, 6, 30),
            temperature_debut=16, temperature_fin=None,
            vent="FAIBLE", couverture="0-25",
            temperature_user_set=True, hours_user_set=True,
            had_saved=True,
        )
        assert saved["date_debut"] == "2026-08-21T21:00:00"
        assert saved["date_fin"] == "2026-08-22T06:30:00"
        assert saved["temperature_debut"] == 16
        assert saved["temperature_fin"] is None
        assert saved["vent"] == "FAIBLE"
        assert saved["couverture"] == "0-25"
        assert saved["hours_user_set"] is True
        assert saved["detecteur_enregistreur_type"] == "Anabat Swift"
        assert format_condition_span(saved["date_debut"], saved["date_fin"]) == (
            "conditions : début 2026-08-21 21:00 fin 2026-08-22 06:30"
        )
        assert format_condition_span(None, None) is None

    def test_wav_hint_replaces_summary_hours_not_titley(self):
        from chiro_core import recording_hours_from_wav_hint
        wav_min = datetime(2026, 8, 22, 21, 5)
        wav_max = datetime(2026, 8, 23, 6, 10)
        hint = {"prefer_wav": True, "wav_min": wav_min, "wav_max": wav_max}
        got = recording_hours_from_wav_hint(
            {"date_debut": datetime(2026, 8, 18, 20, 0)}, hint)
        assert got["date_debut"] == wav_min
        assert got["date_fin"] == wav_max
        assert "temperature_debut" not in got
        assert recording_hours_from_wav_hint(
            {"_dates_from_titley": True}, hint) is None
        assert recording_hours_from_wav_hint({}, {"prefer_wav": False}) is None

    def test_user_hours_not_replaced_by_titley_on_repair_fields(self, tmp_path):
        import shutil
        from chiro_core import collect_local_participation_fields
        from manifest import Manifest
        shutil.copyfile(_TITLEY_LOG, tmp_path / "log_2026-08-21.csv")
        m = Manifest.load_or_create(tmp_path)
        m.set_meta(
            n_serie="669178",
            participation_payload={
                "date_debut": "2026-08-21T21:00:00",
                "date_fin": "2026-08-22T06:30:00",
                "hours_user_set": True,
                "temperature_debut": 16,
                "temperature_fin": 10,
                "temperature_user_set": True,
            },
        )
        m.save(tmp_path)
        local = collect_local_participation_fields(tmp_path)
        assert local["date_debut"] == datetime(2026, 8, 21, 21, 0)
        assert local["date_fin"] == datetime(2026, 8, 22, 6, 30)
        assert local.get("_from_titley_dates") is not True
        assert local["meteo"]["temperature_debut"] == 16
        assert local["meteo"]["temperature_fin"] == 10


class TestNightMetadataStayApart:
    """Deux nuits déjà renseignées restent distinctes au lot et au PATCH.

    Le dernier point créé et la dernière saisie ne sont pas recopiés.
    """

    def _write(self, path: Path, *, day: str, site: str, point: str,
               passage: int, payload: dict) -> None:
        import shutil
        from manifest import Manifest
        path.mkdir()
        shutil.copyfile(_TITLEY_LOG, path / "log_2026-08-21.csv")
        m = Manifest.load_or_create(path)
        m.set_meta(
            date_debut=day,
            n_site_tadarida=site,
            n_point_fixe=point,
            n_passage=passage,
            n_enregistreur=7,
            n_serie="669178",
            nom_contrat="Contrat",
            participation_payload=payload,
        )
        m.save(path)

    def test_batch_and_patch_keep_each_night(self, tmp_path, monkeypatch):
        import copy
        import gui_map
        from chiro_core import (
            collect_local_participation_fields,
            recording_conditions_for_upload,
        )
        from manifest import Manifest
        from pipeline import (
            _find_existing_participation,
            _resolve_upload_payload,
            _sync_participation_fields,
            resolve_meta_for_batch,
        )

        class _Mat:
            modele = "SHARED"
            micro_modele = "SHARED-MIC"
            hauteur_m = 99
            stereo = False
            micro2_modele = None
            serie_enr = "SHARED-SER"

            def is_empty(self):
                return False

        monkeypatch.setattr(
            "materiels.find_by_id", lambda mats, i: _Mat())
        monkeypatch.setattr("materiels.load_materiels", lambda: [])
        monkeypatch.setattr(
            gui_map, "_active_point_path",
            lambda: tmp_path / "active_point.json")
        gui_map.save_active_point(
            site_id="site-z9", numero="333333", point="Z9",
            lat=45.0, lon=1.0, source="create")
        active = gui_map.load_active_point()
        assert gui_map.should_prefill_from_active("111111", "Z1", active) is False
        assert gui_map.should_prefill_from_active("222222", "Z3", active) is False

        night_a = tmp_path / "nuit_a"
        night_b = tmp_path / "nuit_b"
        payload_a = {
            "date_debut": "2026-08-21T21:00:00",
            "date_fin": "2026-08-22T06:30:00",
            "hours_user_set": True,
            "temperature_debut": 16,
            "temperature_fin": 9,
            "temperature_user_set": True,
            "vent": "FAIBLE",
            "couverture": "0-25",
            "micro0_hauteur": "2",
            "micro0_modele": "SMX-A",
            "detecteur_enregistreur_type": "Anabat Swift",
            "commentaire": "nuit A",
        }
        payload_b = {
            "date_debut": "2026-08-22T22:15:00",
            "date_fin": "2026-08-23T05:40:00",
            "hours_user_set": True,
            "temperature_debut": 11,
            "temperature_fin": 4,
            "temperature_user_set": True,
            "vent": "FORT",
            "couverture": "75-100",
            "micro0_hauteur": "8",
            "micro0_modele": "SMX-B",
            "detecteur_enregistreur_type": "Anabat Swift",
            "commentaire": "nuit B",
        }
        self._write(
            night_a, day="2026-08-21T00:00:00", site="111111",
            point="Z1", passage=1, payload=payload_a)
        self._write(
            night_b, day="2026-08-22T00:00:00", site="222222",
            point="Z3", passage=2, payload=payload_b)

        def _boom():
            raise AssertionError("le lot ne doit pas lire le point actif")

        monkeypatch.setattr(gui_map, "load_active_point", _boom)

        meta_a = resolve_meta_for_batch(night_a)
        meta_b = resolve_meta_for_batch(night_b)
        assert meta_a.n_site_tadarida == "111111"
        assert meta_a.n_point_fixe == "Z1"
        assert meta_a.n_passage == 1
        assert meta_b.n_site_tadarida == "222222"
        assert meta_b.n_point_fixe == "Z3"
        assert meta_b.n_passage == 2

        first_a = recording_conditions_for_upload(night_a, 7)
        first_b = recording_conditions_for_upload(night_b, 7)
        again_a = recording_conditions_for_upload(night_a, 7)

        assert first_a["date_debut"] == datetime(2026, 8, 21, 21, 0)
        assert first_a["date_fin"] == datetime(2026, 8, 22, 6, 30)
        assert first_a["meteo"]["vent"] == "FAIBLE"
        assert first_a["meteo"]["couverture"] == "0-25"
        assert first_a["meteo"]["temperature_debut"] == 16
        assert first_a["meteo"]["temperature_fin"] == 9
        assert first_a["configuration"]["micro0_hauteur"] == "2"
        assert first_a["configuration"]["micro0_modele"] == "SMX-A"
        assert first_a["configuration"]["detecteur_enregistreur_type"] == "Anabat Swift"
        assert first_a["commentaire"] == "nuit A"
        assert first_b["date_debut"] == datetime(2026, 8, 22, 22, 15)
        assert first_b["date_fin"] == datetime(2026, 8, 23, 5, 40)
        assert first_b["meteo"]["vent"] == "FORT"
        assert first_b["meteo"]["couverture"] == "75-100"
        assert first_b["meteo"]["temperature_debut"] == 11
        assert first_b["configuration"]["micro0_hauteur"] == "8"
        assert first_b["configuration"]["micro0_modele"] == "SMX-B"
        assert first_b["configuration"]["detecteur_enregistreur_type"] == "Anabat Swift"
        assert first_b["commentaire"] == "nuit B"
        assert again_a["meteo"]["vent"] == "FAIBLE"
        assert again_a["date_debut"] == first_a["date_debut"]
        assert first_a["meteo"] is not first_b["meteo"]
        assert first_a["configuration"] is not first_b["configuration"]

        first_b["meteo"]["vent"] = "NUL"
        first_b["configuration"]["micro0_hauteur"] = "99"
        reread = recording_conditions_for_upload(night_a, 7)
        assert reread["meteo"]["vent"] == "FAIBLE"
        assert reread["configuration"]["micro0_hauteur"] == "2"
        assert first_a["meteo"]["vent"] == "FAIBLE"

        manifest_b = Manifest.load(night_b).meta
        resolved = _resolve_upload_payload(first_a, manifest_b)
        assert resolved["meteo"]["vent"] == "FAIBLE"
        assert resolved["commentaire"] == "nuit A"
        from_disk = _resolve_upload_payload(None, Manifest.load(night_b).meta)
        assert from_disk["meteo"]["vent"] == "FORT"
        assert from_disk["commentaire"] == "nuit B"

        class _Client:
            def __init__(self):
                self.edits = []

            def get_participation(self, pid):
                return {"meteo": {}, "configuration": {}}

            def edit_participation(self, pid, **kwargs):
                self.edits.append((pid, copy.deepcopy(kwargs)))

        client = _Client()
        _sync_participation_fields(client, "part-a", again_a)
        _sync_participation_fields(client, "part-b", recording_conditions_for_upload(night_b, 7))
        _sync_participation_fields(client, "part-a2", recording_conditions_for_upload(night_a, 7))
        assert client.edits[0][0] == "part-a"
        assert client.edits[0][1]["meteo"]["vent"] == "FAIBLE"
        assert client.edits[0][1]["meteo"]["temperature_debut"] == 16
        assert client.edits[0][1]["commentaire"] == "nuit A"
        assert client.edits[0][1]["configuration"]["micro0_hauteur"] == "2"
        assert client.edits[1][1]["meteo"]["vent"] == "FORT"
        assert client.edits[1][1]["meteo"]["temperature_debut"] == 11
        assert client.edits[1][1]["commentaire"] == "nuit B"
        assert client.edits[1][1]["configuration"]["micro0_hauteur"] == "8"
        assert client.edits[2][1]["meteo"]["vent"] == "FAIBLE"
        assert client.edits[0][1]["meteo"] is not client.edits[1][1]["meteo"]

        local_a = collect_local_participation_fields(night_a)
        local_b = collect_local_participation_fields(night_b)
        assert local_a["meteo"]["vent"] == "FAIBLE"
        assert local_a["date_debut"] == datetime(2026, 8, 21, 21, 0)
        assert local_b["meteo"]["vent"] == "FORT"
        assert local_b["date_debut"] == datetime(2026, 8, 22, 22, 15)
        assert local_a.get("_from_titley_dates") is not True
        assert local_b.get("_from_titley_dates") is not True

        class _Portal:
            def iter_participations(self, mine_only=True):
                return [{
                    "_id": "part-a",
                    "site": "site-1",
                    "point": "Z1",
                    "date_debut": "2026-08-21T21:00:00",
                }]

        portal = _Portal()
        assert _find_existing_participation(
            portal, site_id="site-1", point="Z3",
            date_debut=datetime(2026, 8, 21, 22, 15),
        ) is None
        assert _find_existing_participation(
            portal, site_id="site-1", point="Z1",
            date_debut=datetime(2026, 8, 22, 22, 15),
        ) is None
        same = _find_existing_participation(
            portal, site_id="site-1", point="Z1",
            date_debut=datetime(2026, 8, 21, 21, 0),
        )
        assert same["_id"] == "part-a"

        assert Manifest.load(night_a).meta["participation_payload"]["vent"] == "FAIBLE"
        assert Manifest.load(night_b).meta["participation_payload"]["vent"] == "FORT"
        assert Manifest.load(night_a).meta["n_point_fixe"] == "Z1"
        assert Manifest.load(night_b).meta["n_point_fixe"] == "Z3"

    def test_incomplete_night_is_not_filled_from_last_point(
            self, tmp_path, monkeypatch):
        import gui_map
        from chiro_core import recording_conditions_for_upload
        from manifest import Manifest
        from pipeline import resolve_meta_for_batch

        monkeypatch.setattr(
            gui_map, "_active_point_path",
            lambda: tmp_path / "active_point.json")
        gui_map.save_active_point(
            site_id="site-z9", numero="333333", point="Z9",
            lat=45.0, lon=1.0, source="create")
        active = gui_map.load_active_point()
        assert gui_map.should_prefill_from_active("", "", active) is True
        assert gui_map.should_prefill_from_active("333333", "", active) is False

        night = tmp_path / "nuit_vide"
        night.mkdir()
        m = Manifest.load_or_create(night)
        m.set_meta(participation_payload={
            "vent": "NUL",
            "couverture": "25-50",
            "commentaire": "deja saisi",
        })
        m.save(night)
        assert resolve_meta_for_batch(night) is None
        got = recording_conditions_for_upload(night, None)
        assert got["meteo"]["vent"] == "NUL"
        assert got["meteo"]["couverture"] == "25-50"
        assert got["commentaire"] == "deja saisi"
        reloaded = Manifest.load(night)
        assert reloaded.meta.get("n_site_tadarida") is None
        assert reloaded.meta.get("n_point_fixe") is None
        assert reloaded.meta["participation_payload"]["vent"] == "NUL"


class TestPreRelease082:
    def test_wizard_finds_map_on_ancestor_not_on_itself(self):
        from gui_windowing import find_ancestor_with

        class W:
            def __init__(self, master=None, map_panel=None):
                self.master = master
                self.map_panel = map_panel

        app = W(map_panel=object())
        wizard = W(master=app)
        assert find_ancestor_with(wizard, "map_panel") is app
        assert find_ancestor_with(app, "map_panel") is None

    def test_empty_activity_names_unchecked_taxon(self):
        from activity_graph import empty_activity_message
        msg = empty_activity_message(
            has_rows=True,
            selections=[
                ({"381079"}, "site"),
                ({"Z1"}, "point"),
                ({2}, "passage"),
                ({"2025-09-16"}, "nuit"),
                ({"Pipip"}, "taxon"),
            ],
            visible_taxons={"(4996)"},
            selected_taxons={"Pipip"},
        )
        assert "taxons cochés" in msg
        assert "liste à gauche" in msg

    def test_titley_log_skips_wav_listing(self, tmp_path, monkeypatch):
        import shutil
        from chiro_core import list_session_wav_names
        from rename import try_auto_meta
        sess = tmp_path / "nuit_titley"
        sess.mkdir()
        shutil.copyfile(_TITLEY_LOG, sess / "log_2026-08-21.csv")

        def boom(session):
            raise AssertionError("ne doit pas lister les WAV si le log Titley suffit")

        monkeypatch.setattr("chiro_core.list_session_wav_names", boom)
        meta, msgs = try_auto_meta(sess)
        assert meta is not None
        assert meta.date_debut is not None
        assert meta.date_debut.date().isoformat() == "2026-08-21"
        assert meta.n_serie == "669178"
        assert any("log_2026-08-21.csv" in m for m in msgs)
        list_session_wav_names  # référence gardée pour le monkeypatch

    def _patch_suivi(self, monkeypatch, tmp_path, rows):
        from suivi import Suivi
        xlsx = tmp_path / "Suivi.xlsx"
        xlsx.write_bytes(b"x")

        class Fake:
            def __init__(self):
                self.rows = rows

            find_row_for_session = Suivi.find_row_for_session

        monkeypatch.setattr("suivi._default_path", lambda year=None: xlsx)
        monkeypatch.setattr("suivi.load_suivi_cached", lambda path: Fake())

    def test_titley_hour_survives_other_suivi_night(self, tmp_path, monkeypatch):
        import shutil
        from suivi import SuiviRow
        from rename import try_auto_meta
        sess = tmp_path / "nuit_titley"
        sess.mkdir()
        shutil.copyfile(_TITLEY_LOG, sess / "log_2026-08-21.csv")
        self._patch_suivi(monkeypatch, tmp_path, [
            SuiviRow(
                row_index=2,
                nom_contrat="Autre",
                date_debut=datetime(2026, 7, 1, 21, 0, 0),
                n_site_tadarida="111111",
                n_point_fixe="Z9",
                n_passage=1,
                n_enregistreur=3,
                n_serie="669178",
            ),
        ])
        meta, msgs = try_auto_meta(sess)
        assert meta is not None
        assert meta.date_debut == datetime(2026, 8, 21, 20, 39, 5)
        assert meta.n_serie == "669178"
        assert meta.n_site_tadarida is None
        assert meta.n_point_fixe is None
        assert any("autre nuit" in m for m in msgs)

    def test_titley_hour_kept_when_suivi_same_day(self, tmp_path, monkeypatch):
        import shutil
        from suivi import SuiviRow
        from rename import try_auto_meta
        sess = tmp_path / "nuit_titley"
        sess.mkdir()
        shutil.copyfile(_TITLEY_LOG, sess / "log_2026-08-21.csv")
        self._patch_suivi(monkeypatch, tmp_path, [
            SuiviRow(
                row_index=4,
                nom_contrat="Campagne",
                date_debut=datetime(2026, 8, 21),
                n_site_tadarida="381079",
                n_point_fixe="Z1",
                n_passage=2,
                n_enregistreur=1,
                n_serie="669178",
            ),
        ])
        meta, msgs = try_auto_meta(sess)
        assert meta.date_debut == datetime(2026, 8, 21, 20, 39, 5)
        assert meta.n_site_tadarida == "381079"
        assert meta.n_point_fixe == "Z1"
        assert meta.n_passage == 2
        assert any("match unique" in m for m in msgs)

    def test_suivi_read_error_is_logged(self, tmp_path, monkeypatch, caplog):
        import logging
        import shutil
        from rename import try_auto_meta
        sess = tmp_path / "nuit_titley"
        sess.mkdir()
        shutil.copyfile(_TITLEY_LOG, sess / "log_2026-08-21.csv")
        xlsx = tmp_path / "Suivi.xlsx"
        xlsx.write_bytes(b"x")

        def boom(path):
            raise OSError("fichier verrouillé")

        monkeypatch.setattr("suivi._default_path", lambda year=None: xlsx)
        monkeypatch.setattr("suivi.load_suivi_cached", boom)
        with caplog.at_level(logging.ERROR, logger="chirotool.rename"):
            meta, msgs = try_auto_meta(sess)
        assert meta is not None
        assert meta.date_debut == datetime(2026, 8, 21, 20, 39, 5)
        assert meta.n_site_tadarida is None
        assert any("Suivi illisible" in r.message for r in caplog.records)

    def test_manifest_load_logs_bad_json(self, tmp_path, caplog):
        import logging
        from manifest import MANIFEST_FILENAME, Manifest, ManifestUnreadableError
        sess = tmp_path / "nuit"
        sess.mkdir()
        (sess / MANIFEST_FILENAME).write_text("{pas du json", encoding="utf-8")
        with caplog.at_level(logging.ERROR, logger="chirotool.manifest"):
            assert Manifest.load(sess) is None
            # Audit 2026-12-18 n° 2 : présent mais illisible, jamais remplacé
            # par un manifest vide sur un chemin qui écrit ensuite.
            with pytest.raises(ManifestUnreadableError):
                Manifest.load_or_create(sess)
        assert any("manifest illisible" in r.message for r in caplog.records)

    def test_suivi_cache_opens_workbook_once(self, tmp_path, monkeypatch):
        import openpyxl
        from suivi import Suivi, clear_suivi_cache, load_suivi_cached
        clear_suivi_cache()
        path = tmp_path / "Suivi analyse Chiros 2026.xlsx"
        wb = openpyxl.Workbook()
        wb.active.title = "2026"
        wb.active.append(["contrat"])
        wb.save(path)
        calls = {"n": 0}
        real = Suivi._load

        def wrapped(self):
            calls["n"] += 1
            return real(self)

        monkeypatch.setattr(Suivi, "_load", wrapped)
        load_suivi_cached(path)
        load_suivi_cached(path)
        assert calls["n"] == 1
        clear_suivi_cache()

    def test_prep_skips_when_already_expanded(self, tmp_path):
        from manifest import Manifest
        from naming import SessionMeta
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit"
        sess.mkdir()
        m = Manifest.load_or_create(sess)
        m.flags["renamed"] = True
        m.flags["te10_done"] = True
        m.save(sess)
        meta = SessionMeta(
            date_debut=datetime(2026, 8, 21),
            n_site_tadarida="381079",
            n_point_fixe="Z1",
            n_passage=2,
            n_enregistreur=1,
            n_serie="669178",
        )
        out = run_phase_prep(sess, meta, dry_run=False, force=False)
        assert out.get("already_done") is True
        assert out.get("error") is None
        assert out.get("steps") in (None, [])

    def test_prep_empty_data_k_is_not_success(self, tmp_path, monkeypatch):
        from manifest import Manifest
        from naming import SessionMeta
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit_prep_vide"
        sess.mkdir()
        (sess / "brut.wav").write_bytes(b"RIFF")
        meta = SessionMeta(
            date_debut=datetime(2026, 8, 21),
            n_site_tadarida="381079",
            n_point_fixe="Z1",
            n_passage=2,
            n_enregistreur=1,
            n_serie="669178",
        )
        monkeypatch.setattr(
            "rename.rename_session",
            lambda *a, **k: {
                "final_session_path": str(sess),
                "n_planned": 1,
                "executed": True,
            },
        )
        monkeypatch.setattr(
            "te10.process_folder",
            lambda *a, **k: {
                "n_source_wavs": 1,
                "n_planned_segments": 2,
                "written": 0,
                "skipped": 0,
                "errors": 2,
            },
        )
        opened = {"n": 0}

        class _Suivi:
            def __init__(self, *a, **k):
                opened["n"] += 1

            def update_row(self, *a, **k):
                opened["n"] += 1

        monkeypatch.setattr("suivi_write.SuiviWriter", _Suivi)
        xlsx = tmp_path / "Suivi.xlsx"
        xlsx.write_text("x", encoding="utf-8")
        monkeypatch.setattr("suivi._default_path", lambda year=None: xlsx)
        out = run_phase_prep(sess, meta, dry_run=False, force=False)
        assert out.get("error")
        assert "Data_k" in out["error"]
        assert "succès" in out["error"] or "échec" in out["error"]
        assert opened["n"] == 0
        assert Manifest.load(sess).is_done("te10") is False

    def test_prep_backend_error_is_not_success(self, tmp_path, monkeypatch):
        from naming import SessionMeta
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit_prep_backend"
        sess.mkdir()
        (sess / "brut.wav").write_bytes(b"RIFF")
        meta = SessionMeta(
            date_debut=datetime(2026, 8, 21),
            n_site_tadarida="381079",
            n_point_fixe="Z1",
            n_passage=2,
            n_enregistreur=1,
            n_serie="669178",
        )
        monkeypatch.setattr(
            "rename.rename_session",
            lambda *a, **k: {"final_session_path": str(sess)},
        )
        monkeypatch.setattr(
            "te10.process_folder",
            lambda *a, **k: {"error": f"Aucun WAV trouvé dans {sess}"},
        )
        opened = {"n": 0}

        class _Suivi:
            def __init__(self, *a, **k):
                opened["n"] += 1

        monkeypatch.setattr("suivi_write.SuiviWriter", _Suivi)
        xlsx = tmp_path / "Suivi.xlsx"
        xlsx.write_text("x", encoding="utf-8")
        monkeypatch.setattr("suivi._default_path", lambda year=None: xlsx)
        out = run_phase_prep(sess, meta, dry_run=False, force=False)
        assert "Aucun WAV" in out.get("error", "")
        assert "succès" in out["error"]
        assert opened["n"] == 0

    def test_prep_with_wavs_stays_success(self, tmp_path, monkeypatch):
        from manifest import Manifest
        from naming import SessionMeta
        from pipeline import run_phase_prep
        from verify import VerifyResult
        sess = tmp_path / "nuit_prep_ok"
        sess.mkdir()
        (sess / "brut.wav").write_bytes(b"RIFF")
        (sess / "Data_k").mkdir()
        (sess / "Data_k" / "a.wav").write_bytes(b"RIFF")
        meta = SessionMeta(
            date_debut=datetime(2026, 8, 21),
            n_site_tadarida="381079",
            n_point_fixe="Z1",
            n_passage=2,
            n_enregistreur=1,
            n_serie="669178",
        )
        monkeypatch.setattr(
            "rename.rename_session",
            lambda *a, **k: {"final_session_path": str(sess), "executed": True},
        )
        monkeypatch.setattr(
            "te10.process_folder",
            lambda *a, **k: {
                "n_source_wavs": 1,
                "n_planned_segments": 1,
                "written": 1,
                "skipped": 0,
                "errors": 0,
            },
        )

        def _ok(*a, **k):
            return VerifyResult(verdict="PASS", phase="test")

        monkeypatch.setattr("pipeline.verify_rename", _ok)
        monkeypatch.setattr("pipeline.verify_te10", _ok)
        monkeypatch.setattr(
            "suivi._default_path", lambda year=None: tmp_path / "absent.xlsx")
        out = run_phase_prep(sess, meta, dry_run=False, force=False)
        assert out.get("error") is None
        assert Manifest.load(sess).is_done("te10") is True

    def test_align_taxon_selection_fills_empty_view(self):
        from activity_graph import align_taxon_selection
        ranked = [("(4996)", 4000), ("Pipip", 4)]
        assert align_taxon_selection({"Nyctal", "Pippip"}, ranked) == {"(4996)", "Pipip"}
        assert align_taxon_selection({"Pipip"}, ranked) == {"Pipip"}

    def test_pick_fuller_local_mirror(self, tmp_path):
        import wave
        from chiro_core import _select_te10_mirror, analyze_session
        from te10 import plan_file, write_segment
        session = tmp_path / "nuit"
        raw = session / "Data"
        raw.mkdir(parents=True)
        local = session / "Data_k"
        local.mkdir()
        stub = tmp_path / "Data_k" / "nuit"
        stub.mkdir(parents=True)
        (stub / "seul.wav").write_bytes(b"RIFF")
        wav = raw / "Car220505-2026-Pass2-Z2-669153_20260830_202905.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * (12 * 8000))
        for plan in plan_file(wav, local, 10, 5.0):
            write_segment(plan)
        assert _select_te10_mirror(session)[0] == local
        assert analyze_session(session).flag_te10_done is True

    def test_scan_lists_one_mirror_once(self, tmp_path, monkeypatch):
        import wave
        import chiro_core
        from te10 import plan_file, write_segment
        session = tmp_path / "nuit"
        raw = session / "Data"
        raw.mkdir(parents=True)
        local = session / "Data_k"
        local.mkdir()
        wav = raw / "Car220505-2026-Pass2-Z2-669153_20260830_202905.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * (12 * 8000))
        for plan in plan_file(wav, local, 10, 5.0):
            write_segment(plan)
        calls = []
        real = chiro_core._top_wav_names

        def wrapped(path):
            calls.append(Path(path))
            return real(path)

        monkeypatch.setattr(chiro_core, "_top_wav_names", wrapped)
        assert chiro_core.analyze_session(session).flag_te10_done is True
        assert calls == []

    def test_scan_lists_each_mirror_once_when_two_exist(self, tmp_path, monkeypatch):
        import wave
        import chiro_core
        from te10 import plan_file, write_segment
        session = tmp_path / "nuit"
        raw = session / "Data"
        raw.mkdir(parents=True)
        local = session / "Data_k"
        local.mkdir()
        stub = tmp_path / "Data_k" / "nuit"
        stub.mkdir(parents=True)
        (stub / "seul.wav").write_bytes(b"RIFF")
        wav = raw / "Car220505-2026-Pass2-Z2-669153_20260830_202905.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * (12 * 8000))
        for plan in plan_file(wav, local, 10, 5.0):
            write_segment(plan)
        calls = []
        real = chiro_core._top_wav_names

        def wrapped(path):
            calls.append(Path(path))
            return real(path)

        monkeypatch.setattr(chiro_core, "_top_wav_names", wrapped)
        assert chiro_core.analyze_session(session).flag_te10_done is True
        assert len(calls) == 2
        assert set(calls) == {local, stub}

    def test_public_labels_drop_mnhn_method_name(self):
        root = Path(__file__).resolve().parents[1]
        activity = (root / "gui_activity.py").read_text(encoding="utf-8")
        synthesis = (root / "gui_synthesis.py").read_text(encoding="utf-8")
        nights = (root / "chirosurf_nights.py").read_text(encoding="utf-8")
        app = (root / "gui_app.py").read_text(encoding="utf-8")
        assert 'text="Identifications validées seulement"' in activity
        assert 'text="Identifications validées seulement"' in synthesis
        assert "Méthode MNHN" not in activity
        assert "ChiroSurf exige" not in nights
        # Aucun logiciel externe nommé dans un texte visible (2026-11-30).
        for src in (app, synthesis, activity):
            assert "se reporter à ChiroSurf" not in src
        assert "Ouvrir le dossier des CSV" in app
        assert "chirosurf/" not in app
        export = (root / "export_sessions.py").read_text(encoding="utf-8")
        assert "ChiroSurf_nuits/ (si présent)" not in export
        assert "CSV par nuit (s'il y en a)" in export


# ---------------------------------------------------------------------------
# Lot 1 (2026-11-25) : la méta suit les fichiers. Retour terrain du
# 2026-11-23 (dossier Z5, méta Z4, participation créée en Z4) et issue #21
# (carré « 4 » complété en 000004).
# ---------------------------------------------------------------------------

def _lot1_meta(point="Z5", site="130286", passage=2):
    from naming import SessionMeta
    return SessionMeta(
        date_debut=datetime(2026, 6, 24, 21, 0), n_site_tadarida=site,
        n_point_fixe=point, n_passage=passage, n_enregistreur=23,
        n_serie="2MU08016", nom_contrat="ASF")


def _lot1_wav(folder: Path, point="Z5", site="130286", passage=2, i=0,
              suffix=""):
    folder.mkdir(parents=True, exist_ok=True)
    name = (f"Car{site}-2026-Pass{passage}-{point}-2MU08016_"
            f"20260624_2100{i:02d}{suffix}.wav")
    (folder / name).write_bytes(b"RIFF")
    return name


class TestSiteInput:
    """Issue #21 : un carré trop court n'est plus complété en 0000xx."""

    def test_six_digits_kept(self):
        from naming import normalize_site_input
        assert normalize_site_input("130286") == ("130286", None)
        assert normalize_site_input(" 130286 ") == ("130286", None)

    def test_five_digits_get_one_zero(self):
        from naming import normalize_site_input
        assert normalize_site_input("12345") == ("012345", None)

    def test_too_short_is_refused(self):
        from naming import normalize_site_input
        for raw in ("4", "1234", "99"):
            site, err = normalize_site_input(raw)
            assert site is None
            assert "6 chiffres" in err

    def test_letters_and_empty(self):
        from naming import normalize_site_input
        assert normalize_site_input("") == (None, None)
        site, err = normalize_site_input("13a286")
        assert site is None and "chiffres" in err

    def test_department_00_is_not_a_square(self):
        from naming import validate_meta
        errs = validate_meta(_lot1_meta(site="000004"))
        assert any("00" in e and "département" in e for e in errs)
        assert validate_meta(_lot1_meta(site="012345")) == []


class TestFilesIdentity:
    """Carré, point et passage lus dans un seul nom de WAV."""

    def test_identity_from_canonical_name(self):
        from naming import identity_from_wav_name
        ident = identity_from_wav_name(
            "Car130286-2026-Pass2-z5-2MU08016_20260624_210000_000.wav")
        assert ident == {"site": "130286", "point": "Z5", "passage": 2}

    def test_raw_names_have_no_identity(self):
        from naming import identity_from_wav_name
        for name in ("2MU08016_20260624_210000.wav",
                     "20260624_210000.WAV",
                     "2026-08-21 20-45-29.wav", "notes.txt"):
            assert identity_from_wav_name(name) is None

    def test_mismatches(self):
        from naming import identity_from_wav_name, identity_mismatches
        ident = identity_from_wav_name(
            "Car130286-2026-Pass2-Z5-2MU08016_20260624_210000.wav")
        assert identity_mismatches(_lot1_meta("Z5"), ident) == []
        assert identity_mismatches(_lot1_meta("Z4"), ident) == [
            ("point", "Z4", "Z5")]
        diffs = identity_mismatches(
            _lot1_meta("Z5", site="130287", passage=1), ident)
        assert ("carré", "130287", "130286") in diffs
        assert ("passage", "Pass1", "Pass2") in diffs

    def test_passage_not_chosen_is_not_compared(self):
        from naming import identity_from_wav_name, identity_mismatches
        ident = identity_from_wav_name(
            "Car130286-2026-Pass2-Z5-2MU08016_20260624_210000.wav")
        assert identity_mismatches(_lot1_meta("Z5", passage=None), ident) == []

    def test_series_is_not_compared(self):
        # Le bloc après le point varie selon l'outil (VC4-1715-0).
        from naming import identity_from_wav_name, identity_mismatches
        ident = identity_from_wav_name(
            "Car130286-2014-Pass2-Z5-VC4-1715-0_20200322_230545.wav")
        assert identity_mismatches(_lot1_meta("Z5"), ident) == []

    def test_sample_prefers_data_k_or_raw(self, tmp_path):
        from chiro_core import sample_canonical_wav_name
        sess = tmp_path / "nuit"
        raw = _lot1_wav(sess, point="Z5")
        dk = _lot1_wav(sess / "Data_k", point="Z6", suffix="_000")
        assert sample_canonical_wav_name(sess, data_k_first=True) == dk
        assert sample_canonical_wav_name(sess, data_k_first=False) == raw

    def test_sample_reads_campaign_mirror_and_skips_raw(self, tmp_path):
        from chiro_core import sample_canonical_wav_name
        sess = tmp_path / "camp" / "nuit"
        (sess / "Data").mkdir(parents=True)
        (sess / "Data" / "2MU08016_20260624_210000.wav").write_bytes(b"RIFF")
        assert sample_canonical_wav_name(sess) is None
        mirror = _lot1_wav(tmp_path / "camp" / "Data_k" / "nuit")
        assert sample_canonical_wav_name(sess) == mirror


class TestRenameIdentityGuard:
    """Préparer ne réécrit plus des WAV déjà nommés Z5 en Z4."""

    def test_point_already_written_is_not_rewritten(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        name = _lot1_wav(sess, point="Z5")
        res = rename_session(sess, _lot1_meta("Z4"), dry_run=False,
                             rename_folder=True, force=False)
        assert res.get("identity_conflict") is True
        assert "point Z4 dans la méta, Z5 dans les fichiers" in res["errors"][0]
        assert res["executed"] == 0
        assert (sess / name).exists()
        assert sess.is_dir()          # dossier non renommé

    def test_square_already_written_is_not_rewritten(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        name = _lot1_wav(sess, site="130286")
        res = rename_session(sess, _lot1_meta("Z5", site="130287"),
                             dry_run=False, rename_folder=False, force=False)
        assert res.get("identity_conflict") is True
        assert (sess / name).exists()

    def test_mixed_points_are_refused(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        _lot1_wav(sess, point="Z5", i=0)
        _lot1_wav(sess, point="Z6", i=1)
        res = rename_session(sess, _lot1_meta("Z5"), dry_run=False,
                             rename_folder=False, force=False)
        assert res.get("identity_conflict") is True
        assert "plusieurs points" in res["errors"][0]

    def test_same_identity_is_not_a_conflict(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        _lot1_wav(sess, point="Z5")
        res = rename_session(sess, _lot1_meta("Z5"), dry_run=False,
                             rename_folder=False, force=False)
        assert not res.get("identity_conflict")
        assert not res.get("errors"), res.get("errors")
        assert res["skipped_same_name"] == 1

    def test_passage_conflict_keeps_its_own_message(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        _lot1_wav(sess, point="Z5", passage=2)
        res = rename_session(sess, _lot1_meta("Z4", passage=1), dry_run=False,
                             rename_folder=False, force=False)
        assert res.get("passage_conflict") is True
        assert not res.get("identity_conflict")

    def test_force_still_rewrites(self, tmp_path):
        from rename import rename_session
        sess = tmp_path / "nuit"
        name = _lot1_wav(sess, point="Z5")
        res = rename_session(sess, _lot1_meta("Z4"), dry_run=False,
                             rename_folder=False, force=True)
        assert not res.get("errors"), res.get("errors")
        assert res["executed"] == 1
        assert not (sess / name).exists()

    def test_prep_phase_reports_the_refusal(self, tmp_path):
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit"
        name = _lot1_wav(sess, point="Z5")
        res = run_phase_prep(sess, _lot1_meta("Z4"), dry_run=False, force=False)
        assert "point Z4 dans la méta, Z5 dans les fichiers" in res["error"]
        assert (sess / name).exists()
        assert not (sess / "Data_k").exists()


class TestUploadIdentityGuard:
    """L'Upload ne crée plus une participation Z4 pour des WAV Z5."""

    def _night(self, tmp_path, *, point="Z5", cached_point=None):
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point=point, suffix="_000")
        m = Manifest.load_or_create(sess)
        m.set_meta(vigiechiro_site_id="site1")
        if cached_point:
            m.set_meta(participation_payload={"point": cached_point})
        m.save(sess)
        return sess

    def _no_client(self, monkeypatch):
        from vigiechiro_api import VigieChiroClient

        def refuse(self, *a, **k):
            raise AssertionError("aucun appel au portail attendu")

        monkeypatch.setattr(VigieChiroClient, "__init__", refuse)

    def test_meta_point_differs_from_files(self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        self._no_client(monkeypatch)
        sess = self._night(tmp_path, point="Z5")
        res = run_phase_upload(sess, _lot1_meta("Z4"), dry_run=False,
                               token="x" * 16)
        assert res.get("identity_conflict") is True
        assert "point Z4 dans la méta, Z5 dans les fichiers" in res["error"]
        assert not res.get("stop_batch")
        loaded = Manifest.load(sess)
        assert not loaded.meta.get("vigiechiro_participation_id")
        assert not loaded.is_done("upload")

    def test_cached_participation_point_is_checked(self, tmp_path, monkeypatch):
        # Le point du formulaire de participation part en priorité.
        from pipeline import run_phase_upload
        self._no_client(monkeypatch)
        sess = self._night(tmp_path, point="Z5", cached_point="Z4")
        res = run_phase_upload(sess, _lot1_meta("Z5"), dry_run=False,
                               token="x" * 16)
        assert res.get("identity_conflict") is True
        # Le message nomme la vraie source de l'écart.
        assert "point Z4 dans le formulaire de participation" in res["error"]
        assert "dans la méta" not in res["error"]

    def test_coherent_night_goes_on(self, tmp_path):
        from pipeline import run_phase_upload
        sess = self._night(tmp_path, point="Z5")
        res = run_phase_upload(sess, _lot1_meta("Z5"), dry_run=True,
                               token="x" * 16)
        assert not res.get("error"), res.get("error")
        step = [s for s in res["steps"] if s["step"] == "create_participation"]
        assert step and step[0]["payload"]["point"] == "Z5"

    def test_raw_names_are_not_blocked(self, tmp_path):
        from pipeline import files_identity_conflict
        sess = tmp_path / "nuit"
        (sess / "Data_k").mkdir(parents=True)
        (sess / "Data_k" / "f0.wav").write_bytes(b"RIFF")
        assert files_identity_conflict(sess, _lot1_meta("Z4")) == ([], None)


class TestAlignManifestOnFiles:
    def test_point_and_dependent_fields(self):
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        m = Manifest()
        m.set_meta(n_site_tadarida="130286", n_point_fixe="Z4", n_passage=2,
                   vigiechiro_site_id="site1", point_lat=47.1, point_lon=4.9,
                   point_commune="X", point_provenance="created",
                   participation_payload={"point": "Z4", "commentaire": "c"},
                   vigiechiro_participation_id="p1", n_serie="2MU08016")
        changed = align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2})
        assert changed == ["point"]
        assert m.meta["n_point_fixe"] == "Z5"
        assert m.meta["participation_payload"] == {"point": "Z5",
                                                   "commentaire": "c"}
        for key in ("point_lat", "point_lon", "point_commune",
                    "point_provenance"):
            assert key not in m.meta
        # Le carré n'a pas changé : son identifiant portail reste.
        assert m.meta["vigiechiro_site_id"] == "site1"
        # Rien d'autre n'est touché.
        assert m.meta["vigiechiro_participation_id"] == "p1"
        assert m.meta["n_serie"] == "2MU08016"

    def test_square_and_passage(self):
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        m = Manifest()
        m.set_meta(n_site_tadarida="130287", n_point_fixe="Z5", n_passage=1,
                   vigiechiro_site_id="site1")
        changed = align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2})
        assert changed == ["carré", "passage"]
        assert m.meta["n_site_tadarida"] == "130286"
        assert m.meta["n_passage"] == 2
        assert "vigiechiro_site_id" not in m.meta

    def test_coherent_manifest_is_left_alone(self):
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        m = Manifest()
        m.set_meta(n_site_tadarida="130286", n_point_fixe="Z5", n_passage=2,
                   point_lat=47.1)
        assert align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2}) == []
        assert m.meta["point_lat"] == 47.1


class TestTypedFieldWins:
    """Un point choisi puis corrigé à la main n'écrit plus son carré ni son GPS."""

    def test_selection_matches_fields(self):
        from point_selection import PointSelection, selection_matches_fields
        ps = PointSelection(site_numero="130286", point_code="Z4",
                            lat=47.1, lon=4.9)
        assert selection_matches_fields(ps, "130286", "z4")
        assert not selection_matches_fields(ps, "130286", "Z5")
        assert not selection_matches_fields(ps, "130287", "Z4")
        assert not selection_matches_fields(ps, "", "Z4")
        assert not selection_matches_fields(None, "130286", "Z4")
        five = PointSelection(site_numero="12345", point_code="A1")
        assert selection_matches_fields(five, "012345", "A1")

    def _merge(self, monkeypatch, *, point_saisi, active=None):
        import gui_app
        import gui_map
        from manifest import Manifest
        from point_selection import PointSelection
        monkeypatch.setattr(gui_map, "load_active_point", lambda: active)
        m = Manifest()
        meta = _lot1_meta(point_saisi)
        m.set_meta(n_site_tadarida="130286", n_point_fixe=point_saisi)
        meta._point_selection = PointSelection(
            site_numero="130286", point_code="Z4", lat=47.1, lon=4.9,
            site_id="site_z4", provenance="created")
        gui_app.ChiroToolApp._merge_point_selection_into_manifest(m, meta)
        return m

    def test_corrected_point_is_kept(self, monkeypatch):
        m = self._merge(monkeypatch, point_saisi="Z5")
        assert m.meta["n_point_fixe"] == "Z5"
        assert "point_lat" not in m.meta
        assert "vigiechiro_site_id" not in m.meta

    def test_matching_selection_still_brings_gps(self, monkeypatch):
        m = self._merge(monkeypatch, point_saisi="Z4")
        assert m.meta["n_point_fixe"] == "Z4"
        assert m.meta["point_lat"] == 47.1
        assert m.meta["vigiechiro_site_id"] == "site_z4"

    def test_active_point_of_another_point_is_ignored(self, monkeypatch):
        from datetime import datetime as _dt
        active = {"site_id": "s", "numero": "130286", "point": "Z4",
                  "lat": 47.1, "lon": 4.9, "is_mine": True,
                  "source": "create",
                  "selected_at": _dt.now().isoformat(timespec="seconds")}
        import gui_app
        import gui_map
        from manifest import Manifest
        monkeypatch.setattr(gui_map, "load_active_point", lambda: active)
        m = Manifest()
        meta = _lot1_meta("Z5")
        m.set_meta(n_site_tadarida="130286", n_point_fixe="Z5")
        gui_app.ChiroToolApp._merge_point_selection_into_manifest(m, meta)
        assert m.meta["n_point_fixe"] == "Z5"
        assert "point_lat" not in m.meta


@pytest.fixture(scope="module")
def tk_root():
    # Une seule racine Tk par processus : en créer plusieurs de suite
    # échoue parfois sous Windows (« Tcl wasn't installed properly »).
    import tkinter
    try:
        import customtkinter as ctk
        root = ctk.CTk()
    except tkinter.TclError as e:
        pytest.skip(f"pas d'affichage : {e}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


class TestWizardTypedFieldWins:
    """Formulaire réel (fenêtre Tk) : le champ saisi gagne, le menu suit."""

    @pytest.fixture
    def wizard(self, tk_root, tmp_path, monkeypatch):
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        import credentials
        import gui_map
        monkeypatch.setattr(credentials, "load_token", lambda: None)
        active = {"site_id": "s", "numero": "130286", "point": "Z4",
                  "lat": 47.1, "lon": 4.9, "is_mine": True,
                  "source": "create",
                  "selected_at": datetime.now().isoformat(timespec="seconds")}
        monkeypatch.setattr(gui_map, "load_active_point", lambda: active)
        root = tk_root
        from gui_wizard import SessionMetaWizard
        from naming import SessionMeta
        sess = tmp_path / "nuit"
        sess.mkdir()
        w = SessionMetaWizard(root, prefill=SessionMeta(n_serie="2MU08016"),
                              session_name="nuit", session_path=sess)
        root.update()
        yield w, root
        try:
            w.destroy()
            root.update()
        except Exception:
            pass

    def test_correction_drops_selection_and_menu(self, wizard):
        w, root = wizard
        # Carré et point vides : le point actif pré-remplit (inchangé).
        assert (w.site_var.get(), w.point_var.get()) == ("130286", "Z4")
        assert w.get_point_selection() is not None
        assert w._recent_menu.get().startswith("★ Z4")
        w.point_var.set("Z5")
        root.update()
        assert w.get_point_selection() is None
        assert w._recent_menu.get() == "(choisir un point récent)"

    def test_picking_recent_point_keeps_it(self, wizard):
        w, root = wizard
        w.point_var.set("Z5")
        root.update()
        label = next(iter(w._recent_label_map))
        w._recent_menu.set(label)
        w._on_pick_recent_point(label)
        root.update()
        assert w.point_var.get() == "Z4"
        assert w._recent_menu.get() == label
        assert w.get_point_selection() is not None

    def test_short_square_refused_once(self, wizard):
        w, root = wizard
        w.site_var.set("4")
        w._on_validate()
        text = w.err_lbl.cget("text")
        assert "n° de carré '4'" in text
        assert w.get() is None
        # Un champ manquant n'est signalé qu'une fois.
        assert text.lower().count("date") == 1
        assert text.lower().count("enregistreur") == 1


class TestRunDialogTexts:
    """Lot 2 : textes de la fenêtre de suivi (fonctions pures)."""

    def test_error_lines_show_text_not_python_lists(self):
        from gui_runner import error_lines
        assert error_lines(None) == []
        assert error_lines({"error": "Renommage refusé : a"}) == [
            "Renommage refusé : a"]
        assert error_lines({"errors": ["x", ["y", "x"]], "error": "z"}) == [
            "z", "x", "y"]

    def test_background_message_follows_the_phase(self):
        from gui_runner import background_message
        local = background_message("local", "TE×10")
        assert "sur ce PC" in local and "Tadarida" not in local
        assert "serveurs Vigie-Chiro" in background_message(
            "upload", "wait Tadarida (EN_COURS)")
        upload = background_message("upload", "upload WAV")
        assert "envoi des WAV" in upload and "serveurs" not in upload
        assert "lot" in background_message("batch", "session 2/5")

    def test_wait_label(self):
        from gui_runner import is_wait_label
        assert is_wait_label("wait Tadarida (EN_COURS)")
        assert not is_wait_label("nuits finalisées 2/5")
        assert not is_wait_label("wait/fetch 2/5")
        assert not is_wait_label("")

    def test_accepts_progress(self):
        from gui_runner import _accepts_progress

        def one(log):
            return {}

        def two(log, progress=None):
            return {}

        assert not _accepts_progress(one)
        assert _accepts_progress(two)
        assert _accepts_progress(lambda *a: {})


def _pump_until_done(root, dlg, timeout=10.0):
    import time as _t
    end = _t.monotonic() + timeout
    while not dlg._done and _t.monotonic() < end:
        root.update()
        _t.sleep(0.02)
    root.update()
    return dlg._done


class TestRunDialogLive:
    """Lot 2 : fenêtre de suivi réelle. Le fil de travail n'appelle pas Tk."""

    def _dialog(self, tk_root, worker, **kw):
        from gui_runner import RunDialog
        return RunDialog(tk_root, title="Préparation · nuit", worker=worker,
                         modal=False, **kw)

    def test_error_text_is_shown_and_logged(self, tk_root, caplog, tmp_path,
                                            monkeypatch):
        import logging
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        caplog.set_level(logging.ERROR, logger="chirotool.run")

        def worker(log, progress=None):
            log("=== Phase PREP ===")
            progress(0, 100, "rename")
            return {"error": "Renommage refusé : les WAV sont déjà nommés"}

        dlg = self._dialog(tk_root, worker)
        try:
            assert _pump_until_done(tk_root, dlg)
            text = dlg.textbox.get("1.0", "end")
            assert "=== Phase PREP ===" in text
            assert "✗  Renommage refusé : les WAV sont déjà nommés" in text
            assert "Journal :" in text and "chirotool.log" in text
            assert "erreurs" in dlg.status_lbl.cget("text")
            assert not dlg.background_btn.winfo_ismapped()
            assert any("Renommage refusé" in r.getMessage()
                       for r in caplog.records)
        finally:
            dlg.destroy()

    def test_type_error_inside_worker_is_not_run_twice(self, tk_root):
        calls = []

        def worker(log, progress=None):
            calls.append(1)
            raise TypeError("bug interne pendant le travail")

        dlg = self._dialog(tk_root, worker)
        try:
            assert _pump_until_done(tk_root, dlg)
            assert calls == [1]
            assert "Échec" in dlg.status_lbl.cget("text")
        finally:
            dlg.destroy()

    def test_lines_from_worker_threads_reach_the_window(self, tk_root):
        import threading as _th

        from gui_runner import _capture_stdout

        def phase():
            from pipeline import _thread_stdout
            out = _thread_stdout()

            def child(i):
                print(f"  upload : {i}/3", file=out, flush=True)

            threads = [_th.Thread(target=child, args=(i,)) for i in (1, 2, 3)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            return {}

        def worker(log, progress=None):
            return _capture_stdout(phase, log)

        dlg = self._dialog(tk_root, worker, kind="upload")
        try:
            assert _pump_until_done(tk_root, dlg)
            text = dlg.textbox.get("1.0", "end")
            for i in (1, 2, 3):
                assert f"upload : {i}/3" in text
        finally:
            dlg.destroy()


class TestFetchLogIsReadable:
    def test_no_carriage_return_in_the_window(self, tmp_path, monkeypatch):
        from gui_runner import _capture_stdout
        from manifest import Manifest
        from pipeline import run_phase_fetch
        from vigiechiro_api import VigieChiroClient
        sess = tmp_path / "nuit"
        sess.mkdir()
        m = Manifest.load_or_create(sess)
        m.set_meta(vigiechiro_participation_id="p1")
        m.save(sess)

        def download(self, pid, dst, on_progress=None):
            for i in range(1, 4):
                on_progress(i, 3)
            Path(dst).write_bytes(b"x")
            return {"n_files": 1, "n_contacts": 12}

        monkeypatch.setattr(VigieChiroClient,
                            "download_observations_as_xlsx", download)
        lines: list[str] = []
        res = _capture_stdout(
            lambda: run_phase_fetch(sess, token="x" * 16), lines.append)
        assert res.get("n_contacts") == 12
        assert not any("\r" in line for line in lines)
        assert any("tableur téléchargé" in line and "12 contacts" in line
                   for line in lines)


class TestBatchPhase2Errors:
    """Un échec d'attente ou de téléchargement compte dans le bilan du lot."""

    def test_wait_error_is_an_error_row(self, monkeypatch):
        import logging
        from types import SimpleNamespace
        import credentials
        import gui_app
        import pipeline
        from pipeline import classify_batch_row
        monkeypatch.setattr(credentials, "load_token", lambda: "x" * 16)
        monkeypatch.setattr(pipeline, "run_phase_wait",
                            lambda *a, **k: {"phase": "wait",
                                             "error": "analyse non terminée"})
        entry = {"session": "n1",
                 "session_obj": SimpleNamespace(path=Path("n1"), name="n1"),
                 "result": {"phase": "upload"}}
        lines: list[str] = []
        gui_app.ChiroToolApp._run_waits_in_parallel(
            None, [entry], lines.append, None, logging)
        assert classify_batch_row(entry) == "error"
        assert "attente Tadarida" in entry["error"]

    def test_missing_token_marks_every_night(self, monkeypatch):
        import logging
        from types import SimpleNamespace
        import credentials
        import gui_app
        from pipeline import classify_batch_row
        monkeypatch.setattr(credentials, "load_token", lambda: None)
        entry = {"session": "n1",
                 "session_obj": SimpleNamespace(path=Path("n1"), name="n1"),
                 "result": {"phase": "upload"}}
        gui_app.ChiroToolApp._run_waits_in_parallel(
            None, [entry], lambda _l: None, None, logging)
        assert classify_batch_row(entry) == "error"


class TestExceptionMessagesAreKept:
    """« except … as e » : e est effacé à la fin du bloc. Une lambda lancée
    plus tard qui le lit lève NameError et le message est perdu."""

    def test_no_lambda_reads_a_cleared_exception(self):
        import ast
        root = Path(__file__).resolve().parents[1]
        bad = []
        for f in sorted(root.glob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for h in ast.walk(tree):
                if not (isinstance(h, ast.ExceptHandler) and h.name):
                    continue
                for n in ast.walk(h):
                    if not isinstance(n, ast.Lambda):
                        continue
                    names = {x.id for x in ast.walk(n.body)
                             if isinstance(x, ast.Name)}
                    params = {a.arg for a in n.args.args + n.args.kwonlyargs}
                    if h.name in names and h.name not in params:
                        bad.append(f"{f.name}:{n.lineno}")
        assert bad == []


class TestRepairLot3:
    """Lot 3 : Vérifier / Réparer sur une nuit préparée, diagnostic sans
    écriture, état portail conservé, drapeau analysé."""

    def _prepared_only(self, tmp_path):
        from manifest import Manifest
        session = tmp_path / "20260624_site130286_Z5_Pass2_enr23"
        (session / "Data_k").mkdir(parents=True)
        for i in range(3):
            (session / "Data_k" / f"f{i}.wav").write_bytes(b"RIFF")
        m = Manifest.load_or_create(session)
        m.set_meta(n_site_tadarida="130286", n_point_fixe="Z5")
        m.record_action("rename")
        m.record_action("te10")
        m.save(session)
        return session

    def test_participation_id_for_session(self, tmp_path):
        from manifest import Manifest
        from repair import participation_id_for_session
        session = self._prepared_only(tmp_path)
        assert participation_id_for_session(session) is None
        (session / "participation-fromxlsx-observations.xlsx").write_bytes(b"PK")
        assert participation_id_for_session(session) == "fromxlsx"
        m = Manifest.load(session)
        m.set_meta(vigiechiro_participation_id="frommanifest")
        m.save(session)
        assert participation_id_for_session(session) == "frommanifest"
        assert participation_id_for_session(session / "Data_k") == "frommanifest"

    def test_prepared_only_night_is_not_a_failure(self, tmp_path):
        from repair import (
            ACTION_NOOP, diagnose_and_repair_session, format_repair_report,
        )
        session = self._prepared_only(tmp_path)
        client = _FakeRepairClient(etat="", files=[])
        report = diagnose_and_repair_session(
            session, apply=False, client=client)
        assert report["not_uploaded"] is True
        assert report["suggested_actions"] == [ACTION_NOOP]
        # Ni portail, ni lecture des WAV pour une nuit jamais envoyée.
        assert client.list_calls == 0 and client.probe_calls == []
        assert report["local_wav_count"] == 0
        text = format_repair_report(report)
        assert "Nuit pas encore envoyée" in text
        assert "☁ Upload" in text
        assert "Couverture" not in text
        assert "meta.vigiechiro_participation_id" not in text

    def test_finished_night_coverage_is_not_claimed(self, tmp_path):
        from repair import diagnose_and_repair_session, format_repair_report
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav"], flags={"uploaded": True},
            xlsx=True)
        client = _FakeRepairClient(etat="FINI", files=[])
        report = diagnose_and_repair_session(
            session, apply=False, client=client)
        text = format_repair_report(report)
        assert "non listé (nuit déjà analysée)" in text
        assert "non comparée" in text
        assert "100 %" not in text
        assert "Serveur         : 0" not in text

    def test_xlsx_present_shows_analyzed(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={}, xlsx=True)
        report = diagnose_and_repair_session(
            session, apply=False, client=_FakeRepairClient(etat="FINI"))
        assert report["local_flags"]["analyzed"] is True

    def test_status_failure_keeps_known_portal_state(self, tmp_path):
        from registry import Registry
        from repair import diagnose_and_repair_session
        workspace = tmp_path / "ws"
        workspace.mkdir()
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": True}, xlsx=True)
        reg = Registry(workspace)
        try:
            reg.upsert_session({
                "id": session.name, "path": str(session),
                "canonical_name": session.name, "uploaded": 1, "analyzed": 1,
                "api_etat": "TERMINE", "last_api_sync_at": "2026-11-01T10:00:00",
            })
            client = _FakeRepairClient(etat="TERMINE", files=["a.wav"],
                                       fail_status=True)
            diagnose_and_repair_session(
                session, apply=True, client=client, registry=reg)
            row = reg.get_session(session.name)
            assert row["api_etat"] == "TERMINE"
            assert row["last_api_sync_at"] == "2026-11-01T10:00:00"
        finally:
            reg.close()

    def test_finished_night_flag_note_does_not_claim_coverage(self, tmp_path):
        from manifest import Manifest
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav"], flags={"uploaded": False}, xlsx=True)
        report = diagnose_and_repair_session(
            session, apply=True, client=_FakeRepairClient(etat="FINI"))
        assert "set_uploaded_true" in report["applied_actions"]
        notes = [a.notes for a in Manifest.load(session).actions
                 if a.type == "repair"]
        assert any("non comparés" in (n or "") for n in notes)
        assert not any("100 %" in (n or "") for n in notes)

    def test_fetch_sets_the_analyzed_flag(self):
        from manifest import Manifest
        m = Manifest()
        m.record_action("fetch_observations", status="error")
        assert m.flags["analyzed"] is False
        m.record_action("fetch_observations", status="ok")
        assert m.flags["analyzed"] is True
        assert m.is_done("analyze")


class TestRegistryLot4:
    """Lot 4 : le scan, l'import et la fusion n'effacent plus ce qui a été
    saisi dans le Registre."""

    def _night(self, tmp_path, name="20260624_site130286_Z5_Pass2_enr23",
               pid=None, **meta):
        from manifest import Manifest
        sess = tmp_path / "camp" / name
        sess.mkdir(parents=True)
        m = Manifest.load_or_create(sess)
        m.set_meta(n_site_tadarida="130286", n_point_fixe="Z5", n_passage=2,
                   date_debut="2026-06-24T21:00:00", nom_contrat="ASF", **meta)
        if pid:
            m.set_meta(vigiechiro_participation_id=pid)
        m.save(sess)
        return sess

    def _state(self, sess, **flags):
        d = {"name": sess.name, "path": str(sess), "campaign": "camp",
             "n_wav": 3, "total_bytes": 3000}
        d.update(flags)
        return d

    def test_rescan_keeps_registry_edits(self, tmp_path):
        import json as _json
        from registry import Registry
        sess = self._night(tmp_path)
        r = Registry(tmp_path / "ws")
        try:
            r.feed_from_scan([self._state(sess)])
            r.update_fields(sess.name, {
                "commentaires": "facturé en novembre",
                "custom_fields": _json.dumps({"facture": "F-12"}),
                "meteo_vent": "FAIBLE", "cp": "21000"})
            r.archive_session(sess.name)
            r.feed_from_scan([self._state(sess, n_wav=5)])
            row = r.get_session(sess.name)
            assert row["commentaires"] == "facturé en novembre"
            assert _json.loads(row["custom_fields"]) == {"facture": "F-12"}
            assert row["archived"] == 1 and row["etat_global"] == "archived"
            assert row["meteo_vent"] == "FAIBLE" and row["cp"] == "21000"
            assert row["n_wav"] == 5          # le disque reste lu
        finally:
            r.close()

    def test_rescan_does_not_lower_sent_or_analyzed(self, tmp_path):
        from registry import Registry
        sess = self._night(tmp_path)
        r = Registry(tmp_path / "ws")
        try:
            r.feed_from_scan([self._state(sess, flag_renamed=True)])
            r.update_fields(sess.name, {"uploaded": 1, "analyzed": 1})
            r.feed_from_scan([self._state(sess, flag_renamed=False)])
            row = r.get_session(sess.name)
            assert row["uploaded"] == 1 and row["analyzed"] == 1
            assert row["renamed"] == 0          # le disque fait foi
        finally:
            r.close()

    def test_scan_records_participation_and_keeps_identity(self, tmp_path):
        from manifest import Manifest
        from registry import Registry
        sess = self._night(tmp_path, pid="part42", n_serie="2MU08016")
        r = Registry(tmp_path / "ws")
        try:
            r.feed_from_scan([self._state(sess)])
            row = r.get_session(sess.name)
            assert row["vigiechiro_participation_id"] == "part42"
            assert row["n_serie"] == "2MU08016"
            # Un manifest qui perd la série ne l'efface pas du registre.
            m = Manifest.load(sess)
            m.meta.pop("n_serie")
            m.save(sess)
            r.feed_from_scan([self._state(sess)])
            assert r.get_session(sess.name)["n_serie"] == "2MU08016"
        finally:
            r.close()

    def test_renamed_folder_keeps_its_row(self, tmp_path):
        from registry import Registry
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({
                "id": "20260624", "path": str(tmp_path / "camp" / "20260624"),
                "n_site_tadarida": "130286", "n_point_fixe": "Z5",
                "n_passage": 2, "date_debut": "2026-06-24T21:00:00",
                "commentaires": "pose difficile"})
            sess = self._night(tmp_path)        # nom canonique, ancien absent
            res = r.feed_from_scan([self._state(sess)])
            assert res["moved"] == 1 and res["inserted"] == 0
            assert r.get_session("20260624") is None
            row = r.get_session(sess.name)
            assert row["commentaires"] == "pose difficile"
            assert row["session_path"] == str(sess)
        finally:
            r.close()

    def test_rename_follow_is_not_guessed_when_ambiguous(self, tmp_path):
        from registry import Registry
        r = Registry(tmp_path / "ws")
        try:
            for old in ("a", "b"):
                r.upsert_session({
                    "id": old, "path": str(tmp_path / old),
                    "n_site_tadarida": "130286", "n_point_fixe": "Z5",
                    "n_passage": 2, "date_debut": "2026-06-24"})
            sess = self._night(tmp_path)
            res = r.feed_from_scan([self._state(sess)])
            assert res["moved"] == 0 and res["inserted"] == 1
        finally:
            r.close()

    def test_custom_fields_decoding(self):
        import json as _json
        from registry import load_custom_fields
        assert load_custom_fields({"a": 1}) == {"a": 1}
        assert load_custom_fields('{"a": 1}') == {"a": 1}
        assert load_custom_fields(_json.dumps('{"a": 1}')) == {"a": 1}
        assert load_custom_fields("pas du json") == {}
        assert load_custom_fields(None) == {}

    def test_merge_keeps_custom_fields_and_ghost_source(self, tmp_path):
        import json as _json
        from registry import Registry
        src = Registry(tmp_path / "src")
        src.upsert_session({"id": "n1", "n_site_tadarida": "130286",
                            "custom_fields": {"facture": "F-1"}})
        src.upsert_session({"id": "ghost_p1", "source": "server",
                            "vigiechiro_participation_id": "p1"})
        db_path = src.db_path
        src.close()
        dst = Registry(tmp_path / "dst")
        try:
            dst.add_custom_column("facture", "Facture")
            dst.merge_from_db(db_path)
            row = dst.get_session("n1")
            assert _json.loads(row["custom_fields"]) == {"facture": "F-1"}
            assert dst.get_session("ghost_p1")["source"] == "server"
            dst.export_to_xlsx(tmp_path / "out.xlsx")      # ne plante plus
        finally:
            dst.close()

    def test_dedup_counts_and_protects(self, tmp_path):
        import json as _json
        from registry import Registry
        r = Registry(tmp_path / "ws")
        try:
            base = {"n_site_tadarida": "130286", "n_point_fixe": "Z5",
                    "n_passage": 2, "date_debut": "2026-06-24"}
            r.upsert_session({"id": "keep", "renamed": 1, **base})
            r.upsert_session({"id": "dup", **base,
                              "custom_fields": {"facture": "F-9"}})
            other = dict(base, n_point_fixe="Z6")
            r.upsert_session({"id": "p_a", **other,
                              "vigiechiro_participation_id": "A"})
            r.upsert_session({"id": "p_b", **other,
                              "vigiechiro_participation_id": "B"})
            r.upsert_session({"id": "vide"})
            r.upsert_session({"id": "commentee", "commentaires": "à garder"})
            r.upsert_session({"id": "liee",
                              "vigiechiro_participation_id": "C"})
            dry = r.deduplicate(dry_run=True)
            assert dry["merged"] == 1               # annoncé (disait 0)
            assert len(dry["conflicts"]) == 1       # A et B : pas fusionnées
            assert dry["deleted_orphans"] == 1 and dry["kept_orphans"] == 2
            r.deduplicate(dry_run=False)
            assert r.get_session("dup") is None
            assert _json.loads(r.get_session("keep")["custom_fields"]) == {
                "facture": "F-9"}
            for sid in ("p_a", "p_b", "commentee", "liee"):
                assert r.get_session(sid) is not None
            assert r.get_session("vide") is None
        finally:
            r.close()

    def test_import_completes_without_erasing(self):
        from registry import _import_updates
        existing = {"nom_contrat": "ASF", "n_serie": "", "commentaires": "x",
                    "uploaded": 1, "analyzed": 0}
        upd = _import_updates(existing, {
            "nom_contrat": "Autre", "n_serie": "2MU08016",
            "commentaires": "du Suivi", "analyzed": 1, "uploaded": 0})
        assert upd == {"n_serie": "2MU08016", "analyzed": 1}


def _png_bytes(color=(10, 120, 200)):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), color).save(buf, format="PNG")
    return buf.getvalue()


class TestTileCache:
    """Lot 5 : tuiles gardées sur disque, compatibles tkintermapview."""

    def test_put_get_fresh_and_stale(self, tmp_path):
        from tile_cache import TileCache
        c = TileCache(tmp_path / "map_cache.db", max_age_s=100)
        assert c.get(6, 32, 22, "srv") is None
        c.put(6, 32, 22, "srv", b"img", now=1000.0)
        assert c.get(6, 32, 22, "srv", now=1050.0) == (b"img", True)
        assert c.get(6, 32, 22, "srv", now=1200.0) == (b"img", False)
        c.close()

    def test_library_can_read_our_tiles(self, tmp_path):
        import sqlite3
        from tile_cache import TileCache
        db = tmp_path / "map_cache.db"
        c = TileCache(db)
        c.put(6, 32, 22, "srv", b"img")
        c.close()
        # Même requête que tkintermapview.request_image
        conn = sqlite3.connect(db)
        row = conn.execute(
            "SELECT t.tile_image FROM tiles t WHERE t.zoom=? AND t.x=? "
            "AND t.y=? AND t.server=?;", (6, 32, 22, "srv")).fetchone()
        conn.close()
        assert bytes(row[0]) == b"img"

    def test_offline_pack_tiles_count_as_fresh(self, tmp_path):
        import sqlite3
        from tile_cache import TileCache
        db = tmp_path / "map_cache.db"
        TileCache(db).close()
        c0 = TileCache(db)
        c0.get(0, 0, 0, "x")          # crée le schéma
        c0.close()
        conn = sqlite3.connect(db)
        conn.execute("INSERT INTO tiles VALUES (5, 1, 1, 'srv', ?)", (b"pack",))
        conn.commit()
        conn.close()
        c = TileCache(db)
        assert c.get(5, 1, 1, "srv") == (b"pack", True)
        c.close()

    def test_empty_file_from_old_versions_is_reused(self, tmp_path):
        from tile_cache import TileCache
        db = tmp_path / "map_cache.db"
        db.write_bytes(b"")            # état des versions précédentes
        c = TileCache(db)
        c.put(1, 1, 1, "srv", b"img")
        assert c.get(1, 1, 1, "srv")[0] == b"img"
        c.close()

    def test_prune_keeps_newest(self, tmp_path):
        from tile_cache import TileCache
        c = TileCache(tmp_path / "map_cache.db")
        for i in range(5):
            c.put(1, i, 0, "srv", b"img", now=float(i))
        assert c.prune(max_tiles=3) == 2
        assert c.get(1, 0, 0, "srv") is None
        assert c.get(1, 4, 0, "srv") is not None
        c.close()

    def test_unreadable_db_disables_cache(self, tmp_path):
        from tile_cache import TileCache
        bad = tmp_path / "map_cache.db"
        bad.write_bytes(b"pas une base sqlite" * 50)
        c = TileCache(bad)
        assert c.get(1, 1, 1, "srv") is None
        c.put(1, 1, 1, "srv", b"img")          # ne lève pas
        c.close()

    def test_host_slots_and_thread_sessions(self):
        import threading as _th
        from tile_cache import host_slots, thread_session
        assert host_slots("https://tile.openstreetmap.org/1/1/1.png")._initial_value == 2
        assert host_slots("https://data.geopf.fr/wmts?x=1")._initial_value == 4
        s1 = thread_session("UA")
        assert thread_session("UA") is s1
        other = []
        th = _th.Thread(target=lambda: other.append(thread_session("UA")))
        th.start()
        th.join()
        assert other[0] is not s1
        assert s1.headers["User-Agent"] == "UA"


class TestRequestMapTile:
    """Lot 5 : la fonction branchée sur la carte lit et écrit le cache."""

    def _dummy(self, db):
        class Dummy:
            tile_server = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
            overlay_tile_server = None
            running = True
            empty_tile_image = "empty"
            tile_size = 256
            use_database_only = False
            max_zoom = 19

        d = Dummy()
        d.tile_image_cache = {}
        d.database_path = str(db)
        return d

    def test_cached_tile_is_served_without_network(self, tk_root, tmp_path,
                                                   monkeypatch):
        import gui_map
        from tile_cache import cache_for
        db = tmp_path / "map_cache.db"
        dummy = self._dummy(db)
        cache_for(db).put(6, 32, 22, dummy.tile_server, _png_bytes())

        def no_network(url):
            raise AssertionError("réseau appelé pour une tuile en cache")

        monkeypatch.setattr(gui_map, "fetch_map_tile", no_network)
        out = gui_map._request_map_tile(dummy, 6, 32, 22)
        assert out != "empty"
        assert dummy.tile_image_cache["63222"] is out

    def test_downloaded_tile_is_written_to_disk(self, tk_root, tmp_path,
                                                monkeypatch):
        import gui_map
        from tile_cache import cache_for
        db = tmp_path / "map_cache.db"
        dummy = self._dummy(db)
        png = _png_bytes()
        monkeypatch.setattr(gui_map, "fetch_map_tile", lambda url: png)
        assert gui_map._request_map_tile(dummy, 7, 1, 2) != "empty"
        assert cache_for(db).get(7, 1, 2, dummy.tile_server) == (png, True)

    def test_stale_tile_is_served_when_network_fails(self, tk_root, tmp_path,
                                                     monkeypatch):
        import requests
        import gui_map
        from tile_cache import cache_for
        db = tmp_path / "map_cache.db"
        dummy = self._dummy(db)
        cache_for(db).put(6, 3, 3, dummy.tile_server, _png_bytes(), now=0.0)

        def down(url):
            raise requests.ConnectionError("hors ligne")

        monkeypatch.setattr(gui_map, "fetch_map_tile", down)
        assert gui_map._request_map_tile(dummy, 6, 3, 3) != "empty"

    def test_blocked_tile_is_never_written(self, tmp_path, monkeypatch):
        import requests
        import gui_map
        from tile_cache import cache_for
        db = tmp_path / "map_cache.db"
        dummy = self._dummy(db)

        def blocked(url):
            raise requests.HTTPError("tuile refusee HTTP 200")

        monkeypatch.setattr(gui_map, "fetch_map_tile", blocked)
        assert gui_map._request_map_tile(dummy, 6, 4, 4) == "empty"
        assert cache_for(db).get(6, 4, 4, dummy.tile_server) is None


class TestMapSitesCache:
    """Lot 5 : les sites s'affichent tout de suite, liés au jeton."""

    def test_roundtrip_bound_to_token(self, tmp_path, monkeypatch):
        import json as _json
        import gui_map
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        sites = [{"id": "s1", "numero": "130286", "is_mine": True,
                  "points": [{"nom": "Z5", "lat": 47.1, "lon": 4.9}]}]
        gui_map.save_sites_cache("TOKEN_A" * 4, sites)
        assert gui_map.load_sites_cache("TOKEN_A" * 4) == sites
        assert gui_map.load_sites_cache("TOKEN_B" * 4) is None
        assert gui_map.load_sites_cache(None) is None
        raw = gui_map._sites_cache_path().read_text(encoding="utf-8")
        assert "TOKEN_A" not in raw            # le jeton n'est pas écrit
        assert _json.loads(raw)["token"] == gui_map.token_fingerprint(
            "TOKEN_A" * 4)

    def test_cache_expires(self, tmp_path, monkeypatch):
        import time as _time
        import gui_map
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        gui_map.save_sites_cache("T" * 32, [{"id": "s"}])
        later = _time.time() + (gui_map.SITES_CACHE_MAX_AGE_DAYS + 1) * 86400
        assert gui_map.load_sites_cache("T" * 32, now=later) is None

    def test_add_point_without_reload(self):
        import gui_map
        sites = [{"id": "s1", "numero": "130286", "is_mine": True,
                  "points": [{"nom": "Z5", "lat": 1.0, "lon": 2.0}]}]
        gui_map.add_point_to_sites(sites, site_id="s1", numero="130286",
                                   point_name="Z6", lat=1.1, lon=2.1,
                                   is_mine=True)
        assert [p["nom"] for p in sites[0]["points"]] == ["Z5", "Z6"]
        gui_map.add_point_to_sites(sites, site_id="s1", numero="130286",
                                   point_name="z6", lat=1.1, lon=2.1,
                                   is_mine=True)
        assert len(sites[0]["points"]) == 2        # pas de doublon
        gui_map.add_point_to_sites(sites, site_id="s9", numero="12345",
                                   point_name="A1", lat=3.0, lon=4.0,
                                   is_mine=False)
        assert sites[1]["numero"] == "012345"
        assert sites[1]["is_mine"] is False


class TestReviewLots1To4:
    """Corrections issues de la revue indépendante des lots 1 à 4."""

    def test_meta_is_checked_even_when_form_point_matches(self, tmp_path):
        """Méta Z4, formulaire Z5, fichiers Z5 : la méta est refusée."""
        from manifest import Manifest
        from pipeline import files_identity_conflict, run_phase_upload
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point="Z5", suffix="_000")
        diffs, _ = files_identity_conflict(sess, _lot1_meta("Z4"), point="Z5")
        assert diffs == [("point", "Z4", "Z5")]
        diffs, _ = files_identity_conflict(sess, _lot1_meta("Z5"), point="Z4")
        assert diffs == [("point du formulaire de participation", "Z4", "Z5")]
        m = Manifest.load_or_create(sess)
        m.set_meta(participation_payload={"point": "Z5"})
        m.save(sess)
        res = run_phase_upload(sess, _lot1_meta("Z4"), dry_run=False,
                               token="x" * 16)
        assert res.get("identity_conflict") is True

    def test_alignment_writes_a_complete_meta(self, tmp_path, monkeypatch):
        """Nuit sans manifest : après « Oui », la méta est complète et ne
        relit plus le Suivi (la question revenait en boucle)."""
        from types import SimpleNamespace
        import gui_app
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _lot1_wav(sess, point="Z5")
        monkeypatch.setattr(gui_app.messagebox, "askyesno", lambda *a, **k: True)
        monkeypatch.setattr(gui_app.messagebox, "showinfo", lambda *a, **k: None)
        fake_self = SimpleNamespace(_after_phase_done=lambda r: None)
        state = SimpleNamespace(path=sess, name=sess.name)
        ok = gui_app.ChiroToolApp._files_identity_ok(
            fake_self, state, _lot1_meta("Z4"), action="Préparer",
            data_k_first=False)
        assert ok is False
        meta = Manifest.load(sess).meta
        for key in ("n_site_tadarida", "n_point_fixe", "n_passage",
                    "n_enregistreur", "n_serie", "date_debut"):
            assert key in meta, key
        assert meta["n_point_fixe"] == "Z5"

    def test_alignment_on_another_square_drops_the_participation(self):
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        m = Manifest()
        m.set_meta(n_site_tadarida="130287", n_point_fixe="Z5", n_passage=2,
                   vigiechiro_participation_id="P_OLD",
                   vigiechiro_participation_date="2026-06-24")
        changed = align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2})
        assert "participation de l'ancien carré écartée" in changed
        assert "vigiechiro_participation_id" not in m.meta
        assert "vigiechiro_participation_date" not in m.meta
        # Point seul : la participation reste (son point est corrigé).
        m2 = Manifest()
        m2.set_meta(n_site_tadarida="130286", n_point_fixe="Z4", n_passage=2,
                    vigiechiro_participation_id="P1")
        align_manifest_on_files(m2, {"site": "130286", "point": "Z5",
                                     "passage": 2})
        assert m2.meta["vigiechiro_participation_id"] == "P1"

    def _existing_participation(self, tmp_path, monkeypatch, *, pending):
        from types import SimpleNamespace
        from manifest import Manifest
        from vigiechiro_api import VigieChiroClient
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point="Z5", suffix="_000")
        m = Manifest.load_or_create(sess)
        m.set_meta(vigiechiro_site_id="site1",
                   vigiechiro_participation_id="P1",
                   vigiechiro_participation_date="2026-06-24",
                   participation_payload={"point": "Z5",
                                          "date_debut": "2026-06-24T21:00:00"})
        if pending:
            m.set_meta(participation_point_pending="Z5")
        m.save(sess)
        edits = []
        monkeypatch.setattr(VigieChiroClient, "me",
                            lambda self: {"_id": "moi"})
        monkeypatch.setattr(
            VigieChiroClient, "get_participation",
            lambda self, pid: SimpleNamespace(
                raw={"_id": pid, "observateur": {"_id": "moi"},
                     "point": "Z4"}))
        monkeypatch.setattr(
            VigieChiroClient, "edit_participation",
            lambda self, pid, **kw: edits.append((pid, kw)) or {})
        monkeypatch.setattr(VigieChiroClient, "participation_status",
                            lambda self, pid: {"etat": "FINI"})
        return sess, edits

    def test_point_is_patched_once_after_alignment(self, tmp_path,
                                                    monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        sess, edits = self._existing_participation(
            tmp_path, monkeypatch, pending=True)
        run_phase_upload(sess, _lot1_meta("Z5"), dry_run=False, token="x" * 16)
        assert edits == [("P1", {"point": "Z5"})]
        assert "participation_point_pending" not in Manifest.load(sess).meta
        run_phase_upload(sess, _lot1_meta("Z5"), dry_run=False, token="x" * 16)
        assert len(edits) == 1                 # pas de 2e PATCH

    def test_no_patch_on_a_plain_resume(self, tmp_path, monkeypatch):
        """2e relecture : un Upload de reprise ne renvoie pas de PATCH."""
        from pipeline import run_phase_upload
        sess, edits = self._existing_participation(
            tmp_path, monkeypatch, pending=False)
        run_phase_upload(sess, _lot1_meta("Z5"), dry_run=False, token="x" * 16)
        run_phase_upload(sess, _lot1_meta("Z5"), dry_run=False, token="x" * 16)
        assert edits == []

    def test_archived_row_does_not_follow_a_renamed_folder(self, tmp_path):
        from manifest import Manifest
        from registry import Registry
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({
                "id": "ancien", "path": str(tmp_path / "ancien"),
                "n_site_tadarida": "130286", "n_point_fixe": "Z5",
                "n_passage": 2, "date_debut": "2026-06-24", "archived": 1})
            sess = tmp_path / "camp" / "20260624_site130286_Z5_Pass2_enr23"
            sess.mkdir(parents=True)
            m = Manifest.load_or_create(sess)
            m.set_meta(n_site_tadarida="130286", n_point_fixe="Z5",
                       n_passage=2, date_debut="2026-06-24T21:00:00")
            m.save(sess)
            res = r.feed_from_scan([{"name": sess.name, "path": str(sess),
                                     "campaign": "camp"}])
            assert res["moved"] == 0 and res["inserted"] == 1
            assert any(s["id"] == sess.name for s in r.all_sessions())
        finally:
            r.close()


class TestSecondReview:
    """Corrections de la 2e relecture (lot 5 et suites des lots 1 à 4)."""

    def test_correct_manifest_square_keeps_its_participation(
            self, tmp_path, monkeypatch):
        """Manifest juste (carré des fichiers) mais Suivi faux : pas de
        « supprime ta participation »."""
        from types import SimpleNamespace
        import gui_app
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _lot1_wav(sess, site="130286", point="Z5")
        m = Manifest.load_or_create(sess)
        m.set_meta(n_site_tadarida="130286", n_point_fixe="Z5", n_passage=2,
                   vigiechiro_participation_id="P_OK",
                   vigiechiro_site_id="site_ok")
        m.save(sess)
        shown = []
        monkeypatch.setattr(gui_app.messagebox, "askyesno", lambda *a, **k: True)
        monkeypatch.setattr(gui_app.messagebox, "showinfo",
                            lambda title, msg, **k: shown.append(msg))
        gui_app.ChiroToolApp._files_identity_ok(
            SimpleNamespace(_after_phase_done=lambda r: None),
            SimpleNamespace(path=sess, name=sess.name),
            _lot1_meta("Z5", site="130287"), action="Upload",
            data_k_first=True)
        meta = Manifest.load(sess).meta
        assert meta["vigiechiro_participation_id"] == "P_OK"
        assert meta["vigiechiro_site_id"] == "site_ok"
        assert meta["n_serie"] == "2MU08016"          # complété
        assert not any("supprime" in s for s in shown)

    def test_form_point_equal_to_meta_is_not_doubled(self, tmp_path):
        from pipeline import files_identity_conflict
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point="Z5", suffix="_000")
        diffs, _ = files_identity_conflict(sess, _lot1_meta("Z4"), point="Z4")
        assert diffs == [("point", "Z4", "Z5")]

    def _dummy(self, db, **kw):
        class Dummy:
            tile_server = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
            overlay_tile_server = None
            running = True
            empty_tile_image = "empty"
            tile_size = 256
            use_database_only = False
            max_zoom = 19

        d = Dummy()
        d.tile_image_cache = {}
        d.database_path = str(db)
        for k, v in kw.items():
            setattr(d, k, v)
        return d

    def _http_error(self, status):
        import requests

        class Resp:
            status_code = status

        return requests.HTTPError(f"HTTP {status}", response=Resp())

    def test_server_error_serves_the_stale_tile(self, tk_root, tmp_path,
                                                monkeypatch):
        import gui_map
        from tile_cache import cache_for
        db = tmp_path / "map_cache.db"
        dummy = self._dummy(db)
        cache_for(db).put(6, 5, 5, dummy.tile_server, _png_bytes(), now=0.0)
        err = self._http_error(503)

        def fail(url):
            raise err

        monkeypatch.setattr(gui_map, "fetch_map_tile", fail)
        assert gui_map._request_map_tile(dummy, 6, 5, 5) != "empty"

    def test_transient_error_without_cache_is_not_remembered(
            self, tmp_path, monkeypatch):
        import gui_map
        dummy = self._dummy(tmp_path / "map_cache.db")
        err = self._http_error(429)

        def fail(url):
            raise err

        monkeypatch.setattr(gui_map, "fetch_map_tile", fail)
        assert gui_map._request_map_tile(dummy, 6, 6, 6) == "empty"
        assert "666" not in dummy.tile_image_cache   # sera redemandée

    def test_database_only_serves_old_tiles(self, tk_root, tmp_path,
                                            monkeypatch):
        import gui_map
        from tile_cache import cache_for
        db = tmp_path / "map_cache.db"
        dummy = self._dummy(db, use_database_only=True)
        cache_for(db).put(6, 7, 7, dummy.tile_server, _png_bytes(), now=0.0)
        monkeypatch.setattr(gui_map, "fetch_map_tile",
                            lambda url: (_ for _ in ()).throw(AssertionError))
        assert gui_map._request_map_tile(dummy, 6, 7, 7) != "empty"

    def test_outdated_site_refresh_is_ignored(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        import gui_map
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        current = [{"id": "s1", "points": [{"nom": "A"}, {"nom": "B"}]}]
        panel = SimpleNamespace(_sites_load_seq=2, _sites_cache=current)
        gui_map.MapPanel._on_sites_refreshed(
            panel, [{"id": "s1", "points": [{"nom": "A"}]}], False,
            seq=1, token="T" * 32)
        assert panel._sites_cache is current
        assert gui_map.load_sites_cache("T" * 32) is None   # rien d'écrit


def _real_wav(path: Path, seconds: float = 0.2, sr: int = 384000):
    import wave as _wave
    path.parent.mkdir(parents=True, exist_ok=True)
    with _wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * int(sr * seconds))


class TestEndToEndFindings:
    """Défauts trouvés par les parcours de bout en bout."""

    def test_raw_night_row_follows_the_renamed_folder(self, tmp_path,
                                                      monkeypatch):
        """Parcours habituel : scan de la nuit brute (ligne sans carré ni
        point), commentaire, Préparer (vrai renommage), nouveau scan."""
        monkeypatch.setattr("te10.RUST_ENGINE", False)
        from chiro_core import analyze_session
        from pipeline import run_phase_prep
        from registry import Registry
        raw = tmp_path / "camp" / "Nuit_brute"
        _real_wav(raw / "Data" / "2MU08016_20260624_213000.wav")
        r = Registry(tmp_path / "ws")
        try:
            r.feed_from_scan([analyze_session(raw)])
            r.update_fields("Nuit_brute", {"commentaires": "batterie faible"})
            res = run_phase_prep(raw, _lot1_meta("Z5"), dry_run=False,
                                 force=False)
            te_step = next(s for s in res["steps"] if s["step"] == "te10")
            assert te_step["engine"] == "python"
            new_path = Path(res["final_session_path"])
            assert new_path.name != "Nuit_brute"
            fed = r.feed_from_scan([analyze_session(new_path)])
            assert fed["moved"] == 1 and fed["inserted"] == 0
            assert r.get_session("Nuit_brute") is None
            row = r.get_session(new_path.name)
            assert row["commentaires"] == "batterie faible"
            assert row["n_point_fixe"] == "Z5"
        finally:
            r.close()

    def test_unreadable_portal_state_does_not_propose_a_relaunch(
            self, tmp_path):
        from repair import ACTION_TRIGGER, diagnose_and_repair_session
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav"], flags={"uploaded": False})
        client = _FakeRepairClient(etat="", files=["a.wav", "b.wav"],
                                   fail_status=True)
        report = diagnose_and_repair_session(
            session, apply=False, client=client)
        assert ACTION_TRIGGER not in report["suggested_actions"]
        assert any("illisible" in n for n in report["notes"])

    def test_prep_window_shows_a_summary(self, tmp_path, monkeypatch):
        monkeypatch.setattr("te10.RUST_ENGINE", False)
        from gui_runner import run_prep
        raw = tmp_path / "camp" / "nuit"
        _real_wav(raw / "2MU08016_20260624_213000.wav")
        lines: list[str] = []
        run_prep(raw, _lot1_meta("Z5"))(lines.append, None)
        text = "\n".join(lines)
        assert "rename : 1 OK" in text
        assert "te10   : 1 écrits" in text

    def _fake_app(self, monkeypatch, meta, answers):
        from types import MethodType, SimpleNamespace
        import gui_app
        asked = []

        def ask(title, msg, **k):
            asked.append(title)
            return answers

        monkeypatch.setattr(gui_app.messagebox, "askyesno", ask)
        monkeypatch.setattr(gui_app.messagebox, "showinfo",
                            lambda title, msg, **k: asked.append(title))
        monkeypatch.setattr(gui_app, "load_token", lambda: "x" * 32)
        fake = SimpleNamespace(
            _run_dialogs={},
            _refuse_if_this_night_is_running=lambda s: False,
            _reveal_run_dialog=lambda key: False,
            _resolve_meta_interactive=lambda s: meta,
            _after_phase_done=lambda r: None,
            _cached_participation_point=gui_app.ChiroToolApp._cached_participation_point,
        )
        fake._files_identity_ok = MethodType(
            gui_app.ChiroToolApp._files_identity_ok, fake)
        return fake, asked

    def test_prep_button_checks_files_before_anything(self, tmp_path,
                                                       monkeypatch):
        import gui_app
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _lot1_wav(sess, point="Z5")
        fake, asked = self._fake_app(monkeypatch, _lot1_meta("Z4"), False)
        gui_app.ChiroToolApp._run_prep(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert asked == ["Métadonnées différentes des fichiers"]
        assert Manifest.load(sess) is None          # rien d'écrit

    def test_prep_button_on_a_prepared_night(self, tmp_path, monkeypatch):
        import gui_app
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _lot1_wav(sess, point="Z5")
        m = Manifest.load_or_create(sess)
        m.record_action("rename")
        m.record_action("te10")
        m.save(sess)
        fake, asked = self._fake_app(monkeypatch, _lot1_meta("Z5"), True)
        gui_app.ChiroToolApp._run_prep(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert asked == ["Nuit déjà préparée"]
        assert fake._run_dialogs == {}

    def test_upload_button_checks_files_before_the_form(self, tmp_path,
                                                         monkeypatch):
        import gui_app
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point="Z5", suffix="_000")
        fake, asked = self._fake_app(monkeypatch, _lot1_meta("Z4"), False)
        monkeypatch.setattr(
            "gui_participation_wizard.open_participation_wizard",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("formulaire")))
        gui_app.ChiroToolApp._run_upload(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert asked == ["Métadonnées différentes des fichiers"]


class TestLot6Api:
    """Lot 6 élargi : API du portail et robustesse."""

    # -- Points acceptés par le portail ----------------------------------
    @pytest.mark.parametrize("point,ok", [
        ("A1", True), ("H2", True), ("z1", True), ("Z12", True),
        ("C3", False), ("I1", False), ("Z0", False), ("Z", False)])
    def test_portal_points(self, point, ok):
        from naming import point_accepted_by_portal
        assert point_accepted_by_portal(point) is ok

    def test_meta_with_a_refused_point_is_blocked(self):
        from naming import validate_meta
        errs = validate_meta(_lot1_meta("C3"))
        assert any("A1 à H2" in e for e in errs)
        assert not validate_meta(_lot1_meta("Z5"))

    # -- Pas de relance aveugle d'une création ---------------------------
    class _Resp:
        def __init__(self, code, body=None):
            import json as _json
            self.status_code = code
            self.headers = {"Content-Type": "application/json"}
            self.content = _json.dumps(body or {}).encode()
            self.text = self.content.decode()

        def json(self):
            import json as _json
            return _json.loads(self.text)

    def _client(self, monkeypatch, responses):
        import vigiechiro_api
        from vigiechiro_api import VigieChiroClient
        monkeypatch.setattr(vigiechiro_api.time, "sleep", lambda s: None)
        c = VigieChiroClient("A" * 32)
        calls = []

        def request(method, url, **kw):
            calls.append((method, url, kw.get("params")))
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        c.session.request = request
        return c, calls

    def test_read_timeout_on_create_is_not_retried(self, monkeypatch):
        import requests
        from vigiechiro_api import NetworkError
        c, calls = self._client(monkeypatch, [
            requests.exceptions.ReadTimeout("lent"), self._Resp(201)])
        with pytest.raises(NetworkError):
            c._request("POST", "/sites/aaaaaaaaaaaaaaaaaaaaaaaa/participations", json={},
                       retry_ambiguous=False)
        assert len(calls) == 1

    def test_server_error_on_create_is_not_retried(self, monkeypatch):
        from vigiechiro_api import ApiError
        c, calls = self._client(monkeypatch, [self._Resp(503), self._Resp(201)])
        with pytest.raises(ApiError, match="HTTP 503"):
            c._request("POST", "/participations/aaaaaaaaaaaaaaaaaaaaaaaa/compute",
                       retry_ambiguous=False)
        assert len(calls) == 1

    def test_connection_refused_is_still_retried(self, monkeypatch):
        import requests
        c, calls = self._client(monkeypatch, [
            requests.exceptions.ConnectTimeout("pas de route"),
            self._Resp(200, {"ok": True})])
        assert c._request("POST", "/sites", json={},
                          retry_ambiguous=False) == {"ok": True}
        assert len(calls) == 2

    def test_reads_are_still_retried(self, monkeypatch):
        c, calls = self._client(monkeypatch, [
            self._Resp(503), self._Resp(200, {"ok": True})])
        assert c._request("GET", "/moi") == {"ok": True}
        assert len(calls) == 2

    def test_creation_calls_do_not_retry(self, monkeypatch):
        from datetime import datetime
        from vigiechiro_api import VigieChiroClient
        seen = []
        c = VigieChiroClient("A" * 32)
        c._request = lambda method, path, **kw: seen.append(
            (path, kw.get("retry_ambiguous"))) or {"_id": "x"}
        c.create_participation("s1", date_debut=datetime(2026, 6, 24, 21),
                               date_fin=datetime(2026, 6, 25, 6), point="Z5")
        c.trigger_compute("p1")
        assert seen and all(flag is False for _p, flag in seen)

    # -- me() : jamais le premier utilisateur venu ------------------------
    def test_me_never_picks_a_user_from_a_list(self):
        from vigiechiro_api import ApiError, NotFoundError, VigieChiroClient
        c = VigieChiroClient("A" * 32)
        paths = []

        def req(method, path, **kw):
            paths.append(path)
            if path == "/utilisateurs":
                return {"_items": [{"_id": "quelquun", "email": "x"}]}
            raise NotFoundError(path)
        c._request = req
        with pytest.raises(ApiError):
            c.me()
        assert "/utilisateurs" not in paths

    # -- Reprise d'upload : pieces_jointes --------------------------------
    def test_upload_listing_uses_attachments(self):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)
        seen = []

        def req(method, path, **kw):
            seen.append((path, kw.get("params")))
            assert path == "/participations/p1/pieces_jointes"
            return {"_items": [
                {"titre": "a.wav", "disponible": True},
                {"titre": "b.wav", "disponible": False},   # envoi inachevé
                {"titre": "a.wav", "disponible": True}],
                "_meta": {"total": 3}}
        c._request = req
        assert c.list_participation_files("p1") == ["a.wav"]
        assert seen[0][1]["wav"] == "true"
        assert len(seen) == 1

    def test_upload_listing_unknown_participation_is_empty(self):
        """Le portail n'a pas de liste GET /fichiers : une participation
        introuvable donne une liste vide, en une seule requête."""
        from vigiechiro_api import NotFoundError, VigieChiroClient
        c = VigieChiroClient("A" * 32)
        paths = []

        def req(method, path, **kw):
            paths.append(path)
            raise NotFoundError(path)
        c._request = req
        assert c.list_participation_files("p1") == []
        assert paths == ["/participations/p1/pieces_jointes"]

    def test_attachment_listing_network_error_is_raised(self):
        from vigiechiro_api import NetworkError, VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def req(method, path, **kw):
            raise NetworkError("coupure")
        c._request = req
        with pytest.raises(NetworkError):
            c.list_participation_files("p1")

    # -- Cause d'une erreur Tadarida --------------------------------------
    def test_treatment_error_summary(self):
        from vigiechiro_api import treatment_error_summary
        trace = "Traceback (most recent call last):\n  File x\nValueError: WAV vide\n\n"
        assert treatment_error_summary(
            {"etat": "ERREUR", "message": trace}) == "ValueError: WAV vide"
        assert treatment_error_summary({"etat": "FINI", "message": trace}) is None
        assert treatment_error_summary({"etat": "ERREUR"}) is None
        assert treatment_error_summary(None) is None
        assert len(treatment_error_summary(
            {"etat": "ERREUR", "message": "x" * 900})) == 300

    def test_wait_error_carries_the_cause(self, tmp_path, monkeypatch):
        import pipeline
        from manifest import Manifest
        m = Manifest.load_or_create(tmp_path)
        m.set_meta(vigiechiro_participation_id="p1")
        m.save(tmp_path)

        class Client:
            last_treatment_message = "ValueError: WAV vide"

            def __init__(self, token):
                pass

            def wait_for_completion(self, pid, **kw):
                return "ERREUR"
        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", Client)
        out = pipeline.run_phase_wait(tmp_path, "A" * 32, poll_interval=1)
        assert "WAV vide" in out["error"]

    def test_retry_state_is_not_relaunched(self, tmp_path):
        from manifest import Manifest
        from pipeline import _finish_upload_with_trigger

        class Client:
            def participation_status(self, pid):
                return {"etat": "RETRY"}

            def trigger_compute(self, pid):
                raise AssertionError("le serveur relance lui-même")

        result = _finish_upload_with_trigger(
            Client(), Manifest.load_or_create(tmp_path), tmp_path,
            {"phase": "upload", "steps": []}, part_id="pid", stats={})
        assert "error" not in result

    def test_compute_timeout_with_a_started_job_is_a_success(self, tmp_path):
        from manifest import Manifest
        from pipeline import _finish_upload_with_trigger
        from vigiechiro_api import NetworkError

        class Client:
            calls = 0

            def participation_status(self, pid):
                Client.calls += 1
                return {"etat": None if Client.calls == 1 else "PLANIFIE"}

            def trigger_compute(self, pid):
                raise NetworkError("délai de lecture dépassé")

        result = _finish_upload_with_trigger(
            Client(), Manifest.load_or_create(tmp_path), tmp_path,
            {"phase": "upload", "steps": []}, part_id="pid", stats={})
        assert "error" not in result
        assert Manifest.load(tmp_path).is_done("upload")

    def test_repair_shows_the_failure_cause(self, tmp_path):
        from repair import diagnose_and_repair_session
        session = _session_with_manifest(tmp_path, wavs=["a.wav"])

        class Client(_FakeRepairClient):
            def participation_status(self, pid):
                return {"id": pid, "etat": "ERREUR", "date": None,
                        "has_bilan": False, "message": "ValueError: WAV vide"}

        report = diagnose_and_repair_session(
            session, apply=False, client=Client(files=["a.wav"]))
        assert any("WAV vide" in n for n in report["notes"])

    # -- Doublon de participation : participations du carré ---------------
    def _dup_client(self, site_items, account_items=None, me_id="moi"):
        class Client:
            account_calls = 0

            def me(self):
                if me_id is None:
                    raise RuntimeError("pas de profil")
                return {"_id": me_id}

            def iter_site_participations(self, site_id):
                return iter(site_items)

            def iter_participations(self, mine_only=True):
                Client.account_calls += 1
                return iter(account_items or [])
        return Client()

    def test_duplicate_found_among_the_square_participations(self):
        from pipeline import _find_existing_participation
        c = self._dup_client([
            {"_id": "autre", "observateur": "lui", "point": "Z5",
             "date_debut": "2026-06-24T21:30:00"},
            {"_id": "mien", "observateur": {"_id": "moi"}, "point": "z5",
             "date_debut": "2026-06-24T21:30:00"}])
        found = _find_existing_participation(
            c, site_id="s1", point="Z5", date_debut="2026-06-24T22:00:00")
        assert found["_id"] == "mien"
        assert c.account_calls == 0          # pas de parcours du compte

    def test_other_observer_is_never_reused(self):
        from pipeline import _find_existing_participation
        c = self._dup_client([{"_id": "autre", "observateur": "lui",
                               "point": "Z5", "date_debut": "2026-06-24"}])
        assert _find_existing_participation(
            c, site_id="s1", point="Z5", date_debut="2026-06-24") is None

    def test_without_profile_the_account_is_scanned(self):
        from pipeline import _find_existing_participation
        c = self._dup_client([], account_items=[
            {"_id": "mien", "site": "s1", "point": "Z5",
             "date_debut": "2026-06-24T21:30:00"}], me_id=None)
        found = _find_existing_participation(
            c, site_id="s1", point="Z5", date_debut="2026-06-24")
        assert found["_id"] == "mien"


class TestLot7Activity:
    """Lot 7 : onglet Activité, un tableur par participation."""

    def _xlsx(self, path: Path, n_rows: int):
        import openpyxl
        path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                   "observateur_taxon", "validateur_taxon"])
        for i in range(n_rows):
            ws.append([f"Car130286-2026-Pass2-Z5-2MU08016_20260624_2230{i:02d}_000.wav",
                       "Pippip", 0.9, None, None])
        wb.save(path)

    def test_validation_copy_is_not_added_to_the_download(self, tmp_path):
        import os
        import time
        from activity_graph import discover_activity_sources
        sess = tmp_path / "camp" / "nuit"
        raw = sess / "participation-p1-observations.xlsx"
        kg = sess / "participation-p1-observations_KG.xlsx"
        self._xlsx(raw, 3)
        self._xlsx(kg, 3)
        os.utime(raw, (time.time() - 60, time.time() - 60))
        found = discover_activity_sources(tmp_path)
        assert found == [kg]
        agg = _aggregate_files(found, bin_minutes=30)
        assert sum(sum(b) for b in agg.values()) == 3

    def test_other_participations_are_all_kept(self, tmp_path):
        from activity_graph import discover_activity_sources
        a = tmp_path / "n1" / "participation-p1-observations.xlsx"
        b = tmp_path / "n2" / "participation-p2-observations.xlsx"
        cleanup = tmp_path / "n2" / "participation-p2-observations_cleanup.xlsx"
        for p in (a, b, cleanup):
            self._xlsx(p, 1)
        assert discover_activity_sources(tmp_path) == [a, b]

    def test_backup_copy_elsewhere_is_counted_once(self, tmp_path):
        from activity_graph import discover_activity_sources
        a = tmp_path / "n1" / "participation-p1-observations.xlsx"
        b = tmp_path / "sauvegarde" / "participation-p1-observations.xlsx"
        self._xlsx(a, 1)
        self._xlsx(b, 1)
        assert len(discover_activity_sources(tmp_path)) == 1

    def test_threshold_is_greyed_with_observer_taxa(self):
        from types import SimpleNamespace
        import gui_activity
        states = []
        panel = SimpleNamespace(
            _only_validated=False, _use_mnhn=False, _observer_taxon=True,
            _min_tadarida_prob=0.8, _bin_minutes=30, _chiros_only=False,
            conf_menu=SimpleNamespace(configure=lambda **k: states.append(k)))
        cls = gui_activity.ActivityPanel
        panel._threshold_applies = lambda: cls._threshold_applies(panel)
        cls._sync_conf_menu(panel)
        assert states == [{"state": "disabled"}]
        assert cls._agg_kwargs(panel)["min_tadarida_prob"] is None
        panel._observer_taxon = False
        assert cls._agg_kwargs(panel)["min_tadarida_prob"] == 0.8


class TestMapSpeed:
    """Carte : pages en parallèle, points anticipés, commune officielle."""

    def _paged_client(self, total, page_size=99, delay=0.0, fail_page=None):
        import threading
        import time
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)
        state = {"active": 0, "peak": 0, "pages": []}
        lock = threading.Lock()

        def req(method, path, params=None, **kw):
            n = params["page"]
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
                state["pages"].append(n)
            try:
                time.sleep(delay)
                if n == fail_page:
                    raise RuntimeError("page perdue")
                start = (n - 1) * page_size
                items = [{"i": i} for i in range(start, min(start + page_size, total))]
                return {"_items": items, "_meta": {"total": total}}
            finally:
                with lock:
                    state["active"] -= 1
        c._request = req
        return c, state

    def test_all_pages_in_order_and_in_parallel(self):
        c, state = self._paged_client(1500, delay=0.05)
        items = c.fetch_all_pages("/moi/participations")
        assert [it["i"] for it in items] == list(range(1500))
        assert sorted(state["pages"]) == list(range(1, 17))
        assert state["peak"] > 1                  # pages 2 à 16 en parallèle

    def test_single_page_makes_one_call(self):
        c, state = self._paged_client(8)
        assert len(c.fetch_all_pages("/moi/sites")) == 8
        assert state["pages"] == [1]

    def test_lost_page_is_an_error_not_a_short_list(self):
        c, _state = self._paged_client(300, fail_page=3)
        with pytest.raises(RuntimeError):
            c.fetch_all_pages("/moi/participations")

    def test_own_sites_are_announced_before_history(self, monkeypatch):
        from types import SimpleNamespace
        import threading
        import gui_map
        monkeypatch.setattr(gui_map, "_load_external_site_ids", lambda: [])
        release = threading.Event()
        order = []

        class Client:
            def __init__(self, token):
                pass

            def fetch_all_pages(self, path, **kw):
                if path == "/moi/sites":
                    return [{"_id": "s1", "titre": "Vigiechiro - Point Fixe-212097",
                             "localites": []}]
                release.wait(5)
                order.append("history")
                return []

            def get_site_raw(self, sid):
                return None

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", Client)
        panel = SimpleNamespace(_fetch_from_manifests=lambda: [])
        panel._fetch_sites_with = lambda *a: gui_map.MapPanel._fetch_sites_with(panel, *a)

        def early(sites):
            order.append(("own", sites[0]["numero"]))
            release.set()

        out = gui_map.MapPanel._fetch_sites(panel, "T" * 32, on_own_sites=early)
        assert order == [("own", "212097"), "history"]
        assert out[0]["is_mine"]

    def _panel(self, **kw):
        from types import SimpleNamespace
        drawn = []
        panel = SimpleNamespace(
            _sites_load_seq=3, _sites_cache=[], _site_states_cache={},
            status_lbl=SimpleNamespace(configure=lambda **k: None))
        panel._on_sites_loaded = lambda s, recenter=True: (
            drawn.append(recenter), setattr(panel, "_sites_cache", s))
        for k, v in kw.items():
            setattr(panel, k, v)
        return panel, drawn

    def test_early_points_then_no_second_recenter(self, monkeypatch):
        import gui_map
        monkeypatch.setattr(gui_map, "save_sites_cache", lambda *a: None)
        panel, drawn = self._panel()
        own = [{"id": "s1", "points": [{"nom": "Z1"}]}]
        gui_map.MapPanel._on_own_sites_early(panel, own, 3)
        full = own + [{"id": "s2", "points": [{"nom": "A1"}]}]
        gui_map.MapPanel._on_sites_refreshed(panel, full, True, seq=3, token="T")
        assert drawn == [True, False]

    def test_early_points_ignored_when_outdated_or_already_shown(self):
        import gui_map
        panel, drawn = self._panel()
        gui_map.MapPanel._on_own_sites_early(panel, [{"id": "s1", "points": []}], 2)
        panel._sites_cache = [{"id": "cache", "points": []}]
        gui_map.MapPanel._on_own_sites_early(panel, [{"id": "s1", "points": []}], 3)
        assert drawn == []

    class _GeoResp:
        def __init__(self, data, status=200):
            self._data, self.status_code = data, status

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._data

    def test_commune_search_uses_the_official_service(self, monkeypatch):
        import gui_map
        seen = []

        class S:
            def get(self, url, params=None, timeout=None):
                seen.append(dict(params))
                return TestMapSpeed._GeoResp([{
                    "nom": "Pouilly-sur-Saône", "codesPostaux": ["21250"],
                    "centre": {"coordinates": [5.1231, 47.01]},
                    "departement": {"code": "21", "nom": "Côte-d'Or"}}])
        monkeypatch.setattr(gui_map, "_geo_session", lambda: S())
        monkeypatch.setattr(gui_map, "_nominatim_cache", {})
        monkeypatch.setattr(gui_map, "nominatim_search",
                            lambda *a, **k: (_ for _ in ()).throw(AssertionError))
        res = gui_map.commune_search("Pouilly sur Saône")
        assert res[0]["lat"] == "47.01" and res[0]["lon"] == "5.1231"
        assert res[0]["short"] == "Pouilly-sur-Saône  ·  21250  ·  Côte-d'Or (21)"
        gui_map.commune_search("21 250")
        assert seen[-1]["codePostal"] == "21250" and "nom" not in seen[-1]

    def test_commune_search_falls_back_on_nominatim(self, monkeypatch):
        import gui_map

        class S:
            def get(self, url, params=None, timeout=None):
                return TestMapSpeed._GeoResp([], status=503)
        monkeypatch.setattr(gui_map, "_geo_session", lambda: S())
        monkeypatch.setattr(gui_map, "_nominatim_cache", {})
        monkeypatch.setattr(gui_map, "nominatim_search",
                            lambda q, limit=7: [{"display_name": "Lieu-dit, X",
                                                 "lat": "1", "lon": "2"}])
        assert gui_map.commune_search("Lieu-dit")[0]["display_name"] == "Lieu-dit, X"

    def test_reverse_commune_official_first(self, monkeypatch):
        import gui_map

        class S:
            def get(self, url, params=None, timeout=None):
                return TestMapSpeed._GeoResp([{"nom": "Dijon"}])
        monkeypatch.setattr(gui_map, "_geo_session", lambda: S())
        monkeypatch.setattr(gui_map, "_reverse_cache", {})
        assert gui_map.reverse_commune(47.32, 5.04) == "Dijon"


class TestReview3:
    """Corrections de la relecture des lots 6 et 7."""

    @pytest.mark.parametrize("existing,expected", [
        ([], "Z1"), (["Z1", "Z2"], "Z3"), (["A1", "A2"], "B1"),
        (["C1"], "C2"), (["H1", "H2"], "Z1"), (["A1", "A2", "Z1"], "B1")])
    def test_map_wizard_suggests_only_portal_points(self, existing, expected):
        from types import SimpleNamespace
        import gui_site_wizard
        site = {"points": [{"nom": n} for n in existing]}
        got = gui_site_wizard.AddPointWizard._suggest_next_point_name(
            SimpleNamespace(), site)
        assert got == expected

    def test_renamed_night_with_old_point_can_finish(self, tmp_path):
        from manifest import Manifest
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        m = Manifest.load_or_create(sess)
        m.record_action("rename")
        m.save(sess)
        out = rename_session(sess, _lot1_meta("A3"), dry_run=False)
        assert not out.get("errors")
        assert any("déjà renommé" in w for w in out["warnings"])

    def test_generic_raw_name_of_another_night_is_not_taken(
            self, tmp_path, monkeypatch):
        import shutil
        monkeypatch.setattr("te10.RUST_ENGINE", False)
        from chiro_core import analyze_session
        from pipeline import run_phase_prep
        from registry import Registry
        other = tmp_path / "disque" / "DATA"
        _real_wav(other / "2MU08016_20260601_213000.wav")
        r = Registry(tmp_path / "ws")
        try:
            r.feed_from_scan([analyze_session(other)])
            r.update_fields("DATA", {"commentaires": "autre nuit"})
            shutil.rmtree(other)                 # disque débranché
            mine = tmp_path / "camp" / "DATA"
            _real_wav(mine / "2MU08016_20260624_213000.wav")
            res = run_phase_prep(mine, _lot1_meta("Z5"), dry_run=False,
                                 force=False)
            te_step = next(s for s in res["steps"] if s["step"] == "te10")
            assert te_step["engine"] == "python"
            new_path = Path(res["final_session_path"])
            fed = r.feed_from_scan([analyze_session(new_path)])
            assert fed["moved"] == 0
            assert r.get_session("DATA")["commentaires"] == "autre nuit"
            assert not (r.get_session(new_path.name) or {}).get("commentaires")
        finally:
            r.close()

    def test_never_sent_errors(self):
        import requests
        from urllib3.exceptions import NewConnectionError
        from vigiechiro_api import _request_never_sent
        refused = requests.exceptions.ConnectionError(
            NewConnectionError(None, "connexion refusée"))
        assert _request_never_sent(refused)
        assert _request_never_sent(requests.exceptions.ConnectTimeout("x"))
        assert not _request_never_sent(
            requests.exceptions.ConnectionError("Connection aborted."))
        assert not _request_never_sent(requests.exceptions.ReadTimeout("x"))

    def test_refused_attachment_listing_is_not_hidden(self):
        from vigiechiro_api import ForbiddenError, VigieChiroClient
        c = VigieChiroClient("A" * 32)
        paths = []

        def req(method, path, **kw):
            paths.append(path)
            raise ForbiddenError("HTTP 403")
        c._request = req
        with pytest.raises(ForbiddenError):
            c.list_participation_files("p1")
        assert paths == ["/participations/p1/pieces_jointes"]

    def test_lost_create_with_failed_check_warns_about_duplicates(self):
        from pipeline import _find_existing_participation

        class Client:
            def me(self):
                raise RuntimeError("réseau")

            def iter_participations(self, mine_only=True):
                raise RuntimeError("réseau")

        with pytest.raises(RuntimeError):
            _find_existing_participation(Client(), site_id="s", point="Z5",
                                         date_debut="2026-06-24", strict=True)
        assert _find_existing_participation(
            Client(), site_id="s", point="Z5", date_debut="2026-06-24") is None

    def test_upload_stops_on_a_refused_point(self, tmp_path, monkeypatch):
        from pipeline import run_phase_upload
        from vigiechiro_api import VigieChiroClient

        def refuse(self, *a, **k):
            raise AssertionError("aucun appel au portail attendu")
        monkeypatch.setattr(VigieChiroClient, "__init__", refuse)
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point="A3", suffix="_000")
        res = run_phase_upload(sess, _lot1_meta("A3"), dry_run=False,
                               token="x" * 32)
        assert "refusé par le portail" in res["error"]


class TestReview4:
    """Revue de non-régression : nuits commencées sous 0.8.5."""

    def test_square_realignment_makes_the_night_sendable_again(self):
        from manifest import Manifest
        from pipeline import align_manifest_on_files
        m = Manifest(session_id="n")
        m.meta.update(n_site_tadarida="130287", n_point_fixe="Z5",
                      n_passage=2, vigiechiro_participation_id="P_FAUX")
        m.flags.update(uploaded=True, analyzed=True, renamed=True)
        align_manifest_on_files(
            m, {"site": "130286", "point": "Z5", "passage": 2})
        assert not m.is_done("upload")
        assert not m.flags["analyzed"] and m.flags["renamed"]

    def test_pending_point_is_sent_for_an_already_sent_night(
            self, tmp_path, monkeypatch):
        from manifest import Manifest
        from pipeline import run_phase_upload
        sess, edits = TestReviewLots1To4._existing_participation(
            self, tmp_path, monkeypatch, pending=True)
        m = Manifest.load(sess)
        m.flags["uploaded"] = True
        m.save(sess)
        res = run_phase_upload(sess, _lot1_meta("Z5"), dry_run=False,
                               token="x" * 16)
        assert res["skipped"]
        assert edits == [("P1", {"point": "Z5"})]
        assert "participation_point_pending" not in Manifest.load(sess).meta

    def test_empty_portal_listing_proposes_resuming_the_upload(self, tmp_path):
        from repair import (
            ACTION_RESUME_UPLOAD, ACTION_TRIGGER, diagnose_and_repair_session)
        session = _session_with_manifest(
            tmp_path, wavs=["a.wav", "b.wav", "c.wav"], flags={})
        client = _FakeRepairClient(etat="", files=[], probe_result="registered")
        report = diagnose_and_repair_session(session, apply=False, client=client)
        assert ACTION_RESUME_UPLOAD in report["suggested_actions"]
        assert ACTION_TRIGGER not in report["suggested_actions"]
        assert client.probe_calls == []

    def test_upload_of_a_sent_night_skips_the_files_check(
            self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        import gui_app
        from manifest import Manifest
        sess = tmp_path / "nuit"
        _lot1_wav(sess / "Data_k", point="Z5", suffix="_000")
        m = Manifest.load_or_create(sess)
        m.flags["uploaded"] = True
        m.save(sess)
        import gui_participation_wizard
        checked = []
        reached = []
        monkeypatch.setattr(gui_app, "load_token", lambda: "x" * 32)
        monkeypatch.setattr(
            gui_participation_wizard, "open_participation_wizard",
            lambda *a, **k: reached.append("formulaire") or {})
        # Non à la confirmation : rien n'est lancé, la méthode rend la main.
        monkeypatch.setattr(
            gui_app.messagebox, "askyesno",
            lambda title, *a, **k: reached.append(title) or False)
        fake = SimpleNamespace(
            _run_dialogs={},
            _refuse_if_this_night_is_running=lambda s: False,
            _reveal_run_dialog=lambda key: False,
            _resolve_meta_interactive=lambda s: _lot1_meta("Z4"),
            _files_identity_ok=lambda *a, **k: checked.append(1) or False,
            _cached_participation_point=lambda s: None,
        )
        gui_app.ChiroToolApp._run_upload(fake, gui_app.SessionState(
            path=sess, name=sess.name, campaign="c"))
        assert checked == []
        # La méthode est allée jusqu'à la confirmation d'une nuit déjà
        # envoyée, sans passer par le contrôle méta / fichiers.
        assert reached == ["formulaire", "Récupérer les résultats"]

    def test_square_listing_without_observer_scans_the_account(self):
        from pipeline import _find_existing_participation

        class Client:
            def me(self):
                return {"_id": "moi"}

            def iter_site_participations(self, site_id):
                return iter([{"_id": "x", "point": "Z5",
                              "date_debut": "2026-06-24"}])

            def iter_participations(self, mine_only=True):
                return iter([{"_id": "mien", "site": "s1", "point": "Z5",
                              "date_debut": "2026-06-24"}])

        found = _find_existing_participation(
            Client(), site_id="s1", point="Z5", date_debut="2026-06-24")
        assert found["_id"] == "mien"


class TestMapFocusFromSession:
    """« 📍 Carte » depuis la vue session : la carte va sur la nuit."""

    RAW = {
        "_id": "site_autre", "titre": "Vigiechiro - Point Fixe-260155",
        "localites": [
            {"nom": "Z5", "geometries": {"type": "GeometryCollection",
                                         "geometries": [{"type": "Point",
                                                         "coordinates": [45.12, 4.9]}]}}],   # [lat, lon] côté portail
        "grille_stoc": {"numero": "260155", "centre": {
            "type": "Point", "coordinates": [4.9173, 45.1164]}},
    }

    def test_raw_site_helpers(self):
        import gui_map
        entry = gui_map.site_entry_from_raw(self.RAW)
        assert entry["numero"] == "260155" and not entry["is_mine"]
        assert gui_map.square_centre_from_raw(self.RAW) == (45.1164, 4.9173)
        assert gui_map.square_centre_from_raw({"grille_stoc": "id"}) is None
        assert gui_map.site_entry_from_raw(None) is None

    def _panel(self, tmp_path, point):
        from types import MethodType, SimpleNamespace
        import gui_map
        from manifest import Manifest
        sess = tmp_path / "nuit"
        sess.mkdir()
        m = Manifest.load_or_create(sess)
        m.set_meta(n_site_tadarida="260155", n_point_fixe=point,
                   vigiechiro_site_id="site_autre")
        m.save(sess)
        shown = []
        status = []
        panel = SimpleNamespace(
            _sites_cache=[{"id": "mien", "numero": "710688", "points": [],
                           "is_mine": True}],
            _focus_campaign_paths=[], _focus_state=None,
            _show_focus=lambda force=True: shown.append(
                dict(panel._focus_state)),
            status_lbl=SimpleNamespace(
                configure=lambda **k: status.append(k.get("text"))),
        )
        panel._focus_session_ref = sess
        for name in ("_resolve_focus_from_session", "_count_nights_at_point"):
            setattr(panel, name,
                    MethodType(getattr(gui_map.MapPanel, name), panel))
        return panel, sess, shown, status

    def test_point_found_on_the_portal(self, tmp_path, monkeypatch):
        import gui_map
        remembered = []
        monkeypatch.setattr(gui_map, "_remember_external_site_id",
                            remembered.append)
        monkeypatch.setattr(gui_map, "load_active_point", lambda: None)
        panel, sess, shown, _ = self._panel(tmp_path, "Z5")
        gui_map.MapPanel._on_focus_site_fetched(
            panel, sess, self.RAW, "260155", "Z5", None)
        assert (shown[0]["lat"], shown[0]["lon"]) == (45.12, 4.9)
        assert any(s["id"] == "site_autre" for s in panel._sites_cache)
        assert remembered == ["site_autre"]

    def test_missing_point_centres_on_the_square(self, tmp_path, monkeypatch):
        import gui_map
        monkeypatch.setattr(gui_map, "_remember_external_site_id",
                            lambda sid: None)
        monkeypatch.setattr(gui_map, "load_active_point", lambda: None)
        panel, sess, shown, _ = self._panel(tmp_path, "Z9")
        gui_map.MapPanel._on_focus_site_fetched(
            panel, sess, self.RAW, "260155", "Z9", None)
        assert (shown[0]["lat"], shown[0]["lon"]) == (45.1164, 4.9173)
        assert shown[0]["zoom"] == 13
        assert "absent du portail" in shown[0]["label"]

    def test_answer_for_another_night_is_ignored(self, tmp_path):
        import gui_map
        panel, sess, shown, status = self._panel(tmp_path, "Z5")
        panel._focus_session_ref = tmp_path / "autre"
        gui_map.MapPanel._on_focus_site_fetched(
            panel, sess, self.RAW, "260155", "Z5", None)
        assert shown == [] and status == []

    def test_unknown_square_says_so(self, tmp_path):
        import gui_map
        panel, sess, shown, status = self._panel(tmp_path, "Z5")
        gui_map.MapPanel._on_focus_site_fetched(
            panel, sess, None, "260155", "Z5", "HTTP 404")
        assert shown == [] and "introuvable" in status[-1]

    def test_centring_waits_for_the_map_size(self):
        from types import SimpleNamespace
        import gui_map
        later = []
        moved = []
        panel = SimpleNamespace(
            _focus_state={"lat": 45.0, "lon": 4.0},
            map=SimpleNamespace(winfo_width=lambda: 1,
                                set_position=lambda *a: moved.append(a)),
            after=lambda ms, fn: later.append(fn))
        gui_map.MapPanel._show_focus(panel)
        assert later and moved == []          # pas de centrage à taille nulle


class TestSmallGains:
    """Jeton au démarrage, Sync parallèle, analyses terminées, restes."""

    # -- 3. Jeton vérifié à l'ouverture ----------------------------------
    def _notice_app(self, monkeypatch, token="T" * 32):
        from types import SimpleNamespace
        import gui_app
        calls = []
        monkeypatch.setattr(gui_app, "load_token", lambda: token)
        app = SimpleNamespace(
            _notices={},
            _set_notice=lambda key, text, **k: calls.append(("set", key, text)),
            _clear_notice=lambda key: calls.append(("clear", key)),
            _open_token_preferences=lambda: None,
            _analysis_seen={},
        )
        return app, calls

    def test_expired_token_shows_a_banner(self, monkeypatch):
        import gui_app
        app, calls = self._notice_app(monkeypatch)
        gui_app.ChiroToolApp._on_token_checked(app, "T" * 32, "expired")
        assert calls[0][:2] == ("set", "token") and "14 jours" in calls[0][2]
        gui_app.ChiroToolApp._on_token_checked(app, "T" * 32, "ok")
        assert calls[-1] == ("clear", "token")

    def test_network_doubt_or_changed_token_shows_nothing(self, monkeypatch):
        import gui_app
        app, calls = self._notice_app(monkeypatch)
        gui_app.ChiroToolApp._on_token_checked(app, "T" * 32, "unknown")
        gui_app.ChiroToolApp._on_token_checked(app, "ancien", "expired")
        assert calls == []

    def test_no_token_no_request(self, monkeypatch):
        import gui_app
        app, calls = self._notice_app(monkeypatch, token=None)
        monkeypatch.setattr(
            "vigiechiro_api.VigieChiroClient",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("appel")))
        gui_app.ChiroToolApp._check_token_async(app)
        assert calls == [("clear", "token")]

    # -- 4. Sync parallèle -------------------------------------------------
    def test_cancel_stops_the_paged_read(self):
        import threading
        from vigiechiro_api import FetchCancelled
        c, _state = TestMapSpeed._paged_client(self, 1500)
        stop = threading.Event()
        seen = []

        def progress(n, total):
            seen.append(n)
            if n >= 300:
                stop.set()
        with pytest.raises(FetchCancelled):
            c.fetch_all_pages("/moi/participations", on_progress=progress,
                              cancel=stop)
        assert seen[0] == 99

    def test_progress_reaches_the_total(self):
        c, _state = TestMapSpeed._paged_client(self, 250)
        seen = []
        items = c.fetch_all_pages("/moi/participations",
                                  on_progress=lambda n, t: seen.append((n, t)))
        assert len(items) == 250 and seen[-1] == (250, 250)

    def test_registry_sync_uses_parallel_pages(self, tmp_path, monkeypatch):
        from registry import Registry
        used = []

        class Client:
            def __init__(self, token, source=None):
                pass

            def fetch_all_pages(self, path, **kw):
                used.append(path)
                return [{"_id": "p1", "site": "s1", "point": "Z1",
                         "date_debut": "2026-06-24T21:00:00",
                         "traitement": {"etat": "FINI"}}]

            def point_fixe_protocole_id(self):
                return "PF"

            def iter_participations(self, **kw):
                raise AssertionError("lecture page par page")

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", Client)
        r = Registry(tmp_path / "ws")
        try:
            res = r.sync_from_api("T" * 32, apply_changes=False)
        finally:
            r.close()
        assert used == ["/moi/participations"]
        assert res["total_fetched"] == 1 and not res["errors"]

    def test_registry_sync_cancelled(self, tmp_path, monkeypatch):
        from registry import Registry
        from vigiechiro_api import FetchCancelled

        class Client:
            def __init__(self, token, source=None):
                pass

            def fetch_all_pages(self, path, **kw):
                raise FetchCancelled("stop")

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", Client)
        r = Registry(tmp_path / "ws")
        try:
            res = r.sync_from_api("T" * 32, apply_changes=False)
        finally:
            r.close()
        assert res["errors"] == ["synchronisation annulée"]

    # -- 5. Analyses terminées --------------------------------------------
    def test_pending_analyses_are_checked_one_night_each(self, tmp_path,
                                                         monkeypatch):
        import gui_app
        from manifest import Manifest
        nights = []
        for name, pid in (("n1", "P1"), ("n2", "P2"), ("n3", None)):
            p = tmp_path / name
            m = Manifest.load_or_create(p)
            if pid:
                m.set_meta(vigiechiro_participation_id=pid)
            m.save(p)
            nights.append((name, p))
        asked = []

        class Client:
            def __init__(self, token, source=None):
                pass

            def participation_status(self, pid):
                asked.append(pid)
                return {"etat": "FINI" if pid == "P1" else "ERREUR",
                        "message": "ValueError: WAV vide"}

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", Client)
        res = gui_app.check_pending_analyses(nights, "T" * 32)
        assert asked == ["P1", "P2"]                  # pas de nuit sans id
        assert [r["etat"] for r in res] == ["FINI", "ERREUR"]

    def test_finished_analysis_is_announced_once(self, monkeypatch):
        import gui_app
        app, calls = self._notice_app(monkeypatch)
        res = [{"name": "nuit A", "participation_id": "P1", "etat": "FINI"},
               {"name": "nuit B", "participation_id": "P2", "etat": "ERREUR",
                "message": "ValueError: WAV vide"},
               {"name": "nuit C", "participation_id": "P3", "etat": "EN_COURS"}]
        gui_app.ChiroToolApp._on_pending_analyses(app, res)
        keys = [c[1] for c in calls if c[0] == "set"]
        assert keys == ["analysis_done", "analysis_error"]
        assert "nuit A" in calls[0][2] and "WAV vide" in calls[1][2]
        calls.clear()
        gui_app.ChiroToolApp._on_pending_analyses(app, res)
        assert calls == []                            # pas de répétition

    # -- 6. Copies « (1) » dans l'onglet Activité --------------------------
    def test_windows_copies_are_one_participation(self, tmp_path):
        from activity_graph import discover_activity_sources
        names = ["participation-p1-observations.xlsx",
                 "participation-p1-observations (1).xlsx",
                 "participation-p1-observations - Copie.xlsx",
                 "participation-p2-observations.xlsx"]
        for n in names:
            TestLot7Activity._xlsx(self, tmp_path / "nuit" / n, 1)
        found = discover_activity_sources(tmp_path)
        assert len(found) == 2

    # -- 7. Préparer refusé : pas de bilan trompeur -------------------------
    def test_refused_prep_shows_no_summary(self, tmp_path, monkeypatch):
        import pipeline
        from gui_runner import run_prep
        monkeypatch.setattr(pipeline, "run_phase_prep", lambda *a, **k: {
            "error": "Renommage refusé : point Z4 dans la méta, Z5 dans les fichiers",
            "steps": [{"step": "rename", "executed": 0}]})
        lines: list[str] = []
        run_prep(tmp_path, _lot1_meta("Z4"))(lines.append, None)
        assert not any("rename :" in line for line in lines)

    # -- 8. Doublons laissés par un renommage hors ChiroTool ---------------
    def _registry_with_orphan(self, tmp_path, *, twin_wavs=12):
        from registry import Registry
        camp = tmp_path / "camp"
        renamed = camp / "20260624_site130286_Z5_Pass2_enr23"
        renamed.mkdir(parents=True)
        r = Registry(tmp_path / "ws")
        r.upsert_session({"id": "SD1", "path": str(camp / "SD1"), "n_wav": 12,
                          "commentaires": "batterie faible"})
        r.upsert_session({"id": renamed.name, "path": str(renamed),
                          "n_wav": twin_wavs, "n_site_tadarida": "130286",
                          "n_point_fixe": "Z5", "n_passage": 2,
                          "date_debut": "2026-06-24"})
        return r, renamed

    def test_lupasrename_orphan_comment_moves_and_row_is_archived(
            self, tmp_path):
        r, renamed = self._registry_with_orphan(tmp_path)
        try:
            dry = r.deduplicate(dry_run=True)
            assert dry["archived_orphans"] == 1 and dry["moved_orphans"] == 1
            assert r.get_session("SD1")["archived"] == 0      # simulation
            rep = r.deduplicate(dry_run=False)
            assert rep["archived_orphans"] == 1
            assert r.get_session("SD1")["archived"] == 1      # gardée, cachée
            assert r.get_session(renamed.name)["commentaires"] ==                 "(repris de « SD1 ») batterie faible"
        finally:
            r.close()

    def test_unrecognised_orphan_is_only_archived(self, tmp_path):
        r, renamed = self._registry_with_orphan(tmp_path, twin_wavs=40)
        try:
            rep = r.deduplicate(dry_run=False)
            assert rep["archived_orphans"] == 1 and rep["moved_orphans"] == 0
            assert r.get_session("SD1")["commentaires"] == "batterie faible"
            assert not r.get_session(renamed.name).get("commentaires")
        finally:
            r.close()


class TestScanSpeed:
    """Scan : pas d'appel disque par WAV pour chercher les annexes."""

    def _night(self, tmp_path):
        sess = tmp_path / "nuit"
        sess.mkdir()
        for i in range(200):
            (sess / f"2MU08016_20260624_21{i:04d}.wav").write_bytes(b"")
        (sess / "2MU08016_Summary.txt").write_text("x", encoding="utf-8")
        (sess / "participation-p1-observations.xlsx").write_bytes(b"")
        (sess / "_stats_before_cleanup.json").write_text("{}", encoding="utf-8")
        (sess / "participation-faux-observations.xlsx").mkdir()   # un dossier
        return sess

    def test_annexes_found_without_touching_each_wav(self, tmp_path,
                                                     monkeypatch):
        from chiro_core import SessionState, _collect_annexes
        sess = self._night(tmp_path)
        calls = []
        real = Path.is_file

        def counting(self, *a, **k):
            calls.append(self.name)
            return real(self, *a, **k)
        monkeypatch.setattr(Path, "is_file", counting)
        st = SessionState(path=sess, name=sess.name, campaign="c")
        _collect_annexes(sess, st)
        assert st.has_summary_txt and st.has_stats_snapshot
        assert [p.name for p in st.observations_paths] == [
            "participation-p1-observations.xlsx"]
        assert not any(n.endswith(".wav") for n in calls)

    def test_session_folders_found_without_touching_each_wav(
            self, tmp_path, monkeypatch):
        from chiro_core import (_find_data_k_subdir, _find_raw_wav_subdir,
                                _has_session_markers)
        sess = self._night(tmp_path)
        (sess / "Data_k").mkdir()
        (sess / "Data_k" / "a_000.wav").write_bytes(b"")
        calls = []
        real_dir, real_file = Path.is_dir, Path.is_file
        monkeypatch.setattr(Path, "is_dir", lambda self, *a, **k: (
            calls.append(self.name), real_dir(self, *a, **k))[1])
        monkeypatch.setattr(Path, "is_file", lambda self, *a, **k: (
            calls.append(self.name), real_file(self, *a, **k))[1])
        assert _find_data_k_subdir(sess).name == "Data_k"
        assert _find_raw_wav_subdir(sess) is None
        assert not _has_session_markers(sess / "Data_k")
        assert sum(1 for n in calls if n.startswith("2MU08016")) == 0

    def test_tile_cache_does_not_sync_every_tile(self, tmp_path):
        from tile_cache import TileCache
        c = TileCache(tmp_path / "map_cache.db")
        conn = c._connect()
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL

    def test_unreadable_folder_is_not_an_error(self, tmp_path):
        from chiro_core import _files_with_suffixes, find_summary_file
        assert _files_with_suffixes(tmp_path / "absent", (".txt",)) is None
        assert find_summary_file(tmp_path / "absent") is None


class TestActivitySpeed:
    """Onglet Activité : cache disque des tableurs, _Vu sans appel par WAV."""

    def _xlsx(self, path, rows):
        import openpyxl
        path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                   "temps_debut", "date"])
        for r in rows:
            ws.append(r)
        wb.save(path)

    def test_disk_cache_returns_identical_rows(self, tmp_path):
        from datetime import datetime
        from activity_graph import (ObservationTableCache, TableDiskCache,
                                    load_observation_table)
        x = tmp_path / "n" / "participation-p1-observations.xlsx"
        self._xlsx(x, [["a_000.wav", "Pippip", 0.9, 1.25,
                        datetime(2026, 6, 24, 21, 30)],
                       ["b_000.wav", None, 0.5, 2, None]])
        db = tmp_path / "cfg" / "observation_tables.db"
        first = ObservationTableCache(disk=TableDiskCache(db)).load(x)
        calls = []
        import activity_graph
        real = activity_graph.load_observation_table

        def counting(p):
            calls.append(p)
            return real(p)
        try:
            activity_graph.load_observation_table = counting
            again = ObservationTableCache(disk=TableDiskCache(db)).load(x)
        finally:
            activity_graph.load_observation_table = real
        assert calls == []                       # lu depuis le disque
        assert again == first == load_observation_table(x)
        assert isinstance(again[1][0][4], datetime)

    def test_modified_table_is_read_again(self, tmp_path):
        import os
        from activity_graph import ObservationTableCache, TableDiskCache
        x = tmp_path / "participation-p1-observations.xlsx"
        self._xlsx(x, [["a_000.wav", "Pippip", 0.9, 1, None]])
        db = tmp_path / "obs.db"
        ObservationTableCache(disk=TableDiskCache(db)).load(x)
        self._xlsx(x, [["a_000.wav", "Myodau", 0.9, 1, None],
                       ["b_000.wav", "Pippip", 0.8, 2, None]])
        os.utime(x, (1_900_000_000, 1_900_000_000))
        rows = ObservationTableCache(disk=TableDiskCache(db)).load(x)[1]
        assert [r[1] for r in rows] == ["Myodau", "Pippip"]

    def test_unusable_cache_location_still_reads(self, tmp_path):
        from activity_graph import ObservationTableCache, TableDiskCache
        x = tmp_path / "participation-p1-observations.xlsx"
        self._xlsx(x, [["a_000.wav", "Pippip", 0.9, 1, None]])
        blocker = tmp_path / "pas_un_dossier"
        blocker.write_text("x", encoding="utf-8")
        cache = ObservationTableCache(
            disk=TableDiskCache(blocker / "obs.db"))
        assert cache.load(x)[1][0][1] == "Pippip"

    def test_prune_keeps_the_most_recent(self, tmp_path):
        from activity_graph import TableDiskCache
        c = TableDiskCache(tmp_path / "obs.db")
        for i in range(5):
            c.put(f"t{i}", 1, 1, ["h"], [[i]])
        assert c.prune(max_tables=3) == 2
        assert c.get("t4", 1, 1) is not None and c.get("t0", 1, 1) is None

    def test_vu_harvest_without_touching_each_wav(self, tmp_path,
                                                  monkeypatch):
        from chirosurf_nights import CHIROSURF_DIRNAME, harvest_vu_sidecars
        sess = tmp_path / "nuit"
        dk = sess / "Data_k"
        dk.mkdir(parents=True)
        for i in range(100):
            (dk / f"a{i}_000.wav").write_bytes(b"")
        calls = []
        real = Path.is_file
        monkeypatch.setattr(Path, "is_file", lambda self, *a, **k: (
            calls.append(self.name), real(self, *a, **k))[1])
        assert harvest_vu_sidecars(sess) == []
        assert not any(n.endswith(".wav") for n in calls)
        assert not (sess / CHIROSURF_DIRNAME).exists()   # pas de dossier vide


class TestReview5:
    """Relecture des fonctions ajoutées depuis rc.1."""

    def _app(self, monkeypatch, sessions, running=()):
        from types import SimpleNamespace
        import gui_app
        monkeypatch.setattr(gui_app, "load_token", lambda: "T" * 32)
        started = []
        monkeypatch.setattr(gui_app.threading, "Thread",
                            lambda target, daemon=True: SimpleNamespace(
                                start=lambda: started.append(target)))
        app = SimpleNamespace(
            sessions=sessions, _notices={}, _analysis_seen={},
            _treatment_running_on=lambda p: p in running,
            after=lambda ms, fn: None)
        return app, started

    def _night(self, name, **flags):
        from types import SimpleNamespace
        base = dict(flag_pending_fetch=True, flag_analyzed=False,
                    flag_cleaned=False, has_stats_snapshot=False)
        base.update(flags)
        return SimpleNamespace(name=name, path=Path(name), **base)

    def test_cleaned_nights_are_not_polled_newest_first(self, monkeypatch):
        import gui_app
        nights = [self._night("20250601_a", flag_cleaned=True),
                  self._night("20250602_b", has_stats_snapshot=True),
                  self._night("20260601_c"), self._night("20260624_d")]
        app, started = self._app(monkeypatch, nights)
        seen = []
        monkeypatch.setattr(gui_app, "check_pending_analyses",
                            lambda items, tok: seen.extend(items) or [])
        gui_app.ChiroToolApp._poll_pending_analyses_once(app)
        started[0]()
        assert [n for n, _p in seen] == ["20260624_d", "20260601_c"]

    def test_one_pass_at_a_time(self, monkeypatch):
        import gui_app
        app, started = self._app(monkeypatch, [self._night("20260624_d")])
        gui_app.ChiroToolApp._poll_pending_analyses_once(app)
        gui_app.ChiroToolApp._poll_pending_analyses_once(app)
        assert len(started) == 1

    def test_manifest_cleaned_night_is_skipped(self, tmp_path, monkeypatch):
        import gui_app
        from manifest import Manifest
        p = tmp_path / "nuit"
        m = Manifest.load_or_create(p)
        m.set_meta(vigiechiro_participation_id="P1")
        m.flags["cleaned"] = True
        m.save(p)

        class Client:
            def __init__(self, *a, **k):
                pass

            def participation_status(self, pid):
                raise AssertionError("nuit nettoyée interrogée")
        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", Client)
        assert gui_app.check_pending_analyses([("nuit", p)], "T" * 32) == []

    def test_expired_token_during_a_pass_raises_the_banner(self, monkeypatch):
        import gui_app
        app, _ = self._app(monkeypatch, [])
        checked = []
        app._check_token_async = lambda: checked.append(1)
        app._set_notice = lambda *a, **k: None
        app._clear_notice = lambda *a, **k: None
        gui_app.ChiroToolApp._on_pending_analyses(app, [{"token_expired": True}])
        assert checked == [1] and app._analysis_poll_running is False

    def test_downloaded_night_leaves_the_banner(self, tmp_path, monkeypatch):
        import gui_app
        app, _ = self._app(monkeypatch, [])
        calls = []
        app._set_notice = lambda key, text, **k: calls.append(("set", key, text))
        app._clear_notice = lambda key: calls.append(("clear", key))
        a, b = tmp_path / "20260601_a", tmp_path / "20260624_b"
        a.mkdir()
        b.mkdir()
        gui_app.ChiroToolApp._on_pending_analyses(app, [
            {"name": a.name, "path": str(a), "participation_id": "PA",
             "etat": "FINI"}])
        gui_app.ChiroToolApp._on_pending_analyses(app, [
            {"name": b.name, "path": str(b), "participation_id": "PB",
             "etat": "FINI"}])
        assert a.name in calls[-1][2] and b.name in calls[-1][2]   # cumulées
        (a / "participation-PA-observations.xlsx").write_bytes(b"")
        gui_app.ChiroToolApp._on_pending_analyses(app, [])
        assert a.name not in calls[-1][2] and b.name in calls[-1][2]

    def test_unplugged_disk_is_not_archived(self, tmp_path):
        from registry import Registry
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "SD1", "n_wav": 12,
                              "path": str(tmp_path / "disque_absent" / "SD1"),
                              "commentaires": "à garder visible"})
            rep = r.deduplicate(dry_run=False)
            assert rep["archived_orphans"] == 0
            assert r.get_session("SD1")["archived"] == 0
        finally:
            r.close()

    def test_annotated_night_is_never_the_twin(self, tmp_path):
        from registry import Registry
        camp = tmp_path / "camp"
        other = camp / "20260601_site130286_Z1_Pass1_enr02"
        other.mkdir(parents=True)
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "SD1", "path": str(camp / "SD1"),
                              "n_wav": 12, "commentaires": "batterie faible Z5"})
            r.upsert_session({"id": other.name, "path": str(other),
                              "n_wav": 12, "commentaires": "RAS"})
            rep = r.deduplicate(dry_run=False)
            assert rep["moved_orphans"] == 0 and rep["archived_orphans"] == 1
            assert r.get_session(other.name)["commentaires"] == "RAS"
        finally:
            r.close()

    def test_failed_prep_still_shows_what_was_done(self, tmp_path,
                                                   monkeypatch):
        import pipeline
        from gui_runner import run_prep
        monkeypatch.setattr(pipeline, "run_phase_prep", lambda *a, **k: {
            "error": "TE×10 : disque plein",
            "steps": [{"step": "rename", "executed": 12, "n_planned": 12},
                      {"step": "te10", "written": 0, "errors": 1}]})
        lines: list[str] = []
        run_prep(tmp_path, _lot1_meta("Z5"))(lines.append, None)
        text = "\n".join(lines)
        assert "rename : 12 OK" in text and "te10" not in text

    def test_new_focus_clears_the_previous_star(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        import gui_map
        cleared = []
        panel = SimpleNamespace(
            _focus_state={"lat": 1.0, "lon": 2.0}, _current_focus=(1.0, 2.0),
            _resolve_focus_from_session=lambda s, c: False,
            _fetch_focus_site_async=lambda s: True,
            _clear_focus_marker_overlays=lambda: cleared.append(1),
            status_lbl=SimpleNamespace(configure=lambda **k: None))
        gui_map.MapPanel.focus_on_session(panel, tmp_path / "autre_nuit")
        assert panel._focus_state is None and cleared == [1]

    def test_stale_site_id_still_finds_the_point(self, tmp_path, monkeypatch):
        import gui_map
        monkeypatch.setattr(gui_map, "_remember_external_site_id",
                            lambda sid: (_ for _ in ()).throw(AssertionError))
        panel, sess, shown, _ = TestMapFocusFromSession._panel(
            self, tmp_path, "Z5")
        panel._sites_cache = []                 # premier lancement
        panel._resolve_focus_from_session = lambda s, c: False
        gui_map.MapPanel._on_focus_site_fetched(
            panel, sess, TestMapFocusFromSession.RAW, "260155", "Z5", None)
        assert (shown[0]["lat"], shown[0]["lon"]) == (45.12, 4.9)


class TestReview6:
    """Relecture des optimisations : caches et lecture paginée."""

    def test_same_size_same_date_replacement_is_read_again(self, tmp_path):
        import os
        from activity_graph import ObservationTableCache, TableDiskCache
        x = tmp_path / "participation-p1-observations.xlsx"
        TestActivitySpeed._xlsx(self, x, [["a_000.wav", "Pippip", 0.9, 1, None]])
        st = x.stat()
        db = tmp_path / "obs.db"
        ObservationTableCache(disk=TableDiskCache(db)).load(x)
        TestActivitySpeed._xlsx(self, x, [["a_000.wav", "Nyclei", 0.9, 1, None]])
        # Même taille forcée ? On garde au moins la même date (copy2).
        os.utime(x, ns=(st.st_atime_ns, st.st_mtime_ns))
        rows = ObservationTableCache(disk=TableDiskCache(db)).load(x)[1]
        assert rows[0][1] == "Nyclei"

    def test_fingerprint_changes_with_content_not_with_nothing(self, tmp_path):
        from activity_graph import table_fingerprint
        a = tmp_path / "a.bin"
        a.write_bytes(b"x" * 100_000)
        f1 = table_fingerprint(a, 100_000)
        assert f1 == table_fingerprint(a, 100_000)
        a.write_bytes(b"x" * 99_999 + b"y")
        assert table_fingerprint(a, 100_000) != f1

    def test_corrupt_cache_is_set_aside_and_rebuilt(self, tmp_path):
        from activity_graph import TableDiskCache
        db = tmp_path / "obs.db"
        db.write_bytes(b"ceci n'est pas une base" * 10)
        c = TableDiskCache(db)
        c.put("t", 1, 1, ["h"], [[1]], "fp")
        assert c.get("t", 1, 1, "fp") == (["h"], [[1]])
        assert any(p.name.startswith("obs.db.corrompu-")
                   for p in tmp_path.iterdir())

    def test_old_cache_without_fingerprint_column_is_upgraded(self, tmp_path):
        import sqlite3
        from activity_graph import TableDiskCache
        db = tmp_path / "obs.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE tables (path TEXT PRIMARY KEY, "
                     "mtime_ns INTEGER, size INTEGER, fmt INTEGER, "
                     "used_at REAL, data BLOB)")
        conn.commit()
        conn.close()
        c = TableDiskCache(db)
        c.put("t", 1, 1, ["h"], [[1]], "fp")
        assert c.get("t", 1, 1, "fp") is not None

    def test_caches_move_to_local_appdata(self, tmp_path, monkeypatch):
        import gui_config
        monkeypatch.setattr(gui_config, "is_portable", lambda: False)
        old = gui_config.config_dir() / "map_cache.db"
        old.write_bytes(b"tuiles")
        Path(str(old) + "-wal").write_bytes(b"wal")
        new = gui_config.cache_file("map_cache.db")
        assert new.parent == gui_config.cache_dir() != gui_config.config_dir()
        assert new.read_bytes() == b"tuiles" and not old.exists()
        assert Path(str(new) + "-wal").read_bytes() == b"wal"

    def test_portable_mode_keeps_caches_next_to_the_exe(self, monkeypatch):
        import gui_config
        monkeypatch.setattr(gui_config, "is_portable", lambda: True)
        monkeypatch.setattr(gui_config, "config_dir",
                            lambda: Path("X:/ChiroTool_data"))
        assert gui_config.cache_dir() == Path("X:/ChiroTool_data")

    def test_nights_added_during_the_read_are_kept(self):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)
        state = {"total": 198}

        def req(method, path, params=None, **kw):
            n = params["page"]
            if n == 2:
                state["total"] = 203      # 5 nuits ajoutées entre-temps
            start = (n - 1) * 99
            items = [{"i": i} for i in range(start, min(start + 99, state["total"]))]
            return {"_items": items, "_meta": {"total": state["total"]}}
        c._request = req
        items = c.fetch_all_pages("/moi/participations")
        assert [it["i"] for it in items] == list(range(203))

    def test_a_failed_page_gets_a_second_try(self, monkeypatch):
        import vigiechiro_api
        from vigiechiro_api import NetworkError, VigieChiroClient
        monkeypatch.setattr(vigiechiro_api.time, "sleep", lambda s: None)
        c = VigieChiroClient("A" * 32)
        failed = []

        def req(method, path, params=None, **kw):
            n = params["page"]
            if n == 2 and not failed:
                failed.append(n)
                raise NetworkError("coupure")
            start = (n - 1) * 99
            return {"_items": [{"i": i} for i in range(start, min(start + 99, 250))],
                    "_meta": {"total": 250}}
        c._request = req
        assert len(c.fetch_all_pages("/moi/participations")) == 250
        assert failed == [2]


class TestPrepActionLines:
    def test_already_canonical_night(self):
        from pipeline import prep_action_lines
        lines = prep_action_lines(
            folder_name="20260624_site130286_Z5_Pass2_enr23",
            canonical_name="20260624_site130286_Z5_Pass2_enr23",
            n_raw=0, n_canonical=557, has_data_k=True)
        text = "\n".join(lines)
        assert "dossier déjà au nom canonique" in text
        assert "557 WAV déjà au format Vigie-Chiro" in text
        assert "renommage des" not in text

    def test_raw_night(self):
        from pipeline import prep_action_lines
        lines = prep_action_lines(
            folder_name="20260619", canonical_name="20260619_site130286_Z2_Pass1_enr01",
            n_raw=729, n_canonical=0, has_data_k=False)
        text = "\n".join(lines)
        assert "renommage du dossier en 20260619_site130286_Z2_Pass1_enr01" in text
        assert "renommage des 729 WAV" in text
        assert "génération du dossier Data_k/" in text


if __name__ == "__main__":
    # Permet de lancer directement : python tests/test_core.py
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
