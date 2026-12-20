"""
te10.py : remplacement local de Kaleidoscope (point fixe, TE×10).

Reproduit le comportement observé de Kaleidoscope Free sur nos enregistrements :

  1. Pour chaque WAV d'entrée, découpage en tranches de 5 secondes RAW maximum
     (= 50 secondes en temps étendu ×10). Les fichiers plus courts que 5 s raw
     sortent en un seul segment (durée préservée).
  2. Chaque tranche est écrite en tant que WAV indépendant. Le sample rate
     déclaré dans l'en-tête est divisé par le facteur TE (10 par défaut), les
     échantillons PCM sont recopiés tels quels (zéro perte).
  3. Le timestamp encodé dans le nom du fichier (YYYYMMDD_HHMMSS) est
     incrémenté de +5 secondes par tranche. Chaque sortie se voit ajouter le
     suffixe `_000` (comme Kaleidoscope), sauf si le nom source porte déjà
     ses millisecondes (`_YYYYMMDD_HHMMSS_mmm`, AudioMoth) : le nom n'a
     qu'un bloc de 3 chiffres (voir ``segment_stem``).

Usage :
    python te10.py <dossier_source> [<dossier_sortie>] [options]

Exemples :
    # Dossier source contenant des WAV bruts 384 kHz, sortie dans un
    # sous-dossier Data_k/ à côté :
    python te10.py \\
        "D:/Chiros/MonContrat/20250903_123456_Z1_Pass2/Data"

    # Comparer avec le Data_k déjà produit par Kaleidoscope, sans écrire :
    python te10.py \\
        "D:/Chiros/MonContrat/20250919_123456_Z1_Pass1" \\
        --dry-run --compare-with "D:/Chiros/MonContrat/Data_k/20250919_123456_Z1_Pass1"

Options :
    --factor N           facteur TE (défaut : 10)
    --segment-s N        durée de segment en secondes RAW (défaut : 5.0)
    --dry-run            n'écrit rien, affiche juste ce qui serait fait
    --compare-with DIR   compare le résultat prévu au contenu d'un dossier existant
    -j N                 parallélisme (défaut : nb_coeurs - 1, min 1)
    --overwrite          écrase les fichiers déjà présents dans la sortie
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import logging
import os
import re
import sys
import threading
import wave
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("te10")

# PyInstaller --windowed : sys.stdout peut être None (pas de console).
# On guard pour éviter AttributeError au démarrage du .exe.
if sys.stdout is not None and getattr(sys.stdout, "encoding", None):
    if sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            if sys.stderr is not None:
                sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass


# -- Backend Rust (optionnel) ------------------------------------------------
# Si le module chirotool_fast est installé (maturin develop / wheel), on
# l'utilise automatiquement. Sinon, fallback sur la version Python pure.
# Kill-switch de diagnostic : poser la variable d'environnement
# CHIROTOOL_NO_RUST=1 force le backend Python pur (utile pour isoler un crash
# natif de l'extension : si la préparation ne plante plus avec cette variable,
# le coupable est l'extension Rust et non un bug Python).
_NO_RUST = os.environ.get("CHIROTOOL_NO_RUST", "").strip().lower() in (
    "1", "true", "yes", "on")
# Version minimale : celle qui nomme les tranches comme ``segment_stem``
# (issue #22). Une extension plus ancienne écrirait ``…_mmm_000.wav`` : on
# ne la charge pas, TE×10 passe en Python.
RUST_MIN_VERSION = (0, 2, 2)


def _rust_usable(mod) -> bool:
    """Vrai si l'extension chargée a au moins ``RUST_MIN_VERSION``."""
    try:
        got = tuple(int(x) for x in
                    str(getattr(mod, "__version__", "")).split(".")[:3])
    except ValueError:
        return False
    return got >= RUST_MIN_VERSION


