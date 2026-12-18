"""Audit du 2026-12-18, lot D : registre et Sync (constats 19 à 27).

Registres dans des dossiers temporaires, client du portail simulé :
aucun appel réseau, aucune fenêtre ouverte.
"""

from __future__ import annotations

import json
import os
import sqlite3
import types
from pathlib import Path

import pytest

from registry import Registry


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------

PF = "PROTO_POINT_FIXE"


def _part(pid, numero="130286", point="Z5", date="2026-06-24", etat="FINI",
          protocole=PF):
    """Participation telle que la renvoie /moi/participations : le site
    est incorporé, avec l'identifiant de son protocole."""
    return {
        "_id": pid,
        "site": {"_id": "S1", "titre": f"Vigiechiro - Point Fixe-{numero}",
                 "protocole": protocole},
        "point": point,
        "date_debut": f"{date}T21:00:00Z",
        "traitement": {"etat": etat} if etat is not None else {},
    }


def _fake_client(monkeypatch, participations):
    """Client simulé : la Sync lit la liste par ``fetch_all_pages`` et
    l'identifiant du protocole Point Fixe par ``point_fixe_protocole_id``."""
    class _Client:
        def __init__(self, token, source="foreground"):
            pass

        def fetch_all_pages(self, path, **kw):
            assert path == "/moi/participations"
            return list(participations)

        def point_fixe_protocole_id(self):
            return PF

    monkeypatch.setattr("vigiechiro_api.VigieChiroClient", _Client)


def _sync(r, monkeypatch, participations, apply=True):
    _fake_client(monkeypatch, participations)
    return r.sync_from_api("T" * 32, apply_changes=apply)


NIGHT = {"n_site_tadarida": "130286", "n_point_fixe": "Z5",
         "n_passage": 2, "date_debut": "2026-06-24"}


# ---------------------------------------------------------------------------
# Sync : appariement (mutants survivants de l'audit)
# ---------------------------------------------------------------------------

