"""Nettoyer, deuxième audit (2026-12-18).

- Nettoyer en lot : simulation de chaque nuit, puis aperçu chiffré et
  confirmation (défaut Non) avant toute suppression.
- Tableur d'une participation écartée : jamais lu par le nettoyage.
- Vérification : le ``_cleanup.xlsx`` du tableur réellement utilisé.
- #34 : un WAV que le portail n'a jamais reçu n'est pas « silencieux ».

Petites nuits dans un dossier temporaire : WAV factices (le nettoyage ne
lit que les noms), tableur au format Vigie-Chiro. Aucune fenêtre (objets
factices), aucun réseau, aucun Suivi réel.
"""

from __future__ import annotations

import json
import os
import time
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


def te_name(i: int) -> str:
    return f"{PREFIX}22{i:02d}00_000.wav"


def touch_wavs(folder: Path, names) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_bytes(b"RIFFxxxxWAVE")


def write_obs(session: Path, rows, name="participation-abc-observations.xlsx",
              age: float = 0.0):
    """``rows`` : tuples (fichier, taxon, proba). ``age`` : secondes à
    retirer à la date de modification (tableur plus ancien)."""
    import openpyxl
    session.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEADERS)
    for fn, taxon, proba in rows:
        ws.append([fn, 1.0, 2.0, 45.0, taxon, proba, "", "", "", "", ""])
    path = session / name
    wb.save(path)
    if age:
        t = time.time() - age
        os.utime(path, (t, t))
    return path


def write_manifest(session: Path, **meta) -> None:
    from manifest import Manifest
    session.mkdir(parents=True, exist_ok=True)
    m = Manifest.load_or_create(session)
    if meta:
        m.set_meta(**meta)
    m.save(session)


def write_sidecar(xlsx: Path, titres=None) -> Path:
    """Sidecar de synchro. ``titres`` None : sidecar d'avant le relevé."""
    data = {"schema": 1, "entries": [], "sync": {}}
    if titres is not None:
        data["titres"] = list(titres)
    side = xlsx.with_suffix(".sync.json")
    side.write_text(json.dumps(data), encoding="utf-8")
    return side


def clean(session: Path, **kw):
    from cleanup import cleanup_session
    kw.setdefault("thresholds", THR)
    kw.setdefault("disabled", set())
    kw.setdefault("silent_policy", "delete")
    kw.setdefault("dry_run", False)
    return cleanup_session(session, **kw)


def run_phase(session: Path, **kw):
    from pipeline import run_phase_cleanup
    args = dict(thresholds=THR, disabled=set(), silent_policy="delete",
                unknown_action="keep", dry_run=False, force=False)
    args.update(kw)
    return run_phase_cleanup(session, **args)


@pytest.fixture
def no_suivi(tmp_path, monkeypatch):
    import suivi
    missing = tmp_path / "_pas_de_suivi" / "Suivi analyse Chiros 2025.xlsx"
    monkeypatch.setattr(suivi, "_default_path", lambda year=None: missing)
    return missing


# =========================================================================
# Tableur d'une participation écartée
# =========================================================================

