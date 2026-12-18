"""Audit du 2026-12-18, lot B : manifest, renommage, Suivi Excel.

Constats 2 (manifest illisible), 3 (renommage de casse), 6 (écritures
simultanées du Suivi), 7 (commentaire du Suivi remplacé) et 8 (série et
micro du Suivi calculés par VLOOKUP).
"""

from __future__ import annotations

import os
import threading
import wave
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest


# ---------------------------------------------------------------------------
# Outils communs
# ---------------------------------------------------------------------------

def _meta(**kw):
    from naming import SessionMeta
    base = dict(
        date_debut=datetime(2025, 9, 3), n_site_tadarida="212097",
        n_point_fixe="Z3", n_passage=2, n_enregistreur=7,
        n_serie="SMU03126", nom_contrat="T",
    )
    base.update(kw)
    return SessionMeta(**base)


def _wav(path: Path, frames: int = 100) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(384000)
        w.writeframes(b"\x01\x02" * frames)


BROKEN_JSON = b'{"meta": {"vigiechiro_participation_id": "abc123", '


def _night_with_broken_manifest(tmp_path: Path, name: str = "nuit") -> Path:
    from manifest import MANIFEST_FILENAME
    sess = tmp_path / name
    sess.mkdir()
    (sess / MANIFEST_FILENAME).write_bytes(BROKEN_JSON)
    return sess


def _manifest_bytes(sess: Path) -> bytes:
    from manifest import MANIFEST_FILENAME
    return (sess / MANIFEST_FILENAME).read_bytes()


@pytest.fixture
def no_retry_delay(monkeypatch):
    import manifest
    monkeypatch.setattr(manifest, "_READ_RETRY_DELAY_S", 0, raising=False)


# ---------------------------------------------------------------------------
# Constat 2 : manifest présent mais illisible
# ---------------------------------------------------------------------------

