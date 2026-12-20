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



def _issue3_sample(name: str) -> Path:
    """Fichier d'exemple de l'issue #3. ``samples/`` reste local (non
    publié) : sans lui, le test se saute."""
    base = Path(__file__).resolve().parent.parent / "samples"
    for folder in sorted(base.glob("issue3_*")):
        if (folder / name).is_file():
            return folder / name
    return base / "issue3" / name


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
# 12 et 45 : code Tadarida dans la clé d'appariement, nom de feuille
# ---------------------------------------------------------------------------

class TestMatchKeyTadarida:
    CI = {"nom du fichier": 0, "temps_debut": 1, "temps_fin": 2,
          "tadarida_taxon": 3}
    ROWS = [["f.wav", 1.0, 2.0, "Pippip"], ["f.wav", 1.0, 2.0, "Nyclei"]]

    def _entries(self, with_taxon=True):
        out = []
        for i, tad in enumerate(("Pippip", "Nyclei")):
            e = {"donnee_id": "d1", "obs_index": i, "nom_fichier": "f.wav",
                 "temps_debut": 1.0, "temps_fin": 2.0}
            if with_taxon:
                e["tadarida_taxon"] = tad
            out.append(e)
        return out

    def test_deux_taxons_du_meme_son_appariables(self):
        from sync_state import build_row_key_map
        rk, n = build_row_key_map(self.ROWS, self.CI, self._entries())
        assert rk == {0: "d1#0", 1: "d1#1"} and n == 0

    def test_casse_du_code_ignoree(self):
        from sync_state import build_row_key_map
        rows = [["f.wav", 1.0, 2.0, "pippip"], ["f.wav", 1.0, 2.0, "NYCLEI"]]
        rk, n = build_row_key_map(rows, self.CI, self._entries())
        assert rk == {0: "d1#0", 1: "d1#1"} and n == 0

    def test_ancien_sidecar_sans_taxon_reste_exclu(self):
        from sync_state import build_row_key_map
        rk, n = build_row_key_map(self.ROWS, self.CI, self._entries(False))
        assert rk == {} and n == 2

    def test_cle_encore_ambigue_exclue(self):
        from sync_state import build_row_key_map
        entries = self._entries()
        entries[1]["tadarida_taxon"] = "Pippip"
        rows = [["f.wav", 1.0, 2.0, "Pippip"], ["f.wav", 1.0, 2.0, "Pippip"]]
        rk, n = build_row_key_map(rows, self.CI, entries)
        assert rk == {} and n == 2

    def test_entries_from_donnees_porte_le_taxon(self):
        from vigiechiro_api import entries_from_donnees
        donnees = [{"_id": "d1", "titre": "f.wav", "observations": [
            {"temps_debut": 1.0, "temps_fin": 2.0,
             "tadarida_taxon": {"_id": "x" * 24, "libelle_court": "Pippip"}},
            {"temps_debut": 1.0, "temps_fin": 2.0, "tadarida_taxon": "Nyclei"},
            {"temps_debut": 3.0, "temps_fin": 4.0},
        ]}]
        e = entries_from_donnees(donnees)
        assert [x["tadarida_taxon"] for x in e] == ["Pippip", "Nyclei", None]

    def _fake_client(self, donnees):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def fake_iter(pid, on_progress=None, **kw):
            yield from donnees
        c.iter_donnees = fake_iter
        return c

    def test_telechargement_taxon_et_nom_de_feuille(self, tmp_path):
        import openpyxl
        from sync_state import build_row_key_map
        from vigiechiro_api import load_observation_sidecar
        donnees = [{"_id": "d1", "titre": "f.wav", "observations": [
            {"temps_debut": 1.0, "temps_fin": 2.0,
             "tadarida_taxon": {"libelle_court": "Pippip"}},
            {"temps_debut": 1.0, "temps_fin": 2.0,
             "tadarida_taxon": {"libelle_court": "Nyclei"}},
        ]}]
        pid = "5f1e2d3c4b5a69788796a5b4"           # identifiant de 24 caractères
        dst = tmp_path / f"participation-{pid}-observations.xlsx"
        self._fake_client(donnees).download_observations_as_xlsx(pid, dst)
        entries = load_observation_sidecar(dst)["entries"]
        assert [e["tadarida_taxon"] for e in entries] == ["Pippip", "Nyclei"]
        wb = openpyxl.load_workbook(dst)
        title = wb.sheetnames[0]
        assert title.startswith("participation-") and len(title) <= 31
        ws = wb.active
        data = list(ws.iter_rows(values_only=True))
        lower = [str(h).lower() for h in data[0]]
        ci = {k: lower.index(k) for k in
              ("nom du fichier", "temps_debut", "temps_fin", "tadarida_taxon")}
        rk, n = build_row_key_map([list(r) for r in data[1:]], ci, entries)
        assert rk == {0: "d1#0", 1: "d1#1"} and n == 0

    def test_export_reel_issue3(self):
        """Export réel #3 : 1 235 lignes non appariables sur 15 839 avec
        l'ancienne clé, 4 avec le code Tadarida."""
        sample = _issue3_sample("multi_nuits-observations.csv")
        if not sample.is_file():
            pytest.skip("samples issue #3 absents")
        from chirosurf_nights import read_csv
        from sync_state import build_row_key_map
        headers, rows = read_csv(sample)
        lower = [h.lower() for h in headers]
        ci = {k: lower.index(k) for k in
              ("nom du fichier", "temps_debut", "temps_fin", "tadarida_taxon")}
        per_file: dict[str, int] = defaultdict(int)
        new, old = [], []
        for r in rows:
            fn = r[ci["nom du fichier"]]
            e = {"donnee_id": fn, "obs_index": per_file[fn], "nom_fichier": fn,
                 "temps_debut": r[ci["temps_debut"]],
                 "temps_fin": r[ci["temps_fin"]]}
            per_file[fn] += 1
            old.append(dict(e))
            e["tadarida_taxon"] = r[ci["tadarida_taxon"]]
            new.append(e)
        _rk, n_old = build_row_key_map(rows, ci, old)
        rk, n_new = build_row_key_map(rows, ci, new)
        assert len(rows) == 15839
        assert n_old == 1235
        assert n_new == 4
        assert len(set(rk.values())) == len(rk)     # aucun index serveur partagé


