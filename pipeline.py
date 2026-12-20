"""
pipeline.py : orchestrateur du traitement complet d'une session.

Chaîne les briques dans le bon ordre, en s'arrêtant proprement aux points
d'interaction humaine non-automatisables.

Phases :

  1. PREP (local)     : rename --auto  →  te10  →  suivi_write (Lupas+Kal ✓)
  2. UPLOAD (cloud)   : create_participation  →  upload WAVs  →  trigger_compute
                         →  suivi_write (Tadarida ✓)
  3. WAIT (cloud)     : poll l'API jusqu'à l'état TERMINE/FINI
  4. FETCH (cloud)    : download_observations_as_xlsx
  5. CLEANUP (local)  : nettoyage seuils  →  suivi_write (état fini)

Chaque phase :
  - est idempotente (vérifie le manifest avant d'agir)
  - peut être lancée individuellement (--only PHASE)
  - journalise dans le manifest + stdout
  - sait s'interrompre proprement (Ctrl+C) sans corrompre l'état

Usage :

    # Tout faire, stop à la première étape humaine manquante
    python pipeline.py <session> --advance

    # Une phase précise (utile pour déboguer)
    python pipeline.py <session> --only prep
    python pipeline.py <session> --only cleanup --threshold-chiros 0.5

    # Avec API (nécessite un token enregistré)
    python pipeline.py <session> --advance --use-api

Conventions :
  - Le dossier session doit être déjà classé sous une campagne, avec WAV
    bruts dans <session>/ ou <session>/Data/, et (si SM4BAT) un Summary.txt.
  - Les métadonnées sont résolues dans l'ordre :
      1. Arguments CLI (--site --point --pass --enr ...)
      2. Manifest existant (si déjà tourné une fois)
      3. Auto-résolution via le Suivi
"""

from __future__ import annotations

import argparse
import os
import sys
import warnings
from datetime import datetime
from pathlib import Path

warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")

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

from campaign_log import log_to_campaign
from chiro_core import (
    TE10_IN_PROGRESS,
    _dir_has_wavs,
    _find_raw_wav_subdir,
    te10_interrupted,
    wav_dir_looks_time_expanded,
)
from manifest import Manifest, ManifestUnreadableError
from naming import SessionMeta
from verify import verify_cleanup, verify_rename, verify_te10

# Même ensemble que repair._ETAT_NO_RETRIGGER : une reprise d'upload ne
# relance pas Tadarida si le serveur a déjà un job (évite double analyse / 429).
_ETAT_NO_RETRIGGER = frozenset({
    # RETRY : le serveur relancera lui-même le traitement.
    "PLANIFIE", "EN_COURS", "RETRY", "TERMINE", "FINI",
})


PHASES = ("prep", "upload", "wait", "fetch", "cleanup")
try:
    from version import __version__ as TOOL_VERSION
except Exception:
    TOOL_VERSION = "?"          # version.py introuvable (improbable)


def _thread_stdout():
    """Sortie du fil courant, transmissible aux fils qu'il lance.

    Dans l'application, ``sys.stdout`` aiguille chaque fil vers sa fenêtre
    de suivi (``gui_runner._StdoutRouter``). Un fil d'envoi n'y est pas
    inscrit : il écrit dans la sortie liée de son parent. En ligne de
    commande, c'est ``sys.stdout``.
    """
    bound = getattr(sys.stdout, "bound", None)
    if callable(bound):
        try:
            return bound()
        except Exception:
            pass
    return sys.stdout


def classify_batch_row(row: dict) -> str:
    """Classe une ligne de résultats batch : ``ok`` / ``sent`` / ``skipped``
    / ``error``.

    Une nuit ignorée (meta incomplète, pas de wizard en batch) n'est **pas**
    un succès : le bilan ne doit plus l'afficher dans les OK (retour terrain
    2026-09-19, ~15 Préparer, dernières sans renommage). Une nuit d'un lot
    Upload déjà envoyée (``sent``) n'est ni un échec ni une nuit ignorée.
    """
    if not isinstance(row, dict):
        return "error"
    if row.get("error"):
        return "error"
    result = row.get("result")
    if isinstance(result, dict):
        if result.get("error"):
            return "error"
        errs = result.get("errors")
        if errs:
            return "error"
        if result.get("already_done"):
            return "ok"
        if result.get("skipped") and result.get("already_uploaded"):
            return "sent"
        if result.get("skipped"):
            return "skipped"
    return "ok"


def _batch_reason(value) -> str:
    """Texte court pour le journal du lot. Pas de tiret long."""
    if isinstance(value, (list, tuple)):
        value = "; ".join(str(v) for v in value if v)
    text = str(value or "").strip()
    return text or "sans détail"


def batch_bilan_lines(results: list, total: int | None = None) -> list[str]:
    """Lignes du bilan. Chaque nuit ignorée ou en erreur est nommée.

    Une nuit ``already_done`` reste un OK : elle n'apparaît pas dans
    les ignorées. Une nuit déjà envoyée est comptée à part.
    """
    rows = list(results or [])
    n = total if total is not None else len(rows)
    kinds = [classify_batch_row(r if isinstance(r, dict) else {}) for r in rows]
    n_ok = sum(k == "ok" for k in kinds)
    n_sent = sum(k == "sent" for k in kinds)
    n_skip = sum(k == "skipped" for k in kinds)
    n_err = sum(k == "error" for k in kinds)
    parts = [f"{n_ok}/{n} OK"]
    if n_sent:
        parts.append(f"{n_sent} déjà envoyée(s)")
    if n_skip:
        parts.append(f"{n_skip} ignorée(s)")
    parts.append(f"{n_err} erreur(s)")
    lines = [f"=== Bilan : {', '.join(parts)} ==="]
    if n_skip:
        lines.append("Nuits ignorées :")
        for row, kind in zip(rows, kinds):
            if kind != "skipped" or not isinstance(row, dict):
                continue
            result = row.get("result") if isinstance(row.get("result"), dict) else {}
            reason = row.get("error") or result.get("skipped") or "ignorée"
            lines.append(f"  {row.get('session') or '?'} : {_batch_reason(reason)}")
    if n_err:
        lines.append("Nuits en erreur :")
        for row, kind in zip(rows, kinds):
            if kind != "error" or not isinstance(row, dict):
                continue
            result = row.get("result") if isinstance(row.get("result"), dict) else {}
            reason = row.get("error") or result.get("error") or result.get("errors") or "erreur"
            lines.append(f"  {row.get('session') or '?'} : {_batch_reason(reason)}")
    return lines


def upload_followup(result: dict | None) -> str:
    """Après un upload sans erreur : ``wait_fetch``, ``fetch`` ou ``done``.

    Une nuit déjà analysée (TERMINE ou FINI) n'attend pas Tadarida.
    Le tableur est téléchargé seulement s'il manque en local.
    """
    if not isinstance(result, dict):
        return "wait_fetch"
    if result.get("skip_wait") and result.get("fetch_without_wait"):
        return "fetch"
    if result.get("skip_wait") or result.get("fetch_skipped"):
        return "done"
    return "wait_fetch"


def batch_needs_wait_fetch(row: dict) -> bool:
    """Ligne d'un lot Upload à suivre en phase 2 (attente, téléchargement).

    Envoi sans erreur : oui. Nuit ignorée parce que déjà envoyée, qui a
    une participation mais pas son tableur : oui aussi (lot relancé).
    Erreur ou nuit ignorée pour une autre raison : non.
    """
    if not isinstance(row, dict) or "error" in row:
        return False
    result = row.get("result")
    if not isinstance(result, dict):
        return True
    if result.get("error"):
        return False
    if result.get("skipped"):
        return bool(result.get("already_uploaded")
                    and result.get("participation_id")
                    and not result.get("has_xlsx"))
    return True


# ---------------------------------------------------------------------------
# Résolution des métadonnées
# ---------------------------------------------------------------------------

def _find_existing_participation(client, *, site_id: str, point: str,
                                  date_debut, strict: bool = False
                                  ) -> dict | None:
    """Cherche une participation déjà créée sur (site, point, date).

    Match sur : même site_id, même point (insensible casse), même jour
    calendaire (date_debut). Évite les doublons en cas de double-clic
    wizard ou de crash pipeline entre POST participation et save manifest.
    Retourne le dict brut de l'API ou None si aucun match.
    """
    if not (site_id and point and date_debut):
        return None
    point_norm = str(point).upper().strip()
    # Le format date_debut peut être datetime ou string ISO
    try:
        if hasattr(date_debut, "date"):
            target_day = date_debut.date().isoformat()
        else:
            target_day = str(date_debut)[:10]
    except Exception:
        return None

    def _same_night(p) -> bool:
        p_point = str(p.get("point") or "").upper().strip()
        p_date = str(p.get("date_debut") or "")[:10]
        return p_point == point_norm and p_date == target_day

    # 1. Participations du carré seulement (quelques pages au plus), au
    # lieu de tout le compte : 16 pages pour 1 500 nuits. On ne garde que
    # celles du compte du jeton.
    my_id = None
    try:
        me = client.me()
        my_id = str((me or {}).get("_id") or "") or None
    except Exception:
        my_id = None
    if my_id:
        try:
            saw_observer = False
            for p in client.iter_site_participations(site_id):
                obs = p.get("observateur")
                if obs:
                    saw_observer = True
                obs_id = obs.get("_id") if isinstance(obs, dict) \
                    else str(obs or "")
                if str(obs_id) != my_id:
                    continue
                if _same_night(p):
                    return p
            if saw_observer:
                return None
            # Réponse sans observateur : on ne peut pas trier, on parcourt
            # le compte plutôt que de conclure « absente ».
        except Exception:
            pass   # route absente ou refusée : parcours du compte

    # 2. Parcours de toutes les participations du compte.
    # ``strict`` : une recherche en échec lève, au lieu de valoir « rien
    # trouvé » (après une création sans réponse, conclure « absente » sur
    # un réseau instable ferait un doublon à la relance).
    try:
        for p in client.iter_participations(mine_only=True):
            # site peut être un ObjectId string ou un embedded dict
            site_ref = p.get("site")
            p_site_id = site_ref.get("_id") if isinstance(site_ref, dict) \
                else str(site_ref or "")
            if p_site_id != site_id:
                continue
            if _same_night(p):
                return p
    except Exception:
        if strict:
            raise
        return None
    return None


def _calendar_day(value) -> str | None:
    """Jour calendaire ``YYYY-MM-DD`` depuis datetime ou string ISO. None si vide."""
    if value is None:
        return None
    try:
        if hasattr(value, "date"):
            return value.date().isoformat()
        s = str(value).strip()
        return s[:10] if len(s) >= 10 else None
    except Exception:
        return None


def _participation_belongs_to_me(client, part_id) -> bool | None:
    """True si cet identifiant est éditable par le jeton courant.

    False : 403, 404, ou un autre observateur. None : réseau ou réponse
    illisible. Dans ce dernier cas on garde l'identifiant, pour ne pas
    créer un doublon sur son propre compte à cause d'un trou de réseau.
    """
    from vigiechiro_api import ForbiddenError, NotFoundError

    try:
        pobj = client.get_participation(part_id)
    except (ForbiddenError, NotFoundError):
        return False
    except Exception:
        return None
    raw = getattr(pobj, "raw", None)
    if not isinstance(raw, dict):
        raw = pobj if isinstance(pobj, dict) else None
    if not isinstance(raw, dict):
        return None
    obs = raw.get("observateur")
    obs_id = obs.get("_id") if isinstance(obs, dict) else obs
    if not obs_id:
        return None
    try:
        me = client.me() or {}
    except Exception:
        return None
    me_id = me.get("_id") or me.get("id")
    if not me_id:
        return None
    return str(obs_id) == str(me_id)


