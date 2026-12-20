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


    # Le tableur téléchargé garde « =… » en texte ; relu par ChiroTool, la
    # chaîne revient telle quelle. Toute réécriture doit la garder en texte.

    @staticmethod
    def _tableur_avec_texte_formule(path: Path, wav: str) -> None:
        import openpyxl
        from openpyxl.cell import WriteOnlyCell
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["nom du fichier", "temps_debut", "temps_fin",
                   "frequence_mediane", "tadarida_taxon",
                   "tadarida_probabilite", "tadarida_taxon_autre",
                   "observateur_taxon", "observateur_probabilite",
                   "validateur_taxon", "validateur_probabilite"])
        autre = WriteOnlyCell(ws, value=FORMULA)
        autre.data_type = "s"
        ws.append([wav, 1.0, 2.0, 45.0, "Pippip", 0.9, autre, "", "", "", ""])
        wb.save(path)

    @staticmethod
    def _sans_formule(path: Path) -> None:
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.startswith("xl/worksheets/sheet"):
                    assert "<f>" not in z.read(name).decode("utf-8"), name

    def test_tableur_annote_du_nettoyage(self, tmp_path):
        from cleanup import cleanup_session
        wav = "Car212097-2025-Pass2-Z3-SMU03126_20250903_220000_000.wav"
        night = tmp_path / "Contrat" / "20250903_site212097_Z3_Pass2_enr07"
        (night / "Data_k").mkdir(parents=True)
        (night / "Data_k" / wav).write_bytes(b"RIFFxxxxWAVE")
        self._tableur_avec_texte_formule(
            night / "participation-abc-observations.xlsx", wav)
        out = cleanup_session(
            night, thresholds={"chiros": 0.5, "orthos": 0.5,
                               "micromam": 0.5, "oiseaux": 0.5},
            disabled=set(), silent_policy="delete", dry_run=False)
        assert not out["errors"], out["errors"]
        annote = Path(out["observations_output"])
        self._sans_formule(annote)
        import openpyxl
        row = list(openpyxl.load_workbook(annote).active.iter_rows())[1]
        assert (row[6].value, row[6].data_type) == (FORMULA, "s")
        assert (row[5].value, row[5].data_type) == (0.9, "n")

    def test_copie_de_validation(self, tmp_path, monkeypatch):
        import openpyxl
        from types import SimpleNamespace
        import gui_validation
        src = tmp_path / f"participation-{OID}-observations.xlsx"
        self._tableur_avec_texte_formule(src, "a.wav")
        rows = [list(r) for r in openpyxl.load_workbook(
            src, read_only=True, data_only=True).active.iter_rows(
                values_only=True)]
        assert rows[1][6] == FORMULA            # relu comme texte
        monkeypatch.setattr(gui_validation.messagebox, "showerror",
                            lambda *a, **k: pytest.fail(str(a)))
        fake = SimpleNamespace(
            rows=rows[1:], headers=rows[0], xlsx_path=src, initiales="KG",
            _sidecar_entries={}, sync_state={}, session_path=tmp_path,
            title=lambda *a: None, _save_btn_fg=None, _dirty=True,
            save_btn=SimpleNamespace(configure=lambda **k: None),
            header_info=SimpleNamespace(configure=lambda **k: None))
        gui_validation.ValidationView._save(fake, silent=True)
        copie = src.with_name(f"participation-{OID}-observations_KG.xlsx")
        self._sans_formule(copie)
        cell = openpyxl.load_workbook(copie).active["G2"]
        assert (cell.value, cell.data_type) == (FORMULA, "s")


# ---------------------------------------------------------------------------
# S3 : identifiants lus sur disque dans les chemins d'URL
# ---------------------------------------------------------------------------