# ---------------------------------------------------------------------------
# 13 : initiales devinées une fois, mémorisées, sans réseau
# ---------------------------------------------------------------------------

class TestInitiales:
    def test_devinees_une_fois_sans_reseau(self, monkeypatch):
        import gui_app
        import gui_config
        import vigiechiro_api
        calls = []

        def fake_me(self):
            calls.append(1)
            return {"pseudo": "Kevin Guille"}
        monkeypatch.setattr(vigiechiro_api.VigieChiroClient, "me", fake_me)
        monkeypatch.setattr(gui_app, "load_token", lambda: "A" * 32)
        monkeypatch.setenv("USERNAME", "dupont")
        fake = SimpleNamespace(settings=gui_config.Settings())
        first = gui_app.ChiroToolApp._guess_initiales(fake)
        monkeypatch.setenv("USERNAME", "zorro")
        again = gui_app.ChiroToolApp._guess_initiales(fake)
        assert calls == []                              # aucun appel au portail
        assert first == again == "DU"
        assert gui_config.load_settings().validation_initiales == "DU"
        # Nouveau lancement : les préférences relues gardent les mêmes initiales.
        fresh = SimpleNamespace(settings=gui_config.load_settings())
        assert gui_app.ChiroToolApp._guess_initiales(fresh) == "DU"

    def test_copie_deja_validee_donne_les_initiales(self, tmp_path,
                                                    monkeypatch):
        """Première ouverture après la mise à jour : la nuit a déjà une
        copie ``_KG`` (initiales d'avant). Elles sont reprises, pas celles
        du nom Windows : la validation continue dans le même fichier."""
        import gui_app
        import gui_config
        monkeypatch.setenv("USERNAME", "dupont")
        nuit = tmp_path / "nuit"
        nuit.mkdir()
        (nuit / "participation-abc-observations.xlsx").write_bytes(b"")
        (nuit / "participation-abc-observations_KG.xlsx").write_bytes(b"")
        (nuit / "participation-abc-observations_KG_cleanup.xlsx").write_bytes(b"")
        fake = SimpleNamespace(settings=gui_config.Settings())
        assert gui_app.ChiroToolApp._guess_initiales(fake, nuit) == "KG"
        assert gui_config.load_settings().validation_initiales == "KG"

    def test_copies_aux_initiales_differentes_ignorees(self, tmp_path,
                                                       monkeypatch):
        from gui_validation import existing_copy_initiales
        nuit = tmp_path / "nuit"
        nuit.mkdir()
        (nuit / "participation-abc-observations_KG.xlsx").write_bytes(b"")
        (nuit / "participation-abc-observations_AB.xlsx").write_bytes(b"")
        assert existing_copy_initiales(nuit) == ""

    def test_initiales_deja_choisies_gardees(self, monkeypatch):
        import gui_app
        import gui_config
        monkeypatch.setenv("USERNAME", "zorro")
        s = gui_config.Settings()
        s.validation_initiales = "KG"
        assert gui_app.ChiroToolApp._guess_initiales(
            SimpleNamespace(settings=s)) == "KG"


