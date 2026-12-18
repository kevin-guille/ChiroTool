"""
gui_runner.py : exécution d'une phase pipeline en arrière-plan, avec une
fenêtre de suivi.

Principe :
  - Une fenêtre (modale pour une action, non modale pour un lot) montre le
    journal, une barre de progression et un bouton Fermer.
  - Un fil de travail fait tourner la phase. Il n'appelle jamais Tk : il
    dépose ses lignes, sa progression et son résultat dans une file.
  - Le fil de l'interface relit cette file toutes les 100 ms (``_pump``).
  - À la fin, l'erreur éventuelle est écrite en clair dans la fenêtre et
    dans ``chirotool.log``, avec la nuit concernée.
"""

from __future__ import annotations

import collections
import logging
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from gui_windowing import bind_modal, promote_to_taskbar

_log = logging.getLogger("chirotool.run")

_PUMP_MS = 100            # relecture de la file par le fil de l'interface
_PUMP_MAX_LINES = 400     # lignes affichées par passage (gros journaux)


def log_file_hint() -> str:
    """Chemin du journal, pour le montrer à l'utilisateur."""
    try:
        from gui_config import config_dir
        return str(config_dir() / "chirotool.log")
    except Exception:
        return "chirotool.log"


def error_lines(result: dict | None) -> list[str]:
    """Erreurs d'un résultat de phase, en lignes lisibles (sans doublon).

    Accepte ``error`` (texte) et ``errors`` (liste). Une liste n'est plus
    affichée sous forme ``['…']``.
    """
    if not isinstance(result, dict):
        return []
    out: list[str] = []
    raw = []
    if result.get("error"):
        raw.append(result["error"])
    errs = result.get("errors")
    if isinstance(errs, (list, tuple)):
        raw.extend(errs)
    elif errs:
        raw.append(errs)
    for item in raw:
        if isinstance(item, (list, tuple)):
            parts = [str(x) for x in item if x]
        else:
            parts = [str(item)]
        for p in parts:
            p = p.strip()
            if p and p not in out:
                out.append(p)
    return out


def background_message(kind: str, label: str = "") -> str:
    """Texte de « Arrière-plan » selon ce qui tourne vraiment.

    Préparer et Nettoyer tournent sur ce PC. L'envoi des WAV aussi. Seule
    l'attente de l'analyse se passe sur les serveurs Vigie-Chiro.
    """
    low = (label or "").lower()
    if low.startswith("wait tadarida"):
        return (
            "L'analyse Tadarida tourne sur les serveurs Vigie-Chiro, pas sur "
            "ton PC. Fermer cette fenêtre ne casse rien.\n\n"
            "Pour récupérer le tableur plus tard :\n"
            "  • relance « Upload + Tadarida » sur la même nuit (la "
            "participation existante est reprise) ;\n"
            "  • ou onglet Registre, bouton « 🔄 Sync API ».\n\n"
            "Fermer la fenêtre maintenant ?"
        )
    if kind == "batch":
        return (
            "Le lot continue sur ce PC tant que ChiroTool reste ouvert. "
            "Ne ferme pas ChiroTool avant la fin.\n\n"
            "Les nuits du lot restent réservées. Le bouton du lot rouvre "
            "cette fenêtre.\n\n"
            "Fermer la fenêtre maintenant ?"
        )
    if kind == "upload" or "upload" in low:
        return (
            "L'envoi des WAV continue depuis ce PC tant que ChiroTool reste "
            "ouvert. Ne ferme pas ChiroTool avant la fin de l'envoi.\n\n"
            "Recliquer « Upload » sur cette nuit rouvre cette fenêtre.\n\n"
            "Fermer la fenêtre maintenant ?"
        )
    return (
        "Le traitement continue sur ce PC tant que ChiroTool reste ouvert. "
        "Ne ferme pas ChiroTool avant la fin.\n\n"
        "Recliquer sur l'action de cette nuit rouvre cette fenêtre.\n\n"
        "Fermer la fenêtre maintenant ?"
    )


