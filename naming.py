"""
naming.py — construction des noms canoniques (dossier session + fichier WAV).

Conventions retenues (stables pour tout l'outil) :

  * Dossier session :
        YYYYMMDD_site<SITE>_<POINT>_Pass<N>_enr<NN>
    Exemple : 20250903_site212097_Z3_Pass2_enr07

  * Préfixe WAV (format Vigie-Chiro officiel, variante "série" effectivement
    utilisée) :
        Car<SITE>-<YYYY>-Pass<N>-<POINT>-<SERIAL>
    Exemple : Car212097-2025-Pass2-Z3-SMU03126

  * Nom de fichier WAV final (préfixe + horodatage d'origine) :
        <PREFIX>_<yyyymmdd>_<hhmmss>[_<mmm>].wav
    Exemple : Car212097-2025-Pass2-Z3-SMU03126_20250903_202155.wav

Fonctions clés :
  * ``SessionMeta`` : dataclass qui porte les 7 champs nécessaires au nommage
  * ``canonical_session_dirname(meta)`` : nom du dossier session
  * ``vigiechiro_wav_prefix(meta)`` : préfixe WAV
  * ``build_wav_name(meta, timestamp[, ms])`` : nom WAV complet
  * ``compute_new_wav_name(meta, original_name)`` : renomme à partir du nom brut
  * ``validate_meta(meta)`` : liste les erreurs bloquantes
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from chiro_core import AUDIOMOTH_RE, RAW_RE, TITLEY_RE, VIGIECHIRO_RE


# ---------------------------------------------------------------------------
# Métadonnées pour le nommage
# ---------------------------------------------------------------------------

@dataclass
class SessionMeta:
    """
    Métadonnées minimales nécessaires au nommage d'une session.

    Tous les champs sont validés dans ``validate_meta``.
    """
    date_debut: datetime | None = None     # jour de pose (début d'enregistrement)
    n_site_tadarida: str | None = None     # 6 chiffres "212097"
    n_point_fixe: str | None = None        # "Z3", "A1", "C2", ...
    n_passage: int | None = None           # 1, 2, 3
    n_enregistreur: int | None = None      # 1-28 (numéro court)
    n_serie: str | None = None             # "SMU03126", "S4U04784", ...
    nom_contrat: str | None = None         # informatif, non utilisé dans le nom


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_SITE_RE = re.compile(r"^\d{6}$")
_POINT_RE = re.compile(r"^[A-Za-z]\d+$")
# Points acceptés par le portail Vigie-Chiro (protocole Point Fixe) : A1 à
# H2, ou Z suivi d'un nombre à partir de 1 (backend, validate_donnee_name).
# Un autre point (C3, Z0) passerait le renommage puis chaque WAV serait
# refusé à l'envoi.
_PORTAL_POINT_RE = re.compile(r"^(?:[A-H][12]|Z[1-9]\d*)$", re.IGNORECASE)


def point_accepted_by_portal(point) -> bool:
    """True si le portail accepte ce point dans un nom de WAV Point Fixe."""
    return bool(_PORTAL_POINT_RE.match(str(point or "").strip()))
_SERIAL_RE = re.compile(r"^[A-Za-z0-9]+$")


def validate_meta(meta: SessionMeta) -> list[str]:
    """Retourne la liste des erreurs (vide si tout est OK)."""
    errs: list[str] = []

    if meta.date_debut is None:
        errs.append("date_debut manquante")
    elif not isinstance(meta.date_debut, datetime):
        errs.append(f"date_debut doit être datetime, reçu {type(meta.date_debut).__name__}")

    if not meta.n_site_tadarida:
        errs.append("n_site_tadarida manquant")
    elif not _SITE_RE.match(str(meta.n_site_tadarida)):
        errs.append(f"n_site_tadarida doit être 6 chiffres, reçu {meta.n_site_tadarida!r}")
    elif str(meta.n_site_tadarida).startswith("00"):
        # Les deux premiers chiffres du carré sont le département. Aucun
        # département ne porte le numéro 00 : un « 4 » complété en 000004
        # n'est pas un carré (issue #21).
        errs.append(
            f"n_site_tadarida {meta.n_site_tadarida!r} : les deux premiers "
            "chiffres sont le département, 00 n'existe pas")

    if not meta.n_point_fixe:
        errs.append("n_point_fixe manquant")
    elif not _POINT_RE.match(str(meta.n_point_fixe)):
        errs.append(f"n_point_fixe doit être lettre+chiffre(s) (Z3, A1, ...), reçu {meta.n_point_fixe!r}")
    elif not point_accepted_by_portal(meta.n_point_fixe):
        errs.append(
            f"n_point_fixe {meta.n_point_fixe!r} : le portail Vigie-Chiro "
            "n'accepte que A1 à H2 (A1, A2, B1… H2) ou Z suivi d'un "
            "nombre (Z1, Z2, Z12…)")

    if meta.n_passage is None:
        errs.append("n_passage manquant")
    elif not (1 <= int(meta.n_passage) <= 9):
        errs.append(f"n_passage doit être entre 1 et 9, reçu {meta.n_passage!r}")

    if meta.n_enregistreur is None:
        errs.append("n_enregistreur manquant")
    elif not (1 <= int(meta.n_enregistreur) <= 99):
        errs.append(f"n_enregistreur doit être entre 1 et 99, reçu {meta.n_enregistreur!r}")

    if not meta.n_serie:
        errs.append("n_serie manquant")
    elif not _SERIAL_RE.match(str(meta.n_serie)):
        errs.append(f"n_serie contient des caractères invalides : {meta.n_serie!r}")

    return errs


# ---------------------------------------------------------------------------
# Construction des noms
# ---------------------------------------------------------------------------

def canonical_session_dirname(meta: SessionMeta) -> str:
    """
    Retourne le nom de dossier canonique.
    Exemple : 20250903_site212097_Z3_Pass2_enr07
    """
    errs = validate_meta(meta)
    if errs:
        raise ValueError(f"metadonnées invalides : {'; '.join(errs)}")
    # Post-validation : garde explicite (pas d'assert qui saute avec python -O / PyInstaller)
    if not (meta.date_debut and meta.n_site_tadarida and meta.n_point_fixe):
        raise RuntimeError("canonical_session_dirname: champs requis manquants après validation")
    if meta.n_passage is None or meta.n_enregistreur is None:
        raise RuntimeError("canonical_session_dirname: n_passage ou n_enregistreur manquant")
    return (
        f"{meta.date_debut:%Y%m%d}"
        f"_site{meta.n_site_tadarida}"
        f"_{meta.n_point_fixe.upper()}"
        f"_Pass{meta.n_passage}"
        f"_enr{meta.n_enregistreur:02d}"
    )


def vigiechiro_wav_prefix(meta: SessionMeta) -> str:
    """
    Retourne le préfixe WAV Vigie-Chiro (sans le `_yyyymmdd_hhmmss`).
    Exemple : Car212097-2025-Pass2-Z3-SMU03126
    """
    errs = validate_meta(meta)
    if errs:
        raise ValueError(f"metadonnées invalides : {'; '.join(errs)}")
    if not (meta.date_debut and meta.n_site_tadarida and meta.n_point_fixe):
        raise RuntimeError("vigiechiro_wav_prefix: champs requis manquants après validation")
    if meta.n_passage is None or meta.n_serie is None:
        raise RuntimeError("vigiechiro_wav_prefix: n_passage ou n_serie manquant")
    return (
        f"Car{meta.n_site_tadarida}"
        f"-{meta.date_debut:%Y}"
        f"-Pass{meta.n_passage}"
        f"-{meta.n_point_fixe.upper()}"
        f"-{meta.n_serie}"
    )


def build_wav_name(meta: SessionMeta, timestamp: datetime, ms: int | None = None,
                   segment_suffix: int | None = None) -> str:
    """
    Construit un nom de fichier WAV complet.
    """
    prefix = vigiechiro_wav_prefix(meta)
    dt_s = f"{timestamp:%Y%m%d}_{timestamp:%H%M%S}"
    if ms is not None:
        dt_s += f"_{ms:03d}"
    name = f"{prefix}_{dt_s}"
    if segment_suffix is not None:
        name += f"_{segment_suffix:03d}"
    return name + ".wav"


# ---------------------------------------------------------------------------
# Renommage d'un nom existant
# ---------------------------------------------------------------------------

def extract_timestamp_from_name(name: str) -> tuple[datetime, int | None] | None:
    """
    Extrait (datetime, ms) depuis n'importe quel nom reconnu (brut ou Vigie-Chiro).
    None si aucun format reconnu.
    """
    # Ordre : Vigie-Chiro, puis Wildlife (série en tête), puis AudioMoth (date en
    # tête, sans série), puis Titley Swift/Ranger (YYYY-MM-DD HH-MM-SS).
    # Les motifs ne se recouvrent pas.
    for rx in (VIGIECHIRO_RE, RAW_RE, AUDIOMOTH_RE):
        m = rx.match(name)
        if m:
            date = m.group("date")
            time = m.group("time")
            try:
                dt = datetime.strptime(date + time, "%Y%m%d%H%M%S")
            except ValueError:
                continue
            # On ne renvoie jamais de ms : le bloc _NNN est soit les
            # millisecondes (AudioMoth, format de la FAQ Vigie-Chiro), soit le
            # _000 ajouté par TE×10 ou Kaleidoscope à un nom qui n'en a pas.
            # La regex ne les distingue pas ; compute_new_wav_name garde le
            # bloc tel quel.
            return dt, None
    m = TITLEY_RE.match(name)
    if m:
        try:
            dt = datetime(
                int(m.group("y")), int(m.group("m")), int(m.group("d")),
                int(m.group("h")), int(m.group("mi")), int(m.group("s")),
            )
        except ValueError:
            return None
        return dt, None
    return None


def wav_timestamp_range(names: Iterable[str]) -> tuple[datetime | None, datetime | None]:
    """Min / max des timestamps extraits des noms WAV. (None, None) si aucun."""
    dts: list[datetime] = []
    for n in names:
        ti = extract_timestamp_from_name(n)
        if ti:
            dts.append(ti[0])
    if not dts:
        return None, None
    return min(dts), max(dts)


def extract_serial_from_name(name: str) -> str | None:
    """
    Essaie d'extraire le numéro de série depuis un nom de fichier.
    - Cas brut `SMU03252_YYYYMMDD_...` → 'SMU03252'
    - Cas Vigie-Chiro `Car...-Point-SMU03252_YYYYMMDD_...` → 'SMU03252'

    Retourne TOUJOURS en uppercase : les enregistreurs Wildlife produisent
    parfois la série en minuscules (smu03252) selon le firmware, ce qui
    fait planter la vérification de cohérence. La convention en aval est
    uppercase, on normalise dès l'extraction.
    """
    m = VIGIECHIRO_RE.match(name)
    if m and m.group("extra"):
        extra = m.group("extra")
        return extra.rsplit("-", 1)[-1].upper()
    m = RAW_RE.match(name)
    if m:
        return m.group("serial").upper()
    return None


def compute_new_wav_name(meta: SessionMeta, original_name: str,
                         keep_segment_suffix: bool = True) -> str | None:
    """
    À partir d'un nom existant (brut ou Vigie-Chiro), retourne le nouveau nom
    Vigie-Chiro canonique. Retourne None si le nom n'est pas interprétable.

    Si keep_segment_suffix=True et que le nom d'origine a un suffixe _NNN, on le
    préserve.
    """
    tsinfo = extract_timestamp_from_name(original_name)
    if tsinfo is None:
        return None
    dt, _ms = tsinfo
    # Segment suffix (Kaleidoscope) : on le préserve pour ne pas écraser de fichiers
    seg = None
    if keep_segment_suffix:
        m = (VIGIECHIRO_RE.match(original_name) or RAW_RE.match(original_name)
             or AUDIOMOTH_RE.match(original_name) or TITLEY_RE.match(original_name))
        if m:
            suf = m.groupdict().get("suffix")
            if suf is not None:
                try:
                    seg = int(suf)
                except ValueError:
                    seg = None
    return build_wav_name(meta, dt, ms=None, segment_suffix=seg)


# ---------------------------------------------------------------------------
# Saisie du n° de carré
# ---------------------------------------------------------------------------

def normalize_site_input(text) -> tuple[str | None, str | None]:
    """N° de carré saisi à la main : ``(carré à 6 chiffres, erreur)``.

    6 chiffres : tel quel. 5 chiffres : département 01 à 09, un zéro devant.
    Moins de 5 chiffres : refus. Compléter « 4 » en 000004 donnait un carré
    de département 00, qui n'existe pas (issue #21). Vide : ``(None, None)``,
    l'absence est signalée par ``validate_meta``.
    """
    raw = str(text or "").strip()
    if not raw:
        return None, None
    if not raw.isdigit():
        return None, f"n° de carré : chiffres seulement, reçu {raw!r}"
    if len(raw) == 6:
        return raw, None
    if len(raw) == 5:
        return raw.zfill(6), None
    return None, (
        f"n° de carré {raw!r} : 6 chiffres attendus "
        "(5 si le département va de 01 à 09)")


# ---------------------------------------------------------------------------
# Identité portée par les noms de fichiers (carré, point, passage)
# ---------------------------------------------------------------------------

def identity_from_wav_name(name: str) -> dict | None:
    """Carré, point et passage écrits dans un nom Vigie-Chiro. None sinon.

    Les noms bruts (Wildlife, AudioMoth, Titley) n'ont pas encore d'identité :
    ils renvoient None. La série n'est pas comparée : le bloc après le point
    varie selon les outils (``SMU03126``, ``VC4-1715-0``).
    """
    m = VIGIECHIRO_RE.match(str(name or ""))
    if not m:
        return None
    return {
        "site": m.group("site"),
        "point": m.group("point").upper(),
        "passage": int(m.group("pass_num")),
    }


def identity_mismatches(meta: SessionMeta, identity: dict | None
                        ) -> list[tuple[str, str, str]]:
    """Écarts ``(champ, méta, fichiers)`` entre la méta et un nom de fichier.

    Un champ absent de la méta n'est pas comparé. Liste vide : cohérent,
    ou fichier sans identité.
    """
    if not identity:
        return []
    out: list[tuple[str, str, str]] = []
    site = str(meta.n_site_tadarida or "").strip()
    if site and site.isdigit():
        site = site.zfill(6)
    if site and site != identity["site"]:
        out.append(("carré", site, identity["site"]))
    point = str(meta.n_point_fixe or "").strip().upper()
    if point and point != identity["point"]:
        out.append(("point", point, identity["point"]))
    if meta.n_passage is not None:
        try:
            passage = int(meta.n_passage)
        except (TypeError, ValueError):
            passage = None
        if passage is not None and passage != identity["passage"]:
            out.append(("passage", f"Pass{passage}",
                        f"Pass{identity['passage']}"))
    return out


FORM_POINT_LABEL = "point du formulaire de participation"


def describe_identity_mismatch(label: str, meta_v: str, file_v: str) -> str:
    """« point Z4 dans la méta, Z5 dans les fichiers ».

    Pour le point gardé par le formulaire de participation, la valeur vient
    du formulaire, pas de la méta : le texte le dit.
    """
    if label == FORM_POINT_LABEL:
        return (f"point {meta_v} dans le formulaire de participation, "
                f"{file_v} dans les fichiers")
    return f"{label} {meta_v} dans la méta, {file_v} dans les fichiers"


def format_identity_mismatches(mismatches) -> str:
    """Texte court, écarts séparés par « ; »."""
    return " ; ".join(
        describe_identity_mismatch(label, meta_v, file_v)
        for label, meta_v, file_v in mismatches
    )


# ---------------------------------------------------------------------------
# Vérifications auto (cohérence série observée vs série dans meta)
# ---------------------------------------------------------------------------

def check_serial_consistency(meta: SessionMeta, wav_names: Iterable[str]) -> dict:
    """
    Parcourt une liste de noms WAV, extrait la série et vérifie la cohérence
    avec meta.n_serie.
    """
    serials_found: dict[str, int] = {}
    unreadable = 0
    for name in wav_names:
        s = extract_serial_from_name(name)
        if s:
            serials_found[s] = serials_found.get(s, 0) + 1
        else:
            unreadable += 1
    top = sorted(serials_found.items(), key=lambda kv: -kv[1])
    dominant = top[0][0] if top else None
    # Comparaison insensible à la casse (extract_serial_from_name normalise
    # déjà en uppercase, meta.n_serie peut venir d'une saisie en casse libre).
    consistent = None
    if dominant and meta.n_serie:
        consistent = (dominant.upper() == meta.n_serie.upper())
    return {
        "expected": meta.n_serie,
        "dominant_in_files": dominant,
        "distribution": top,
        "unreadable": unreadable,
        "consistent": consistent,
    }