def _participation_id_is_stale(meta: dict, desired_debut) -> bool:
    """True si l'id stocké pointe vers une *autre* nuit que ``desired_debut``.

    Cas Jeanne : une participation a été créée avec les dates Summary (plusieurs
    jours), puis l'utilisateur corrige. Sans ce test, le pipeline réutilise
    l'ancienne participation (``vigiechiro_participation_id`` déjà en manifest).
    Sans date stockée, on ne casse pas : mieux un doublon évité qu'un faux drop.
    """
    desired = _calendar_day(desired_debut)
    if not desired or not isinstance(meta, dict):
        return False
    stored = _calendar_day(meta.get("vigiechiro_participation_date"))
    if stored is None:
        pp = meta.get("participation_payload") or {}
        if isinstance(pp, dict):
            stored = _calendar_day(pp.get("date_debut"))
    if stored is None:
        return False
    return stored != desired


def _participation_window(date_debut, date_fin=None):
    """Calcule ``(date_debut, date_fin)`` pour la création d'une participation.

    - ``date_fin`` fourni (wizard GUI) → inchangé.
    - sinon, on modélise une nuit : si ``date_debut`` est à MINUIT (on ne
      connaît que la date : match Suivi / --date CLI), on le décale à ~20:00 ;
      ``date_fin`` = 06:00, reporté au lendemain si nécessaire. Évite une
      participation de 6 h démarrant à minuit dans la base nationale.

    Fonction PURE → testable (voir tests/test_core.py :: TestParticipationWindow).
    """
    from datetime import timedelta
    if date_debut is None:
        return None, date_fin
    if date_fin is not None:
        return date_debut, date_fin
    if date_debut.hour == 0 and date_debut.minute == 0:
        date_debut = date_debut.replace(hour=20)
    date_fin = date_debut.replace(hour=6, minute=0, second=0, microsecond=0)
    if date_fin <= date_debut:
        date_fin = date_fin + timedelta(days=1)
    return date_debut, date_fin


def _sent_window_step(raw_debut, raw_fin, date_debut, date_fin, meteo) -> dict:
    """Étape ``participation_window`` : ce qui part vraiment au portail.

    ``raw_*`` : ce que la nuit connaît (formulaire, log, Summary, méta).
    ``date_*`` : ce que ``_participation_window`` envoie. Un écart est une
    heure par défaut.
    """
    meteo = meteo if isinstance(meteo, dict) else {}
    return {
        "step": "participation_window",
        "date_debut": date_debut.isoformat() if date_debut else None,
        "date_fin": date_fin.isoformat() if date_fin else None,
        "default_start": bool(raw_debut is not None
                              and date_debut != raw_debut),
        "default_end": bool(raw_fin is None and date_fin is not None),
        "temperature_debut": meteo.get("temperature_debut"),
        "temperature_fin": meteo.get("temperature_fin"),
    }


def format_sent_window(step: dict) -> str:
    """Ligne de journal de la fenêtre envoyée. Pas de tiret long."""
    def _when(value):
        try:
            return f"{datetime.fromisoformat(value):%Y-%m-%d %H:%M}"
        except (TypeError, ValueError):
            return "inconnu"

    def _temp(value):
        return "non renseignée" if value is None else f"{value} °C"

    text = (f"fenêtre envoyée : début {_when(step.get('date_debut'))}, "
            f"fin {_when(step.get('date_fin'))}")
    start, end = step.get("default_start"), step.get("default_end")
    if start and end:
        text += " (heures par défaut : aucune heure connue pour cette nuit)"
    elif start:
        text += " (heure de début par défaut : seule la date est connue)"
    elif end:
        text += " (heure de fin par défaut : aucune heure de fin connue)"
    return (f"{text}, T° début {_temp(step.get('temperature_debut'))}, "
            f"T° fin {_temp(step.get('temperature_fin'))}")


def site_number_key(value) -> str:
    """N° de carré sur 6 chiffres : ``12345`` et ``012345`` sont le même."""
    text = str(value or "").strip()
    return text.zfill(6) if text.isdigit() else text


def _site_id_matches_square(manifest_meta, numero) -> bool:
    """True si l'identifiant de carré mémorisé a été résolu pour ce n°.

    Un identifiant sans n° mémorisé (manifest plus ancien, point de la
    carte) n'est pas repris : il peut viser l'ancien carré d'une nuit
    corrigée à la main.
    """
    if not isinstance(manifest_meta, dict) or not manifest_meta.get(
            "vigiechiro_site_id"):
        return False
    stored = site_number_key(manifest_meta.get("vigiechiro_site_numero"))
    return bool(stored) and stored == site_number_key(numero)


def _resolve_site_id(client, m: Manifest, session: Path,
                     numero) -> tuple[str | None, str | None]:
    """Identifiant du carré n° ``numero``, mémorisé avec ce n°.

    Résolution globale : le carré peut appartenir à un AUTRE observateur
    (modèle v0.2, on dépose sa nuit sur le carré d'autrui). Retourne
    ``(site_id, None)`` ou ``(None, message)``.
    """
    match = client.find_site_by_numero(numero)
    if match is None:
        return None, (f"aucun carré Vigie-Chiro ne correspond au "
                      f"n° {numero} (ni dans vos sites, "
                      f"ni chez un autre observateur). Créez-le via "
                      f"l'onglet Carte si besoin.")
    m.set_meta(vigiechiro_site_id=match.id,
               vigiechiro_site_numero=site_number_key(numero))
    m.save(session)
    return match.id, None


def _remember_discarded_participation(meta: dict, part_id) -> None:
    """Note une participation écartée de cette nuit.

    Vérifier / Réparer ne la relit plus depuis le nom d'un tableur resté
    dans le dossier.
    """
    if not part_id or not isinstance(meta, dict):
        return
    ids = [str(x) for x in (meta.get("participations_ecartees") or []) if x]
    if str(part_id) not in ids:
        ids.append(str(part_id))
    meta["participations_ecartees"] = ids


def _resolve_upload_payload(participation_payload, manifest_meta) -> dict:
    """Wizard imbriqué, sinon cache manifest plat, toujours normalisé API."""
    from chiro_core import coerce_participation_payload
    raw = participation_payload if isinstance(participation_payload, dict) else {}
    if not raw and isinstance(manifest_meta, dict):
        raw = manifest_meta.get("participation_payload") or {}
    return coerce_participation_payload(raw)


def files_identity_conflict(session: Path, meta: SessionMeta, *,
                            data_k_first: bool = True,
                            point: str | None = None,
                            ) -> tuple[list[tuple[str, str, str]], dict | None]:
    """Écarts entre la méta et le nom d'un WAV de la nuit.

    Lit un seul nom (``chiro_core.sample_canonical_wav_name``), pas toute la
    nuit. ``point`` est le point gardé par le formulaire de participation :
    il part au portail en priorité. La méta ET ce point sont comparés aux
    fichiers. Avant, ce point remplaçait celui de la méta, et une méta Z4
    passait si le formulaire disait Z5. Retourne ``(écarts, identité
    lue)``. Nuit brute : ``([], None)``.
    """
    from dataclasses import replace

    from chiro_core import sample_canonical_wav_name
    from naming import identity_from_wav_name, identity_mismatches

    name = sample_canonical_wav_name(session, data_k_first=data_k_first)
    ident = identity_from_wav_name(name) if name else None
    if ident is None:
        return [], None
    from naming import FORM_POINT_LABEL

    diffs = identity_mismatches(meta, ident)
    meta_point = str(meta.n_point_fixe or "").strip().upper()
    if point and str(point).strip().upper() != meta_point:
        # Le formulaire dit autre chose que la méta : son point est
        # comparé à part. Identique à la méta, il ferait doublon.
        form = identity_mismatches(
            replace(meta, n_point_fixe=point, n_site_tadarida=None,
                    n_passage=None), ident)
        diffs += [(FORM_POINT_LABEL, m, f) for _label, m, f in form]
    return diffs, ident


def prep_action_lines(*, folder_name: str, canonical_name: str | None,
                      n_raw: int, n_canonical: int,
                      has_data_k: bool) -> list[str]:
    """Lignes « Actions » de la confirmation de Préparer.

    N'annonce que ce qui sera fait : la confirmation disait « renommage
    des 557 WAV » sur une nuit dont les 557 WAV étaient déjà renommés.
    """
    lines: list[str] = []
    if canonical_name and folder_name == canonical_name:
        lines.append("dossier déjà au nom canonique")
    elif canonical_name:
        lines.append(f"renommage du dossier en {canonical_name}")
    else:
        lines.append("renommage du dossier au format canonique")
    if n_raw:
        lines.append(f"renommage des {n_raw} WAV au format Vigie-Chiro")
    if n_canonical:
        lines.append(f"{n_canonical} WAV déjà au format Vigie-Chiro, inchangés")
    if has_data_k:
        lines.append("Data_k/ (TE×10) complété, les tranches déjà là sont gardées")
    else:
        lines.append("génération du dossier Data_k/ (TE×10)")
    lines.append("mise à jour du Suivi (s'il existe) et du registre")
    return lines


def align_manifest_on_files(manifest: Manifest, identity: dict) -> list[str]:
    """Reprend carré, point et passage des noms de fichiers dans le manifest.

    Aucun fichier n'est touché. Si le carré ou le point change, le GPS et la
    commune du point ne lui correspondent plus : ils sont retirés. Si le
    carré change, l'identifiant de carré du portail aussi. Le point mis en
    cache par le formulaire de participation suit, sinon il repartirait au
    portail à la place de celui des fichiers. Retourne les champs changés.
    """
    meta = manifest.meta
    changed: list[str] = []
    old_site = str(meta.get("n_site_tadarida") or "")
    old_point = str(meta.get("n_point_fixe") or "").upper()
    if old_site != identity["site"]:
        meta["n_site_tadarida"] = identity["site"]
        changed.append("carré")
        # Une participation ne change pas de carré sur le portail. Si le
        # manifest portait vraiment un autre carré, celle-ci est écartée :
        # l'Upload en créera une sur le bon. Un carré absent du manifest
        # n'est pas un changement (rien à écarter).
        if old_site:
            meta.pop("vigiechiro_site_id", None)
            meta.pop("vigiechiro_site_numero", None)
            old_part = meta.pop("vigiechiro_participation_id", None)
            if old_part:
                # Son tableur peut rester dans le dossier : Réparer ne
                # doit pas la rattacher de nouveau depuis ce nom.
                _remember_discarded_participation(meta, old_part)
                meta.pop("vigiechiro_participation_date", None)
                meta.pop("participation_point_pending", None)
                changed.append("participation de l'ancien carré écartée")
                # Sans ça, l'Upload répondait « déjà uploadé » et l'attente
                # « pas encore envoyée » : la nuit tournait en boucle.
                for flag in ("uploaded", "analyzed"):
                    if manifest.flags.get(flag):
                        manifest.flags[flag] = False
    if old_point != identity["point"]:
        meta["n_point_fixe"] = identity["point"]
        changed.append("point")
        if old_point and meta.get("vigiechiro_participation_id"):
            # Le point de la participation existante est corrigé une fois,
            # au prochain Upload (PATCH du point seul).
            meta["participation_point_pending"] = identity["point"]
    if changed:
        for key in ("point_lat", "point_lon", "point_commune",
                    "point_provenance"):
            meta.pop(key, None)
    try:
        old_pass = int(meta.get("n_passage"))
    except (TypeError, ValueError):
        old_pass = None
    if old_pass != identity["passage"]:
        meta["n_passage"] = identity["passage"]
        changed.append("passage")
    pp = meta.get("participation_payload")
    if isinstance(pp, dict) and pp.get("point") and \
            str(pp["point"]).upper() != identity["point"]:
        pp["point"] = identity["point"]
        if "point" not in changed:
            changed.append("point du formulaire de participation")
    return changed


def meta_is_complete_for_batch(meta) -> bool:
    """Vrai si la meta a tous les champs requis pour le renommage."""
    if meta is None:
        return False
    return all([
        meta.date_debut is not None,
        bool(meta.n_site_tadarida),
        bool(meta.n_point_fixe),
        meta.n_passage is not None,
        meta.n_enregistreur is not None,
        bool(meta.n_serie),
    ])