class TestTableurOfTheNightParticipation:

    def _night(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(0), te_name(1)])
        return night

    def test_manifest_participation_wins_over_a_newer_tableur(self, tmp_path):
        """Le tableur le plus récent est celui d'une participation écartée
        (ancien carré) : il dirait de supprimer le WAV porteur du contact."""
        night = self._night(tmp_path)
        write_manifest(night, vigiechiro_participation_id="new")
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)],
                  name="participation-new-observations.xlsx", age=3600)
        write_obs(night, [(te_name(0), "noise", 0.9), (te_name(1), "Pippip", 0.9)],
                  name="participation-old-observations.xlsx")

        out = clean(night, allow_mass_delete=True)

        assert not out["errors"], out["errors"]
        assert Path(out["observations_input"]).name == \
            "participation-new-observations.xlsx"
        assert (night / "Data_k" / te_name(0)).is_file()
        assert not (night / "Data_k" / te_name(1)).exists()

    def test_validation_copy_of_a_discarded_participation_is_ignored(
            self, tmp_path):
        night = self._night(tmp_path)
        write_manifest(night, vigiechiro_participation_id="new")
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9)],
                  name="participation-new-observations.xlsx", age=3600)
        write_obs(night, [(te_name(0), "noise", 0.9), (te_name(1), "Pippip", 0.9)],
                  name="participation-old-observations_KG.xlsx")

        out = clean(night, dry_run=True)

        assert Path(out["observations_input"]).name == \
            "participation-new-observations.xlsx"

    def test_validation_copy_of_the_night_participation_is_used(self, tmp_path):
        """Comportement inchangé : la copie ``_XX`` la plus récente gagne."""
        night = self._night(tmp_path)
        write_manifest(night, vigiechiro_participation_id="new")
        write_obs(night, [(te_name(0), "Pippip", 0.9)],
                  name="participation-new-observations.xlsx", age=3600)
        write_obs(night, [(te_name(0), "Pippip", 0.9)],
                  name="participation-new-observations_KG.xlsx")

        out = clean(night, dry_run=True)

        assert Path(out["observations_input"]).name == \
            "participation-new-observations_KG.xlsx"

    def test_without_id_the_newest_tableur_is_still_used(self, tmp_path):
        night = self._night(tmp_path)
        write_obs(night, [(te_name(0), "Pippip", 0.9)],
                  name="participation-aaa-observations.xlsx", age=3600)
        write_obs(night, [(te_name(0), "Pippip", 0.9)],
                  name="participation-bbb-observations.xlsx")

        out = clean(night, dry_run=True)

        assert Path(out["observations_input"]).name == \
            "participation-bbb-observations.xlsx"

    def test_discarded_participation_is_skipped_without_current_id(
            self, tmp_path):
        """Alignement sur un autre carré : l'identifiant est écarté, la
        nuit n'en a plus. Son tableur ne sert plus au nettoyage."""
        night = self._night(tmp_path)
        write_manifest(night, participations_ecartees=["old"])
        write_obs(night, [(te_name(0), "Pippip", 0.9)],
                  name="participation-aaa-observations.xlsx", age=3600)
        write_obs(night, [(te_name(0), "noise", 0.9)],
                  name="participation-old-observations.xlsx")

        out = clean(night, dry_run=True)

        assert Path(out["observations_input"]).name == \
            "participation-aaa-observations.xlsx"

    def test_only_a_discarded_tableur_is_a_refusal(self, tmp_path):
        night = self._night(tmp_path)
        write_manifest(night, vigiechiro_participation_id="new")
        write_obs(night, [(te_name(0), "noise", 0.9), (te_name(1), "noise", 0.9)],
                  name="participation-old-observations.xlsx")

        out = clean(night, allow_mass_delete=True)

        assert out["errors"]
        msg = " ".join(out["errors"])
        assert "participation-old-observations.xlsx" in msg and "new" in msg
        assert out.get("refusal") == "other_participation"
        assert (night / "Data_k" / te_name(0)).is_file()
        assert (night / "Data_k" / te_name(1)).is_file()
        assert not list(night.glob("*_cleanup.xlsx"))


# =========================================================================
# verify_cleanup : le _cleanup.xlsx du tableur réellement utilisé
# =========================================================================

class TestVerifyReadsTheUsedTableur:

    def _night(self, tmp_path):
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(i) for i in range(3)])
        write_obs(night, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9),
                          (te_name(2), "Pippip", 0.9)],
                  name="participation-aaa-observations.xlsx")
        # Reste d'un ancien nettoyage, sur un autre tableur : te1 y est gardé.
        stale = night / "participation-zzz-observations_cleanup.xlsx"
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(HEADERS + ["cleanup_group", "cleanup_decision",
                             "cleanup_reason"])
        ws.append([te_name(1), 1.0, 2.0, 45.0, "Pippip", 0.9, "", "", "", "",
                   "", "chiros", "kept", "ancien"])
        wb.save(stale)
        return night

    def test_run_phase_verifies_the_cleanup_of_the_used_tableur(
            self, tmp_path, no_suivi):
        from manifest import Manifest
        night = self._night(tmp_path)

        res = run_phase(night)

        assert not res["errors"], res["errors"]
        assert not (night / "Data_k" / te_name(1)).exists()
        a = Manifest.load(night).last_action("cleanup")
        assert a.status == "ok", a.notes
        assert not any("Vérification" in w for w in res.get("warnings", []))

    def test_verify_cleanup_accepts_the_used_tableur(self, tmp_path):
        from verify import verify_cleanup
        night = self._night(tmp_path)
        out = clean(night)
        assert not out["errors"], out["errors"]

        r = verify_cleanup(night, observations=Path(out["observations_input"]))

        assert r.ok, r.checks
        assert any("participation-aaa-observations_cleanup.xlsx" in c
                   for c in r.checks)