# ---------------------------------------------------------------------------
# Vue de validation : objet factice
# ---------------------------------------------------------------------------

CI_VAL = {"nom du fichier": 0, "temps_debut": 1, "temps_fin": 2,
          "frequence_mediane": 3, "tadarida_taxon": 4,
          "tadarida_probabilite": 5, "observateur_taxon": 7,
          "observateur_probabilite": 8}


def _validation_fake(**attrs):
    from gui_validation import ValidationView
    base = dict(
        rows=[], col_idx=dict(CI_VAL), row_keys={}, sync_state={},
        filtered_indexes=[],
        mappable=False, _participation_id=None, _pushing=False,
        _sidecar_entries=[], _taxon_index={},
        header_info=_Recorder(), stats_lbl=_Recorder(), send_btn=_Recorder(),
        tree=SimpleNamespace(selection=lambda: (), exists=lambda iid: False),
        bell=lambda: None,
    )
    base.update(attrs)
    return _Fake(ValidationView, **base)


# ---------------------------------------------------------------------------
# 14 : état d'envoi recalculé au chargement
# ---------------------------------------------------------------------------

class TestSyncStateReload:
    def test_ligne_modifiee_dans_excel_apres_envoi(self, tmp_path):
        import openpyxl
        from vigiechiro_api import save_observation_sidecar
        xlsx = tmp_path / "participation-abc-observations_KG.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(OBS_HEADERS)
        ws.append(_obs_row("f.wav", "Pippip", 0.9, "Nyclei", "SUR"))
        ws.append(_obs_row("g.wav", "Pippip", 0.9, "Pippip", "SUR"))
        wb.save(xlsx)
        entries = [
            {"donnee_id": "d1", "obs_index": 0, "nom_fichier": "f.wav",
             "temps_debut": 1.0, "temps_fin": 2.0, "tadarida_taxon": "Pippip"},
            {"donnee_id": "d2", "obs_index": 0, "nom_fichier": "g.wav",
             "temps_debut": 1.0, "temps_fin": 2.0, "tadarida_taxon": "Pippip"},
        ]
        pushed = {"state": "synced", "pushed_taxon": "Pippip", "pushed_conf": "SUR"}
        save_observation_sidecar(xlsx, entries, {"d1#0": dict(pushed),
                                                 "d2#0": dict(pushed)})
        fake = _validation_fake(
            xlsx_path=xlsx, session_path=tmp_path, col_idx={},
            _compute_wav_presence=lambda: None,
            _on_filters_changed=lambda: None)
        fake._load_xlsx()
        assert fake.row_keys == {0: "d1#0", 1: "d2#0"}
        assert fake.sync_state["d1#0"]["state"] == "modified"
        assert fake.sync_state["d2#0"]["state"] == "synced"

    def test_refresh_sync_states_pur(self):
        from sync_state import refresh_sync_states
        values = {0: ("Nyclei", "SUR"), 1: ("", ""), 2: ("Pippip", "SUR"),
                  3: ("Pippip", "")}
        sync = {
            "a": {"state": "synced", "pushed_taxon": "Pippip", "pushed_conf": "SUR"},
            "b": {"state": "synced", "pushed_taxon": "Pippip", "pushed_conf": "SUR"},
            "c": {"state": "error", "error": "coupé"},
            "orphan": {"state": "synced", "pushed_taxon": "X", "pushed_conf": "SUR"},
        }
        out = refresh_sync_states(sync, {0: "a", 1: "b", 2: "c", 3: "d"},
                                  lambda i: values[i])
        assert out["a"]["state"] == "modified"
        assert out["b"]["state"] == "to_retract"
        assert out["c"]["state"] == "error"          # échec gardé visible
        assert "d" not in out                        # rien à envoyer
        assert out["orphan"] == sync["orphan"]        # ligne absente : inchangé