def resolve_meta_for_batch(session: Path):
    """Meta de cette session pour un lot.

    Un manifest déjà rempli (date, carré, point, passage) est repris tel quel.
    Le point actif n'est pas lu : la dernière création de point ne remplace
    pas une nuit déjà renseignée.
    """
    session = Path(session)
    try:
        m = Manifest.load(session)
        if m and m.meta:
            raw_date = m.meta.get("date_debut")
            dt = datetime.fromisoformat(raw_date) if raw_date else None
            meta = SessionMeta(
                date_debut=dt,
                n_site_tadarida=m.meta.get("n_site_tadarida"),
                n_point_fixe=m.meta.get("n_point_fixe"),
                n_passage=m.meta.get("n_passage"),
                n_enregistreur=m.meta.get("n_enregistreur"),
                n_serie=m.meta.get("n_serie"),
                nom_contrat=m.meta.get("nom_contrat"),
            )
            if (meta.date_debut and meta.n_site_tadarida and meta.n_point_fixe
                    and meta.n_passage is not None):
                return meta
    except Exception:
        import logging
        logging.getLogger("chirotool.batch").exception(
            "manifest illisible pour le batch : %s", session)
    try:
        from rename import try_auto_meta
        auto, _msgs = try_auto_meta(session)
        if meta_is_complete_for_batch(auto):
            return auto
    except Exception:
        import logging
        logging.getLogger("chirotool.batch").exception(
            "auto-métadonnées en échec pour le batch : %s", session)
    return None


def _sync_participation_fields(client, participation_id, pp: dict) -> None:
    """PATCH meteo / matériel / dates. Fusionne avec le serveur (Eve remplace le nested)."""
    if not participation_id or not pp:
        return
    from chiro_core import coerce_participation_payload, server_fields_from_participation

    local = coerce_participation_payload(pp)
    meteo = local.get("meteo") if isinstance(local.get("meteo"), dict) else pp.get("meteo")
    configuration = (
        local.get("configuration")
        if isinstance(local.get("configuration"), dict)
        else pp.get("configuration")
    )
    date_debut = local.get("date_debut") or pp.get("date_debut")
    date_fin = local.get("date_fin") or pp.get("date_fin")
    if not meteo and not configuration and not date_debut:
        return

    server: dict = {}
    getter = getattr(client, "get_participation", None)
    if meteo or configuration:
        if not callable(getter):
            raise RuntimeError("PATCH annulé : lecture de la participation indisponible")
        try:
            pobj = getter(participation_id)
            raw = getattr(pobj, "raw", None)
            if isinstance(raw, dict):
                server = server_fields_from_participation(raw)
            elif isinstance(pobj, dict):
                server = server_fields_from_participation(pobj)
            else:
                raise ValueError("réponse participation invalide")
        except Exception as exc:
            raise RuntimeError(
                "PATCH annulé : impossible de lire les champs du portail"
            ) from exc

    merged_meteo = None
    if isinstance(meteo, dict) and meteo:
        merged_meteo = dict(server.get("meteo") or {})
        merged_meteo.update({k: v for k, v in meteo.items() if v is not None})
    merged_cfg = None
    if isinstance(configuration, dict) and configuration:
        merged_cfg = dict(server.get("configuration") or {})
        merged_cfg.update(
            {k: v for k, v in configuration.items() if v not in (None, "")}
        )

    client.edit_participation(
        participation_id,
        date_debut=date_debut,
        date_fin=date_fin,
        point=pp.get("point") or local.get("point"),
        meteo=merged_meteo or None,
        configuration=merged_cfg or None,
        commentaire=pp.get("commentaire"),
    )


def resolve_meta(
    session: Path,
    cli_args: argparse.Namespace,
) -> tuple[SessionMeta | None, list[str]]:
    """
    Essaie de construire un SessionMeta à partir de plusieurs sources :
      1. Arguments CLI explicites
      2. Manifest existant
      3. Auto-résolution via le Suivi (nom dossier / série WAV / Summary.txt)

    Retourne (meta, messages). meta=None si impossible.
    """
    msgs: list[str] = []

    # 1. Arguments CLI
    cli_has_all = all([
        cli_args.site, cli_args.point, cli_args.pass_num is not None,
        cli_args.enr is not None, cli_args.serial, cli_args.date,
    ])
    if cli_has_all:
        try:
            dt = datetime.strptime(cli_args.date, "%Y-%m-%d")
        except ValueError:
            msgs.append(f"date invalide : {cli_args.date!r}")
            return None, msgs
        meta = SessionMeta(
            date_debut=dt,
            n_site_tadarida=str(cli_args.site).zfill(6),
            n_point_fixe=cli_args.point,
            n_passage=cli_args.pass_num,
            n_enregistreur=cli_args.enr,
            n_serie=cli_args.serial,
            nom_contrat=cli_args.contrat,
        )
        msgs.append("meta issues des arguments CLI")
        return meta, msgs

    # 2. Manifest
    m = Manifest.load(session)
    if m and m.meta and all(k in m.meta for k in
                            ("n_site_tadarida", "n_point_fixe", "n_passage",
                             "n_enregistreur", "n_serie", "date_debut")):
        try:
            dt = datetime.fromisoformat(m.meta["date_debut"])
        except (TypeError, ValueError):
            dt = None
        if dt:
            meta = SessionMeta(
                date_debut=dt,
                n_site_tadarida=m.meta["n_site_tadarida"],
                n_point_fixe=m.meta["n_point_fixe"],
                n_passage=int(m.meta["n_passage"]),
                n_enregistreur=int(m.meta["n_enregistreur"]),
                n_serie=m.meta["n_serie"],
                nom_contrat=m.meta.get("nom_contrat"),
            )
            msgs.append("meta issue du manifest existant")
            try:
                from rename import inspect_summary_vs_wav
                info = inspect_summary_vs_wav(session)
                if info.get("warning"):
                    msgs.append(info["warning"].splitlines()[0])
                if info.get("prefer_wav") and info.get("wav_min"):
                    meta.date_debut = info["wav_min"]
            except Exception:
                pass
            return meta, msgs

    # 3. Auto via Suivi
    try:
        from rename import try_auto_meta
        meta, auto_msgs = try_auto_meta(session)
        msgs.extend(auto_msgs)
        return meta, msgs
    except Exception as e:
        msgs.append(f"auto-résolution en échec : {e}")
        return None, msgs


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------

class PipelineResult:
    def __init__(self):
        self.stopped_at: str | None = None     # phase où on s'est arrêté
        self.waiting_for: str | None = None    # intervention humaine attendue
        self.phases_done: list[str] = []
        self.errors: list[str] = []
        self.final_session_path: Path | None = None

    def to_dict(self) -> dict:
        return {
            "stopped_at": self.stopped_at,
            "waiting_for": self.waiting_for,
            "phases_done": self.phases_done,
            "errors": self.errors,
            "final_session_path": str(self.final_session_path) if self.final_session_path else None,
        }


TE10_INTERRUPTED_UPLOAD_MSG = (
    "TE×10 interrompu : l'expansion de cette nuit a été coupée (ChiroTool "
    "fermé ou PC éteint), Data_k est incomplet. Rien n'est envoyé. Relancer "
    "▶ Préparer, qui reprend l'expansion, puis l'Upload."
)


def _drop_te10_marker(m: Manifest) -> None:
    """Retire la marque « en cours » de l'expansion qui se termine.

    C'est la dernière action te10 « en cours » : le statut final est
    enregistré à sa place. Une marque plus ancienne vient d'une expansion
    coupée puis reprise : elle devient une erreur, l'historique garde la
    coupure.
    """
    idx = None
    for i in range(len(m.actions) - 1, -1, -1):
        a = m.actions[i]
        if a.type == "te10" and a.status == TE10_IN_PROGRESS:
            idx = i
            break
    if idx is None:
        return
    del m.actions[idx]
    for a in m.actions:
        if a.type == "te10" and a.status == TE10_IN_PROGRESS:
            a.status = "error"
            a.notes = a.notes or (
                "expansion interrompue (ChiroTool fermé ou PC éteint), "
                "reprise ensuite par Préparer")