# =========================================================================
# #34 : un WAV jamais envoyé n'est pas « silencieux »
# =========================================================================

class TestPortalTitles:

    def _client(self, donnees):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)

        def fake_iter(pid, on_progress=None, **kw):
            yield from donnees
        c.iter_donnees = fake_iter
        return c

    def test_download_records_every_title_silent_included(self, tmp_path):
        from vigiechiro_api import load_portal_titles
        donnees = [
            {"_id": "d1", "titre": "Car-001_000", "observations": [
                {"temps_debut": 1.0, "tadarida_taxon": "Pippip"}]},
            {"_id": "d2", "titre": "Car-002_000", "observations": []},
        ]
        dst = tmp_path / "participation-abc-observations.xlsx"
        self._client(donnees).download_observations_as_xlsx("abc", dst)

        side = json.loads(dst.with_suffix(".sync.json").read_text("utf-8"))
        assert side["titres"] == ["Car-001_000", "Car-002_000"]
        assert load_portal_titles(dst) == ["Car-001_000", "Car-002_000"]

    def test_validation_copy_keeps_the_titles(self, tmp_path):
        from vigiechiro_api import load_portal_titles, save_observation_sidecar
        dst = tmp_path / "participation-abc-observations.xlsx"
        self._client([{"_id": "d2", "titre": "Car-002_000",
                       "observations": []}]).download_observations_as_xlsx(
            "abc", dst)
        copy = tmp_path / "participation-abc-observations_KG.xlsx"

        assert load_portal_titles(copy) == ["Car-002_000"]
        save_observation_sidecar(copy, [], {"x": 1})
        assert "titres" in json.loads(
            copy.with_suffix(".sync.json").read_text("utf-8"))
        # Initiales vides : le sidecar téléchargé est réécrit, sans perte.
        save_observation_sidecar(dst, [], {})
        assert load_portal_titles(dst) == ["Car-002_000"]

    def test_old_sidecar_has_no_titles(self, tmp_path):
        from vigiechiro_api import load_portal_titles
        xlsx = tmp_path / "participation-abc-observations.xlsx"
        write_sidecar(xlsx, titres=None)
        assert load_portal_titles(xlsx) is None
        assert load_portal_titles(tmp_path / "sans-sidecar.xlsx") is None


class TestWavNeverSentIsKept:

    def _night(self, tmp_path, titres):
        """te0 contact gardé, te1 bruit, te2 silencieux sur le portail,
        te3 jamais envoyé (aucune donnée sur le portail)."""
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(i) for i in range(4)])
        xlsx = write_obs(night, [(te_name(0), "Pippip", 0.9),
                                 (te_name(1), "noise", 0.9)])
        write_sidecar(xlsx, titres)
        return night

    def test_wav_absent_from_portal_is_kept_and_counted(self, tmp_path):
        titres = [Path(te_name(i)).stem for i in range(3)]
        night = self._night(tmp_path, titres)

        out = clean(night, allow_mass_delete=True)

        assert not out["errors"], out["errors"]
        data_k = night / "Data_k"
        assert (data_k / te_name(0)).is_file()
        assert not (data_k / te_name(1)).exists()
        assert not (data_k / te_name(2)).exists()        # silencieux
        assert (data_k / te_name(3)).is_file()           # jamais envoyé
        files = out["stats"]["files"]
        assert files["absent_from_portal_kept"] == 1
        assert files["silent_on_disk"] == 1
        assert files["planned_deleted"] == 2
        assert files["planned_kept"] == 2

    def test_titles_compared_without_extension_nor_case(self, tmp_path):
        titres = [te_name(i).upper() for i in range(3)]     # avec .WAV
        night = self._night(tmp_path, titres)

        out = clean(night, dry_run=True)

        assert out["stats"]["files"]["absent_from_portal_kept"] == 1
        assert out["stats"]["files"]["silent_on_disk"] == 1

    def test_keep_policy_still_keeps_everything_absent(self, tmp_path):
        night = self._night(tmp_path, [Path(te_name(i)).stem for i in range(3)])

        out = clean(night, silent_policy="keep")

        assert out["n_deleted"] == 1
        assert out["stats"]["files"]["absent_from_portal_kept"] == 1

    def test_old_sidecar_keeps_current_behaviour(self, tmp_path):
        night = self._night(tmp_path, titres=None)

        out = clean(night, allow_mass_delete=True)

        assert not (night / "Data_k" / te_name(3)).exists()
        assert out["stats"]["files"]["absent_from_portal_kept"] == 0
        assert out["stats"]["files"]["silent_on_disk"] == 2

    def test_validation_copy_reads_the_download_titles(self, tmp_path):
        """La copie ``_KG`` a son propre sidecar (sans titres, écrit avant
        cette version) : les titres du téléchargement servent."""
        night = self._night(tmp_path, [Path(te_name(i)).stem for i in range(3)])
        copy = write_obs(night, [(te_name(0), "Pippip", 0.9),
                                 (te_name(1), "noise", 0.9)],
                         name="participation-abc-observations_KG.xlsx")
        write_sidecar(copy, titres=None)
        os.utime(copy, (time.time() + 60, time.time() + 60))

        out = clean(night, dry_run=True)

        assert Path(out["observations_input"]).name == copy.name
        assert out["stats"]["files"]["absent_from_portal_kept"] == 1

    def test_counted_in_the_comment_of_the_journal(self, tmp_path, no_suivi):
        night = self._night(tmp_path, [Path(te_name(i)).stem for i in range(3)])

        res = run_phase(night, allow_mass_delete=True)

        assert not res["errors"], res["errors"]
        log = night.parent / "_campaign_log.jsonl"
        ev = [json.loads(line) for line in
              log.read_text(encoding="utf-8").splitlines() if line.strip()]
        ev = [e for e in ev if e["phase"] == "cleanup"]
        assert ev and ev[-1]["stats"]["absent_from_portal_kept"] == 1
        assert "1 absents du portail gardés" in ev[-1]["notes"]