# ---------------------------------------------------------------------------
# 15 : saisie pendant un envoi, arrêt sur réseau ou jeton
# ---------------------------------------------------------------------------

class TestPushInterruption:
    def _rows(self):
        return [_obs_row(f"f{i}.wav", "Pippip", 0.9, "Pippip", "SUR")
                for i in range(3)]

    def _run_worker(self, monkeypatch, exc):
        import gui_validation
        pushes = []

        class FakeClient:
            def __init__(self, token, **kw):
                pass

            def resolve_taxon_id(self, code):
                return "a" * 24

            def push_observation(self, did, idx, tid, conf, *, no_bilan=True):
                pushes.append((did, idx, no_bilan))
                if len(pushes) == 2:
                    raise exc
                return {}
        monkeypatch.setattr(gui_validation, "VigieChiroClient", FakeClient)
        afters = []
        fake = _validation_fake(
            rows=self._rows(),
            row_keys={0: "d0#0", 1: "d1#0", 2: "d2#0"},
            after=lambda ms, fn, *args: afters.append((fn, args)))
        fake._push_worker("T" * 32, [0, 1, 2])
        return pushes, afters

    @pytest.mark.parametrize("kind", ["network", "token"])
    def test_arret_du_lot(self, monkeypatch, kind):
        from vigiechiro_api import NetworkError, TokenExpiredError
        exc = (NetworkError("connexion refusée") if kind == "network"
               else TokenExpiredError("HTTP 401"))
        pushes, afters = self._run_worker(monkeypatch, exc)
        assert [p[0] for p in pushes] == ["d0", "d1"]     # f2 jamais tentée
        assert all(p[2] for p in pushes)                  # bilan non relancé
        assert len(afters) == 1
        _fn, args = afters[0]
        results, fatal, bilan_err = args[0], args[1], args[2]
        stopped = args[5]
        assert fatal is None and bilan_err is None
        assert set(results) == {0} and results[0][0] == "synced"
        word = "réseau" if kind == "network" else "jeton"
        assert word in stopped.lower()

    def test_recapitulatif_interrompu(self, monkeypatch):
        import gui_validation
        shown = []
        monkeypatch.setattr(gui_validation.messagebox, "showwarning",
                            lambda title, msg, **k: shown.append(msg))
        monkeypatch.setattr(gui_validation.messagebox, "showinfo",
                            lambda title, msg, **k: shown.append(msg))
        fake = _validation_fake(
            rows=self._rows(), row_keys={0: "d0#0", 1: "d1#0", 2: "d2#0"},
            _save=lambda silent=False: None,
            _update_registry_rollup=lambda: None,
            _update_row_dot=lambda idx: None)
        results = {0: ("synced", "", "Pippip", "SUR")}
        fake._on_push_done(results, None, None, None, None,
                           "Envoi arrêté : réseau indisponible.")
        assert fake._pushing is False
        assert len(shown) == 1
        assert "réseau indisponible" in shown[0]
        assert "1 identification(s) envoyée(s)" in shown[0]
        assert fake.sync_state["d0#0"]["state"] == "synced"
        assert "d1#0" not in fake.sync_state          # pas d'erreur inventée

    @pytest.mark.parametrize("action", [
        "_quick_validate", "_apply_edit_and_next", "_clear_validation"])
    def test_saisie_refusee_pendant_envoi(self, action):
        moved = []
        rows = [_obs_row("f.wav", "Pippip", 0.9)]
        fake = _validation_fake(
            rows=rows, _pushing=True,
            tree=SimpleNamespace(selection=lambda: ("0",),
                                 exists=lambda iid: False),
            edit_taxon_var=_var("Nyclei"), edit_conf_var=_var("SUR"),
            _move_to_next_after_selection=lambda: moved.append(1),
            _refresh_stats=lambda: None)
        method = getattr(fake, action)
        if action == "_quick_validate":
            method("SUR")
        else:
            method()
        assert moved == []                              # la sélection ne bouge pas
        assert rows[0][7] == "" and rows[0][8] == ""    # rien d'écrit
        assert any("envoi" in t.lower() for t in fake.header_info.texts())

    def test_fermeture_refusee_pendant_envoi(self, monkeypatch):
        """G5 : fermer pendant l'envoi perdait l'état « envoyé »."""
        import gui_validation
        shown, destroyed = [], []
        monkeypatch.setattr(gui_validation.messagebox, "showinfo",
                            lambda title, msg, **k: shown.append(msg))
        fake = _validation_fake(_pushing=True, _dirty=False,
                                destroy=lambda: destroyed.append(1))
        fake._on_close()
        assert destroyed == []
        assert len(shown) == 1 and "attendez la fin" in shown[0]
        fake._pushing = False
        fake._on_close()
        assert destroyed == [1]