class TestIdentifiantsDansLesUrl:

    def _client(self):
        from vigiechiro_api import VigieChiroClient
        c = VigieChiroClient("A" * 32)
        calls = []

        class _Resp:
            status_code, text, content = 200, "{}", b"{}"
            headers = {"Content-Type": "application/json"}

            @staticmethod
            def json():
                return {"_id": OID, "traitement": {"etat": "TERMINE"}}

        def request(method, url, **kw):
            calls.append((method, url))
            return _Resp()
        c.session.request = request
        return c, calls

    @pytest.mark.parametrize("call", [
        lambda c: c.trigger_compute(f"../sites/{OID}"),
        lambda c: c.get_participation(f"{OID}?x=1"),
        lambda c: c.get_participation(f"{OID}#x"),
        lambda c: c.get_site_raw(f"{OID}/../../moi"),
        lambda c: list(c.iter_donnees("part1")),
        lambda c: c.push_observation("../x", 0, OID, "SUR"),
        lambda c: c.update_site_localites("s1", []),
        lambda c: c.wait_for_completion("p1", poll_interval=0, max_wait=1),
        lambda c: c.list_participation_files(f"{OID}/../{OID}"),
    ])
    def test_identifiant_mal_forme_refuse_sans_requete(self, call):
        c, calls = self._client()
        with pytest.raises(ValueError, match="identifiant Vigie-Chiro invalide"):
            call(c)
        assert calls == []

    @pytest.mark.parametrize("path, ok", [
        ("/moi/participations", True), ("/grille_stoc/cercle", True),
        ("/utilisateurs/moi", True), (f"/fichiers/{OID}/multipart", True),
        (f"/taxons/{OID}", True), ("/sites", True),
        ("/sites/", False), ("/taxons/..", False), ("/moi/%2e%2e", False),
        ("sites", False), (f"/donnees/{OID}/observations/-1", False),
        (f"/participations/{OID}\n", False)])
    def test_chemins_du_client(self, path, ok):
        from vigiechiro_api import _check_api_path
        if ok:
            _check_api_path("GET", path)
        else:
            with pytest.raises(ValueError):
                _check_api_path("GET", path)

    def test_objectid_valide_passe(self):
        c, calls = self._client()
        c.get_participation(OID)
        c.push_observation(OID, 3, OID, "SUR")
        assert calls[0][1].endswith(f"/participations/{OID}")
        assert calls[1][1].endswith(f"/donnees/{OID}/observations/3")


# ---------------------------------------------------------------------------
# S7 : pipeline.py --token prévient que le jeton reste dans l'historique
# ---------------------------------------------------------------------------

def test_pipeline_token_en_argument_avertit_sans_l_afficher(
        tmp_path, monkeypatch, capsys):
    import pipeline
    token = "Z" * 32
    monkeypatch.setattr(pipeline, "resolve_meta", lambda s, a: (None, []))
    monkeypatch.setattr(sys, "argv", ["pipeline.py", str(tmp_path),
                                      "--token", token, "--quiet"])
    with pytest.warns(UserWarning, match="historique shell"):
        assert pipeline.main() == 2
    captured = capsys.readouterr()
    assert token not in captured.out + captured.err


# ---------------------------------------------------------------------------
# S8 : http seulement vers localhost (hôte, pas texte)
# ---------------------------------------------------------------------------

class TestBaseUrlEnClair:

    @pytest.mark.parametrize("url", [
        "http://hote.exemple/localhost", "http://localhost.hote.exemple",
        "http://127.0.0.1.hote.exemple/api", "http://localhost@hote.exemple",
        "HTTP://hote.exemple"])
    def test_refuse_un_hote_distant(self, url):
        from vigiechiro_api import VigieChiroClient
        with pytest.raises(ValueError, match="base_url non sécurisée"):
            VigieChiroClient("A" * 32, base_url=url)

    @pytest.mark.parametrize("url", [
        "http://localhost:8080/api/v1", "http://127.0.0.1:5000",
        "http://[::1]:8000/api/v1", "https://vigiechiro.herokuapp.com/api/v1"])
    def test_accepte_local_et_https(self, url):
        from vigiechiro_api import VigieChiroClient
        assert VigieChiroClient("A" * 32, base_url=url).base_url


# ---------------------------------------------------------------------------
# S9 : URL S3 signées absentes des erreurs (et donc de chirotool.log)
# ---------------------------------------------------------------------------