class TestSyncAppariement:
    def test_appariement_par_identifiant(self, tmp_path, monkeypatch):
        """Le lien direct gagne, même si carré, point et jour diffèrent."""
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", "n_site_tadarida": "210001",
                              "n_point_fixe": "A1", "n_passage": 1,
                              "date_debut": "2026-05-01",
                              "vigiechiro_participation_id": "P1"})
            res = _sync(r, monkeypatch, [_part("P1", etat="EN_COURS")])
            assert res["ghosts"] == []
            assert [u["id"] for u in res["updates"]] == ["nuit"]
            row = r.get_session("nuit")
            assert row["api_etat"] == "EN_COURS"
            assert row["uploaded"] == 1
        finally:
            r.close()

    def test_appariement_flou(self, tmp_path, monkeypatch):
        """Sans identifiant : carré, point et jour relient la nuit."""
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT})
            res = _sync(r, monkeypatch, [_part("P1", etat="FINI")])
            assert res["ghosts"] == []
            assert [u["id"] for u in res["updates"]] == ["nuit"]
            row = r.get_session("nuit")
            assert row["vigiechiro_participation_id"] == "P1"
            assert row["analyzed"] == 1
        finally:
            r.close()

    def test_analyse_ne_redescend_pas(self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT, "analyzed": 1,
                              "uploaded": 1, "api_etat": "FINI",
                              "vigiechiro_participation_id": "P1"})
            _sync(r, monkeypatch, [_part("P1", etat="EN_COURS")])
            row = r.get_session("nuit")
            assert row["analyzed"] == 1
            assert row["uploaded"] == 1
        finally:
            r.close()

    def test_nuit_locale_passe_en_synced(self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT})
            assert r.get_session("nuit")["source"] == "local"
            _sync(r, monkeypatch, [_part("P1", etat="FINI")])
            assert r.get_session("nuit")["source"] == "synced"
        finally:
            r.close()

    def test_fantome_cree(self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            res = _sync(r, monkeypatch, [_part("P9", etat="EN_COURS")])
            assert [g["participation_id"] for g in res["ghosts"]] == ["P9"]
            row = r.get_session("ghost_P9")
            assert row["source"] == "server"
            assert row["vigiechiro_participation_id"] == "P9"
            assert row["api_etat"] == "EN_COURS"
            assert row["n_site_tadarida"] == "130286"
            assert row["uploaded"] == 1
            assert row["analyzed"] == 0
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 40 (S2) : /moi/participations rend tous les protocoles
# ---------------------------------------------------------------------------

class TestAutresProtocoles:
    def test_autres_protocoles_ignores_et_comptes(self, tmp_path,
                                                  monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT})
            res = _sync(r, monkeypatch, [
                # Carré au même n°, point et jour : pas un appariement flou.
                _part("C1", protocole="PROTO_CARRE"),
                # Identifiant incorporé en objet : lu aussi.
                _part("R1", point="Z7", protocole={"_id": "PROTO_ROUTIER"}),
                _part("P1", point="Z6")])
            assert res["updates"] == []
            assert [g["participation_id"] for g in res["ghosts"]] == ["P1"]
            assert res["other_protocols"] == 2
            assert res["total_fetched"] == 3
            row = r.get_session("nuit")
            assert not row["vigiechiro_participation_id"]
            assert row["source"] == "local"
            assert r.get_session("ghost_C1") is None
            assert r.get_session("ghost_R1") is None
        finally:
            r.close()

    def test_protocole_inconnu_garde(self, tmp_path, monkeypatch):
        """Site supprimé (réduit à son identifiant) ou sans protocole :
        on ne sait pas, on garde."""
        r = Registry(tmp_path / "ws")
        try:
            deleted = _part("D1")
            deleted["site"] = "5f0000000000000000000001"
            unknown = _part("U1", point="Z6")
            del unknown["site"]["protocole"]
            res = _sync(r, monkeypatch, [deleted, unknown])
            assert res["other_protocols"] == 0
            assert sorted(g["participation_id"] for g in res["ghosts"]) == [
                "D1", "U1"]
        finally:
            r.close()

    def test_apercu_annonce_les_participations_ignorees(self):
        from gui_registry import SyncPreviewDialog
        dlg = _fake_dialog()
        SyncPreviewDialog._show_preview(dlg, {
            "total_fetched": 5, "updates": [], "ghosts": [],
            "unchanged": ["a", "b", "c"], "errors": [],
            "other_protocols": 2})
        assert any("2 participation(s)" in line and "Point Fixe" in line
                   for line in dlg.lines)


# ---------------------------------------------------------------------------
# 19 : un changement d'état seul est écrit
# ---------------------------------------------------------------------------

class TestEtatPortail:
    def test_etat_seul_est_ecrit(self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT, "uploaded": 1,
                              "vigiechiro_participation_id": "P1",
                              "vigiechiro_site_id": "S1",
                              "api_etat": "EN_COURS", "source": "synced"})
            res = _sync(r, monkeypatch, [_part("P1", etat="ERREUR")])
            assert [u["id"] for u in res["updates"]] == ["nuit"]
            assert res["unchanged"] == []
            assert r.get_session("nuit")["api_etat"] == "ERREUR"
        finally:
            r.close()

    def test_etat_identique_reste_inchange(self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT, "uploaded": 1,
                              "vigiechiro_participation_id": "P1",
                              "vigiechiro_site_id": "S1",
                              "api_etat": "EN_COURS", "source": "synced"})
            res = _sync(r, monkeypatch, [_part("P1", etat="EN_COURS")],
                        apply=False)
            assert res["updates"] == [] and res["unchanged"] == ["nuit"]
        finally:
            r.close()

    def test_etat_vide_n_efface_pas(self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT, "uploaded": 1,
                              "vigiechiro_participation_id": "P1",
                              "vigiechiro_site_id": "S1",
                              "api_etat": "FINI", "source": "synced"})
            res = _sync(r, monkeypatch, [_part("P1", etat=None)])
            assert res["updates"] == []
            assert r.get_session("nuit")["api_etat"] == "FINI"
        finally:
            r.close()

    def test_etat_vide_jamais_ecrit_avec_un_autre_changement(
            self, tmp_path, monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT, "uploaded": 1,
                              "vigiechiro_participation_id": "P1",
                              "vigiechiro_site_id": "S1",
                              "api_etat": "FINI"})
            assert r.get_session("nuit")["source"] == "local"
            _sync(r, monkeypatch, [_part("P1", etat="")])
            row = r.get_session("nuit")
            assert row["source"] == "synced"
            assert row["api_etat"] == "FINI"
        finally:
            r.close()

    def test_la_nuit_locale_passe_avant_son_fantome(self, tmp_path,
                                                    monkeypatch):
        """Registre déjà doublé (fantôme + nuit, même participation)."""
        r = Registry(tmp_path / "ws")
        try:
            r.apply_sync_result({"ghosts": [{
                "participation_id": "P1", "site_numero": "130286",
                "point": "Z5", "date_debut": "2026-06-24",
                "etat": "EN_COURS"}]})
            r.upsert_session({"id": "nuit", **NIGHT, "uploaded": 1,
                              "vigiechiro_participation_id": "P1",
                              "api_etat": "EN_COURS", "source": "synced"})
            res = _sync(r, monkeypatch, [_part("P1", etat="ERREUR")],
                        apply=False)
            assert [u["id"] for u in res["updates"]] == ["nuit"]
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 21 : le flou n'écrase pas une nuit liée à une autre participation
# ---------------------------------------------------------------------------