def _accepts_progress(worker) -> bool:
    """True si ``worker`` accepte un 2e argument (progress)."""
    import inspect
    try:
        params = list(inspect.signature(worker).parameters.values())
    except (TypeError, ValueError):
        return True
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return True
    positional = [p for p in params
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return len(positional) >= 2


def is_wait_label(label: str) -> bool:
    """Progression en secondes d'attente Tadarida, pas en fichiers.

    « nuits finalisées 2/5 » (phase 2 d'un lot) compte des nuits : ce
    n'est pas une attente en secondes.
    """
    return (label or "").lower().startswith("wait tadarida")


class RunDialog(ctk.CTkToplevel):
    """Fenêtre de suivi d'une phase pipeline."""

    def __init__(self, master, title: str,
                 worker: Callable[[Callable[[str], None]], dict],
                 on_done: Callable[[dict], None] | None = None,
                 modal: bool = True,
                 kind: str = "local",
                 on_error: Callable[[str], None] | None = None):
        super().__init__(master)
        self.title(title)
        self.geometry("720x520")
        self.minsize(600, 400)
        # Un lot dure des heures. La fenêtre de suivi reste visible, mais
        # elle ne prend pas les clics : le reste de l'application sert à
        # regarder les nuits déjà faites. Une action unitaire reste modale.
        self._modal = modal
        if modal:
            bind_modal(self, master)
        else:
            try:
                self.transient(master)
            except Exception:
                pass
            promote_to_taskbar(self)

        self.worker = worker
        self.on_done = on_done
        # Rappel après une exception du fil (texte de l'erreur) : rafraîchir
        # l'écran sans passer par on_done, qui attend un résultat complet.
        self.on_error = on_error
        self.result: dict | None = None
        self._title_text = title
        self._kind = kind
        # Initialisé AVANT tout after() : _on_close_attempt lit self._done, et
        # l'utilisateur peut fermer la fenêtre dans les 100ms avant _launch.
        self._done = False
        self._backgrounded = False
        # File remplie par le fil de travail, vidée par le fil de l'interface.
        self._lines: collections.deque[str] = collections.deque()
        self._progress_latest: tuple | None = None
        self._progress_shown: tuple | None = None
        self._progress_label = ""
        self._final: tuple | None = None

        self._build_ui(title)
        self.protocol("WM_DELETE_WINDOW", self._on_close_attempt)

        self.after(100, self._launch)

    def _build_ui(self, title: str):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkLabel(self, text=title,
                                font=ctk.CTkFont(size=15, weight="bold"),
                                anchor="w")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))

        self.textbox = ctk.CTkTextbox(self, font=ctk.CTkFont(family="Consolas", size=11),
                                        wrap="none", activate_scrollbars=True)
        self.textbox.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 10))
        self.textbox.configure(state="disabled")

        # --- Bloc progression (barre + label pourcentage + ETA)
        # Masqué par défaut, affiché dès que update_progress() est appelé.
        self._progress_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._progress_frame.grid(row=2, column=0, sticky="ew",
                                     padx=16, pady=(0, 6))
        self._progress_frame.grid_columnconfigure(0, weight=1)
        self._progress_frame.grid_remove()  # caché par défaut

        self.progress_bar = ctk.CTkProgressBar(self._progress_frame, height=12)
        self.progress_bar.set(0.0)
        self.progress_bar.grid(row=0, column=0, sticky="ew", padx=(0, 10))

        self.progress_lbl = ctk.CTkLabel(
            self._progress_frame, text="", width=200,
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=("gray35", "gray70"),
            anchor="e",
        )
        self.progress_lbl.grid(row=0, column=1, sticky="e")

        # --- Footer (status + bouton fermer)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 14))
        footer.grid_columnconfigure(0, weight=1)

        self.status_lbl = ctk.CTkLabel(
            footer, text="⏳  Préparation…",
            font=ctk.CTkFont(size=12),
            anchor="w", justify="left", wraplength=420,
        )
        self.status_lbl.grid(row=0, column=0, sticky="w")

        # Bouton « Arrière-plan » : cache la fenêtre, le travail continue.
        # Son texte dépend de la phase (background_message).
        self.background_btn = ctk.CTkButton(
            footer, text="🔌 Arrière-plan", width=140, height=32,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            hover_color=("gray75", "gray35"),
            command=self._on_background,
        )
        self.background_btn.grid(row=0, column=1, sticky="e", padx=(0, 6))
        self.background_btn.grid_remove()  # affiché avec la progression

        self.close_btn = ctk.CTkButton(footer, text="Fermer", width=120, height=32,
                                         state="disabled",
                                         command=self._on_close_attempt)
        self.close_btn.grid(row=0, column=2, sticky="e")

        # État ETA : timestamp du 1er appel progress pour un (total) donné
        self._progress_start_ts: float | None = None
        self._progress_last_total: int | None = None

    # -- Entrées du fil de travail (aucun appel Tk ici) ----------------------

    def log(self, line: str):
        """Ajoute une ligne. Appelable depuis n'importe quel fil."""
        self._lines.append(str(line))

    def update_progress(self, done: int, total: int, label: str = ""):
        """Dernière progression connue. Appelable depuis n'importe quel fil."""
        self._progress_latest = (done, total, label or "")

    # -- Fil de l'interface ----------------------------------------------------

    def _append(self, line: str):
        self._append_many([line])

    def _append_many(self, lines: list[str]):
        # Le widget a pu être détruit entre-temps : on ignore proprement.
        try:
            if not self.winfo_exists():
                return
            self.textbox.configure(state="normal")
            self.textbox.insert("end", "\n".join(lines) + "\n")
            self.textbox.see("end")
            self.textbox.configure(state="disabled")
        except Exception:
            pass

    def _pump(self):
        """Relit la file du fil de travail. Toujours sur le fil de l'interface."""
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        batch: list[str] = []
        while self._lines and len(batch) < _PUMP_MAX_LINES:
            batch.append(self._lines.popleft())
        if batch:
            self._append_many(batch)
        latest = self._progress_latest
        if latest is not None and latest != self._progress_shown:
            self._progress_shown = latest
            self._apply_progress(*latest)
        if self._final is not None and not self._lines:
            status, payload = self._final
            self._final = None
            if status == "ok":
                self._on_finish_ok()
            else:
                self._on_finish_err(payload)
            return
        try:
            self.after(_PUMP_MS, self._pump)
        except Exception:
            pass

    def _apply_progress(self, done: int, total: int, label: str):
        try:
            if not self.winfo_exists():
                return
            self._progress_label = label
            # Reset des compteurs si on change de "phase" (total différent)
            if self._progress_last_total != total:
                self._progress_last_total = total
                self._progress_start_ts = time.monotonic()
            self._progress_frame.grid()
            # Attente Tadarida : done/total = SECONDES écoulées / délai, pas
            # des fichiers. Pas d'ETA ni de ratio trompeur.
            is_wait = is_wait_label(label)
            pct = (done / total) if total else 0.0
            self.progress_bar.set(min(1.0, max(0.0, pct)))

            if is_wait:
                mins = done // 60
                txt = f"{label}   ·   {mins} min d'attente"
            else:
                elapsed = time.monotonic() - (self._progress_start_ts or time.monotonic())
                if done > 0 and elapsed > 1.0 and total:
                    rate = done / elapsed
                    eta = int((total - done) / rate) if rate > 0 else 0
                    eta_s = (f"{eta // 60}m{eta % 60:02d}s"
                             if eta >= 60 else f"{eta}s")
                    txt = f"{done}/{total}  ({int(pct * 100)}%)  ETA {eta_s}"
                else:
                    txt = f"{done}/{total}  ({int(pct * 100)}%)"
                if label:
                    txt = f"{label}   {txt}"
            self.progress_lbl.configure(text=txt)

            if not self._done:
                self.background_btn.grid()
            if is_wait:
                self.status_lbl.configure(
                    text="⏳  Tadarida analyse côté serveur, "
                         "tu peux fermer en arrière-plan.",
                    text_color=("gray35", "gray70"),
                )
        except Exception:
            pass

    def _on_background(self):
        """Cache la fenêtre, le travail continue. Texte selon la phase."""
        from tkinter import messagebox
        ok = messagebox.askyesno(
            "Continuer en arrière-plan ?",
            background_message(self._kind, self._progress_label),
            parent=self,
        )
        if ok:
            self._withdraw_to_background()

    # -- Lancement ---------------------------------------------------------

    def _launch(self):
        self._done = False

        def _run():
            try:
                # Les worker() récents acceptent (log, progress), les anciens
                # (log,). On lit la signature AVANT l'appel : un TypeError
                # levé pendant le travail ne relance plus tout le traitement.
                if _accepts_progress(self.worker):
                    result = self.worker(self.log, self.update_progress)
                else:
                    result = self.worker(self.log)
                self.result = result
                self._final = ("ok", result)
            except Exception:
                self._final = ("err", traceback.format_exc())

        threading.Thread(target=_run, daemon=True).start()
        self._pump()

    def _on_finish_ok(self):
        self._done = True
        result = self.result or {}
        errors = error_lines(result)
        warnings = result.get("warnings") or []

        if warnings:
            self._append("")
            self._append("=== Avertissements ===")
            for w in warnings:
                self._append(f"⚠  {w}")

        try:
            self.background_btn.grid_remove()
        except Exception:
            pass
        if errors:
            # Le texte de l'erreur est toujours montré (issue #21 : la
            # fenêtre disait « Terminé avec erreurs » sans dire laquelle).
            self._append("")
            self._append("=== Erreur ===")
            for e in errors:
                self._append(f"✗  {e}")
            self._append("")
            self._append(f"Journal : {log_file_hint()}")
            _log.error("%s : %s", self._title_text, " | ".join(errors))
            self.status_lbl.configure(
                text="✗  Terminé avec erreurs : le détail est ci-dessus.",
                text_color=("#cf222e", "#f85149"))
        elif warnings:
            _log.warning("%s : %s", self._title_text,
                         " | ".join(str(w) for w in warnings))
            self.status_lbl.configure(text="⚠  Terminé avec avertissements",
                                         text_color=("#bf8700", "#d29922"))
        else:
            _log.info("%s : terminé", self._title_text)
            self.status_lbl.configure(text="✓  Terminé",
                                         text_color=("#2ea043", "#2ea043"))
        self.close_btn.configure(state="normal")
        if self.on_done:
            try:
                self.on_done(self.result or {})
            except Exception:
                _log.exception("%s : rappel de fin en échec", self._title_text)
                self._append(f"\n[callback on_done a levé] {traceback.format_exc()}")
        self._show_if_backgrounded()

    def _on_finish_err(self, err: str):
        self._done = True
        _log.error("%s : exception\n%s", self._title_text, err)
        last = (err.strip().splitlines() or ["erreur inconnue"])[-1]
        self._append("\n=== Exception ===\n" + err)
        self._append(f"Journal : {log_file_hint()}")
        try:
            self.background_btn.grid_remove()
        except Exception:
            pass
        self.status_lbl.configure(text=f"✗  Échec : {last}",
                                     text_color=("#cf222e", "#f85149"))
        self.close_btn.configure(state="normal")
        # L'écran suit le disque même après une exception (dossier déjà
        # renommé par Préparer, par exemple). L'erreur reste affichée.
        if self.on_error:
            try:
                self.on_error(last)
            except Exception:
                _log.exception("%s : rappel d'erreur en échec", self._title_text)
        self._show_if_backgrounded()

    def _show_if_backgrounded(self):
        """Traitement fini alors que la fenêtre était cachée : elle revient
        devant, avec son résultat. Sans reprendre la souris : un traitement
        terminé n'a plus rien à bloquer."""
        if not self._backgrounded:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self._backgrounded = False
        try:
            self.deiconify()
            self.lift()
        except Exception:
            pass

    def _on_close_attempt(self):
        if self._done:
            self.destroy()
            return
        # Phase encore en cours : demande confirmation avant de laisser
        # l'utilisateur fermer. Le travail continue (même texte que le
        # bouton Arrière-plan, selon la phase).
        try:
            from tkinter import messagebox
            ok = messagebox.askyesno(
                "Fermer pendant le traitement ?",
                background_message(self._kind, self._progress_label),
                parent=self,
            )
        except Exception:
            ok = False
        if ok:
            self._withdraw_to_background()

    def _withdraw_to_background(self):
        """Cache la fenêtre, le worker continue. Recliquer l'action la rouvre.

        Sans ``grab_release``, la modale invisible garde les clics : plus
        aucun bouton de la fenêtre principale ne répond.
        """
        self._backgrounded = True
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.withdraw()
        except Exception:
            try:
                self.destroy()
            except Exception:
                pass

    def reveal(self):
        """Ramène une fenêtre mise en arrière-plan."""
        self._backgrounded = False
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
            # Terminé : la fenêtre montre un résultat, elle ne bloque rien.
            if self._modal and not self._done:
                self.grab_set()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Helpers de haut niveau : enveloppent les phases du pipeline