def run_phase_prep(session: Path, meta: SessionMeta, dry_run: bool,
                    force: bool, progress=None) -> dict:
    """Phase 1 : renommage + TE×10 + update Suivi local.

    ``progress`` : callback ``(done, total, label)`` appelé pendant TE×10
    pour alimenter la barre de progression GUI. Le renommage est trop rapide
    pour mériter un tracking (souvent < 1s même sur 2000 WAV) — on signale
    juste "rename en cours" puis "TE×10 en cours" via le label.
    """
    from rename import rename_session
    from te10 import process_folder

    out: dict = {"phase": "prep", "steps": []}

    # Déjà renommée et déjà expansée : ne pas reparcourir les WAV.
    # Une nuit seulement renommée continue vers TE×10 (reprise normale).
    # Une expansion coupée (marque « en cours ») se reprend toujours.
    if not force:
        done = Manifest.load(session)
        if (done is not None and done.is_done("rename") and done.is_done("te10")
                and not te10_interrupted(done)):
            print("  déjà préparée : renommage et expansion sont faits.")
            out["skipped"] = "déjà préparée"
            out["already_done"] = True
            return out

    # WAV déjà en expansion de temps (fréquence déjà divisée par 10) : même
    # règle que le scan. Les réexpanser donnait des tranches à 3 840 Hz
    # nommées …_000_000.wav. Rien n'est renommé ni écrit.
    src_dir = session if _dir_has_wavs(session) else _find_raw_wav_subdir(session)
    if src_dir is not None and wav_dir_looks_time_expanded(src_dir):
        out["error"] = (
            "ces WAV semblent déjà en TE×10 (fréquence d'échantillonnage "
            "déjà divisée par 10) : ChiroTool ne les réexpanse pas. Rien "
            "n'a été renommé ni écrit dans Data_k."
        )
        out["already_time_expanded"] = True
        return out

    # 1.a : renommage
    if progress is not None:
        progress(0, 100, "rename")
    r = rename_session(session, meta, dry_run=dry_run, rename_folder=True, force=force)
    out["steps"].append({"step": "rename", **r})
    if r.get("errors"):
        out["error"] = "Renommage refusé : " + " ; ".join(
            str(e) for e in r["errors"])
        return out
    # Renommage de DOSSIER échoué mais WAV OK : non bloquant, on remonte le
    # message et on poursuit le TE×10 sur le dossier réel (final_session_path).
    if r.get("warnings"):
        out.setdefault("warnings", []).extend(r["warnings"])
        if any("déjà renommé" in str(w) for w in r["warnings"]):
            print("  renommage déjà fait. Expansion seulement.")
            out["rename_already"] = True
    final = Path(r.get("final_session_path") or session)

    # 1.b : TE×10 — progress fin tranche par fichier traité
    wav_dir = final if _dir_has_wavs(final) else _find_raw_wav_subdir(final)
    if wav_dir is None:
        out["error"] = "aucun WAV trouvé pour TE×10"
        return out
    te_out = final / "Data_k"
    te_jobs = max(1, (os.cpu_count() or 2) - 1)
    # Marque « expansion en cours », écrite AVANT d'expanser. Si le PC
    # s'éteint ou si ChiroTool est fermé, elle reste : la nuit est « TE×10
    # interrompu », Upload est refusé et Préparer reprend l'expansion.
    if not dry_run:
        try:
            m_start = Manifest.load_or_create(final)
        except ManifestUnreadableError as e:
            out["error"] = str(e)
            out["final_session_path"] = str(final)
            return out
        m_start.record_action(
            "te10", status=TE10_IN_PROGRESS,
            params={"factor": 10, "segment_s": 5.0},
            tool_version=TOOL_VERSION,
        )
        m_start.flags["te10_done"] = False
        m_start.save(final)
    te_r = process_folder(wav_dir, te_out, factor=10, segment_s=5.0,
                          jobs=te_jobs, dry_run=dry_run, overwrite=False,
                          progress=progress)
    out["steps"].append({"step": "te10", **te_r})
    # Tranches écartées (deux tranches au même nom) : la fenêtre finit
    # « avec avertissements », jamais une perte silencieuse.
    if te_r.get("warnings"):
        out.setdefault("warnings", []).extend(te_r["warnings"])

    # 1.c : manifest + journal campagne + vérification indépendante.
    # Un Data_k sans WAV n'est pas une préparation réussie : le drapeau
    # te10 reste faux, et le Suivi n'est pas marqué pré-traitement OK.
    rename_status = "ok"
    te_status = "ok"
    te_notes = None
    rename_notes = None
    if not dry_run and "error" not in te_r:
        try:
            m = Manifest.load_or_create(final)
        except ManifestUnreadableError as e:
            out["error"] = str(e)
            out["final_session_path"] = str(final)
            return out
        # -- rename : verif indépendante --
        try:
            vr = verify_rename(final, expected_serial=meta.n_serie)
            rename_status = "ok" if vr.ok else "verify_failed"
            rename_notes = vr.short() if not vr.ok else None
        except Exception as e:
            rename_status = "error"
            rename_notes = f"verify crash: {e}"
        m.record_action(
            "rename", status=rename_status, notes=rename_notes,
            params={"prefix_meta": meta.n_site_tadarida},
            stats={"n_planned": r.get("n_planned"), "executed": r.get("executed")},
            tool_version=TOOL_VERSION,
        )
        log_to_campaign(final, phase="prep", action="rename",
                        status=rename_status,
                        stats={"n_planned": r.get("n_planned"),
                               "executed": r.get("executed")},
                        notes=rename_notes,
                        tool_version=TOOL_VERSION)

        # -- te10 : verif indépendante --
        try:
            vt = verify_te10(final)
            te_status = "ok" if vt.ok else "verify_failed"
            te_notes = vt.short() if not vt.ok else None
        except Exception as e:
            te_status = "error"
            te_notes = f"verify crash: {e}"
        # Ceinture + bretelles : si le backend a signalé des erreurs d'écriture
        # ou de planification (fichier verrouillé, disque plein…), on refuse le
        # "ok" même si la vérif globale passe → l'étape reste reprenable.
        if te_r.get("errors", 0) > 0 and te_status == "ok":
            te_status = "error"
            te_notes = f"{te_r['errors']} erreur(s) TE×10 signalée(s) par le backend"
        if te_r.get("written", 0) < te_r.get("n_planned_segments", 0):
            warning = (
                f"TE×10 : {te_r.get('written', 0)}/{te_r['n_planned_segments']} "
                f"tranches écrites, {te_r.get('skipped', 0)} ignorées car déjà présentes. "
                "Reprise possible ; couverture contrôlée par vérification indépendante."
            )
            te_notes = f"{te_notes}; {warning}" if te_notes else warning
            out.setdefault("warnings", []).append(warning)
        if not _dir_has_wavs(te_out):
            te_status = "error"
            empty_note = (
                "Data_k ne contient aucun WAV. La préparation n'est pas un succès."
            )
            te_notes = f"{te_notes}; {empty_note}" if te_notes else empty_note
        # Le statut final remplace la marque « en cours » de cette expansion.
        _drop_te10_marker(m)
        m.record_action(
            "te10", status=te_status, notes=te_notes,
            params={"factor": 10, "segment_s": 5.0},
            stats={"n_source_wavs": te_r.get("n_source_wavs"),
                   "n_segments": te_r.get("n_planned_segments"),
                   "written": te_r.get("written", 0),
                   "skipped": te_r.get("skipped", 0)},
            tool_version=TOOL_VERSION,
        )
        m.save(final)
        log_to_campaign(final, phase="prep", action="te10",
                        status=te_status,
                        stats={"n_source_wavs": te_r.get("n_source_wavs"),
                               "written": te_r.get("written", 0)},
                        notes=te_notes,
                        tool_version=TOOL_VERSION)
    elif not dry_run:
        # Moteur en échec (aucun WAV lisible, dossier refusé…) : ce n'est
        # pas une coupure. La marque « en cours » devient une erreur.
        try:
            m = Manifest.load_or_create(final)
            _drop_te10_marker(m)
            m.record_action(
                "te10", status="error", notes=str(te_r.get("error")),
                params={"factor": 10, "segment_s": 5.0},
                tool_version=TOOL_VERSION,
            )
            m.save(final)
        except (ManifestUnreadableError, OSError) as e:
            out.setdefault("warnings", []).append(
                f"manifest non mis à jour après l'échec de l'expansion : {e}")

    if te_r.get("error"):
        out["error"] = (
            f"Préparation en échec : {te_r['error']}. "
            "Data_k n'est pas un succès."
        )
    elif not dry_run and (rename_status != "ok" or te_status != "ok"):
        detail = te_notes or rename_notes or "vérification en échec"
        out["error"] = (
            f"Préparation en échec : rename={rename_status}, te10={te_status}. "
            f"{detail}"
        )

    # 1.d : Suivi seulement si la préparation a produit un Data_k utilisable.
    if "error" in out:
        out["final_session_path"] = str(final)
        return out
    try:
        from suivi import _default_path
        from suivi_write import SuiviWriter, RowKey, SuiviFileLockedError
        suivi_path = _default_path(meta.date_debut.year if meta.date_debut else None)
        if suivi_path.is_file():
            w = SuiviWriter(suivi_path)
            key = RowKey(
                nom_contrat=meta.nom_contrat,
                date_debut=meta.date_debut,
                n_site_tadarida=meta.n_site_tadarida,
                n_point_fixe=meta.n_point_fixe,
                n_passage=meta.n_passage,
                n_enregistreur=meta.n_enregistreur,
            )
            if not dry_run:
                res = w.update_row(
                    key,
                    {"flag_lupas_kaleidoscope": True,
                     "n_serie": meta.n_serie,
                     "etat": "pré-traitement OK"},
                    create_if_missing=True,
                )
                out["steps"].append({"step": "suivi_write", **res})
            else:
                out["steps"].append({"step": "suivi_write", "dry_run": True})
    except SuiviFileLockedError as e:
        out["steps"].append({"step": "suivi_write", "warning": str(e)})
    except Exception as e:
        out["steps"].append({"step": "suivi_write", "warning": f"skipped: {e}"})

    out["final_session_path"] = str(final)
    return out


def _send_pending_point(m: Manifest, session: Path, token: str,
                        out: dict) -> None:
    """Envoie une fois le point corrigé par un alignement sur les fichiers.

    Aussi pour une nuit déjà envoyée : la participation existe, seul son
    point change. En échec, la clé reste et l'Upload suivant réessaie.
    """
    pending_point = (m.meta or {}).get("participation_point_pending")
    part_id = (m.meta or {}).get("vigiechiro_participation_id")
    if not (pending_point and part_id and token):
        return
    from vigiechiro_api import VigieChiroClient
    try:
        VigieChiroClient(token).edit_participation(
            part_id, point=pending_point)
        m.meta.pop("participation_point_pending", None)
        m.save(session)
        out.setdefault("steps", []).append(
            {"step": "patch_point", "point": pending_point})
        print(f"  point de la participation corrigé : {pending_point}",
              flush=True)
    except Exception as e:
        print(f"  ⚠ point de la participation non corrigé : {e}",
              flush=True)
        out.setdefault("warnings", []).append(
            f"point de la participation non corrigé sur le portail "
            f"({pending_point}) : {e}")


