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
            lambda **k: {"errors": [], "warnings": [], "n_deleted": 0,
                         "stats": {"files": {"planned_kept": 1}}})
        monkeypatch.setattr(
            pipeline, "verify_cleanup",
            lambda s, wav_dir=None: VerifyResult(verdict="PASS",
                                                 phase="cleanup"))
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


# ---------------------------------------------------------------------------
# Suivi synthétique (même structure que le Suivi 2026 réel)
# ---------------------------------------------------------------------------

HEADERS_2026 = [
    "Nom contrat", "CP", "Date début (JJ/MM/AAAA)", "Date de fin (JJ/MM/AAAA)",
    "Emplacement", "Couverture nuageuse", "Vent (km/h)",
    "Températures (°C)\n[début-fin]", "N° site TADARIDA", "N° point fixe",
    "N° passage", "N° enregistreur", "N° Série", "N° Micro", "Etat",
    "Tadarida", "Lupas + Kaleidoscope", "Tcgmt fichier", "Vérification",
    "Vérificateur", "Commentaires", "Etat d'avancement",
]
COL = {h: i + 1 for i, h in enumerate(HEADERS_2026)}


def _make_suivi(path: Path, comment_a: str | None = None) -> Path:
    """Classeur à la structure réelle : série et micro en VLOOKUP vers
    Feuil2, écrit par openpyxl (aucune valeur calculée en cache)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "2026"
    ws.append(HEADERS_2026)
    rows = [
        ("Contrat A", datetime(2026, 6, 1), "212097", "Z3", " Passage 2", 7,
         comment_a),
        ("Contrat B", datetime(2026, 6, 2), "212098", "A1", " Passage 1", 8,
         None),
    ]
    for i, (contrat, d, site, pt, pas, enr, com) in enumerate(rows, start=2):
        ws.cell(row=i, column=COL["Nom contrat"], value=contrat)
        ws.cell(row=i, column=COL["Date début (JJ/MM/AAAA)"], value=d)
        ws.cell(row=i, column=COL["N° site TADARIDA"], value=int(site))
        ws.cell(row=i, column=COL["N° point fixe"], value=pt)
        ws.cell(row=i, column=COL["N° passage"], value=pas)
        ws.cell(row=i, column=COL["N° enregistreur"], value=enr)
        ws.cell(row=i, column=COL["N° Série"],
                value=f"=VLOOKUP(L{i},Feuil2!A:E,4,FALSE)")
        ws.cell(row=i, column=COL["N° Micro"],
                value=f"=VLOOKUP(L{i},Feuil2!A:E,5,FALSE)")
        if com is not None:
            ws.cell(row=i, column=COL["Commentaires"], value=com)
    f2 = wb.create_sheet("Feuil2")
    f2.append(["Enregistreurs", "Marque", "Modèle", "N° Série enregistreur",
               "N° série micro"])
    f2.append([7, "Wildlife Acoustics", "SM4BAT", "SMU03126", "MIC0042"])
    f2.append([8, "Wildlife Acoustics", "SM4BAT", "SMU04000", "MIC0050"])
    wb.save(path)
    return path


def _key_a(**kw):
    from suivi_write import RowKey
    base = dict(nom_contrat="Contrat A", date_debut=datetime(2026, 6, 1),
                n_site_tadarida="212097", n_point_fixe="Z3", n_passage=2,
                n_enregistreur=7)
    base.update(kw)
    return RowKey(**base)


def _cell(path: Path, row: int, header: str):
    wb = openpyxl.load_workbook(path)
    try:
        return wb["2026"].cell(row=row, column=COL[header]).value
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Constat 8 : série et micro en VLOOKUP
# ---------------------------------------------------------------------------

class TestSuiviVlookup:

    def test_serie_et_micro_repris_de_feuil2(self, tmp_path):
        from suivi import Suivi
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        s = Suivi(path)
        by_enr = {r.n_enregistreur: r for r in s.rows}
        assert by_enr[7].n_serie == "SMU03126"
        assert by_enr[7].n_micro == "MIC0042"
        assert by_enr[8].n_serie == "SMU04000"
        hits = s.find_row_for_session(date_debut=datetime(2026, 6, 1),
                                      serial="SMU03126")
        assert [r.n_point_fixe for r in hits] == ["Z3"]

    def test_auto_resolution_par_serie(self, tmp_path, monkeypatch):
        from rename import try_auto_meta
        from suivi import clear_suivi_cache
        clear_suivi_cache()
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        monkeypatch.setattr("suivi._default_path", lambda year=None: path)
        sess = tmp_path / "Contrat A" / "nuit"
        sess.mkdir(parents=True)
        _wav(sess / "SMU03126_20260601_221500.wav")
        meta, msgs = try_auto_meta(sess)
        clear_suivi_cache()
        assert meta is not None
        assert meta.n_site_tadarida == "212097", msgs
        assert meta.n_point_fixe == "Z3"
        assert meta.n_passage == 2

    def test_ecriture_garde_la_formule_de_serie(self, tmp_path):
        from suivi_write import SuiviWriter
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        res = SuiviWriter(path).update_row(
            _key_a(),
            {"flag_lupas_kaleidoscope": True, "n_serie": "SMU03126",
             "n_micro": "MIC0042", "etat": "pré-traitement OK"},
            create_if_missing=True)
        assert res["action"] == "updated"
        assert str(_cell(path, 2, "N° Série")).startswith("=VLOOKUP(")
        assert str(_cell(path, 2, "N° Micro")).startswith("=VLOOKUP(")
        assert _cell(path, 2, "Etat") == "pré-traitement OK"
        assert _cell(path, 2, "Lupas + Kaleidoscope") is True

    def test_texte_formule_ecrit_en_texte(self, tmp_path):
        """Un contrat ou un commentaire « =… » (nuit reçue d'un autre poste)
        n'entre pas dans le Suivi comme une formule."""
        from suivi_write import SuiviWriter
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        formule = '=HYPERLINK("http://hote.exemple/x","clic")'
        res = SuiviWriter(path).update_row(
            _key_a(nom_contrat=formule, date_debut=datetime(2026, 6, 3)),
            {"etat": formule}, create_if_missing=True)
        wb = openpyxl.load_workbook(path)
        try:
            ws = wb["2026"]
            for header in ("Nom contrat", "Etat"):
                cell = ws.cell(row=res["row_index"], column=COL[header])
                assert (cell.value, cell.data_type) == (formule, "s")
            # Les VLOOKUP d'origine restent des formules.
            assert ws.cell(row=2, column=COL["N° Série"]).data_type == "f"
        finally:
            wb.close()

    def test_serie_vide_toujours_ecrite(self, tmp_path):
        """Sans formule, la série est écrite comme avant."""
        from suivi_write import SuiviWriter
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        res = SuiviWriter(path).update_row(
            _key_a(nom_contrat="Contrat C", date_debut=datetime(2026, 6, 3)),
            {"n_serie": "SMU09999"}, create_if_missing=True)
        assert res["created"] is True
        assert _cell(path, res["row_index"], "N° Série") == "SMU09999"


# ---------------------------------------------------------------------------
# Constat 6 : deux écritures simultanées du Suivi
# ---------------------------------------------------------------------------

class TestSuiviEcrituresSimultanees:

    def test_deux_fils_ne_corrompent_pas_le_classeur(self, tmp_path,
                                                     monkeypatch):
        import time
        from suivi_write import SuiviWriter
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        real_backup = SuiviWriter._backup

        def slow_backup(self):
            # Élargit la fenêtre entre le chargement et le remplacement.
            time.sleep(0.05)
            return real_backup(self)

        monkeypatch.setattr(SuiviWriter, "_backup", slow_backup)
        key_b = _key_a(nom_contrat="Contrat B", date_debut=datetime(2026, 6, 2),
                       n_site_tadarida="212098", n_point_fixe="A1",
                       n_passage=1, n_enregistreur=8)
        errors: list[BaseException] = []
        start = threading.Barrier(2)

        def worker(key, tag):
            try:
                start.wait()
                for i in range(4):
                    SuiviWriter(path).update_row(key, {"etat": f"{tag}{i}"})
            except BaseException as e:   # noqa: BLE001 (rapporté au test)
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(_key_a(), "a")),
                   threading.Thread(target=worker, args=(key_b, "b"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not errors, errors
        assert _cell(path, 2, "Etat") == "a3"
        assert _cell(path, 3, "Etat") == "b3"
        assert not list(tmp_path.glob("*.tmp"))


# ---------------------------------------------------------------------------
# Constat 7 : commentaire du Suivi remplacé par Nettoyer
# ---------------------------------------------------------------------------

class _FrozenSecond(datetime):
    """Même seconde à chaque appel, microsecondes croissantes."""
    _n = 0

    @classmethod
    def now(cls, tz=None):
        cls._n += 1
        return datetime(2026, 12, 18, 10, 0, 0, cls._n)


class TestSuiviCommentaire:

    def test_set_state_ajoute_a_la_suite(self, tmp_path):
        from suivi_write import SuiviWriter
        note = "Note terrain : micro mouillé"
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx",
                           comment_a=note)
        recap = "[2026-12-18] Cleanup chiros≥0.5 → 3 gardés, 5 supprimés"
        w = SuiviWriter(path)
        w.set_state(_key_a(), etat="nettoyé", commentaire=recap)
        assert _cell(path, 2, "Commentaires") == f"{note}\n{recap}"
        assert _cell(path, 2, "Etat") == "nettoyé"
        # Même récapitulatif une 2e fois : pas de doublon, aucune écriture.
        res = w.set_state(_key_a(), etat="nettoyé", commentaire=recap)
        assert res["action"] == "noop"
        assert _cell(path, 2, "Commentaires") == f"{note}\n{recap}"

    def test_cellule_vide_recoit_le_recap(self, tmp_path):
        from suivi_write import SuiviWriter
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        SuiviWriter(path).set_state(_key_a(), etat="nettoyé",
                                    commentaire="[2026-12-18] Cleanup")
        assert _cell(path, 2, "Commentaires") == "[2026-12-18] Cleanup"

    def test_deux_sauvegardes_dans_la_meme_seconde(self, tmp_path,
                                                   monkeypatch):
        from suivi_write import RowKey, SuiviWriter
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx")
        monkeypatch.setattr("suivi_write.datetime", _FrozenSecond)
        # Clé sans date : la recherche compare aux dates du classeur.
        key = RowKey(nom_contrat="Contrat A", n_site_tadarida="212097",
                     n_point_fixe="Z3", n_enregistreur=7)
        w = SuiviWriter(path)
        w.update_row(key, {"etat": "premier"})
        w.update_row(key, {"etat": "second"})
        backups = list((tmp_path / "_backups").glob("*_backup_*.xlsx"))
        assert len(backups) == 2

    def _cleanup_kwargs(self, sess, meta):
        return dict(
            session=sess,
            thresholds={"chiros": 0.5, "orthos": 0.5, "micromam": 0.5,
                        "oiseaux": 0.5},
            disabled=set(), silent_policy="keep", unknown_action="keep",
            dry_run=False, force=False, meta=meta)

    def _suivi_meta(self):
        return _meta(date_debut=datetime(2026, 6, 1), nom_contrat="Contrat A",
                     n_site_tadarida="212097", n_point_fixe="Z3",
                     n_passage=2, n_enregistreur=7)

    def test_nettoyer_garde_la_note_du_suivi(self, tmp_path, monkeypatch):
        import pipeline
        from verify import VerifyResult
        note = "Note terrain : micro mouillé"
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx",
                           comment_a=note)
        monkeypatch.setattr("suivi._default_path", lambda year=None: path)
        sess = tmp_path / "nuit"
        sess.mkdir()
        monkeypatch.setattr(
            "cleanup.cleanup_session",
            lambda **k: {"errors": [], "warnings": [], "n_deleted": 5,
                         "stats": {"files": {
                             "planned_kept": 3, "planned_deleted": 5,
                             "bytes_to_delete": 5 * 1024 * 1024}}})
        monkeypatch.setattr(
            pipeline, "verify_cleanup",
            lambda s, wav_dir=None: VerifyResult(verdict="PASS",
                                                 phase="cleanup"))
        out = pipeline.run_phase_cleanup(
            **self._cleanup_kwargs(sess, self._suivi_meta()))
        assert out.get("suivi_updated") is True, out
        com = _cell(path, 2, "Commentaires")
        assert com.startswith(note + "\n")
        assert "3 gardés, 5 supprimés" in com

    def test_nuit_deja_nettoyee_n_ecrit_rien(self, tmp_path, monkeypatch):
        import pipeline
        from verify import VerifyResult
        note = "Note terrain : micro mouillé"
        path = _make_suivi(tmp_path / "Suivi analyse Chiros 2026.xlsx",
                           comment_a=note)
        monkeypatch.setattr("suivi._default_path", lambda year=None: path)
        before = path.read_bytes()
        sess = tmp_path / "nuit"
        sess.mkdir()
        monkeypatch.setattr(
            "cleanup.cleanup_session",
            lambda **k: {"errors": [], "warnings": [
                "déjà nettoyé (cf manifest). Utilise --force pour relancer."]})
        monkeypatch.setattr(
            pipeline, "verify_cleanup",
            lambda s, wav_dir=None: VerifyResult(verdict="PASS",
                                                 phase="cleanup"))
        out = pipeline.run_phase_cleanup(
            **self._cleanup_kwargs(sess, self._suivi_meta()))
        assert not out.get("suivi_updated")
        assert path.read_bytes() == before
        assert _cell(path, 2, "Commentaires") == note