SIGNED = ("https://bucket.s3.amazonaws.com/k.wav?X-Amz-Algorithm=AWS4"
          "&X-Amz-Credential=AKIAEXEMPLE%2F20261218&X-Amz-Signature=deadbeef")


def _no_secret(text: str):
    assert "X-Amz" not in text and "deadbeef" not in text
    assert "AKIAEXEMPLE" not in text


class TestUrlS3DansLesErreurs:

    def _boom(self, *a, **k):
        import requests
        raise requests.exceptions.ConnectionError(
            "HTTPSConnectionPool(host='bucket.s3.amazonaws.com', port=443): "
            f"Max retries exceeded with url: {SIGNED.split('.com', 1)[1]}")

    def test_envoi_simple_coupe(self, tmp_path, monkeypatch):
        import vigiechiro_api
        from vigiechiro_api import ApiError, VigieChiroClient
        wav = tmp_path / "a.wav"
        wav.write_bytes(b"RIFF" + b"\0" * 40)
        monkeypatch.setattr("time.sleep", lambda s: None)
        monkeypatch.setattr(vigiechiro_api.requests, "put", self._boom)
        with pytest.raises(ApiError) as ei:
            VigieChiroClient("A" * 32)._put_single_s3(SIGNED, wav)
        _no_secret(str(ei.value))
        assert "ConnectionError" in str(ei.value)
        assert "bucket.s3.amazonaws.com" in str(ei.value)

    def test_refus_s3_garde_le_code_seulement(self, tmp_path, monkeypatch):
        import vigiechiro_api
        from vigiechiro_api import ApiError, VigieChiroClient
        wav = tmp_path / "a.wav"
        wav.write_bytes(b"RIFF" + b"\0" * 40)
        body = ("<Error><Code>SignatureDoesNotMatch</Code><AWSAccessKeyId>"
                "AKIAEXEMPLE</AWSAccessKeyId><SignatureProvided>deadbeef"
                "</SignatureProvided><CanonicalRequest>PUT /k.wav "
                "X-Amz-Credential=AKIAEXEMPLE</CanonicalRequest></Error>")
        resp = types.SimpleNamespace(status_code=403, text=body)
        monkeypatch.setattr(vigiechiro_api.requests, "put",
                            lambda *a, **k: resp)
        with pytest.raises(ApiError) as ei:
            VigieChiroClient("A" * 32)._put_single_s3(SIGNED, wav)
        _no_secret(str(ei.value))
        assert "SignatureDoesNotMatch" in str(ei.value)

    def test_envoi_en_plusieurs_parts_coupe(self, tmp_path, monkeypatch):
        import vigiechiro_api
        from vigiechiro_api import ApiError, VigieChiroClient
        wav = tmp_path / "a.wav"
        wav.write_bytes(b"\0" * 64)
        c = VigieChiroClient("A" * 32)
        c._request = lambda method, path, **kw: (
            {"s3_signed_url": SIGNED} if method == "PUT" else {})
        monkeypatch.setattr("time.sleep", lambda s: None)
        monkeypatch.setattr(vigiechiro_api.requests, "put", self._boom)
        with pytest.raises(ApiError) as ei:
            c._upload_multipart(OID, wav, chunk_size=32)
        _no_secret(str(ei.value))
        assert "ConnectionError" in str(ei.value)


# ---------------------------------------------------------------------------
# B2 : extension Rust embarquée = extension du lib.rs actuel
# ---------------------------------------------------------------------------