# ---------------------------------------------------------------------------

class _StdoutRouter:
    """Redirige sys.stdout vers le bon ``log`` selon le thread courant.

    L'ancienne implémentation échangeait le ``sys.stdout`` global à chaque
    appel : avec des phases concurrentes (upload d'une nuit + attente Tadarida
    d'une autre, en batch), deux threads se marchaient dessus → un thread
    remettait stdout à ``None`` pendant que l'autre lisait ``.buf`` →
    ``AttributeError: 'NoneType' object has no attribute 'buf'``.

    Ici un routeur UNIQUE est installé une fois ; chaque thread enregistre son
    propre callback ``log``. Pas de swap concurrent, pas de sortie mal aiguillée.
    """

    def __init__(self, original):
        self._original = original
        self._logs: dict[int, object] = {}
        self._bufs: dict[int, str] = {}
        self._lock = threading.Lock()

    def register(self, log):
        with self._lock:
            self._logs[threading.get_ident()] = log

    def unregister(self):
        tid = threading.get_ident()
        with self._lock:
            log = self._logs.pop(tid, None)
            rest = self._bufs.pop(tid, "")
        if rest and log is not None:
            try:
                log(rest)
            except Exception:
                pass

    def write(self, s):
        tid = threading.get_ident()
        log = self._logs.get(tid)
        if log is None:
            # Thread sans capture active → sortie d'origine (None en exe windowed)
            if self._original is not None:
                try:
                    self._original.write(s)
                except Exception:
                    pass
            return
        buf = self._bufs.get(tid, "") + s
        lines = []
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            lines.append(line)
        self._bufs[tid] = buf
        for line in lines:
            try:
                log(line)
            except Exception:
                pass

    def flush(self):
        pass

    def bound(self):
        """Sortie liée au journal du fil courant, utilisable par ses sous-fils.

        Les fils d'envoi d'un Upload ne sont pas enregistrés : leurs
        ``print`` partaient vers la sortie d'origine (rien, dans l'exe).
        Le fil qui lance l'envoi prend cette sortie et la passe à ses fils.
        """
        log = self._logs.get(threading.get_ident())
        if log is None:
            return self._original
        return _BoundWriter(log)