class TestFlou:
    def test_flou_ignore_une_autre_participation(self, tmp_path,
                                                 monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT, "uploaded": 1,
                              "analyzed": 1, "api_etat": "FINI",
                              "vigiechiro_participation_id": "Q",
                              "source": "synced"})
            res = _sync(r, monkeypatch, [_part("P", etat="ERREUR")])
            assert [g["participation_id"] for g in res["ghosts"]] == ["P"]
            assert res["updates"] == []
            row = r.get_session("nuit")
            assert row["api_etat"] == "FINI"
            assert row["vigiechiro_participation_id"] == "Q"
            assert r.get_session("ghost_P")["api_etat"] == "ERREUR"
        finally:
            r.close()

    def test_une_nuit_floue_ne_sert_qu_une_fois(self, tmp_path,
                                                monkeypatch):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT})
            res = _sync(r, monkeypatch, [_part("P1", etat="FINI"),
                                         _part("P2", etat="FINI")])
            assert [u["id"] for u in res["updates"]] == ["nuit"]
            assert [g["participation_id"] for g in res["ghosts"]] == ["P2"]
            assert r.get_session("nuit")["vigiechiro_participation_id"] == "P1"
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 25 : « envoyé » seulement pour un état de traitement lancé
# ---------------------------------------------------------------------------

class TestEnvoye:
    @pytest.mark.parametrize("etat", ["", None, "ERREUR"])
    def test_pas_envoye_sans_traitement_lance(self, tmp_path, monkeypatch,
                                              etat):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT})
            _sync(r, monkeypatch, [
                _part("P1", etat=etat),
                _part("P2", point="Z6", etat=etat)])
            row = r.get_session("nuit")
            assert row["vigiechiro_participation_id"] == "P1"
            assert row["uploaded"] == 0
            assert r.get_session("ghost_P2")["uploaded"] == 0
        finally:
            r.close()

    @pytest.mark.parametrize("etat", ["PLANIFIE", "EN_COURS", "TERMINE",
                                      "FINI"])
    def test_envoye_quand_traitement_lance(self, tmp_path, monkeypatch,
                                           etat):
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "nuit", **NIGHT})
            _sync(r, monkeypatch, [
                _part("P1", etat=etat),
                _part("P2", point="Z6", etat=etat)])
            assert r.get_session("nuit")["uploaded"] == 1
            assert r.get_session("ghost_P2")["uploaded"] == 1
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 20 : la nuit scannée reprend la ligne de son fantôme
# ---------------------------------------------------------------------------