# =========================================================================
# Nettoyer en lot : simulation, aperçu chiffré, confirmation (défaut Non)
# =========================================================================

class _Dialog:
    """Fenêtre de suivi factice : garde le worker, ne lance rien."""
    created: list = []

    def __init__(self, master, **kw):
        self.kw = kw
        self.destroyed = False
        _Dialog.created.append(self)

    def destroy(self):
        self.destroyed = True


def _settings():
    return SimpleNamespace(
        threshold_chiros=0.5, threshold_orthos=0.5,
        threshold_micromam=0.5, threshold_oiseaux=0.5,
        silent_policy="delete", unknown_action="keep")


def _fake_app(sessions):
    import gui_app
    App = gui_app.ChiroToolApp
    fake = SimpleNamespace(settings=_settings(), _run_dialogs={},
                           serial_calls=[])
    fake._reveal_run_dialog = lambda key: False
    fake._other_batch_running = lambda: False
    fake._selected_batch_states = lambda: list(sessions)
    fake._treatment_running_on = lambda path: False
    fake._after_phase_done = lambda r: None
    fake._after_phase_failed = lambda err: None
    fake._run_phase_for = (lambda s, phase, log, progress, **kw:
                           App._run_phase_for(fake, s, phase, log, progress,
                                              **kw))
    fake._preview_batch_cleanup = (
        lambda ss: App._preview_batch_cleanup(fake, ss))
    fake._confirm_batch_cleanup = (
        lambda plan, dlg=None, **kw: App._confirm_batch_cleanup(fake, plan,
                                                                dlg, **kw))
    fake._run_batch_serial = (
        lambda phase, ss, **kw: fake.serial_calls.append((phase, ss, kw)))
    return fake


@pytest.fixture
def batch(tmp_path, monkeypatch, no_suivi):
    """Trois nuits : A (2 WAV sur 4 à supprimer), B (tableur sans contact,
    refusée), C (déjà nettoyée)."""
    import gui_runner
    _Dialog.created = []
    monkeypatch.setattr(gui_runner, "RunDialog", _Dialog)
    camp = tmp_path / "Contrat"

    a = camp / "20250903_site212097_Z3_Pass2_enr07"
    touch_wavs(a / "Data_k", [te_name(i) for i in range(4)])
    write_obs(a, [(te_name(0), "Pippip", 0.9), (te_name(1), "noise", 0.9),
                  (te_name(2), "Pippip", 0.9), (te_name(3), "noise", 0.9)])

    b = camp / "20250904_site212097_Z3_Pass2_enr07"
    touch_wavs(b / "Data_k", [te_name(i) for i in range(3)])
    write_obs(b, [])

    c = camp / "20250905_site212097_Z3_Pass2_enr07"
    touch_wavs(c / "Data_k", [te_name(0)])
    write_obs(c, [(te_name(0), "Pippip", 0.9)])
    run_phase(c)

    sessions = [SimpleNamespace(name=p.name, path=p) for p in (a, b, c)]
    return sessions


