"""
cleanup.py : nettoyage post-Tadarida.

Lit le fichier d'observations ``participation-<id>-observations*.xlsx`` (ou
``.csv``) déposé dans une session, applique des seuils **par groupe
taxonomique**, et :

  1. copie l'xlsx vers ``<nom>_cleanup.xlsx`` en y ajoutant 3 colonnes qui
     explicitent la décision par contact :
        - ``cleanup_group``       : 'chiros'|'orthos'|'micromam'|'oiseaux'|'noise'|'unknown'
        - ``cleanup_decision``    : 'kept'|'deleted_noise'|'deleted_low_confidence'|
                                    'deleted_group_disabled'|'deleted_unknown_group'
        - ``cleanup_reason``      : texte court lisible
  2. supprime les WAV du miroir TE×10 (``Data_k/`` ou dossier équivalent,
     même recherche que le scan) qui ne sont gardés par aucun contact
  3. écrit ``_stats_before_cleanup.json`` (distribution, comptages), seulement
     si la suppression a eu lieu : sa présence vaut « nuit nettoyée » au scan
  4. enregistre l'action ``cleanup`` dans le manifest

Refus si aucun WAV du dossier visé n'apparaît dans le tableur (miroir
introuvable, tableur d'une autre nuit), ou si le tableur ne contient aucun
contact (analyse en échec côté portail) : rien n'est écrit ni supprimé.

Règle de décision par WAV (demande utilisateur) :
  → un WAV est CONSERVÉ dès lors qu'**au moins un** de ses contacts est conservé.
  → sinon il est supprimé.

Un WAV présent sur disque mais sans contact dans le xlsx est traité selon
``--silent-policy`` : ``delete`` (défaut, le fichier est considéré silencieux)
ou ``keep``. Si le sidecar du tableur porte les titres de toutes les données
de la participation, un WAV absent de ces titres n'a jamais été reçu par le
portail : il n'est pas silencieux, il est gardé et compté à part (#34).

Le tableur lu est celui de la participation du manifest (copie de
validation ``_XX`` comprise) ; celui d'une participation écartée ne l'est
jamais.

L'xlsx original n'est **jamais modifié**.

Exemple d'usage :

    python cleanup.py "E:/.../20250903_site212097_Z3_Pass2_enr07" \\
        --threshold-chiros 0.5 \\
        --threshold-orthos 0.5 \\
        --threshold-micromam 0.5 \\
        --threshold-oiseaux 0.5 \\
        --dry-run

Options clés :
  --threshold-<groupe>  seuil minimal pour conserver (défaut 0.5)
  --disable-<groupe>    désactive complètement le groupe (supprime tout)
  --silent-policy       delete|keep (défaut delete)
  --dry-run             ne supprime rien, affiche le plan
  --force               relance même si le manifest dit déjà nettoyé
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import warnings
from collections import Counter, defaultdict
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

import openpyxl
from openpyxl.styles import PatternFill

from chiro_core import (
    _dir_has_wavs, _find_data_k_subdir, _find_raw_wav_subdir,
    _select_te10_mirror,
)
from manifest import Manifest, ManifestUnreadableError
from taxons import GROUPS, classify_taxon


try:
    from version import __version__ as TOOL_VERSION
except Exception:
    TOOL_VERSION = "?"          # version.py introuvable (improbable)


# ---------------------------------------------------------------------------
# Lecture de l'observations xlsx/csv
# ---------------------------------------------------------------------------

EXPECTED_HEADERS = {
    "nom du fichier": "filename",
    "temps_debut": "t_start",
    "temps_fin": "t_end",
    "frequence_mediane": "freq_med",
    "tadarida_taxon": "tadarida_taxon",
    "tadarida_probabilite": "tadarida_prob",
    "tadarida_taxon_autre": "tadarida_other",
    "observateur_taxon": "obs_taxon",
    "observateur_probabilite": "obs_prob",
    "validateur_taxon": "val_taxon",
    "validateur_probabilite": "val_prob",
}


def _find_observations_file(session: Path) -> Path | None:
    """Cherche l'xlsx ou csv d'observations à la racine de la session."""
    candidates: list[Path] = []
    for p in session.iterdir():
        if not p.is_file():
            continue
        n = p.name.lower()
        if n.startswith("participation-") and "observations" in n and (
            n.endswith(".xlsx") or n.endswith(".csv")
        ):
            # On exclut nos copies _cleanup pour ne pas boucler
            if "_cleanup" in n:
                continue
            candidates.append(p)
    if not candidates:
        return None
    # Plus récent en priorité
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _read_observations(path: Path) -> tuple[list[str], list[list]]:
    """Retourne (headers_originaux, lignes_brutes)."""
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
        if not rows:
            return [], []
        return rows[0], rows[1:]

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            headers = list(next(rows_iter))
        except StopIteration:
            return [], []
        data = [list(r) for r in rows_iter if any(c is not None for c in r)]
    finally:
        # Lecture seule : le fichier reste ouvert tant que le classeur
        # n'est pas fermé (renommage du dossier refusé sous Windows).
        wb.close()
    return [str(h) if h is not None else "" for h in headers], data


def _col_map(headers: list[str]) -> dict[str, int]:
    """{logical_key: col_index} depuis l'en-tête."""
    m: dict[str, int] = {}
    for i, h in enumerate(headers):
        key = (h or "").strip().lower()
        if key in EXPECTED_HEADERS:
            m[EXPECTED_HEADERS[key]] = i
    return m


