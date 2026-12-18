"""
tests/test_audit_validation.py : audit du 2026-12-18, lot E.

Validations d'espèces envoyées au portail et exactitude de la Synthèse et
de l'onglet Activité (constats 10 à 17, 45 à 48, bornes de la relecture
du ``_Vu``). Client du portail simulé, aucune requête réseau, aucune
fenêtre ouverte : les méthodes des vues sont appelées sur un objet factice.
"""

from __future__ import annotations

import csv
import types
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest

_SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "issue3_benjamin"

OBS_HEADERS = [
    "nom du fichier", "temps_debut", "temps_fin", "frequence_mediane",
    "tadarida_taxon", "tadarida_probabilite", "tadarida_taxon_autre",
    "observateur_taxon", "observateur_probabilite",
    "validateur_taxon", "validateur_probabilite",
]


class _Fake:
    """Instance factice : les attributs donnés priment, le reste vient de la
    classe (méthodes réelles liées à l'objet factice)."""

    def __init__(self, cls, **attrs):
        self.__dict__["_cls"] = cls
        self.__dict__.update(attrs)

    def __getattr__(self, name):
        attr = getattr(self.__dict__["_cls"], name)
        if callable(attr):
            return types.MethodType(attr, self)
        return attr


class _Recorder:
    """Widget factice : mémorise les ``configure``."""

    def __init__(self):
        self.calls: list[dict] = []

    def configure(self, **kw):
        self.calls.append(kw)

    def texts(self) -> list[str]:
        return [str(c.get("text", "")) for c in self.calls]


def _var(value):
    return SimpleNamespace(get=lambda: value, set=lambda v: None)


def _obs_row(name, tad, proba=0.9, obs="", conf="", val=""):
    return [name, 1.0, 2.0, 40.0, tad, proba, "", obs, conf, val, ""]


def _wav(day: str, hhmmss: str, n: int = 0) -> str:
    return f"Car381009-2026-Pass1-Z1-2MU00693_{day}_{hhmmss}_{n:03d}"


# ---------------------------------------------------------------------------
# 10 : la Synthèse lit validateur_taxon
# ---------------------------------------------------------------------------

class TestSynthesisValidateur:
    HEADERS = ["nom du fichier", "tadarida_taxon", "observateur_taxon",
               "validateur_taxon"]
    ROWS = [
        ["f1", "Pippip", "", "Nyclei"],        # corrigé par le validateur
        ["f2", "Pippip", "", ""],               # Tadarida seul
        ["f3", "Pippip", "Pipkuh", "Nyclei"],   # validateur > observateur
    ]

    def test_validateur_prime(self):
        from synthesis import compute_night_synthesis
        s = compute_night_synthesis(self.HEADERS, self.ROWS)
        counts = {sp["taxon"]: sp["n_contacts"] for sp in s["species"]}
        assert counts == {"Nyclei": 2, "Pippip": 1}
        assert s["validated_contacts"] == 2

    def test_validated_only_compte_le_validateur(self):
        from synthesis import compute_night_synthesis
        s = compute_night_synthesis(self.HEADERS, self.ROWS, validated_only=True)
        assert {sp["taxon"]: sp["n_contacts"] for sp in s["species"]} == {"Nyclei": 2}

    def test_retained_taxon(self):
        from synthesis import _col_index, retained_taxon
        ci = _col_index(self.HEADERS)
        assert retained_taxon(self.ROWS[0], ci) == ("Nyclei", True)
        assert retained_taxon(self.ROWS[1], ci) == ("Pippip", False)
        assert retained_taxon(self.ROWS[2], ci) == ("Nyclei", True)


# ---------------------------------------------------------------------------
# 11 : Activité, Interprétation _Vu calculée nuit par nuit
# ---------------------------------------------------------------------------