class TestFantomePuisScan:
    def test_scan_reprend_la_ligne_du_fantome(self, tmp_path, monkeypatch):
        from manifest import Manifest
        ws = tmp_path / "ws"
        night = ws / "camp" / "20260624_site130286_Z5_Pass2_enr07"
        night.mkdir(parents=True)
        m = Manifest.load_or_create(night)
        m.set_meta(vigiechiro_participation_id="P1",
                   n_site_tadarida="130286", n_point_fixe="Z5",
                   n_passage=2, date_debut="2026-06-24")
        m.save(night)

        r = Registry(ws)
        try:
            # Sync faite disque débranché : la nuit n'existe que sur le portail.
            _sync(r, monkeypatch, [_part("P1", etat="FINI")])
            r.update_fields("ghost_P1", {
                "commentaires": "à facturer",
                "custom_fields": json.dumps({"facture": "F-7"})})

            res = r.feed_from_scan([{
                "name": night.name, "path": str(night), "campaign": "camp",
                "n_wav": 3, "flag_renamed": True, "flag_te10_done": True}])
            assert res["inserted"] == 0

            rows = [s for s in r.all_sessions(include_archived=True)
                    if s["vigiechiro_participation_id"] == "P1"]
            assert len(rows) == 1
            row = rows[0]
            assert row["id"] == night.name
            assert row["source"] == "synced"
            assert row["session_path"] == str(night)
            assert row["commentaires"] == "à facturer"
            assert json.loads(row["custom_fields"]) == {"facture": "F-7"}
            assert row["api_etat"] == "FINI"
            assert row["analyzed"] == 1 and row["renamed"] == 1
            assert row["n_passage"] == 2
            assert r.get_session("ghost_P1") is None
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 22 : Importer un .db complète, ne réécrit pas
# ---------------------------------------------------------------------------

def _backups(ws: Path) -> list[Path]:
    d = ws / "_chirotool" / "backups"
    return sorted(d.iterdir()) if d.is_dir() else []


def _ids_in(db: Path) -> set[str]:
    c = sqlite3.connect(str(db))
    try:
        return {r[0] for r in c.execute("SELECT id FROM sessions")}
    finally:
        c.close()


class TestFusion:
    def _source_db(self, tmp_path, row: dict) -> Path:
        src = Registry(tmp_path / "src")
        src.upsert_session(row)
        # La source a été touchée après la cible : avant le correctif, elle
        # remplaçait toute la ligne.
        src.update_fields(row["id"], {})
        conn = src._get_conn()
        conn.execute("UPDATE sessions SET last_updated_at=? WHERE id=?",
                     ("2099-01-01T00:00:00", row["id"]))
        conn.commit()
        path = src.db_path
        src.close()
        return path

    def test_fusion_complete_sans_reecrire(self, tmp_path):
        ws = tmp_path / "ws"
        dst = Registry(ws)
        try:
            dst.upsert_session({
                "id": "n1", "path": str(tmp_path / "ici" / "n1"),
                **NIGHT, "renamed": 1, "te10_done": 1, "uploaded": 1,
                "commentaires": "note locale",
                "custom_fields": {"facture": "F-1"}})
            src_path = self._source_db(tmp_path, {
                "id": "n1", "path": str(tmp_path / "ailleurs" / "n1"),
                **NIGHT, "analyzed": 1, "cp": "21000",
                "emplacement": "haie", "commentaires": "note distante",
                "api_etat": "FINI", "vigiechiro_participation_id": "P1",
                "custom_fields": {"facture": "F-2", "chef_projet": "KG"}})
            res = dst.merge_from_db(src_path)
            assert res["updated"] == 1 and res["added"] == 0
            row = dst.get_session("n1")
            assert row["session_path"] == str(tmp_path / "ici" / "n1")
            assert (row["renamed"], row["te10_done"], row["uploaded"],
                    row["analyzed"]) == (1, 1, 1, 1)
            assert row["cp"] == "21000" and row["emplacement"] == "haie"
            assert row["api_etat"] == "FINI"
            assert row["vigiechiro_participation_id"] == "P1"
            assert "note locale" in row["commentaires"]
            assert "note distante" in row["commentaires"]
            assert json.loads(row["custom_fields"]) == {
                "facture": "F-1", "chef_projet": "KG"}
            assert row["etat_global"] == "in_progress"
        finally:
            dst.close()

    def test_fusion_ne_change_pas_une_participation_connue(self, tmp_path):
        dst = Registry(tmp_path / "ws")
        try:
            dst.upsert_session({"id": "n1", **NIGHT,
                                "vigiechiro_participation_id": "P1"})
            src_path = self._source_db(tmp_path, {
                "id": "n1", **NIGHT, "vigiechiro_participation_id": "P2"})
            res = dst.merge_from_db(src_path)
            assert res["conflicts"] == 1
            assert dst.get_session("n1")["vigiechiro_participation_id"] == "P1"
        finally:
            dst.close()

    def test_copie_avant_fusion_et_dedoublonnage(self, tmp_path):
        ws = tmp_path / "ws"
        dst = Registry(ws)
        try:
            dst.upsert_session({"id": "avant", **NIGHT})
            src_path = self._source_db(tmp_path, {"id": "n2", **NIGHT,
                                                  "n_point_fixe": "Z6"})
            assert _backups(ws) == []
            dst.merge_from_db(src_path)
            copies = _backups(ws)
            assert len(copies) == 1
            assert copies[0].name.startswith("registry.db.backup_")
            # La copie est l'état d'avant la fusion, en un seul fichier.
            assert _ids_in(copies[0]) == {"avant"}
            assert _backups(ws) == copies

            dst.deduplicate(dry_run=True)
            assert len(_backups(ws)) == 1            # simulation : rien
            dst.deduplicate(dry_run=False)
            assert len(_backups(ws)) == 2
        finally:
            dst.close()

    def test_source_fermee_meme_en_cas_d_erreur(self, tmp_path,
                                                monkeypatch):
        dst = Registry(tmp_path / "ws")
        try:
            src_path = self._source_db(tmp_path, {"id": "n1", **NIGHT})

            def _boom(*a, **k):
                raise RuntimeError("écriture impossible")
            monkeypatch.setattr(dst, "upsert_session", _boom)
            with pytest.raises(RuntimeError):
                dst.merge_from_db(src_path)
            # Connexion source fermée : le fichier se supprime (Windows
            # refuse tant qu'il est ouvert).
            os.remove(src_path)
            assert not src_path.exists()
        finally:
            dst.close()