def run_phase_upload(session: Path, meta: SessionMeta, dry_run: bool,
                     token: str | None,
                     participation_payload: dict | None = None,
                     progress=None,
                     max_workers: int = 4) -> dict:
    """Phase 2 : create_participation + upload WAVs + trigger_compute.

    Args:
        progress: callback optionnel `progress(done, total, phase_label)`
                  appelé depuis le thread worker à chaque WAV uploadé.
                  Thread-safe : la GUI wrappera via after(0, ...) côté
                  appelant.
        max_workers: nombre de connexions simultanées S3 (défaut 4). Sur
                     fibre avec bande passante montante correcte, 4 est un
                     bon compromis (n'étouffe pas l'API Eve pour les
                     POST /fichiers, et sature la bande passante montante
                     de la plupart des connexions BE).
    """
    out: dict = {"phase": "upload", "steps": []}

    if token is None:
        return {"phase": "upload", "error": "aucun token API, phase upload requiert --use-api"}

    from vigiechiro_api import VigieChiroClient

    try:
        m = Manifest.load_or_create(session)
    except ManifestUnreadableError as e:
        return {"phase": "upload", "error": str(e)}
    if m.is_done("upload"):
        out["skipped"] = "déjà uploadé selon le manifest"
        # Lot relancé : une nuit envoyée sans son tableur passe encore
        # par l'attente et le téléchargement (batch_needs_wait_fetch).
        out["already_uploaded"] = True
        done_id = (m.meta or {}).get("vigiechiro_participation_id")
        if done_id:
            from repair import find_local_observations_xlsx
            out["participation_id"] = done_id
            out["has_xlsx"] = find_local_observations_xlsx(
                session, participation_id=done_id) is not None
        if not dry_run:
            _send_pending_point(m, session, token, out)
        return out

    # Préparer coupé pendant l'expansion : Data_k est partiel. L'envoyer
    # marquerait la nuit envoyée, et les tranches manquantes ne partiraient
    # jamais. Rien n'est demandé au portail.
    if te10_interrupted(m):
        return {"phase": "upload", "error": TE10_INTERRUPTED_UPLOAD_MSG,
                "te10_interrupted": True}

    # Avant toute création de participation. Un dossier Data_k vide ne doit
    # pas être lu comme « tout est déjà sur le serveur » (pastille analysée
    # alors que rien n'est parti).
    data_k_now = session / "Data_k"
    if not data_k_now.is_dir():
        return {"phase": "upload", "error": f"Data_k/ introuvable : {data_k_now}"}
    if not any(data_k_now.glob("*.wav")):
        return {
            "phase": "upload",
            "error": (
                "Data_k ne contient aucun WAV. Rien n'est envoyé, "
                "et la nuit n'est pas marquée envoyée."
            ),
        }

    # Avant tout appel au portail : la méta (et le point du formulaire de
    # participation, qui part en priorité) doit suivre les noms de Data_k.
    # Sinon la participation est créée en Z4 avec des WAV nommés Z5
    # (retour terrain 2026-11-23). Un lot passe à la nuit suivante.
    from naming import format_identity_mismatches, point_accepted_by_portal
    if meta.n_point_fixe and not point_accepted_by_portal(meta.n_point_fixe):
        return {"phase": "upload", "error": (
            f"le point {meta.n_point_fixe} est refusé par le portail "
            "Vigie-Chiro (A1 à H2, ou Z suivi d'un nombre). Rien n'est "
            "envoyé : chaque fichier serait refusé.")}
    pp_early = _resolve_upload_payload(
        participation_payload, m.meta if m else None)
    diffs, _ident = files_identity_conflict(
        session, meta, data_k_first=True, point=pp_early.get("point"))
    if diffs:
        return {
            "phase": "upload",
            "error": (
                "Les métadonnées ne suivent pas les fichiers de Data_k : "
                f"{format_identity_mismatches(diffs)}. Rien n'est envoyé. "
                "Aligne les métadonnées sur les fichiers (✎ Métadonnées), "
                "puis relance."
            ),
            "identity_conflict": True,
        }

    # Besoin de l'ID site Vigie-Chiro (pas juste le n° Tadarida)
    # On le récupère depuis le manifest (si stocké) ou via API (cherche par numéro)
    site_id = m.meta.get("vigiechiro_site_id") if m.meta else None
    if not site_id:
        if dry_run:
            out["steps"].append({"step": "resolve_site_id",
                                 "dry_run": True,
                                 "note": f"devra chercher site n°{meta.n_site_tadarida} via API"})
            return out
        site_id, site_err = _resolve_site_id(
            VigieChiroClient(token), m, session, meta.n_site_tadarida)
        if site_err:
            return {"phase": "upload", "error": site_err}
    out["steps"].append({"step": "resolve_site_id", "site_id": site_id})

    # create_participation
    part_id = m.meta.get("vigiechiro_participation_id")
    pp = _resolve_upload_payload(participation_payload, m.meta)
    desired_debut = pp.get("date_debut") or meta.date_debut
    if part_id and _participation_id_is_stale(m.meta, desired_debut):
        out["steps"].append({
            "step": "drop_stale_participation",
            "old_id": part_id,
            "old_day": _calendar_day(
                m.meta.get("vigiechiro_participation_date")
                or (m.meta.get("participation_payload") or {}).get("date_debut")
            ),
            "desired_day": _calendar_day(desired_debut),
        })
        _remember_discarded_participation(m.meta, part_id)
        part_id = None
        # set_meta ignore les None : il faut retirer les clés.
        m.meta.pop("vigiechiro_participation_id", None)
        m.meta.pop("vigiechiro_participation_date", None)
        m.save(session)
    # Export vers un autre compte : le manifeste emporte l'identifiant de
    # l'expéditeur. Pousser les WAV dessus est refusé par le portail
    # (pas le même propriétaire) et la nuit reste bloquée. On crée alors
    # la participation sur le compte qui envoie.
    if part_id and not dry_run:
        owner_client = VigieChiroClient(token)
        if _participation_belongs_to_me(owner_client, part_id) is False:
            out["steps"].append({
                "step": "drop_foreign_participation",
                "old_id": part_id,
            })
            print(
                "  ⚠ la participation enregistrée n'est pas sur ce compte. "
                "Une participation est créée pour cet envoi.",
                flush=True,
            )
            _remember_discarded_participation(m.meta, part_id)
            part_id = None
            m.meta.pop("vigiechiro_participation_id", None)
            m.meta.pop("vigiechiro_participation_date", None)
            m.save(session)
    if not part_id:
        if dry_run:
            out["steps"].append({"step": "create_participation", "dry_run": True,
                                 "payload": {"site": site_id, "point": meta.n_point_fixe,
                                             "date_debut": meta.date_debut.isoformat() if meta.date_debut else None}})
            return out
        # Payload enrichi (wizard GUI) ou défauts
        date_debut = desired_debut
        # Fenêtre temporelle (helper pur testable). Le dédoublonnage matche par
        # JOUR calendaire (cf _find_existing_participation), donc décaler l'heure
        # dans la même journée ne casse pas la détection de doublon.
        date_debut, date_fin = _participation_window(date_debut, pp.get("date_fin"))

        client = VigieChiroClient(token)

        # L'identifiant de carré mémorisé (point de la carte, Upload
        # précédent) n'est repris que s'il a été résolu pour CE n° de
        # carré. Un carré corrigé à la main créait la participation sur
        # l'ancien. Une seule requête, ici, au moment de créer.
        if not _site_id_matches_square(m.meta, meta.n_site_tadarida):
            old_site_id = site_id
            site_id, site_err = _resolve_site_id(
                client, m, session, meta.n_site_tadarida)
            if site_err:
                return {"phase": "upload", "error": site_err}
            if site_id != old_site_id:
                print(f"  identifiant du carré {meta.n_site_tadarida} relu "
                      "sur le portail (celui enregistré visait un autre "
                      "carré)", flush=True)
            out["steps"].append({"step": "resolve_site_id",
                                 "site_id": site_id,
                                 "replaced": old_site_id})

        # --- Détection de doublon AVANT la création ---
        # Protection contre les double-cliques et reprises après crash : si
        # une participation existe déjà sur (site_id, date_debut, point), on
        # la réutilise au lieu d'en créer une seconde qui polluerait la base
        # Vigie-Chiro. Les participations mal synchronisées côté manifest
        # (vigiechiro_participation_id absent mais créée côté serveur) sont
        # rattrapées ici.
        try:
            same_day_existing = _find_existing_participation(
                client, site_id=site_id, point=meta.n_point_fixe,
                date_debut=date_debut,
            )
            if same_day_existing:
                part_id_existing = same_day_existing.get("_id") or \
                    same_day_existing.get("id")
                if part_id_existing:
                    print(
                        f"  ⚠ participation existante détectée "
                        f"(ID={part_id_existing}), réutilisée au lieu d'en "
                        f"créer une seconde.",
                        flush=True,
                    )
                    out["steps"].append({
                        "step": "reuse_existing_participation",
                        "participation_id": part_id_existing,
                    })
                    m.set_meta(
                        vigiechiro_participation_id=part_id_existing,
                        vigiechiro_participation_date=_calendar_day(date_debut),
                    )
                    m.save(session)
                    part_id = part_id_existing
        except Exception as e:
            # Doublon non détecté par erreur réseau → on log mais on continue
            print(f"  (détection doublon impossible : {e})", flush=True)

        if part_id:
            # Réutilisation validée, on saute create_participation
            out["steps"].append({"step": "create_participation",
                                 "reused": True,
                                 "participation_id": part_id})
            try:
                _sync_participation_fields(client, part_id, pp)
                out["steps"].append({"step": "sync_participation_fields"})
            except Exception as e:
                print(f"  (sync métadonnées participation : {e})", flush=True)
                out["steps"].append({
                    "step": "sync_participation_fields", "warning": str(e),
                })
        else:
            # Ce qui part vraiment au portail, dans le journal : une heure
            # par défaut (20:00, 06:00) ne doit plus passer inaperçue.
            window = _sent_window_step(
                desired_debut, pp.get("date_fin"), date_debut, date_fin,
                pp.get("meteo"))
            out["steps"].append(window)
            print(f"  {format_sent_window(window)}", flush=True)
            try:
                part = client.create_participation(
                    site_id,
                    date_debut=date_debut,
                    date_fin=date_fin,
                    point=pp.get("point") or meta.n_point_fixe,
                    meteo=pp.get("meteo"),
                    configuration=pp.get("configuration"),
                    commentaire=pp.get("commentaire"),
                )
            except Exception as e:
                from vigiechiro_api import (
                    ApiError, NetworkError, TokenExpiredError)
                # Seuls un délai dépassé ou une erreur 5xx sont ambigus. Un
                # refus 4xx (droits, protocole) remonte tel quel.
                ambiguous = isinstance(e, NetworkError) or (
                    isinstance(e, ApiError) and str(e).startswith("HTTP 5"))
                if isinstance(e, TokenExpiredError) or not ambiguous:
                    raise
                # Délai dépassé ou erreur 5xx : le serveur a peut-être créé
                # la participation. On regarde avant de conclure, sans
                # jamais relancer la création à l'aveugle.
                try:
                    found = _find_existing_participation(
                        client, site_id=site_id,
                        point=pp.get("point") or meta.n_point_fixe,
                        date_debut=date_debut, strict=True)
                except Exception as e2:
                    return {"phase": "upload", "error": (
                        f"création de la participation sans réponse du "
                        f"portail ({e}), et vérification impossible "
                        f"({e2}). Avant de relancer ☁ Upload, regarde sur "
                        f"le portail si la nuit existe déjà : sinon elle "
                        f"serait créée deux fois.")}
                if not found:
                    return {"phase": "upload", "error": (
                        f"création de la participation sans réponse du "
                        f"portail ({e}). Aucune participation trouvée pour "
                        f"cette nuit : relance ☁ Upload plus tard.")}
                print("  ⚠ réponse du portail perdue, mais la participation "
                      "a bien été créée : elle est reprise.", flush=True)
                part = found
            part_id = part.get("_id") or part.get("id")
            if not part_id:
                return {"phase": "upload", "error": f"pas d'_id dans la réponse : {part}"}
            m.set_meta(
                vigiechiro_participation_id=part_id,
                vigiechiro_participation_date=_calendar_day(date_debut),
            )
            m.save(session)
            out["steps"].append({"step": "create_participation",
                                 "participation_id": part_id})
    elif part_id and not dry_run and (pp.get("meteo") or pp.get("configuration")):
        # Reprise / batch : la participation existe, on pousse quand même
        # les T° et le matériel saisis dans ChiroTool.
        try:
            client = VigieChiroClient(token)
            _sync_participation_fields(client, part_id, pp)
            out["steps"].append({"step": "sync_participation_fields"})
        except Exception as e:
            print(f"  (sync métadonnées participation : {e})", flush=True)
            out["steps"].append({
                "step": "sync_participation_fields", "warning": str(e),
            })

    # Point corrigé par un alignement sur les fichiers : envoyé une fois,
    # seul. Pas de PATCH à chaque reprise d'Upload.
    if part_id and not dry_run:
        _send_pending_point(m, session, token, out)

    # Le dossier a déjà été contrôlé avant toute création de participation.
    data_k = session / "Data_k"
    local_all = sorted(data_k.glob("*.wav"))
    wavs = list(local_all)
    n_local = len(local_all)
    out["steps"].append({"step": "list_wavs", "n": n_local})

    if dry_run:
        out["steps"].append({"step": "upload_wavs", "dry_run": True,
                             "would_upload": n_local})
    else:
        client = VigieChiroClient(token)
        uploaded: list[str] = []
        failed: list[tuple[str, str]] = []

        # Nuit déjà analysée : même raccourci que Vérifier / Réparer.
        # Une lecture d'état en échec ne saute pas le listing, et un
        # jeton expiré arrête le lot avant tout envoi.
        etat_u = ""
        try:
            status = client.participation_status(part_id)
            if isinstance(status, dict):
                etat_u = (status.get("etat") or "").strip().upper()
        except Exception as exc:
            from vigiechiro_api import TokenExpiredError
            if isinstance(exc, TokenExpiredError):
                return {
                    "phase": "upload",
                    "error": str(exc),
                    "stop_batch": True,
                }
            etat_u = ""
        if etat_u in ("TERMINE", "FINI"):
            from repair import find_local_observations_xlsx
            # Seul le tableur de CETTE participation compte : celui d'une
            # participation écartée ne doit pas sauter le téléchargement.
            has_xlsx = find_local_observations_xlsx(
                session, participation_id=part_id) is not None
            print(
                "  nuit déjà analysée sur le portail "
                f"({etat_u}) : pas de comparaison des WAV",
                flush=True,
            )
            out["steps"].append({
                "step": "skip_wav_listing",
                "reason": "etat_terminal",
                "etat": etat_u,
                "has_xlsx": has_xlsx,
            })
            out["already_analyzed"] = True
            out["skip_wait"] = True
            out["etat"] = etat_u
            if has_xlsx:
                out["fetch_skipped"] = True
                m.record_action(
                    "upload",
                    status="ok",
                    params={"participation_id": part_id},
                    stats={
                        "etat": etat_u,
                        "coverage_skipped": True,
                        "has_xlsx": True,
                        "n_wavs": n_local,
                    },
                    notes=(
                        "nuit déjà analysée sur le portail, "
                        "tableur local présent, pas de comparaison des WAV"
                    ),
                    tool_version=TOOL_VERSION,
                )
                m.save(session)
                log_to_campaign(
                    session, phase="upload", action="upload_wavs",
                    status="ok",
                    stats={"etat": etat_u, "coverage_skipped": True},
                    tool_version=TOOL_VERSION,
                )
            else:
                out["fetch_without_wait"] = True
                print(
                    "  tableur absent : téléchargement sans attendre Tadarida",
                    flush=True,
                )
            return out

        # REPRISE D'UPLOAD : si la participation existait déjà (création
        # précédente interrompue), on liste les fichiers déjà uploadés côté
        # serveur et on les exclut de la queue. Évite de créer des doublons
        # et fait gagner un temps massif en cas de reprise après crash.
        already_uploaded: set[str] = set()
        try:
            already_uploaded = set(client.list_participation_files(part_id))
        except Exception as exc:
            from vigiechiro_api import TokenExpiredError
            if isinstance(exc, TokenExpiredError):
                return {
                    "phase": "upload",
                    "error": str(exc),
                    "stop_batch": True,
                }
            # Autre échec de listing : on renvoie les fichiers, on ne
            # les déclare pas déjà présents.
            already_uploaded = set()
        if already_uploaded:
            wavs_before = len(wavs)
            wavs = [w for w in wavs if w.name not in already_uploaded]
            n_skipped = wavs_before - len(wavs)
            if n_skipped > 0:
                print(
                    f"  ↻ reprise : {n_skipped}/{wavs_before} WAV déjà sur le "
                    f"serveur, saut de l'upload pour ceux-là",
                    flush=True,
                )
                out["steps"].append({
                    "step": "resume_upload",
                    "already_uploaded": n_skipped,
                    "remaining": len(wavs),
                })
        if not wavs:
            # Tout est déjà sur le serveur → trigger_compute uniquement.
            # Toujours passer par record_action (jamais flags[] à la main) :
            # - succès trigger → status=ok → flags.uploaded=True
            # - échec trigger → status=error → flag NON posé (reprise /
            #   repair possible), erreur remontée dans out["error"].
            print("  ✓ tous les WAV sont déjà sur le serveur", flush=True)
            out["steps"].append({
                "step": "upload_wavs",
                "uploaded": 0,
                "failed": [],
                "all_already_present": True,
                "already_present": n_local,
            })
            return _finish_upload_with_trigger(
                client, m, session, out,
                part_id=part_id,
                stats={
                    "n_wavs": n_local,
                    "uploaded_now": 0,
                    "already_present": n_local,
                    "failed": 0,
                    "all_already_present": True,
                },
                notes_prefix=f"{n_local} déjà présents (reprise)",
            )

        # Parallélisation : sur 500 WAV × 3 MB, l'upload séquentiel cumule
        # ~3 RTT/WAV en latence (POST /fichiers + PUT S3 + POST finalize) et
        # ne sature jamais la bande passante. Avec 4 workers en parallèle,
        # on chevauche les latences et on exploite mieux la ligne montante.
        # Gain typique : ×3 à ×5 sur cette phase (la plus longue du workflow).
        #
        # Thread-safety :
        # - requests.Session utilisé par VigieChiroClient est thread-safe
        #   pour .request() (connection pool interne de urllib3 partagé)
        # - uploaded/failed sont protégés par un lock court pour les appends
        # - le client est partagé entre workers (token auth basic stateless)
        import threading
        from concurrent.futures import ThreadPoolExecutor, as_completed
        import time

        lock = threading.Lock()
        start_ts = time.monotonic()
        # Les fils d'envoi écrivent dans le journal du fil qui les lance
        # (sinon leurs lignes « upload : n/total » étaient perdues).
        out_stream = _thread_stdout()
        total = len(wavs)
        done_counter = {"n": 0}
        already_done_409: list[str] = []

        def _upload_one(wav):
            # Un 401 sur un fichier : les suivants ne partent pas. Le pool
            # a déjà soumis toute la file, donc le drapeau est lu ici.
            if done_counter.get("token_dead"):
                with lock:
                    failed.append((wav.name, "jeton Vigie-Chiro expiré"))
                    done_counter["n"] += 1
                    n_done = done_counter["n"]
            else:
                try:
                    res = client.upload_wav(part_id, wav)
                    with lock:
                        uploaded.append(wav.name)
                        if isinstance(res, dict) and res.get("already_done"):
                            already_done_409.append(wav.name)
                        done_counter["n"] += 1
                        n_done = done_counter["n"]
                except Exception as e:
                    from vigiechiro_api import TokenExpiredError
                    with lock:
                        failed.append((wav.name, str(e)))
                        if isinstance(e, TokenExpiredError):
                            done_counter["token_dead"] = True
                        done_counter["n"] += 1
                        n_done = done_counter["n"]

            # Rapport vers la GUI (toutes les 1 file, la GUI applique son
            # propre throttling si besoin). Format : (done, total, label).
            if progress is not None:
                try:
                    progress(n_done, total, "upload WAV")
                except Exception:
                    pass
            # Log console en plus, tous les 20 fichiers ou à la fin
            if n_done % 20 == 0 or n_done == total:
                elapsed = time.monotonic() - start_ts
                rate = n_done / elapsed if elapsed > 0 else 0
                eta = int((total - n_done) / rate) if rate > 0 else -1
                with lock:
                    extra_409 = (
                        f", déjà enregistrés: {len(already_done_409)}"
                        if already_done_409 else ""
                    )
                    print(
                        f"  upload : {n_done}/{total}  "
                        f"(erreurs: {len(failed)}{extra_409})  "
                        f"~{rate:.1f} WAV/s  "
                        f"ETA {eta}s" if eta >= 0 else
                        f"  upload : {n_done}/{total}  "
                        f"(erreurs: {len(failed)}{extra_409})",
                        file=out_stream,
                        flush=True,
                    )

        # `max_workers` borné à [1, 8] — au-delà de 8, on risque le 429 sur
        # Eve POST /fichiers, et la bande passante montante sature de toute
        # façon. En dessous de 1, on traite séquentiellement (fallback).
        mw = max(1, min(8, int(max_workers)))
        with ThreadPoolExecutor(max_workers=mw) as pool:
            futures = [pool.submit(_upload_one, w) for w in wavs]
            # Attend la complétion de toutes les tasks
            for _ in as_completed(futures):
                pass
        if already_done_409:
            print(
                f"  ↻ {len(already_done_409)} WAV déjà enregistrés sur cette "
                f"participation (code 409 : l'envoi a déjà eu lieu). "
                f"Pas de re-envoi. Tadarida sera lancée si aucun autre "
                f"fichier n'a échoué.",
                flush=True,
            )
        out["steps"].append({
            "step": "upload_wavs",
            "uploaded": len(uploaded),
            "already_done_409": len(already_done_409),
            "failed": failed[:10],
            "n_failed": len(failed),
            "workers": mw,
        })

        # trigger compute — UNIQUEMENT si tous les WAV sont passés.
        # Sinon Tadarida analyserait un jeu incomplet et l'utilisateur croirait
        # la nuit entièrement traitée (risque scientifique : sous-estimation
        # d'activité). On bloque et on remonte une erreur explicite ; le manifest
        # n'est PAS marqué uploaded → la session reste "à reprendre" et un
        # nouveau clic Upload reprendra les WAV manquants (reprise d'upload).
        if failed:
            print(
                f"  ⚠ {len(failed)} WAV en échec : analyse Tadarida NON déclenchée "
                f"(éviter une analyse sur données incomplètes).",
                flush=True,
            )
            out["steps"].append({
                "step": "trigger_compute",
                "skipped": True,
                "reason": f"{len(failed)} échecs d'upload",
            })
            out["error"] = (
                f"{len(failed)}/{len(wavs)} WAV n'ont pas pu être uploadés. "
                "L'analyse n'a pas été lancée pour éviter un résultat partiel. "
                "Relance « ☁ Upload » : seuls les WAV manquants seront "
                "renvoyés (reprise automatique)."
            )
            if done_counter.get("token_dead"):
                out["stop_batch"] = True
                out["error"] = (
                    "jeton Vigie-Chiro expiré. "
                    + out["error"]
                    + " Les nuits suivantes du lot ne sont pas lancées."
                )
            # On enregistre quand même l'action en 'partial' pour la traçabilité
            m.record_action("upload", status="partial",
                            params={"participation_id": part_id},
                            stats={"n_wavs": n_local,
                                   "uploaded_now": len(uploaded),
                                   "already_present": n_local - len(wavs),
                                   "failed": len(failed)},
                            notes=f"{len(failed)} échecs, compute non déclenché",
                            tool_version=TOOL_VERSION)
            m.save(session)
            log_to_campaign(session, phase="upload", action="upload_wavs",
                            status="partial",
                            stats={"n_wavs": n_local,
                                   "uploaded": len(uploaded),
                                   "failed": len(failed)},
                            tool_version=TOOL_VERSION)
            return out

        n_skipped = len(already_uploaded.intersection(
            {w.name for w in local_all}))
        notes_bits = []
        if n_skipped:
            notes_bits.append(f"{n_skipped} déjà présents (reprise)")
        if already_done_409:
            notes_bits.append(
                f"{len(already_done_409)} déjà enregistrés (code 409)"
            )
        return _finish_upload_with_trigger(
            client, m, session, out,
            part_id=part_id,
            stats={
                "n_wavs": n_local,
                "uploaded_now": len(uploaded),
                "already_present": n_skipped,
                "failed": 0,
            },
            notes_prefix=" · ".join(notes_bits) if notes_bits else None,
        )

    return out


