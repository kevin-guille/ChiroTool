"""Optimisations sans changement de résultat (passe de performance).

Chaque test fixe ce que la version plus lente rendait : cellules colorées
du tableur annoté, tailles relevées, fichiers retenus, ordre, agrégats.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

HEADERS = ["nom du fichier", "temps_debut", "temps_fin", "frequence_mediane",
           "tadarida_taxon", "tadarida_probabilite", "tadarida_taxon_autre",
           "observateur_taxon", "observateur_probabilite",
           "validateur_taxon", "validateur_probabilite"]
THR = {"chiros": 0.5, "orthos": 0.5, "micromam": 0.5, "oiseaux": 0.5}
PREFIX = "Car212097-2025-Pass2-Z3-SMU03126_20250903_"
NIGHT = "20250903_site212097_Z3_Pass2_enr07"


def _te(i: int) -> str:
    return f"{PREFIX}22{i:02d}00_000"


# =========================================================================
# Nettoyer : tableur annoté et tailles
# =========================================================================

class TestCleanupAnnotatedSheet:

    def _night(self, tmp_path, rows, sizes=None):
        night = tmp_path / "Contrat" / NIGHT
        dk = night / "Data_k"
        dk.mkdir(parents=True)
        for i in range(4):
            size = (sizes or {}).get(i, 12)
            (dk / f"{_te(i)}.wav").write_bytes(b"R" * size)
        path = night / "participation-abc-observations.csv"
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADERS)
            for r in rows:
                w.writerow(r)
        return night, dk

    def test_every_cell_up_to_widest_row_so_far_is_colored(self, tmp_path):
        """Lignes CSV de longueurs différentes : comme ``ws[n]``, la ligne
        est colorée de la colonne 1 à la plus large ligne déjà écrite
        (en-tête compris), cellules vides créées comprises."""
        import openpyxl
        from cleanup import cleanup_session

        full = lambda i, tx, p: [_te(i), "1", "2", "45", tx, p, "", "", "", "", ""]
        rows = [
            full(0, "Pippip", "0.9"),                       # 14 colonnes
            [_te(1), "1", "2", "45", "noise", "0.9"],        # courte
            full(2, "Pippip", "0.9") + ["x", "y"],           # plus large
            [_te(3), "1", "2", "45", "Pippip", "0.1"],       # courte, après
        ]
        night, _dk = self._night(tmp_path, rows)
        out = cleanup_session(night, THR, set(), dry_run=False,
                              allow_mass_delete=True)
        assert not out["errors"], out["errors"]

        wb = openpyxl.load_workbook(out["observations_output"])
        ws = wb.active
        assert ws.max_row == 5
        assert ws.max_column == 16
        keep, dele = "00EFFFE6", "00FFE6E6"
        expected = [  # (couleur, largeur colorée)
            (keep, 14),   # 11 + 3
            (dele, 14),   # 6 + 3 < 14 : largeur de l'en-tête
            (keep, 16),   # 13 + 3
            (dele, 16),   # plus courte, mais la ligne 3 a élargi
        ]
        for n, (color, width) in enumerate(expected, start=2):
            for col in range(1, width + 1):
                cell = ws.cell(row=n, column=col)
                assert cell.fill.fill_type == "solid", (n, col)
                assert cell.fill.start_color.rgb == color, (n, col)
            assert ws.cell(row=n, column=width + 1).fill.fill_type is None
        # En-tête jamais coloré.
        assert ws.cell(row=1, column=1).fill.fill_type is None
        wb.close()

    def test_sizes_come_from_the_listing(self, tmp_path):
        """Tailles par WAV relevées au balayage : mêmes totaux qu'avec un
        ``stat`` par fichier. Un dossier ``x.wav`` et un fichier nommé
        ``.wav`` ne sont pas des WAV."""
        from cleanup import cleanup_session

        full = lambda i, tx, p: [_te(i), "1", "2", "45", tx, p, "", "", "", "", ""]
        rows = [full(0, "Pippip", "0.9"), full(1, "noise", "0.9"),
                full(2, "noise", "0.9"), full(3, "Pippip", "0.9")]
        night, dk = self._night(tmp_path, rows,
                                sizes={0: 100, 1: 2000, 2: 30, 3: 4})
        (dk / "dossier.wav").mkdir()
        (dk / ".wav").write_bytes(b"x" * 999)
        (dk / "notes.txt").write_bytes(b"x" * 555)
        (dk / "MAJ.WAV").write_bytes(b"x" * 7)   # silencieux, compté

        out = cleanup_session(night, THR, set(), dry_run=True,
                              allow_mass_delete=True)
        files = out["stats"]["files"]
        assert files["total_wav_on_disk"] == 5
        assert files["bytes_total"] == 100 + 2000 + 30 + 4 + 7
        assert files["bytes_to_delete"] == 2000 + 30 + 7
        assert files["planned_deleted"] == 3


# =========================================================================
# Registre : export xlsx
# =========================================================================

class TestRegistryExportXlsx:

    def test_rows_colored_by_state_on_full_width(self, tmp_path):
        """Chaque ligne d'une nuit à l'état connu est colorée sur toute la
        largeur de l'en-tête, colonnes personnalisées comprises."""
        import openpyxl
        from registry import Registry

        reg = Registry(tmp_path)
        try:
            reg.add_custom_column("labo", "Labo")
            reg.upsert_session({"id": "a", "date_debut": "2026-06-03",
                                "renamed": 1, "te10_done": 1,
                                "custom_fields": {"labo": "X"}})
            reg.upsert_session({"id": "b", "date_debut": "2026-06-02"})
            reg.upsert_session({"id": "c", "date_debut": "2026-06-01",
                                "renamed": 1, "te10_done": 1, "uploaded": 1,
                                "analyzed": 1, "cleaned": 1})
            rows = reg.all_sessions(include_archived=True)
            dest = reg.export_to_xlsx(tmp_path / "r.xlsx")
        finally:
            reg.close()
        colors = {"not_started": "00FFE6E6", "prepared": "00FFE8CC",
                  "in_progress": "00FFFDE6", "processed": "00E6FFE6"}
        wb = openpyxl.load_workbook(dest)
        ws = wb.active
        width = ws.max_column
        assert ws.max_row == len(rows) + 1
        assert ws.cell(row=1, column=width).value == "Labo"
        for n, s in enumerate(rows, start=2):
            for col in range(1, width + 1):
                assert ws.cell(row=n, column=col).fill.fgColor.rgb \
                    == colors[s["etat_global"]], (n, col)
        assert ws.cell(row=1, column=1).fill.fill_type is None
        wb.close()