class _BoundWriter:
    """Écrit des lignes vers un ``log`` donné, depuis plusieurs fils."""

    def __init__(self, log):
        self._log = log
        self._buf = ""
        self._lock = threading.Lock()

    def write(self, s):
        with self._lock:
            buf = self._buf + str(s)
            lines = []
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                lines.append(line)
            self._buf = buf
        for line in lines:
            try:
                self._log(line)
            except Exception:
                pass

    def flush(self):
        with self._lock:
            rest, self._buf = self._buf, ""
        if rest:
            try:
                self._log(rest)
            except Exception:
                pass


_STDOUT_ROUTER: _StdoutRouter | None = None
_STDOUT_ROUTER_LOCK = threading.Lock()


def _capture_stdout(fn, log):
    """Exécute fn(), redirige son stdout vers log(line) — thread-safe."""
    global _STDOUT_ROUTER
    with _STDOUT_ROUTER_LOCK:
        if _STDOUT_ROUTER is None:
            _STDOUT_ROUTER = _StdoutRouter(sys.stdout)
            sys.stdout = _STDOUT_ROUTER
        elif sys.stdout is not _STDOUT_ROUTER:
            # sys.stdout a été remplacé depuis (autre outil, tests) : on
            # rebranche le routeur devant la nouvelle sortie.
            _STDOUT_ROUTER._original = sys.stdout
            sys.stdout = _STDOUT_ROUTER
    _STDOUT_ROUTER.register(log)
    try:
        return fn()
    finally:
        _STDOUT_ROUTER.unregister()