class TestActivityMnhnPerNight:
    def _rows(self):
        rows = []
        # Nuit du 15 : 10 Pippip, 1 écouté et confirmé.
        for i in range(10):
            obs, conf = ("Pippip", "SUR") if i == 0 else ("", "")
            rows.append(_obs_row(_wav("20260715", f"22{i:02d}00"), "Pippip",
                                 0.95, obs, conf))
        # Nuit du 16 : 30 Pippip, aucun écouté.
        for i in range(30):
            rows.append(_obs_row(_wav("20260716", f"23{i:02d}00"), "Pippip", 0.95))
        return rows

    def test_aggregate_rows_par_nuit(self):
        from activity_graph import aggregate_rows
        agg = aggregate_rows(OBS_HEADERS, self._rows(), use_mnhn=True)
        per_night = defaultdict(int)
        for key, bins in agg.items():
            per_night[(key[3], key[4])] += sum(bins)
        assert per_night[("2026-07-15", "Pippip")] == 10
        assert per_night.get(("2026-07-16", "Pippip"), 0) == 0

    def test_meme_resultat_que_la_synthese(self):
        from activity_graph import aggregate_rows
        from chirosurf_nights import split_rows_by_biological_night
        from synthesis import compute_mnhn_synthesis
        rows = self._rows()
        synth = {}
        for sl in split_rows_by_biological_night(OBS_HEADERS, rows):
            res = compute_mnhn_synthesis(OBS_HEADERS, sl.rows)
            for sp in res["species"]:
                synth[(sl.night_date.isoformat(), sp["taxon"])] = sp["n_contacts"]
        agg = aggregate_rows(OBS_HEADERS, rows, use_mnhn=True)
        act = defaultdict(int)
        for key, bins in agg.items():
            act[(key[3], key[4])] += sum(bins)
        assert dict(act) == synth


# ---------------------------------------------------------------------------
# 46 : BOM, virgule décimale, export CSV pour un Excel français
# ---------------------------------------------------------------------------

class TestCsvFrancais:
    def _bom_csv(self, tmp_path) -> Path:
        p = tmp_path / "Nuit1_participation-abc-observations_Vu.csv"
        lines = [
            "nom du fichier;tadarida_taxon;tadarida_probabilite;"
            "observateur_taxon;observateur_probabilite",
            f"{_wav('20260715', '220000')};Pippip;0,85;Pippip;SUR",
            f"{_wav('20260715', '220500')};Pippip;0,3;;",
        ]
        p.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8-sig"))
        return p

    def test_synthese_lit_un_vu_avec_bom(self, tmp_path):
        from chirosurf_nights import load_observation_csv
        headers, rows = load_observation_csv(self._bom_csv(tmp_path))
        assert headers[0] == "nom du fichier" and len(rows) == 2

    def test_activite_lit_un_vu_avec_bom(self, tmp_path):
        from activity_graph import aggregate_rows, load_observation_table
        headers, rows = load_observation_table(self._bom_csv(tmp_path))
        assert headers[0] == "nom du fichier"
        agg = aggregate_rows(headers, rows)
        assert sum(sum(b) for b in agg.values()) == 2

    def test_seuil_synthese_virgule(self):
        from synthesis import compute_night_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite"]
        rows = [["f1", "Pippip", "0,85"], ["f2", "Pippip", "0,3"],
                ["f3", "Nyclei", 0.6]]
        s = compute_night_synthesis(headers, rows, min_tadarida_proba=0.5)
        assert {sp["taxon"]: sp["n_contacts"] for sp in s["species"]} == {
            "Pippip": 1, "Nyclei": 1}
        s2 = compute_night_synthesis(headers, rows, min_tadarida_proba="0,5")
        assert s2["total_contacts"] == 2

    def test_export_csv_virgule_decimale(self, tmp_path, monkeypatch):
        import gui_synthesis
        from gui_synthesis import SynthesisView
        out = tmp_path / "synthese.csv"
        monkeypatch.setattr(gui_synthesis.filedialog, "asksaveasfilename",
                            lambda **k: str(out))
        species = [{"taxon": "Pippip", "groupe": "chiros", "n_contacts": 3,
                    "n_valides": 1, "n_fichiers": 2, "validated": True,
                    "reached_75": True, "f75": 0.8, "n_pool": 3,
                    "n_forced": 0,
                    "activite": {"classe": "Faible", "referentiel": "national",
                                 "fiable": True, "q25": 4.0, "q75": 29.5,
                                 "q98": 120.0}}]
        fake = _Fake(
            SynthesisView,
            result={"method": "mnhn", "species": species, "total_contacts": 3,
                    "validated_contacts": 1, "richesse_chiros": 1,
                    "richesse_totale": 1, "total_fichiers": 2,
                    "n_proba_invalides": 0},
            session_path=Path("20260715_site381009_Z1_Pass1_enr01"),
            _reference={"x": 1}, _mixed_nights=False, _source_label="_Vu nuit 1",
            _mnhn_xlsx_warning=False, count_lbl=_Recorder(),
            _context_label=lambda: "été · national")
        fake._export_csv()
        raw = out.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")                # BOM pour Excel
        rows = list(csv.reader(raw.decode("utf-8-sig").splitlines(),
                               delimiter=";"))
        header = next(r for r in rows if r and r[0] == "Espece")
        line = next(r for r in rows if r and r[0] == "Pippip")
        cell = dict(zip(header, line))
        assert cell["F75"] == "0,8"
        assert cell["Q25"] == "4" and cell["Q75"] == "29,5" and cell["Q98"] == "120"
        assert cell["Contacts"] == "3"