try:
    if _NO_RUST:
        raise ImportError("CHIROTOOL_NO_RUST")
    import chirotool_fast
    if not _rust_usable(chirotool_fast):
        log.warning("extension chirotool_fast %s trop ancienne (%s requise) : "
                    "TE×10 en Python",
                    getattr(chirotool_fast, "__version__", "?"),
                    ".".join(map(str, RUST_MIN_VERSION)))
        raise ImportError("chirotool_fast trop ancienne")
    RUST_ENGINE = True
    RUST_VERSION = getattr(chirotool_fast, "__version__", "?")
except ImportError:
    chirotool_fast = None
    RUST_ENGINE = False
    RUST_VERSION = None


TIMESTAMP_RE = re.compile(r"^(?P<prefix>.*_)(?P<date>\d{8})_(?P<time>\d{6})(?P<rest>.*)$")
# Titley Swift/Ranger : YYYY-MM-DD HH-MM-SS (espace ou underscore, ± n° en tête).
# Si le rename n'a pas encore tourné, TE×10 doit quand même incrémenter l'heure
# des tranches — sinon Rust/Python réécrivent le même nom et n'en gardent qu'une.
_TITLEY_STEM_RE = re.compile(
    r"^(?P<prefix>.*?)(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"
    r"(?P<sep>[ _])(?P<h>\d{2})(?P<tsep>[-:])(?P<mi>\d{2})(?P=tsep)(?P<s>\d{2})"
    r"(?P<rest>.*)$"
)


@dataclass
class SegmentPlan:
    """Description d'un segment à produire."""
    src: Path
    dst: Path
    start_frame: int            # indice du 1er échantillon (dans le WAV source)
    n_frames: int               # nombre d'échantillons à copier
    sr_te: int                  # sample rate à écrire dans l'en-tête de sortie
    index: int = 0              # rang de la tranche dans son fichier source
    sr: int = 0                 # sample rate de la source (durée écartée)
    frame_bytes: int = 0        # octets par échantillon, tous canaux


def _reframe_timestamp(name_stem: str, offset_seconds: int) -> str:
    """
    Ajoute `offset_seconds` au timestamp YYYYMMDD_HHMMSS encodé dans le stem.
    Exemple : ('Car..._20250919_200134', 5) -> 'Car..._20250919_200139'.
    Gère aussi les stems Titley ``YYYY-MM-DD HH-MM-SS``.

    Horodatage impossible (30 février, 25 h, seconde 60, année 0, au-delà
    de 9999) : ``ValueError``, la source est refusée. Le moteur Rust fait
    de même ; il écrivait avant une autre date (2 mars pour 30 février).
    """
    m = TIMESTAMP_RE.match(name_stem)
    if m is not None:
        try:
            dt = datetime.strptime(m.group("date") + m.group("time"),
                                   "%Y%m%d%H%M%S")
            dt = dt + timedelta(seconds=offset_seconds)
        except (ValueError, OverflowError):
            raise ValueError("horodatage impossible dans le nom : "
                             f'{m.group("date")}_{m.group("time")}') from None
        return f'{m.group("prefix")}{dt:%Y%m%d_%H%M%S}{m.group("rest")}'
    tm = _TITLEY_STEM_RE.match(name_stem)
    if tm is not None:
        try:
            dt = datetime(
                int(tm.group("y")), int(tm.group("m")), int(tm.group("d")),
                int(tm.group("h")), int(tm.group("mi")), int(tm.group("s")),
            )
            dt = dt + timedelta(seconds=offset_seconds)
        except (ValueError, OverflowError):
            raise ValueError(
                "horodatage impossible dans le nom : "
                f'{name_stem[tm.start("y"):tm.end("s")]}') from None
        tsep = tm.group("tsep")
        return (
            f'{tm.group("prefix")}{dt:%Y}-{dt:%m}-{dt:%d}'
            f'{tm.group("sep")}{dt:%H}{tsep}{dt:%M}{tsep}{dt:%S}'
            f'{tm.group("rest")}'
        )
    # Pas de timestamp détectable : on retourne tel quel + offset en suffixe
    return name_stem if offset_seconds == 0 else f"{name_stem}+{offset_seconds}s"