def run_prep(session_path: Path, meta, *, dry_run: bool = False, force: bool = False):
    """Retourne un worker compatible RunDialog pour la phase prep."""
    from pipeline import run_phase_prep

    def worker(log, progress=None):
        log(f"Session : {session_path}")
        log(f"Meta    : site={meta.n_site_tadarida} pt={meta.n_point_fixe} "
            f"pass{meta.n_passage} enr#{meta.n_enregistreur} ({meta.n_serie}) "
            f"{meta.date_debut:%Y-%m-%d}")
        log("")
        log("=== Phase PREP ===")
        log("")
        result = _capture_stdout(
            lambda: run_phase_prep(session_path, meta, dry_run=dry_run,
                                     force=force, progress=progress),
            log,
        )
        # Bilan lisible : la fenêtre finissait sur « Terminé » sans dire
        # combien de WAV avaient été renommés ni de tranches écrites.
        try:
            from pipeline import _summarize_step
            steps = (result or {}).get("steps") or []
            # Refus (identité, méta) : un bilan « rename : 0 OK » ferait
            # croire que tout s'est bien passé. En échec, on ne garde que
            # les étapes qui ont vraiment fait quelque chose.
            if (result or {}).get("error"):
                steps = [st for st in steps
                         if int(st.get("executed") or 0)
                         or int(st.get("written") or 0)]
            if steps:
                log("")
                for step in steps:
                    log(f"  {_summarize_step(step)}")
        except Exception:
            pass
        return result

    return worker