class TestManifestIllisible:

    def test_load_or_create_refuse_un_json_abime(self, tmp_path,
                                                 no_retry_delay):
        from manifest import Manifest
        import manifest as mod
        sess = _night_with_broken_manifest(tmp_path)
        assert Manifest.load(sess) is None          # lecture seule : None
        with pytest.raises(mod.ManifestUnreadableError) as exc:
            Manifest.load_or_create(sess)
        assert "illisible" in str(exc.value)
        assert _manifest_bytes(sess) == BROKEN_JSON  # jamais écrasé

    def test_load_or_create_fichier_absent_donne_un_manifest_neuf(
            self, tmp_path):
        from manifest import Manifest
        m = Manifest.load_or_create(tmp_path)
        assert m.meta == {}
        assert m.is_done("upload") is False

    def test_oserror_passagere_relue(self, tmp_path, monkeypatch,
                                     no_retry_delay):
        from manifest import MANIFEST_FILENAME, Manifest
        m = Manifest()
        m.set_meta(vigiechiro_participation_id="abc123")
        m.save(tmp_path)
        real_open = Path.open
        calls = {"n": 0}

        def flaky_open(self, *a, **k):
            if self.name == MANIFEST_FILENAME and "w" not in (a[0] if a else "r"):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError(64, "Le nom réseau spécifié n'est plus disponible")
            return real_open(self, *a, **k)

        monkeypatch.setattr(Path, "open", flaky_open)
        loaded = Manifest.load_or_create(tmp_path)
        assert loaded.meta.get("vigiechiro_participation_id") == "abc123"

    def test_oserror_persistante_leve_sans_ecraser(self, tmp_path,
                                                   monkeypatch,
                                                   no_retry_delay):
        from manifest import MANIFEST_FILENAME, Manifest
        import manifest as mod
        m = Manifest()
        m.set_meta(vigiechiro_participation_id="abc123")
        m.save(tmp_path)
        before = (tmp_path / MANIFEST_FILENAME).read_bytes()
        real_open = Path.open

        def dead_open(self, *a, **k):
            if self.name == MANIFEST_FILENAME:
                raise OSError(64, "Le nom réseau spécifié n'est plus disponible")
            return real_open(self, *a, **k)

        monkeypatch.setattr(Path, "open", dead_open)
        with pytest.raises(mod.ManifestUnreadableError):
            Manifest.load_or_create(tmp_path)
        monkeypatch.setattr(Path, "open", real_open)
        assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before

    def test_rename_session_rend_l_erreur(self, tmp_path, no_retry_delay):
        from rename import rename_session
        sess = _night_with_broken_manifest(tmp_path)
        _wav(sess / "SMU03126_20250903_210000.wav")
        res = rename_session(sess, _meta(), dry_run=False,
                             rename_folder=False)
        assert any("illisible" in str(e) for e in res["errors"])
        assert (sess / "SMU03126_20250903_210000.wav").is_file()
        assert _manifest_bytes(sess) == BROKEN_JSON

    def test_prep_rend_l_erreur(self, tmp_path, no_retry_delay):
        from pipeline import run_phase_prep
        sess = _night_with_broken_manifest(tmp_path)
        _wav(sess / "SMU03126_20250903_210000.wav")
        out = run_phase_prep(sess, _meta(), dry_run=False, force=False)
        assert "illisible" in out.get("error", "")
        assert not (sess / "Data_k").exists()
        assert _manifest_bytes(sess) == BROKEN_JSON

    def test_prep_relecture_apres_te10_rend_l_erreur(self, tmp_path,
                                                     monkeypatch,
                                                     no_retry_delay):
        from manifest import MANIFEST_FILENAME
        from pipeline import run_phase_prep
        sess = tmp_path / "nuit"
        sess.mkdir()
        _wav(sess / "brut.wav")

        def fake_rename(session, *a, **k):
            return {"final_session_path": str(session), "errors": []}

        def fake_te10(src, dst, *a, **k):
            Path(dst).mkdir(exist_ok=True)
            _wav(Path(dst) / "a.wav")
            # Le manifest devient illisible pendant l'expansion.
            (sess / MANIFEST_FILENAME).write_bytes(BROKEN_JSON)
            return {"n_source_wavs": 1, "n_planned_segments": 1,
                    "written": 1, "skipped": 0}

        monkeypatch.setattr("rename.rename_session", fake_rename)
        monkeypatch.setattr("te10.process_folder", fake_te10)
        out = run_phase_prep(sess, _meta(), dry_run=False, force=False)
        assert "illisible" in out.get("error", "")
        assert _manifest_bytes(sess) == BROKEN_JSON

    def test_upload_ne_cree_pas_de_participation(self, tmp_path,
                                                 monkeypatch,
                                                 no_retry_delay):
        from pipeline import run_phase_upload
        sess = _night_with_broken_manifest(tmp_path)
        (sess / "Data_k").mkdir()
        _wav(sess / "Data_k" / "a.wav")

        class _NoClient:
            def __init__(self, *a, **k):
                raise AssertionError("aucun appel au portail attendu")

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", _NoClient)
        out = run_phase_upload(sess, _meta(), dry_run=False, token="T" * 32)
        assert "illisible" in out.get("error", "")
        assert _manifest_bytes(sess) == BROKEN_JSON

    @pytest.mark.parametrize("phase", ["wait", "fetch"])
    def test_wait_fetch_rendent_l_erreur(self, tmp_path, monkeypatch,
                                         no_retry_delay, phase):
        import pipeline
        sess = _night_with_broken_manifest(tmp_path)

        class _NoClient:
            def __init__(self, *a, **k):
                raise AssertionError("aucun appel au portail attendu")

        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", _NoClient)
        fn = {"wait": pipeline.run_phase_wait,
              "fetch": pipeline.run_phase_fetch}[phase]
        out = fn(sess, token="T" * 32)
        assert "illisible" in out.get("error", "")
        assert _manifest_bytes(sess) == BROKEN_JSON

    def test_cleanup_session_rend_l_erreur(self, tmp_path, no_retry_delay):
        from cleanup import cleanup_session
        sess = _night_with_broken_manifest(tmp_path)
        (sess / "Data_k").mkdir()
        _wav(sess / "Data_k" / "a.wav")
        out = cleanup_session(
            session=sess, thresholds={"chiros": 0.5, "orthos": 0.5,
                                      "micromam": 0.5, "oiseaux": 0.5},
            disabled=set(), silent_policy="keep", unknown_action="keep",
            dry_run=False, force=False)
        assert any("illisible" in str(e) for e in out["errors"])
        assert (sess / "Data_k" / "a.wav").is_file()
        assert _manifest_bytes(sess) == BROKEN_JSON

    def test_run_phase_cleanup_relecture_rend_l_erreur(self, tmp_path,
                                                       monkeypatch,
                                                       no_retry_delay):
        import pipeline
        from verify import VerifyResult
        sess = _night_with_broken_manifest(tmp_path)
        monkeypatch.setattr(
            "cleanup.cleanup_session",
            lambda **k: {"errors": [], "warnings": [],
                         "stats": {"files": {"planned_kept": 1}}})
        monkeypatch.setattr(
            pipeline, "verify_cleanup",
            lambda s: VerifyResult(verdict="PASS", phase="cleanup"))
        out = pipeline.run_phase_cleanup(
            sess, {"chiros": 0.5}, set(), "keep", "keep",
            dry_run=False, force=False)
        assert any("illisible" in str(e) for e in out["errors"])
        assert _manifest_bytes(sess) == BROKEN_JSON

    def test_reparer_rend_l_erreur(self, tmp_path, no_retry_delay):
        from repair import diagnose_and_repair_session
        sess = _night_with_broken_manifest(tmp_path)
        rep = diagnose_and_repair_session(sess, None, apply=True)
        assert any("illisible" in str(e) for e in rep["errors"])
        assert _manifest_bytes(sess) == BROKEN_JSON