# ---------------------------------------------------------------------------
# 23 : le dédoublonnage reprend les champs vides de la ligne retirée
# ---------------------------------------------------------------------------

class TestDedoublonnage:
    def test_gagnante_reprend_les_champs_vides(self, tmp_path):
        night_dir = tmp_path / "camp" / "nuit_ici"
        night_dir.mkdir(parents=True)
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "gagnante", "path": str(night_dir),
                              **NIGHT, "renamed": 1,
                              "n_serie": "", "cp": ""})
            r.upsert_session({
                "id": "perdante", "path": str(tmp_path / "parti"),
                **NIGHT, "cp": "21000", "emplacement": "haie",
                "meteo_vent": "FAIBLE", "meteo_couverture": "0-25",
                "temperature_debut": 18, "temperature_fin": 12,
                "n_micro": "U1", "n_enregistreur": 7,
                "n_serie": "SMU03126", "nom_contrat": "ASF",
                "date_fin": "2026-06-25", "api_etat": "FINI",
                "vigiechiro_participation_id": "P1", "uploaded": 1,
                "source": "synced"})
            rep = r.deduplicate(dry_run=False)
            assert rep["merged"] == 1
            assert r.get_session("perdante") is None
            row = r.get_session("gagnante")
            assert row["session_path"] == str(night_dir)
            assert row["cp"] == "21000"
            assert row["emplacement"] == "haie"
            assert row["meteo_vent"] == "FAIBLE"
            assert row["meteo_couverture"] == "0-25"
            assert row["temperature_debut"] == 18
            assert row["temperature_fin"] == 12
            assert row["n_micro"] == "U1"
            assert row["n_enregistreur"] == 7
            assert row["n_serie"] == "SMU03126"
            assert row["nom_contrat"] == "ASF"
            assert row["date_fin"] == "2026-06-25"
            assert row["api_etat"] == "FINI"
            assert row["vigiechiro_participation_id"] == "P1"
            assert row["source"] == "synced"
        finally:
            r.close()

    def test_gagnante_garde_ses_valeurs(self, tmp_path):
        night_dir = tmp_path / "camp" / "nuit_ici"
        night_dir.mkdir(parents=True)
        r = Registry(tmp_path / "ws")
        try:
            r.upsert_session({"id": "gagnante", "path": str(night_dir),
                              **NIGHT, "cp": "71000", "api_etat": "EN_COURS"})
            r.upsert_session({"id": "perdante", **NIGHT, "cp": "21000",
                              "api_etat": "FINI"})
            r.deduplicate(dry_run=False)
            row = r.get_session("gagnante")
            assert row["cp"] == "71000" and row["api_etat"] == "EN_COURS"
            assert row["source"] == "local"
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 24 : compteur d'identifications écrit dans <workspace>/_chirotool
# ---------------------------------------------------------------------------