def _finish_upload_with_trigger(
    client,
    m: Manifest,
    session: Path,
    out: dict,
    *,
    part_id: str,
    stats: dict,
    notes_prefix: str | None = None,
) -> dict:
    """Lance ``trigger_compute`` puis journalise l'action ``upload``.

    Facteur commun entre la branche « all_already_present » et le chemin
    nominal (upload frais OK). Garantit :
      - pas de ``flags["uploaded"]=True`` hors ``record_action(..., status="ok")``
      - pas de ``trigger_compute`` si le serveur est déjà PLANIFIE / EN_COURS /
        TERMINE / FINI (reprise, flag local pas encore posé)
      - lecture d'état en échec → pas de trigger, flag non posé
      - échec de trigger → status=error, flag non posé, ``out["error"]`` renseigné
      - traçabilité campaign_log + steps
    """
    trigger_err: str | None = None
    skipped_etat: str | None = None
    try:
        # Une reprise peut retrouver une nuit déjà calculée alors que le
        # manifest local n'a pas enregistré la fin de l'upload.
        getter = getattr(client, "participation_status", None)
        etat = ""
        if callable(getter):
            status = getter(part_id)
            if isinstance(status, dict):
                etat = (status.get("etat") or "").strip().upper()
        if etat in _ETAT_NO_RETRIGGER:
            skipped_etat = etat
            out["steps"].append({
                "step": "trigger_compute", "participation_id": part_id,
                "skipped": "traitement déjà lancé ou terminé", "etat": etat,
            })
        else:
            client.trigger_compute(part_id)
            out["steps"].append({
                "step": "trigger_compute",
                "participation_id": part_id,
            })
    except Exception as e:
        trigger_err = str(e)
        # Délai dépassé : le lancement a pu être pris en compte. On relit
        # l'état une fois plutôt que de déclarer un échec à tort.
        try:
            getter = getattr(client, "participation_status", None)
            status = getter(part_id) if callable(getter) else None
            etat_after = (str((status or {}).get("etat") or "")
                          .strip().upper())
        except Exception:
            etat_after = ""
        if etat_after in _ETAT_NO_RETRIGGER:
            trigger_err = None
            skipped_etat = etat_after
            out["steps"].append({
                "step": "trigger_compute", "participation_id": part_id,
                "recovered": True, "etat": etat_after,
            })
        else:
            print(f"  ⚠ trigger_compute : {e}", flush=True)
            out["steps"].append({
                "step": "trigger_compute",
                "participation_id": part_id,
                "error": trigger_err,
            })

    stats = dict(stats)
    stats["trigger_ok"] = trigger_err is None
    if skipped_etat:
        stats["trigger_skipped"] = skipped_etat
    if trigger_err is not None:
        stats["trigger_error"] = trigger_err

    if trigger_err is None:
        notes = notes_prefix
        m.record_action(
            "upload",
            status="ok",
            params={"participation_id": part_id},
            stats=stats,
            notes=notes,
            tool_version=TOOL_VERSION,
        )
        m.save(session)
        log_to_campaign(
            session, phase="upload", action="upload_wavs",
            status="ok", stats=stats, tool_version=TOOL_VERSION,
        )
        return out

    # Fichiers sur le serveur mais compute non lancé : ne PAS marquer
    # uploaded (is_done reste False → relance Upload ou repair possible).
    notes_parts = [p for p in (notes_prefix, f"trigger_compute échoué : {trigger_err}") if p]
    notes = " · ".join(notes_parts)
    m.record_action(
        "upload",
        status="error",
        params={"participation_id": part_id},
        stats=stats,
        notes=notes,
        tool_version=TOOL_VERSION,
    )
    m.save(session)
    log_to_campaign(
        session, phase="upload", action="upload_wavs",
        status="error", stats=stats, notes=notes,
        tool_version=TOOL_VERSION,
    )
    out["error"] = (
        f"Les WAV sont sur le serveur, mais le lancement de l'analyse "
        f"Tadarida a échoué : {trigger_err}. "
        f"Relance « ☁ Upload » ou « 🔧 Vérifier / Réparer »."
    )
    return out