# ---------------------------------------------------------------------------
# 16 : casse canonique du code saisi
# ---------------------------------------------------------------------------

class TestCanonicalCode:
    def test_code_saisi_en_minuscules(self):
        from taxon_index import load_taxon_index
        applied = []
        fake = _validation_fake(
            rows=[_obs_row("f.wav", "Pippip", 0.9)],
            tree=SimpleNamespace(selection=lambda: ("0",),
                                 exists=lambda iid: False),
            edit_taxon_var=_var(" pippip "), edit_conf_var=_var("sur"),
            _taxon_index=load_taxon_index(),
            _apply_to_row=lambda idx, t, c: applied.append((idx, t, c)),
            _refresh_stats=lambda: None)
        fake._apply_edit()
        assert applied == [(0, "Pippip", "SUR")]

    def test_code_inconnu_garde_tel_quel(self):
        from taxon_index import load_taxon_index
        applied = []
        fake = _validation_fake(
            rows=[_obs_row("f.wav", "Pippip", 0.9)],
            tree=SimpleNamespace(selection=lambda: ("0",),
                                 exists=lambda iid: False),
            edit_taxon_var=_var("Zzzzzz"), edit_conf_var=_var("SUR"),
            _taxon_index=load_taxon_index(),
            _apply_to_row=lambda idx, t, c: applied.append((idx, t, c)),
            _refresh_stats=lambda: None)
        fake._apply_edit()
        assert applied == [(0, "Zzzzzz", "SUR")]


# ---------------------------------------------------------------------------
# 12 : une ligne que le sidecar n'apparie pas n'est ni comptée ni envoyée
# ---------------------------------------------------------------------------