# Nom source terminé par ``_AAAAMMJJ_HHMMSS_mmm`` : millisecondes d'un
# AudioMoth (FAQ Vigie-Chiro : ``…_yyyymmdd_hhmmss_mmm.wav``). Chiffres
# ASCII seulement, comme le moteur Rust.
_MS_TAIL_RE = re.compile(r"_[0-9]{8}_[0-9]{6}_[0-9]{3}\Z")


def segment_stem(stem: str, offset_seconds: int) -> str:
    """Nom, sans extension, de la tranche qui commence ``offset_seconds``
    après le début du fichier source ``stem``.

    Un seul bloc de 3 chiffres après l'heure, comme dans le format de la
    FAQ Vigie-Chiro :

    - source terminée par ``_AAAAMMJJ_HHMMSS_mmm`` (millisecondes,
      AudioMoth) : heure décalée, ``mmm`` gardé, rien d'ajouté ;
    - sinon (Wildlife, Titley, nom sans horodatage) : ``_000`` ajouté,
      comme Kaleidoscope.

    Règle unique : TE×10 (``plan_file``), contrôle de couverture
    (``verify.verify_te10``) et reprise des nuits déjà préparées. Copie
    exacte dans l'extension Rust (``segment_stem`` de ``lib.rs``).
    """
    shifted = _reframe_timestamp(stem, offset_seconds)
    if _MS_TAIL_RE.search(stem):
        return shifted
    return f"{shifted}_000"


def _open_pcm(f) -> tuple[int, int, int, int, int]:
    """Lit l'en-tête d'un WAV ouvert en binaire, depuis le début.

    Retourne ``(sample_rate, n_frames_annoncées, canaux, octets_par_échantillon,
    position_des_échantillons)``. ``wave`` refuse tout ce qui n'est pas du
    PCM entier (flottant compris) et s'arrête juste après l'en-tête du
    chunk « data » : la position du fichier est alors celle des échantillons.
    """
    with wave.open(f, "rb") as w:
        return (w.getframerate(), w.getnframes(), w.getnchannels(),
                w.getsampwidth(), f.tell())


def _error_text(e: BaseException) -> str:
    """Texte d'une erreur, jamais vide (``EOFError()`` n'en a pas)."""
    if str(e):
        return str(e)
    if isinstance(e, EOFError):
        return "fichier vide ou en-tête coupé"
    return type(e).__name__