def _wavs(session) -> list[str]:
    return sorted(p.name for p in (session.path / "Data_k").iterdir())


class TestBatchCleanupPreview:

    def test_batch_starts_with_a_simulation_not_a_deletion(self, batch,
                                                           monkeypatch):
        import gui_app
        asked = []
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda *a, **k: asked.append(a) or True)
        fake = _fake_app(batch)

        gui_app.ChiroToolApp._run_batch(fake, "cleanup")

        assert fake.serial_calls == []
        assert asked == []
        assert len(_Dialog.created) == 1
        assert fake._run_dialogs["batch:cleanup"] is _Dialog.created[0]
        for s in batch:
            assert fake._run_dialogs[str(s.path)] is _Dialog.created[0]
        assert len(_wavs(batch[0])) == 4

    def test_simulation_deletes_nothing_and_plans_each_night(self, batch):
        import gui_app
        fake = _fake_app(batch)
        gui_app.ChiroToolApp._preview_batch_cleanup(fake, batch)
        lines: list[str] = []

        result = _Dialog.created[0].kw["worker"](lines.append)

        plan = {row["name"]: row for row in result["plan"]}
        a, b, c = (plan[s.name] for s in batch)
        assert a["status"] == "ready"
        assert (a["n_deleted"], a["n_total"]) == (2, 4)
        assert b["status"] == "refused" and "contact" in b["reason"]
        assert c["status"] == "skipped" and "nettoyée" in c["reason"]
        assert len(_wavs(batch[0])) == 4 and len(_wavs(batch[1])) == 3
        assert not list(batch[0].path.glob("*_cleanup.xlsx"))
        assert any(batch[0].name in line and "2 WAV à supprimer sur 4" in line
                   for line in lines)

    def _plan(self, batch):
        import gui_app
        fake = _fake_app(batch)
        gui_app.ChiroToolApp._preview_batch_cleanup(fake, batch)
        dlg = _Dialog.created[0]
        return fake, dlg, dlg.kw["worker"](lambda line: None)

    def test_confirmation_is_detailed_and_defaults_to_no(self, batch,
                                                         monkeypatch):
        import gui_app
        asked = []

        def _ask(title, msg, **k):
            asked.append((msg, k))
            return False
        monkeypatch.setattr(gui_app.messagebox, "askyesno", _ask)
        fake, dlg, result = self._plan(batch)

        dlg.kw["on_done"](result)

        assert len(asked) == 1
        msg, kw = asked[0]
        assert kw.get("default") == gui_app.messagebox.NO
        assert f"{batch[0].name} : 2 WAV à supprimer sur 4" in msg
        assert "Total : 2 WAV à supprimer sur 4" in msg
        assert batch[1].name in msg and "contact" in msg
        assert batch[2].name in msg
        assert fake.serial_calls == []
        assert len(_wavs(batch[0])) == 4

    def test_only_confirmed_nights_are_cleaned(self, batch, monkeypatch):
        import gui_app
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda *a, **k: True)
        fake, dlg, result = self._plan(batch)

        dlg.kw["on_done"](result)

        assert len(fake.serial_calls) == 1
        phase, sessions, kw = fake.serial_calls[0]
        assert phase == "cleanup"
        assert [s.name for s in sessions] == [batch[0].name]
        assert any("Total" in line for line in kw.get("preamble") or [])
        assert dlg.destroyed

        # Lot réel sur les seules nuits confirmées.
        _Dialog.created = []
        gui_app.ChiroToolApp._run_batch_serial(fake, phase, sessions, **kw)
        lines: list[str] = []
        _Dialog.created[0].kw["worker"](lines.append)
        assert _wavs(batch[0]) == [te_name(0), te_name(2)]
        assert len(_wavs(batch[1])) == 3
        assert any("Total" in line for line in lines)

    def test_mass_delete_night_is_refused_in_the_preview(
            self, tmp_path, monkeypatch, no_suivi):
        """Plus de 80 % : le lot ne la lance pas (la garde la bloquerait
        après avoir écrit le tableur annoté). Nettoyage seul conseillé."""
        import gui_app
        import gui_runner
        _Dialog.created = []
        monkeypatch.setattr(gui_runner, "RunDialog", _Dialog)
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(i) for i in range(6)])
        write_obs(night, [(te_name(0), "Pippip", 0.9)]
                  + [(te_name(i), "noise", 0.9) for i in range(1, 6)])
        s = SimpleNamespace(name=night.name, path=night)
        fake = _fake_app([s])
        gui_app.ChiroToolApp._preview_batch_cleanup(fake, [s])

        result = _Dialog.created[0].kw["worker"](lambda line: None)

        row = result["plan"][0]
        assert row["status"] == "refused" and "80 %" in row["reason"]
        shown = []
        monkeypatch.setattr(gui_app.messagebox, "showinfo",
                            lambda t, m, **k: shown.append(m))
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda *a, **k: pytest.fail("rien à confirmer"))
        _Dialog.created[0].kw["on_done"](result)
        assert fake.serial_calls == [] and shown
        assert not list(night.glob("*_cleanup.xlsx"))

    def test_preferences_saved_during_simulation_cancel_the_preview(
            self, batch, monkeypatch):
        import gui_app
        shown = []
        monkeypatch.setattr(gui_app.messagebox, "showinfo",
                            lambda t, m, **k: shown.append(m))
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda *a, **k: pytest.fail("aperçu périmé"))
        fake, dlg, result = self._plan(batch)
        fake.settings = _settings()          # préférences enregistrées

        dlg.kw["on_done"](result)

        assert shown and "préférences" in shown[0]
        assert fake.serial_calls == []
        assert len(_wavs(batch[0])) == 4

    def test_absent_from_portal_is_shown_in_the_preview(self, tmp_path,
                                                        monkeypatch):
        from cleanup import batch_plan_lines, batch_plan_row
        night = tmp_path / "Contrat" / NIGHT
        touch_wavs(night / "Data_k", [te_name(i) for i in range(4)])
        xlsx = write_obs(night, [(te_name(0), "Pippip", 0.9),
                                 (te_name(1), "noise", 0.9)])
        write_sidecar(xlsx, [Path(te_name(i)).stem for i in range(3)])

        row = batch_plan_row(night.name, clean(night, dry_run=True))
        text = "\n".join(batch_plan_lines([row]))

        assert row["n_absent_portal"] == 1
        assert "absents du portail, gardés : 1" in text

    def test_other_phases_keep_their_confirmation(self, batch, monkeypatch):
        import gui_app
        asked = []
        monkeypatch.setattr(gui_app.messagebox, "askyesno",
                            lambda *a, **k: asked.append(a) or True)
        fake = _fake_app(batch)

        gui_app.ChiroToolApp._run_batch(fake, "prep")

        assert len(asked) == 1
        assert fake.serial_calls and fake.serial_calls[0][0] == "prep"
        assert _Dialog.created == []