class TestUnmatchedRowsAreNotSent:
    ROWS = [
        _obs_row("a.wav", "Pippip", 0.9, "Pippip", "SUR"),
        _obs_row("b.wav", "Pippip", 0.9, "Nyclei", "SUR"),   # ambiguë
    ]

    def test_avec_sidecar_la_ligne_sans_cle_est_ecartee(self):
        fake = _validation_fake(rows=[list(r) for r in self.ROWS],
                                mappable=True, row_keys={0: "d#0"})
        assert fake._rows_to_push() == [0]
        fake._update_send_button()
        assert fake.send_btn.calls[-1]["text"] == "⬆ Envoyer tout (1)"

    def test_sans_sidecar_l_appariement_se_fait_a_l_envoi(self):
        fake = _validation_fake(rows=[list(r) for r in self.ROWS],
                                mappable=False, _participation_id="p" * 24)
        assert fake._rows_to_push() == [0, 1]
        fake._update_send_button()
        assert fake.send_btn.calls[-1]["text"] == "⬆ Envoyer tout (2)"


# ---------------------------------------------------------------------------
# 17 : taxon sans confiance signalé
# ---------------------------------------------------------------------------

class TestMissingConfidence:
    ROWS = [
        _obs_row("a.wav", "Pippip", 0.9, "Pippip", "SUR"),
        _obs_row("b.wav", "Pippip", 0.9, "Pippip", ""),
        _obs_row("c.wav", "Nyclei", 0.9, "Nyclei", None),
        _obs_row("d.wav", "Nyclei", 0.9),
    ]

    def test_comptage(self):
        from gui_validation import count_without_confidence
        assert count_without_confidence(self.ROWS, CI_VAL) == 2
        assert count_without_confidence(self.ROWS, CI_VAL, [0, 1]) == 1

    def test_message_envoyer_tout(self, monkeypatch):
        import gui_validation
        asked = []
        monkeypatch.setattr(gui_validation, "load_token", lambda: "T" * 32)
        monkeypatch.setattr(gui_validation.messagebox, "askyesno",
                            lambda title, msg, **k: asked.append(msg) or False)
        fake = _validation_fake(rows=[list(r) for r in self.ROWS],
                                mappable=True, row_keys={0: "d#0"})
        fake._on_send_click()
        assert len(asked) == 1
        assert "2 ligne(s)" in asked[0] and "sans confiance" in asked[0]

    def test_message_rien_a_envoyer(self, monkeypatch):
        import gui_validation
        shown = []
        monkeypatch.setattr(gui_validation, "load_token", lambda: "T" * 32)
        monkeypatch.setattr(gui_validation.messagebox, "showinfo",
                            lambda title, msg, **k: shown.append(msg))
        rows = [list(r) for r in self.ROWS[1:]]
        fake = _validation_fake(rows=rows, mappable=True, row_keys={0: "d#0"})
        fake._on_send_click()
        assert len(shown) == 1 and "2 ligne(s)" in shown[0]

    def test_pied_de_page(self):
        fake = _validation_fake(rows=[list(r) for r in self.ROWS],
                                filtered_indexes=[0, 1, 2, 3],
                                _update_send_button=lambda: None)
        fake._refresh_stats()
        assert "2 sans confiance" in fake.stats_lbl.texts()[-1]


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

    @pytest.mark.parametrize("code, group", [
        ("Anoalp", "orthos"), ("Anosp", "orthos"), ("Gligli", "micromam"),
    ])
    def test_absents_des_listes_classes_par_libelle(self, code, group):
        """Ni le genre ni le nom français dans les listes du dépôt : groupe
        d'après le libellé du portail (sauterelles, loir)."""
        from taxons import classify_taxon
        assert classify_taxon(code) == group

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


# ---------------------------------------------------------------------------
# S4 : participation recalculée sur le portail (anciens identifiants en 404)
# ---------------------------------------------------------------------------

