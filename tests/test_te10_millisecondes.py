"""
tests/test_te10_millisecondes.py : noms AudioMoth à millisecondes (issue #22).

Un AudioMoth expandé nomme ses fichiers ``AAAAMMJJ_HHMMSS_mmm.WAV``. Le
renommage garde les millisecondes, puis TE×10 ajoutait son ``_000`` :
``…_220000_000_000.wav``, refusé par la vérification. La règle commune
(``te10.segment_stem``, copiée dans ``lib.rs``) ne garde qu'un bloc de
3 chiffres après l'heure.

  - noms et octets des tranches, moteurs Python et Rust ;
  - Wildlife et Titley : noms et octets inchangés (empreintes prises
    avant le correctif, avec l'extension 0.2.1) ;
  - vérification : tous les noms lus, message clair, couverture ;
  - scan : un bloc ``_NNN`` ne vaut expansion que sans fréquence lue ;
  - reprise d'une nuit préparée avant le correctif (``…_mmm_000.wav``).

Les tests qui exigent la règle dans l'extension Rust se sautent si
l'extension chargée est plus ancienne que 0.2.2.
"""

from __future__ import annotations

import hashlib
import random
import struct
import wave
from datetime import datetime
from pathlib import Path

import pytest

import te10

SR = 8000           # basse fréquence : fichiers de test légers
PREFIX = "Car212097-2026-Pass3-Z1-AM000001"


def _rust_version():
    if not te10.RUST_ENGINE:
        return None
    try:
        return tuple(int(x) for x in te10.chirotool_fast.version().split(".")[:3])
    except Exception:
        return (0, 0, 0)


RUST_022 = pytest.mark.skipif(
    (_rust_version() or (0,)) < (0, 2, 2),
    reason="extension Rust absente ou plus ancienne que 0.2.2")
ENGINES = ["python", pytest.param("rust", marks=RUST_022)]


def _samples(n_bytes: int, seed: int) -> bytes:
    return random.Random(seed).randbytes(n_bytes)