class TestExtensionRustEmbarquee:

    def test_fnv1a_valeurs_de_reference(self, tmp_path):
        # Mêmes valeurs que le test Rust fnv1a_64_reference_values.
        from build_checks import fnv1a_64, rust_source_hash
        assert fnv1a_64(b"") == 0xcbf29ce484222325
        assert fnv1a_64(b"a") == 0xaf63dc4c8601ec8c
        lib = tmp_path / "lib.rs"
        lib.write_bytes(b"foobar")
        assert rust_source_hash(lib) == 0x85944171f73967e8

    def _lib(self, tmp_path):
        lib = tmp_path / "rust_ext" / "src" / "lib.rs"
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b"foobar")
        return lib

    def test_extension_du_lib_rs_actuel_embarquee(self, tmp_path):
        from build_checks import rust_extension_to_embed
        mod = types.SimpleNamespace(source_hash=lambda: 0x85944171f73967e8)
        assert rust_extension_to_embed(
            self._lib(tmp_path), env={}, import_module=lambda n: mod) is True

    @pytest.mark.parametrize("mod, motif", [
        (types.SimpleNamespace(source_hash=lambda: 1), "ne vient pas"),
        (types.SimpleNamespace(__version__="0.2.0"), "source_hash"),
        (None, "pas installée"),
    ])
    def test_build_refuse(self, tmp_path, mod, motif):
        from build_checks import rust_extension_to_embed

        def imp(name):
            if mod is None:
                raise ImportError(name)
            return mod
        with pytest.raises(SystemExit, match=motif):
            rust_extension_to_embed(self._lib(tmp_path), env={},
                                    import_module=imp)

    def test_build_sans_rust_explicite(self, tmp_path):
        from build_checks import NO_RUST_ENV, rust_extension_to_embed

        def imp(name):
            raise AssertionError("l'extension ne doit pas être lue")
        assert rust_extension_to_embed(
            self._lib(tmp_path), env={NO_RUST_ENV: "1"},
            import_module=imp) is False

    def test_spec_branche_le_controle(self):
        spec = (ROOT / "ChiroTool.spec").read_text(encoding="utf-8")
        assert "_checks.rust_extension_to_embed(" in spec
        assert '"chirotool_fast",       # extension Rust' not in spec


# ---------------------------------------------------------------------------
# B3 : lien vérifiable exe / commit
# ---------------------------------------------------------------------------

class TestLienExeCommit:

    def test_ressource_de_version_porte_le_commit(self, tmp_path):
        from build_checks import commit_comment, version_info_text
        sha = "c4ed2f7" + "0" * 33
        text = version_info_text("0.8.7-rc.1", commit_comment(sha, False))
        assert f"StringStruct('Comments', 'commit {sha}')" in text
        assert "filevers=(0, 8, 7, 0)" in text
        assert "StringStruct('FileVersion', '0.8.7.0')" in text
        assert "StringStruct('CompanyName', 'Kevin Guille')" in text
        pytest.importorskip("PyInstaller")
        from PyInstaller.utils.win32.versioninfo import (
            load_version_info_from_text_file)
        f = tmp_path / "vi.txt"
        f.write_text(text, encoding="utf-8")
        parsed = str(load_version_info_from_text_file(str(f)))
        assert f"'commit {sha}'" in parsed

    def test_commentaire_de_commit(self):
        from build_checks import commit_comment
        assert commit_comment(None, False) == "commit inconnu"
        assert commit_comment("abc", True) == "commit abc (modifications locales)"
        assert commit_comment("abc", True).isascii()

    def test_git_commit_et_arbre_modifie(self, tmp_path, monkeypatch):
        import build_checks
        assert build_checks.git_commit(tmp_path / "rien") == (None, False)
        sha = "c4ed2f7" + "0" * 33
        seen = []

        def fake_run(args, **kw):
            seen.append(args)
            out = {"rev-parse": sha + "\n",
                   "status": status}[args[1]]
            return types.SimpleNamespace(stdout=out)
        monkeypatch.setattr(build_checks.subprocess, "run", fake_run)
        status = ""
        assert build_checks.git_commit(tmp_path) == (sha, False)
        status = " M ChiroTool.spec\n"
        assert build_checks.git_commit(tmp_path) == (sha, True)
        assert ["git", "rev-parse", "HEAD"] in seen
        # Seuls les fichiers suivis comptent, comme dans build_exe.ps1.
        assert ["git", "status", "--porcelain", "--untracked-files=no"] in seen

    def test_spec_ecrit_le_commit(self):
        spec = (ROOT / "ChiroTool.spec").read_text(encoding="utf-8")
        assert "_checks.git_commit(" in spec
        assert "_checks.version_info_text(" in spec

    def test_build_exe_refuse_un_arbre_modifie_et_ecrit_les_empreintes(self):
        ps1 = (ROOT / "build_exe.ps1").read_bytes()
        assert ps1.isascii()                     # lu en ANSI par PowerShell 5.1
        text = ps1.decode("ascii")
        assert "git status --porcelain --untracked-files=no" in text
        assert "git rev-parse HEAD" in text
        assert "SHA256SUMS.txt" in text
        exe = shutil.which("powershell") or shutil.which("pwsh")
        if exe is None:
            pytest.skip("PowerShell absent : syntaxe non vérifiée")
        cmd = ("$e=$null;$t=$null;[void][System.Management.Automation.Language."
               "Parser]::ParseFile($args[0],[ref]$t,[ref]$e);$e.Count")
        out = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-Command",
             f"& {{{cmd}}} '{ROOT / 'build_exe.ps1'}'"],
            capture_output=True, text=True, timeout=120)
        assert out.stdout.strip() == "0", out.stdout + out.stderr