class TestPushRecomputedParticipation:
    """Une relance du traitement Tadarida supprime les données et les recrée
    avec de nouveaux identifiants : chaque PATCH sur un ancien identifiant
    rend 404. Le lot s'arrête et aucune ligne n'est marquée envoyée."""

    def _rows(self):
        return [_obs_row(f"f{i}.wav", "Pippip", 0.9, "Pippip", "SUR")
                for i in range(3)]

    def _client(self, monkeypatch, *, push_fail_at=None, unknown=()):
        import gui_validation
        from vigiechiro_api import NotFoundError
        pushes = []

        class FakeClient:
            def __init__(self, token, **kw):
                pass

            def resolve_taxon_id(self, code):
                if code in unknown:
                    raise NotFoundError(f"taxon inconnu : {code}")
                return "a" * 24

            def push_observation(self, did, idx, tid, conf, *, no_bilan=True):
                pushes.append((did, no_bilan))
                if len(pushes) == push_fail_at:
                    raise NotFoundError(f"`{did}` is not a valid donnees resource")
                return {}
        monkeypatch.setattr(gui_validation, "VigieChiroClient", FakeClient)
        return pushes

    def _run(self, rows):
        afters = []
        fake = _validation_fake(
            rows=rows, row_keys={0: "d0#0", 1: "d1#0", 2: "d2#0"},
            after=lambda ms, fn, *args: afters.append((fn, args)))
        fake._push_worker("T" * 32, [0, 1, 2])
        assert len(afters) == 1
        return afters[0][1]

    def test_404_sur_une_donnee_arrete_le_lot(self, monkeypatch):
        pushes = self._client(monkeypatch, push_fail_at=2)
        args = self._run(self._rows())
        results, fatal, bilan_err, stopped = args[0], args[1], args[2], args[5]
        assert [p[0] for p in pushes] == ["d0", "d1"]   # d2 jamais tentée
        assert all(p[1] for p in pushes)                # bilan non relancé
        assert fatal is None and bilan_err is None
        assert not any(r[0] == "synced" for r in results.values())
        assert "recalculées" in stopped and "efface" in stopped
        assert "retéléchargez" not in stopped.lower()

    def test_message_nomme_la_copie_validee(self, monkeypatch, tmp_path):
        """Les identifications restent dans la copie ``_KG`` : le message
        la nomme, au lieu de conseiller un retéléchargement impossible."""
        self._client(monkeypatch, push_fail_at=1)
        afters = []
        fake = _validation_fake(
            rows=self._rows(), row_keys={0: "d0#0", 1: "d1#0", 2: "d2#0"},
            xlsx_path=tmp_path / f"participation-{'a' * 24}-observations.xlsx",
            initiales="KG",
            after=lambda ms, fn, *args: afters.append((fn, args)))
        fake._push_worker("T" * 32, [0, 1, 2])
        stopped = afters[0][1][5]
        assert f"participation-{'a' * 24}-observations_KG.xlsx" in stopped

    def test_taxon_inconnu_reste_une_erreur_de_ligne(self, monkeypatch):
        rows = self._rows()
        rows[0][7] = "Zzzzzz"
        pushes = self._client(monkeypatch, unknown=("Zzzzzz",))
        args = self._run(rows)
        results, stopped = args[0], args[5]
        assert stopped is None
        assert results[0][0] == "error"
        assert results[1][0] == "synced" and results[2][0] == "synced"
        assert [p for p in pushes if p[1]] == [("d1", True), ("d2", True)]
        assert pushes[-1] == ("d2", False)               # bilan relancé une fois

    def test_entries_sans_obs_id(self, tmp_path):
        """Les observations du portail n'ont pas d'identifiant propre."""
        from vigiechiro_api import entries_from_donnees
        e = entries_from_donnees([{"_id": "d1", "titre": "f.wav", "observations": [
            {"temps_debut": 1.0, "temps_fin": 2.0, "tadarida_taxon": "Pippip"}]}])
        assert "obs_id" not in e[0]