# ---------------------------------------------------------------------------
# 47 : groupes de taxons établis d'après les listes du dépôt
# ---------------------------------------------------------------------------

class TestTaxonGroups:
    @pytest.mark.parametrize("code,group", [
        ("Barobt", "orthos"),       # Barbitistes : Barfis, Barsan, Barser
        ("Myogla", "micromam"),     # Campagnol : Arv*, Mic*, Chioniv
        ("Chiroptera", "chiros"),   # « Chauves-souris »
        ("Molsp.", "chiros"),       # Molossidae : Moldsp
        ("Antbou", "orthos"),       # Antaxius : Antcho, Anthis, Anthiu
        ("Calram", "orthos"),       # Éphippigère : Epheph, Corcho, Urorug…
        ("Ephter", "orthos"),       # Ephippiger : Epheph
        ("Meldes", "orthos"),       # Grillon : Grycam, Grybim, Nemsyl…
        ("Phalat", "orthos"),       # Phaneroptera : Phafal, Phanan
        ("Rhapon", "orthos"),       # Rhacocleis : Ptebon, Ptecor…
        ("Ratrat", "micromam"),     # Rattus : Ratnor
    ])
    def test_groupe(self, code, group):
        from taxons import classify_taxon, lookup_taxon
        assert classify_taxon(code) == group
        assert classify_taxon(code.lower()) == group
        assert lookup_taxon(code)["group"] == group

    @pytest.mark.parametrize("code", ["Anoalp", "Gligli"])
    def test_introuvables_non_classes(self, code):
        """Ni le genre ni le nom français dans les listes du dépôt."""
        from taxons import classify_taxon
        assert classify_taxon(code) == "unknown"

    def test_listes_inchangees(self):
        from taxons import classify_taxon
        assert classify_taxon("Barbar") == "chiros"
        assert classify_taxon("Myodau") == "chiros"
        assert classify_taxon("Myosp") == "chiros"


# ---------------------------------------------------------------------------
# 48 : « Toute la participation » = somme des nuits, _Vu compris
# ---------------------------------------------------------------------------

