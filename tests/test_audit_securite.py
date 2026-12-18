"""Audit de sécurité et de build : formules dans les exports, identifiants
lus sur disque dans les URL, jeton en argument, garde http, URL S3 signées
dans les erreurs, extension Rust embarquée, lien exe / commit, CI."""

from __future__ import annotations

import csv
import shutil
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OID = "5f1e2d3c4b5a69788796a5b4"            # ObjectId valide (24 hexa)
FORMULA = '=HYPERLINK("http://hote.exemple/x","clic")'


# ---------------------------------------------------------------------------
# S2 : injection de formules dans les exports
# ---------------------------------------------------------------------------

class TestFormulesDansLesExports:

    @pytest.mark.parametrize("value", [
        FORMULA, "+cmd|' /C calc'!A0", "-2+3+cmd|' /C calc'!A0",
        "@SUM(1+1)", "\t=1+1", "\r=1+1"])
    def test_csv_safe_neutralise_une_formule(self, value):
        from safe_cells import csv_safe
        assert csv_safe(value) == "'" + value

    @pytest.mark.parametrize("value", [
        "-3", "-0,5", "+33", "-1.5e-05", "12", "Pippip", "", "a=b", None, -3,
        0.5])
    def test_csv_safe_laisse_les_nombres_et_le_texte(self, value):
        from safe_cells import csv_safe
        assert csv_safe(value) == value

    def _registry(self, tmp_path):
        from registry import Registry
        reg = Registry(tmp_path / "ws")
        reg.upsert_session({
            "id": "n1", "nom_contrat": "@SUM(1+1)", "commentaires": FORMULA,
            "n_site_tadarida": "130286", "n_point_fixe": "Z5",
            "temperature_debut": -3, "date_debut": "2026-06-24T21:00:00"})
        return reg

    def test_export_csv_du_registre(self, tmp_path):
        reg = self._registry(tmp_path)
        try:
            out = reg.export_to_csv(tmp_path / "registre.csv")["path"]
        finally:
            reg.close()
        rows = list(csv.reader(
            Path(out).read_text(encoding="utf-8-sig").splitlines(),
            delimiter=";"))
        cell = dict(zip(rows[0], rows[1]))
        assert cell["commentaires"] == "'" + FORMULA
        assert cell["nom_contrat"] == "'@SUM(1+1)"
        assert cell["temperature_debut"] in ("-3", "-3.0")    # nombre intact
        assert cell["n_site_tadarida"] == "130286"

    def test_export_xlsx_du_registre_cellule_texte(self, tmp_path):
        import openpyxl
        reg = self._registry(tmp_path)
        dest = tmp_path / "registre.xlsx"
        try:
            reg.export_to_xlsx(dest)
        finally:
            reg.close()
        with zipfile.ZipFile(dest) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "<f>" not in sheet
        ws = openpyxl.load_workbook(dest).active
        cells = {c.value: c for row in ws.iter_rows() for c in row}
        assert cells[FORMULA].data_type == "s"           # même chaîne, texte
        assert "@SUM(1+1)" in cells

    def test_export_csv_de_la_synthese(self, tmp_path, monkeypatch):
        import gui_synthesis
        from gui_synthesis import SynthesisView
        out = tmp_path / "synthese.csv"
        monkeypatch.setattr(gui_synthesis.filedialog, "asksaveasfilename",
                            lambda **k: str(out))

        def showerror(*a, **k):
            raise AssertionError(f"export en échec : {a}")
        monkeypatch.setattr(gui_synthesis.messagebox, "showerror", showerror)
        species = [{"taxon": FORMULA, "groupe": "chiros", "n_contacts": 3,
                    "n_valides": 1, "n_fichiers": 2, "validated": True,
                    "f75": -0.5}]
        lbl = types.SimpleNamespace(configure=lambda **k: None)
        fake = types.SimpleNamespace(
            result={"method": "mnhn", "species": species, "total_contacts": 3,
                    "validated_contacts": 1, "richesse_chiros": 1,
                    "richesse_totale": 1, "total_fichiers": 2,
                    "n_proba_invalides": 0},
            session_path=Path("@nuit"), _reference=None, _mixed_nights=False,
            _source_label="=1+1", _mnhn_xlsx_warning=False, count_lbl=lbl)
        SynthesisView._export_csv(fake)
        rows = list(csv.reader(out.read_text(encoding="utf-8-sig").splitlines(),
                               delimiter=";"))
        flat = [c for r in rows for c in r]
        assert "'" + FORMULA in flat and FORMULA not in flat
        assert "'@nuit" in flat and "'=1+1" in flat
        line = next(r for r in rows if r and r[0] == "'" + FORMULA)
        assert "-0,5" in line                       # nombre négatif intact

    def test_tableur_observations_cellule_texte_et_relecture(self, tmp_path):
        import openpyxl
        from cleanup import _read_observations
        from vigiechiro_api import VigieChiroClient
        titre = '=HYPERLINK("http://hote.exemple","f.wav")'
        donnees = [{"_id": OID, "titre": titre, "observations": [
            {"temps_debut": 1.0, "temps_fin": 2.0,
             "tadarida_taxon": {"libelle_court": "=1+1"},
             "tadarida_probabilite": 0.9}]}]
        c = VigieChiroClient("A" * 32)
        c.iter_donnees = lambda pid, on_progress=None, **kw: iter(donnees)
        dst = tmp_path / f"participation-{OID}-observations.xlsx"
        c.download_observations_as_xlsx(OID, dst)
        with zipfile.ZipFile(dst) as z:
            name = next(n for n in z.namelist()
                        if n.startswith("xl/worksheets/sheet"))
            assert "<f>" not in z.read(name).decode("utf-8")
        row = [cell for cell in list(openpyxl.load_workbook(dst).active
                                     .iter_rows())[1]]
        assert (row[0].value, row[0].data_type) == (titre, "s")
        assert (row[4].value, row[4].data_type) == ("=1+1", "s")
        assert (row[1].value, row[1].data_type) == (1.0, "n")
        # Relecture par ChiroTool (nettoyage) : la même chaîne revient.
        _headers, data = _read_observations(dst)
        assert data[0][0] == titre and data[0][4] == "=1+1"
        assert data[0][5] == 0.9