class TestCompteurIdentifications:
    def test_compteur_ecrit_et_registre_ferme(self, tmp_path, monkeypatch):
        import gui_validation
        import registry as registry_mod
        from sync_state import SYNC_SYNCED

        ws = tmp_path / "ws"
        night = ws / "camp" / "20260624_site130286_Z5_Pass2_enr07"
        night.mkdir(parents=True)
        r = Registry(ws)
        r.upsert_session({"id": night.name, "path": str(night), **NIGHT})
        r.close()
        assert (ws / "_chirotool" / "registry.db").is_file()
        assert not (ws / "registry.db").exists()

        closed = []
        real_close = registry_mod.Registry.close

        def _close(self):
            closed.append(self.workspace)
            real_close(self)
        monkeypatch.setattr(registry_mod.Registry, "close", _close)

        fake = types.SimpleNamespace(
            rows=[["a"], ["b"], ["c"]], session_path=night,
            _is_sendable=lambda i: i < 2,
            _row_state=lambda i: SYNC_SYNCED if i == 0 else "modified")
        gui_validation.ValidationView._update_registry_rollup(fake)

        assert closed == [ws.resolve()]
        r = Registry(ws)
        try:
            row = r.get_session(night.name)
            assert (row["ident_pushed"], row["ident_total"]) == (1, 2)
        finally:
            r.close()


# ---------------------------------------------------------------------------
# 26 : Sync impossible affichée comme un échec
# ---------------------------------------------------------------------------

class _Widget:
    def __init__(self):
        self.calls: list[dict] = []

    def configure(self, **kw):
        self.calls.append(kw)


def _fake_dialog():
    lines: list[str] = []
    return types.SimpleNamespace(
        preview=None, _append=lambda line="": lines.append(line),
        header_lbl=_Widget(), status_lbl=_Widget(), apply_btn=_Widget(),
        lines=lines)


class TestApercuSync:
    def test_sync_impossible_affiche_un_echec(self):
        from gui_registry import SyncPreviewDialog
        dlg = _fake_dialog()
        SyncPreviewDialog._show_preview(dlg, {
            "total_fetched": 0, "updates": [], "ghosts": [],
            "unchanged": [], "errors": ["pull API : jeton expiré (401)"]})
        text = "\n".join(dlg.lines)
        assert "aligné" not in text
        assert "jeton expiré" in text
        status = " ".join(str(c.get("text", "")) for c in dlg.status_lbl.calls)
        assert "échec" in status
        assert "Déjà à jour" not in status
        assert all(c.get("state") != "normal" for c in dlg.apply_btn.calls)

    def test_rien_a_faire_reste_aligne(self):
        from gui_registry import SyncPreviewDialog
        dlg = _fake_dialog()
        SyncPreviewDialog._show_preview(dlg, {
            "total_fetched": 3, "updates": [], "ghosts": [],
            "unchanged": ["a", "b", "c"], "errors": []})
        assert any("aligné" in line for line in dlg.lines)


# ---------------------------------------------------------------------------
# 27 : tableur d'un fantôme rangé dans un dossier que le scan ignore
# ---------------------------------------------------------------------------