def run_phase_wait(session: Path, token: str | None, poll_interval: int = 60,
                    progress=None) -> dict:
    """Phase 3 : poll jusqu'à TERMINE/FINI.

    ``progress`` : si fourni, appelé à chaque poll avec
    ``(elapsed_seconds, max_seconds, label_with_state)`` pour alimenter la
    barre GUI. Comme on ne connaît pas d'avance la durée Tadarida (typiquement
    1-30 min mais ça peut aller jusqu'à 3h sur le plus gros), la barre se
    remplit en référence à `max_wait` (3h). Pas idéal pour les petites
    sessions mais ça donne une indication "ça tourne, pas planté".
    """
    if token is None:
        return {"phase": "wait", "error": "token API requis"}
    try:
        m = Manifest.load_or_create(session)
    except ManifestUnreadableError as e:
        return {"phase": "wait", "error": str(e)}
    part_id = (m.meta or {}).get("vigiechiro_participation_id")
    if not part_id:
        return {"phase": "wait", "error": (
            "aucune participation pour cette nuit : elle n'a pas encore "
            "été envoyée (☁ Upload)")}

    from vigiechiro_api import VigieChiroClient
    client = VigieChiroClient(token)

    MAX_WAIT = 3 * 3600  # cf. wait_for_completion défaut
    last_etat = {"etat": ""}

    def _report(etat, elapsed):
        last_etat["etat"] = etat
        print(f"  [{elapsed:>5}s] état = {etat}", flush=True)
        if progress is not None:
            try:
                progress(min(elapsed, MAX_WAIT), MAX_WAIT,
                         f"wait Tadarida ({etat})")
            except Exception:
                pass

    try:
        etat = client.wait_for_completion(part_id, poll_interval=poll_interval,
                                           max_wait=MAX_WAIT, on_poll=_report)
    except TimeoutError as exc:
        # Délai de 3 h dépassé : une erreur de la phase, avec son texte,
        # pas une exception brute dans la fenêtre de la nuit.
        etat = last_etat["etat"] or "?"
        log_to_campaign(session, phase="wait", action="wait_for_completion",
                        status="warning",
                        stats={"final_state": etat, "timeout": True},
                        tool_version=TOOL_VERSION)
        return {"phase": "wait", "final_state": etat, "error": (
            f"analyse Tadarida non terminée après 3 h d'attente ({exc}). "
            "Téléchargement et nettoyage non lancés. Relance ☁ Upload "
            "plus tard : la nuit déjà envoyée attend la fin de l'analyse.")}
    done = etat in ("TERMINE", "FINI")
    log_to_campaign(session, phase="wait", action="wait_for_completion",
                    status="ok" if done else "warning",
                    stats={"final_state": etat},
                    tool_version=TOOL_VERSION)
    out = {"phase": "wait", "final_state": etat}
    if not done:
        # État non terminal : ERROR/ERREUR (échec Tadarida) ou délai dépassé
        # (EN_COURS). On NE poursuit PAS vers fetch/cleanup — éviter d'analyser
        # ou de nettoyer sur un xlsx absent/incomplet (un échec PARTIEL passe
        # sous le garde-fou mass-delete >80 %). L'utilisateur relancera plus tard.
        out["error"] = (f"analyse Tadarida non terminée (état={etat}), "
                        f"fetch/cleanup non lancés")
        cause = getattr(client, "last_treatment_message", None)
        if isinstance(cause, str) and cause:
            out["treatment_message"] = cause
            out["error"] += f". Cause indiquée par le portail : {cause}"
    return out


def run_phase_fetch(session: Path, token: str | None, force: bool = False,
                     progress=None) -> dict:
    """Phase 4 : télécharge l'xlsx d'observations dans la racine de session.

    ``progress`` : appelé pendant le download avec
    (donnees_lues, donnees_total, "fetch xlsx").
    """
    if token is None:
        return {"phase": "fetch", "error": "token API requis"}
    try:
        m = Manifest.load_or_create(session)
    except ManifestUnreadableError as e:
        return {"phase": "fetch", "error": str(e)}
    part_id = (m.meta or {}).get("vigiechiro_participation_id")
    if not part_id:
        return {"phase": "fetch", "error": (
            "aucune participation pour cette nuit : elle n'a pas encore "
            "été envoyée (☁ Upload)")}

    # Tableur de CETTE participation déjà là : skip sauf --force. Celui
    # d'une participation écartée (ancien carré, autre nuit) ne compte pas.
    from repair import find_local_observations_xlsx
    existing = find_local_observations_xlsx(session, participation_id=part_id)
    if existing is not None and not force:
        return {"phase": "fetch", "skipped": f"xlsx déjà présent : {existing.name}"}

    from vigiechiro_api import VigieChiroClient
    client = VigieChiroClient(token)
    dst = session / f"participation-{part_id}-observations.xlsx"

    last = [0]
    # Le retour chariot réécrit la ligne dans une console. Dans la fenêtre de suivi,
    # ces écritures s'empilaient en une ligne illisible : la barre suffit.
    console = bool(getattr(sys.stdout, "isatty", lambda: False)())

    def _p(seen, total):
        import time
        now = time.monotonic()
        if console and (now - last[0] > 1.0 or seen == total):
            last[0] = now
            pct = (seen / total * 100) if total else 0
            print(f"\r  progress : {seen}/{total} ({pct:.1f}%)", end="", flush=True)
        # Propage aussi vers la barre GUI si fournie
        if progress is not None:
            try:
                progress(seen, max(total, 1), "fetch xlsx")
            except Exception:
                pass

    res = client.download_observations_as_xlsx(part_id, dst, on_progress=_p)
    if console:
        print()  # fin de la ligne progress
    print(f"  tableur téléchargé : {dst.name} "
          f"({res.get('n_contacts', '?')} contacts)", flush=True)
    m.record_action("fetch_observations",
                    status="ok",
                    params={"participation_id": part_id},
                    stats=res, tool_version=TOOL_VERSION)
    m.save(session)
    log_to_campaign(session, phase="fetch", action="download_observations",
                    stats={"n_files": res.get("n_files"),
                           "n_contacts": res.get("n_contacts")},
                    tool_version=TOOL_VERSION)
    return {"phase": "fetch", **res}


def run_phase_cleanup(
    session: Path,
    thresholds: dict[str, float],
    disabled: set[str],
    silent_policy: str,
    unknown_action: str,
    dry_run: bool,
    force: bool,
    meta: SessionMeta | None = None,
    progress=None,
    allow_mass_delete: bool = False,
) -> dict:
    """Phase 5 : purge des observations + annotation xlsx + update Suivi.

    ``progress`` propagé à ``cleanup_session`` qui l'appelle pour chaque WAV
    supprimé (gros volumes : 60-80% de plusieurs milliers de WAV).
    ``allow_mass_delete`` : autorise une suppression > seuil (défaut 80 %) —
    exposé pour la confirmation explicite depuis la GUI (nuit majoritairement
    du bruit) ; sinon le garde-fou de ``cleanup_session`` bloque.
    """
    from cleanup import cleanup_session

    res = cleanup_session(
        session=session,
        thresholds=thresholds,
        disabled=disabled,
        silent_policy=silent_policy,
        unknown_action=unknown_action,
        dry_run=dry_run,
        force=force,
        allow_mass_delete=allow_mass_delete,
        progress=progress,
    )

    # Le nettoyage a-t-il vraiment eu lieu ? Pas en simulation, pas sur un
    # refus (garde), pas sur « déjà nettoyé » (aucune suppression lancée).
    ran = not dry_run and not res.get("errors") and "n_deleted" in res

    # Vérification indépendante, sur le dossier réellement nettoyé
    cleanup_status = "ok"
    if ran:
        try:
            wav_dir = res.get("wav_dir")
            verify_kw = {"wav_dir": Path(wav_dir) if wav_dir else None}
            # Le _cleanup.xlsx du tableur réellement lu, pas le premier trouvé.
            if res.get("observations_input"):
                verify_kw["observations"] = Path(res["observations_input"])
            vc = verify_cleanup(session, **verify_kw)
            cleanup_status = "ok" if vc.ok else "verify_failed"
            cleanup_notes = vc.short() if not vc.ok else None
        except Exception as e:
            cleanup_status = "error"
            cleanup_notes = f"verify crash: {e}"
        # Écraser la dernière action cleanup du manifest avec le vrai status
        try:
            m = Manifest.load_or_create(session)
        except ManifestUnreadableError as e:
            res.setdefault("errors", []).append(str(e))
            return {"phase": "cleanup", **res}
        # Chercher la dernière action cleanup pour la patcher
        for a in reversed(m.actions):
            if a.type == "cleanup":
                a.status = cleanup_status
                if cleanup_notes:
                    a.notes = cleanup_notes
                break
        if cleanup_status != "ok":
            # Vérification en échec : la nuit n'est pas « nettoyée », la
            # relance reste possible (sinon refusée comme « déjà nettoyé »).
            m.flags["cleaned"] = False
        m.save(session)
        if cleanup_status != "ok":
            res.setdefault("warnings", []).append(
                f"Vérification indépendante cleanup : {cleanup_status} "
                f"({cleanup_notes})")

    stats = res.get("stats", {})
    files = stats.get("files", {})
    mb = files.get("bytes_to_delete", 0) / (1024 * 1024)
    disabled_txt = (" disabled=" + ",".join(sorted(disabled))) if disabled else ""
    # WAV jamais reçus par le portail (#34) : gardés, comptés à part.
    n_absent = files.get("absent_from_portal_kept", 0) or 0
    absent_txt = f", {n_absent} absents du portail gardés" if n_absent else ""
    comment = (
        f"[{datetime.now():%Y-%m-%d}] Cleanup "
        f"chiros≥{thresholds['chiros']} ortho≥{thresholds['orthos']} "
        f"mam≥{thresholds['micromam']} oisx≥{thresholds['oiseaux']}"
        f"{disabled_txt} silent={silent_policy} "
        f"→ {files.get('planned_kept', 0)} gardés, "
        f"{files.get('planned_deleted', 0)} supprimés "
        f"({mb:.0f} MB libérés){absent_txt}"
    ) if ran else ""

    # 5.b : écriture dans le Suivi du récap cleanup (visibilité contrat).
    # Seulement si la suppression a eu lieu : une nuit déjà nettoyée
    # n'ajoute plus « 0 gardés, 0 supprimés » au Suivi.
    if ran and meta:
        try:
            from suivi import _default_path
            from suivi_write import SuiviWriter, RowKey, SuiviFileLockedError
            suivi_path = _default_path(meta.date_debut.year if meta.date_debut else None)
            if suivi_path.is_file():
                w = SuiviWriter(suivi_path)
                key = RowKey(
                    nom_contrat=meta.nom_contrat,
                    date_debut=meta.date_debut,
                    n_site_tadarida=meta.n_site_tadarida,
                    n_point_fixe=meta.n_point_fixe,
                    n_passage=meta.n_passage,
                    n_enregistreur=meta.n_enregistreur,
                )
                w.set_state(key, etat="nettoyé", commentaire=comment,
                            create_if_missing=True)
                res["suivi_updated"] = True
        except SuiviFileLockedError as e:
            res.setdefault("warnings", []).append(f"Suivi verrouillé : {e}")
        except Exception as e:
            res.setdefault("warnings", []).append(f"Suivi non mis à jour : {e}")

    # Journal campagne : avec ou sans Suivi
    if ran:
        try:
            log_to_campaign(session, phase="cleanup", action="cleanup",
                            status=cleanup_status,
                            stats={
                                "thresholds": thresholds,
                                "disabled": sorted(disabled),
                                "kept": files.get("planned_kept", 0),
                                "deleted": files.get("planned_deleted", 0),
                                "bytes_freed": files.get("bytes_to_delete", 0),
                                "absent_from_portal_kept": n_absent,
                            },
                            notes=comment,
                            tool_version=TOOL_VERSION)
        except Exception as e:
            res.setdefault("warnings", []).append(
                f"Journal de campagne non mis à jour : {e}")

    return {"phase": "cleanup", **res}


# ---------------------------------------------------------------------------
# Orchestrateur
# ---------------------------------------------------------------------------