class TestParticipationCumul:
    def _setup(self, tmp_path):
        from chirosurf_nights import split_rows_by_biological_night
        rows = [_obs_row(_wav("20260715", f"2200{i:02d}"), "Pippip", 0.9)
                for i in range(5)]
        rows += [_obs_row(_wav("20260716", f"2200{i:02d}"), "Nyclei", 0.9)
                 for i in range(3)]
        vu = tmp_path / "Nuit1_participation-abc-observations_Vu.csv"
        with vu.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(OBS_HEADERS)
            for i, r in enumerate(rows[:5]):
                r = list(r)
                if i < 2:
                    r[7], r[8] = "Nyclei", "SUR"
                w.writerow(r)
        slices = split_rows_by_biological_night(OBS_HEADERS, rows)
        return rows, slices, vu

    def _fake(self, tmp_path, validated_only=False):
        from gui_synthesis import SynthesisView
        rows, slices, vu = self._setup(tmp_path)
        return _Fake(
            SynthesisView, _data_ready=True,
            validated_only_var=_var(validated_only), mnhn_var=_var(False),
            chiros_only_var=_var(False), min_proba_var=_var(""),
            _mixed_nights=True, _slices=slices,
            _vu_by_night={1: SimpleNamespace(vu_path=vu)},
            _headers=list(OBS_HEADERS), _rows=rows,
            _base_source_label="xlsx (toute la participation)",
            _source_label="xlsx (toute la participation)",
            _apply_activity=lambda: None)

    def test_cumul_remplace_la_nuit_par_son_vu(self, tmp_path):
        fake = self._fake(tmp_path)
        fake._recompute()
        counts = {s["taxon"]: s["n_contacts"] for s in fake.result["species"]}
        assert counts == {"Pippip": 3, "Nyclei": 5}
        assert fake.result["total_contacts"] == 8
        assert "_Vu" in fake._source_label

    def test_cumul_validees_seulement(self, tmp_path):
        fake = self._fake(tmp_path, validated_only=True)
        fake._recompute()
        counts = {s["taxon"]: s["n_contacts"] for s in fake.result["species"]}
        assert counts == {"Nyclei": 2}


# ---------------------------------------------------------------------------
# Bornes de la relecture du _Vu (SPEC P8)
# ---------------------------------------------------------------------------

class TestMnhnBornes:
    def test_f75_seuil_inclus(self):
        """SPEC P8 : plus haut k tel que 4 * cumul >= 3 * n (75 % pile compte)."""
        from synthesis import mnhn_f75
        bins = [1, 0, 0, 0, 0, 0, 0, 0, 0, 3]       # 3/4 = 75 % à >= 0.9
        assert mnhn_f75(bins) == 9
        bins = [2, 0, 0, 0, 0, 0, 0, 0, 0, 5]       # 5/7 < 75 % à >= 0.9
        assert mnhn_f75(bins) == 0

    def test_f75_graphe_nyclei(self):
        """Exemple de la SPEC : 102 contacts, 71 à >= 0.90, 78 à >= 0.80."""
        from synthesis import mnhn_f75
        bins = [0] * 10
        bins[9], bins[8], bins[0] = 71, 7, 24
        assert mnhn_f75(bins) == 8

    def test_f75_bande_validee_a_75_pile(self):
        from synthesis import compute_mnhn_synthesis
        headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
                   "observateur_taxon"]
        rows = [["a", "Pippip", 0.95, "Pippip"], ["b", "Pippip", 0.95, ""],
                ["c", "Pippip", 0.92, ""], ["d", "Pippip", 0.05, ""]]
        sp = compute_mnhn_synthesis(headers, rows)["species"][0]
        assert sp["f75"] == 0.9 and sp["reached_75"] is True
        assert sp["n_contacts"] == 4

    @pytest.mark.parametrize("value,band", [
        (0.0, 0), ("0.0999", 0), (0.1, 1), ("0,1", 1), (0.3, 3), ("0.3", 3),
        (0.7, 7), ("0.7", 7), (0.8999, 8), (0.9, 9), (1.0, 9), (1.5, 9),
    ])
    def test_bandes_exclusives(self, value, band):
        """Bandes [k/10, (k+1)/10) ; p >= 1 dans la bande 0.9 (SPEC P8)."""
        from synthesis import mnhn_proba_bin
        assert mnhn_proba_bin(value) == band

    @pytest.mark.parametrize("value", [None, "", "abc", -0.1, float("nan"),
                                       float("inf")])
    def test_proba_illisible_hors_pool(self, value):
        from synthesis import mnhn_proba_bin
        assert mnhn_proba_bin(value) is None