def plan_file(src: Path, out_dir: Path, factor: int, segment_s: float) -> list[SegmentPlan]:
    """Retourne la liste des segments à produire pour un fichier source."""
    with open(src, "rb") as f:
        sr, n_frames, nch, sw, data_offset = _open_pcm(f)
        # WAV tronqué (chunk data annoncé plus grand que le fichier) : seuls
        # les échantillons présents sont découpés, comme dans le moteur Rust.
        present = max(0, os.fstat(f.fileno()).st_size - data_offset)
    # ``wave`` lit plus de 4 octets par échantillon mais n'en écrit pas :
    # une erreur par tranche. Refus de la source, comme le moteur Rust.
    if sw > 4:
        raise wave.Error(
            f"échantillons de {sw} octets : 1 à 4 octets pris en charge")
    n_frames = min(n_frames, present // (nch * sw))
    if sr <= 0 or n_frames <= 0:
        return []

    sr_te = sr // factor
    frames_per_segment = int(round(segment_s * sr))   # en raw
    if frames_per_segment <= 0:
        frames_per_segment = n_frames

    plans: list[SegmentPlan] = []
    idx = 0
    start = 0
    while start < n_frames:
        take = min(frames_per_segment, n_frames - start)
        offset_s = idx * int(round(segment_s))
        dst = out_dir / f"{segment_stem(src.stem, offset_s)}.wav"
        plans.append(SegmentPlan(src=src, dst=dst, start_frame=start, n_frames=take,
                                 sr_te=sr_te, index=idx, sr=sr,
                                 frame_bytes=nch * sw))
        start += take
        idx += 1
    return plans


def drop_name_collisions(
        plans: list[SegmentPlan]) -> tuple[list[SegmentPlan], list[tuple]]:
    """Deux tranches au même nom : une seule est écrite, toujours la même.

    Cas réel : un fichier commence dans la seconde où part la dernière
    tranche (moins d'une seconde) du fichier précédent. Le nom revient à la
    tranche qui ouvre son fichier (rang le plus petit), puis, à rang égal,
    à celle du nom de source le plus petit. Noms comparés sans la casse
    (NTFS). Même règle dans l'extension Rust (``resolve_collisions``).

    Retourne ``(tranches gardées, écartées)`` ; chaque écartée est
    ``(nom de la tranche, source écartée, source gardée, secondes)``.
    """
    best: dict[str, SegmentPlan] = {}
    for p in plans:
        key = p.dst.name.lower()
        cur = best.get(key)
        if cur is None or (p.index, p.src.name) < (cur.index, cur.src.name):
            best[key] = p
    kept: list[SegmentPlan] = []
    dropped: list[tuple] = []
    for p in plans:
        win = best[p.dst.name.lower()]
        if win is p:
            kept.append(p)
        else:
            dropped.append((p.dst.name, p.src.name, win.src.name,
                            p.n_frames / p.sr if p.sr else 0.0))
    return kept, dropped


def _report_dropped(dropped: list[tuple]) -> list[str]:
    """Signale chaque tranche écartée (fenêtre de suivi et journal)."""
    msgs = [
        f"TE×10 : tranche de {src} écartée ({secs:.2f} s d'enregistrement), "
        f"son nom {name} est celui de la tranche gardée de {kept}."
        for name, src, kept, secs in dropped
    ]
    for msg in msgs:
        log.warning("te10: %s", msg)
        print(f"⚠  {msg}")
    return msgs


# Tranche d'une source à millisecondes écrite par les versions précédentes :
# ``…_AAAAMMJJ_HHMMSS_mmm_000.wav``, deux blocs de 3 chiffres (issue #22).
_LEGACY_MS_SLICE_RE = re.compile(r"_[0-9]{8}_[0-9]{6}_[0-9]{3}_000\.wav\Z",
                                 re.IGNORECASE)
# En-tête RIFF écrit par les deux moteurs (fmt de 16 octets, puis data).
_OUT_HEADER_BYTES = 44


def plan_legacy_ms_renames(src_dir: Path, out_dir: Path, factor: int = 10,
                           segment_s: float = 5.0) -> dict:
    """Tranches d'une nuit préparée avant l'issue #22, à renommer.

    Une source à millisecondes ``…_220001_451.wav`` donnait
    ``…_220001_451_000.wav`` ; elle donne maintenant ``…_220001_451.wav``
    (``segment_stem``). Les octets sont les mêmes : seul le nom change.

    Le nom d'abord, le disque ensuite : sans nom à double suffixe dans
    ``out_dir``, aucun fichier n'est ouvert. Sinon, seuls les en-têtes des
    sources à millisecondes sont lus, pour connaître leurs tranches.

    Ne renomme rien. Retourne un dict :

    - ``legacy`` : noms à double suffixe trouvés dans ``out_dir`` ;
    - ``renames`` : ``(ancien, nouveau)`` pour chaque ancien nom qui est
      exactement celui d'une tranche prévue, à la taille attendue ;
    - ``conflicts`` : textes de ce qui interdit de renommer (nom actuel
      déjà présent, taille différente).
    """
    out: dict = {"legacy": 0, "renames": [], "conflicts": []}
    present: dict[str, tuple[Path, int]] = {}
    try:
        with os.scandir(out_dir) as it:
            for e in it:
                if not e.name.lower().endswith(".wav"):
                    continue
                try:
                    if e.is_file():
                        present[e.name.lower()] = (Path(e.path), e.stat().st_size)
                except OSError:
                    continue
    except OSError:
        return out
    out["legacy"] = sum(1 for k in present if _LEGACY_MS_SLICE_RE.search(k))
    if not out["legacy"]:
        return out

    plans: list[SegmentPlan] = []
    for src in sorted(Path(src_dir).glob("*.wav")):
        if not _MS_TAIL_RE.search(src.stem):
            continue
        try:
            plans.extend(plan_file(src, Path(out_dir), factor, segment_s))
        except Exception:
            continue            # source illisible : TE×10 la signalera
    plans, _ = drop_name_collisions(plans)
    for p in plans:
        old = present.get(f"{p.dst.stem}_000.wav".lower())
        if old is None:
            continue
        old_path, size = old
        taken = present.get(p.dst.name.lower())
        if taken is not None:
            out["conflicts"].append(
                f"{old_path.name} et {taken[0].name} sont tous deux présents")
            continue
        expected = _OUT_HEADER_BYTES + p.n_frames * p.frame_bytes
        if size != expected:
            out["conflicts"].append(
                f"{old_path.name} : {size} octets, {expected} attendus")
            continue
        out["renames"].append((old_path, p.dst))
    return out


def apply_legacy_ms_renames(renames: list[tuple[Path, Path]]) -> tuple[int, str | None]:
    """Renomme ``(ancien, nouveau)`` dans l'ordre, sans jamais écraser.

    S'arrête au premier nom déjà pris ou à la première erreur disque.
    Retourne ``(nombre renommés, texte de l'arrêt ou None)``. Relancer
    reprend là où l'arrêt a eu lieu.
    """
    done = 0
    for old, new in renames:
        if new.exists():
            return done, f"{new.name} existe déjà, {old.name} n'est pas renommé"
        try:
            old.rename(new)
        except OSError as e:
            return done, f"{old.name} : {_error_text(e)}"
        done += 1
    return done, None


def write_segment(plan: SegmentPlan, overwrite: bool = False) -> tuple[str, str]:
    """Écrit un segment. Retourne ``(status, message)`` avec
    ``status`` ∈ {"written", "skipped", "error"}.

    NE LÈVE JAMAIS : toute erreur (fichier verrouillé par l'antivirus, disque
    plein, permission, source illisible ou tronquée…) est capturée et renvoyée
    comme ``"error"`` avec son texte, au lieu de faire échouer tout le lot. La
    lecture de la SOURCE est incluse dans le bloc protégé (un WAV source
    verrouillé ne doit pas tuer la session).
    """
    if plan.dst.exists() and not overwrite:
        return "skipped", f"SKIP (existe déjà) : {plan.dst.name}"

    # Écriture atomique : fichier temporaire puis renommage.
    tmp = plan.dst.with_suffix(plan.dst.suffix + ".tmp")
    try:
        plan.dst.parent.mkdir(parents=True, exist_ok=True)
        with open(plan.src, "rb") as f:
            _, _, nch, sw, data_offset = _open_pcm(f)
            frame_size = nch * sw
            # Octets lus dans le fichier, pas via ``wave`` : un chunk data
            # annoncé plus grand que le fichier levait un RuntimeError sans
            # texte. Même lecture que le moteur Rust.
            f.seek(data_offset + plan.start_frame * frame_size)
            frames = f.read(plan.n_frames * frame_size)
        if len(frames) != plan.n_frames * frame_size:
            raise wave.Error("source plus courte que prévu")
        with wave.open(str(tmp), "wb") as ww:
            ww.setnchannels(nch)
            ww.setsampwidth(sw)
            ww.setframerate(plan.sr_te)
            ww.writeframes(frames)
        tmp.replace(plan.dst)
    except Exception as e:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        return "error", f"ERREUR : {plan.dst.name} ({_error_text(e)})"
    return "written", f"OK : {plan.dst.name} ({plan.n_frames/plan.sr_te:.2f}s TE)"


def process_folder(
    src_dir: Path,
    out_dir: Path,
    factor: int = 10,
    segment_s: float = 5.0,
    jobs: int = 1,
    dry_run: bool = False,
    overwrite: bool = False,
    force_python: bool = False,
    progress=None,
) -> dict:
    """Traite un dossier entier.

    Si l'extension Rust ``chirotool_fast`` est installée et que ``force_python``
    est False, on utilise le backend Rust (environ 2 fois plus rapide sur
    disque NVMe local, sans gain sur disque USB). Sinon, fallback pur Python
    (fonctionne partout sans compilation).

    ``progress`` : callback ``(done, total, label)`` appelé à chaque segment
    traité. Le backend Rust n'expose pas (encore) de hook par segment, donc
    pour Rust on n'appelle progress qu'au début et à la fin. Le backend
    Python alimente progress à chaque segment écrit.
    """
    backend_name = "rust" if (RUST_ENGINE and not force_python) else "python"
    log.info("process_folder backend=%s src=%s out=%s jobs=%s",
             backend_name, src_dir, out_dir, jobs)

    # Backend Rust si disponible
    if RUST_ENGINE and not force_python:
        try:
            # Le moteur Rust est opaque (pas de hook par segment). Pour offrir une
            # VRAIE progression (sinon l'UI semble figée puis saute à 100 % d'un
            # coup), on procède en deux temps :
            #  1. pré-scan léger des en-têtes WAV → nombre de segments attendus ;
            #  2. un thread sonde le dossier de sortie pendant l'écriture Rust.
            total_expected = 0
            if progress is not None and not dry_run:
                try:
                    srcs = sorted(src_dir.glob("*.wav"))
                    n_src = max(1, len(srcs))
                    for i, s in enumerate(srcs):
                        try:
                            total_expected += len(
                                plan_file(s, out_dir, factor, segment_s))
                        except Exception:
                            pass
                        if i % 25 == 0:
                            progress(i, n_src, "Analyse des fichiers…")
                except Exception:
                    total_expected = 0

            stop_evt = threading.Event()
            if progress is not None and total_expected > 0 and not dry_run:
                def _monitor(total=total_expected):
                    while not stop_evt.wait(0.7):
                        try:
                            n = sum(1 for _ in out_dir.glob("*.wav"))
                            progress(min(n, total), total, "TE×10")
                        except Exception:
                            pass
                threading.Thread(target=_monitor, daemon=True).start()
            elif progress is not None:
                progress(0, 100, "TE×10 (Rust)")

            try:
                log.info("RUST process_folder START (%d segments attendus). "
                         "si aucune ligne 'DONE' ne suit, le crash est NATIF "
                         "(extension Rust)", total_expected)
                stats = chirotool_fast.process_folder(
                    src=str(src_dir), dst=str(out_dir),
                    factor=factor, segment_s=segment_s,
                    jobs=jobs, dry_run=dry_run, overwrite=overwrite,
                )
                log.info("RUST process_folder DONE written=%s errors=%s",
                         stats.get("written"), stats.get("errors"))
            finally:
                stop_evt.set()

            if progress is not None:
                t = total_expected or 100
                progress(t, t, "TE×10")
            # Extension 0.2.1 et suivantes : erreurs avec leur texte et
            # tranches écartées (absentes des versions plus anciennes).
            for msg in stats.get("error_details") or []:
                log.warning("te10: %s", msg)
                print(f"⚠  {msg}", file=sys.stderr)
            dropped = [tuple(d) for d in stats.get("discarded_details") or []]
            # Normalise les clés pour matcher l'API Python existante
            return {
                "src_dir": str(src_dir),
                "out_dir": str(out_dir),
                "n_source_wavs": stats.get("n_source_wavs", 0),
                "n_planned_segments": stats.get("n_planned_segments", 0),
                "factor": factor,
                "segment_s": segment_s,
                "dry_run": dry_run,
                "written": stats.get("written", 0),
                "skipped": stats.get("skipped", 0),
                "errors": stats.get("errors", 0),
                "discarded": len(dropped),
                "discarded_s": sum(d[3] for d in dropped),
                "warnings": _report_dropped(dropped),
                "elapsed_s": stats.get("elapsed_s", 0.0),
                "engine": "rust",
            }
        except Exception as e:
            # En cas d'erreur Rust → on tombe sur Python (ceinture + bretelles)
            log.warning("extension Rust a échoué (%s), fallback Python", e)
            print(f"⚠  extension Rust a échoué ({e}), fallback Python", file=sys.stderr)

    # Backend Python
    sources = sorted(src_dir.glob("*.wav"))
    if not sources:
        return {"error": f"Aucun WAV trouvé dans {src_dir}"}

    # Plan complet. Un WAV source illisible, verrouillé, vide ou à l'en-tête
    # coupé (wave.Error, OSError, EOFError…) ne doit PAS faire avorter toute
    # la session : on le signale avec son texte, on le compte comme erreur,
    # et on continue.
    all_plans: list[SegmentPlan] = []
    plan_errors = 0
    for src in sources:
        try:
            all_plans.extend(plan_file(src, out_dir, factor, segment_s))
        except Exception as e:
            plan_errors += 1
            detail = _error_text(e)
            log.warning("te10: source non planifiable %s (%s)", src.name, detail)
            print(f"⚠  source illisible (ignorée) : {src.name}  ({detail})",
                  file=sys.stderr)

    all_plans, dropped = drop_name_collisions(all_plans)
    stats = {
        "src_dir": str(src_dir),
        "out_dir": str(out_dir),
        "n_source_wavs": len(sources),
        "n_planned_segments": len(all_plans),
        "factor": factor,
        "segment_s": segment_s,
        "dry_run": dry_run,
        "written": 0,
        "skipped": 0,
        "errors": plan_errors,   # inclut les sources non planifiables
        "discarded": len(dropped),
        "discarded_s": sum(d[3] for d in dropped),
        "warnings": _report_dropped(dropped),
        "engine": "python",
    }

    if dry_run:
        return stats

    total = len(all_plans)
    done = [0]   # mutable closure-friendly counter
    label = "TE×10"
    _key = {"written": "written", "skipped": "skipped", "error": "errors"}

    def _tick():
        done[0] += 1
        if progress is not None and (done[0] % 5 == 0 or done[0] == total):
            try:
                progress(done[0], total, label)
            except Exception:
                pass

    def _tally(status: str, msg: str):
        stats[_key[status]] += 1
        if status == "error":
            log.warning("te10: %s", msg)
            print(f"⚠  {msg}", file=sys.stderr)

    if jobs > 1:
        with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
            futures = [ex.submit(write_segment, p, overwrite) for p in all_plans]
            for fut in cf.as_completed(futures):
                status, msg = fut.result()
                _tally(status, msg)
                _tick()
    else:
        for p in all_plans:
            status, msg = write_segment(p, overwrite)
            _tally(status, msg)
            _tick()

    return stats


def compare_with(planned: list[SegmentPlan], existing_dir: Path) -> dict:
    """Compare la liste prévue avec le contenu effectif d'un dossier existant
    (typiquement le Data_k/ sorti par Kaleidoscope). Vérifie juste les noms
    et les durées / sample rates."""
    existing = {p.name: p for p in existing_dir.glob("*.wav")}
    planned_names = {p.dst.name for p in planned}
    missing = sorted(planned_names - existing.keys())
    extra = sorted(set(existing.keys()) - planned_names)
    common = planned_names & existing.keys()

    durations_ok = 0
    durations_mismatch: list[tuple[str, float, float]] = []
    for name in sorted(common)[:50]:  # limité à 50 pour la vitesse
        p_plan = next(p for p in planned if p.dst.name == name)
        expected_dur = p_plan.n_frames / p_plan.sr_te
        try:
            with wave.open(str(existing[name]), "rb") as w:
                actual_dur = w.getnframes() / w.getframerate()
        except wave.Error:
            continue
        if abs(actual_dur - expected_dur) < 0.02:
            durations_ok += 1
        else:
            durations_mismatch.append((name, expected_dur, actual_dur))

    return {
        "planned": len(planned_names),
        "existing": len(existing),
        "common": len(common),
        "missing_in_existing": missing,
        "extra_in_existing": extra,
        "durations_checked": min(50, len(common)),
        "durations_ok": durations_ok,
        "durations_mismatch": durations_mismatch[:10],
    }


def main() -> int:
    import os
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", help="dossier contenant les WAV bruts")
    ap.add_argument("dst", nargs="?", help="dossier de sortie (défaut : ../Data_k/<nom-src>)")
    ap.add_argument("--factor", type=int, default=10)
    ap.add_argument("--segment-s", type=float, default=5.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--compare-with", dest="compare_with", default=None,
                    help="dossier existant (Data_k Kaleidoscope) pour comparaison")
    ap.add_argument("-j", "--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--force-python", action="store_true",
                    help="ne pas utiliser l'extension Rust (benchmark)")
    args = ap.parse_args()

    src = Path(args.src).resolve()
    if not src.is_dir():
        print(f"❌ dossier source introuvable : {src}", file=sys.stderr)
        return 2

    if args.dst:
        dst = Path(args.dst).resolve()
    else:
        # Par défaut : <parent>/Data_k/<nom-src>/
        dst = src.parent / "Data_k" / src.name

    backend = "Rust" if (RUST_ENGINE and not args.force_python) else "Python"
    print(f"Source : {src}")
    print(f"Sortie : {dst}   {'(dry-run)' if args.dry_run else ''}")
    print(f"Réglages : factor×{args.factor}, segments {args.segment_s}s raw")
    print(f"Backend : {backend}"
          + (f" (chirotool_fast v{RUST_VERSION})" if backend == "Rust" else ""))

    # Plan complet pour affichage / comparaison
    sources = sorted(src.glob("*.wav"))
    planned: list[SegmentPlan] = []
    for s in sources:
        try:
            planned.extend(plan_file(s, dst, args.factor, args.segment_s))
        except Exception as e:
            print(f"⚠  illisible : {s.name} ({_error_text(e)})", file=sys.stderr)

    print(f"\n{len(sources)} WAV source → {len(planned)} segments prévus "
          f"(ratio {len(planned)/max(1,len(sources)):.2f})")

    if args.compare_with:
        cmp_dir = Path(args.compare_with).resolve()
        if cmp_dir.is_dir():
            res = compare_with(planned, cmp_dir)
            print(f"\n=== Comparaison avec {cmp_dir} ===")
            print(f"  Prévus          : {res['planned']}")
            print(f"  Dans dossier ref: {res['existing']}")
            print(f"  Noms en commun  : {res['common']}")
            if res["missing_in_existing"]:
                print(f"  ❌ Manquants dans ref (notre script en produit en plus) : {len(res['missing_in_existing'])}")
                for n in res["missing_in_existing"][:5]:
                    print(f"      + {n}")
            if res["extra_in_existing"]:
                print(f"  ⚠ En plus dans ref (Kaleidoscope en produit en plus) : {len(res['extra_in_existing'])}")
                for n in res["extra_in_existing"][:5]:
                    print(f"      + {n}")
            print(f"  Durées vérifiées : {res['durations_checked']} / OK : {res['durations_ok']}")
            if res["durations_mismatch"]:
                print("  ⚠ Écarts de durée :")
                for name, exp, act in res["durations_mismatch"]:
                    print(f"      {name}  prévu={exp:.2f}s  réel={act:.2f}s")
        else:
            print(f"⚠  --compare-with : dossier introuvable : {cmp_dir}", file=sys.stderr)

    if args.dry_run:
        print("\n(dry-run : rien n'a été écrit)")
        return 0

    res = process_folder(src, dst, args.factor, args.segment_s, args.jobs,
                          False, args.overwrite, force_python=args.force_python)
    print(f"\nBackend utilisé : {res.get('engine', '?')}  ·  "
          f"elapsed : {res.get('elapsed_s', '?')}s")
    print(f"\nÉcrits : {res['written']}   Passés : {res['skipped']}   Erreurs : {res['errors']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