# ---------------------------------------------------------------------------
# Constat 3 : renommage qui ne change que la casse
# ---------------------------------------------------------------------------

def _case_insensitive(d: Path) -> bool:
    probe = d / "Casse_Sonde.tmp"
    probe.write_bytes(b"")
    try:
        return (d / "casse_sonde.TMP").exists()
    finally:
        probe.unlink()


class TestRenommageDeCasse:

    def _run(self, tmp_path, src_name: str, meta):
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        if not _case_insensitive(sess):
            pytest.skip("système de fichiers sensible à la casse")
        _wav(sess / src_name)
        res = rename_session(sess, meta, dry_run=False, rename_folder=False)
        return sess, res

    def test_extension_majuscule(self, tmp_path):
        src = "Car212097-2025-Pass2-Z3-SMU03126_20250903_210000.WAV"
        sess, res = self._run(tmp_path, src, _meta())
        assert not res["errors"], res["errors"]
        assert res["executed"] == 1
        assert not res.get("quarantined")
        assert not (sess / "_doublons_casse").exists()
        assert os.listdir(sess).count(
            "Car212097-2025-Pass2-Z3-SMU03126_20250903_210000.wav") == 1

    def test_serie_dans_une_autre_casse(self, tmp_path):
        src = "Car212097-2025-Pass2-Z3-smu03126_20250903_210000.wav"
        sess, res = self._run(tmp_path, src, _meta(n_serie="SMU03126"))
        assert not res["errors"], res["errors"]
        assert res["executed"] == 1
        assert not (sess / "_doublons_casse").exists()
        names = [n for n in os.listdir(sess) if n.lower().endswith(".wav")]
        assert names == ["Car212097-2025-Pass2-Z3-SMU03126_20250903_210000.wav"]

    def test_vrai_doublon_toujours_en_quarantaine(self, tmp_path):
        """La cicatrisation des doublons identiques reste en place."""
        import shutil
        from naming import compute_new_wav_name
        from rename import rename_session
        sess = tmp_path / "nuit"
        sess.mkdir()
        src = sess / "smu03126_20250903_210523.wav"
        _wav(src)
        canon = compute_new_wav_name(_meta(), src.name)
        shutil.copy(src, sess / canon)
        res = rename_session(sess, _meta(), dry_run=False,
                             rename_folder=False)
        assert not res["errors"]
        assert res.get("quarantined") == 1
        assert (sess / canon).is_file()