# ---------------------------------------------------------------------------
# WAV absents du portail : visibles dans la confirmation d'une nuit seule
# ---------------------------------------------------------------------------

def test_single_night_confirmation_shows_wav_absent_from_portal(monkeypatch):
    import gui_app
    asked = []

    def fake_ask(title, message, **kw):
        asked.append(message)
        return False                      # Non : rien ne part
    monkeypatch.setattr(gui_app.messagebox, "askyesno", fake_ask)
    fake = SimpleNamespace(settings=_settings(),
                           _refuse_if_this_night_is_running=lambda s: False)
    night = SimpleNamespace(name="nuit", path=Path("nuit"))
    stats = {"wav_dir": "Data_k", "files": {
        "total_wav_on_disk": 10, "planned_deleted": 4, "on_disk_in_xlsx": 7,
        "bytes_to_delete": 0, "absent_from_portal_kept": 3}}
    gui_app.ChiroToolApp._confirm_and_run_cleanup(fake, night, None, stats)
    assert asked and "dont 3 absents du portail" in asked[0]
    asked.clear()
    stats["files"]["absent_from_portal_kept"] = 0
    gui_app.ChiroToolApp._confirm_and_run_cleanup(fake, night, None, stats)
    assert asked and "absents du portail" not in asked[0]
