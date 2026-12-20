"""
tests/test_audit_te10.py : TE×10, constats 41 et 42 de l'audit du 2026-12-18.

  - fréquence de sortie = fréquence source / 10 (aucun test ne lisait
    ``getframerate()`` d'une sortie) ;
  - parité octet par octet des moteurs Python et Rust (mono, stéréo,
    16 et 24 bits, moins et plus de 5 s, passage de minuit, chunk
    intermédiaire, format étendu, WAV tronqué) ;
  - 41 : WAV flottant refusé par les deux moteurs, WAV tronqué traité
    sans exception, nom sans horodatage découpé de la même façon ;
  - 42 : deux tranches au même nom, une seule écrite, la même dans les
    deux moteurs, l'autre comptée et signalée.

Les tests qui exigent le comportement corrigé de l'extension Rust se
sautent si l'extension chargée est plus ancienne que 0.2.1.
"""

from __future__ import annotations

import random
import struct
import wave
from pathlib import Path

import pytest

import te10

SR = 8000           # basse fréquence : fichiers de test légers
PCM_GUID = bytes.fromhex("0100000000001000800000aa00389b71")
FLOAT_GUID = bytes.fromhex("0300000000001000800000aa00389b71")
# Chunk LIST de taille impaire, suivi de son octet de bourrage.
LIST_ODD = b"LIST" + struct.pack("<I", 5) + b"INFOx" + b"\x00"
STEM = "Car212097-2026-Pass1-Z1-SMU00001_20260831_220000"


def _rust_version():
    if not te10.RUST_ENGINE:
        return None
    try:
        return tuple(int(x) for x in te10.chirotool_fast.version().split(".")[:3])
    except Exception:
        return (0, 0, 0)


RUST = pytest.mark.skipif(not te10.RUST_ENGINE, reason="extension Rust absente")
RUST_021 = pytest.mark.skipif(
    (_rust_version() or (0,)) < (0, 2, 1),
    reason="extension Rust absente ou plus ancienne que 0.2.1")
ENGINES = ["python", pytest.param("rust", marks=RUST)]
ENGINES_021 = ["python", pytest.param("rust", marks=RUST_021)]


def _samples(n_bytes: int, seed: int) -> bytes:
    return random.Random(seed).randbytes(n_bytes)


def _riff(path: Path, data: bytes, *, sr=SR, nch=1, bits=16, tag=1,
          sub=None, before_data=b"", data_size=None, riff_size=None,
          block_align=None):
    """Écrit un RIFF/WAVE à la main (formats que ``wave`` n'écrit pas)."""
    ba = nch * bits // 8 if block_align is None else block_align
    if sub is None:
        fmt = struct.pack("<HHIIHH", tag, nch, sr, sr * ba, ba, bits)
    else:
        fmt = struct.pack("<HHIIHHHHI", 0xFFFE, nch, sr, sr * ba, ba, bits,
                          22, bits, 0) + sub
    ds = len(data) if data_size is None else data_size
    body = (b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
            + before_data + b"data" + struct.pack("<I", ds) + data)
    rs = len(body) if riff_size is None else riff_size
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF" + struct.pack("<I", rs) + body)