# =========================================================================
# Export : plan (estimation du volume)
# =========================================================================

def _walk_reference(root: Path):
    """Parcours d'avant : os.walk, puis is_file, is_symlink et stat."""
    import os
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.is_file() and not p.is_symlink():
                yield p, p.stat().st_size


class TestPlanExportListing:

    def _night(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        dk = night / "Data_k"
        (dk / "sous" / "plus_bas").mkdir(parents=True)
        (dk / ".cache").mkdir()
        (dk / "dossier.wav").mkdir()
        for i in range(5):
            (dk / f"{_te(i)}.wav").write_bytes(b"x" * (10 + i))
        (dk / "sous" / "a.wav").write_bytes(b"y" * 7)
        (dk / "sous" / "plus_bas" / "b.txt").write_bytes(b"z" * 3)
        (dk / ".cache" / "c.wav").write_bytes(b"c" * 50)
        (dk / "dossier.wav" / "d.wav").write_bytes(b"d" * 4)
        cs = night / "chirosurf"
        cs.mkdir()
        (cs / "nuit1_Vu.csv").write_bytes(b"a;b\n")
        (night / "Data").mkdir()
        (night / "Data" / "raw.wav").write_bytes(b"r" * 21)
        (night / "_session_manifest.json").write_text("{}", encoding="utf-8")
        return night

    def test_same_files_order_and_sizes(self, tmp_path):
        from export_sessions import ExportSessionSpec, plan_export

        night = self._night(tmp_path)
        plan = plan_export([ExportSessionSpec(session_path=night,
                                              include_data=True,
                                              include_data_k=True)],
                           tmp_path / "dest", stamp="t")
        rel = "Contrat/" + NIGHT
        got = [(f.src, f.rel_dst, f.size) for f in plan.files
               if f.kind == "data_k"]
        dk = night.resolve() / "Data_k"
        want = [(str(p), f"{rel}/Data_k/{p.relative_to(dk).as_posix()}", n)
                for p, n in _walk_reference(dk)]
        assert got == want
        assert len(got) == 8      # 5 + a.wav + b.txt + d.wav, pas .cache
        data = [(f.rel_dst, f.size) for f in plan.files if f.kind == "data"]
        assert data == [(f"{rel}/Data/raw.wav", 21)]
        cs = [(f.rel_dst, f.size) for f in plan.files if f.kind == "meta"
              and "chirosurf" in f.rel_dst]
        assert cs == [(f"{rel}/chirosurf/nuit1_Vu.csv", 4)]
        assert plan.estimated_bytes == sum(f.size for f in plan.files)
        assert plan.sessions[0]["n_files"] == len(plan.files)


# =========================================================================
# Activité : agrégat (nom de fichier analysé une fois par WAV)
# =========================================================================

def _aggregate_reference(headers, rows, bin_minutes=30, chiros_only=False):
    """Calcul ligne à ligne, sans mémoire entre les lignes."""
    from activity_graph import (_bin_index, _header_index, _night_date_iso,
                                is_chiro_taxon, parse_filename_context,
                                parse_filename_time)
    idx = _header_index(headers)
    order = [idx.get("validateur_taxon"), idx.get("observateur_taxon"),
             idx.get("tadarida_taxon")]
    out: dict = {}
    for r in rows:
        fname = r[idx["nom du fichier"]]
        if not fname:
            continue
        taxon = None
        for i in order:
            v = r[i] if i is not None and i < len(r) else None
            if v is not None and str(v).strip():
                taxon = str(v).strip()
                break
        taxon = taxon or "(?)"
        if chiros_only and not is_chiro_taxon(taxon):
            continue
        t = parse_filename_time(str(fname))
        if not t:
            continue
        ctx = parse_filename_context(str(fname)) or {
            "site": "?", "point": "?", "passage": None}
        key = (ctx["site"], ctx["point"], ctx["passage"],
               _night_date_iso(t[0], t[1]), taxon)
        out.setdefault(key, [0] * (1440 // bin_minutes))
        out[key][_bin_index(t[1], bin_minutes)] += 1
    return out


class TestActivityAggregate:

    def _rows(self):
        f1 = "Car212097-2025-Pass2-Z3-SMU03126_20250903_221500_000"
        f2 = "Car212097-2025-Pass2-Z3-SMU03126_20250904_013000_000.wav"
        f3 = "SMU03126_20250904_030000"            # sans contexte
        f4 = "Car130286-2025-Pass1-A1-SMU00001_20250903_235959_000"
        return [
            [f1, 1, 2, 45, "Pippip", 0.9, "", "", "", "", ""],
            [f1, 3, 4, 45, "noise", 0.9, "", "", "", "", ""],
            [f1, 5, 6, 45, "Pippip", 0.2, "", "Nyclei", "SUR", "", ""],
            [f2, 1, 2, 45, "Tetvir", 0.8, "", "", "", "Eptser", "SUR"],
            [f2, 1, 2, 45, "Tetvir", 0.8, "", "", "", "", ""],
            [f3, 1, 2, 45, "Pippip", 0.7],              # ligne courte
            [f3, 1, 2, 45, None, None, "", "", "", "", ""],
            [f4, 1, 2, 45, "Barbar", 0.9, "", "", "", "", ""],
            [f4, 1, 2, 45, "Barbar", 0.9, "", "", "", "", ""],
            ["", 1, 2, 45, "Pippip", 0.9, "", "", "", "", ""],
            ["note.txt", 1, 2, 45, "Pippip", 0.9, "", "", "", "", ""],
        ]

    @pytest.mark.parametrize("bin_minutes", [15, 30, 60])
    @pytest.mark.parametrize("chiros_only", [False, True])
    def test_same_bins_as_row_by_row(self, bin_minutes, chiros_only):
        from activity_graph import aggregate_rows
        rows = self._rows()
        got = aggregate_rows(HEADERS, rows, bin_minutes=bin_minutes,
                             chiros_only=chiros_only)
        assert got == _aggregate_reference(HEADERS, rows, bin_minutes,
                                           chiros_only)
        assert got   # pas un test vide

    def test_best_taxon_reads_the_row(self):
        from activity_graph import best_taxon
        row = ["f", 1, 2, 45, " Pippip ", 0.9, "", "", "", "  ", ""]
        assert best_taxon(row, 9, 7, 4) == "Pippip"
        assert best_taxon(row, 20, None, 4) == "Pippip"   # colonne absente
        assert best_taxon(["f", None], 9, 7, 1) is None


# =========================================================================
# Scan : chaque dossier listé une fois par nuit
# =========================================================================

def _wav(path: Path, sr: int) -> None:
    import wave
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * 20)


class TestAnalyzeSessionListingOnce:

    def _layouts(self, tmp_path):
        """Dispositions du scan : racine, Data/, Data_k seul, miroirs."""
        camp = tmp_path / "Contrat"
        a = camp / "20250903_site212097_Z3_Pass2_enr07"      # WAV racine
        for i in range(3):
            _wav(a / f"{PREFIX}22{i:02d}00.wav", 384000)
        (a / "notes.txt").write_text("x", encoding="utf-8")
        (a / "x.WAV").mkdir()                                  # dossier .WAV
        b = camp / "SD1"                                       # Data/ brut
        for i in range(4):
            _wav(b / "Data" / f"SMU03126_20250903_22{i:02d}00.wav", 384000)
        (b / "Data" / "SMU03126_Summary.txt").write_text(
            "DATE,TIME,LAT,,LON,,POWER(V),TEMP(C),#FILES,#FS-FILES\n",
            encoding="utf-8")
        _wav(b / "Data_k" / f"{_te(0)}.wav", 38400)
        c = camp / "20250904_site212097_Z3_Pass2_enr07"       # Data_k seul
        for i in range(5):
            _wav(c / "Data_k" / f"{_te(i)}.wav", 38400)
        (c / "Data_k" / "1.w4v").write_bytes(b"x")
        (c / "participation-abc-observations.xlsx").write_bytes(b"PK")
        (c / "_stats_before_cleanup.json").write_text("{}", encoding="utf-8")
        d = camp / "20250905_site212097_Z3_Pass2_enr07"       # 3 miroirs
        for i in range(2):
            _wav(d / "Data_k" / f"{_te(i)}.wav", 38400)
        _wav(d / "1-K" / f"{_te(8)}.wav", 38400)
        for i in range(3):
            _wav(camp / "Data_k" / d.name / f"{_te(i)}.wav", 38400)
        return [a, b, c, c / "Data_k", d, d / "1-K"]

    def test_same_state_with_and_without_listing_cache(self, tmp_path):
        from chiro_core import (_LISTINGS, _analyze_session_root,
                                analyze_session, resolve_session_root)
        for folder in self._layouts(tmp_path):
            cached = analyze_session(folder)
            assert _LISTINGS.get() is None
            direct = _analyze_session_root(resolve_session_root(folder), 3)
            assert cached.to_dict() == direct.to_dict(), folder.name
            for n in (0, 1, -1):
                assert (analyze_session(folder, n).to_dict()
                        == _analyze_session_root(
                            resolve_session_root(folder), n).to_dict())

    def test_counts_and_flags(self, tmp_path):
        from chiro_core import analyze_session
        a, b, c, _, d, _ = self._layouts(tmp_path)
        sa = analyze_session(a)
        assert (sa.n_wav, sa.n_wav_vigiechiro, sa.n_wav_raw) == (3, 3, 0)
        sb = analyze_session(b)
        assert (sb.n_wav, sb.n_wav_raw, sb.has_summary_txt) == (4, 4, True)
        assert sb.has_data_k_mirror
        sc = analyze_session(c)
        assert (sc.n_wav, sc.n_w4v, sc.n_wav_with_000_suffix) == (5, 1, 5)
        assert sc.flag_analyzed and sc.flag_cleaned and sc.flag_te10_done
        assert sc.sr_samples == [38400, 38400, 38400]
        sd = analyze_session(d)        # premier miroir local garni
        assert sd.n_wav in (1, 2) and sd.has_data_k_mirror

    def test_no_listing_kept_between_two_scans(self, tmp_path):
        """Un fichier ajouté entre deux scans est vu au second."""
        from chiro_core import analyze_session
        c = self._layouts(tmp_path)[2]
        assert analyze_session(c).n_wav == 5
        _wav(c / "Data_k" / f"{_te(7)}.wav", 38400)
        assert analyze_session(c).n_wav == 6

    def test_listing_error_mid_way_keeps_the_old_answers(self, tmp_path,
                                                         monkeypatch):
        """Erreur pendant un listing : chaque fonction rend ce qu'elle
        rendait (iterdir : rien ; scan des WAV : les entrées déjà lues)."""
        import os
        import chiro_core
        from chiro_core import (SessionState, _dir_has_wavs,
                                _files_with_suffixes, _listing_scope,
                                _scan_wavs)
        d = tmp_path / "d"
        for i in range(3):
            _wav(d / f"{_te(i)}.wav", 38400)
        real = os.scandir

        class _Broken:
            def __init__(self, path):
                self._it = real(path)
                self._n = 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self._it.close()

            def __iter__(self):
                return self

            def __next__(self):
                if self._n == 2:
                    raise OSError("disque débranché")
                self._n += 1
                return next(self._it)

        monkeypatch.setattr(chiro_core.os, "scandir", _Broken)
        with _listing_scope():
            assert _dir_has_wavs(d) is False
            assert _files_with_suffixes(d, (".wav",)) is None
            st = SessionState(path=d, name="d", campaign="")
            _scan_wavs(d, st)
            assert st.n_wav == 2


# =========================================================================
# Récap du Nettoyage : WAV comptés et pesés en un listing
# =========================================================================

class TestCleanupRecapDiskBlock:

    def test_same_count_and_size_as_glob(self, tmp_path):
        from gui_cleanup_recap import _wav_count_and_size
        d = tmp_path / "Data_k"
        d.mkdir()
        (d / "a.wav").write_bytes(b"x" * 10)
        (d / "B.WAV").write_bytes(b"x" * 7)
        (d / ".wav").write_bytes(b"x" * 3)
        (d / "notes.txt").write_bytes(b"x" * 100)
        (d / "c.wav.bak").write_bytes(b"x" * 100)
        (d / "dossier.wav").mkdir()
        (d / "dossier.wav" / "d.wav").write_bytes(b"x" * 100)
        # Référence : d.glob("*.wav") tel que Windows le lit, sans casse.
        # Sous Linux, glob distingue la casse et oublierait B.WAV.
        import fnmatch
        ref = [p for p in d.iterdir()
               if fnmatch.fnmatch(p.name.lower(), "*.wav")]
        expected_n = len(ref)
        expected_bytes = sum(p.stat().st_size for p in ref)
        assert _wav_count_and_size(d) == (expected_n, expected_bytes)
        assert _wav_count_and_size(d)[0] == 4
        assert _wav_count_and_size(tmp_path / "absent") == (0, 0)
        assert _wav_count_and_size(d / "a.wav") == (0, 0)


# =========================================================================
# Vérifier : WAV listés sans appel disque par fichier
# =========================================================================

class TestVerifyListing:

    def _reference(self, folder: Path) -> list[Path]:
        return sorted(p for p in folder.iterdir()
                      if p.is_file() and p.suffix.lower() == ".wav")

    def test_same_files_as_is_file_per_entry(self, tmp_path):
        from verify import _wav_files
        for name in ("b.wav", "A.WAV", "c.Wav", ".wav", "notes.txt", "x.wav.tmp"):
            (tmp_path / name).write_bytes(b"x")
        (tmp_path / "dossier.wav").mkdir()
        assert _wav_files(tmp_path) == self._reference(tmp_path)
        assert {p.name for p in _wav_files(tmp_path)} == {"b.wav", "A.WAV", "c.Wav"}

    def test_no_stat_per_wav(self, tmp_path, monkeypatch):
        """verify_rename et verify_te10 sur 60 tranches : le nombre
        d'appels ``is_file`` ne dépend plus du nombre de WAV."""
        import pathlib
        from verify import verify_rename, verify_te10
        night = tmp_path / "20260619_site212097_Z3_Pass2_enr07"
        raw = night / "Data"
        dk = night / "Data_k"
        raw.mkdir(parents=True)
        dk.mkdir()
        for i in range(60):
            stem = f"Car212097-2026-Pass2-Z3-SMU03126_20260619_2{i // 60:01d}{i % 60:02d}00"
            _wav(raw / f"{stem}.wav", 384_000)
            _wav(dk / f"{stem}_000.wav", 38_400)
        calls = []
        real = pathlib.Path.is_file

        def counting(self):
            calls.append(self.name)
            return real(self)
        monkeypatch.setattr(pathlib.Path, "is_file", counting)
        assert verify_rename(night).verdict == "PASS"
        assert verify_te10(night).verdict == "PASS"
        assert sum(n.lower().endswith(".wav") for n in calls) < 10, len(calls)


class TestNightCsvListing:

    def test_no_stat_per_wav(self, tmp_path, monkeypatch):
        """CSV par nuit : les WAV de Data_k ne sont plus interrogés un par
        un, seuls les ``.csv`` le sont."""
        import pathlib
        from chirosurf_nights import _iter_candidate_csvs
        dk = tmp_path / "Data_k"
        dk.mkdir()
        for i in range(200):
            (dk / f"t{i:03d}_000.wav").write_bytes(b"")
        (dk / "Nuit1_obs.csv").write_text("x", encoding="utf-8")
        (dk / "dossier.csv").mkdir()
        calls = []
        real = pathlib.Path.is_file

        def counting(self):
            calls.append(self.name)
            return real(self)
        monkeypatch.setattr(pathlib.Path, "is_file", counting)
        assert [p.name for p in _iter_candidate_csvs(tmp_path)] == ["Nuit1_obs.csv"]
        assert not any(n.endswith(".wav") for n in calls)