def run_cleanup(session_path: Path, meta, settings,
                *, dry_run: bool = False, force: bool = False,
                allow_mass_delete: bool = False):
    from pipeline import run_phase_cleanup

    thresholds = {
        "chiros": settings.threshold_chiros,
        "orthos": settings.threshold_orthos,
        "micromam": settings.threshold_micromam,
        "oiseaux": settings.threshold_oiseaux,
    }

    def worker(log, progress=None):
        log(f"Session : {session_path}")
        log(f"Seuils : chiros≥{thresholds['chiros']} "
            f"ortho≥{thresholds['orthos']} mam≥{thresholds['micromam']} "
            f"oisx≥{thresholds['oiseaux']}")
        log(f"Silent : {settings.silent_policy}   Unknown : {settings.unknown_action}")
        log("")
        log("=== Phase CLEANUP ===")
        log("")
        return _capture_stdout(
            lambda: run_phase_cleanup(
                session_path, thresholds, set(), settings.silent_policy,
                settings.unknown_action, dry_run=dry_run, force=force,
                allow_mass_delete=allow_mass_delete,
                meta=meta, progress=progress,
            ),
            log,
        )

    return worker


def run_upload_flow(session_path: Path, meta, token: str,
                    *, dry_run: bool = False,
                    participation_payload: dict | None = None):
    """Phase upload + wait + fetch en une passe (long !).

    ``participation_payload`` : payload collecté par le wizard GUI
    (météo, config, commentaire, dates). Si None, des défauts sont utilisés.
    """
    from pipeline import (
        run_phase_fetch, run_phase_upload, run_phase_wait, upload_followup,
    )

    def worker(log, progress=None):
        log(f"Session : {session_path}")
        log(f"Meta    : site={meta.n_site_tadarida} pt={meta.n_point_fixe} "
            f"pass{meta.n_passage}")
        log("")
        log("=== Phase UPLOAD ===")
        r = _capture_stdout(
            lambda: run_phase_upload(
                session_path, meta, dry_run=dry_run,
                token=token,
                participation_payload=participation_payload,
                progress=progress,
            ),
            log,
        )
        if r.get("error"):
            return r
        if dry_run:
            log("(dry-run → on saute wait + fetch)")
            return r
        mode = upload_followup(r)
        if mode == "done":
            log("Nuit déjà analysée, tableur déjà dans le dossier.")
            return r
        if mode == "fetch":
            log("")
            log("=== Phase FETCH (nuit déjà analysée) ===")
            return _capture_stdout(
                lambda: run_phase_fetch(
                    session_path, token=token, force=False, progress=progress),
                log,
            )

        log("")
        log("=== Phase WAIT Tadarida ===")
        r_wait = _capture_stdout(
            lambda: run_phase_wait(session_path, token=token,
                                     poll_interval=60, progress=progress),
            log,
        )
        if r_wait.get("error"):
            return r_wait

        log("")
        log("=== Phase FETCH observations ===")
        r_fetch = _capture_stdout(
            lambda: run_phase_fetch(session_path, token=token, force=False,
                                      progress=progress),
            log,
        )
        return r_fetch

    return worker