def _pcm(path: Path, secs: float, *, sr=SR, nch=1, bits=16, seed=1, **kw) -> bytes:
    n_frames = int(round(secs * sr))
    data = _samples(n_frames * nch * bits // 8, seed)
    _riff(path, data, sr=sr, nch=nch, bits=bits, **kw)
    return data


def _run(engine: str, src: Path, out: Path, **kw) -> dict:
    jobs = kw.pop("jobs", 1)
    stats = te10.process_folder(src, out, jobs=jobs,
                                force_python=(engine == "python"), **kw)
    if engine == "rust":
        assert stats["engine"] == "rust"   # un repli Python ne prouve rien
    return stats


def _outputs(out: Path) -> dict[str, bytes]:
    if not out.is_dir():
        return {}
    return {p.name: p.read_bytes() for p in sorted(out.iterdir())}


def _frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


# =========================================================================
# Fréquence de sortie
# =========================================================================

@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("sr, secs, nch, bits", [
    (384000, 0.05, 1, 16),
    (SR, 12.3, 2, 16),
    (SR, 7, 1, 24),
])
def test_output_rate_is_source_rate_divided_by_ten(tmp_path, engine, sr,
                                                   secs, nch, bits):
    src = tmp_path / "src"
    data = _pcm(src / f"{STEM}.wav", secs, sr=sr, nch=nch, bits=bits)
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert stats["errors"] == 0
    outs = sorted(out.glob("*.wav"))
    assert outs and len(outs) == stats["written"]
    joined = b""
    for p in outs:
        with wave.open(str(p), "rb") as w:
            assert w.getframerate() == sr // 10
            assert w.getnchannels() == nch
            assert w.getsampwidth() == bits // 8
            joined += w.readframes(w.getnframes())
    assert joined == data          # zéro perte, ordre conservé


# =========================================================================
# Parité octet par octet Python / Rust
# =========================================================================

def _case_files(src: Path, case: str) -> None:
    if case == "mono16_court":
        _pcm(src / f"{STEM}.wav", 3)
    elif case == "stereo16_long":
        _pcm(src / f"{STEM}.wav", 12.3, nch=2)
    elif case == "mono24_long":
        _pcm(src / f"{STEM}.wav", 7, bits=24)
    elif case == "stereo24_court":
        _pcm(src / f"{STEM}.wav", 4, nch=2, bits=24)
    elif case == "minuit":
        _pcm(src / "Car212097-2026-Pass1-Z1-SMU00001_20251231_235957.wav", 12)
    elif case == "plusieurs_fichiers":
        _pcm(src / "SMU00001_20260831_220000.wav", 6, seed=1)
        _pcm(src / "SMU00001_20260831_220100.wav", 2, seed=2)
        _pcm(src / "2026-08-30 20-29-05.wav", 11, seed=3)
    elif case == "chunk_list_impair":
        _pcm(src / f"{STEM}.wav", 6, before_data=LIST_ODD)
    elif case == "extensible_pcm24":
        _pcm(src / f"{STEM}.wav", 6, bits=24, sub=PCM_GUID)
    elif case == "tronque_riff_reel":
        # Chunk data annoncé sur 20 s, 7 s présentes, taille RIFF réelle.
        _pcm(src / f"{STEM}.wav", 7, data_size=20 * SR * 2)
    elif case == "tronque_riff_annonce":
        # Copie interrompue : tailles RIFF et data annoncées pour 20 s.
        data = _samples(7 * SR * 2, 1)
        _riff(src / f"{STEM}.wav", data, data_size=20 * SR * 2,
              riff_size=4 + 8 + 16 + 8 + 20 * SR * 2)
    elif case == "sans_horodatage":
        _pcm(src / "enregistrement.wav", 12)
    elif case == "meme_seconde":
        _same_second_files(src)
    else:
        raise AssertionError(case)


@RUST
@pytest.mark.parametrize("case", [
    "mono16_court", "stereo16_long", "mono24_long", "stereo24_court",
    "minuit", "plusieurs_fichiers", "chunk_list_impair", "extensible_pcm24",
    "tronque_riff_reel", "tronque_riff_annonce",
    pytest.param("sans_horodatage", marks=RUST_021),
    pytest.param("meme_seconde", marks=RUST_021),
])
def test_python_and_rust_write_the_same_bytes(tmp_path, case):
    src = tmp_path / "src"
    _case_files(src, case)
    s_py = _run("python", src, tmp_path / "py")
    s_rs = _run("rust", src, tmp_path / "rs")
    py, rs = _outputs(tmp_path / "py"), _outputs(tmp_path / "rs")
    assert py and list(py) == list(rs)
    for name in py:
        assert py[name] == rs[name], name
    for key in ("n_source_wavs", "n_planned_segments", "written", "skipped",
                "errors", "discarded"):
        assert s_py[key] == s_rs[key], key


def test_midnight_names(tmp_path):
    src = tmp_path / "src"
    _case_files(src, "minuit")
    plans = te10.plan_file(next(src.glob("*.wav")), tmp_path / "out", 10, 5.0)
    prefix = "Car212097-2026-Pass1-Z1-SMU00001_"
    assert [p.dst.name for p in plans] == [
        prefix + "20251231_235957_000.wav",
        prefix + "20260101_000002_000.wav",
        prefix + "20260101_000007_000.wav",
    ]


# =========================================================================
# 41 (a) : seul le PCM entier est accepté
# =========================================================================

@pytest.mark.parametrize("engine", ENGINES_021)
@pytest.mark.parametrize("kind", ["flottant", "etendu_flottant"])
def test_float_wav_is_refused_with_text(tmp_path, engine, kind, capsys):
    src = tmp_path / "src"
    data = struct.pack("<f", 0.25) * (6 * SR)
    name = f"{STEM}.wav"
    if kind == "flottant":
        _riff(src / name, data, bits=32, tag=3)
    else:
        _riff(src / name, data, bits=32, sub=FLOAT_GUID)
    _pcm(src / "SMU00001_20260831_230000.wav", 1)     # un WAV valide à côté
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert stats["errors"] == 1
    assert stats["written"] == 1
    assert sorted(p.name for p in out.glob("*.wav")) == [
        "SMU00001_20260831_230000_000.wav"]
    err = capsys.readouterr().err
    assert name in err


# =========================================================================
# 41 (b) : WAV tronqué ou illisible, jamais d'exception qui arrête le lot
# =========================================================================

@pytest.mark.parametrize("case", ["tronque_riff_reel", "tronque_riff_annonce"])
def test_python_truncated_wav_keeps_present_samples(tmp_path, case):
    src = tmp_path / "src"
    _case_files(src, case)
    out = tmp_path / "out"
    stats = te10.process_folder(src, out, jobs=2, force_python=True)
    assert stats["errors"] == 0
    assert stats["n_planned_segments"] == stats["written"] == 2
    outs = sorted(out.glob("*.wav"))
    assert b"".join(_frames(p) for p in outs) == _samples(7 * SR * 2, 1)


@pytest.mark.parametrize("engine", ENGINES)
def test_unreadable_wavs_are_per_file_errors_with_text(tmp_path, engine,
                                                       capsys):
    src = tmp_path / "src"
    _pcm(src / "SMU00001_20260831_220000.wav", 1)
    (src / "SMU00001_20260831_220100.wav").write_bytes(b"")
    good = (src / "SMU00001_20260831_220000.wav").read_bytes()
    (src / "SMU00001_20260831_220200.wav").write_bytes(good[:30])
    stats = _run(engine, src, tmp_path / "out", jobs=2)
    assert stats["written"] == 1
    assert stats["errors"] == 2
    if engine == "python" or (_rust_version() or (0,)) >= (0, 2, 1):
        err = capsys.readouterr().err
        assert "SMU00001_20260831_220100.wav" in err
        assert "SMU00001_20260831_220200.wav" in err


def test_write_segment_reports_a_source_shorter_than_planned(tmp_path):
    src = tmp_path / "SMU00001_20260831_220000.wav"
    _pcm(src, 2)
    dst = tmp_path / "out" / "x_000.wav"
    plan = te10.SegmentPlan(src=src, dst=dst, start_frame=0,
                            n_frames=3 * SR, sr_te=SR // 10)
    status, msg = te10.write_segment(plan)
    assert status == "error"
    assert "x_000.wav" in msg and "plus court" in msg
    assert not dst.exists()
    assert not list(dst.parent.glob("*.tmp"))


def test_write_segment_never_raises_on_a_cut_header(tmp_path):
    src = tmp_path / "SMU00001_20260831_220000.wav"
    _pcm(src, 1)
    src.write_bytes(src.read_bytes()[:30])
    plan = te10.SegmentPlan(src=src, dst=tmp_path / "out" / "x_000.wav",
                            start_frame=0, n_frames=10, sr_te=SR // 10)
    status, msg = te10.write_segment(plan)
    assert status == "error"
    assert msg.strip().endswith(")") and "()" not in msg


# =========================================================================
# 41 (c) : nom sans horodatage, aucune tranche perdue
# =========================================================================

@pytest.mark.parametrize("engine", ENGINES_021)
def test_name_without_timestamp_keeps_every_tranche(tmp_path, engine):
    src = tmp_path / "src"
    _case_files(src, "sans_horodatage")
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert (stats["written"], stats["skipped"], stats["errors"]) == (3, 0, 0)
    names = ["enregistrement_000.wav", "enregistrement+5s_000.wav",
             "enregistrement+10s_000.wav"]
    assert sorted(p.name for p in out.glob("*")) == sorted(names)
    assert b"".join(_frames(out / n) for n in names) == _samples(12 * SR * 2, 1)


# =========================================================================
# 41 (d) : horodatage impossible dans le nom, refusé par les deux moteurs
# =========================================================================

@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("name, stamp", [
    ("SMU00001_20260230_220000.wav", "20260230_220000"),   # 30 février
    ("SMU00001_20260831_250000.wav", "20260831_250000"),   # 25 h
    ("SMU00001_20260831_225960.wav", "20260831_225960"),   # seconde 60
    ("SMU00001_00000831_220000.wav", "00000831_220000"),   # année 0
    ("SMU00001_99991231_235958.wav", "99991231_235958"),   # après 9999
    ("2026-02-30 20-29-05.wav", "2026-02-30 20-29-05"),    # Titley
])
def test_impossible_timestamp_is_refused_with_text(tmp_path, engine, name,
                                                   stamp, capsys):
    """Rust normalisait la date (30 février écrit 2 mars), Python refusait
    sans dire pourquoi, ou (Titley) écrivait des noms en ``+5s``."""
    src = tmp_path / "src"
    _pcm(src / name, 7)
    _pcm(src / "SMU00001_20260831_230000.wav", 1)
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert (stats["written"], stats["errors"]) == (1, 1)
    assert sorted(p.name for p in out.iterdir()) == [
        "SMU00001_20260831_230000_000.wav"]
    err = capsys.readouterr().err
    assert name in err
    assert f"horodatage impossible dans le nom : {stamp}" in err


@pytest.mark.parametrize("engine", ENGINES)
def test_titley_first_timestamp_is_the_one_shifted(tmp_path, engine):
    src = tmp_path / "src"
    _pcm(src / "2026-08-30 20-29-05 2026-09-01 01-00-00.wav", 7)
    out = tmp_path / "out"
    _run(engine, src, out)
    assert sorted(p.name for p in out.iterdir()) == [
        "2026-08-30 20-29-05 2026-09-01 01-00-00_000.wav",
        "2026-08-30 20-29-10 2026-09-01 01-00-00_000.wav"]


# =========================================================================
# 41 (e) : échantillons de 12 ou 20 bits, plus de 4 octets
# =========================================================================

@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("bits, nch", [(12, 1), (20, 2)])
def test_bits_not_multiple_of_8_fill_whole_bytes(tmp_path, engine, bits, nch):
    """La norme range chaque échantillon dans un nombre entier d'octets
    (12 bits dans 2, 20 dans 3). Rust comptait bits / 8 octets : tranches
    de 2,5 s pour 12 bits, échantillons décalés pour 20 bits."""
    width = (bits + 7) // 8
    src = tmp_path / "src"
    data = _samples(7 * SR * nch * width, 1)
    _riff(src / f"{STEM}.wav", data, nch=nch, bits=bits,
          block_align=nch * width)
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert (stats["written"], stats["errors"]) == (2, 0)
    outs = sorted(out.glob("*.wav"))
    for p in outs:
        with wave.open(str(p), "rb") as w:
            assert (w.getsampwidth(), w.getnchannels()) == (width, nch)
            assert w.getframerate() == SR // 10
    assert b"".join(_frames(p) for p in outs) == data


@RUST
@pytest.mark.parametrize("bits, nch", [(12, 1), (20, 2)])
def test_bits_not_multiple_of_8_same_bytes(tmp_path, bits, nch):
    width = (bits + 7) // 8
    src = tmp_path / "src"
    _riff(src / f"{STEM}.wav", _samples(7 * SR * nch * width, 1), nch=nch,
          bits=bits, block_align=nch * width)
    _run("python", src, tmp_path / "py")
    _run("rust", src, tmp_path / "rs")
    assert _outputs(tmp_path / "py") == _outputs(tmp_path / "rs")


@pytest.mark.parametrize("engine", ENGINES)
def test_samples_wider_than_4_bytes_are_refused(tmp_path, engine, capsys):
    """Python ne sait écrire que 1 à 4 octets : une erreur par tranche.
    Rust écrivait les tranches. Les deux refusent la source."""
    src = tmp_path / "src"
    _riff(src / f"{STEM}.wav", _samples(7 * SR * 8, 1), bits=64)
    _pcm(src / "SMU00001_20260831_230000.wav", 1)
    out = tmp_path / "out"
    stats = _run(engine, src, out)
    assert (stats["written"], stats["errors"]) == (1, 1)
    assert sorted(p.name for p in out.iterdir()) == [
        "SMU00001_20260831_230000_000.wav"]
    err = capsys.readouterr().err
    assert f"{STEM}.wav" in err and "échantillons de 8 octets" in err


# =========================================================================
# 42 : deux tranches au même nom
# =========================================================================

A_NAME = "SMU00001_20260831_220000.wav"
B_NAME = "SMU00001_20260831_220010.wav"


def _same_second_files(src: Path) -> tuple[bytes, bytes]:
    """A dure 10,4 s : sa dernière tranche (0,4 s) part à 22:00:10, la
    seconde où commence B. Les deux tranches s'appellent ..._220010_000."""
    a = _pcm(src / A_NAME, 10.4, seed=1)
    b = _pcm(src / B_NAME, 6, seed=2)
    return a, b


@pytest.mark.parametrize("engine", ENGINES_021)
@pytest.mark.parametrize("jobs", [1, 4])
def test_same_second_keeps_the_next_file_and_reports_the_rest(
        tmp_path, engine, jobs, capsys):
    src = tmp_path / "src"
    a, b = _same_second_files(src)
    out = tmp_path / "out"
    stats = _run(engine, src, out, jobs=jobs)
    assert stats["n_planned_segments"] == 4
    assert (stats["written"], stats["skipped"], stats["errors"]) == (4, 0, 0)
    assert stats["discarded"] == 1
    assert stats["discarded_s"] == pytest.approx(0.4)
    assert len(stats["warnings"]) == 1
    assert A_NAME in stats["warnings"][0] and B_NAME in stats["warnings"][0]
    assert sorted(p.name for p in out.iterdir()) == [
        "SMU00001_20260831_220000_000.wav", "SMU00001_20260831_220005_000.wav",
        "SMU00001_20260831_220010_000.wav", "SMU00001_20260831_220015_000.wav"]
    # La tranche gardée est le début complet de B, pas la fin de A.
    assert _frames(out / "SMU00001_20260831_220010_000.wav") == b[:5 * SR * 2]
    assert _frames(out / "SMU00001_20260831_220005_000.wav") == a[5 * SR * 2:10 * SR * 2]
    assert A_NAME in capsys.readouterr().out
    # Relance : rien d'écrasé, même bilan.
    before = _outputs(out)
    again = _run(engine, src, out, jobs=jobs)
    assert (again["written"], again["skipped"], again["discarded"]) == (0, 4, 1)
    assert _outputs(out) == before


@pytest.mark.parametrize("engine", ENGINES_021)
def test_same_second_dry_run_counts_what_will_be_written(tmp_path, engine):
    src = tmp_path / "src"
    _same_second_files(src)
    stats = _run(engine, src, tmp_path / "out", dry_run=True)
    assert stats["n_planned_segments"] == 4
    assert stats["discarded"] == 1
    assert not (tmp_path / "out").exists()


# =========================================================================
# Extension chargée construite depuis ce lib.rs
# =========================================================================

def _fnv1a_64(data: bytes) -> int:
    h = 0xcbf29ce484222325
    for byte in data:
        h ^= byte
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h


@pytest.mark.skipif(
    not te10.RUST_ENGINE or not hasattr(te10.chirotool_fast, "source_hash"),
    reason="extension Rust absente ou sans source_hash (avant 0.2.1)")
def test_loaded_extension_is_built_from_this_lib_rs():
    """Le n° de version n'a pas suivi tous les changements de lib.rs.
    L'empreinte porte sur les octets du fichier sur disque (lecture
    binaire : fins de ligne du checkout comprises, comme include_bytes!)."""
    lib = Path(te10.__file__).resolve().parent / "rust_ext" / "src" / "lib.rs"
    assert te10.chirotool_fast.source_hash() == _fnv1a_64(lib.read_bytes())


def test_prep_shows_discarded_slices_as_warnings(tmp_path, monkeypatch):
    """Une tranche écartée remonte dans les avertissements de Préparer : la
    fenêtre de suivi finit « avec avertissements », pas « Terminé »."""
    import pipeline
    import rename
    from datetime import datetime
    from naming import SessionMeta

    nuit = tmp_path / "nuit"
    nuit.mkdir()
    (nuit / "a.wav").write_bytes(b"")
    msg = "TE×10 : tranche de a.wav écartée (0.40 s d'enregistrement)"
    monkeypatch.setattr(rename, "rename_session",
                        lambda *a, **k: {"errors": [], "warnings": [],
                                         "final_session_path": str(nuit)})
    monkeypatch.setattr(te10, "process_folder",
                        lambda *a, **k: {"written": 1, "warnings": [msg]})
    meta = SessionMeta(date_debut=datetime(2026, 6, 1),
                       n_site_tadarida="212097", n_point_fixe="Z3",
                       n_passage=2, n_enregistreur=7, n_serie="SMU03126")
    out = pipeline.run_phase_prep(nuit, meta, dry_run=True, force=False)
    assert msg in (out.get("warnings") or [])