# ---------------------------------------------------------------------------
# Décision par contact puis par fichier
# ---------------------------------------------------------------------------

def decide_contact(
    taxon: str | None,
    proba: float | None,
    thresholds: dict[str, float],
    disabled: set[str],
    unknown_action: str = "keep",
) -> tuple[str, str, str]:
    """Retourne (group, decision, reason) pour une ligne du xlsx."""
    group = classify_taxon(taxon)

    if group == "noise":
        return group, "deleted_noise", f"tadarida_taxon={taxon!r} → noise"

    if group in disabled:
        return group, "deleted_group_disabled", f"groupe {group} désactivé"

    if group == "unknown":
        if unknown_action == "delete":
            return group, "deleted_unknown_group", f"taxon {taxon!r} non classé, action=delete"
        return group, "kept", f"taxon {taxon!r} non classé, action=keep"

    threshold = thresholds.get(group, 0.5)
    if proba is None:
        return group, "kept", f"{group} sans proba → conservé par défaut"
    if proba < threshold:
        return group, "deleted_low_confidence", (
            f"tadarida_probabilite={proba:.2f} < {threshold:.2f} (seuil {group})"
        )
    return group, "kept", f"{group} : proba {proba:.2f} ≥ {threshold:.2f}"


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _norm_stem(name: str) -> str:
    """Normalise un nom pour comparaison WAV↔xlsx : sans extension ET en
    minuscules.

    Windows est insensible à la casse : une divergence de casse entre le nom
    dans le xlsx (ex. série firmware `2mu…`) et le nom sur disque (`2MU…`) ne
    doit PAS faire tomber un WAV porteur d'un contact conservé dans les
    « silent_files » (donc supprimé si silent_policy='delete'). Cohérent avec
    la normalisation de gui_validation.
    """
    p = Path(str(name))
    stem = p.stem if p.suffix else p.name
    return stem.lower()


def _wav_dir_to_clean(session: Path) -> Path | None:
    """Dossier des WAV que le nettoyage balaie.

    D'abord le miroir TE×10, cherché comme au scan : ``_select_te10_mirror``
    (``<campagne>/Data_k/<nuit>``, ``<nuit>/Data_k``, ``<nuit>/1-K``), puis
    les autres miroirs locaux de ``MIRROR_PARENT_NAMES`` (``1k``,
    ``data_te``, ``te10``). À défaut, le dossier des WAV de la nuit
    (``Data/`` ou la racine) : il n'est nettoyé que si le tableur porte les
    noms de ses fichiers (contrôle dans ``cleanup_session``).
    """
    mirror, _names = _select_te10_mirror(session)
    if mirror is None:
        mirror = _find_data_k_subdir(session)
    if mirror is not None:
        return mirror
    sub = _find_raw_wav_subdir(session)
    if sub is not None:
        return sub
    return session if _dir_has_wavs(session) else None


def _wav_sizes(folder: Path) -> dict[Path, int]:
    """WAV directement dans ``folder`` et leur taille, dans l'ordre du dossier.

    Même tri que ``Path.suffix == ".wav"`` (casse ignorée) et ``is_file``.
    Une taille illisible compte 0, comme avant.
    """
    sizes: dict[Path, int] = {}
    with os.scandir(folder) as it:
        for entry in it:
            name = entry.name
            if not (len(name) > 4 and name.lower().endswith(".wav")):
                continue
            if not entry.is_file():
                continue
            try:
                size = entry.stat().st_size
            except OSError:
                size = 0
            sizes[Path(entry.path)] = size
    return sizes