def run_repair_diagnose(session_path: Path, token: str):
    """Worker RunDialog : diagnostic dry-run d'une session (aucune écriture)."""
    from repair import diagnose_and_repair_session, format_repair_report

    def worker(log, progress=None):
        log(f"Session : {session_path}")
        log("")
        log("=== Diagnostic (dry-run) : aucune modification ===")
        log("Lecture des WAV locaux, puis comparaison avec le portail.")
        log("Le statut en bas indique l'étape. Plusieurs minutes sur un gros Data_k.")
        log("")
        if progress:
            progress(0, 0, "WAV locaux")
        report = diagnose_and_repair_session(
            session_path, token=token, apply=False, progress=progress,
        )
        text = format_repair_report(report)
        for line in text.splitlines():
            log(line)
        log("")
        # Le rapport structuré est renvoyé pour la suite du flux UI
        # (confirmations + apply). Pas d'erreur fatale si juste des notes.
        out = dict(report)
        out["_formatted"] = text
        if report.get("errors") and not report.get("participation_id"):
            out["error"] = "; ".join(report["errors"])
        return out

    return worker


def run_repair_apply(
    session_path: Path,
    token: str,
    *,
    allow_trigger: bool = False,
    confirm_trigger: bool = False,
    allow_fetch: bool = True,
    allow_sync_meta: bool = True,
    allow_set_uploaded: bool = True,
    allowed_meta_changes: list | None = None,
    registry=None,
    registry_session_id: str | None = None,
):
    """Worker RunDialog : applique la réparation selon les confirmations UI."""
    from repair import diagnose_and_repair_session, format_repair_report

    def worker(log, progress=None):
        log(f"Session : {session_path}")
        log("")
        log("=== Réparation (apply) ===")
        log(f"  allow_trigger   = {allow_trigger}")
        log(f"  confirm_trigger = {confirm_trigger}")
        log(f"  allow_fetch     = {allow_fetch}")
        log(f"  allow_sync_meta = {allow_sync_meta}")
        log(f"  allow_set_uploaded = {allow_set_uploaded}")
        log("")
        report = diagnose_and_repair_session(
            session_path,
            token=token,
            apply=True,
            allow_trigger=allow_trigger,
            confirm_trigger=confirm_trigger,
            allow_fetch=allow_fetch,
            allow_sync_meta=allow_sync_meta,
            allow_set_uploaded=allow_set_uploaded,
            allowed_meta_changes=allowed_meta_changes,
            registry=registry,
            registry_session_id=registry_session_id,
            progress=progress,
        )
        text = format_repair_report(report)
        for line in text.splitlines():
            log(line)
        log("")
        if report.get("applied_actions"):
            log(f"✓ Appliqué : {', '.join(report['applied_actions'])}")
        else:
            log("Aucune action appliquée (tout déjà cohérent, ou refusé).")
        out = dict(report)
        out["_formatted"] = text
        if report.get("errors"):
            # Erreurs non fatales possibles (ex. registry) : signaler sans
            # bloquer le callback de refresh si des actions ont réussi.
            if not report.get("applied_actions"):
                out["error"] = "; ".join(report["errors"])
            else:
                out["warnings"] = list(report.get("errors") or [])
        return out

    return worker