def advance(
    session: Path,
    meta: SessionMeta | None,
    *,
    thresholds: dict[str, float],
    disabled: set[str],
    silent_policy: str,
    unknown_action: str,
    use_api: bool,
    token: str | None,
    dry_run: bool,
    force: bool,
    stop_after: str | None = None,
    poll_interval: int = 60,
    verbose: bool = False,
) -> PipelineResult:
    """Avance le pipeline au maximum possible. S'arrête proprement aux
    points humains manquants."""
    result = PipelineResult()
    final_session = session

    # Phase 1 — prep
    if meta is None:
        result.stopped_at = "prep"
        result.waiting_for = "metadata"
        result.errors.append("impossible de résoudre les metadata (ni CLI, ni manifest, ni Suivi)")
        return result

    print(f"\n━━━ Phase 1/5 : PREP (rename + TE×10) ━━━")
    r = run_phase_prep(session, meta, dry_run=dry_run, force=force)
    _print_steps(r, verbose=verbose)
    if r.get("error"):
        result.stopped_at = "prep"
        result.errors.append(r["error"])
        return result
    result.phases_done.append("prep")
    if r.get("final_session_path"):
        final_session = Path(r["final_session_path"])
    result.final_session_path = final_session
    if stop_after == "prep":
        return result

    # Phase 2 — upload
    print(f"\n━━━ Phase 2/5 : UPLOAD ━━━")
    if not use_api:
        print("  use_api=False → upload skipped (à faire manuellement sur le portail)")
        result.stopped_at = "upload"
        result.waiting_for = "manual_upload"
        return result

    r = run_phase_upload(final_session, meta, dry_run=dry_run, token=token)
    _print_steps(r, verbose=verbose)
    if r.get("error"):
        result.stopped_at = "upload"
        result.errors.append(r["error"])
        return result
    result.phases_done.append("upload")
    follow = upload_followup(r)
    if stop_after == "upload":
        return result

    # Phase 3 — wait
    print(f"\n━━━ Phase 3/5 : WAIT Tadarida ━━━")
    if follow != "wait_fetch":
        print("  nuit déjà analysée : pas d'attente Tadarida")
    elif dry_run:
        print("  dry-run → skip wait")
    else:
        r = run_phase_wait(final_session, token=token, poll_interval=poll_interval)
        _print_steps(r, verbose=verbose)
        if r.get("error"):
            result.stopped_at = "wait"
            result.errors.append(r["error"])
            return result
    result.phases_done.append("wait")
    if stop_after == "wait":
        return result

    # Phase 4 — fetch
    print(f"\n━━━ Phase 4/5 : FETCH observations ━━━")
    if follow == "done":
        print("  tableur déjà présent")
    elif dry_run:
        print("  dry-run → skip fetch")
    else:
        r = run_phase_fetch(final_session, token=token, force=force)
        _print_steps(r, verbose=verbose)
        if r.get("error"):
            result.stopped_at = "fetch"
            result.errors.append(r["error"])
            return result
    result.phases_done.append("fetch")
    if stop_after == "fetch":
        return result

    # Phase 5 — cleanup
    print(f"\n━━━ Phase 5/5 : CLEANUP ━━━")
    r = run_phase_cleanup(
        final_session, thresholds, disabled, silent_policy, unknown_action,
        dry_run=dry_run, force=force, meta=meta,
    )
    _print_steps(r, verbose=verbose)
    if r.get("errors"):
        result.stopped_at = "cleanup"
        result.errors.extend(r["errors"])
        return result
    result.phases_done.append("cleanup")
    return result


# Résumé 1-liner par étape pour le mode non-verbose
def _summarize_step(step: dict) -> str:
    s = step.get("step", "")
    if s == "rename":
        n = step.get("n_planned", 0)
        ok = step.get("executed", 0)
        skipped = step.get("skipped_same_name", 0)
        if step.get("dry_run"):
            return f"rename : {n} à renommer (dry-run)"
        return f"rename : {ok} OK, {skipped} déjà OK"
    if s == "te10":
        if step.get("dry_run"):
            return f"te10   : {step.get('n_planned_segments', 0)} segments (dry-run)"
        return (f"te10   : {step.get('written', 0)} écrits, "
                f"{step.get('skipped', 0)} déjà là, {step.get('errors', 0)} erreurs")
    if s == "suivi_write":
        if step.get("dry_run"):
            return "suivi  : (dry-run)"
        act = step.get("action", "?")
        ch = step.get("changed", []) or []
        if act == "noop":
            return "suivi  : déjà à jour"
        return f"suivi  : {act} (ligne {step.get('row_index')}, {len(ch)} champs)"
    if s == "resolve_site_id":
        return f"site   : {step.get('site_id', '?')}"
    if s == "create_participation":
        return f"créé   : participation {step.get('participation_id', '?')}"
    if s == "upload_wavs":
        if step.get("dry_run"):
            return f"upload : {step.get('would_upload', 0)} WAV (dry-run)"
        n_ok = int(step.get("uploaded", 0) or 0)
        n_409 = int(step.get("already_done_409", 0) or 0)
        n_fail = step.get("n_failed")
        if n_fail is None:
            n_fail = len(step.get("failed") or [])
        n_new = max(0, n_ok - n_409)
        bits = [f"{n_new} envoyés"]
        if n_409:
            bits.append(f"{n_409} déjà enregistrés")
        bits.append(f"{int(n_fail)} KO")
        return "upload : " + ", ".join(bits)
    if s == "trigger_compute":
        if step.get("skipped"):
            return f"compute: non lancé ({step.get('reason', 'incomplet')})"
        return "compute: lancé"
    if s == "list_wavs":
        return f"list   : {step.get('n', 0)} WAV"
    return s


def _print_steps(phase_result: dict, verbose: bool = False) -> None:
    for step in phase_result.get("steps", []):
        if verbose:
            parts = [f"{k}={v}" for k, v in step.items()
                     if k != "step" and v not in (None, "", [], {})]
            print(f"  · {step.get('step')}: " + ", ".join(parts))
        else:
            print(f"  {_summarize_step(step)}")

    # Phase cleanup (pas de "steps")
    if not phase_result.get("steps") and phase_result.get("phase") == "cleanup":
        s = phase_result.get("stats", {})
        f = s.get("files", {}) if s else {}
        if phase_result.get("dry_run"):
            print(f"  cleanup: {f.get('planned_kept', 0)} gardés, "
                  f"{f.get('planned_deleted', 0)} supprimés (dry-run)")
        else:
            mb = f.get("bytes_to_delete", 0) / (1024 * 1024)
            print(f"  cleanup: {f.get('planned_kept', 0)} gardés, "
                  f"{phase_result.get('n_deleted', 0)} supprimés ({mb:.0f} MB)")

    # Phase wait / fetch
    if phase_result.get("phase") == "wait" and phase_result.get("final_state"):
        print(f"  wait   : état final {phase_result['final_state']}")
    if phase_result.get("phase") == "fetch" and phase_result.get("n_contacts") is not None:
        print(f"  fetch  : {phase_result.get('n_files', 0)} fichiers, "
              f"{phase_result.get('n_contacts', 0)} contacts")

    # Erreurs / warnings (toujours visibles)
    if phase_result.get("error"):
        print(f"  ⚠  {phase_result['error']}")
    if phase_result.get("skipped"):
        print(f"  ↷  {phase_result['skipped']}")
    for w in phase_result.get("warnings", []) or []:
        print(f"  ⚠  {w}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", type=Path)
    ap.add_argument("--advance", action="store_true", help="enchaîne les phases")
    ap.add_argument("--only", choices=PHASES, help="exécute UNE phase et s'arrête")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--use-api", action="store_true", help="active les phases cloud")
    ap.add_argument("--token", help="token API (sinon chargé depuis keyring). "
                    "Déconseillé : il reste dans l'historique du shell")
    ap.add_argument("--poll-interval", type=int, default=60)
    ap.add_argument("--verbose", "-v", action="store_true", help="log détaillé")
    ap.add_argument("--quiet", "-q", action="store_true", help="strict minimum (erreurs seules)")

    g = ap.add_argument_group("metadata explicites (sinon auto-résolution)")
    g.add_argument("--site"); g.add_argument("--point")
    g.add_argument("--pass", dest="pass_num", type=int)
    g.add_argument("--enr", type=int); g.add_argument("--serial")
    g.add_argument("--date"); g.add_argument("--contrat")

    g2 = ap.add_argument_group("cleanup")
    for grp in ("chiros", "orthos", "micromam", "oiseaux"):
        g2.add_argument(f"--threshold-{grp}", type=float, default=0.5)
        g2.add_argument(f"--disable-{grp}", action="store_true")
    g2.add_argument("--silent-policy", choices=("delete", "keep"), default="delete")
    g2.add_argument("--unknown-action", choices=("keep", "delete"), default="keep")

    args = ap.parse_args()

    if not args.session.is_dir():
        print(f"❌ session introuvable : {args.session}", file=sys.stderr)
        return 2

    # Résolution meta
    meta, msgs = resolve_meta(args.session, args)
    if args.verbose:
        for m in msgs:
            print(f"  · {m}")
    if meta and not args.quiet:
        print(f"Session : {args.session.name}")
        print(f"Meta    : site={meta.n_site_tadarida} pt={meta.n_point_fixe} "
              f"pass{meta.n_passage} enr#{meta.n_enregistreur} ({meta.n_serie}) "
              f"{meta.date_debut:%Y-%m-%d}")
    elif meta is None and not args.quiet:
        # Seul cas où on montre toujours les msgs : l'échec
        print("Résolution meta : échec")
        for m in msgs:
            print(f"  · {m}")

    # Token. Passé en argument, il reste dans l'historique du shell et la
    # liste des process : prompt_token avertit, comme save-token.
    token = args.token
    if token:
        from credentials import prompt_token
        token = prompt_token(token)
    if args.use_api and not token:
        from credentials import load_token
        token = load_token()
        if not token:
            print("❌ --use-api mais aucun token (utilise save-token d'abord)", file=sys.stderr)
            return 2

    thresholds = {
        "chiros": args.threshold_chiros,
        "orthos": args.threshold_orthos,
        "micromam": args.threshold_micromam,
        "oiseaux": args.threshold_oiseaux,
    }
    disabled: set[str] = {g for g in ("chiros", "orthos", "micromam", "oiseaux")
                          if getattr(args, f"disable_{g}")}

    # Phase unique
    if args.only:
        if args.only == "prep":
            r = run_phase_prep(args.session, meta, args.dry_run, args.force)
        elif args.only == "upload":
            r = run_phase_upload(args.session, meta, args.dry_run, token)
        elif args.only == "wait":
            r = run_phase_wait(args.session, token, args.poll_interval)
        elif args.only == "fetch":
            r = run_phase_fetch(args.session, token, args.force)
        elif args.only == "cleanup":
            r = run_phase_cleanup(args.session, thresholds, disabled,
                                  args.silent_policy, args.unknown_action,
                                  args.dry_run, args.force, meta=meta)
        _print_steps(r, verbose=args.verbose)
        if r.get("error") or r.get("errors"):
            return 1
        return 0

    # Pipeline complet
    if not args.advance:
        print("ℹ  Rien à faire. Utilise --advance ou --only PHASE.", file=sys.stderr)
        return 2

    res = advance(
        args.session, meta,
        thresholds=thresholds, disabled=disabled,
        silent_policy=args.silent_policy, unknown_action=args.unknown_action,
        use_api=args.use_api, token=token,
        dry_run=args.dry_run, force=args.force,
        poll_interval=args.poll_interval,
        verbose=args.verbose,
    )
    print(f"\n━━━ Récap ━━━")
    print(f"  Phases terminées : {res.phases_done}")
    if res.stopped_at:
        print(f"  Stoppé à         : {res.stopped_at}")
    if res.waiting_for:
        print(f"  En attente de    : {res.waiting_for}")
    if res.errors:
        print(f"  Erreurs          :")
        for e in res.errors:
            print(f"    - {e}")
        return 1
    if res.final_session_path:
        print(f"  Session finale   : {res.final_session_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