def _to_float(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cleanup_session(
    session: Path,
    thresholds: dict[str, float],
    disabled: set[str],
    silent_policy: str = "delete",
    unknown_action: str = "keep",
    dry_run: bool = False,
    force: bool = False,
    mass_delete_ratio: float = 0.8,
    allow_mass_delete: bool = False,
    progress=None,
) -> dict:
    """Pipeline complet de nettoyage.

    Paramètres de sécurité :
      - ``mass_delete_ratio`` : ratio au-delà duquel on considère que le cleanup
        "va trop loin" (seuil mal configuré, xlsx incomplet, etc.). Défaut 0.8
        = 80 % des WAV.
      - ``allow_mass_delete`` : si False (défaut), le cleanup refuse
        d'exécuter la suppression si elle dépasse ``mass_delete_ratio``. Le
        xlsx annoté est quand même écrit pour que l'utilisateur puisse
        inspecter la décision avant de relancer avec le flag ``True``.
      - Aucun WAV du dossier visé dans le tableur, ou aucun contact dans
        le tableur : refus, même avec ``allow_mass_delete=True`` (et en
        simulation).
    """
    session = session.resolve()
    out: dict = {
        "session": str(session),
        "dry_run": dry_run,
        "errors": [],
        "warnings": [],
    }

    # --- manifest
    try:
        m = Manifest.load_or_create(session)
    except ManifestUnreadableError as e:
        out["errors"].append(str(e))
        out["refusal"] = "manifest"
        return out
    if m.is_done("cleanup") and not force:
        out["warnings"].append("déjà nettoyé (cf manifest). Utilise --force pour relancer.")
        return out

    # --- repérage de l'xlsx : celui de la participation du manifest (copie
    # _XX comprise), jamais celui d'une participation écartée (ancien
    # carré, autre compte, alignement). Sans identifiant : le plus récent.
    from repair import discarded_participation_ids, find_local_observations_xlsx
    manifest_pid = (m.meta or {}).get("vigiechiro_participation_id")
    obs_path = find_local_observations_xlsx(
        session, participation_id=manifest_pid or None,
        exclude_ids=discarded_participation_ids(m))
    if obs_path is None:
        other = _find_observations_file(session)
        if other is not None:
            pid_txt = f" ({manifest_pid})" if manifest_pid else ""
            out["errors"].append(
                f"Nettoyage refusé : {other.name} est le tableur d'une autre "
                f"participation que celle de cette nuit{pid_txt} (participation "
                f"écartée, ancien carré ou autre compte). Télécharge le "
                f"tableur de la nuit avec Vérifier / Réparer. Rien n'a été "
                f"supprimé."
            )
            out["refusal"] = "other_participation"
            return out
        out["errors"].append(
            "pas de fichier 'participation-*-observations*.xlsx/csv' trouvé à la racine"
        )
        out["refusal"] = "no_tableur"
        return out
    out["observations_input"] = str(obs_path)

    # Titres de toutes les données reçues par le portail (sidecar du
    # téléchargement). None : sidecar absent ou ancien, règle d'avant.
    try:
        from vigiechiro_api import load_portal_titles
        portal_titles = load_portal_titles(obs_path)
    except Exception:
        portal_titles = None
    portal_stems = (None if portal_titles is None
                    else {_norm_stem(t) for t in portal_titles})

    # --- repérage du dossier WAV à nettoyer (priorité : miroir TE×10)
    data_k = _wav_dir_to_clean(session)

    if data_k is None:
        out["errors"].append("aucun dossier WAV trouvé dans la session")
        out["refusal"] = "no_wav_dir"
        return out
    out["wav_dir"] = str(data_k)

    # --- lecture du xlsx
    headers, rows = _read_observations(obs_path)
    col = _col_map(headers)
    if "filename" not in col or "tadarida_taxon" not in col:
        out["errors"].append(
            f"colonnes attendues absentes dans {obs_path.name} : "
            f"trouvé={list(col.keys())}"
        )
        out["refusal"] = "columns"
        return out

    out["n_rows_xlsx"] = len(rows)

    # --- décisions par contact
    # contacts_by_file : {stem_normalisé: [decision_info, ...]}
    contacts_by_file: dict[str, list[dict]] = defaultdict(list)
    enriched_rows: list[list] = []

    stats_contact = Counter()
    stats_group = Counter()
    prob_dist: dict[str, list[float]] = defaultdict(list)
    n_with_taxon = 0     # lignes portant un taxon, tous groupes confondus

    for r in rows:
        # on copie la ligne pour y ajouter 3 colonnes
        row = list(r)
        filename = row[col["filename"]] if col["filename"] < len(row) else None

        # Priorité aux validations humaines (validateur > observateur > tadarida).
        # Si un humain a corrigé un faux noise en "Pippip" via ChiroSurf, on
        # respecte SA décision et on n'applique PAS le seuil de probabilité
        # (qui n'a plus de sens — c'est validé manuellement).
        val_taxon = None
        if "val_taxon" in col and col["val_taxon"] < len(row):
            v = row[col["val_taxon"]]
            if v is not None and str(v).strip():
                val_taxon = str(v).strip()
        obs_taxon = None
        if "obs_taxon" in col and col["obs_taxon"] < len(row):
            v = row[col["obs_taxon"]]
            if v is not None and str(v).strip():
                obs_taxon = str(v).strip()

        tadarida_taxon = row[col["tadarida_taxon"]] if col["tadarida_taxon"] < len(row) else None
        proba = _to_float(row[col["tadarida_prob"]]) if "tadarida_prob" in col and col["tadarida_prob"] < len(row) else None

        # Choix du taxon de référence
        if val_taxon:
            taxon = val_taxon
            # Forçage proba à 1.0 : validation humaine = certitude
            effective_proba = 1.0
        elif obs_taxon:
            taxon = obs_taxon
            effective_proba = 1.0
        else:
            taxon = tadarida_taxon
            effective_proba = proba
        if taxon is not None and str(taxon).strip():
            n_with_taxon += 1

        group, decision, reason = decide_contact(
            taxon, effective_proba, thresholds, disabled, unknown_action
        )
        stats_contact[decision] += 1
        stats_group[group] += 1
        if effective_proba is not None:
            prob_dist[group].append(effective_proba)

        # Un contact sans nom de fichier ne peut être rattaché à aucun WAV : on
        # l'annote quand même dans le xlsx, mais on ne l'ajoute pas à
        # contacts_by_file (sinon il créerait une clé "" parasite).
        if filename:
            contacts_by_file[_norm_stem(filename)].append({
                "group": group, "decision": decision, "reason": reason,
                "taxon": taxon, "proba": effective_proba,
                "validated_by_human": bool(val_taxon or obs_taxon),
            })
        enriched_rows.append(row + [group, decision, reason])

    # --- décision par fichier (OR : au moins 1 "kept" → on garde)
    file_kept: set[str] = set()
    for stem, contacts in contacts_by_file.items():
        if any(c["decision"] == "kept" for c in contacts):
            file_kept.add(stem)

    # --- balayage des WAV physiques. Le nom d'abord, le disque ensuite :
    # ``os.scandir`` donne le type et la taille de chaque fichier sans un
    # appel disque par WAV (Windows), au lieu d'un ``is_file`` puis de deux
    # ``stat`` par WAV.
    wav_sizes = _wav_sizes(data_k)
    wavs = list(wav_sizes)
    total_wav = len(wavs)
    to_delete: list[Path] = []
    silent_files: list[Path] = []
    kept_files: list[Path] = []
    absent_from_portal: list[Path] = []

    for w in wavs:
        stem = _norm_stem(w.name)   # même normalisation (casse) que les clés xlsx
        if stem in contacts_by_file:
            if stem in file_kept:
                kept_files.append(w)
            else:
                to_delete.append(w)
        elif portal_stems is not None and stem not in portal_stems:
            # Aucune donnée sur le portail : jamais reçu, donc jamais
            # analysé. Pas « silencieux » : gardé quelle que soit la règle.
            absent_from_portal.append(w)
        else:
            silent_files.append(w)
    # WAV du dossier retrouvés dans le tableur (avant la politique silencieux)
    n_on_disk_in_xlsx = len(kept_files) + len(to_delete)

    if silent_policy == "delete":
        to_delete.extend(silent_files)
    else:
        kept_files.extend(silent_files)
    kept_files.extend(absent_from_portal)

    # --- stats avant suppression (tailles relevées au balayage)
    total_bytes_to_delete = sum(wav_sizes[p] for p in to_delete)
    total_bytes_all = sum(wav_sizes.values())

    def _pdist(lst: list[float]) -> dict | None:
        if not lst:
            return None
        s = sorted(lst)
        n = len(s)
        return {
            "n": n,
            "min": s[0], "q1": s[n // 4], "median": s[n // 2],
            "q3": s[3 * n // 4], "max": s[-1],
        }

    stats: dict = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "observations_file": obs_path.name,
        "thresholds": thresholds,
        "disabled_groups": sorted(disabled),
        "silent_policy": silent_policy,
        "unknown_action": unknown_action,
        "wav_dir": str(data_k),
        "contacts": {
            "total": len(rows),
            "by_decision": dict(stats_contact),
            "by_group": dict(stats_group),
            "prob_dist_by_group": {g: _pdist(v) for g, v in prob_dist.items()},
        },
        "files": {
            "total_wav_on_disk": total_wav,
            "in_xlsx": len(contacts_by_file),
            "on_disk_in_xlsx": n_on_disk_in_xlsx,
            "silent_on_disk": len(silent_files),
            "absent_from_portal_kept": len(absent_from_portal),
            "portal_titles_known": portal_stems is not None,
            "planned_kept": len(kept_files),
            "planned_deleted": len(to_delete),
            "bytes_total": total_bytes_all,
            "bytes_to_delete": total_bytes_to_delete,
        },
    }
    out["stats"] = stats

    # GARDE-FOU : tableur sans aucun contact. Le portail peut finir une
    # participation sans avoir analysé ses WAV (échec de Tadarida non
    # remonté) : chaque WAV ressort sans observation, comme un silencieux.
    # Refus, même avec allow_mass_delete, et rien n'est écrit.
    if total_wav and not n_with_taxon:
        out["errors"].append(
            f"Nettoyage refusé : {obs_path.name} ne contient aucun contact "
            f"(aucune ligne avec un taxon), alors que {data_k} contient "
            f"{total_wav} WAV. L'analyse a probablement échoué côté portail : "
            f"vérifie la participation sur le portail avant de supprimer. "
            f"Rien n'a été supprimé."
        )
        out["refusal"] = "no_contact"
        return out

    # GARDE-FOU : aucun WAV du dossier visé n'apparaît dans le tableur. Les
    # noms ne correspondent pas (miroir TE×10 introuvable : on balaierait les
    # bruts ; tableur d'une autre nuit) : tout serait « silencieux ». Refus,
    # même avec allow_mass_delete, et rien n'est écrit.
    if total_wav and not n_on_disk_in_xlsx:
        out["errors"].append(
            f"Nettoyage refusé : aucun des {total_wav} WAV de {data_k} "
            f"n'apparaît dans {obs_path.name}. Le tableur ne correspond pas "
            f"à ce dossier (miroir TE×10 introuvable, ou tableur d'une autre "
            f"nuit). Rien n'a été supprimé."
        )
        out["refusal"] = "no_match"
        return out

    # Garde de masse (plus bas) : la simulation dit déjà si elle bloquera.
    ratio = (len(to_delete) / total_wav) if total_wav else 0.0
    out["mass_delete_blocked"] = bool(
        ratio > mass_delete_ratio and not allow_mass_delete)

    # --- écriture de l'xlsx enrichi
    new_headers = list(headers) + ["cleanup_group", "cleanup_decision", "cleanup_reason"]
    out_xlsx = obs_path.with_name(obs_path.stem + "_cleanup.xlsx")
    out["observations_output"] = str(out_xlsx)

    if not dry_run:
        # Relu depuis le tableur, un texte « =… » redeviendrait une formule.
        from safe_cells import xlsx_safe_row
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(xlsx_safe_row(ws, new_headers))
        # Coloration légère des lignes supprimées
        fill_del = PatternFill(start_color="FFE6E6", end_color="FFE6E6", fill_type="solid")
        fill_keep = PatternFill(start_color="EFFFE6", end_color="EFFFE6", fill_type="solid")
        # Numéro et largeur de la ligne suivis ici : ``ws.max_row`` et
        # ``ws[n]`` (qui lit ``ws.max_column``) parcourent toutes les
        # cellules déjà écrites, soit un temps quadratique (100 s pour
        # 15 000 contacts). Mêmes cellules colorées : de la colonne 1 à la
        # plus large ligne écrite jusque-là, comme ``ws[n]``.
        last_row = 1
        width = len(new_headers)
        for row in enriched_rows:
            ws.append(xlsx_safe_row(ws, row))
            last_row += 1
            width = max(width, len(row))
            dec = row[-2]
            if dec.startswith("deleted"):
                fill = fill_del
            elif dec == "kept":
                fill = fill_keep
            else:
                continue
            for col in range(1, width + 1):
                ws.cell(row=last_row, column=col).fill = fill
        wb.save(out_xlsx)

        # GARDE-FOU : si on s'apprête à supprimer > ``mass_delete_ratio`` des
        # WAV, on bloque sauf si ``allow_mass_delete=True``. Protège contre un
        # seuil mal configuré (ex: --threshold-chiros=0.99) qui détruirait
        # la nuit entière. L'xlsx annoté est déjà écrit pour revue.
        if out["mass_delete_blocked"]:
            out["errors"].append(
                f"Suppression bloquée : {len(to_delete)}/{total_wav} WAV "
                f"({ratio:.0%}) seraient supprimés (seuil sécurité "
                f"{mass_delete_ratio:.0%}). Inspecte {out_xlsx.name} puis "
                f"relance avec allow_mass_delete=True si c'est intentionnel."
            )
            out["mass_delete_ratio"] = ratio
            out["n_deleted"] = 0
            # On ne record PAS l'action cleanup : le manifest reste en état
            # non-nettoyé, l'utilisateur peut corriger et retenter.
            return out

        # suppression effective (avec progress callback toutes les ~10 unlinks)
        errors = 0
        total_to_delete = len(to_delete)
        for i, p in enumerate(to_delete, 1):
            try:
                p.unlink()
            except OSError as e:
                errors += 1
                out["warnings"].append(f"échec suppression {p.name} : {e}")
            if progress is not None and (i % 10 == 0 or i == total_to_delete):
                try:
                    progress(i, total_to_delete, "cleanup WAV")
                except Exception:
                    pass
        out["n_deleted"] = len(to_delete) - errors

        # stats json : APRÈS la suppression. Le scan lit sa présence comme
        # « nuit nettoyée » ; écrit avant la garde, une nuit bloquée
        # s'affichait nettoyée.
        stats_path = session / "_stats_before_cleanup.json"
        with stats_path.open("w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2, ensure_ascii=False)
        out["stats_file"] = str(stats_path)

        # manifest — status=ok par défaut, patché en verify_failed par
        # pipeline.run_phase_cleanup si la vérification indépendante échoue.
        m.record_action(
            "cleanup",
            status="ok",
            params={
                "thresholds": thresholds,
                "disabled_groups": sorted(disabled),
                "silent_policy": silent_policy,
                "unknown_action": unknown_action,
                "observations_file": obs_path.name,
            },
            stats={
                "wav_total": total_wav,
                "wav_deleted": out["n_deleted"],
                "wav_kept": total_wav - out["n_deleted"],
                "wav_absent_from_portal_kept": len(absent_from_portal),
                "bytes_deleted": total_bytes_to_delete,
                "bytes_kept": total_bytes_all - total_bytes_to_delete,
                "contacts_by_decision": dict(stats_contact),
                "contacts_by_group": dict(stats_group),
            },
            tool_version=TOOL_VERSION,
        )
        m.stats_before_cleanup = stats
        m.save(session)

    return out


# ---------------------------------------------------------------------------
# Nettoyer en lot : aperçu chiffré depuis les simulations
# ---------------------------------------------------------------------------

_REFUSAL_LABELS = {
    "manifest": "manifest illisible",
    "no_tableur": "pas de tableur d'observations",
    "other_participation": "tableur d'une autre participation que celle de la nuit",
    "no_wav_dir": "aucun dossier WAV",
    "columns": "colonnes attendues absentes du tableur",
    "no_contact": "tableur sans contact, analyse probablement en échec sur le portail",
    "no_match": "aucun WAV du dossier dans le tableur, les noms ne correspondent pas",
}


def _fmt_volume(n_bytes: int) -> str:
    if n_bytes >= 1024 ** 3:
        return f"{n_bytes / 1024 ** 3:.2f} Go"
    return f"{n_bytes / 1024 ** 2:.0f} Mo"


def batch_plan_row(name: str, res) -> dict:
    """Une nuit de l'aperçu du lot Nettoyer, depuis sa simulation.

    ``res`` : retour de ``run_phase_cleanup(dry_run=True)``. ``status`` :
    ``ready`` (partira en suppression si l'utilisateur confirme),
    ``refused`` (garde : rien ne sera lancé) ou ``skipped`` (déjà nettoyée).
    """
    if not isinstance(res, dict):
        res = {"errors": [str(res)]}
    files = (res.get("stats") or {}).get("files") or {}
    row = {
        "name": name,
        "status": "ready",
        "reason": "",
        "n_total": int(files.get("total_wav_on_disk") or 0),
        "n_deleted": int(files.get("planned_deleted") or 0),
        "bytes_to_delete": int(files.get("bytes_to_delete") or 0),
        "n_absent_portal": int(files.get("absent_from_portal_kept") or 0),
    }
    errors = list(res.get("errors") or [])
    if res.get("error"):
        errors.insert(0, res["error"])
    warnings = [str(w) for w in (res.get("warnings") or [])]
    if errors:
        row["status"] = "refused"
        reason = _REFUSAL_LABELS.get(res.get("refusal") or "")
        if not reason:
            reason = str(errors[0]).strip().splitlines()[0]
            if len(reason) > 160:
                reason = reason[:157] + "..."
        row["reason"] = reason
    elif not res.get("stats"):
        row["status"] = "skipped"
        if any("déjà nettoyé" in w for w in warnings):
            row["reason"] = "déjà nettoyée"
        else:
            row["reason"] = warnings[0] if warnings else "rien à nettoyer"
    elif res.get("mass_delete_blocked"):
        # Le lot ne passe pas la garde des 80 % : la nuit se nettoie seule,
        # avec sa double confirmation.
        pct = (row["n_deleted"] / row["n_total"]) if row["n_total"] else 0.0
        row["status"] = "refused"
        row["reason"] = (f"{row['n_deleted']} WAV sur {row['n_total']} "
                         f"({pct * 100:.0f} %) à supprimer, plus de 80 % : à "
                         f"nettoyer seule, avec sa confirmation")
    return row


def batch_plan_line(row: dict) -> str:
    """Ligne lisible d'une nuit de l'aperçu."""
    if row.get("status") != "ready":
        return f"  • {row['name']} : {row.get('reason') or '?'}"
    line = (f"  • {row['name']} : {row['n_deleted']} WAV à supprimer sur "
            f"{row['n_total']} ({_fmt_volume(row['bytes_to_delete'])})")
    if row.get("n_absent_portal"):
        line += f" · absents du portail, gardés : {row['n_absent_portal']}"
    return line


def batch_plan_lines(rows: list[dict], max_nights: int | None = None) -> list[str]:
    """Aperçu chiffré d'un lot Nettoyer : par nuit et au total, nuits
    refusées et ignorées. ``max_nights`` : nuits listées par rubrique (le
    reste est résumé), pour une boîte de dialogue."""
    ready = [r for r in rows if r.get("status") == "ready"]
    refused = [r for r in rows if r.get("status") == "refused"]
    skipped = [r for r in rows if r.get("status") == "skipped"]

    def _section(items: list[dict]) -> list[str]:
        shown = items if max_nights is None else items[:max_nights]
        out = [batch_plan_line(r) for r in shown]
        if len(items) > len(shown):
            out.append(f"  + {len(items) - len(shown)} autre(s) nuit(s), "
                       f"détail dans la fenêtre de suivi")
        return out

    lines = ["Simulation terminée : rien n'a encore été supprimé."]
    if ready:
        lines += ["", f"À nettoyer : {len(ready)} nuit(s)"]
        lines += _section(ready)
        n_del = sum(r["n_deleted"] for r in ready)
        n_tot = sum(r["n_total"] for r in ready)
        vol = sum(r["bytes_to_delete"] for r in ready)
        total = (f"Total : {n_del} WAV à supprimer sur {n_tot} "
                 f"({_fmt_volume(vol)})")
        n_abs = sum(r.get("n_absent_portal") or 0 for r in ready)
        if n_abs:
            total += f" · absents du portail, gardés : {n_abs}"
        lines.append(total)
    if refused:
        lines += ["", f"Refusées, non lancées : {len(refused)} nuit(s)"]
        lines += _section(refused)
    if skipped:
        lines += ["", f"Ignorées : {len(skipped)} nuit(s)"]
        lines += _section(skipped)
    return lines


def cleanup_outcome_line(res) -> str | None:
    """Bilan d'une suppression réelle (lot), ou None si rien n'a tourné."""
    if not isinstance(res, dict) or "n_deleted" not in res or res.get("errors"):
        return None
    files = (res.get("stats") or {}).get("files") or {}
    line = (f"WAV supprimés : {res['n_deleted']} sur "
            f"{files.get('total_wav_on_disk', 0)}")
    n_abs = files.get("absent_from_portal_kept") or 0
    if n_abs:
        line += f" · absents du portail, gardés : {n_abs}"
    return line


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_plan(out: dict) -> None:
    print(f"\nSession : {out['session']}")
    if out.get("observations_input"):
        print(f"Obs (entrée)    : {Path(out['observations_input']).name}")
    if out.get("wav_dir"):
        print(f"WAV à balayer   : {out['wav_dir']}")
    if out.get("stats"):
        s = out["stats"]
        c = s["contacts"]
        f = s["files"]
        print(f"\nContacts xlsx : {c['total']}")
        for dec in ("kept", "deleted_noise", "deleted_low_confidence",
                    "deleted_group_disabled", "deleted_unknown_group"):
            n = c["by_decision"].get(dec, 0)
            if n:
                print(f"   {dec:<28s} {n:6d}")
        print("\nPar groupe :")
        for g in GROUPS:
            n = c["by_group"].get(g, 0)
            if n:
                print(f"   {g:<10s} {n:6d}")
        print(f"\nFichiers WAV sur disque : {f['total_wav_on_disk']}")
        print(f"   dans xlsx            : {f['in_xlsx']}")
        print(f"   silencieux           : {f['silent_on_disk']}")
        if f.get("absent_from_portal_kept"):
            print(f"   absents du portail   : {f['absent_from_portal_kept']} (gardés)")
        print(f"   → conservés (plan)   : {f['planned_kept']}")
        print(f"   → supprimés (plan)   : {f['planned_deleted']}")
        mb = f['bytes_to_delete'] / (1024 * 1024)
        total_mb = f['bytes_total'] / (1024 * 1024)
        print(f"   → espace libéré      : {mb:.1f} MB  / {total_mb:.1f} MB total")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--silent-policy", choices=("delete", "keep"), default="delete",
                    help="sort des WAV présents mais absents du xlsx (défaut: delete)")
    ap.add_argument("--unknown-action", choices=("keep", "delete"), default="keep",
                    help="sort des contacts non classés (défaut: keep = conservés)")
    for g in ("chiros", "orthos", "micromam", "oiseaux"):
        ap.add_argument(f"--threshold-{g}", type=float, default=0.5,
                        help=f"seuil minimum de proba pour {g} (défaut 0.5)")
        ap.add_argument(f"--disable-{g}", action="store_true",
                        help=f"désactive le groupe {g} (= supprime tout)")
    args = ap.parse_args()

    thresholds = {
        "chiros": args.threshold_chiros,
        "orthos": args.threshold_orthos,
        "micromam": args.threshold_micromam,
        "oiseaux": args.threshold_oiseaux,
    }
    disabled: set[str] = {
        g for g in ("chiros", "orthos", "micromam", "oiseaux")
        if getattr(args, f"disable_{g}")
    }

    if not args.session.is_dir():
        print(f"❌ session introuvable : {args.session}", file=sys.stderr)
        return 2

    print(f"Seuils : {thresholds}")
    if disabled:
        print(f"Groupes désactivés : {sorted(disabled)}")
    print(f"Politique silencieux : {args.silent_policy}")
    print(f"Politique taxon non classé : {args.unknown_action}")

    out = cleanup_session(
        session=args.session,
        thresholds=thresholds,
        disabled=disabled,
        silent_policy=args.silent_policy,
        unknown_action=args.unknown_action,
        dry_run=args.dry_run,
        force=args.force,
    )

    _print_plan(out)
    if out["warnings"]:
        print("\n⚠  Avertissements :")
        for w in out["warnings"]:
            print(f"   - {w}")
    if out["errors"]:
        print("\n❌ Erreurs :", file=sys.stderr)
        for e in out["errors"]:
            print(f"   - {e}", file=sys.stderr)
        return 1

    if args.dry_run:
        print("\n(dry-run, rien n'a été touché)")
    else:
        print(f"\n✓ xlsx annoté   : {Path(out['observations_output']).name}")
        print("✓ stats         : _stats_before_cleanup.json")
        print(f"✓ WAV supprimés : {out.get('n_deleted', 0)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