# ---------------------------------------------------------------------------
# B4 : aucun chemin personnel du poste de build dans l'exe
# ---------------------------------------------------------------------------

HOME = r"C:\Users\testeur"
ENV_PERSO = {"USERPROFILE": HOME, "USERNAME": "testeur"}


class TestAucunCheminPersonnel:

    def test_marqueurs_du_poste(self):
        from build_checks import personal_markers
        marks = personal_markers(ENV_PERSO)
        assert HOME in marks and "C:/Users/testeur" in marks
        assert "\\Users\\testeur\\" in marks
        assert personal_markers({}) == []

    @pytest.mark.parametrize("data, trouve", [
        (b"panic at C:\\Users\\testeur\\.cargo\\registry", True),
        ("c:\\users\\TESTEUR\\x".encode("utf-16-le"), True),
        (b"D:\\Users\\testeur\\projet", True),
        (b"/cargo/registry/hashbrown", False),
        (b"C:\\Users\\autre\\x", False),
    ])
    def test_recherche_dans_des_octets(self, data, trouve):
        from build_checks import find_personal_paths, personal_markers
        assert bool(find_personal_paths(data, personal_markers(ENV_PERSO))) is trouve

    def _ext(self, tmp_path, contenu):
        pkg = tmp_path / "site" / "chirotool_fast"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "chirotool_fast.cp313-win_amd64.pyd").write_bytes(contenu)
        return types.SimpleNamespace(
            source_hash=lambda: 0x85944171f73967e8,
            __file__=str(pkg / "__init__.py"))

    def _lib(self, tmp_path):
        lib = tmp_path / "rust_ext" / "src" / "lib.rs"
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b"foobar")
        return lib

    def test_extension_avec_chemin_personnel_refusee(self, tmp_path):
        from build_checks import rust_extension_to_embed
        mod = self._ext(tmp_path, b"MZ..rayon " + HOME.encode() + b"\\.cargo")
        with pytest.raises(SystemExit, match="chemin personnel"):
            rust_extension_to_embed(self._lib(tmp_path), env=ENV_PERSO,
                                    import_module=lambda n: mod)

    def test_extension_propre_embarquee(self, tmp_path):
        from build_checks import rust_extension_to_embed
        mod = self._ext(tmp_path, b"MZ..rayon /cargo/registry/rayon")
        assert rust_extension_to_embed(
            self._lib(tmp_path), env=ENV_PERSO,
            import_module=lambda n: mod) is True

    def _exe(self, tmp_path, ou):
        pytest.importorskip("PyInstaller")
        from PyInstaller.archive.writers import CArchiveWriter, ZlibArchiveWriter
        chemin = HOME + "\\projet\\cache"
        src = f"X = {chemin!r}\n" if ou == "module" else "X = 1\n"
        pyz = tmp_path / "a.pyz"
        ZlibArchiveWriter(str(pyz), [("outil", "outil.py", "PYMODULE")],
                          code_dict={"outil": compile(src, "outil.py", "exec")})
        donnee = tmp_path / "donnee.txt"
        donnee.write_text(chemin if ou == "donnee" else "neutre",
                          encoding="utf-8")
        exe = tmp_path / "ChiroTool.exe"
        CArchiveWriter(str(exe), [("PYZ.pyz", str(pyz), False, "z"),
                                  ("donnee.txt", str(donnee), True, "x")],
                       "python313.dll")
        return exe

    @pytest.mark.parametrize("ou, entree", [
        ("module", "PYZ.pyz/outil"),      # chemin en dur dans un module
        ("donnee", "donnee.txt"),         # donnée compressée de l'archive
        ("nulle_part", None),
    ])
    def test_exe_relu_entierement(self, tmp_path, ou, entree):
        from build_checks import exe_personal_paths, personal_markers
        hits = exe_personal_paths(self._exe(tmp_path, ou),
                                  personal_markers(ENV_PERSO))
        if entree is None:
            assert hits == []
        else:
            assert hits and all(h.startswith(entree + " : ") for h in hits)

    def test_commande_scan_exe(self, tmp_path, monkeypatch, capsys):
        import build_checks
        exe = self._exe(tmp_path, "donnee")
        monkeypatch.setenv("USERPROFILE", HOME)
        monkeypatch.setenv("USERNAME", "testeur")
        assert build_checks.main(["--scan-exe", str(exe)]) == 1
        assert "donnee.txt" in capsys.readouterr().out
        (tmp_path / "p").mkdir()
        propre = self._exe(tmp_path / "p", "nulle_part")
        assert build_checks.main(["--scan-exe", str(propre)]) == 0

    def test_build_exe_venv_fige_et_controle(self):
        text = (ROOT / "build_exe.ps1").read_text(encoding="ascii")
        assert ".venv-build" in text
        assert "-r requirements-build.txt" in text
        assert "--remap-path-prefix=$($env:USERPROFILE)=/home" in text
        assert "Invoke-Tool { & $py build_checks.py --scan-exe $exe }" in text
        # Plus aucun appel au Python du poste pour PyInstaller ou maturin.
        assert "python -m PyInstaller" not in text
        assert "Invoke-Tool { & $py -m PyInstaller" in text
        assert "Invoke-Tool { & $py -m maturin build" in text
        # stderr d'un outil ne doit pas arrêter le build : seul son code compte.
        assert '$ErrorActionPreference = "Continue"' in text
        assert ".venv-build/" in (ROOT / ".gitignore").read_text(encoding="utf-8")

    def test_versions_de_build_figees(self):
        lignes = [l.split("#")[0].strip() for l in (
            ROOT / "requirements-build.txt").read_text(
                encoding="utf-8").splitlines()]
        pins = dict(l.split("==", 1) for l in lignes if l)
        assert all(v and "*" not in v for v in pins.values())
        noms = {n.lower().replace("_", "-") for n in pins}
        # Chaque dépendance de l'application est figée pour l'exe.
        for line in (ROOT / "requirements.txt").read_text(
                encoding="utf-8").splitlines():
            line = line.split("#")[0].split(";")[0].strip()
            if line:
                nom = line.split(">=")[0].split("==")[0].strip().lower()
                assert nom in noms, nom
        assert {"pyinstaller", "maturin"} <= noms
        # openpyxl lit les tableurs avec defusedxml s'il est présent : sans
        # lui, l'exe perdait cette protection (constaté sur le 1er build).
        assert {"defusedxml", "lxml"} <= noms


# ---------------------------------------------------------------------------
# B5 : CI
# ---------------------------------------------------------------------------

def test_ci_lecture_seule_windows_et_rust():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "tests.yml")
                        .read_text(encoding="utf-8"))
    assert wf["permissions"] == {"contents": "read"}
    jobs = wf["jobs"]
    win = next(j for j in jobs.values() if j["runs-on"] == "windows-latest")
    steps = win["steps"]
    assert any(s.get("with", {}).get("python-version") == "3.13" for s in steps)
    assert any("pip install -r requirements.txt" in s.get("run", "")
               for s in steps)
    assert any(s.get("run") == "python -m pytest tests/ -q -rs" for s in steps)
    ubuntu = jobs["pytest"]
    assert ubuntu["runs-on"] == "ubuntu-latest"
    assert any(s.get("run") == "cargo test"
               and s.get("working-directory") == "rust_ext"
               for s in ubuntu["steps"])