class TestTelechargementFantome:
    def test_tableur_hors_du_scan(self, tmp_path, monkeypatch):
        import gui_registry
        from chiro_core import walk_sessions

        ws = tmp_path / "ws"
        ws.mkdir()
        written: list[Path] = []

        class _Client:
            def __init__(self, token, source="foreground"):
                pass

            def download_observations_as_xlsx(self, pid, dest):
                Path(dest).write_bytes(b"xlsx")
                written.append(Path(dest))

        class _Thread:
            def __init__(self, target=None, daemon=None):
                self._target = target

            def start(self):
                self._target()

        monkeypatch.setattr("credentials.load_token", lambda: "T" * 32)
        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", _Client)
        monkeypatch.setattr(gui_registry.threading, "Thread", _Thread)
        monkeypatch.setattr(gui_registry.messagebox, "showinfo",
                            lambda *a, **k: None)
        monkeypatch.setattr(gui_registry.messagebox, "showerror",
                            lambda *a, **k: None)
        fake = types.SimpleNamespace(
            registry=types.SimpleNamespace(workspace=ws),
            after=lambda _ms, fn: fn())
        gui_registry.RegistryPanel._ghost_download_obs(fake, {
            "vigiechiro_participation_id": "P1",
            "n_site_tadarida": "130286", "n_point_fixe": "Z5",
            "date_debut": "2026-06-24"})

        assert len(written) == 1 and written[0].is_file()
        rel = written[0].relative_to(ws)
        assert rel.parts[0].startswith("_")
        assert walk_sessions(ws) == []

    @pytest.mark.parametrize("field,value", [
        ("n_site_tadarida", "..\\x"),
        ("n_site_tadarida", "C:\\x"),
        ("n_point_fixe", "..\\..\\..\\x"),
        ("date_debut", "../../x"),
        ("vigiechiro_participation_id", "..\\..\\..\\..\\x"),
    ])
    def test_valeurs_du_registre_ne_sortent_pas_du_dossier(
            self, tmp_path, monkeypatch, field, value):
        """Registre importé d'un autre poste : ses valeurs ne choisissent
        pas l'emplacement du dossier."""
        import gui_registry

        ws = tmp_path / "ws"
        ws.mkdir()
        base = os.path.abspath(ws / "_Nuits_du_portail")
        real_mkdir = Path.mkdir

        def _guarded_mkdir(self, *a, **k):
            # Filet du test : rien n'est créé hors du dossier prévu, même
            # sur un code qui laisserait passer « .. » ou « C:\ ».
            assert os.path.abspath(self).startswith(base), (
                f"dossier créé hors de l'espace de travail : {self}")
            return real_mkdir(self, *a, **k)
        monkeypatch.setattr(Path, "mkdir", _guarded_mkdir)

        written: list[Path] = []

        class _Client:
            def __init__(self, token, source="foreground"):
                pass

            def download_observations_as_xlsx(self, pid, dest):
                written.append(Path(dest))

        class _Thread:
            def __init__(self, target=None, daemon=None):
                self._target = target

            def start(self):
                self._target()

        monkeypatch.setattr("credentials.load_token", lambda: "T" * 32)
        monkeypatch.setattr("vigiechiro_api.VigieChiroClient", _Client)
        monkeypatch.setattr(gui_registry.threading, "Thread", _Thread)
        monkeypatch.setattr(gui_registry.messagebox, "showinfo",
                            lambda *a, **k: None)
        monkeypatch.setattr(gui_registry.messagebox, "showerror",
                            lambda *a, **k: None)
        fake = types.SimpleNamespace(
            registry=types.SimpleNamespace(workspace=ws),
            after=lambda _ms, fn: fn())
        s = {"vigiechiro_participation_id": "P1",
             "n_site_tadarida": "130286", "n_point_fixe": "Z5",
             "date_debut": "2026-06-24"}
        s[field] = value
        gui_registry.RegistryPanel._ghost_download_obs(fake, s)

        assert len(written) == 1
        dest = Path(os.path.abspath(written[0]))
        # <workspace>/_Nuits_du_portail/<un dossier>/<le tableur>
        assert str(dest.parent.parent) == base
        assert dest.name.startswith("participation-")
        assert dest.name.endswith("-observations.xlsx")