def _riff(path: Path, data: bytes, *, sr=SR, nch=1, bits=16,
          before_data=b"", after_data=b"") -> None:
    ba = nch * bits // 8
    fmt = struct.pack("<HHIIHH", 1, nch, sr, sr * ba, ba, bits)
    body = (b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
            + before_data + b"data" + struct.pack("<I", len(data)) + data
            + after_data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def _pcm(path: Path, secs: float, *, sr=SR, nch=1, bits=16, seed=1) -> bytes:
    data = _samples(int(round(secs * sr)) * nch * bits // 8, seed)
    _riff(path, data, sr=sr, nch=nch, bits=bits)
    return data


def _audiomoth(path: Path, secs: float, *, sr=SR, seed=1) -> bytes:
    """Disposition d'un AudioMoth expandé : ``fmt``, ``LIST/INFO``,
    ``data``, puis ``guan`` de taille impaire sans octet de bourrage."""
    info = b"INFO" + b"ICMT" + struct.pack("<I", 8) + b"Expanded"
    guano = b"GUANO|Version:1.0\nMake:Open Acoustic Devices\nModel:AudioMoth\n"
    if len(guano) % 2 == 0:
        guano += b"x"
    data = _samples(int(round(secs * sr)) * 2, seed)
    _riff(path, data, sr=sr,
          before_data=b"LIST" + struct.pack("<I", len(info)) + info,
          after_data=b"guan" + struct.pack("<I", len(guano)) + guano)
    return data


def _run(engine: str, src: Path, out: Path, **kw) -> dict:
    stats = te10.process_folder(src, out, jobs=kw.pop("jobs", 1),
                                force_python=(engine == "python"), **kw)
    if engine == "rust":
        assert stats["engine"] == "rust"   # un repli Python ne prouve rien
    return stats


def _frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def _meta():
    from naming import SessionMeta
    return SessionMeta(date_debut=datetime(2026, 8, 31),
                       n_site_tadarida="212097", n_point_fixe="Z1",
                       n_passage=3, n_enregistreur=1, n_serie="AM000001")


# =========================================================================
# Règle des noms
# =========================================================================

@pytest.mark.parametrize("stem, offset, expected", [
    # Millisecondes : gardées, rien d'ajouté.
    (f"{PREFIX}_20260831_220000_000", 0, f"{PREFIX}_20260831_220000_000"),
    (f"{PREFIX}_20260831_220001_451", 5, f"{PREFIX}_20260831_220006_451"),
    (f"{PREFIX}_20260831_235958_451", 10, f"{PREFIX}_20260901_000008_451"),
    # Wildlife, Titley, sans horodatage : _000 ajouté comme avant.
    ("SMU03126_20250903_194608", 5, "SMU03126_20250903_194613_000"),
    (f"{PREFIX}_20260831_220000", 0, f"{PREFIX}_20260831_220000_000"),
    ("2026-08-30 20-29-05", 5, "2026-08-30 20-29-10_000"),
    ("2026-08-30_20-29-05_451", 5, "2026-08-30_20-29-10_451_000"),
    ("enregistrement", 5, "enregistrement+5s_000"),
    # Pas exactement 3 chiffres, ou pas de « _ » avant la date.
    ("SMU03126_20250903_194608_45", 0, "SMU03126_20250903_194608_45_000"),
    ("SMU03126_20250903_194608_4510", 0, "SMU03126_20250903_194608_4510_000"),
    ("20260831_220000_451", 0, "20260831_220000_451_000"),
])
def test_segment_stem(stem, offset, expected):
    assert te10.segment_stem(stem, offset) == expected


# =========================================================================
# Noms et octets des tranches, deux moteurs
# =========================================================================

@pytest.mark.parametrize("engine", ENGINES)
def test_audiomoth_files_after_rename_give_one_block(tmp_path, engine):
    """Fichiers au format AudioMoth (LIST avant data, guan impair après),
    renommés comme Préparer, puis TE×10."""
    from rename import rename_session
    nuit = tmp_path / "Campagne" / "AM"
    a = _audiomoth(nuit / "20260831_220000_000.WAV", 0.2, seed=1)
    b = _audiomoth(nuit / "20260831_220001_451.WAV", 0.2, seed=2)
    r = rename_session(nuit, _meta())
    assert not r["errors"]
    final = Path(r["final_session_path"])
    assert _names(final) == sorted([
        f"{PREFIX}_20260831_220000_000.wav",
        f"{PREFIX}_20260831_220001_451.wav", "_session_manifest.json"])
    out = final / "Data_k"
    stats = _run(engine, final, out)
    assert (stats["written"], stats["errors"]) == (2, 0)
    assert _names(out) == [f"{PREFIX}_20260831_220000_000.wav",
                           f"{PREFIX}_20260831_220001_451.wav"]
    assert _frames(out / f"{PREFIX}_20260831_220000_000.wav") == a
    assert _frames(out / f"{PREFIX}_20260831_220001_451.wav") == b
    with wave.open(str(out / f"{PREFIX}_20260831_220001_451.wav")) as w:
        assert w.getframerate() == SR // 10


@pytest.mark.parametrize("engine", ENGINES)
def test_twelve_seconds_with_milliseconds(tmp_path, engine):
    src = tmp_path / "src"
    data = _pcm(src / f"{PREFIX}_20260831_220001_451.wav", 12)
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert (stats["n_planned_segments"], stats["written"]) == (3, 3)
    names = [f"{PREFIX}_20260831_220001_451.wav",
             f"{PREFIX}_20260831_220006_451.wav",
             f"{PREFIX}_20260831_220011_451.wav"]
    assert _names(out) == names
    assert b"".join(_frames(out / n) for n in names) == data


@RUST_022
def test_python_and_rust_same_names_and_bytes(tmp_path):
    src = tmp_path / "src"
    for i, stem in enumerate([
            f"{PREFIX}_20260831_220001_451",
            f"{PREFIX}_20260831_235958_000",
            "SMU03126_20250903_194608_45",
            "SMU03126_20250903_194608_4510",
            "2026-08-30_20-29-05_451",
            "20260831_220000_451",
            "enregistrement_451"]):
        _pcm(src / f"{stem}.wav", 11, seed=i)
    s_py = _run("python", src, tmp_path / "py")
    s_rs = _run("rust", src, tmp_path / "rs")
    py = {p.name: p.read_bytes() for p in (tmp_path / "py").iterdir()}
    rs = {p.name: p.read_bytes() for p in (tmp_path / "rs").iterdir()}
    assert len(py) == 21 and py == rs
    for key in ("n_planned_segments", "written", "errors", "discarded"):
        assert s_py[key] == s_rs[key], key


# Sorties du code d'avant le correctif (Python et extension 0.2.1 donnaient
# les mêmes octets) : le correctif ne change rien hors millisecondes.
GOLDEN = {
    "2026-08-30 20-29-05_000.wav": "5b97cb9c9b62eacd279f08b94a17749c3b5a6e76474ffb49d8d28f12f3ed26f6",
    "2026-08-30 20-29-10_000.wav": "2aa58fec964512d53905593893fbe6ddeafe9de4cf9b4c6e301f9a6d2c4c8310",
    "2026-08-30 20-29-15_000.wav": "9d161fa8e4e36c6b57bc0c7904e55fe4c89b8ff9f47f19f912629690aa7d698d",
    "669178_2026-08-30_20-40-00_000.wav": "cec6e9597ae641149618fde008094759394071d72014de050c87c60f2f19e023",
    "Car212097-2026-Pass1-Z1-SMU00001_20260831_221000_000.wav": "c7eec7016d3c885d19bb16b1ef118ffe79daddb7c2f9c2c1651655a6893a296a",
    "Car212097-2026-Pass1-Z1-SMU00001_20260831_221005_000.wav": "9e16b9141755fa9c469156c3ee8b1827d73da81288c021de7ebc27f23b420c6d",
    "SMU00001_20260831_220000_000.wav": "1e186912c12c690d85cdb2edbb29c859650f5c5d01ffa40e08b7658985ebcb9b",
    "SMU00001_20260831_220005_000.wav": "14f02ac9c452d85ef20df48c8573c407df9c804caeac084b0b3340d40b6ef5f4",
    "SMU00001_20260831_220010_000.wav": "1ff2c96afc41cacc365752095adc0f4b74cb944d1a9bd85529370faab4a195db",
}


@pytest.mark.parametrize("engine", ENGINES)
def test_wildlife_and_titley_outputs_unchanged(tmp_path, engine):
    src = tmp_path / "src"
    for name, secs, nch, bits, seed in [
            ("SMU00001_20260831_220000.wav", 12, 1, 16, 11),
            ("Car212097-2026-Pass1-Z1-SMU00001_20260831_221000.wav", 7, 2, 24, 12),
            ("2026-08-30 20-29-05.wav", 11, 1, 16, 13),
            ("669178_2026-08-30_20-40-00.wav", 3, 1, 16, 14)]:
        ba = nch * bits // 8
        _riff(src / name, random.Random(seed).randbytes(int(secs * SR) * ba),
              nch=nch, bits=bits)
    out = tmp_path / "out"
    _run(engine, src, out)
    got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
           for p in out.iterdir()}
    assert got == GOLDEN


# =========================================================================
# Vérification
# =========================================================================

def _night(tmp_path: Path, stems: list[str], secs: float = 1) -> Path:
    nuit = tmp_path / "nuit"
    for i, stem in enumerate(stems):
        _pcm(nuit / f"{stem}.wav", secs, seed=i)
    return nuit


def test_verify_passes_on_a_night_with_milliseconds(tmp_path):
    from verify import verify_te10
    nuit = _night(tmp_path, [f"{PREFIX}_20260831_220000_000",
                             f"{PREFIX}_20260831_220001_451"], secs=12)
    te10.process_folder(nuit, nuit / "Data_k", force_python=True)
    r = verify_te10(nuit)
    assert r.ok, r.checks
    assert r.stats["sources_sans_segment"] == 0


def test_coverage_names_the_source_without_slice(tmp_path):
    from verify import verify_te10
    nuit = _night(tmp_path, [f"{PREFIX}_20260831_220000_000",
                             f"{PREFIX}_20260831_220001_451"])
    te10.process_folder(nuit, nuit / "Data_k", force_python=True)
    (nuit / "Data_k" / f"{PREFIX}_20260831_220001_451.wav").unlink()
    r = verify_te10(nuit)
    assert r.verdict == "FAIL"
    assert r.stats["sources_sans_segment"] == 1
    assert any(f"{PREFIX}_20260831_220001_451.wav" in c for c in r.checks)


def test_coverage_survives_an_impossible_date(tmp_path):
    """TE×10 refuse la source (30 février) : la vérification la compte
    sans tranche, sans planter."""
    from verify import verify_te10
    nuit = _night(tmp_path, [f"{PREFIX}_20260831_220000_000",
                             f"{PREFIX}_20260230_220000_000"])
    te10.process_folder(nuit, nuit / "Data_k", force_python=True)
    r = verify_te10(nuit)
    assert r.verdict == "FAIL"
    assert r.stats["sources_sans_segment"] == 1
    assert any(f"{PREFIX}_20260230_220000_000.wav" in c for c in r.checks)


def test_name_check_reads_every_name(tmp_path):
    """Le seul nom non conforme est le 251e : il était hors des 200 lus."""
    from verify import verify_te10
    data_k = tmp_path / "nuit" / "Data_k"
    for i in range(250):
        _pcm(data_k / f"{PREFIX}_20260831_{220000 + i:06d}_000.wav", 0.01)
    _pcm(data_k / "zzz_mauvais_nom.wav", 0.01)
    r = verify_te10(tmp_path / "nuit")
    assert r.verdict == "FAIL"
    assert r.stats["noms_non_conformes"] == 1
    assert ("✗ 1 tranche(s) sur 251 au nom non conforme, "
            "ex. : zzz_mauvais_nom.wav") in r.checks


def test_name_check_names_the_double_suffix(tmp_path):
    from verify import verify_te10
    data_k = tmp_path / "nuit" / "Data_k"
    _pcm(data_k / f"{PREFIX}_20260831_220000_000.wav", 0.01)
    _pcm(data_k / "autre.wav", 0.01)
    _pcm(data_k / f"{PREFIX}_20260831_220005_000_000.wav", 0.01)
    r = verify_te10(tmp_path / "nuit")
    assert r.verdict == "FAIL"
    msg = next(c for c in r.checks if "non conforme" in c)
    assert msg == (
        f"✗ 2 tranche(s) sur 3 au nom non conforme, ex. : "
        f"{PREFIX}_20260831_220005_000_000.wav (1 avec un double suffixe : "
        "deux blocs de 3 chiffres après l'heure)")


# =========================================================================
# Scan
# =========================================================================

def test_scan_after_rename_at_full_rate_is_not_expanded(tmp_path):
    from chiro_core import analyze_session
    nuit = _night(tmp_path, [f"{PREFIX}_20260831_220000_000",
                             f"{PREFIX}_20260831_220001_451"])
    for p in nuit.glob("*.wav"):          # 250 kHz, comme l'AudioMoth
        _riff(p, _samples(500, 1), sr=250_000)
    s = analyze_session(nuit)
    assert s.n_wav_with_000_suffix == 2
    assert s.looks_time_expanded is False
    assert s.flag_renamed and not s.flag_te10_done


def test_scan_suffix_still_counts_when_rate_is_unreadable(tmp_path):
    from chiro_core import analyze_session
    nuit = tmp_path / "nuit"
    nuit.mkdir()
    (nuit / f"{PREFIX}_20260831_220000_000.wav").write_bytes(b"pas un wav")
    s = analyze_session(nuit)
    assert s.looks_time_expanded is None
    assert s.flag_te10_done


def test_scan_time_expanded_rate_is_expanded(tmp_path):
    from chiro_core import analyze_session
    nuit = tmp_path / "nuit"
    _riff(nuit / f"{PREFIX}_20260831_220000_000.wav", _samples(500, 1),
          sr=25_000)
    assert analyze_session(nuit).flag_te10_done


# =========================================================================
# Nuit préparée avant le correctif : Data_k en …_mmm_000.wav
# =========================================================================

def _legacy_night(tmp_path: Path, *, sent: bool = False) -> tuple[Path, dict]:
    """Nuit renommée, Data_k écrit comme avant le correctif (nom de la
    tranche actuelle suivi de ``_000``)."""
    from manifest import Manifest
    from rename import rename_session
    nuit = tmp_path / "Campagne" / "AM"
    # Plus de 60 kHz : Préparer refuse des WAV déjà en expansion de temps.
    _audiomoth(nuit / "20260831_220000_000.WAV", 0.2, sr=96_000, seed=1)
    _audiomoth(nuit / "20260831_220001_451.WAV", 12, sr=96_000, seed=2)
    final = Path(rename_session(nuit, _meta())["final_session_path"])
    data_k = final / "Data_k"
    te10.process_folder(final, data_k, force_python=True)
    legacy = {}
    for p in sorted(data_k.iterdir()):
        old = p.with_name(p.stem + "_000.wav")
        p.rename(old)
        legacy[old.name] = old.read_bytes()
    if sent:
        m = Manifest.load_or_create(final)
        m.set_meta(vigiechiro_participation_id="0123456789abcdef01234567")
        m.save(final)
    return final, legacy


def test_legacy_names_are_renamed_by_prep(tmp_path, monkeypatch):
    import pipeline
    from verify import verify_te10
    final, legacy = _legacy_night(tmp_path)
    assert len(legacy) == 4
    out = pipeline.run_phase_prep(final, _meta(), dry_run=False, force=False)
    assert "error" not in out, out.get("error")
    step = next(s for s in out["steps"] if s["step"] == "legacy_ms_names")
    assert (step["renamed"], step["n_planned"]) == (4, 4)
    data_k = final / "Data_k"
    now = {p.name: p.read_bytes() for p in data_k.iterdir()}
    # Même contenu, nom sans le _000 de trop, rien d'écrit en plus.
    assert now == {k[:-len("_000.wav")] + ".wav": v for k, v in legacy.items()}
    te = next(s for s in out["steps"] if s["step"] == "te10")
    assert (te["written"], te["skipped"]) == (0, 4)
    assert verify_te10(final).ok


def test_legacy_names_dry_run_renames_nothing(tmp_path):
    import pipeline
    final, legacy = _legacy_night(tmp_path)
    out = pipeline.run_phase_prep(final, _meta(), dry_run=True, force=False)
    step = next(s for s in out["steps"] if s["step"] == "legacy_ms_names")
    assert step == {"step": "legacy_ms_names", "dry_run": True, "n_planned": 4}
    assert _names(final / "Data_k") == sorted(legacy)


def test_legacy_names_of_a_sent_night_are_kept(tmp_path):
    """Les noms d'une nuit envoyée sont ceux du portail : ni renommés,
    ni doublés par de nouvelles tranches."""
    import pipeline
    final, legacy = _legacy_night(tmp_path, sent=True)
    out = pipeline.run_phase_prep(final, _meta(), dry_run=False, force=False)
    assert out.get("legacy_names_kept") is True
    assert "participation" in out["error"]
    assert "4 tranche(s)" in out["error"]
    assert {p.name: p.read_bytes() for p in (final / "Data_k").iterdir()} == legacy


@pytest.mark.parametrize("case", ["collision", "taille"])
def test_legacy_names_stop_without_renaming(tmp_path, case):
    import pipeline
    final, legacy = _legacy_night(tmp_path)
    data_k = final / "Data_k"
    victim = f"{PREFIX}_20260831_220006_451_000.wav"
    if case == "collision":
        (data_k / f"{PREFIX}_20260831_220006_451.wav").write_bytes(legacy[victim])
    else:
        (data_k / victim).write_bytes(legacy[victim] + b"\x00\x00")
    before = {p.name: p.read_bytes() for p in data_k.iterdir()}
    out = pipeline.run_phase_prep(final, _meta(), dry_run=False, force=False)
    assert victim in out["error"]
    assert "Supprimer Data_k" in out["error"]
    assert {p.name: p.read_bytes() for p in data_k.iterdir()} == before


def test_apply_legacy_renames_never_overwrites(tmp_path):
    a, b = tmp_path / "a_000.wav", tmp_path / "a.wav"
    a.write_bytes(b"ancien")
    b.write_bytes(b"autre")
    done, stop = te10.apply_legacy_ms_renames([(a, b)])
    assert done == 0 and "a.wav existe déjà" in stop
    assert a.read_bytes() == b"ancien" and b.read_bytes() == b"autre"


def test_plan_legacy_renames_opens_nothing_without_double_suffix(
        tmp_path, monkeypatch):
    """Le nom d'abord : sans nom à double suffixe, aucun en-tête lu."""
    nuit = _night(tmp_path, [f"{PREFIX}_20260831_220000_000"])
    te10.process_folder(nuit, nuit / "Data_k", force_python=True)
    calls = []
    monkeypatch.setattr(te10, "plan_file",
                        lambda *a, **k: calls.append(a) or [])
    plan = te10.plan_legacy_ms_renames(nuit, nuit / "Data_k")
    assert plan == {"legacy": 0, "renames": [], "conflicts": []}
    assert calls == []


@pytest.mark.parametrize("version, usable", [
    ("0.2.1", False), ("0.2.0", False), ("", False), ("abc", False),
    ("0.2.2", True), ("0.3.0", True), ("1.0.0", True),
])
def test_older_extension_is_not_used(version, usable):
    """Une extension d'avant 0.2.2 nomme ``…_mmm_000.wav`` : TE×10 ne la
    charge pas et passe en Python."""
    import types
    assert te10._rust_usable(types.SimpleNamespace(__version__=version)) is usable
    if te10.RUST_ENGINE:
        assert te10._rust_usable(te10.chirotool_fast)
