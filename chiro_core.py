"""
chiro_core.py
-------------
Fonctions partagées pour le traitement des enregistrements chiroptères.

Rien de spécifique à la GUI ici, juste de la logique pure testable.
Zéro dépendance hors stdlib (on utilisera openpyxl ailleurs uniquement pour le Suivi).
"""

from __future__ import annotations

import contextvars
import csv
import os
import re
import wave
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path


# ---------------------------------------------------------------------------
# Regex de nommage
# ---------------------------------------------------------------------------

# Nom canonique Vigie-Chiro. Format officiel (FAQ §5) :
#   CarXXXXXX-AAAA-PassN-YY-0_yyyymmdd_hhmmss_mmm.wav
# En pratique les fichiers observés acceptent un bloc "extra" (n° série, micro, boîtier)
# avant le séparateur _yyyymmdd :
#   Car300371-2025-Pass1-Z6-SMU03252_20250919_191542.wav
#   Car340728-2014-Pass1-A1-VC4-1715-0_20200322_230545_354.wav
# Le bloc _mmm de la FAQ, ce sont les millisecondes (AudioMoth). Sur un nom
# sans millisecondes, TE×10 (comme Kaleidoscope) ajoute _000 à la même place :
# un seul bloc de 3 chiffres dans les deux cas (te10.segment_stem).
VIGIECHIRO_RE = re.compile(
    r"""^
    Car(?P<site>\d{6})              # 6 chiffres du carré (département = 2 premiers)
    -(?P<year>\d{4})                # année
    -Pass(?P<pass_num>\d+)          # numéro de passage
    -(?P<point>[A-Za-z]\d+)         # code du point (A1, C2, Z4, ...)
    (?:-(?P<extra>.+?))?            # bloc optionnel (série, micro, n° boîtier) - non greedy
    _(?P<date>\d{8})                # yyyymmdd
    _(?P<time>\d{6})                # hhmmss
    (?:_(?P<suffix>\d{3}))?         # millisecondes ou _000 de TE×10, optionnel
    \.(?P<ext>wav|w4v)$
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Nom "brut" Wildlife Acoustics (SM4/SMU/Song Meter) : SMU03126_20250903_194608.wav
RAW_RE = re.compile(
    r"""^
    (?P<serial>[A-Za-z0-9]+)
    _(?P<date>\d{8})
    _(?P<time>\d{6})
    (?:_(?P<suffix>\d{3}))?
    \.(?P<ext>wav|w4v)$
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Nom AudioMoth EXPANDÉ (après « Expand » via AudioMoth Config App ou
# CEREMA/TWAV_splitter) : date en tête, PAS de série, millisecondes en suffixe.
# Ex. : 20220721_033014_451.WAV, 20260615_212501.WAV
# La série n'y figure pas → fournie par l'utilisateur (wizard / parc matériel).
AUDIOMOTH_RE = re.compile(
    r"""^
    (?P<date>\d{8})
    _(?P<time>\d{6})
    (?:_(?P<suffix>\d{3}))?         # millisecondes (fichier expandé), optionnel
    \.(?P<ext>wav|w4v)$
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Nom AudioMoth BRUT "T.WAV" (déclenché, événements CONCATÉNÉS) : à REFUSER tant
# qu'il n'a pas été « expandé » (dé-concaténé + horodaté). Le traiter tel quel
# donnerait des horodatages faux. Ex. : 20260615_212501T.WAV
AUDIOMOTH_TWAV_RE = re.compile(
    r"^(?P<date>\d{8})_(?P<time>\d{6})T\.(?:wav)$",
    re.IGNORECASE,
)

# Titley Anabat Swift / Ranger (Insight), noms usine — issue #4 Mickaël 2026-08-27.
#   2026-08-21 20-45-29.wav
#   2026-08-21_20-45-29.wav
#   669178 2026-08-21 20-45-29.wav
#   669178_2026-08-21_20-45-29.wav
# Ce n'est pas un « format » WAV différent (PCM standard) : seul le NOM diffère
# de Wildlife / AudioMoth / Vigie-Chiro. Le n° d'enregistreur en préfixe n'est
# PAS une série Wildlife ; la série vient du wizard / parc matériel.
TITLEY_RE = re.compile(
    r"""^
    (?:(?P<device>[A-Za-z0-9]+)[ _])?
    (?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})
    [ _]
    (?P<h>\d{2})[-:](?P<mi>\d{2})[-:](?P<s>\d{2})
    (?:_(?P<suffix>\d{3}))?
    \.(?P<ext>wav|w4v)$
    """,
    re.IGNORECASE | re.VERBOSE,
)


def is_audiomoth_twav(name: str) -> bool:
    """True si le nom est un AudioMoth BRUT « T.WAV » (déclenché/concaténé), qui
    doit être « expandé » avant tout traitement."""
    return bool(AUDIOMOTH_TWAV_RE.match(name))


def classify_wav_name(name: str) -> str:
    """Retourne 'vigiechiro', 'raw', 'audiomoth_twav' ou 'unknown'.

    'raw' couvre Wildlife (SERIAL_date_time), AudioMoth EXPANDÉ (date_time_ms)
    et Titley Swift/Ranger (YYYY-MM-DD HH-MM-SS).
    'audiomoth_twav' = AudioMoth brut concaténé (à expandre d'abord).
    """
    if VIGIECHIRO_RE.match(name):
        return "vigiechiro"
    if RAW_RE.match(name) or AUDIOMOTH_RE.match(name) or TITLEY_RE.match(name):
        return "raw"
    if AUDIOMOTH_TWAV_RE.match(name):
        return "audiomoth_twav"
    return "unknown"


# ---------------------------------------------------------------------------
# Lecture WAV (header seulement, pas de décodage PCM)
# ---------------------------------------------------------------------------

@dataclass
class WavInfo:
    path: Path
    sample_rate: int
    n_frames: int
    n_channels: int
    sample_width: int  # bytes per sample
    duration_s: float

    @property
    def size_bytes(self) -> int:
        return self.path.stat().st_size


def read_wav_info(path: Path) -> WavInfo | None:
    """Lit l'en-tête WAV. None si fichier illisible."""
    try:
        with wave.open(str(path), "rb") as w:
            fr = w.getframerate()
            nf = w.getnframes()
            return WavInfo(
                path=path,
                sample_rate=fr,
                n_frames=nf,
                n_channels=w.getnchannels(),
                sample_width=w.getsampwidth(),
                duration_s=nf / fr if fr else 0.0,
            )
    except (wave.Error, OSError, EOFError):
        return None


# ---------------------------------------------------------------------------
# Summary.txt (Wildlife Acoustics SM4BAT etc.)
# ---------------------------------------------------------------------------

@dataclass
class SummaryInfo:
    path: Path
    start_dt: datetime | None = None
    end_dt: datetime | None = None
    n_lines: int = 0
    # (datetime, T°) de chaque ligne — pour extraire UNE nuit d'un Summary
    # cumulatif (carte SD non formatée). Non sérialisé dans SessionState.
    samples: list[tuple[datetime, float | None]] = field(default_factory=list)
    temp_start: float | None = None
    temp_end: float | None = None
    temp_min: float | None = None
    temp_max: float | None = None
    lat: float | None = None
    lon: float | None = None
    battery_start: float | None = None
    battery_end: float | None = None
    n_fs_files_total: int = 0


@dataclass
class TitleyLogInfo:
    path: Path
    device_model: str | None = None
    device_id: str | None = None
    rec_start: datetime | None = None
    rec_stop: datetime | None = None
    night_start_hm: str | None = None
    night_end_hm: str | None = None
    temp_start: float | None = None
    temp_end: float | None = None
    n_files: int = 0
    samples: list[tuple[datetime, float | None]] = field(default_factory=list)

    @property
    def start_dt(self) -> datetime | None:
        return self.rec_start

    @property
    def end_dt(self) -> datetime | None:
        return self.rec_stop


def parse_titley_log(path: Path) -> TitleyLogInfo | None:
    """Lit un log Titley Insight (heures locales, dernière fenêtre d'enregistrement)."""
    path = Path(path)
    try:
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as stream:
            rows = list(csv.reader(stream))
    except OSError:
        return None
    info = TitleyLogInfo(path)
    day = None
    # Le firmware peut émettre Recording start juste avant la première DATE.
    for row in rows:
        if len(row) >= 3 and row[1].strip() == "DATE":
            try:
                day = datetime.strptime(row[2].strip(), "%Y-%m-%d").date()
                break
            except ValueError:
                pass
    previous = None
    power_on = None
    schedule = None
    active = None
    pairs = []
    schedules = []
    temperatures = []
    files = []
    totals = []
    recognized = False
    for row in rows:
        if len(row) < 3:
            continue
        clock, event, value = (part.strip() for part in row[:3])
        if event == "DATE":
            try:
                day = datetime.strptime(value, "%Y-%m-%d").date()
                previous = None
            except ValueError:
                continue
        if event == "TIME":
            clock = value.split()[0] if value else clock
        try:
            time = datetime.strptime(clock, "%H:%M:%S").time()
        except ValueError:
            time = None
        dt = None
        if day is not None and time is not None:
            seconds = time.hour * 3600 + time.minute * 60 + time.second
            if previous is not None and previous - seconds > 12 * 3600:
                day += timedelta(days=1)
            previous = seconds
            dt = datetime.combine(day, time)
        if event == "POWER" and value == "on":
            power_on = dt
            schedule = None
        if event == "INFO":
            if value in ("Anabat Swift", "Anabat Ranger", "Anabat Scout"):
                info.device_model = value
                recognized = True
            if value.startswith("Device ID "):
                info.device_id = value[len("Device ID "):].strip()
            match = re.fullmatch(r"night mode start (\d{1,2}:\d{2}) end (\d{1,2}:\d{2})", value)
            if match and dt is not None:
                try:
                    start_time, end_time = [datetime.strptime(hm, "%H:%M").time() for hm in match.groups()]
                except ValueError:
                    continue
                start = datetime.combine(dt.date(), start_time)
                end = datetime.combine(dt.date(), end_time)
                if end <= start:
                    end += timedelta(days=1)
                    if dt.time() < end_time:
                        start -= timedelta(days=1)
                        end -= timedelta(days=1)
                candidate = (start, end, match.groups(), power_on)
                # Un night mode lu au stop décrit la nuit suivante, pas celle-ci.
                if schedule is None:
                    schedule = candidate
                    schedules.append(candidate)
                recognized = True
            if value == "Recording start" and dt is not None:
                active = (dt, schedule, power_on)
                recognized = True
            elif value == "Recording stop" and dt is not None and active:
                if dt >= active[0]:
                    pairs.append((active[0], dt, active[1], active[2]))
                active = None
        if event == "TEMP" and dt is not None:
            try:
                temperatures.append((dt, float(value)))
            except ValueError:
                pass
        if event == "FILE" and dt is not None:
            files.append(dt)
        if event == "SUMM" and dt is not None:
            match = re.fullmatch(r"Recorded (\d+) files", value)
            if match:
                totals.append((dt, int(match[1])))
    if not recognized:
        return None
    chosen_schedule = None
    if pairs:
        info.rec_start, info.rec_stop, chosen_schedule, power_on = pairs[-1]
    elif schedules:
        useful = [s for s in schedules if any(s[0] <= dt <= s[1] for dt in files)]
        chosen_schedule = max(useful, key=lambda s: s[1] - s[0]) if useful else schedules[-1]
        info.rec_start, info.rec_stop, _, power_on = chosen_schedule
    if chosen_schedule:
        info.night_start_hm, info.night_end_hm = chosen_schedule[2]
    if info.rec_start is not None and info.rec_stop is not None:
        lower = info.rec_start
        if power_on is not None and power_on.replace(second=0, microsecond=0) == lower.replace(second=0, microsecond=0):
            lower = power_on
        info.samples = [(dt, t) for dt, t in temperatures if lower <= dt <= info.rec_stop]
        if info.samples:
            info.temp_start = info.samples[0][1]
            info.temp_end = info.samples[-1][1]
        info.n_files = sum(info.rec_start <= dt <= info.rec_stop for dt in files)
        for dt, total in totals:
            if dt == info.rec_stop:
                info.n_files = total
    return info


def collect_wizard_prefill(session: Path, *,
                           n_enregistreur=None,
                           date_debut=None,
                           wav_names: list[str] | None = None,
                           allow_wav_listing: bool = True,
                           apply_cache: bool = True) -> dict:
    """Pré-remplissage du wizard participation, sans GUI.

    Ordre : log Titley (dates + T°) → Summary → WAV seulement si encore
    besoin. Une session Titley de 4000 WAV ne doit plus lister Data_k/
    juste pour ouvrir la fenêtre (issue #9). ``allow_wav_listing=False``
    saute aussi ce listing (envoi groupé). ``apply_cache=False`` laisse
    le log tel quel, sans les heures déjà saisies.

    ``date_debut`` (date de la méta, écrite à la préparation depuis les
    WAV) borne le Summary quand aucun WAV horodaté ne sert de référence :
    un Summary cumulatif (carte SD non formatée) ne donne que les lignes
    de cette nuit, sinon ni dates ni T°.
    """
    session = Path(session)
    pre: dict = {}

    log_path = find_titley_log(session)
    if log_path is None:
        sub = _find_raw_wav_subdir(session)
        if sub is not None:
            log_path = find_titley_log(sub)
    titley = parse_titley_log(log_path) if log_path else None
    if titley and titley.start_dt and titley.end_dt:
        pre["date_debut"] = titley.start_dt
        pre["date_fin"] = titley.end_dt
        pre["_dates_from_titley"] = True
        if titley.temp_start is not None:
            pre["temperature_debut"] = int(round(titley.temp_start))
        if titley.temp_end is not None:
            pre["temperature_fin"] = int(round(titley.temp_end))
        if titley.device_model:
            try:
                from vigiechiro_enums import DETECTEUR_ENREGISTREUR_TYPES
                allowed = titley.device_model in DETECTEUR_ENREGISTREUR_TYPES
            except Exception:
                allowed = True
            if allowed:
                pre["detecteur_enregistreur_type"] = titley.device_model

    s = None
    summ = find_summary_file(session)
    if summ is None:
        sub = _find_raw_wav_subdir(session)
        if sub is not None:
            summ = find_summary_file(sub)
    if summ is not None:
        s = parse_summary_txt(summ)
        if s:
            if "temperature_debut" not in pre and s.temp_start is not None:
                pre["temperature_debut"] = int(round(s.temp_start))
            if "temperature_fin" not in pre and s.temp_end is not None:
                pre["temperature_fin"] = int(round(s.temp_end))
            if not pre.get("_dates_from_titley"):
                if s.start_dt:
                    pre["date_debut"] = s.start_dt
                if s.end_dt:
                    pre["date_fin"] = s.end_dt

    if not pre.get("_dates_from_titley"):
        names = wav_names
        listed = False
        if names is None:
            # Pas de Titley : on liste, sauf envoi groupé. Si Titley était
            # là, on ne passe pas ici.
            if allow_wav_listing:
                names = list_session_wav_names(session)
                listed = True
            else:
                names = []
        from naming import wav_timestamp_range
        wav_min, wav_max = wav_timestamp_range(names or [])
        if should_prefer_wav_dates(s, wav_min) and wav_min:
            pre["date_debut"] = wav_min
            if wav_max:
                pre["date_fin"] = wav_max
            pre["_dates_from_wav"] = True
            t0, t1 = summary_temps_in_window(s, wav_min, wav_max)
            if t0 is not None:
                pre["temperature_debut"] = int(round(t0))
            elif not s:
                pre.pop("temperature_debut", None)
            if t1 is not None:
                pre["temperature_fin"] = int(round(t1))
            elif not s:
                pre.pop("temperature_fin", None)
        anchor = _as_dt(date_debut)
        if (s is not None and anchor is not None and wav_min is None
                and should_prefer_wav_dates(s, anchor)):
            # Pas de WAV horodaté pour juger (envoi groupé) : la date de la
            # méta borne le Summary. Un Summary du 10 au 25 juin ne doit
            # plus envoyer 10/06 19:00 pour des WAV du 24.
            for key in ("date_debut", "date_fin",
                        "temperature_debut", "temperature_fin"):
                pre.pop(key, None)
            n_start, n_end, n_t0, n_t1 = _summary_night_window(s, anchor)
            if n_start is not None:
                pre["date_debut"] = n_start
                pre["date_fin"] = n_end
            if n_t0 is not None:
                pre["temperature_debut"] = int(round(n_t0))
            if n_t1 is not None:
                pre["temperature_fin"] = int(round(n_t1))
            pre["_summary_night"] = _biological_night_day(anchor).isoformat()
        pre["_wav_listed"] = listed
    else:
        pre["_wav_listed"] = False

    used_materiels = False
    try:
        from materiels import find_by_id, load_materiels
        if n_enregistreur is not None:
            m = find_by_id(load_materiels(), n_enregistreur)
            if m is not None and not m.is_empty():
                used_materiels = True
                if m.modele:
                    pre["detecteur_enregistreur_type"] = m.modele
                if m.micro_modele:
                    pre["micro0_modele"] = m.micro_modele
                if m.hauteur_m is not None:
                    pre["micro0_hauteur"] = str(m.hauteur_m)
                if m.stereo and m.micro2_modele:
                    pre["stereo"] = True
                    pre["micro1_modele"] = m.micro2_modele
    except Exception:
        pass

    if (titley and titley.device_model
            and not pre.get("detecteur_enregistreur_type")):
        pre["detecteur_enregistreur_type"] = titley.device_model

    pre["_used_materiels"] = used_materiels
    pre["_auto_temperature_debut"] = pre.get("temperature_debut")
    pre["_auto_temperature_fin"] = pre.get("temperature_fin")
    pre["_auto_date_debut"] = pre.get("date_debut")
    pre["_auto_date_fin"] = pre.get("date_fin")

    if not apply_cache:
        return pre

    try:
        from manifest import Manifest
        mfest = Manifest.load(session)
    except Exception:
        mfest = None
    if mfest and mfest.meta:
        part_cached = mfest.meta.get("participation_payload") or {}
        wav_day = None
        if pre.get("_dates_from_wav") and pre.get("date_debut") is not None:
            try:
                wav_day = pre["date_debut"].date().isoformat()
            except Exception:
                wav_day = None
        elif pre.get("_summary_night"):
            # Même règle que pour les WAV : des dates en cache d'un autre
            # jour ne reviennent pas, sauf heures saisies.
            wav_day = pre["_summary_night"]
        overlay_participation_cache(pre, part_cached, wav_day=wav_day)
    return pre


def _biological_night_day(anchor: datetime):
    """Jour de la nuit (midi à midi suivant) qui contient ``anchor``.

    Minuit pile : seule la date est connue (Suivi, saisie), c'est la nuit
    de ce jour. Un premier WAV à 00:40 appartient à la nuit de la veille.
    """
    if (anchor.hour, anchor.minute, anchor.second, anchor.microsecond) == (
            0, 0, 0, 0):
        return anchor.date()
    return (anchor - timedelta(hours=12)).date()


def _summary_night_window(summary, anchor: datetime, *,
                          max_span_hours: float = 18.0):
    """``(début, fin, T° début, T° fin)`` du Summary pour la nuit d'``anchor``.

    Seules les lignes de cette nuit (midi à midi) comptent. Moins de deux
    lignes, ou plus de ``max_span_hours`` : quatre None, rien n'est inventé.
    """
    day = _biological_night_day(anchor)
    lo = datetime(day.year, day.month, day.day, 12, 0)
    hi = lo + timedelta(days=1)
    rows = sorted(
        ((dt, t) for dt, t in (getattr(summary, "samples", None) or [])
         if dt is not None and lo <= dt < hi),
        key=lambda row: row[0])
    if len(rows) < 2:
        return None, None, None, None
    start, end = rows[0][0], rows[-1][0]
    if end <= start or (end - start).total_seconds() / 3600.0 > max_span_hours:
        return None, None, None, None
    temps = [t for _dt, t in rows if t is not None]
    if not temps:
        return start, end, None, None
    return start, end, temps[0], temps[-1]


# Longueur maximale d'un chemin de fichier sous Windows sans chemins longs
# (MAX_PATH = 260, caractère nul final compris). Issue #21.
WINDOWS_PATH_LIMIT = 259


def windows_long_paths_enabled() -> bool:
    """True si Windows accepte les chemins de plus de 259 caractères.

    L'exe (PyInstaller) et python.exe les déclarent ; Windows ne les
    accepte que si ``LongPathsEnabled`` vaut 1 (registre ou stratégie de
    groupe). Hors Windows : toujours True.
    """
    import sys
    if sys.platform != "win32":
        return True
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            return int(winreg.QueryValueEx(key, "LongPathsEnabled")[0]) == 1
    except (OSError, ValueError, TypeError):
        return False


def prep_longest_path(session: Path, meta) -> int | None:
    """Longueur du plus long chemin que Préparer va écrire.

    Le fichier temporaire d'une tranche TE×10 dans ``Data_k`` du dossier
    renommé : ``<parent>/<nom canonique>/Data_k/<préfixe>_AAAAMMJJ_HHMMSS_mmm_000.wav.tmp``.
    Les millièmes sont comptés même si les WAV n'en ont pas (borne haute).
    None si la méta ne permet pas de construire les noms.
    """
    try:
        from naming import build_wav_name, canonical_session_dirname
        final = Path(session).parent / canonical_session_dirname(meta)
        name = build_wav_name(meta, datetime(2000, 1, 1), ms=0,
                              segment_suffix=0)
    except Exception:
        return None
    return len(str(final / "Data_k" / (name + ".tmp")))


def long_path_problem(session: Path, meta, *,
                      long_paths: bool | None = None) -> str | None:
    """Texte à afficher si Préparer va dépasser la limite de Windows.

    None si les chemins tiennent, ou si Windows accepte les chemins longs.
    """
    n = prep_longest_path(session, meta)
    if n is None or n <= WINDOWS_PATH_LIMIT:
        return None
    if long_paths is None:
        long_paths = windows_long_paths_enabled()
    if long_paths:
        return None
    return (f"chemin trop long pour Windows : une fois la nuit renommée, "
            f"les fichiers de Data_k auront jusqu'à {n} caractères, "
            f"Windows en accepte {WINDOWS_PATH_LIMIT} sur ce poste. La "
            f"préparation s'arrêterait en cours de route. Copiez la nuit "
            f"dans un dossier au chemin court (par exemple C:\\Chiros\\), "
            f"puis choisissez-le avec « Parcourir… ».")


def find_titley_log(folder: Path) -> Path | None:
    """Trouve un log Titley validé à la racine de session ou dans Data/."""
    folder = Path(folder)
    roots = [folder, folder / "Data"]
    if folder.name.lower().startswith("data"):
        roots.extend([folder.parent, folder.parent / "Data"])
    for root in dict.fromkeys(roots):
        if not root.is_dir():
            continue
        for path in sorted(root.iterdir()):
            # Nom d'abord : pas d'appel disque pour chaque WAV du dossier.
            if (path.name.lower().startswith("log")
                    and path.suffix.lower() == ".csv" and path.is_file()):
                if parse_titley_log(path) is not None:
                    return path
    return None


def build_participation_configuration(detecteur, n_serie=None, mic0=None,
                                      mic0_h=None, mic1=None, mic1_h=None) -> dict:
    """Champs configuration API, sans importer la GUI."""
    configuration = {"detecteur_enregistreur_type": detecteur}
    if n_serie:
        configuration["detecteur_enregistreur_serie"] = n_serie
    for index, model, height in ((0, mic0, mic0_h), (1, mic1, mic1_h)):
        if model:
            configuration[f"micro{index}_modele"] = model
        if height is not None:
            configuration[f"micro{index}_hauteur"] = str(height)
    return configuration


def temperatures_are_user_set(auto_debut, auto_fin, user_debut, user_fin) -> bool:
    """True si les T° saisies s'écartent du préremplissage auto (Summary / log)."""
    return user_debut != auto_debut or user_fin != auto_fin


_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_hhmm(raw: str) -> tuple[int, int] | None:
    """``(heure, minute)`` ou None si le champ est vide.

    Lève ``ValueError`` si le texte n'est pas une heure HH:MM.
    """
    text = (raw or "").strip()
    if not text:
        return None
    match = _HHMM_RE.fullmatch(text)
    if match is None:
        raise ValueError(text)
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ValueError(text)
    return hour, minute


def night_datetimes(day: datetime,
                    start_hm: tuple[int, int] | None,
                    end_hm: tuple[int, int] | None,
                    ) -> tuple[datetime | None, datetime | None]:
    """Combine le jour calendaire du formulaire avec deux HH:MM.

    Les deux vides : ``(None, None)``. Une seule des deux : ``ValueError``.
    Si la fin est avant ou égale au début, elle passe au lendemain
    (nuit biologique). N'invente pas 20:00.
    """
    if start_hm is None and end_hm is None:
        return None, None
    if start_hm is None or end_hm is None:
        raise ValueError("heure incomplète")
    start = day.replace(
        hour=start_hm[0], minute=start_hm[1], second=0, microsecond=0)
    end = day.replace(
        hour=end_hm[0], minute=end_hm[1], second=0, microsecond=0)
    if end <= start:
        end = end + timedelta(days=1)
    return start, end


def format_hhmm(value) -> str:
    """HH:MM d'un datetime ou d'un ISO. Chaîne vide si absent."""
    dt = _as_dt(value)
    if dt is None:
        return ""
    return f"{dt:%H:%M}"


def format_condition_span(date_debut, date_fin) -> str | None:
    """Ligne de lot si les deux horaires sont connus. None sinon."""
    deb = _as_dt(date_debut)
    fin = _as_dt(date_fin)
    if deb is None or fin is None:
        return None
    return f"conditions : début {deb:%Y-%m-%d %H:%M} fin {fin:%Y-%m-%d %H:%M}"


def recording_hours_from_wav_hint(pre: dict | None, hint: dict | None) -> dict | None:
    """Heures des WAV quand le Summary décrit une autre pose.

    None si le log Titley a déjà tranché, ou si les WAV ne sont pas
    la référence. Les deux bornes sont requises. Une T° n'est ajoutée
    que si le Summary en a une dans cette fenêtre.
    """
    if not isinstance(pre, dict) or not isinstance(hint, dict):
        return None
    if pre.get("_dates_from_titley") or not hint.get("prefer_wav"):
        return None
    wav_min = hint.get("wav_min")
    wav_max = hint.get("wav_max")
    if wav_min is None or wav_max is None:
        return None
    out: dict = {"date_debut": wav_min, "date_fin": wav_max}
    t0, t1 = summary_temps_in_window(
        hint.get("summary"), wav_min, wav_max)
    if t0 is not None:
        out["temperature_debut"] = int(round(t0))
    if t1 is not None:
        out["temperature_fin"] = int(round(t1))
    return out


def _as_int_temp(value):
    if value is None or value is False:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _as_dt(value):
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def hours_are_user_set(auto_debut, auto_fin, user_debut, user_fin) -> bool:
    """True si les HH:MM saisis s'écartent du préremplissage auto.

    Compare heure et minute. Les secondes du log Titley ne comptent pas
    comme une saisie.
    """
    return _hm(user_debut) != _hm(auto_debut) or _hm(user_fin) != _hm(auto_fin)


def _hm(value):
    dt = _as_dt(value)
    if dt is None:
        return None
    return (dt.hour, dt.minute)


def overlay_participation_cache(
    pre: dict,
    cached: dict | None,
    *,
    wav_day: str | None = None,
) -> dict:
    """Applique le cache wizard. Les T° forcées par l'utilisateur gagnent.

    Les horaires Titley / WAV restent prioritaires sur d'anciennes dates
    de cache, sauf si ``hours_user_set`` est vrai.
    """
    if not isinstance(cached, dict):
        return pre
    for k, v in cached.items():
        if k in ("_auto_temperature_debut", "_auto_temperature_fin"):
            continue
        if k in ("temperature_debut", "temperature_fin"):
            if cached.get("temperature_user_set"):
                if v is None:
                    pre.pop(k, None)
                else:
                    parsed = _as_int_temp(v)
                    if parsed is not None:
                        pre[k] = parsed
            continue
        if k == "temperature_user_set":
            pre[k] = bool(v)
            continue
        if v is None:
            continue
        if (pre.get("_dates_from_titley") and k in ("date_debut", "date_fin")
                and not cached.get("hours_user_set")):
            continue
        if k in ("date_debut", "date_fin") and isinstance(v, str):
            parsed_dt = _as_dt(v)
            if parsed_dt is None:
                continue
            v = parsed_dt
        if (k in ("date_debut", "date_fin") and wav_day
                and not cached.get("hours_user_set")):
            try:
                cached_day = v.date().isoformat() if hasattr(v, "date") else str(v)[:10]
            except Exception:
                cached_day = None
            if cached_day and cached_day != wav_day:
                continue
        pre[k] = v
    return pre


def coerce_participation_payload(raw: dict | None) -> dict:
    """Normalise wizard imbriqué ou cache manifest plat vers le contrat API.

    Sortie : ``date_debut`` / ``date_fin`` en datetime, ``meteo`` et
    ``configuration`` imbriqués (ou None).
    """
    if not isinstance(raw, dict) or not raw:
        return {}
    out = dict(raw)
    for k in ("date_debut", "date_fin"):
        out[k] = _as_dt(out.get(k))
    meteo = out.get("meteo")
    if not isinstance(meteo, dict):
        meteo = {}
        for k in ("temperature_debut", "temperature_fin"):
            t = _as_int_temp(out.get(k))
            if t is not None:
                meteo[k] = t
        for k in ("vent", "couverture"):
            if out.get(k):
                meteo[k] = out[k]
        out["meteo"] = meteo or None
    else:
        clean = dict(meteo)
        for k in ("temperature_debut", "temperature_fin"):
            if k not in clean:
                continue
            t = _as_int_temp(clean.get(k))
            if t is None:
                clean.pop(k, None)
            else:
                clean[k] = t
        out["meteo"] = clean or None
    config = out.get("configuration")
    if not isinstance(config, dict):
        det = out.get("detecteur_enregistreur_type")
        if det:
            out["configuration"] = build_participation_configuration(
                det,
                out.get("detecteur_enregistreur_serie"),
                out.get("micro0_modele") or None,
                out.get("micro0_hauteur"),
                out.get("micro1_modele") or None,
                out.get("micro1_hauteur"),
            )
        else:
            out["configuration"] = None
    else:
        # Copie : deux nuits ne partagent pas le même dictionnaire.
        config = dict(config)
        if out.get("detecteur_enregistreur_serie") and not config.get(
                "detecteur_enregistreur_serie"):
            config["detecteur_enregistreur_serie"] = out[
                "detecteur_enregistreur_serie"]
        out["configuration"] = config
    return out


def recording_conditions_for_upload(session: Path, n_enregistreur=None) -> dict:
    """Conditions de cette session pour l'envoi groupé.

    Relit le manifest à chaque appel. Aucune valeur n'est gardée
    d'une nuit sur l'autre. La date de la méta borne un Summary qui
    couvre plusieurs nuits. Le n° de série de la méta part, comme dans
    le formulaire et Vérifier / Réparer.
    """
    try:
        from manifest import Manifest
        m = Manifest.load(Path(session))
        meta = (m.meta if m else {}) or {}
    except Exception:
        meta = {}
    pre = collect_wizard_prefill(
        session,
        n_enregistreur=n_enregistreur,
        date_debut=_as_dt(meta.get("date_debut")),
        allow_wav_listing=False,
    )
    out = coerce_participation_payload(pre)
    serie = meta.get("n_serie")
    cfg = out.get("configuration") if isinstance(
        out.get("configuration"), dict) else {}
    if serie and not cfg.get("detecteur_enregistreur_serie"):
        cfg = dict(cfg)
        cfg["detecteur_enregistreur_serie"] = str(serie)
        out["configuration"] = cfg
    return out


def build_conditions_payload(
    existing: dict | None,
    *,
    date_debut: datetime | None,
    date_fin: datetime | None,
    temperature_debut: int | None,
    temperature_fin: int | None,
    vent: str | None,
    couverture: str | None,
    temperature_user_set: bool,
    hours_user_set: bool,
    had_saved: bool,
) -> dict | None:
    """Fusionne les conditions dans le cache manifest.

    None : premier passage, rien à écrire (ne pas effacer un cache absent).
    ``{}`` : l'utilisateur a vidé des conditions qui étaient seules dans
    le cache. Le matériel et le commentaire déjà enregistrés restent.
    Les heures vides ne sont pas remplacées par 20:00.
    """
    has_conditions = any((
        date_debut is not None,
        date_fin is not None,
        temperature_debut is not None,
        temperature_fin is not None,
        vent,
        couverture,
        temperature_user_set,
        hours_user_set,
    ))
    if not has_conditions and not had_saved:
        return None
    base = dict(existing) if isinstance(existing, dict) else {}
    for key in (
        "date_debut", "date_fin",
        "temperature_debut", "temperature_fin",
        "vent", "couverture",
        "temperature_user_set", "hours_user_set",
    ):
        base.pop(key, None)
    if not has_conditions:
        return base
    if date_debut is not None:
        base["date_debut"] = date_debut.isoformat()
    if date_fin is not None:
        base["date_fin"] = date_fin.isoformat()
    if temperature_user_set:
        base["temperature_debut"] = temperature_debut
        base["temperature_fin"] = temperature_fin
    else:
        if temperature_debut is not None:
            base["temperature_debut"] = temperature_debut
        if temperature_fin is not None:
            base["temperature_fin"] = temperature_fin
    if vent:
        base["vent"] = vent
    if couverture:
        base["couverture"] = couverture
    base["temperature_user_set"] = bool(temperature_user_set)
    base["hours_user_set"] = bool(hours_user_set)
    return base


def _field_blank(value) -> bool:
    return value is None or value == "" or value == {} or value == []


def _dt_key(value):
    dt = _as_dt(value)
    if dt is None and isinstance(value, str):
        for fmt in ("%a, %d %b %Y %H:%M:%S GMT", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    return (dt.year, dt.month, dt.day, dt.hour, dt.minute)


def _parse_participation_dt(value):
    if value is None or isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    parsed = _as_dt(value.replace("Z", "+00:00") if "Z" in value else value)
    if parsed is not None:
        return parsed
    for fmt in ("%a, %d %b %Y %H:%M:%S GMT", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def server_fields_from_participation(raw: dict | None) -> dict:
    """Extrait dates / meteo / configuration d'une participation API brute."""
    raw = raw if isinstance(raw, dict) else {}
    meteo = raw.get("meteo") if isinstance(raw.get("meteo"), dict) else {}
    config = raw.get("configuration") if isinstance(raw.get("configuration"), dict) else {}
    return {
        "date_debut": _parse_participation_dt(raw.get("date_debut")),
        "date_fin": _parse_participation_dt(raw.get("date_fin")),
        "meteo": dict(meteo),
        "configuration": dict(config),
    }


def collect_local_participation_fields(session: Path) -> dict:
    """Assemble le payload local (cache wizard, log Titley, série, parc)."""
    session = Path(session)
    try:
        from manifest import Manifest
        m = Manifest.load(session)
    except Exception:
        m = None
    meta = (m.meta if m else {}) or {}
    cached = meta.get("participation_payload")
    cached = cached if isinstance(cached, dict) else {}
    user_set = bool(cached.get("temperature_user_set"))
    hours_user = bool(cached.get("hours_user_set"))
    pp = coerce_participation_payload(cached)
    pp["_temperature_user_set"] = user_set
    pp["_hours_user_set"] = hours_user

    cfg = dict(pp.get("configuration") or {})
    serie = cfg.get("detecteur_enregistreur_serie") or meta.get("n_serie")
    if serie:
        cfg["detecteur_enregistreur_serie"] = str(serie)
        pp["configuration"] = cfg

    log_path = find_titley_log(session)
    titley = parse_titley_log(log_path) if log_path else None
    if titley:
        if titley.rec_start and not hours_user:
            pp["date_debut"] = titley.rec_start
            pp["date_fin"] = titley.rec_stop
            pp["_from_titley_dates"] = True
        if not user_set:
            meteo = dict(pp.get("meteo") or {})
            if titley.temp_start is not None:
                meteo["temperature_debut"] = int(round(titley.temp_start))
            if titley.temp_end is not None:
                meteo["temperature_fin"] = int(round(titley.temp_end))
            pp["meteo"] = meteo or None
            pp["_from_titley_temps"] = True
        model = (titley.device_model or "").strip()
        if model and not cfg.get("detecteur_enregistreur_type"):
            try:
                from vigiechiro_enums import DETECTEUR_ENREGISTREUR_TYPES
                allowed = model in DETECTEUR_ENREGISTREUR_TYPES
            except Exception:
                allowed = True
            if allowed:
                cfg["detecteur_enregistreur_type"] = model
                pp["configuration"] = cfg

    n_enr = meta.get("n_enregistreur")
    if n_enr is not None:
        try:
            from materiels import find_by_id, load_materiels
            mat = find_by_id(load_materiels(), int(n_enr))
        except Exception:
            mat = None
        if mat is not None and not mat.is_empty():
            cfg = dict(pp.get("configuration") or {})
            if mat.modele and not cfg.get("detecteur_enregistreur_type"):
                cfg["detecteur_enregistreur_type"] = mat.modele
            if mat.micro_modele and not cfg.get("micro0_modele"):
                cfg["micro0_modele"] = mat.micro_modele
            if mat.hauteur_m is not None and cfg.get("micro0_hauteur") in (None, ""):
                cfg["micro0_hauteur"] = str(mat.hauteur_m)
            if mat.serie_enr and not cfg.get("detecteur_enregistreur_serie"):
                cfg["detecteur_enregistreur_serie"] = mat.serie_enr
            pp["configuration"] = cfg or None
    return pp


def diff_participation_update(
    server: dict | None,
    local: dict | None,
    *,
    only_changes: list[str] | None = None,
) -> dict:
    """Champs à PATCH : absents serveur, T° forcées, dates Titley, série.

    Ne remplace pas une T° / un type déjà saisis sur le portail, sauf T°
    marquées ``_temperature_user_set``. Les dates Titley (Recording start/stop)
    corrigent un 1er WAV si elles diffèrent. Nested meteo/configuration
    fusionnés avec le serveur (Eve remplace le sous-document entier).
    """
    server = server if isinstance(server, dict) else {}
    local = local if isinstance(local, dict) else {}
    changes: list[str] = []
    out: dict = {}
    user_set = bool(local.get("_temperature_user_set"))
    from_titley = bool(local.get("_from_titley_dates"))
    allowed = set(only_changes) if only_changes is not None else None

    ld = local.get("date_debut")
    lf = local.get("date_fin")
    sd = server.get("date_debut")
    sf = server.get("date_fin")
    if ld and (
        _field_blank(sd)
        or (from_titley and (_dt_key(ld) != _dt_key(sd) or _dt_key(lf) != _dt_key(sf)))
    ) and (allowed is None or "horaires d'enregistrement" in allowed):
        out["date_debut"] = ld
        if lf:
            out["date_fin"] = lf
        changes.append("horaires d'enregistrement")

    sm = server.get("meteo") if isinstance(server.get("meteo"), dict) else {}
    lm = local.get("meteo") if isinstance(local.get("meteo"), dict) else {}
    meteo_overlay: dict = {}
    labels = {
        "temperature_debut": "T° début",
        "temperature_fin": "T° fin",
        "vent": "vent",
        "couverture": "couverture",
    }
    for k in ("temperature_debut", "temperature_fin", "vent", "couverture"):
        lv, sv = lm.get(k), sm.get(k)
        if _field_blank(lv):
            continue
        if allowed is not None and labels[k] not in allowed:
            continue
        if k.startswith("temperature_"):
            lv = _as_int_temp(lv)
            sv = _as_int_temp(sv) if not _field_blank(sv) else None
        if _field_blank(sv) or (k.startswith("temperature_") and user_set and lv != sv):
            meteo_overlay[k] = lv
            changes.append(labels[k])
    if meteo_overlay:
        merged = dict(sm)
        merged.update(meteo_overlay)
        out["meteo"] = merged

    sc = server.get("configuration") if isinstance(server.get("configuration"), dict) else {}
    lc = local.get("configuration") if isinstance(local.get("configuration"), dict) else {}
    cfg_overlay: dict = {}
    cfg_labels = {
        "detecteur_enregistreur_type": "type d'enregistreur",
        "detecteur_enregistreur_serie": "n° de série",
        "micro0_modele": "micro",
        "micro0_hauteur": "hauteur micro",
        "micro1_modele": "micro droit",
        "micro1_hauteur": "hauteur micro droit",
    }
    for k, label in cfg_labels.items():
        lv, sv = lc.get(k), sc.get(k)
        if _field_blank(lv):
            continue
        if allowed is not None and label not in allowed:
            continue
        lv_s, sv_s = str(lv).strip(), ("" if _field_blank(sv) else str(sv).strip())
        missing = _field_blank(sv)
        serial_diff = k == "detecteur_enregistreur_serie" and sv_s and lv_s != sv_s
        if missing or serial_diff:
            cfg_overlay[k] = lv
            changes.append(label)
    if cfg_overlay:
        merged_c = dict(sc)
        merged_c.update(cfg_overlay)
        out["configuration"] = merged_c

    if changes:
        out["changes"] = changes
    return out


def _parse_summary_dt(date_s: str, time_s: str) -> datetime | None:
    # Format "2025-Sep-03", "19:46:00"
    for fmt in ("%Y-%b-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(f"{date_s} {time_s}", fmt)
        except ValueError:
            continue
    return None


def parse_summary_txt(path: Path) -> SummaryInfo | None:
    """
    Parse un fichier SMxxxxx_Summary.txt (Wildlife Acoustics).
    Colonnes attendues : DATE,TIME,LAT,NS,LON,EW,POWER(V),TEMP(C),#FSFILES,#ZCFILES,#SCRUBBED
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return None
    if len(lines) < 2:
        return None

    header = [h.strip() for h in lines[0].split(",")]
    try:
        idx = {
            "date": header.index("DATE"),
            "time": header.index("TIME"),
            "lat": header.index("LAT"),
            "ns": header.index("NS"),
            "lon": header.index("LON"),
            "ew": header.index("EW"),
            "power": header.index("POWER(V)"),
            "temp": header.index("TEMP(C)"),
            "fs": header.index("#FSFILES"),
        }
    except ValueError:
        return None

    info = SummaryInfo(path=path)
    temps: list[float] = []
    first = last = None
    fs_total = 0
    for ln in lines[1:]:
        cols = [c.strip() for c in ln.split(",")]
        if len(cols) < max(idx.values()) + 1:
            continue
        dt = _parse_summary_dt(cols[idx["date"]], cols[idx["time"]])
        try:
            t = float(cols[idx["temp"]])
            temps.append(t)
        except ValueError:
            t = None
        try:
            bat = float(cols[idx["power"]])
        except ValueError:
            bat = None
        try:
            fs_total += int(cols[idx["fs"]])
        except ValueError:
            pass
        if first is None:
            first = (dt, t, bat, cols[idx["lat"]], cols[idx["lon"]])
        last = (dt, t, bat)
        if dt is not None:
            info.samples.append((dt, t))
        info.n_lines += 1

    if first:
        info.start_dt = first[0]
        info.temp_start = first[1]
        info.battery_start = first[2]
        try:
            info.lat = float(first[3])
        except ValueError:
            pass
        try:
            info.lon = float(first[4])
        except ValueError:
            pass
    if last:
        info.end_dt = last[0]
        info.temp_end = last[1]
        info.battery_end = last[2]
    if temps:
        info.temp_min = min(temps)
        info.temp_max = max(temps)
    info.n_fs_files_total = fs_total
    return info


def should_prefer_wav_dates(
    summary: SummaryInfo | None,
    wav_min: datetime | None,
    *,
    max_span_hours: float = 18.0,
) -> bool:
    """True si les dates de participation / dossier doivent venir des WAV.

    Les WAV du dossier sont la vérité. Un Summary SM4 peut couvrir plus que
    cette nuit : carte SD non formatée entre deux poses (l'ancienne nuit
    reste, la nouvelle s'ajoute), ou copie locale incomplète.

    - pas de WAV horodaté → False (on garde le Summary) ;
    - pas de Summary mais des WAV → True ;
    - jour calendaire WAV ≠ jour de début Summary → True ;
    - Summary plus long qu'une nuit (défaut 18 h) → True.
    """
    if wav_min is None:
        return False
    if summary is None or summary.start_dt is None:
        return True
    if wav_min.date() != summary.start_dt.date():
        return True
    if summary.end_dt is not None:
        span_h = (summary.end_dt - summary.start_dt).total_seconds() / 3600.0
        if span_h > max_span_hours:
            return True
    return False


def _fmt_short_dt(dt: datetime | None) -> str:
    return dt.strftime("%d/%m %H:%M") if dt is not None else "?"


def summary_vs_wav_warning(
    summary: SummaryInfo | None,
    wav_min: datetime | None,
    wav_max: datetime | None = None,
) -> str | None:
    """Message utilisateur si le Summary ne décrit pas les WAV du dossier.

    None si rien à signaler (pas de Summary, pas de WAV, ou même nuit).
    """
    if summary is None or summary.start_dt is None or wav_min is None:
        return None
    if not should_prefer_wav_dates(summary, wav_min):
        return None
    wav_end = wav_max or wav_min
    return (
        f"Le Summary.txt ({_fmt_short_dt(summary.start_dt)} → "
        f"{_fmt_short_dt(summary.end_dt)}) ne correspond pas aux WAV du "
        f"dossier ({_fmt_short_dt(wav_min)} → {_fmt_short_dt(wav_end)}).\n\n"
        "Les fichiers WAV font foi. Cause fréquente : carte SD non formatée "
        "entre deux nuits : le Summary accumule l'ancienne pose.\n\n"
        "La date retenue est celle des WAV. Vérifiez les températures "
        "(le Summary peut mélanger plusieurs nuits)."
    )


def summary_temps_in_window(
    summary: SummaryInfo | None,
    t0: datetime | None,
    t1: datetime | None,
) -> tuple[float | None, float | None]:
    """T° début/fin des lignes Summary dans [t0, t1]. (None, None) si rien."""
    if summary is None or t0 is None or t1 is None:
        return None, None
    lo, hi = (t0, t1) if t0 <= t1 else (t1, t0)
    temps = [
        t for dt, t in (summary.samples or [])
        if dt is not None and lo <= dt <= hi and t is not None
    ]
    if not temps:
        return None, None
    return temps[0], temps[-1]


def list_session_wav_names(session: Path) -> list[str]:
    """Noms WAV de la session (Data_k après TE×10, sinon Data/ ou racine)."""
    session = Path(session)
    dirs: list[Path] = []
    dk = session / "Data_k"
    if dk.is_dir():
        dirs.append(dk)
    if _dir_has_wavs(session):
        dirs.append(session)
    sub = _find_raw_wav_subdir(session)
    if sub is not None and sub not in dirs:
        dirs.append(sub)
    names: list[str] = []
    seen: set[str] = set()
    for d in dirs:
        try:
            for p in d.iterdir():
                if (p.suffix.lower() == ".wav" and p.name not in seen
                        and p.is_file()):
                    seen.add(p.name)
                    names.append(p.name)
        except OSError:
            continue
    return names


# ---------------------------------------------------------------------------
# Session : état détecté d'un dossier d'enregistrement
# ---------------------------------------------------------------------------

@dataclass
class SessionState:
    path: Path
    name: str                       # nom du dossier
    campaign: str                   # dossier parent (= projet/campagne)
    n_wav: int = 0
    n_w4v: int = 0                  # fichiers compressés Wildlife Acoustics
    n_wav_vigiechiro: int = 0       # fichiers déjà préfixés Car...
    n_wav_raw: int = 0              # fichiers nommés SMUxxxxx_date_time.wav
    n_wav_unknown: int = 0
    n_wav_with_000_suffix: int = 0  # bloc _NNN : tranche Kaleidoscope ou millisecondes
    total_bytes: int = 0

    # Détection TE
    sr_samples: list[int] = field(default_factory=list)
    looks_time_expanded: bool | None = None

    # Fichiers annexes
    has_summary_txt: bool = False
    summary: SummaryInfo | None = None
    has_observations_xlsx: bool = False
    observations_paths: list[Path] = field(default_factory=list)
    has_stats_snapshot: bool = False  # _stats_before_cleanup.json
    has_data_k_mirror: bool = False   # dossier Data_k/ sibling ou sous-dossier

    # Drapeaux pipeline
    flag_renamed: bool = False
    flag_te10_done: bool = False
    flag_uploaded_hint: bool = False   # heuristique, pas fiable à 100%
    flag_analyzed: bool = False
    flag_cleaned: bool = False
    # Détection d'état incomplet : participation créée côté serveur mais
    # xlsx pas encore récupéré → soit Tadarida en cours, soit upload
    # interrompu. Dans les deux cas, l'utilisateur peut relancer "Upload +
    # Tadarida" pour reprendre. Affiché en sidebar via un glyph dédié.
    flag_pending_fetch: bool = False
    # Préparer coupé pendant l'expansion (PC éteint, ChiroTool fermé) : la
    # dernière action te10 du manifest est restée « en cours ». Data_k est
    # alors partiel : étape suivante Préparer, Upload refusé.
    flag_te10_interrupted: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["path"] = str(self.path)
        d["observations_paths"] = [str(p) for p in self.observations_paths]
        if self.summary:
            d["summary"] = {
                "path": str(self.summary.path),
                "start_dt": self.summary.start_dt.isoformat() if self.summary.start_dt else None,
                "end_dt": self.summary.end_dt.isoformat() if self.summary.end_dt else None,
                "n_lines": self.summary.n_lines,
                "temp_start": self.summary.temp_start,
                "temp_end": self.summary.temp_end,
                "temp_min": self.summary.temp_min,
                "temp_max": self.summary.temp_max,
                "lat": self.summary.lat,
                "lon": self.summary.lon,
                "battery_start": self.summary.battery_start,
                "battery_end": self.summary.battery_end,
                "n_fs_files_total": self.summary.n_fs_files_total,
            }
        return d


# Statut de l'action te10 écrite dans le manifest juste avant l'expansion,
# remplacé par le statut final à la fin. Resté tel quel : expansion coupée.
TE10_IN_PROGRESS = "in_progress"


def te10_interrupted(manifest) -> bool:
    """Vrai si la DERNIÈRE action te10 du manifest est restée « en cours ».

    Aucun comptage de tranches : une nuit sans cette marque (préparée par
    une version précédente, ou expansée hors de ChiroTool) n'est jamais
    déclarée interrompue.
    """
    if manifest is None:
        return False
    for a in reversed(getattr(manifest, "actions", None) or []):
        if getattr(a, "type", None) == "te10":
            return getattr(a, "status", None) == TE10_IN_PROGRESS
    return False


# Noms de sous-dossiers où les WAV bruts peuvent être logés
RAW_WAV_SUBDIR_NAMES = {"data", "wavs", "wave", "records", "recordings"}
# Dossiers qui servent de miroirs TE×10 (à ne PAS considérer comme sessions séparées)
MIRROR_PARENT_NAMES = {"data_k", "1-k", "1k", "data_te", "te10"}


# Listings d'une même analyse de nuit : chaque dossier est lu une fois.
# Les recherches (WAV directs, Data/, Data_k, annexes, miroir TE×10)
# relisaient le même dossier jusqu'à six fois par nuit. Variable de
# contexte : un fil (scan en parallèle) ne voit pas les listings d'un autre.
_LISTINGS: contextvars.ContextVar = contextvars.ContextVar(
    "chiro_core_listings", default=None)


@contextmanager
def _listing_scope():
    """Pendant le bloc, un dossier listé l'est une seule fois.

    Le listing garde les entrées lues avant une éventuelle erreur et
    l'erreur elle-même : chaque fonction rend ce qu'elle rendait avec son
    propre listing. Hors bloc, rien ne change.
    """
    if _LISTINGS.get() is not None:
        yield
        return
    token = _LISTINGS.set({})
    try:
        yield
    finally:
        _LISTINGS.reset(token)


def _cached_listing(folder) -> tuple[list, OSError | None] | None:
    """``(entrées, erreur)`` de ``folder`` dans un bloc actif, sinon None."""
    memo = _LISTINGS.get()
    if memo is None:
        return None
    key = os.fspath(folder)
    hit = memo.get(key)
    if hit is None:
        entries: list = []
        error = None
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    entries.append(entry)
        except OSError as e:
            error = e
        hit = memo[key] = (entries, error)
    return hit


def _name_suffix_lower(name: str) -> str:
    """``Path(name).suffix.lower()`` sans construire de chemin."""
    i = name.rfind(".")
    return name[i:].lower() if 0 < i < len(name) - 1 else ""


def resolve_session_root(folder: Path | str) -> Path:
    """Si ``folder`` est un miroir TE×10 (Data_k, 1-K, …), remonte au parent.

    Cas typique : export USB Data_k-only, ou Data/ déjà nettoyé. Les WAV
    vivent dans ``<session>/Data_k/`` ; le scan ne doit pas prendre Data_k
    pour la session (sinon xlsx / Summary / manifest restent invisibles).
    """
    folder = Path(folder)
    try:
        folder = folder.resolve()
    except OSError:
        pass
    if folder.name.lower() not in MIRROR_PARENT_NAMES:
        return folder
    parent = folder.parent
    if parent == folder:
        return folder
    return parent


def _top_wav_names(p: Path) -> set[str]:
    """Noms de WAV (en minuscules) directement dans ``p``.

    ``os.scandir`` : sur Windows, ``DirEntry.is_file`` ne refait pas un
    ``stat`` par fichier. Un Data_k de plusieurs milliers de tranches
    se liste une fois, pas deux.
    """
    names: set[str] = set()
    cached = _cached_listing(p)
    if cached is not None:
        entries, error = cached
        if error is not None:
            return set()
        for entry in entries:
            try:
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if is_file and entry.name.lower().endswith(".wav"):
                names.add(entry.name.lower())
        return names
    try:
        with os.scandir(p) as it:
            for entry in it:
                try:
                    is_file = entry.is_file(follow_symlinks=False)
                except OSError:
                    continue
                if is_file and entry.name.lower().endswith(".wav"):
                    names.add(entry.name.lower())
    except OSError:
        return set()
    return names


def sample_canonical_wav_name(session: Path | str, *,
                              data_k_first: bool = True,
                              max_per_dir: int = 200) -> str | None:
    """Premier nom WAV au format Vigie-Chiro trouvé dans la session.

    Sert à comparer la méta aux fichiers sans lister toute la nuit : on
    s'arrête au premier nom canonique. ``data_k_first`` : Data_k (ce qui
    part au portail) avant les bruts, sinon l'inverse (ce que Préparer
    renomme). Au plus ``max_per_dir`` entrées WAV lues par dossier. None si
    aucun nom canonique (nuit brute, dossier absent).
    """
    session = Path(session)
    data_k = [session / "Data_k", session.parent / "Data_k" / session.name]
    raw: list[Path] = [session]
    sub = _find_raw_wav_subdir(session)
    if sub is not None:
        raw.append(sub)
    order = data_k + raw if data_k_first else raw + data_k
    for folder in order:
        try:
            with os.scandir(folder) as it:
                seen = 0
                for entry in it:
                    name = entry.name
                    if not name.lower().endswith(".wav"):
                        continue
                    if VIGIECHIRO_RE.match(name):
                        return name
                    seen += 1
                    if seen >= max_per_dir:
                        break
        except OSError:
            continue
    return None


def _select_te10_mirror(folder: Path) -> tuple[Path | None, set[str] | None]:
    """Miroir TE×10 le plus fourni, et ses noms si plusieurs candidats.

    Un seul dossier : on ne compte pas ici. Le contrôle des tranches
    lira les noms une fois. Plusieurs dossiers : on compte chacun une
    fois, et le gagnant est réutilisé sans second passage.
    À nombre égal, le dossier local gagne.
    """
    candidates = [
        folder.parent / "Data_k" / folder.name,
        folder / "Data_k",
        folder / "1-K",
    ]
    present: list[Path] = []
    for mirror in candidates:
        try:
            if mirror.is_dir() and _dir_has_wavs(mirror):
                present.append(mirror)
        except OSError:
            continue
    if not present:
        return None, None
    if len(present) == 1:
        return present[0], None
    best: Path | None = None
    best_names: set[str] = set()
    best_key = (-1, -1)
    for mirror in present:
        names = _top_wav_names(mirror)
        local = 1 if mirror.parent == folder else 0
        key = (len(names), local)
        if key > best_key:
            best_key = key
            best = mirror
            best_names = names
    return best, best_names


def _dir_has_wavs(p: Path) -> bool:
    cached = _cached_listing(p)
    if cached is not None:
        entries, error = cached
        if error is not None:       # iterdir : tout le listing ou rien
            return False
        try:
            for entry in entries:
                if (_name_suffix_lower(entry.name) in (".wav", ".w4v")
                        and entry.is_file()):
                    return True
        except OSError:
            pass
        return False
    try:
        for child in p.iterdir():
            if child.suffix.lower() in (".wav", ".w4v") and child.is_file():
                return True
    except (OSError, PermissionError):
        pass
    return False


def _find_raw_wav_subdir(session_root: Path) -> Path | None:
    """Si les WAV sont logés dans un sous-dossier (ex: Data/), le retourner."""
    cached = _cached_listing(session_root)
    if cached is not None:
        return _first_subdir_with_wavs(cached, RAW_WAV_SUBDIR_NAMES)
    try:
        for child in session_root.iterdir():
            # Nom d'abord : un is_dir() par WAV coûtait 0,5 ms sur disque USB.
            if child.name.lower() in RAW_WAV_SUBDIR_NAMES and child.is_dir():
                if _dir_has_wavs(child):
                    return child
    except (OSError, PermissionError):
        pass
    return None


def _find_data_k_subdir(session_root: Path) -> Path | None:
    """Sous-dossier miroir TE×10 local (Data_k/, 1-K/, …) s'il contient des WAV."""
    cached = _cached_listing(session_root)
    if cached is not None:
        return _first_subdir_with_wavs(cached, MIRROR_PARENT_NAMES)
    try:
        for child in session_root.iterdir():
            if child.name.lower() in MIRROR_PARENT_NAMES and child.is_dir():
                if _dir_has_wavs(child):
                    return child
    except (OSError, PermissionError):
        pass
    return None


def _first_subdir_with_wavs(cached, names: set[str]) -> Path | None:
    """Version listée une fois de ``_find_raw_wav_subdir`` /
    ``_find_data_k_subdir`` : premier sous-dossier nommé et garni de WAV."""
    entries, error = cached
    if error is not None:
        return None
    try:
        for entry in entries:
            if entry.name.lower() in names and entry.is_dir():
                child = Path(entry.path)
                if _dir_has_wavs(child):
                    return child
    except OSError:
        pass
    return None


def _has_session_markers(folder: Path) -> bool:
    """True si le dossier porte un manifest ou un tableur d'observations."""
    try:
        for child in folder.iterdir():
            low = child.name.lower()
            if child.name == "_session_manifest.json" or (
                    low.startswith("participation-") and "observations" in low
                    and low.endswith((".xlsx", ".csv"))):
                if child.is_file():
                    return True
    except (OSError, PermissionError):
        pass
    return False


def find_summary_file(folder: Path) -> Path | None:
    """Trouve le fichier Summary d'une session, par NOM puis par CONTENU.

    Certains enregistreurs renomment le .txt avec le nom de projet paramétré
    dans le boîtier (au lieu de ``<serie>_Summary.txt``). On cherche donc :
      1. d'abord un nom canonique (``*_summary.txt`` ou ``summary.txt``) ;
      2. sinon, tout autre ``.txt`` dont le contenu est un vrai tableau Summary
         (en-tête ``DATE,TIME,LAT,…`` validé par ``parse_summary_txt``).
    """
    txts = _files_with_suffixes(folder, (".txt",))
    if txts is None:
        return None
    for c in txts:                       # 1. nom canonique (rapide)
        low = c.name.lower()
        if low.endswith("_summary.txt") or low == "summary.txt":
            return c
    for c in txts:                       # 2. fallback par contenu
        if parse_summary_txt(c) is not None:
            return c
    return None


def _files_with_suffixes(folder: Path, suffixes: tuple) -> list[Path] | None:
    """Fichiers du dossier dont le nom finit par un des suffixes.

    Le nom est filtré AVANT de demander « fichier ou dossier ? », et
    ``os.scandir`` donne cette information sans appel disque de plus sous
    Windows. Avec ``iterdir()`` + ``is_file()``, chaque WAV coûtait un
    appel (0,3 ms sur un disque USB) : 1,7 s par nuit de 1 000 WAV au scan.
    None si le dossier est illisible.
    """
    out: list[Path] = []
    cached = _cached_listing(folder)
    if cached is not None:
        entries, error = cached
        if error is not None:
            return None
        for entry in entries:
            if not entry.name.lower().endswith(suffixes):
                continue
            try:
                if entry.is_file():
                    out.append(Path(entry.path))
            except OSError:
                continue
        return out
    try:
        with os.scandir(folder) as it:
            for entry in it:
                low = entry.name.lower()
                if not low.endswith(suffixes):
                    continue
                try:
                    if entry.is_file():
                        out.append(Path(entry.path))
                except OSError:
                    continue
    except (OSError, PermissionError):
        return None
    return out


def _collect_annexes(folder: Path, state: SessionState) -> None:
    """Cherche Summary.txt, observations xlsx/csv et stats json dans `folder`."""
    summ = find_summary_file(folder)
    if summ is not None:
        state.has_summary_txt = True
        if state.summary is None:
            state.summary = parse_summary_txt(summ)
    for child in _files_with_suffixes(
            folder, (".xlsx", ".csv", ".json")) or []:
        low = child.name.lower()
        if low.startswith("participation-") and (low.endswith(".xlsx") or low.endswith(".csv")):
            if "observations" in low:
                state.has_observations_xlsx = True
                state.observations_paths.append(child)
        elif low == "_stats_before_cleanup.json":
            state.has_stats_snapshot = True


def _scan_wavs(wav_dir: Path, state: SessionState, sample_wav_for_sr: int = 3) -> None:
    """Compte les WAV du dossier (noms, tailles) et lit la fréquence des
    ``sample_wav_for_sr`` premiers.

    ``os.scandir`` : la taille est déjà dans l'entrée de répertoire Windows,
    sans un second appel par fichier. Un chemin n'est construit que pour
    les WAV dont l'en-tête est lu.
    """
    sample: list[str] = []
    # Comme une tranche ``[:n]`` de tous les WAV, n négatif compris.
    keep_all = sample_wav_for_sr < 0

    def _count(entry) -> None:
        try:
            is_file = entry.is_file(follow_symlinks=False)
        except OSError:
            return
        if not is_file:
            return
        name = entry.name
        low = name.lower()
        if low.endswith(".wav"):
            state.n_wav += 1
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            if keep_all or len(sample) < sample_wav_for_sr:
                sample.append(entry.path)
            state.total_bytes += size
            m = VIGIECHIRO_RE.match(name)
            if m:
                state.n_wav_vigiechiro += 1
                if m.group("suffix"):
                    state.n_wav_with_000_suffix += 1
            elif classify_wav_name(name) == "raw":
                state.n_wav_raw += 1
            else:
                state.n_wav_unknown += 1
        elif low.endswith(".w4v"):
            state.n_w4v += 1

    cached = _cached_listing(wav_dir)
    if cached is not None:
        # Entrées lues avant une erreur de listing comprises, comme le
        # parcours direct ci-dessous.
        for entry in cached[0]:
            _count(entry)
    else:
        try:
            with os.scandir(wav_dir) as it:
                for entry in it:
                    _count(entry)
        except (OSError, PermissionError):
            pass

    for wav in (sample[:sample_wav_for_sr] if keep_all else sample):
        info = read_wav_info(Path(wav))
        if info:
            state.sr_samples.append(info.sample_rate)
    if state.sr_samples:
        state.looks_time_expanded = rates_look_time_expanded(state.sr_samples)


def rates_look_time_expanded(rates) -> bool | None:
    """Règle du scan : la majorité des fréquences lues est ≤ 60 kHz.

    None sans fréquence lue. Préparer s'en sert aussi pour ne pas
    réexpanser des WAV déjà en TE×10 : un seul seuil pour les deux.
    """
    rates = list(rates or [])
    if not rates:
        return None
    te_hits = sum(1 for sr in rates if sr <= 60_000)
    return te_hits > len(rates) / 2


def wav_dir_looks_time_expanded(wav_dir: Path,
                                sample_wav_for_sr: int = 3) -> bool | None:
    """Même lecture que le scan : les premiers WAV du dossier, pas tous.

    Le nom d'abord (``.wav``), le disque ensuite : seuls les
    ``sample_wav_for_sr`` premiers WAV sont ouverts.
    """
    rates: list[int] = []
    try:
        with os.scandir(wav_dir) as it:
            for entry in it:
                if not entry.name.lower().endswith(".wav"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                info = read_wav_info(Path(entry.path))
                if info:
                    rates.append(info.sample_rate)
                sample_wav_for_sr -= 1
                if sample_wav_for_sr <= 0:
                    break
    except (OSError, PermissionError):
        return None
    return rates_look_time_expanded(rates)


def analyze_session(folder: Path, sample_wav_for_sr: int = 3) -> SessionState:
    """
    Inspecte un dossier de session et renvoie son état.

    Gère 3 dispositions :
      (A) WAV directement dans le dossier session
      (B) WAV dans un sous-dossier 'Data/'  (ex. enregistreurs SM4BAT)
      (C) WAV uniquement dans Data_k/ (export USB Data_k-only, Data/ nettoyé)

    Si ``folder`` est lui-même un miroir Data_k/, on remonte au parent
    (xlsx / Summary / manifest vivent à la racine de session).

    Les annexes (Summary.txt, observations.xlsx) sont cherchées à la racine
    de la session ET dans le sous-dossier WAV.

    Un miroir TE×10 peut exister dans `<campagne>/Data_k/<nom-session>/` ou
    dans `<session>/Data_k/`.
    """
    folder = resolve_session_root(folder)
    with _listing_scope():
        return _analyze_session_root(folder, sample_wav_for_sr)


def _analyze_session_root(folder: Path, sample_wav_for_sr: int) -> SessionState:
    """Corps d'``analyze_session`` : chaque dossier y est listé une fois."""
    s = SessionState(
        path=folder,
        name=folder.name,
        campaign=folder.parent.name,
    )

    # Déterminer où vivent les WAV. Data_k n'est le wav_dir que s'il n'y a
    # plus de bruts (sinon on garderait Data/ comme source pour le contrôle
    # de couverture TE×10).
    wav_dir = folder if _dir_has_wavs(folder) else _find_raw_wav_subdir(folder)
    data_k_local = _find_data_k_subdir(folder)
    if wav_dir is None and data_k_local is not None:
        wav_dir = data_k_local
    if wav_dir is not None:
        _scan_wavs(wav_dir, s, sample_wav_for_sr=sample_wav_for_sr)

    # Annexes : on regarde la racine de la session et le dossier WAV
    _collect_annexes(folder, s)
    if wav_dir is not None and wav_dir != folder:
        _collect_annexes(wav_dir, s)

    # Détection du miroir TE×10 :
    #   - sibling au niveau campagne : <campagne>/Data_k/<nom>/
    #   - sous-dossier local         : <session>/Data_k/
    te10_mirror, _mirror_names = _select_te10_mirror(folder)
    if te10_mirror is not None:
        s.has_data_k_mirror = True

    # Drapeaux haut niveau.
    # Un Data_k déjà présent compte comme expansion faite. On ne recule
    # pas la pastille si des tranches de 5 s manquent : une nuit nettoyée
    # ou préparée avec l'ancienne expansion ne doit pas ressortir
    # « Data_k incomplet », ni bloquer Upload, Vérifier / Réparer ou Valider.
    # Un suffixe _NNN ne vaut expansion que si la fréquence n'a pas pu être
    # lue : ce sont aussi les millisecondes d'un AudioMoth, et une nuit à
    # 250 kHz seulement renommée ressortait « TE×10 fait » (issue #22).
    s.flag_renamed = s.n_wav > 0 and s.n_wav_vigiechiro >= s.n_wav_raw and s.n_wav_vigiechiro > 0
    s.flag_te10_done = (
        s.looks_time_expanded is True or s.has_data_k_mirror
        or (s.n_wav_with_000_suffix > 0 and s.looks_time_expanded is None))
    s.flag_analyzed = s.has_observations_xlsx
    s.flag_cleaned = s.has_stats_snapshot
    s.flag_uploaded_hint = s.flag_analyzed

    # Détection "participation créée côté serveur mais xlsx local absent" :
    # le manifest a un vigiechiro_participation_id mais on n'a pas trouvé
    # d'xlsx d'observations sur disque. Soit Tadarida est encore en cours,
    # soit l'upload a été interrompu. Un Sync API + relance Upload+Tadarida
    # remet d'équerre.
    try:
        from manifest import Manifest as _Manifest
        m = _Manifest.load(folder)
        if (m and m.meta
                and m.meta.get("vigiechiro_participation_id")
                and not s.flag_analyzed):
            s.flag_pending_fetch = True
        # Un manifest qui dit « pas nettoyé » l'emporte sur le
        # _stats_before_cleanup.json : nettoyage bloqué par la garde (les
        # versions précédentes écrivaient ce fichier avant elle) ou
        # vérification indépendante en échec. Sans manifest, le fichier suffit.
        if m is not None and m.flags.get("cleaned") is False:
            s.flag_cleaned = False
        # Expansion coupée : le Data_k partiel ne vaut pas « TE×10 fait ».
        # Seule la marque du manifest compte, jamais le nombre de tranches.
        if te10_interrupted(m):
            s.flag_te10_interrupted = True
            s.flag_te10_done = False
    except Exception:
        pass

    return s


def _ghosts_without_wavs(folder: Path) -> bool:
    """Vrai si aucun sous-dossier de ``folder`` ne porte de WAV.

    Mêmes contrôles que le scan pour reconnaître une nuit (WAV directs,
    Data/, Data_k/), un niveau sous ``folder`` : c'est là que les versions
    précédentes écrivaient. Le dossier lui-même a déjà été lu par le scan.
    """
    try:
        with os.scandir(folder) as it:
            children = [Path(e.path) for e in it if e.is_dir()]
    except (OSError, PermissionError):
        return False
    for child in children:
        if (_dir_has_wavs(child)
                or _find_raw_wav_subdir(child) is not None
                or _find_data_k_subdir(child) is not None):
            return False
    return True


def walk_sessions(root: Path, max_depth: int = 4) -> list[Path]:
    """
    Retourne la liste des dossiers candidats 'session' sous `root`.

    Règles :
      - Un dossier est une session s'il contient directement des WAV,
        un sous-dossier Data/ avec des WAV, un Data_k/ local avec des WAV,
        un ``_session_manifest.json``, ou un tableur participation-*-observations.
      - Data_k/ (et 1-K, …) n'est JAMAIS une session : c'est le miroir TE×10.
        S'il contient des WAV, le parent est la session (export USB Data_k-only).
      - On ignore les dossiers sous un parent Data_k/ (layout sibling campagne).
      - On ignore les dossiers techniques (commencent par . ou _).
      - On ignore ``Ghosts/`` à la racine s'il ne porte aucun WAV (tableurs
        des nuits du portail rangés là par les versions précédentes).
      - On ne descend pas dans un dossier déjà identifié comme session.
    """
    root = root.resolve()
    out: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        try:
            p = p.resolve()
        except OSError:
            pass
        if p in seen:
            return
        seen.add(p)
        out.append(p)

    def _rec(d: Path, depth: int):
        if depth > max_depth:
            return
        if d.name.startswith(".") or d.name.startswith("_"):
            return
        # Enfants d'un miroir sibling (campagne/Data_k/<session>/) : pas une session
        if d.parent.name.lower() in MIRROR_PARENT_NAMES:
            return

        # Le miroir lui-même n'est jamais une session. Le parent l'est.
        if d.name.lower() in MIRROR_PARENT_NAMES:
            if _dir_has_wavs(d):
                parent = d.parent
                try:
                    parent.resolve().relative_to(root)
                    _add(parent)
                except ValueError:
                    # Workspace = Data_k ouvert tel quel (dernier recours)
                    _add(d)
            return

        if (_dir_has_wavs(d)
                or _find_raw_wav_subdir(d) is not None
                or _find_data_k_subdir(d) is not None
                or _has_session_markers(d)):
            _add(d)
            return

        # Les versions précédentes rangeaient le tableur d'une nuit du
        # portail dans <espace de travail>/Ghosts/<nuit>/ : ce n'est pas
        # une nuit. Ignoré seulement à la racine et sans aucun WAV.
        if depth == 1 and d.name.lower() == "ghosts" and _ghosts_without_wavs(d):
            return

        try:
            for child in sorted(d.iterdir()):
                if child.is_dir():
                    _rec(child, depth + 1)
        except (OSError, PermissionError):
            return

    _rec(root, 0)
    return out
