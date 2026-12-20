"""
tests/test_te10_millisecondes.py : noms AudioMoth à millisecondes (issue #22).

Un AudioMoth expandé nomme ses fichiers ``AAAAMMJJ_HHMMSS_mmm.WAV``. Le
renommage garde ce bloc de 3 chiffres : ce sont des millisecondes, pas
le ``_000`` d'une tranche déjà expansée.

  - scan : un bloc ``_NNN`` ne vaut expansion que sans fréquence lue.
"""

from __future__ import annotations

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
# Scan
# =========================================================================

def _night(tmp_path: Path, stems: list[str], secs: float = 1) -> Path:
    nuit = tmp_path / "nuit"
    for i, stem in enumerate(stems):
        _pcm(nuit / f"{stem}.wav", secs, seed=i)
    return nuit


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
