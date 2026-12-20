"""
gui_app.py — point d'entrée de la GUI ChiroTool.

Sprint 1 : squelette + liste sessions + scan.

Usage :
    python gui_app.py

À terme : packagé en .exe via PyInstaller.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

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

try:
    import customtkinter as ctk
except ImportError:
    print("ERREUR : customtkinter n'est pas installé.\n"
          "Fais : python -m pip install customtkinter", file=sys.stderr)
    raise SystemExit(1)

from chiro_core import SessionState, analyze_session, walk_sessions
from credentials import load_token
from gui_config import (
    config_dir, load_settings, remember_workspace,
    save_settings, single_instance_acquire, storage_info,
)
from gui_history import HistoryPanel
from gui_map import MapPanel
from gui_tooltip import WidgetTooltip
from gui_registry import RegistryPanel
from gui_preferences import PreferencesDialog
from gui_runner import (
    RunDialog,
    run_cleanup,
    run_prep,
    run_repair_apply,
    run_repair_diagnose,
    run_upload_flow,
)
from gui_validation import (
    ValidationView, existing_copy_initiales, find_observations_xlsx,
)
from gui_synthesis import SynthesisView
from gui_wizard import open_wizard
from gui_windowing import bind_modal, install_show_desktop_restore

_log = logging.getLogger("chirotool.app")

# Nuits en cours d'analyse : 1re vérification 1 min après l'ouverture,
# puis toutes les 10 min, 30 nuits au plus par passage.
ANALYSIS_POLL_FIRST_MS = 60_000
ANALYSIS_POLL_EVERY_MS = 600_000
ANALYSIS_POLL_MAX = 30


def _has_observations_table(path) -> bool:
    """Un tableur d'observations est-il déjà à la racine de la nuit ?"""
    try:
        with os.scandir(path) as it:
            for e in it:
                low = e.name.lower()
                if (low.startswith("participation-") and "observations" in low
                        and low.endswith((".xlsx", ".csv"))
                        and "_cleanup" not in low):
                    return True
    except OSError:
        return False
    return False


def check_pending_analyses(items, token: str) -> list[dict]:
    """État Tadarida des nuits ``[(nom, chemin)]`` (fil de travail).

    Lit l'identifiant de participation dans chaque manifest, puis une
    requête par nuit. Arrêt au premier jeton expiré. Une erreur réseau sur
    une nuit la saute.
    """
    from manifest import Manifest
    from vigiechiro_api import TokenExpiredError, VigieChiroClient
    client = VigieChiroClient(token, source="background")
    out: list[dict] = []
    for name, path in items:
        try:
            m = Manifest.load(Path(path))
            pid = (m.meta or {}).get("vigiechiro_participation_id") if m else None
            # Nuit déjà analysée ou nettoyée selon son manifest : rien à
            # annoncer, même si le tableur a été supprimé.
            if m is not None and (m.is_done("analyze") or m.is_done("cleanup")):
                pid = None
        except Exception:
            pid = None
        if not pid:
            continue
        try:
            st = client.participation_status(pid)
        except TokenExpiredError:
            out.append({"token_expired": True})
            break
        except Exception:
            continue
        out.append({"name": name, "path": str(path),
                    "participation_id": pid,
                    "etat": str(st.get("etat") or "").strip().upper(),
                    "message": st.get("message")})
    return out

_BATCH_PHASE_LABELS = {
    "prep": "Préparer",
    "upload": "Upload + Tadarida",
    "cleanup": "Nettoyer",
}


APP_TITLE = "ChiroTool"
try:
    from version import __version__ as APP_VERSION
except Exception:                       # version.py absent (cas improbable)
    APP_VERSION = "?"
MIN_WIDTH = 1100
MIN_HEIGHT = 700


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.0f} PB"


def _token_dead(exc: BaseException) -> bool:
    """Vrai si l'exception vient d'un jeton Vigie-Chiro expiré."""
    if type(exc).__name__ == "TokenExpiredError":
        return True
    msg = str(exc).lower()
    return "expir" in msg and ("jeton" in msg or "token" in msg)


def _dialog_hidden(dlg) -> bool:
    """Vrai si une fenêtre de suivi est cachée (mise en arrière-plan)."""
    if getattr(dlg, "_backgrounded", False):
        return True
    try:
        return not dlg.winfo_viewable()
    except Exception:
        return False


def _session_status_glyph(s: SessionState) -> tuple[str, str]:
    """Retourne (glyph, couleur).

    Glyphs :
      ● vert    : session complète (rename + te10 + analyzed + cleaned)
      ⏳ orange : participation créée côté serveur mais xlsx pas récupéré
                 (Tadarida en cours OU upload interrompu — relancer pour finir)
      ● jaune  : étape intermédiaire en cours
      ● rouge  : brut (rien fait)
    """
    done = sum([s.flag_renamed, s.flag_te10_done, s.flag_analyzed, s.flag_cleaned])
    if done == 4:
        return "●", "#2ea043"          # vert : complet
    if getattr(s, "flag_pending_fetch", False):
        return "⏳", "#e67e22"          # orange : upload incomplet à reprendre
    if done == 0:
        return "●", "#f85149"          # rouge : brut
    return "●", "#d29922"              # jaune : en cours


def _session_flag_parts(state) -> list[str]:
    """Étapes affichées sous le nom de la nuit, dans la liste."""
    parts = []
    if state.flag_renamed:
        parts.append("renommé")
    if state.flag_te10_done:
        parts.append("TE×10")
    elif getattr(state, "flag_te10_interrupted", False):
        # Marque « en cours » restée dans le manifest : Préparer reprend.
        parts.append("TE×10 interrompu")
    elif getattr(state, "has_data_k_mirror", False):
        parts.append("Data_k incomplet")
    if state.flag_analyzed:
        parts.append("analysé")
    if state.flag_cleaned:
        parts.append("nettoyé")
    if getattr(state, "flag_pending_fetch", False):
        parts.append("⏳ à reprendre")
    return parts


# ---------------------------------------------------------------------------
# SessionCard : une ligne cliquable dans la liste
# ---------------------------------------------------------------------------

class SessionCard(ctk.CTkFrame):
    def __init__(self, master, state: SessionState, on_click,
                  on_batch_toggle=None):
        super().__init__(master, corner_radius=6, fg_color="transparent",
                         border_width=1, border_color=("gray80", "gray25"))
        self.state = state
        self.on_click = on_click
        self.on_batch_toggle = on_batch_toggle
        self._selected = False
        self._batch_checked = False

        glyph, color = _session_status_glyph(state)

        self.grid_columnconfigure(2, weight=1)

        # Case à cocher pour mode batch (masquée par défaut)
        self._batch_var = ctk.BooleanVar(value=False)
        self.batch_chk = ctk.CTkCheckBox(
            self, text="", variable=self._batch_var,
            width=24, command=self._on_batch_check,
        )
        # pas de grid() : visible seulement en mode batch via show_batch_checkbox

        self.status_lbl = ctk.CTkLabel(self, text=glyph, text_color=color,
                                        font=ctk.CTkFont(size=18, weight="bold"),
                                        width=20)
        self.status_lbl.grid(row=0, column=1, rowspan=2, padx=(8, 4), pady=6)

        self.name_lbl = ctk.CTkLabel(self, text=state.name,
                                      font=ctk.CTkFont(size=13, weight="bold"),
                                      anchor="w", justify="left")
        self.name_lbl.grid(row=0, column=2, sticky="ew", padx=(0, 8))

        flags_parts = _session_flag_parts(state)
        flags_s = " · ".join(flags_parts) if flags_parts else "brut"
        size_s = _fmt_size(state.total_bytes)
        meta = f"{state.n_wav} wav · {size_s} · {flags_s}"

        self.meta_lbl = ctk.CTkLabel(self, text=meta,
                                      font=ctk.CTkFont(size=11),
                                      text_color=("gray40", "gray70"),
                                      anchor="w", justify="left")
        self.meta_lbl.grid(row=1, column=2, sticky="ew", padx=(0, 8), pady=(0, 4))

        # Bind clic sur toute la carte (sauf checkbox)
        for w in (self, self.status_lbl, self.name_lbl, self.meta_lbl):
            w.bind("<Button-1>", self._on_click)

    def _on_click(self, _event):
        self.on_click(self.state)

    def _on_batch_check(self):
        self._batch_checked = bool(self._batch_var.get())
        if self.on_batch_toggle:
            try:
                self.on_batch_toggle(self.state, self._batch_checked)
            except Exception:
                pass

    def show_batch_checkbox(self, visible: bool):
        """Affiche/masque la case à cocher de sélection batch."""
        if visible:
            self.batch_chk.grid(row=0, column=0, rowspan=2,
                                  padx=(4, 0), pady=6)
        else:
            try:
                self.batch_chk.grid_forget()
            except Exception:
                pass
            # Décoche au passage pour ne pas garder une sélection cachée
            self._batch_var.set(False)
            self._batch_checked = False

    def is_batch_checked(self) -> bool:
        return self._batch_checked

    def set_selected(self, selected: bool):
        self._selected = selected
        if selected:
            self.configure(fg_color=("#d5e7f7", "#1f3a52"))
        else:
            self.configure(fg_color="transparent")


class _HActionStrip(ctk.CTkFrame):
    """Une seule ligne de boutons, glissable vers la droite si trop large."""

    def __init__(self, master, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.grid_columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(self, highlightthickness=0, height=38, bd=0)
        self._canvas.configure(xscrollincrement=24)
        # tk.Frame (pas CTk) : s'étire à la largeur réelle des boutons.
        self.inner = tk.Frame(self._canvas, highlightthickness=0, bd=0)
        self._win = self._canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self._bar = ctk.CTkScrollbar(
            self, orientation="horizontal", command=self._canvas.xview,
        )
        self._canvas.configure(xscrollcommand=self._on_scroll)
        self._canvas.grid(row=0, column=0, sticky="ew")
        self._bar.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.inner.bind("<Configure>", self._on_inner)
        self._canvas.bind("<Configure>", self._on_canvas)
        self._canvas.bind("<MouseWheel>", self._on_wheel)
        self.inner.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.after(20, self._sync_bg)

    def _on_scroll(self, first, last):
        self._bar.set(first, last)
        try:
            if float(first) <= 0.002 and float(last) >= 0.998:
                self._bar.grid_remove()
            else:
                self._bar.grid()
        except (TypeError, ValueError):
            pass

    def _on_inner(self, _event=None):
        self._canvas.configure(scrollregion=self._canvas.bbox("all") or (0, 0, 0, 0))
        h = max(self._canvas.winfo_height(), 34)
        self._canvas.itemconfigure(self._win, height=h)

    def _on_canvas(self, event):
        self._canvas.itemconfigure(self._win, height=event.height)
        self._sync_bg()
        self._on_inner()

    def _on_wheel(self, event):
        delta = int(-event.delta / 120) if event.delta else 0
        if delta:
            self._canvas.xview_scroll(delta, "units")
        return "break"

    def bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._on_wheel)

    def _sync_bg(self):
        try:
            w = self.master
            bg = None
            while w is not None:
                fg = None
                try:
                    fg = w.cget("fg_color")
                except Exception:
                    pass
                if fg and fg != "transparent" and hasattr(w, "_apply_appearance_mode"):
                    bg = w._apply_appearance_mode(fg)
                    break
                w = getattr(w, "master", None)
            if bg:
                self._canvas.configure(bg=bg)
                self.inner.configure(bg=bg)
        except Exception:
            pass

    def _on_destroy(self, _event=None):
        try:
            self._canvas.unbind("<MouseWheel>")
            self.inner.unbind("<MouseWheel>")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# MainApp
# ---------------------------------------------------------------------------

class ChiroToolApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.settings = load_settings()
        # Mode compatible antivirus : reflété dans la variable d'env que
        # rename._av_safe_pace lit au moment du renommage. Additif (on ne retire
        # pas un éventuel CHIROTOOL_AV_SAFE posé par un lanceur externe).
        if getattr(self.settings, "av_safe_mode", False):
            os.environ["CHIROTOOL_AV_SAFE"] = "1"
        ctk.set_appearance_mode(self.settings.appearance)
        ctk.set_default_color_theme("blue")

        # --- Fluidité au changement d'écran (multi-moniteur de DPI différents) ---
        # CustomTkinter sonde le DPI toutes les 100 ms ; à chaque changement il
        # fait clignoter la fenêtre (alpha 0.15) et re-scale TOUS les widgets.
        # Pendant qu'on fait glisser la fenêtre d'un écran à l'autre, ça se
        # déclenche en rafale → saccades. On espace la détection et on allonge la
        # pause après un re-scale : l'app s'adapte une fois la fenêtre POSÉE,
        # au lieu de recalculer en continu pendant le déplacement.
        try:
            ctk.ScalingTracker.update_loop_interval = 800          # 100 → 800 ms
            ctk.ScalingTracker.loop_pause_after_new_scaling = 2500  # 1500 → 2500 ms
        except Exception:
            pass

        self.title(APP_TITLE)
        self.geometry(f"{MIN_WIDTH}x{MIN_HEIGHT}")
        self.minsize(900, 600)

        # Icône de fenêtre (barre de titre + taskbar). Cherche icon.ico à côté
        # du script (dev) ou dans le bundle PyInstaller (prod).
        try:
            import sys
            if getattr(sys, "frozen", False):
                icon_path = Path(sys._MEIPASS) / "icon.ico"  # type: ignore[attr-defined]
            else:
                icon_path = Path(__file__).parent / "icon.ico"
            if icon_path.is_file():
                self.iconbitmap(str(icon_path))
        except Exception:
            pass  # icône non critique, on ignore silencieusement

        self.sessions: list[SessionState] = []
        self.session_cards: list[SessionCard] = []
        self.selected_card: SessionCard | None = None
        # Fenêtres de phase encore vivantes (upload en arrière-plan, issue #7).
        self._run_dialogs: dict[str, object] = {}
        # Cache (path → mtime, size, dict) du bilan X/Y validés, lecture xlsx async
        self._obs_progress_cache: dict[str, tuple] = {}
        self._obs_progress_token = 0
        self._obs_progress_lbl = None

        # Fermeture propre (obligation utilisateur)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # Afficher le bureau (Win+D) masque les Toplevel transients : on les
        # ramène au <Map>/<FocusIn> de la fenêtre principale.
        install_show_desktop_restore(self)

        self._build_ui()
        self._bind_shortcuts()

        # Onboarding au premier lancement : si onboarding_done=False, on
        # affiche le wizard une fois la fenêtre principale dessinée. L'auto-scan
        # du workspace attend la fin du wizard pour démarrer (sinon il y aurait
        # 2 modales superposées sur un poste qui a un registre pré-existant).
        self.after(200, self._maybe_show_onboarding)

        # Vérification de mise à jour NON BLOQUANTE : planifiée après l'affichage
        # de la fenêtre, exécutée dans un thread daemon avec timeout réseau court
        # → aucun impact sur le temps de lancement. Throttle 1×/jour + réglage on/off.
        self.after(3000, self._auto_update_check)
        self.after(4000, self._poll_history_while_busy)
        # Jeton vérifié à l'ouverture (une requête) : un jeton expiré se voit
        # tout de suite, pas au milieu d'un Upload.
        self.after(2500, self._check_token_async)
        # Nuits en cours d'analyse : vérifiées de temps en temps.
        self._analysis_seen: dict[str, str] = {}
        self.after(ANALYSIS_POLL_FIRST_MS, self._poll_pending_analyses)

    def _auto_update_check(self):
        """Lance (si activé) une vérification de mise à jour en arrière-plan.

        Garde-fous : réglage ``auto_update_check``, throttle 1×/jour, thread
        daemon avec timeout réseau court. N'interrompt jamais l'UI ; en cas de
        nouvelle version, propose seulement une boîte de dialogue.
        """
        try:
            if not getattr(self.settings, "auto_update_check", True):
                return
            import datetime as _dt
            if getattr(self.settings, "last_update_check", None) == _dt.date.today().isoformat():
                return
        except Exception:
            return

        import threading

        def _worker():
            try:
                from version import (__version__, fetch_latest_release,
                                      is_newer)
                info = fetch_latest_release(timeout=6.0)
                # Mémorise la date du check réussi (throttle) — best effort.
                if info is not None:
                    try:
                        import datetime as _dt
                        from gui_config import save_settings
                        self.settings.last_update_check = _dt.date.today().isoformat()
                        save_settings(self.settings)
                    except Exception:
                        pass
                if not info or not is_newer(info["tag"], __version__):
                    return
                if getattr(self.settings, "update_skip_version", None) == info["tag"]:
                    return
                self.after(0, lambda: self._prompt_auto_update(info))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _prompt_auto_update(self, info: dict):
        """Propose la mise à jour (thread UI). Oui = page de téléchargement,
        Non = plus tard, Annuler = ignorer cette version (ne plus proposer)."""
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        from version import GITHUB_RELEASES_PAGE, __version__
        tag = info.get("tag") or "?"
        url = info.get("url") or GITHUB_RELEASES_PAGE
        pre = "  (pre-release)" if info.get("prerelease") else ""
        resp = messagebox.askyesnocancel(
            "Mise à jour disponible",
            f"✨ Une nouvelle version de ChiroTool est disponible : {tag}{pre}\n"
            f"(tu utilises la version {__version__}).\n\n"
            f"  • Oui : ouvrir la page de téléchargement\n"
            f"  • Non : plus tard\n"
            f"  • Annuler : ignorer cette version\n",
            parent=self,
        )
        if resp is True:
            import webbrowser
            try:
                webbrowser.open(url)
            except Exception:
                pass
        elif resp is None:   # « Annuler » → ignorer cette version
            try:
                from gui_config import save_settings
                self.settings.update_skip_version = tag
                save_settings(self.settings)
            except Exception:
                pass

    def _maybe_show_onboarding(self):
        """Affiche le wizard d'accueil au 1er lancement. No-op si déjà fait."""
        try:
            from gui_onboarding import OnboardingWizard, should_show_onboarding
        except Exception:
            should_show_onboarding = lambda s: False
            OnboardingWizard = None

        if OnboardingWizard is not None and should_show_onboarding(self.settings):
            OnboardingWizard(
                self, self.settings,
                on_done=self._on_onboarding_done,
            )
            # L'ouverture auto du workspace se fera après la fermeture du wizard
            return

        # Pas d'auto-scan du dernier dossier (issue #5) : un SSD EXFAT / un
        # volume endormi figeait l'UI (Path.is_dir + scan) et Parcourir
        # restait grisé. Le chemin est déjà dans la barre ; Scanner ou
        # Parcourir au choix.

    def _on_onboarding_done(self, settings):
        """Callback à la fermeture du wizard : on applique les settings.

        Si un workspace a été renseigné dans le wizard, on le scanne
        immédiatement pour que l'utilisateur voie tout de suite l'outil "vivre".
        """
        self.settings = settings
        try:
            self.workspace_var.set(settings.last_workspace or "(aucun)")
        except Exception:
            pass
        # Ne pas appeler Path.is_dir() ici (SSD EXFAT / volume endormi,
        # même piège que le scan auto au démarrage). Le scan tourne déjà
        # dans un thread ; un chemin mort échoue là-bas sans figer l'UI.
        if settings.last_workspace:
            ws = settings.last_workspace
            self.after(100, lambda p=ws: self._scan_workspace(p))

    # -- UI -----------------------------------------------------------------

    def _build_ui(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Barre du haut
        self._build_toolbar().grid(row=0, column=0, columnspan=2, sticky="ew",
                                    padx=10, pady=(10, 4))

        # Sidebar (liste sessions)
        self._build_sidebar().grid(row=1, column=0, sticky="nsew",
                                    padx=(10, 4), pady=(4, 4))

        # Zone détail
        self._build_detail_panel().grid(row=1, column=1, sticky="nsew",
                                         padx=(4, 10), pady=(4, 4))

        # Barre du bas (status)
        self._build_statusbar().grid(row=2, column=0, columnspan=2, sticky="ew",
                                      padx=10, pady=(4, 8))

    def _build_toolbar(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid_columnconfigure(2, weight=1)

        title = ctk.CTkLabel(bar, text=f"🦇  {APP_TITLE}",
                              font=ctk.CTkFont(size=18, weight="bold"))
        title.grid(row=0, column=0, padx=(4, 20), sticky="w")

        _remember = getattr(self.settings, "remember_last_workspace", True)
        _last = self.settings.last_workspace if _remember else None
        self.workspace_var = ctk.StringVar(value=_last or "(aucun)")
        ws_label = ctk.CTkLabel(bar, text="Dossier :",
                                 font=ctk.CTkFont(size=12))
        ws_label.grid(row=0, column=1, padx=(0, 6), sticky="w")

        self.workspace_entry = ctk.CTkEntry(bar, textvariable=self.workspace_var,
                                              width=500, height=32)
        self.workspace_entry.grid(row=0, column=2, padx=(0, 6), sticky="ew")

        self.browse_btn = ctk.CTkButton(bar, text="Parcourir…", width=100, height=32,
                                    command=self._on_browse)
        self.browse_btn.grid(row=0, column=3, padx=(0, 6))

        self.scan_btn = ctk.CTkButton(bar, text="🔄 Scanner", width=100, height=32,
                                  command=self._on_scan)
        self.scan_btn.grid(row=0, column=4, padx=(0, 6))

        settings_btn = ctk.CTkButton(bar, text="⚙", width=40, height=32,
                                       command=self._on_settings)
        settings_btn.grid(row=0, column=5, padx=0)

        about_btn = ctk.CTkButton(
            bar, text="ℹ", width=40, height=32,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            hover_color=("gray75", "gray35"),
            command=self._on_about,
        )
        about_btn.grid(row=0, column=6, padx=(6, 0))

        # Bandeaux (jeton expiré, analyse terminée…) sous la barre du haut.
        # Cachés tant qu'il n'y a rien à dire.
        self._notice_box = ctk.CTkFrame(bar, fg_color="transparent")
        self._notice_box.grid(row=1, column=0, columnspan=7, sticky="ew",
                              pady=(6, 0))
        self._notice_box.grid_columnconfigure(0, weight=1)
        self._notice_box.grid_remove()
        self._notices: dict[str, object] = {}

        return bar

    # -- Bandeaux ------------------------------------------------------------

    _NOTICE_COLORS = {
        "warn": (("#fff4e5", "#3d2c12"), ("#9a6700", "#f2cc60")),
        "ok": (("#e7f6ec", "#12321c"), ("#1a7f37", "#56d364")),
    }

    def _set_notice(self, key: str, text: str, *, kind: str = "warn",
                    action_text: str | None = None, action=None) -> None:
        """Affiche (ou remplace) un bandeau sous la barre du haut."""
        self._clear_notice(key)
        bg, fg = self._NOTICE_COLORS.get(kind, self._NOTICE_COLORS["warn"])
        row = ctk.CTkFrame(self._notice_box, fg_color=bg, corner_radius=6)
        row.pack(fill="x", pady=(0, 4))
        row.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(row, text=text, text_color=fg, anchor="w",
                     justify="left", wraplength=900,
                     font=ctk.CTkFont(size=12)).grid(
            row=0, column=0, sticky="ew", padx=(10, 6), pady=6)
        col = 1
        if action_text and action is not None:
            ctk.CTkButton(row, text=action_text, height=26, width=10,
                          command=action).grid(row=0, column=col, padx=(0, 6))
            col += 1
        ctk.CTkButton(row, text="✕", width=28, height=26,
                      fg_color="transparent", text_color=fg,
                      hover_color=("gray85", "gray25"),
                      command=lambda k=key: self._clear_notice(k)).grid(
            row=0, column=col, padx=(0, 6))
        self._notices[key] = row
        self._notice_box.grid()

    def _clear_notice(self, key: str) -> None:
        row = self._notices.pop(key, None)
        if row is not None:
            try:
                row.destroy()
            except Exception:
                pass
        if not self._notices:
            try:
                self._notice_box.grid_remove()
            except Exception:
                pass

    # -- Jeton vérifié à l'ouverture -----------------------------------------

    def _check_token_async(self) -> None:
        """Une requête légère (/moi). Jeton expiré : bandeau. Réseau absent
        ou pas de jeton : rien (on ne gêne pas qui n'utilise pas le portail).
        """
        token = load_token()
        if not token:
            self._clear_notice("token")
            return

        def _worker():
            state = "unknown"
            try:
                from vigiechiro_api import TokenExpiredError, VigieChiroClient
                try:
                    VigieChiroClient(token, source="background").me()
                    state = "ok"
                except TokenExpiredError:
                    state = "expired"
            except Exception:
                state = "unknown"
            try:
                self.after(0, lambda: self._on_token_checked(token, state))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_token_checked(self, token: str, state: str) -> None:
        if load_token() != token:
            return   # jeton changé entre-temps : une autre vérification suit
        if state == "expired":
            self._set_notice(
                "token",
                "⚠ Jeton Vigie-Chiro expiré (il est valable 14 jours) : "
                "l'envoi et le téléchargement échoueront tant qu'il n'est "
                "pas renouvelé.",
                kind="warn", action_text="Renouveler le jeton",
                action=self._open_token_preferences)
        elif state == "ok":
            self._clear_notice("token")

    def _open_token_preferences(self) -> None:
        dlg = PreferencesDialog(self, self.settings,
                                on_apply=self._on_settings_applied)
        try:
            dlg.tabs.set("API Vigie-Chiro")
        except Exception:
            pass
        self._recheck_token_when_closed(dlg)

    def _recheck_token_when_closed(self, dlg) -> None:
        def _on_destroy(event, d=dlg):
            if event.widget is d:
                self.after(300, self._check_token_async)
        try:
            dlg.bind("<Destroy>", _on_destroy, add="+")
        except Exception:
            pass

    # -- Analyses en cours ---------------------------------------------------

    def _poll_pending_analyses(self) -> None:
        """Toutes les 10 min : état des seules nuits en cours d'analyse.

        Une requête par nuit en attente (participation connue, tableur
        absent), 30 au plus, l'une après l'autre. Jamais tout l'historique.
        Une nuit déjà suivie par une fenêtre ouverte est sautée.
        """
        try:
            self._poll_pending_analyses_once()
        finally:
            try:
                self.after(ANALYSIS_POLL_EVERY_MS, self._poll_pending_analyses)
            except Exception:
                pass

    def _poll_pending_analyses_once(self) -> None:
        token = load_token()
        if not token or "token" in self._notices:
            return
        if getattr(self, "_analysis_poll_running", False):
            return   # le passage précédent n'est pas fini (portail lent)
        # Nuit nettoyée : analysée depuis longtemps, tableur souvent
        # supprimé exprès. Plus récentes d'abord (noms en AAAAMMJJ) : la
        # nuit envoyée hier passe avant les anciennes.
        pending = sorted(
            (s for s in self.sessions
             if getattr(s, "flag_pending_fetch", False)
             and not getattr(s, "flag_analyzed", False)
             and not getattr(s, "flag_cleaned", False)
             and not getattr(s, "has_stats_snapshot", False)
             and not self._treatment_running_on(s.path)),
            key=lambda s: s.name, reverse=True)[:ANALYSIS_POLL_MAX]
        if not pending:
            return
        items = [(s.name, s.path) for s in pending]
        self._analysis_poll_running = True

        def _worker():
            try:
                results = check_pending_analyses(items, token)
            except Exception:
                results = []
            try:
                self.after(0, lambda: self._on_pending_analyses(results))
            except Exception:
                self._analysis_poll_running = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_pending_analyses(self, results: list[dict]) -> None:
        self._analysis_poll_running = False
        if any(r.get("token_expired") for r in results):
            self._check_token_async()   # bandeau « jeton expiré »
            results = [r for r in results if not r.get("token_expired")]
        done_waiting: dict[str, str] = getattr(self, "_analysis_done_waiting", {})
        self._analysis_done_waiting = done_waiting
        done, failed = [], []
        for r in results:
            pid, etat = r.get("participation_id"), r.get("etat") or ""
            if not pid or self._analysis_seen.get(pid) == etat:
                continue
            self._analysis_seen[pid] = etat
            if etat in ("FINI", "TERMINE"):
                done.append(r["name"])
            elif etat in ("ERREUR", "ERROR"):
                failed.append(r)
        by_name = {r["name"]: r.get("path") for r in results}
        for name in done:
            done_waiting[name] = by_name.get(name) or ""
        # Une nuit dont le tableur est arrivé entre-temps (Upload relancé)
        # sort de l'annonce ; les autres restent, d'un passage à l'autre.
        for name, path in list(done_waiting.items()):
            if path and _has_observations_table(path):
                done_waiting.pop(name, None)
        done = sorted(done_waiting, reverse=True)
        if not done:
            self._clear_notice("analysis_done")
        # Même liste qu'au passage précédent : pas de nouveau bandeau (s'il a
        # été fermé avec ✕, il ne revient que pour une nouvelle nuit).
        if tuple(done) == getattr(self, "_analysis_done_shown", ()):
            done = []
        else:
            self._analysis_done_shown = tuple(done)
        if done:
            names = ", ".join(done[:3]) + (
                f" et {len(done) - 3} autre(s)" if len(done) > 3 else "")
            self._set_notice(
                "analysis_done",
                f"✓ Analyse Tadarida terminée : {names}. Relance « ☁ Upload » "
                "sur la nuit : il télécharge le tableur sans rien renvoyer.",
                kind="ok")
        if failed:
            r = failed[0]
            cause = f" Cause : {r['message']}" if r.get("message") else ""
            more = f" (+{len(failed) - 1} autre(s))" if len(failed) > 1 else ""
            self._set_notice(
                "analysis_error",
                f"⚠ Analyse Tadarida en erreur : {r['name']}{more}.{cause} "
                "« 🔧 Vérifier / Réparer » sur la nuit pour la relancer.",
                kind="warn")

    def _on_about(self):
        """Affiche la fenêtre À propos."""
        try:
            from gui_about import AboutDialog
            AboutDialog(self)
        except Exception as e:
            messagebox.showerror("À propos", f"Erreur ouverture : {e}")

    def _build_sidebar(self):
        sidebar = ctk.CTkFrame(self, corner_radius=8)
        sidebar.grid_rowconfigure(3, weight=1)
        sidebar.grid_columnconfigure(0, weight=1)

        header_row = ctk.CTkFrame(sidebar, fg_color="transparent")
        header_row.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 2))
        header_row.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(header_row, text="Sessions",
                               font=ctk.CTkFont(size=14, weight="bold"),
                               anchor="w")
        header.grid(row=0, column=0, sticky="w")

        # Toggle "mode batch" : affiche les cases à cocher sur les cards.
        # La sélection est dérivée des cards (pas de set séparé à synchroniser).
        self._batch_mode = False
        self.batch_btn = ctk.CTkButton(
            header_row, text="☐ Batch", width=70, height=24,
            font=ctk.CTkFont(size=10),
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            hover_color=("gray75", "gray35"),
            command=self._toggle_batch_mode,
        )
        self.batch_btn.grid(row=0, column=1, sticky="e")

        self.sessions_count_lbl = ctk.CTkLabel(
            sidebar, text="(aucun scan)",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray70"),
        )
        self.sessions_count_lbl.grid(row=1, column=0, padx=10, pady=(0, 4), sticky="w")

        # Barre d'actions batch (masquée tant que mode batch off)
        self.batch_actions = ctk.CTkFrame(sidebar, fg_color=("gray92", "gray20"),
                                              corner_radius=6)
        self.batch_actions.grid(row=2, column=0, sticky="ew",
                                  padx=6, pady=(0, 6))
        self.batch_actions.grid_columnconfigure(0, weight=1)
        self.batch_actions.grid_remove()

        self.batch_count_lbl = ctk.CTkLabel(
            self.batch_actions, text="0 sélectionnée(s)",
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w",
        )
        self.batch_count_lbl.grid(row=0, column=0, sticky="w",
                                     padx=10, pady=(8, 4))

        btns = ctk.CTkFrame(self.batch_actions, fg_color="transparent")
        btns.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        ctk.CTkButton(
            btns, text="▶ Préparer", width=82, height=26,
            font=ctk.CTkFont(size=11),
            command=lambda: self._run_batch("prep"),
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btns, text="▶ Upload", width=82, height=26,
            font=ctk.CTkFont(size=11),
            command=lambda: self._run_batch("upload"),
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btns, text="▶ Nettoyer", width=82, height=26,
            font=ctk.CTkFont(size=11),
            command=lambda: self._run_batch("cleanup"),
        ).pack(side="left")

        self.sidebar_scroll = ctk.CTkScrollableFrame(
            sidebar, corner_radius=0, fg_color="transparent",
            width=320,
        )
        self.sidebar_scroll.grid(row=3, column=0, sticky="nsew", padx=6, pady=6)

        return sidebar

    # -- Mode batch ---------------------------------------------------------

    def _toggle_batch_mode(self):
        """Active/désactive l'affichage des cases à cocher sur les cards."""
        self._batch_mode = not self._batch_mode
        if self._batch_mode:
            self.batch_btn.configure(text="☑ Batch ON",
                                       fg_color=("#1f6feb", "#1f6feb"),
                                       text_color="white")
            self.batch_actions.grid()
        else:
            self.batch_btn.configure(text="☐ Batch",
                                       fg_color=("gray85", "gray25"),
                                       text_color=("gray15", "gray90"))
            self.batch_actions.grid_remove()
        # Met à jour l'affichage des cards (décoche tout en sortie de mode)
        for c in self.session_cards:
            c.show_batch_checkbox(self._batch_mode)
        self._update_batch_count()

    def _on_batch_card_toggle(self, state, checked: bool):
        # Source unique de vérité = l'état des cases à cocher des cards.
        # (Avant : un set d'id() qui survivait aux re-scans et donnait un
        # compteur faux après réutilisation mémoire des SessionState par le GC.)
        self._update_batch_count()

    def _update_batch_count(self):
        n = len(self._selected_batch_states())
        self.batch_count_lbl.configure(
            text=f"{n} sélectionnée(s)" if n != 1 else "1 sélectionnée"
        )

    def _selected_batch_states(self) -> list[SessionState]:
        """Retourne la liste des SessionState cochées (ordre sidebar).

        Dérivée directement des cards : pas de cache à invalider, toujours
        cohérent avec ce que l'utilisateur voit coché.
        """
        out: list[SessionState] = []
        for c in self.session_cards:
            try:
                if c.is_batch_checked():
                    out.append(c.state)
            except Exception:
                pass
        return out

    def _run_batch(self, phase: str):
        """Lance un traitement batch sur les sessions cochées.

        ``phase`` : 'prep' / 'upload' / 'cleanup'

        Pour cette v1, on enchaîne en SÉRIE (une session puis la suivante).
        Le mode parallèle multi-sessions est laissé pour v2 — il pose des
        questions de rate-limit serveur et de UX (3 RunDialogs simultanés).
        En série, c'est simple, robuste, et le throughput reste correct grâce
        à l'upload parallèle déjà en place dans la phase upload elle-même.
        """
        if self._reveal_run_dialog(f"batch:{phase}"):
            return
        if self._other_batch_running():
            messagebox.showinfo(
                "Lot déjà en cours",
                "Un lot tourne déjà. Tu peux ouvrir les nuits qui n'en font "
                "pas partie. Attends la fin de ce lot avant d'en lancer un autre.",
            )
            return
        sessions = self._selected_batch_states()
        if not sessions:
            messagebox.showinfo(
                "Sélection vide",
                "Coche au moins une session avant de lancer un batch.")
            return
        busy = [s.name for s in sessions if self._treatment_running_on(s.path)]
        if busy:
            shown = "\n".join(busy[:8])
            if len(busy) > 8:
                shown += f"\n+ {len(busy) - 8} autre(s)"
            messagebox.showinfo(
                "Nuit déjà dans un traitement",
                "Ces nuits sont déjà en cours :\n"
                f"{shown}\n\n"
                "Attends la fin, ou décoche-les, avant de lancer le lot.",
            )
            return
        if phase == "cleanup":
            # Nettoyer : rien n'est supprimé sans aperçu chiffré. Simulation
            # de chaque nuit d'abord, confirmation ensuite.
            self._preview_batch_cleanup(sessions)
            return
        from tkinter import messagebox as mb
        if not mb.askyesno(
            "Confirmer le batch",
            f"Lancer « {_BATCH_PHASE_LABELS.get(phase, phase)} » sur "
            f"{len(sessions)} session(s) "
            f"en série (l'une après l'autre) ?\n\n"
            f"Les sessions qui ne sont pas prêtes pour cette phase (ou déjà "
            f"faites) seront automatiquement ignorées. Le détail apparaît "
            f"dans le journal.\n\n"
            f"La fenêtre de suivi reste ouverte, sans bloquer les autres nuits.",
        ):
            return
        self._run_batch_serial(phase, sessions)

    def _preview_batch_cleanup(self, sessions: list):
        """Nettoyer en lot, premier temps : simulation de chaque nuit.

        La simulation (``dry_run=True`` : rien n'est écrit ni supprimé)
        tourne dans le fil de la fenêtre de suivi, sans appel Tk. Sa fin
        revient sur le fil de l'interface (``on_done``), qui montre
        l'aperçu chiffré. Les nuits restent réservées pendant la simulation.
        """
        from gui_runner import RunDialog
        from cleanup import batch_plan_line, batch_plan_row
        import logging as _log
        settings_used = self.settings

        def worker(log, progress=None):
            plan = []
            total = len(sessions)
            log(f"=== Simulation du nettoyage : {total} nuit(s), "
                f"rien n'est supprimé ===")
            for i, s in enumerate(sessions, 1):
                if progress:
                    progress(i - 1, total, f"simulation {i}/{total}")
                try:
                    r = self._run_phase_for(s, "cleanup", log, None,
                                            dry_run=True)
                except Exception as e:
                    _log.exception("Simulation du nettoyage en échec : %s",
                                   s.path)
                    r = {"errors": [f"simulation en échec : {e}"]}
                row = batch_plan_row(s.name, r)
                row["session_obj"] = s
                plan.append(row)
                log(batch_plan_line(row))
            if progress:
                progress(total, total, "simulation terminée")
            return {"plan": plan}

        def _after(result):
            self._confirm_batch_cleanup((result or {}).get("plan") or [], dlg,
                                        settings_used=settings_used)

        dlg = RunDialog(self, title=f"Simulation du nettoyage · "
                                    f"{len(sessions)} nuit(s)",
                        worker=worker, modal=False, kind="batch",
                        on_done=_after)
        self._run_dialogs["batch:cleanup"] = dlg
        for s in sessions:
            self._run_dialogs[str(s.path)] = dlg

    def _confirm_batch_cleanup(self, plan: list, sim_dialog=None,
                               settings_used=None):
        """Nettoyer en lot, second temps : aperçu chiffré, puis confirmation.

        Fil de l'interface. Réponse Non par défaut. Seules les nuits prêtes
        partent en suppression réelle : une nuit refusée par une garde, ou
        déjà nettoyée, n'est pas lancée. ``settings_used`` : préférences de
        la simulation ; enregistrées entre-temps, l'aperçu n'est plus juste.
        """
        from cleanup import batch_plan_lines
        import logging as _log
        if settings_used is not None and self.settings is not settings_used:
            messagebox.showinfo(
                "Nettoyer en lot",
                "Les préférences ont changé pendant la simulation : l'aperçu "
                "ne correspond plus. Relance Nettoyer sur le lot.\n\n"
                "Rien n'a été supprimé.")
            return
        lines = batch_plan_lines(plan)
        _log.info("Nettoyer en lot, aperçu :\n%s", "\n".join(lines))
        ready = [row for row in plan if row.get("status") == "ready"]
        if not ready:
            messagebox.showinfo(
                "Nettoyer en lot",
                "\n".join(batch_plan_lines(plan, max_nights=15))
                + "\n\nAucune nuit à nettoyer. Rien n'a été supprimé.")
            return
        t = self.settings
        if not messagebox.askyesno(
            "Confirmer la suppression",
            "\n".join(batch_plan_lines(plan, max_nights=15)) + "\n\n"
            f"Seuils : chiro ≥ {t.threshold_chiros:.2f}  ortho ≥ "
            f"{t.threshold_orthos:.2f}  micromam ≥ {t.threshold_micromam:.2f}  "
            f"oiseaux ≥ {t.threshold_oiseaux:.2f}\n"
            f"Silencieux : {t.silent_policy}   ·   "
            f"Taxon inconnu : {t.unknown_action}\n\n"
            f"⚠ Suppression IRRÉVERSIBLE, sur les {len(ready)} nuit(s) "
            f"à nettoyer seulement.\n\nContinuer ?",
            default=messagebox.NO, icon=messagebox.WARNING,
        ):
            _log.info("Nettoyer en lot : annulé à l'aperçu, rien supprimé")
            return
        try:
            if sim_dialog is not None:
                sim_dialog.destroy()
        except Exception:
            pass
        self._run_batch_serial("cleanup", [row["session_obj"] for row in ready],
                               preamble=lines)

    def _run_batch_serial(self, phase: str, sessions: list, preamble=None):
        """Lance le batch en série : une session traitée, puis la suivante.

        ``preamble`` : lignes écrites en tête de la fenêtre de suivi (aperçu
        confirmé du Nettoyer).
        """
        from gui_runner import RunDialog
        title = f"Batch {phase} · {len(sessions)} session(s)"
        # On met le compteur (i/N) dans le titre live, et on chaîne les phases
        # via un worker qui itère sur les sessions.

        # Logger applicatif pour persister l'avancement du batch en cas
        # d'interruption (PC éteint, crash, fermeture forcée). Ainsi à la
        # ré-ouverture on peut diagnostiquer où ça s'est arrêté.
        import logging as _log
        _log.info("=== Batch %s démarré sur %d session(s) ===",
                  phase, len(sessions))
        for s in sessions:
            _log.info("  prévue : %s", s.name)

        def worker(log, progress=None):
            results = []
            total = len(sessions)
            if preamble:
                for line in preamble:
                    log(line)
                log("")

            # === Phase 1 : exécution séquentielle de la phase principale ===
            label_phase_1 = "Upload" if phase == "upload" else phase.capitalize()
            log(f"=== Phase 1 : {label_phase_1} (séquentiel) ===")
            for i, s in enumerate(sessions, 1):
                log("")
                log(f"────────  Session {i}/{total} : {s.name}  ────────")
                _log.info("Batch %s : session %d/%d START : %s",
                          phase, i, total, s.name)
                if progress:
                    progress(i - 1, total, f"session {i}/{total}")
                try:
                    r = self._run_phase_for(s, phase, log, progress)
                    results.append({"session": s.name, "session_obj": s,
                                     "result": r})
                    if isinstance(r, dict) and (r.get("error") or r.get("errors")):
                        msg = r.get("error") or r.get("errors")
                        if isinstance(msg, (list, tuple)):
                            msg = "; ".join(str(v) for v in msg)
                        log(f"  erreur : {s.name} ({msg})")
                        _log.warning("Batch %s : session %d/%d %s erreur(s) : %s",
                                      phase, i, total, s.name, msg)
                    elif isinstance(r, dict) and r.get("skipped") and r.get("already_uploaded"):
                        log(f"  déjà envoyée : {s.name}")
                        _log.info("Batch %s : session %d/%d déjà envoyée : %s",
                                  phase, i, total, s.name)
                    elif isinstance(r, dict) and r.get("skipped") and not r.get("already_done"):
                        log(f"  ignorée : {s.name} ({r.get('skipped')})")
                        _log.warning("Batch %s : session %d/%d %s ignorée : %s",
                                      phase, i, total, s.name, r.get("skipped"))
                    elif isinstance(r, dict) and r.get("already_done"):
                        _log.info("Batch %s : session %d/%d déjà préparée : %s",
                                  phase, i, total, s.name)
                    else:
                        _log.info("Batch %s : session %d/%d OK : %s",
                                  phase, i, total, s.name)
                    if isinstance(r, dict) and r.get("stop_batch"):
                        log("Jeton expiré. Les nuits suivantes de ce lot "
                            "ne sont pas lancées.")
                        break
                except Exception as e:
                    log(f"⚠ Erreur sur {s.name} : {e}")
                    _log.exception("Batch %s : session %d/%d EXCEPTION : %s",
                                    phase, i, total, s.name)
                    results.append({"session": s.name, "session_obj": s,
                                     "error": str(e)})
                    if _token_dead(e):
                        log("Jeton expiré. Les nuits suivantes de ce lot "
                            "ne sont pas lancées.")
                        break

            # === Phase 2 : wait + fetch en PARALLÈLE (uniquement pour upload) ===
            if phase == "upload":
                # Lot relancé : une nuit déjà envoyée sans son tableur est
                # aussi attendue puis téléchargée.
                from pipeline import batch_needs_wait_fetch
                pending = [r for r in results if batch_needs_wait_fetch(r)]
                if pending:
                    log("")
                    log(f"=== Phase 2 : Wait Tadarida + Fetch xlsx ({len(pending)} sessions, en parallèle) ===")
                    log("Les analyses tournent en parallèle côté serveur Vigie-Chiro.")
                    log("Chaque nuit terminée → fetch immédiat. Tu peux fermer l'app : "
                        "relance ▶ Upload sur ces nuits pour reprendre l'attente "
                        "et le téléchargement.")
                    log("")
                    self._run_waits_in_parallel(pending, log, progress, _log)

            if progress:
                progress(total, total, "terminé")
            from pipeline import batch_bilan_lines, classify_batch_row
            kinds = [classify_batch_row(r) for r in results]
            n_ok = sum(1 for k in kinds if k == "ok")
            n_sent = sum(1 for k in kinds if k == "sent")
            n_skip = sum(1 for k in kinds if k == "skipped")
            n_err = sum(1 for k in kinds if k == "error")
            log("")
            for line in batch_bilan_lines(results, total=total):
                log(line)
            _log.info("=== Batch %s terminé : %d OK / %d déjà envoyée(s) / "
                      "%d ignorée(s) / %d erreur(s) ===",
                      phase, n_ok, n_sent, n_skip, n_err)
            # Strip session_obj qui n'est pas sérialisable proprement
            for r in results:
                r.pop("session_obj", None)
            out = {"batch": True, "results": results,
                   "n_ok": n_ok, "n_sent": n_sent, "n_skipped": n_skip,
                   "n_err": n_err}
            if n_err:
                out["error"] = f"{n_err} nuit(s) en erreur"
            elif n_skip:
                out["warnings"] = [f"{n_skip} nuit(s) ignorée(s), nommées dans le bilan"]
            return out

        dlg = RunDialog(self, title=title, worker=worker, modal=False,
                        kind="batch", on_done=self._after_phase_done,
                        on_error=self._after_phase_failed)
        self._run_dialogs[f"batch:{phase}"] = dlg
        for s in sessions:
            self._run_dialogs[str(s.path)] = dlg

    def _run_waits_in_parallel(self, pending, log, progress, _log):
        """Pour chaque session dont l'upload est OK, lance wait + fetch en
        parallèle (un thread par session, max 5 simultanés pour ne pas
        marteler l'API). Logs interlacés mais préfixés du nom de session.
        """
        import threading
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from credentials import load_token
        from gui_runner import _capture_stdout
        from pipeline import run_phase_fetch, run_phase_wait, upload_followup

        token = load_token()
        if not token:
            log("⚠ token API absent, attente et téléchargement impossibles")
            for entry in pending:
                entry["error"] = "token API absent : tableur non récupéré"
            return

        # Lock pour interleaver les logs proprement
        log_lock = threading.Lock()

        def _wf(entry):
            s = entry["session_obj"]
            session_path = s.path
            tag = f"[{s.name[:30]}]"

            def _slog(msg):
                with log_lock:
                    log(f"{tag} {msg}")

            try:
                mode = upload_followup(entry.get("result"))
                if mode == "done":
                    _slog("nuit déjà analysée, tableur déjà dans le dossier")
                    return entry
                if mode == "fetch":
                    _slog("nuit déjà analysée, téléchargement du tableur")
                    r_fetch = _capture_stdout(
                        lambda: run_phase_fetch(session_path, token=token,
                                                force=False), _slog)
                    if r_fetch.get("error"):
                        _slog(f"⚠ téléchargement en erreur : {r_fetch['error']}")
                        entry["error"] = f"téléchargement : {r_fetch['error']}"
                    else:
                        _slog(
                            "✓ fetch OK "
                            f"({r_fetch.get('n_contacts', '?')} contacts)"
                        )
                    entry["fetch"] = r_fetch
                    return entry

                _slog("⏳ attente Tadarida (point toutes les 60 s)…")
                r_wait = _capture_stdout(
                    lambda: run_phase_wait(session_path, token=token,
                                           poll_interval=60), _slog)
                if r_wait.get("error"):
                    _slog(f"⚠ attente en erreur : {r_wait['error']}")
                    entry["wait"] = r_wait
                    entry["error"] = f"attente Tadarida : {r_wait['error']}"
                    return entry
                etat = r_wait.get("final_state", "?")
                _slog(f"✓ wait terminé ({etat})")
                entry["wait"] = r_wait

                _slog("⬇ téléchargement du tableur d'observations…")
                r_fetch = _capture_stdout(
                    lambda: run_phase_fetch(session_path, token=token,
                                            force=False), _slog)
                if r_fetch.get("error"):
                    _slog(f"⚠ téléchargement en erreur : {r_fetch['error']}")
                    entry["error"] = f"téléchargement : {r_fetch['error']}"
                else:
                    _slog(f"✓ fetch OK ({r_fetch.get('n_contacts', '?')} contacts)")
                entry["fetch"] = r_fetch
            except Exception as e:
                _slog(f"⚠ exception : {e}")
                _log.exception("lot, attente / téléchargement : %s", session_path)
                entry["error"] = str(e)
            return entry

        max_workers = min(5, len(pending))
        n_done = [0]
        total = len(pending)

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_wf, entry): entry for entry in pending}
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception as e:
                    log(f"⚠ attente / téléchargement : exception {e}")
                    _log.exception("lot, phase 2")
                n_done[0] += 1
                if progress:
                    progress(n_done[0], total,
                              f"nuits finalisées {n_done[0]}/{total}")

        log("")
        log(f"✓ Phase 2 terminée : {n_done[0]}/{total} sessions finalisées")

    @staticmethod
    def _meta_is_complete(meta) -> bool:
        """Vrai si la meta a tous les champs requis pour le renommage.

        try_auto_meta renvoie une meta partielle (date, série, contrat) quand
        le carré ou le point ne sont pas déductibles. Le lot ne lance pas
        le renommage dans ce cas.
        """
        from pipeline import meta_is_complete_for_batch
        return meta_is_complete_for_batch(meta)

    def _resolve_meta_for_batch(self, s):
        """Meta de cette session. Le point actif n'est pas lu."""
        from pipeline import resolve_meta_for_batch
        return resolve_meta_for_batch(s.path)

    def _run_phase_for(self, s, phase: str, log, progress, dry_run: bool = False):
        """Exécute une phase pour une session donnée dans un contexte batch.

        Pour phase="upload" : fait SEULEMENT l'upload + trigger_compute (pas
        de wait/fetch — ils sont orchestrés en parallèle après dans
        _run_batch_upload_pipelined).

        ``dry_run`` : simulation du Nettoyer (aperçu du lot), rien supprimé.
        """
        from gui_runner import _capture_stdout
        if phase == "prep":
            from pipeline import run_phase_prep
            meta = self._resolve_meta_for_batch(s)
            if meta is None:
                log(f"  ⚠ {s.name} : métadonnées incomplètes (carré, point ou passage). "
                    f"Prépare cette nuit en simple-clic pour les saisir, puis "
                    f"relance le lot. Session ignorée.")
                return {"skipped": "métadonnées incomplètes (saisie wizard requise)"}
            log(f"  méta : site {meta.n_site_tadarida} / {meta.n_point_fixe} "
                f"/ Pass{meta.n_passage} / enr#{meta.n_enregistreur}")
            from chiro_core import long_path_problem
            too_long = long_path_problem(s.path, meta)
            if too_long:
                # Avant tout renommage : la nuit reste telle quelle.
                log(f"  ⚠ {s.name} : {too_long} Session ignorée.")
                return {"skipped": "chemin trop long pour Windows"}
            try:
                from chiro_core import find_titley_log
                # Même règle que l'upload unitaire (issue #9) : un log Titley
                # suffit pour les horaires. Lister Data_k × N nuits en batch
                # saturait le disque (retour : 10-12 OK, les dernières sautent).
                if find_titley_log(s.path) is None:
                    from rename import inspect_summary_vs_wav
                    info = inspect_summary_vs_wav(s.path)
                    if info.get("warning"):
                        log(f"  ⚠ {s.name} : {info['warning'].splitlines()[0]}")
                    if info.get("prefer_wav") and info.get("wav_min"):
                        meta.date_debut = info["wav_min"]
            except Exception:
                import logging
                logging.getLogger("chirotool.batch").exception(
                    "contrôle Summary/WAV en échec : %s", s.path)
            return _capture_stdout(
                lambda: run_phase_prep(s.path, meta, dry_run=False,
                                         force=False, progress=progress),
                log,
            )
        if phase == "upload":
            # Upload SEUL (sans wait/fetch). L'orchestration parallèle des
            # wait/fetch après tous les uploads est gérée par
            # _run_batch_upload_pipelined.
            from credentials import load_token
            from pipeline import run_phase_upload
            token = load_token()
            if not token:
                log(f"  ⚠ {s.name} : token API absent, skip")
                return {"skipped": "token absent"}
            meta = self._resolve_meta_for_batch(s)
            if meta is None:
                log(f"  ⚠ {s.name} : meta introuvable, skip")
                return {"skipped": "meta indisponible"}
            payload = None
            try:
                from chiro_core import (
                    format_condition_span,
                    recording_conditions_for_upload,
                )
                payload = recording_conditions_for_upload(
                    s.path, n_enregistreur=meta.n_enregistreur)
                line = format_condition_span(
                    payload.get("date_debut"), payload.get("date_fin"))
                if line:
                    log(f"  {line}")
            except Exception:
                import logging
                logging.getLogger("chirotool.batch").exception(
                    "conditions d'enregistrement illisibles : %s", s.path)
                payload = None
            return _capture_stdout(
                lambda: run_phase_upload(
                    s.path, meta, dry_run=False, token=token,
                    progress=progress, participation_payload=payload),
                log,
            )
        if phase == "cleanup":
            from pipeline import run_phase_cleanup
            t = self.settings
            thresholds = {
                "chiros": t.threshold_chiros,
                "orthos": t.threshold_orthos,
                "micromam": t.threshold_micromam,
                "oiseaux": t.threshold_oiseaux,
            }
            res = _capture_stdout(
                lambda: run_phase_cleanup(
                    s.path, thresholds, set(),
                    t.silent_policy, t.unknown_action,
                    dry_run=dry_run, force=False, progress=progress),
                log,
            )
            if not dry_run:
                from cleanup import cleanup_outcome_line
                line = cleanup_outcome_line(res)
                if line:
                    log(f"  {line}")
            return res
        return {"error": f"phase inconnue : {phase}"}

    def _build_detail_panel(self):
        """Panneau droit avec onglets : Vue session / Carte."""
        self.detail_frame = ctk.CTkFrame(self, corner_radius=8)
        self.detail_frame.grid_rowconfigure(0, weight=1)
        self.detail_frame.grid_columnconfigure(0, weight=1)

        self.detail_tabs = ctk.CTkTabview(self.detail_frame, corner_radius=6)
        self.detail_tabs.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.detail_tabs.add("Vue session")
        self.detail_tabs.add("Registre")
        self.detail_tabs.add("Historique")
        self.detail_tabs.add("Carte")
        self.detail_tabs.add("Dashboard")
        self.detail_tabs.add("Activité")

        # Onglet session
        session_tab = self.detail_tabs.tab("Vue session")
        session_tab.grid_columnconfigure(0, weight=1)
        session_tab.grid_rowconfigure(0, weight=1)
        self.session_container = ctk.CTkFrame(session_tab, fg_color="transparent")
        self.session_container.grid(row=0, column=0, sticky="nsew")
        self.session_container.grid_columnconfigure(0, weight=1)
        self.session_container.grid_rowconfigure(0, weight=1)

        # Onglet Registre
        reg_tab = self.detail_tabs.tab("Registre")
        reg_tab.grid_columnconfigure(0, weight=1)
        reg_tab.grid_rowconfigure(0, weight=1)
        self.registry_panel = RegistryPanel(reg_tab, corner_radius=0)
        self.registry_panel.grid(row=0, column=0, sticky="nsew")

        # Onglet Historique
        hist_tab = self.detail_tabs.tab("Historique")
        hist_tab.grid_columnconfigure(0, weight=1)
        hist_tab.grid_rowconfigure(0, weight=1)
        self.history_panel = HistoryPanel(hist_tab, corner_radius=0,
                                            fg_color="transparent")
        self.history_panel.grid(row=0, column=0, sticky="nsew")

        # Onglet carte (lazy-init à la 1ère ouverture)
        map_tab = self.detail_tabs.tab("Carte")
        map_tab.grid_columnconfigure(0, weight=1)
        map_tab.grid_rowconfigure(0, weight=1)
        self.map_panel = MapPanel(map_tab, corner_radius=0)
        self.map_panel.grid(row=0, column=0, sticky="nsew")
        # Permet au popup "fiche récap point" d'ouvrir la session dans le
        # Registre d'un clic (bascule sur l'onglet Registre + filtre dessus).
        try:
            self.map_panel.set_on_open_in_registry(self._open_session_in_registry)
        except Exception:
            pass

        # Onglet dashboard (stats transverses)
        from gui_dashboard import DashboardPanel
        dash_tab = self.detail_tabs.tab("Dashboard")
        dash_tab.grid_columnconfigure(0, weight=1)
        dash_tab.grid_rowconfigure(0, weight=1)
        self.dashboard_panel = DashboardPanel(dash_tab, corner_radius=0)
        self.dashboard_panel.grid(row=0, column=0, sticky="nsew")

        # Onglet activité (graphes par tranche horaire post-validation)
        from gui_activity import ActivityPanel
        act_tab = self.detail_tabs.tab("Activité")
        act_tab.grid_columnconfigure(0, weight=1)
        act_tab.grid_rowconfigure(0, weight=1)
        self.activity_panel = ActivityPanel(act_tab, corner_radius=0)
        self.activity_panel.grid(row=0, column=0, sticky="nsew")

        # Callback quand on bascule d'onglet (pour lazy-load de la carte)
        self.detail_tabs._segmented_button.configure(command=self._on_tab_change)

        self._show_empty_detail()

        return self.detail_frame

    def _open_session_in_registry(self, session: dict) -> None:
        """Bascule sur l'onglet Registre et filtre sur une session précise.

        Appelé par le popup de la carte quand on clique sur une ligne
        d'historique. ``session`` est le dict renvoyé par _get_point_history
        (registre local ou cache API).
        """
        try:
            self.detail_tabs.set("Registre")
            # Filtre sur le n° site + point si dispo
            numero = session.get("n_site_tadarida") or ""
            if numero and hasattr(self.registry_panel, "set_quick_filter"):
                self.registry_panel.set_quick_filter(n_site=numero)
            elif numero and hasattr(self.registry_panel, "search_var"):
                # Fallback : utilise la barre de recherche globale
                try:
                    self.registry_panel.search_var.set(str(numero))
                except Exception:
                    pass
        except Exception:
            pass

    def _on_tab_change(self, tab_name: str):
        # Bascule normale du TabView
        self.detail_tabs.set(tab_name)
        if tab_name == "Carte":
            self.map_panel.load_sites_async()
        elif tab_name == "Historique":
            if self.selected_card:
                self.history_panel.set_session(self.selected_card.state)
        elif tab_name == "Registre":
            # Lazy-init du workspace
            if self.registry_panel.workspace is None:
                path = self.workspace_var.get().strip()
                if path and Path(path).is_dir():
                    self.registry_panel.set_workspace(Path(path))
                    self.registry_panel.auto_import_suivi()

    def _show_empty_detail(self):
        for w in self.session_container.winfo_children():
            w.destroy()
        empty = ctk.CTkFrame(self.session_container, fg_color="transparent")
        empty.grid(row=0, column=0, sticky="nsew")
        empty.grid_columnconfigure(0, weight=1)
        empty.grid_rowconfigure(0, weight=1)
        empty.grid_rowconfigure(2, weight=1)

        msg = ctk.CTkLabel(empty,
                            text="← Sélectionne une session dans la liste",
                            font=ctk.CTkFont(size=14),
                            text_color=("gray50", "gray60"))
        msg.grid(row=1, column=0)

    def _build_statusbar(self):
        bar = ctk.CTkFrame(self, fg_color="transparent", height=24)
        bar.grid_columnconfigure(1, weight=1)

        info = storage_info()
        mode = "portable" if info["portable"] else "installé"
        self.status_left = ctk.CTkLabel(
            bar, text=f"mode {mode} · config : {info['config_dir']}",
            font=ctk.CTkFont(size=10),
            text_color=("gray50", "gray60"), anchor="w",
        )
        self.status_left.grid(row=0, column=0, padx=4, sticky="w")

        self.status_right = ctk.CTkLabel(
            bar, text=f"v{APP_VERSION}",
            font=ctk.CTkFont(size=10),
            text_color=("gray50", "gray60"), anchor="e",
        )
        self.status_right.grid(row=0, column=2, padx=4, sticky="e")

        return bar

    def _bind_shortcuts(self):
        self.bind("<F5>", lambda e: self._on_scan())
        self.bind("<Control-o>", lambda e: self._on_browse())
        self.bind("<Control-q>", lambda e: self._on_close())
        # Event personnalisé : ouvrir les préférences (p.ex. depuis la vue
        # validation quand le logiciel externe n'est pas configuré)
        self.bind("<<OpenPreferences>>", lambda e: self._on_settings())

    # -- Handlers -----------------------------------------------------------

    def _on_browse(self):
        # Ne pas appeler Path.is_dir() sur last_workspace : un SSD EXFAT
        # débranché / endormi bloque le thread UI plusieurs dizaines de s.
        cur = self.workspace_var.get().strip()
        if cur and cur != "(aucun)":
            initial = cur
        elif getattr(self.settings, "remember_last_workspace", True):
            initial = self.settings.last_workspace or str(Path.home())
        else:
            initial = str(Path.home())
        try:
            path = filedialog.askdirectory(
                title="Dossier racine à scanner",
                initialdir=initial or None,
            )
        except Exception:
            path = filedialog.askdirectory(title="Dossier racine à scanner")
        if path:
            self.workspace_var.set(path)
            self._scan_workspace(path)

    def _on_scan(self):
        # Garde anti double-clic : si un scan est déjà en cours, ignore.
        if getattr(self, "_scan_in_progress", False):
            return
        path = self.workspace_var.get().strip()
        if not path or path == "(aucun)":
            self._on_browse()
            return
        if not Path(path).is_dir():
            messagebox.showerror("Dossier introuvable",
                                 f"Le chemin n'est pas un dossier valide :\n{path}")
            return
        self._scan_workspace(path)

    def _on_settings(self):
        """Ouvre la fenêtre Préférences (modale)."""
        dlg = PreferencesDialog(self, self.settings,
                                on_apply=self._on_settings_applied)
        # Jeton peut-être changé : nouvelle vérification à la fermeture.
        self._recheck_token_when_closed(dlg)

    def _on_settings_applied(self, new_settings):
        # Le thème peut avoir changé, tout le reste est déjà persisté côté
        # gui_preferences. Rien d'autre à faire pour l'instant.
        self.settings = new_settings

    def _dialog_alive(self, dlg) -> bool:
        try:
            return bool(dlg.winfo_exists() and not getattr(dlg, "_done", False))
        except Exception:
            return False

    _NIGHT_KEY_PREFIXES = (
        "prep:",
        "repair:",
        "repair-diag:",
        "cleanup:",
        "cleanup-dry:",
    )

    def _is_batch_dialog(self, dlg) -> bool:
        for key, other in self._run_dialogs.items():
            if other is dlg and str(key).startswith("batch:"):
                return True
        return False

    def _treatment_running_on(self, path) -> bool:
        """Vrai si cette nuit est déjà dans un traitement en cours.

        Comparaison exacte du chemin : un dossier ``nuit`` ne bloque pas
        ``nuit2``.
        """
        needle = str(path)
        for key, dlg in list(self._run_dialogs.items()):
            key_s = str(key)
            if key_s != needle and not any(
                key_s == prefix + needle for prefix in self._NIGHT_KEY_PREFIXES
            ):
                continue
            if self._dialog_alive(dlg):
                return True
        return False

    def _other_batch_running(self) -> bool:
        for key, dlg in list(self._run_dialogs.items()):
            if str(key).startswith("batch:") and self._dialog_alive(dlg):
                return True
        return False

    def _running_dialog_for(self, path):
        """Fenêtre de traitement encore active pour cette nuit, ou None."""
        needle = str(path)
        for key, dlg in list(self._run_dialogs.items()):
            key_s = str(key)
            if key_s != needle and not any(
                key_s == prefix + needle for prefix in self._NIGHT_KEY_PREFIXES
            ):
                continue
            if self._dialog_alive(dlg):
                return dlg
        return None

    def _refuse_if_this_night_is_running(self, s) -> bool:
        """True si l'action est refusée. Les autres nuits restent libres.

        Une fenêtre de traitement mise en arrière-plan est ramenée devant :
        « recliquer rouvre la fenêtre », comme le dit le bouton Arrière-plan.
        """
        dlg = self._running_dialog_for(s.path)
        if dlg is None:
            return False
        if getattr(dlg, "_backgrounded", False) and hasattr(dlg, "reveal"):
            dlg.reveal()
            return True
        messagebox.showinfo(
            "Nuit déjà dans un traitement",
            "Cette nuit est déjà dans un traitement. "
            "Tu peux ouvrir les autres nuits pendant ce temps.",
        )
        return True

    def _busy_run_dialogs(self) -> list:
        """Fenêtres de traitement encore ouvertes (une fois chacune)."""
        seen: set[int] = set()
        alive = []
        for dlg in self._run_dialogs.values():
            if id(dlg) in seen:
                continue
            seen.add(id(dlg))
            try:
                if dlg.winfo_exists() and not getattr(dlg, "_done", False):
                    alive.append(dlg)
            except Exception:
                continue
        return alive

    def report_callback_exception(self, exc, val, tb):
        """Erreur dans un clic ou un rappel Tk : journalisée, pas perdue.

        Tk l'écrit sur la sortie d'erreur, qui n'existe pas dans l'exe.
        """
        import time as _time
        import traceback as _tb
        _log.error("erreur d'interface :\n%s",
                   "".join(_tb.format_exception(exc, val, tb)))
        # Une erreur qui se répète dans une boucle (after) n'ouvre pas
        # une fenêtre par passage : une au plus toutes les 30 s.
        now = _time.monotonic()
        if now - getattr(self, "_last_error_dialog", -1e9) < 30:
            return
        self._last_error_dialog = now
        try:
            from gui_runner import log_file_hint
            messagebox.showerror(
                "Erreur inattendue",
                f"{val}\n\nLe détail est dans le journal :\n{log_file_hint()}")
        except Exception:
            pass

    def _close_validation_views(self) -> bool:
        """Ferme chaque vue Valider ouverte, avec sa question « Enregistrer ? ».

        False si l'une reste ouverte : l'utilisateur a annulé, ou un envoi
        d'identifications est en cours. La fermeture de ChiroTool s'arrête.
        """
        for w in list(self.winfo_children()):
            if not isinstance(w, ValidationView):
                continue
            try:
                if not w.winfo_exists():
                    continue
                w._on_close()
                if w.winfo_exists():
                    return False
            except Exception:
                _log.exception("fermeture d'une vue Valider")
                return False
        return True

    def _on_close(self):
        # D'abord les vues Valider : des saisies non enregistrées ne
        # partent pas sans question.
        if not self._close_validation_views():
            return
        busy = self._busy_run_dialogs()
        if busy:
            names = []
            for dlg in busy:
                try:
                    names.append(dlg.title())
                except Exception:
                    pass
            shown = "\n".join(f"  • {n}" for n in names[:6])
            if len(names) > 6:
                shown += f"\n  + {len(names) - 6} autre(s)"
            if not messagebox.askyesno(
                "Fermer pendant un traitement ?",
                "Ces traitements sont encore en cours sur ce PC :\n"
                f"{shown}\n\n"
                "Fermer ChiroTool les arrête. Une analyse Tadarida déjà "
                "lancée continue sur les serveurs Vigie-Chiro.\n\n"
                "Au prochain lancement : Préparer reprend l'expansion, "
                "Upload reprend l'envoi. Une nuit que le portail dit déjà "
                "analysée n'est pas relistée.\n\n"
                "Fermer quand même ?",
            ):
                return
            _log.warning("fermeture pendant : %s", " | ".join(names))
            # Les fils d'envoi et d'expansion ne sont pas des démons :
            # sans arrêt franc, Python les attend et le processus tourne
            # sans fenêtre, verrou d'instance libéré. Les écritures sont
            # atomiques (fichier temporaire puis remplacement) et l'envoi
            # reprend où il en était.
            self._exit_now = True
        try:
            save_settings(self.settings)
        finally:
            self.destroy()

    def _poll_history_while_busy(self):
        """Rafraîchit l'historique tant qu'un traitement tourne (issue #11)."""
        try:
            on_history = self.detail_tabs.get() == "Historique"
        except Exception:
            on_history = False
        if on_history and self._busy_run_dialogs():
            try:
                self.history_panel.refresh()
            except Exception:
                pass
        try:
            self.after(4000, self._poll_history_while_busy)
        except Exception:
            pass

    # -- Scan ---------------------------------------------------------------

    def _scan_workspace(self, path: str):
        """Lance un scan du dossier dans un thread pour ne pas figer l'UI.

        Parcourir reste cliquable : un scan EXFAT long ne doit pas empêcher
        de choisir un autre dossier (issue #5). Un jeton invalide les
        résultats d'un scan dépassé.
        """
        self._scan_gen = getattr(self, "_scan_gen", 0) + 1
        gen = self._scan_gen
        self._scan_in_progress = True
        try:
            self.scan_btn.configure(state="disabled", text="⏳ Scan…")
        except Exception:
            pass
        self.sessions_count_lbl.configure(text="scan en cours…")
        # Nettoyer TOUT le contenu de la sidebar (cards + headers campagne)
        for w in self.sidebar_scroll.winfo_children():
            w.destroy()
        self.session_cards.clear()
        self.sessions.clear()
        self.selected_card = None
        self._show_empty_detail()

        def _worker():
            try:
                paths = walk_sessions(Path(path))
                # Parallélisation I/O-bound : analyze_session fait plusieurs
                # stat() + wave.open() par session. Sur 200 sessions c'est
                # dominant. ThreadPool réduit le temps de scan typiquement ×4-8
                # sur SSD. Chaque appel est indépendant, pas de lock à gérer.
                if len(paths) >= 4:
                    from concurrent.futures import ThreadPoolExecutor
                    max_workers = min(8, len(paths))
                    with ThreadPoolExecutor(max_workers=max_workers) as ex:
                        states = list(ex.map(analyze_session, paths))
                else:
                    states = [analyze_session(p) for p in paths]
            except Exception:
                err = traceback.format_exc()
                def _on_err():
                    if gen != getattr(self, "_scan_gen", 0):
                        return
                    self._scan_in_progress = False
                    try:
                        self.scan_btn.configure(state="normal", text="🔄 Scanner")
                    except Exception:
                        pass
                    messagebox.showerror("Erreur scan",
                                          f"Échec du scan :\n\n{err[:500]}")
                self.after(0, _on_err)
                return
            def _done():
                if gen != getattr(self, "_scan_gen", 0):
                    return
                self._on_scan_done(path, states)
            self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_scan_done(self, path: str, states: list[SessionState]):
        self.sessions = states
        remember_workspace(path, self.settings)
        save_settings(self.settings)

        # Auto-détection d'un parc matériel dans le workspace
        # (typique d'un dossier partagé d'équipe). Voir _autodetect_materiels.
        try:
            self._autodetect_materiels(Path(path))
        except Exception:
            pass

        # Alimenter le registre SQLite
        try:
            self.registry_panel.set_workspace(Path(path))
            self.registry_panel.feed_from_scan(states)
            # Partager la Registry avec la carte pour colorer les markers
            # selon l'état réel (done/in_progress/idle) des sites.
            try:
                self.map_panel.set_registry(self.registry_panel.registry)
            except Exception:
                pass
            # Idem pour le dashboard (stats transverses)
            try:
                self.dashboard_panel.set_registry(self.registry_panel.registry)
            except Exception:
                pass
            # Activité = scan workspace pour les xlsx d'observations
            try:
                self.activity_panel.set_workspace(Path(path))
            except Exception:
                pass
        except Exception:
            pass  # registre non critique si ça plante

        # Nettoyer toute la sidebar avant de re-remplir
        for w in self.sidebar_scroll.winfo_children():
            w.destroy()
        self.session_cards.clear()

        # Groupement par campagne
        by_campaign: dict[str, list[SessionState]] = {}
        for s in states:
            by_campaign.setdefault(s.campaign, []).append(s)

        # Affichage
        for campaign in sorted(by_campaign):
            header = ctk.CTkLabel(
                self.sidebar_scroll, text=campaign.upper(),
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=("gray40", "gray60"), anchor="w",
            )
            header.pack(fill="x", padx=4, pady=(8, 2))
            for s in by_campaign[campaign]:
                card = SessionCard(
                    self.sidebar_scroll, s, self._on_card_click,
                    on_batch_toggle=self._on_batch_card_toggle,
                )
                # Si on était en mode batch avant le rescan, on ré-affiche
                if getattr(self, "_batch_mode", False):
                    card.show_batch_checkbox(True)
                card.pack(fill="x", padx=2, pady=2)
                self.session_cards.append(card)

        self.sessions_count_lbl.configure(
            text=f"{len(states)} session(s) · {len(by_campaign)} campagne(s)"
        )
        self.status_left.configure(
            text=f"scanné : {path}  ·  {len(states)} session(s)"
        )

        # Dé-griser Scanner (Parcourir n'est plus grisé pendant le scan)
        self._scan_in_progress = False
        try:
            self.scan_btn.configure(state="normal", text="🔄 Scanner")
        except Exception:
            pass

    def _on_card_click(self, state: SessionState):
        # Déselectionner l'ancienne carte
        if self.selected_card:
            self.selected_card.set_selected(False)
        # Trouver la carte correspondante
        for c in self.session_cards:
            if c.state is state:
                c.set_selected(True)
                self.selected_card = c
                break
        self._show_session_detail(state)
        # Mettre à jour la timeline d'historique en arrière-plan
        try:
            self.history_panel.set_session(state)
        except Exception:
            pass
        # Carte : pas de focus auto (préserve la vue utilisateur). L'utilisateur
        # clique "📍 Voir sur la carte" depuis le panneau détail s'il veut.

    # -- Detail panel -------------------------------------------------------

    def _show_session_detail(self, s: SessionState):
        for w in self.session_container.winfo_children():
            w.destroy()

        self.session_container.grid_rowconfigure(2, weight=1)
        self.session_container.grid_columnconfigure(0, weight=1)

        # Titre (marges réduites pour éviter le gros espace gris)
        title = ctk.CTkLabel(
            self.session_container, text=s.name,
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        title.grid(row=0, column=0, sticky="ew", padx=12, pady=(4, 0))

        subtitle = ctk.CTkLabel(
            self.session_container,
            text=f"Campagne : {s.campaign}   ·   {s.n_wav} WAV   ·   "
                 f"{_fmt_size(s.total_bytes)}",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray70"),
            anchor="w",
        )
        subtitle.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))

        # Zone info scrollable
        info = ctk.CTkScrollableFrame(self.session_container, fg_color="transparent")
        info.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 2))
        info.grid_columnconfigure(0, weight=1)

        # Bloc étapes pipeline
        steps_frame = ctk.CTkFrame(info, fg_color=("gray92", "gray20"),
                                    corner_radius=8, border_width=1,
                                    border_color=("gray80", "gray25"))
        steps_frame.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        steps_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(steps_frame, text="Progression pipeline",
                      font=ctk.CTkFont(size=13, weight="bold"),
                      anchor="w").grid(row=0, column=0, sticky="ew",
                                        padx=12, pady=(10, 6))

        te10_cut = bool(getattr(s, "flag_te10_interrupted", False))
        steps = [
            ("Renommage Vigie-Chiro", s.flag_renamed),
            ("TE×10 interrompu : relancer ▶ Préparer, qui reprend l'expansion"
             if te10_cut else "TE×10", s.flag_te10_done),
            ("Upload + Tadarida", s.flag_analyzed),
            ("Nettoyage (cleanup)", s.flag_cleaned),
        ]
        for i, (label, done) in enumerate(steps):
            glyph = "✓" if done else "◯"
            color = "#2ea043" if done else "#8b949e"
            row = ctk.CTkFrame(steps_frame, fg_color="transparent")
            row.grid(row=i+1, column=0, sticky="ew", padx=12, pady=2)
            ctk.CTkLabel(row, text=glyph, text_color=color, width=20,
                          font=ctk.CTkFont(size=14, weight="bold")).pack(side="left")
            ctk.CTkLabel(row, text=label,
                          font=ctk.CTkFont(size=12),
                          anchor="w").pack(side="left", padx=(4, 0))
        # Espace bas
        ctk.CTkLabel(steps_frame, text="").grid(row=len(steps)+1, column=0, pady=2)

        # Bloc infos détaillées
        meta_frame = ctk.CTkFrame(info, fg_color=("gray92", "gray20"),
                                   corner_radius=8, border_width=1,
                                   border_color=("gray80", "gray25"))
        meta_frame.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        meta_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(meta_frame, text="Détection",
                      font=ctk.CTkFont(size=13, weight="bold"),
                      anchor="w").grid(row=0, column=0, columnspan=2,
                                        sticky="ew", padx=12, pady=(10, 6))

        rows = [
            ("Chemin", str(s.path)),
            ("Noms WAV", self._naming_summary(s)),
            ("Sample rates échantillonnés",
             ", ".join(f"{sr/1000:.1f} kHz" for sr in s.sr_samples) or "-"),
            ("Time-expanded ?",
             "oui (TE probable)" if s.looks_time_expanded else
             "non (brut)" if s.looks_time_expanded is False else "indéterminé"),
            ("Data_k/ miroir", "oui" if s.has_data_k_mirror else "non"),
            ("Summary.txt", "présent" if s.has_summary_txt else "absent"),
            ("Observations xlsx",
             ", ".join(p.name for p in s.observations_paths) or "absent"),
            ("Stats pré-cleanup", "présent" if s.has_stats_snapshot else "absent"),
        ]
        if s.summary:
            sm = s.summary
            dt_s = ""
            if sm.start_dt and sm.end_dt:
                dt_s = f"{sm.start_dt:%Y-%m-%d %H:%M} → {sm.end_dt:%H:%M}"
            extra = []
            if dt_s: extra.append(dt_s)
            if sm.temp_start is not None:
                extra.append(f"T {sm.temp_start:.0f}→{sm.temp_end:.0f}°C")
            if sm.lat:
                extra.append(f"GPS {sm.lat:.4f},{sm.lon:.4f}")
            rows.append(("Summary details", "  ·  ".join(extra) or "-"))

        for i, (k, v) in enumerate(rows):
            ctk.CTkLabel(meta_frame, text=k,
                          font=ctk.CTkFont(size=11, weight="bold"),
                          text_color=("gray30", "gray75"),
                          anchor="nw", width=160).grid(
                row=i+1, column=0, sticky="nw", padx=(12, 4), pady=2)
            ctk.CTkLabel(meta_frame, text=str(v),
                          font=ctk.CTkFont(size=11),
                          anchor="nw", justify="left",
                          wraplength=600).grid(
                row=i+1, column=1, sticky="ew", padx=(4, 12), pady=2)

        # Bilan validation : xlsx lu en arrière-plan (8000 lignes ne doivent
        # pas figer la Vue session). Cache mtime/size.
        self._obs_progress_lbl = None
        xlsx = None
        try:
            xlsx = find_observations_xlsx(s.path)
        except Exception:
            xlsx = None
        next_row = len(rows) + 1
        if xlsx is not None:
            ctk.CTkLabel(meta_frame, text="Validation",
                          font=ctk.CTkFont(size=11, weight="bold"),
                          text_color=("gray30", "gray75"),
                          anchor="nw", width=160).grid(
                row=next_row, column=0, sticky="nw", padx=(12, 4), pady=2)
            val_lbl = ctk.CTkLabel(
                meta_frame, text="…",
                font=ctk.CTkFont(size=11),
                anchor="nw", justify="left", wraplength=600)
            val_lbl.grid(row=next_row, column=1, sticky="ew",
                         padx=(4, 12), pady=2)
            self._obs_progress_lbl = val_lbl
            self._fill_obs_progress(xlsx)
            next_row += 1
        ctk.CTkLabel(meta_frame, text="").grid(
            row=next_row, column=0, columnspan=2, pady=4)

        # Une seule ligne + glissement horizontal si le panneau est trop étroit
        # (écran classique : tout était coupé après 📍 Carte).
        strip = _HActionStrip(self.session_container)
        strip.grid(row=3, column=0, sticky="ew", padx=8, pady=(2, 8))

        next_step = self._next_step_name(s)  # "prep" | "upload" | "cleanup" | "done"

        # Atteignabilité d'une étape : une étape n'a de sens que si la
        # précédente est faite. On grise les étapes prématurées (un clic
        # "Nettoyer" sur une session brute n'aurait rien à nettoyer et
        # afficherait une erreur déroutante pour un non-tech). Les étapes
        # déjà faites restent cliquables (re-run possible).
        can_upload = bool(s.flag_renamed and s.flag_te10_done)
        # TE×10 interrompu : le bouton reste cliquable pour dire pourquoi
        # l'envoi est refusé et quoi faire (_run_upload).
        if te10_cut and s.flag_renamed:
            can_upload = True
        can_cleanup = bool(s.flag_analyzed)

        def _btn(label, cmd, tip, *, is_primary=False, enabled=True, accent=None):
            kw = dict(text=label, height=34,
                      state=("normal" if enabled else "disabled"), command=cmd)
            if accent:
                # hover plus sombre pour les accents non-bleus (ex. orange repair)
                hover = "#c0392b" if str(accent).lower() in ("#e67e22", "e67e22") \
                    else "#1158c7"
                kw.update(fg_color=accent, hover_color=hover, text_color="white")
            elif is_primary and enabled:
                kw["font"] = ctk.CTkFont(size=13, weight="bold")
            else:
                kw.update(fg_color=("gray85", "gray25"),
                          text_color=("gray15", "gray90"),
                          hover_color=("gray75", "gray35"))
            b = ctk.CTkButton(strip.inner, **kw)
            b.pack(side="left", padx=(0, 5))
            strip.bind_wheel(b)
            WidgetTooltip(b, tip)
            return b

        _btn("▶ Préparer", lambda: self._run_prep(s),
             "Renommage des WAV au format Vigie-Chiro + expansion temporelle ×10",
             is_primary=(next_step == "prep"))
        _btn("☁ Upload", lambda: self._run_upload(s),
             "TE×10 interrompu : relancer ▶ Préparer avant l'envoi."
             if te10_cut else
             "Envoi vers Vigie-Chiro + lancement de l'analyse Tadarida",
             is_primary=(next_step == "upload"), enabled=can_upload)

        # Réparation d'état : surtout utile en ⏳ (participation connue sans
        # xlsx) ou dès qu'une participation_id existe. Toujours visible après
        # TE×10 (diagnostic possible) ; mis en avant en orange si pending.
        pending = bool(getattr(s, "flag_pending_fetch", False))
        has_part = self._session_has_participation_id(s)
        show_repair = pending or has_part or bool(s.flag_te10_done)
        if show_repair:
            repair_tip = (
                "Compare l'état local (Data_k, flags, xlsx) avec le serveur "
                "Vigie-Chiro pour cette nuit uniquement. Diagnostic d'abord, "
                "puis confirmation avant toute modification."
            )
            if not has_part and not s.has_observations_xlsx:
                repair_tip = (
                    "Cette nuit n'est pas encore envoyée : Vérifier / Réparer "
                    "sert après l'Upload (coupure, tableur manquant).")
            if pending:
                repair_tip = (
                    "⏳ Participation connue mais xlsx absent : diagnostique "
                    "et réaligne l'état avec le serveur (une nuit)."
                )
            _btn("🔧 Vérifier / Réparer", lambda: self._run_repair(s),
                 repair_tip,
                 accent=("#e67e22" if pending else None),
                 is_primary=pending)

        has_obs = find_observations_xlsx(s.path) is not None
        if has_obs:
            _btn("🔍 Valider", lambda: self._open_validation_view(s),
                 "Validation contact par contact dans ChiroTool (optionnelle). "
                 "Ouvrir le son lance le logiciel externe configuré "
                 "pour l'écoute.", accent="#1f6feb")
        # Nettoyer à droite de Valider (issue #4.5) : on identifie d'abord,
        # on purge ensuite. Le bouton reste grisé tant que Tadarida n'a pas
        # rendu le tableur.
        _btn("🧹 Nettoyer", lambda: self._run_cleanup(s),
             "Purge des contacts sous les seuils de confiance "
             "(aperçu du volume avant toute suppression)",
             is_primary=(next_step == "cleanup"), enabled=can_cleanup)
        if has_obs:
            _btn("📊 Synthèse", lambda: self._open_synthesis_view(s),
                 "Récapitulatif de campagne par espèce. Si un _Vu "
                 "existe, la case Interprétation _Vu permet de le relire.")
            _btn("🌊 CSV nuits",
                 lambda: self._open_chirosurf_nights_for_path(s.path, s.name),
                 "Optionnel : préparer un CSV par nuit pour le logiciel externe.")

        _btn("✎ Métadonnées", lambda: self._edit_meta(s),
             "Modifier les métadonnées de la session (site, point, passage, série…)")
        _btn("📍 Carte", lambda: self._view_on_map(s),
             "Voir le point d'écoute sur la carte")
        _btn("⋯ Détails", lambda: self._show_advanced(s),
             "Détails avancés : manifest, historique des actions, fichiers")

    def _obs_progress_from_cache(self, xlsx: Path) -> dict | None:
        try:
            st = xlsx.stat()
        except OSError:
            return None
        hit = self._obs_progress_cache.get(str(xlsx))
        if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
            return hit[2]
        return None

    def _fill_obs_progress(self, xlsx: Path) -> None:
        """Affiche X/Y validés (cache hit immédiat, sinon thread)."""
        self._obs_progress_token += 1
        token = self._obs_progress_token
        cached = self._obs_progress_from_cache(xlsx)
        if cached is not None:
            self._apply_obs_progress(token, cached)
            return
        threading.Thread(
            target=self._obs_progress_worker, args=(xlsx, token),
            daemon=True,
        ).start()

    def _obs_progress_worker(self, xlsx: Path, token: int) -> None:
        prog = None
        try:
            from chirosurf_nights import rows_from_xlsx
            from gui_validation import count_observer_progress
            headers, rows = rows_from_xlsx(xlsx)
            prog = count_observer_progress(headers, rows)
            try:
                from vigiechiro_api import load_observation_sidecar
                from sync_state import SYNC_SYNCED
                sync = (load_observation_sidecar(xlsx) or {}).get("sync") or {}
                n_synced = sum(
                    1 for rec in sync.values()
                    if isinstance(rec, dict) and rec.get("state") == SYNC_SYNCED
                )
                if n_synced:
                    prog["n_synced"] = n_synced
            except Exception:
                pass
            try:
                st = xlsx.stat()
                self._obs_progress_cache[str(xlsx)] = (
                    st.st_mtime, st.st_size, prog)
            except OSError:
                pass
        except Exception:
            prog = None
        self.after(0, lambda p=prog, t=token: self._apply_obs_progress(t, p))

    def _apply_obs_progress(self, token: int, prog: dict | None) -> None:
        if token != self._obs_progress_token:
            return
        lbl = getattr(self, "_obs_progress_lbl", None)
        if lbl is None:
            return
        try:
            if not prog:
                lbl.configure(text="illisible")
                return
            n_val = prog.get("n_validated", 0)
            n_tot = prog.get("n_total", 0)
            txt = f"{n_val} / {n_tot} contacts (taxon observateur)"
            n_sync = prog.get("n_synced")
            if n_sync:
                txt += f"  ·  ⬆ {n_sync} envoyé(s)"
            lbl.configure(text=txt)
        except Exception:
            pass

    def _naming_summary(self, s: SessionState) -> str:
        parts = []
        if s.n_wav_vigiechiro:
            parts.append(f"{s.n_wav_vigiechiro} Vigie-Chiro")
        if s.n_wav_raw:
            parts.append(f"{s.n_wav_raw} bruts")
        if s.n_wav_unknown:
            parts.append(f"{s.n_wav_unknown} inconnus")
        return "  ·  ".join(parts) if parts else "-"

    def _next_step_name(self, s: SessionState) -> str:
        """Retourne le nom de la prochaine étape logique : prep / upload / cleanup / done.

        Utilisé par la barre d'actions pour mettre en évidence l'étape "next"
        tout en gardant les 3 boutons visibles.
        """
        if not s.flag_renamed or not s.flag_te10_done:
            return "prep"
        if not s.flag_analyzed:
            return "upload"
        if not s.flag_cleaned:
            return "cleanup"
        return "done"

    # -- Résolution meta ----------------------------------------------------

    def _resolve_meta_interactive(self, s: SessionState):
        """Résout la meta via auto-résolution.

        Stratégie :
          1. Si un manifest existe avec meta complète → on la prend directement.
          2. Sinon try_auto_meta → si OK on demande confirmation.
          3. Sinon ouverture du wizard (avec pré-remplissage partiel).
        """
        # 1. Manifest déjà présent
        from manifest import Manifest
        m = Manifest.load(s.path)
        if m and m.meta and all(k in m.meta for k in
                                 ("n_site_tadarida", "n_point_fixe",
                                  "n_passage", "n_enregistreur",
                                  "n_serie", "date_debut")):
            try:
                from datetime import datetime as _dt
                dt = _dt.fromisoformat(m.meta["date_debut"])
                from naming import SessionMeta
                return SessionMeta(
                    date_debut=dt,
                    n_site_tadarida=m.meta["n_site_tadarida"],
                    n_point_fixe=m.meta["n_point_fixe"],
                    n_passage=int(m.meta["n_passage"]),
                    n_enregistreur=int(m.meta["n_enregistreur"]),
                    n_serie=m.meta["n_serie"],
                    nom_contrat=m.meta.get("nom_contrat"),
                )
            except (TypeError, ValueError):
                pass

        # 2. Auto-résolution — on ne court-circuite le wizard QUE si la meta est
        # complète. Sinon (carré/point non déductibles, fréquent sans Suivi) on
        # conserve la meta partielle pour pré-remplir le wizard à l'étape 3.
        from rename import try_auto_meta
        auto_meta, msgs = try_auto_meta(s.path)
        if self._meta_is_complete(auto_meta):
            return auto_meta

        # 3. Échec auto → proposer le wizard
        reasons = "\n  · ".join(msgs) if msgs else "(pas de détails)"
        if not messagebox.askyesno(
            "Métadonnées à compléter",
            f"Impossible de résoudre automatiquement les métadonnées.\n\n"
            f"Raisons :\n  · {reasons}\n\n"
            f"Ouvrir le formulaire de saisie manuelle ?"):
            return None

        # Pré-remplissage : on part de la meta partielle déjà résolue (série,
        # date, contrat) puis on complète au besoin depuis les noms de WAV.
        from naming import SessionMeta, extract_serial_from_name, extract_timestamp_from_name
        prefill = auto_meta if auto_meta is not None else SessionMeta()
        # Série dominante
        serials = {}
        dts = []
        try:
            from chiro_core import _find_raw_wav_subdir
            wav_dir = s.path if any(
                p.suffix.lower() == ".wav" and p.is_file()
                for p in s.path.iterdir()) else _find_raw_wav_subdir(s.path)
            if wav_dir:
                for p in wav_dir.iterdir():
                    if p.suffix.lower() != ".wav":
                        continue
                    ser = extract_serial_from_name(p.name)
                    if ser:
                        serials[ser] = serials.get(ser, 0) + 1
                    ti = extract_timestamp_from_name(p.name)
                    if ti:
                        dts.append(ti[0])
        except Exception:
            pass
        if serials:
            prefill.n_serie = max(serials, key=serials.get)
        if dts:
            prefill.date_debut = min(dts)

        return open_wizard(self, prefill=prefill, session_name=s.name,
                           session_path=s.path)

    # -- Actions réelles ----------------------------------------------------

    def _files_identity_ok(self, s: SessionState, meta, *, action: str,
                           data_k_first: bool, point: str | None = None) -> bool:
        """True si la méta suit les noms des WAV. Sinon propose d'aligner.

        Lit un seul nom de fichier. Les fichiers ne sont jamais renommés
        ici : on propose seulement de reprendre la méta des fichiers.
        """
        from pipeline import align_manifest_on_files, files_identity_conflict
        from naming import describe_identity_mismatch, format_identity_mismatches
        try:
            diffs, ident = files_identity_conflict(
                s.path, meta, data_k_first=data_k_first, point=point)
        except Exception:
            _log.exception("contrôle méta / fichiers impossible : %s", s.path)
            return True
        if not diffs:
            return True
        detail = "\n".join(
            f"  • {describe_identity_mismatch(label, mv, fv)}"
            for label, mv, fv in diffs)
        if not messagebox.askyesno(
            "Métadonnées différentes des fichiers",
            f"Session : {s.name}\n\n"
            f"Les WAV de cette nuit ne portent pas les mêmes informations "
            f"que les métadonnées :\n{detail}\n\n"
            f"« {action} » est arrêté pour ne pas mélanger les deux.\n\n"
            "Oui : reprendre carré, point et passage des fichiers dans les "
            "métadonnées. Aucun fichier n'est modifié.\n"
            "Non : ne rien changer. Corrige alors les métadonnées "
            "(✎ Métadonnées).",
        ):
            return False
        try:
            from manifest import Manifest
            m = Manifest.load_or_create(s.path)
            # D'abord l'alignement, sur le manifest tel qu'il est : c'est
            # lui qui dit si la participation était sur un autre carré.
            # Comparer après l'avoir écrasé par le Suivi faisait croire à
            # un changement de carré qui n'existait pas.
            changed = align_manifest_on_files(m, ident)
            # Puis la méta résolue complète ce qui manque encore (sinon une
            # nuit sans manifest reposait la même question en boucle). Elle
            # ne remplace rien de ce que le manifest connaît déjà.
            filler = {
                "nom_contrat": meta.nom_contrat,
                "date_debut": (meta.date_debut.isoformat()
                               if meta.date_debut else None),
                "n_enregistreur": meta.n_enregistreur,
                "n_serie": meta.n_serie,
            }
            m.set_meta(**{k: v for k, v in filler.items()
                          if m.meta.get(k) in (None, "")})
            m.save(s.path)
            _log.info("méta alignée sur les fichiers (%s) : %s",
                      ", ".join(changed), s.path)
        except Exception as e:
            messagebox.showerror(
                "Alignement impossible",
                f"Les métadonnées n'ont pas pu être enregistrées :\n{e}")
            return False
        extra = ""
        if "participation de l'ancien carré écartée" in changed:
            extra = ("\n\nLa participation créée sur l'ancien carré reste "
                     "sur le portail Vigie-Chiro : supprime-la là-bas. "
                     "L'Upload en créera une sur le bon carré.")
        messagebox.showinfo(
            "Métadonnées alignées",
            f"Session : {s.name}\n\n"
            f"Repris des fichiers : {format_identity_mismatches(diffs)}."
            f"{extra}\n\n"
            f"Vérifie la nuit, puis relance « {action} ».")
        self._after_phase_done({})
        return False

    @staticmethod
    def _prep_action_lines(s: SessionState, meta) -> list[str]:
        from naming import canonical_session_dirname
        from pipeline import prep_action_lines
        try:
            canonical = canonical_session_dirname(meta)
        except Exception:
            canonical = None
        return prep_action_lines(
            folder_name=s.name, canonical_name=canonical,
            n_raw=s.n_wav_raw, n_canonical=s.n_wav_vigiechiro,
            has_data_k=bool(s.has_data_k_mirror),
        )

    @staticmethod
    def _cached_participation_point(s: SessionState) -> str | None:
        """Point gardé par le formulaire de participation. Il part en priorité."""
        try:
            from manifest import Manifest
            m = Manifest.load(s.path)
            pp = (m.meta or {}).get("participation_payload") if m else None
            if isinstance(pp, dict) and pp.get("point"):
                return str(pp["point"])
        except Exception:
            pass
        return None

    def _run_prep(self, s: SessionState):
        if self._refuse_if_this_night_is_running(s):
            return
        meta = self._resolve_meta_interactive(s)
        if meta is None:
            return
        # Des WAV déjà nommés Z5 ne sont pas réécrits en Z4, et la méta
        # n'est pas enregistrée tant que les deux ne concordent pas.
        if not self._files_identity_ok(s, meta, action="Préparer",
                                       data_k_first=False):
            return
        try:
            from chiro_core import te10_interrupted
            from manifest import Manifest as _Mf
            done = _Mf.load(s.path)
            # Expansion coupée : Préparer la reprend, jamais « déjà faite ».
            already = bool(done and done.is_done("rename")
                           and done.is_done("te10")
                           and not te10_interrupted(done))
        except Exception:
            already = False
        if already:
            # Rien à refaire, et surtout rien à réécrire dans le manifest.
            messagebox.showinfo(
                "Nuit déjà préparée",
                f"Session : {s.name}\n\n"
                "Le renommage et l'expansion (Data_k) sont déjà faits. "
                "Rien à refaire.\n\nÉtape suivante : ☁ Upload.")
            return
        warn_block = ""
        date_s = (meta.date_debut.strftime("%Y-%m-%d")
                  if meta.date_debut else "?")
        try:
            from rename import inspect_summary_vs_wav
            info = inspect_summary_vs_wav(s.path)
            if info.get("prefer_wav") and info.get("wav_min"):
                wav_min = info["wav_min"]
                if (meta.date_debut is None
                        or meta.date_debut.date() != wav_min.date()):
                    meta.date_debut = wav_min
                    date_s = wav_min.strftime("%Y-%m-%d")
            if info.get("warning"):
                warn_block = "\n\n⚠ " + info["warning"] + "\n"
        except Exception:
            pass
        try:
            from chiro_core import long_path_problem
            too_long = long_path_problem(s.path, meta)
        except Exception:
            too_long = None
        if too_long:
            warn_block += ("\n" if warn_block else "\n\n") + (
                "⚠ " + too_long[0].upper() + too_long[1:] + "\n")
        # Confirmation : n'annonce que ce qui sera vraiment fait.
        actions = self._prep_action_lines(s, meta)
        if not messagebox.askyesno(
            "Confirmer la préparation",
            f"Session : {s.name}\n"
            f"Date : {date_s}\n"
            f"Meta : site {meta.n_site_tadarida} / {meta.n_point_fixe} / "
            f"Pass{meta.n_passage} / enr#{meta.n_enregistreur} ({meta.n_serie})"
            f"{warn_block}\n"
            f"Actions :\n"
            + "".join(f"  • {line}\n" for line in actions)
            + "\nContinuer ?"):
            return
        # Persiste lat/lon (PointSelection) avant rename (D8)
        try:
            from manifest import Manifest as _M
            mm = _M.load_or_create(s.path)
            mm.set_meta(
                nom_contrat=meta.nom_contrat,
                date_debut=meta.date_debut.isoformat() if meta.date_debut else None,
                n_site_tadarida=meta.n_site_tadarida,
                n_point_fixe=meta.n_point_fixe,
                n_passage=meta.n_passage,
                n_enregistreur=meta.n_enregistreur,
                n_serie=meta.n_serie,
            )
            self._merge_point_selection_into_manifest(mm, meta)
            self._persist_recording_conditions(mm, meta)
            mm.save(s.path)
        except Exception:
            pass
        worker = run_prep(s.path, meta, dry_run=False, force=False)
        dlg = RunDialog(self, title=f"Préparation · {s.name}",
                        worker=worker, on_done=self._after_phase_done,
                        on_error=self._after_phase_failed)
        self._run_dialogs[f"prep:{s.path}"] = dlg

    @staticmethod
    def _session_has_participation_id(s: SessionState) -> bool:
        """True si le manifest porte un vigiechiro_participation_id."""
        try:
            from manifest import Manifest
            m = Manifest.load(s.path)
            return bool(m and m.meta and m.meta.get("vigiechiro_participation_id"))
        except Exception:
            return False

    def _run_repair(self, s: SessionState):
        if self._refuse_if_this_night_is_running(s):
            return
        """Flux sûr : diagnostic dry-run → rapport → confirmations → apply.

        Une seule nuit. Aucune modification tant que l'utilisateur n'a pas
        confirmé explicitement les actions dangereuses (trigger, fetch).
        """
        # Nuit seulement préparée : rien à comparer avec le portail. Le
        # diagnostic finissait sur « ID participation manquant ».
        from repair import participation_id_for_session
        if not participation_id_for_session(s.path):
            messagebox.showinfo(
                "Nuit pas encore envoyée",
                f"Session : {s.name}\n\n"
                "Cette nuit a été préparée, mais elle n'a pas encore de "
                "participation sur Vigie-Chiro. Il n'y a rien à vérifier "
                "côté portail.\n\n"
                "Étape suivante : ☁ Upload. Vérifier / Réparer sert ensuite, "
                "par exemple après une coupure pendant l'envoi.")
            return
        token = load_token()
        if not token:
            if messagebox.askyesno(
                "Token Vigie-Chiro manquant",
                "Aucun token API enregistré.\n"
                "Ouvrir les préférences pour en ajouter un ?"):
                self._on_settings()
            return

        # Phase 1 — diagnostic seul (apply=False), toujours affiché d'abord.
        dry = run_repair_diagnose(s.path, token)

        def _after_diag(result, session_state=s):
            # La fenêtre de diagnostic reste ouverte (le résumé y renvoie) :
            # on lui retire seulement la main, pour que les confirmations
            # répondent aux clics.
            try:
                dry_dialog.grab_release()
            except Exception:
                pass
            self._confirm_and_apply_repair(session_state, token, result or {})

        dry_dialog = RunDialog(
            self,
            title=f"Diagnostic · {s.name}",
            worker=dry,
            on_done=_after_diag,
        )
        self._run_dialogs[f"repair-diag:{s.path}"] = dry_dialog

    def _confirm_and_apply_repair(
        self, s: SessionState, token: str, diag: dict,
    ):
        """Après dry-run : montre le rapport et demande confirmation par action."""
        if self._refuse_if_this_night_is_running(s):
            return
        if diag.get("error") and not diag.get("participation_id"):
            messagebox.showerror(
                "Diagnostic impossible",
                diag.get("error")
                or "\n".join(diag.get("errors") or ["Erreur inconnue"]),
            )
            return

        suggested = list(diag.get("suggested_actions") or [])
        formatted = diag.get("_formatted") or ""
        if not formatted:
            try:
                from repair import format_repair_report
                formatted = format_repair_report(diag)
            except Exception:
                formatted = str(diag)

        # Rien à appliquer automatiquement
        if suggested == ["noop"] or (
            not any(a != "noop" for a in suggested)
        ):
            errs = " ".join(str(e) for e in (diag.get("errors") or []))
            auth_issue = (
                not diag.get("listing_ok", True)
                and ("401" in errs or "expir" in errs.lower()
                     or "token" in errs.lower())
            )
            if auth_issue:
                messagebox.showwarning(
                    "Diagnostic : token / API",
                    f"Session : {s.name}\n\n"
                    f"{formatted}\n\n"
                    "Aucune correction automatique (listing serveur impossible).\n"
                    "Renouvelle le token (Préférences → API Vigie-Chiro) puis "
                    "relance « Vérifier / Réparer » pour une couverture fiable.",
                )
            else:
                messagebox.showinfo(
                    "Diagnostic terminé",
                    f"Session : {s.name}\n\n"
                    f"{formatted}\n\n"
                    "Aucune correction automatique nécessaire.",
                )
            return

        # Synthèse courte + invitation à lire le journal du diagnostic
        missing_n = len(diag.get("missing_on_server") or [])
        extra_n = len(diag.get("extra_on_server") or [])
        n_loc = diag.get("local_wav_count", 0)
        n_srv = diag.get("server_wav_count", 0)
        etat = diag.get("traitement_etat") or "(vide)"
        if diag.get("coverage_skipped"):
            cov = ("non comparée : la nuit est déjà analysée sur le portail, "
                   "le tableur suffit")
        elif diag.get("probe_deferred"):
            cov = (f"le portail ne liste pas les {n_loc} WAV de Data_k\n"
                   "  → vérification à l'application, avant toute analyse")
        elif (not diag.get("listing_ok", True)
                and diag.get("files_registered")):
            cov = (
                f"le portail n'arrive pas à lister les fichiers, mais "
                f"les {n_loc} WAV Data_k sont déjà enregistrés (code 409)\n"
                f"  → tu peux lancer Tadarida ; si 0 contact, renvoyer "
                f"Data_k sur une nouvelle participation"
            )
        elif not diag.get("listing_ok", True):
            cov = (
                f"listing serveur non fiable "
                f"(local {n_loc} · listé {n_srv})\n"
                f"  → pas de re-upload massif proposé ; voir le journal"
            )
        elif diag.get("coverage_ok"):
            cov = f"OK : {n_loc} locaux tous en ligne"
            if extra_n:
                cov += f"\n  ({extra_n} encore sur serveur hors Data_k, souvent nettoyage)"
        else:
            cov = (
                f"incomplète : {missing_n} fichier(s) encore dans Data_k "
                f"absents du serveur\n"
                f"  (local {n_loc} · serveur listé {n_srv})"
            )
        summary = (
            f"Session : {s.name}\n\n"
            f"Couverture WAV : {cov}\n"
            f"État Tadarida  : {etat}\n"
            f"xlsx local     : {'oui' if diag.get('has_xlsx') else 'non'}\n\n"
            f"Actions proposées :\n"
        )
        from repair import ACTION_NOOP, action_label
        for a in suggested:
            if a == ACTION_NOOP:
                continue
            summary += f"  • {action_label(a)}\n"
        summary += (
            "\nLe détail complet est dans la fenêtre de diagnostic.\n\n"
            "Continuer vers les confirmations (aucune modification tant que "
            "tu n'as pas validé) ?"
        )
        if not messagebox.askyesno(
            "Diagnostic : continuer ?",
            summary,
            default=messagebox.YES,
        ):
            return

        # Confirmations par action dangereuse / utile
        allow_trigger = False
        confirm_trigger = False
        allow_fetch = False
        allow_sync_meta = False
        allow_set_uploaded = False
        allowed_meta_changes: list[str] = []
        want_apply = False

        if "sync_participation_meta" in suggested:
            from repair import meta_confirm_groups
            groups = meta_confirm_groups(diag.get("meta_changes") or [])
            if not groups:
                groups = [(
                    "Métadonnées Vigie-Chiro",
                    list(diag.get("meta_changes") or ["série, type, micro, horaires, T°"]),
                    "Champs absents ou plus à jour côté ChiroTool.",
                )]
            for title, labels, hint in groups:
                listed = ", ".join(labels)
                if messagebox.askyesno(
                    title + " ?",
                    "ChiroTool propose d'envoyer sur le portail :\n"
                    f"  • {listed}\n\n"
                    f"{hint}\n\n"
                    "Tadarida n'est pas relancée. Les WAV ne sont pas renvoyés.\n"
                    "Non = laisser ce groupe tel quel sur Vigie-Chiro.",
                    default=messagebox.YES,
                ):
                    allowed_meta_changes.extend(labels)
                    want_apply = True
            allow_sync_meta = bool(allowed_meta_changes)

        if "set_uploaded_true" in suggested:
            # Nuit déjà analysée : les WAV n'ont pas été comparés, on ne
            # peut pas dire qu'ils sont « tous présents ».
            why = (
                "Le portail indique cette nuit déjà analysée"
                if diag.get("coverage_skipped") else
                "Tous les WAV de Data_k/ sont présents sur le serveur"
            )
            if messagebox.askyesno(
                "Aligner le flag « uploadé » ?",
                f"{why}, mais le manifest local n'a pas le flag "
                "« uploadé ».\n\n"
                "Mettre à jour le flag (et le registre) pour cette nuit ?",
                default=messagebox.YES,
            ):
                allow_set_uploaded = True
                want_apply = True
            else:
                allow_set_uploaded = False

        if "resume_upload_missing" in suggested:
            messagebox.showinfo(
                "WAV manquants sur le serveur",
                f"{missing_n} fichier(s) de Data_k/ absents côté Vigie-Chiro.\n\n"
                "La réparation ne relance pas l'upload automatiquement "
                "(éviter les envois massifs silencieux).\n\n"
                "Utilise le bouton « ☁ Upload » : seuls les manquants seront "
                "renvoyés (reprise automatique).",
            )
            # Pas de want_apply forcé : trigger interdit de toute façon

        if "fetch_xlsx" in suggested:
            if messagebox.askyesno(
                "Télécharger les observations ?",
                "L'analyse Tadarida est terminée côté serveur, mais le tableur "
                "d'observations n'est pas présent localement.\n\n"
                "Télécharger le xlsx maintenant pour cette nuit ?",
                default=messagebox.YES,
            ):
                allow_fetch = True
                want_apply = True
            else:
                allow_fetch = False

        if "trigger_compute" in suggested:
            # Double confirmation, défaut Non (action serveur coûteuse)
            if diag.get("probe_deferred"):
                trigger_msg = (
                    "Le portail ne liste pas les fichiers de cette nuit.\n\n"
                    "Si tu acceptes, ChiroTool vérifie d'abord sur quelques "
                    "noms que les WAV de Data_k sont déjà enregistrés (une "
                    "fiche est créée puis supprimée sur le portail).\n"
                    "  • Confirmé : l'analyse Tadarida est lancée.\n"
                    "  • Pas confirmé : rien n'est lancé. Reprends l'envoi "
                    "avec ☁ Upload.\n\n"
                    "Vérifier puis lancer l'analyse ?"
                )
            elif diag.get("files_registered") and not diag.get("listing_ok", True):
                trigger_msg = (
                    "ChiroTool n'arrive pas à lister les fichiers sur le "
                    "portail, mais tes WAV Data_k sont déjà enregistrés "
                    "pour cette nuit (code 409 : l'envoi a déjà eu lieu).\n\n"
                    "Cas typique : l'upload s'est interrompu (réseau ou "
                    "saturation) après avoir créé les fiches, sans lancer "
                    "Tadarida. Jusqu'ici l'app bloquait la relance.\n\n"
                    "Lancer Tadarida maintenant ?\n"
                    "Si l'analyse sort 0 contact, le son n'est probablement "
                    "pas sur le serveur : il faudra une nouvelle participation "
                    "et renvoyer Data_k."
                )
            else:
                trigger_msg = (
                    "La couverture WAV est complète, mais l'analyse ne semble "
                    "pas lancée (ou a échoué) côté serveur.\n\n"
                    "⚠ Cela envoie un POST /compute sur Vigie-Chiro pour "
                    "CETTE nuit uniquement.\n\n"
                    "Relancer Tadarida ?"
                )
            if messagebox.askyesno(
                "Relancer l'analyse Tadarida ?",
                trigger_msg,
                default=messagebox.NO,
                icon=messagebox.WARNING,
            ):
                # 2e confirmation consciente (style mass-delete)
                if messagebox.askyesno(
                    "Confirmer le lancement Tadarida",
                    f"Session : {s.name}\n"
                    f"Participation : {diag.get('participation_id') or '?'}\n\n"
                    "Confirme explicitement le lancement de l'analyse.\n"
                    "Évite de le faire si l'analyse tourne déjà sur le portail.",
                    default=messagebox.NO,
                    icon=messagebox.WARNING,
                ):
                    allow_trigger = True
                    confirm_trigger = True
                    want_apply = True

        if not want_apply:
            # resume_upload : message d'orientation déjà affiché, pas d'erreur
            if "resume_upload_missing" not in suggested or any(
                a in suggested for a in ("set_uploaded_true", "fetch_xlsx",
                                         "trigger_compute",
                                         "sync_participation_meta")
            ):
                messagebox.showinfo(
                    "Réparation annulée",
                    "Aucune action acceptée. L'état local n'a pas été modifié.",
                )
            return

        # Registry ciblé (même workspace) — pas de pull multi-nuits
        registry = None
        try:
            if getattr(self, "registry_panel", None) is not None:
                registry = getattr(self.registry_panel, "registry", None)
        except Exception:
            registry = None

        worker = run_repair_apply(
            s.path,
            token,
            allow_trigger=allow_trigger,
            confirm_trigger=confirm_trigger,
            allow_fetch=allow_fetch,
            allow_sync_meta=allow_sync_meta,
            allow_set_uploaded=allow_set_uploaded,
            allowed_meta_changes=allowed_meta_changes or None,
            registry=registry,
            registry_session_id=s.name,
        )
        dlg = RunDialog(
            self,
            title=f"Réparation · {s.name}",
            worker=worker,
            on_done=self._after_phase_done,
            on_error=self._after_phase_failed,
        )
        self._run_dialogs[f"repair:{s.path}"] = dlg

    def _reveal_run_dialog(self, key: str) -> bool:
        """True si une fenêtre de suivi existe encore (même en arrière-plan)."""
        dlg = self._run_dialogs.get(key)
        if dlg is None:
            return False
        try:
            if dlg.winfo_exists():
                if not getattr(dlg, "_done", False):
                    if hasattr(dlg, "reveal"):
                        dlg.reveal()
                    else:
                        dlg.deiconify()
                        dlg.lift()
                    return True
                # Terminé pendant qu'il était caché (Arrière-plan) : on
                # montre son résultat, au lieu de le détruire ou de
                # l'oublier caché. Le fermer libère ensuite l'action.
                if _dialog_hidden(dlg):
                    if hasattr(dlg, "reveal"):
                        dlg.reveal()
                    else:
                        dlg.deiconify()
                        dlg.lift()
                    return True
                # Un lot terminé garde sa fenêtre et son bilan : un clic
                # sur une de ses nuits ne la détruit plus.
                if not self._is_batch_dialog(dlg):
                    try:
                        dlg.destroy()
                    except Exception:
                        pass
        except Exception:
            pass
        self._run_dialogs.pop(key, None)
        return False

    def _run_upload(self, s: SessionState):
        key = str(s.path)
        own = self._run_dialogs.get(key)
        # Le lot enregistre aussi la nuit sous son chemin. Recliquer Upload
        # ne doit pas ramener cette fenêtre par-dessus le travail en cours.
        if (own is not None and self._dialog_alive(own)
                and not self._is_batch_dialog(own)):
            if hasattr(own, "reveal"):
                own.reveal()
            return
        if self._refuse_if_this_night_is_running(s):
            return
        if self._reveal_run_dialog(key):
            return
        # Préparer coupé pendant l'expansion : Data_k est partiel. Lu dans
        # le manifest (marque « en cours »), pas en comptant des tranches.
        try:
            from chiro_core import te10_interrupted
            from manifest import Manifest as _Mi
            cut = te10_interrupted(_Mi.load(s.path))
        except Exception:
            cut = False
        if cut:
            messagebox.showwarning(
                "TE×10 interrompu",
                f"Session : {s.name}\n\n"
                "L'expansion de cette nuit a été coupée (ChiroTool fermé ou "
                "PC éteint) : Data_k est incomplet. Rien n'est envoyé.\n\n"
                "Relancer ▶ Préparer, qui reprend l'expansion, puis l'Upload.")
            return
        token = load_token()
        if not token:
            if messagebox.askyesno(
                "Token Vigie-Chiro manquant",
                "Aucun token API enregistré.\n"
                "Ouvrir les préférences pour en ajouter un ?"):
                self._on_settings()
            return
        meta = self._resolve_meta_interactive(s)
        if meta is None:
            return
        # Les WAV de Data_k doivent porter le carré, le point et le passage
        # qui partent au portail. Sinon : participation Z4, fichiers Z5.
        # Nuit déjà envoyée : rien ne repart, l'Upload ne fait que suivre
        # l'analyse ; le contrôle bloquerait une nuit à mi-parcours.
        try:
            from manifest import Manifest as _M
            _m = _M.load(s.path)
            already_sent = bool(_m is not None and _m.is_done("upload"))
        except Exception:
            already_sent = False
        if not already_sent and not self._files_identity_ok(
                s, meta, action="Upload", data_k_first=True,
                point=self._cached_participation_point(s)):
            return

        # Si la participation a déjà été créée (visible dans le manifest),
        # on skip le wizard SAUF si le Summary ne colle pas aux WAV (on
        # veut que l'utilisateur voit les dates) ou si l'ID est d'un autre jour.
        from manifest import Manifest
        m = Manifest.load(s.path)
        existing_participation_id = (m.meta or {}).get("vigiechiro_participation_id") if m else None
        skip_wizard = bool(existing_participation_id)
        try:
            from chiro_core import find_titley_log, parse_titley_log
            from pipeline import _participation_id_is_stale
            desired = meta.date_debut
            log_path = find_titley_log(s.path)
            titley = parse_titley_log(log_path) if log_path else None
            if titley and titley.start_dt:
                # Log Titley = horaires boîtier. Pas besoin de lister Data_k
                # (issue #9 : 4000 WAV sur disque externe avant le wizard).
                desired = titley.start_dt
            else:
                from rename import inspect_summary_vs_wav
                info = inspect_summary_vs_wav(s.path)
                desired = info.get("wav_min") or meta.date_debut
                if info.get("warning"):
                    skip_wizard = False
            if (existing_participation_id and m
                    and _participation_id_is_stale(m.meta or {}, desired)):
                skip_wizard = False
        except Exception:
            pass

        participation_payload = None
        if not skip_wizard:
            from gui_participation_wizard import open_participation_wizard
            participation_payload = open_participation_wizard(
                self, session_path=s.path, meta=meta)
            if participation_payload is None:
                return  # utilisateur a annulé

        if already_sent:
            confirm_ok = messagebox.askyesno(
                "Récupérer les résultats",
                f"Session : {s.name}\n"
                "Cette nuit est déjà envoyée : rien ne repart. ChiroTool "
                "attend la fin de l'analyse Tadarida si besoin, puis "
                "télécharge le tableur.\n\nContinuer ?")
            if not confirm_ok:
                return
        elif not messagebox.askyesno(
            "Confirmer l'upload",
            f"Session : {s.name}\n"
            f"Cette action va :\n"
            f"  • {'réutiliser la participation existante' if existing_participation_id else 'créer une nouvelle participation avec les métadonnées saisies'}\n"
            f"  • uploader tous les WAV du dossier Data_k/\n"
            f"  • lancer le traitement Tadarida\n"
            f"  • attendre la fin (jusqu'à 3h) puis télécharger le xlsx\n\n"
            f"Cela peut prendre plusieurs minutes à plusieurs heures.\n"
            f"Continuer ?"):
            return
        worker = run_upload_flow(s.path, meta, token, dry_run=False,
                                   participation_payload=participation_payload)
        dlg = RunDialog(self, title=f"Upload + Tadarida · {s.name}",
                        worker=worker, on_done=self._after_phase_done,
                        on_error=self._after_phase_failed,
                        kind="upload")
        self._run_dialogs[key] = dlg

    def _run_cleanup(self, s: SessionState):
        if self._refuse_if_this_night_is_running(s):
            return
        meta = self._resolve_meta_interactive(s)
        if meta is None:
            return
        # Phase 1 — SIMULATION (dry-run) : calcule le plan (combien de WAV, quel
        # volume) SANS rien supprimer, pour montrer l'impact réel AVANT une
        # suppression irréversible.
        dry = run_cleanup(s.path, meta, self.settings, dry_run=True, force=False)

        def _after_dry(result):
            # Ferme la fenêtre de simulation (sinon elle reste orpheline derrière).
            try:
                dry_dialog.destroy()
            except Exception:
                pass
            if result.get("errors") or result.get("error"):
                messagebox.showerror(
                    "Nettoyage impossible",
                    "\n".join(result.get("errors")
                              or [str(result.get("error"))]) or "Erreur inconnue")
                return
            if not result.get("stats"):
                # ex. « déjà nettoyé » (garde manifest) : aucun plan calculé
                messagebox.showinfo(
                    "Nettoyage",
                    "\n".join(result.get("warnings")
                              or ["Aucun plan de nettoyage à appliquer."]))
                return
            self._confirm_and_run_cleanup(s, meta, result["stats"])

        dry_dialog = RunDialog(self, title=f"Analyse du nettoyage · {s.name}",
                               worker=dry, on_done=_after_dry)
        self._run_dialogs[f"cleanup-dry:{s.path}"] = dry_dialog

    def _confirm_and_run_cleanup(self, s: SessionState, meta, stats: dict):
        """Aperçu chiffré (issu de la simulation) puis confirmation AVANT la
        suppression définitive. Défaut « Non » (pas de suppression par Entrée)."""
        if self._refuse_if_this_night_is_running(s):
            return
        files = (stats or {}).get("files", {}) if isinstance(stats, dict) else {}
        n_tot = files.get("total_wav_on_disk", 0) or 0
        n_del = files.get("planned_deleted", 0) or 0
        # WAV que le portail n'a jamais reçus : gardés, comptés à part.
        n_abs = files.get("absent_from_portal_kept", 0) or 0
        abs_line = (f"    dont {n_abs} absents du portail (jamais reçus), "
                    f"gardés\n") if n_abs else ""
        # Dossier visé et WAV retrouvés dans le tableur : un tableur qui ne
        # porte pas les noms de ce dossier se voit avant toute suppression.
        wav_dir = (stats or {}).get("wav_dir") if isinstance(stats, dict) else None
        n_match = files.get("on_disk_in_xlsx")
        go = (files.get("bytes_to_delete", 0) or 0) / (1024 ** 3)
        pct = (n_del / n_tot * 100) if n_tot else 0.0
        t = self.settings
        mass = pct > 80
        warn = ("\n\n⚠ Proportion inhabituellement élevée (> 80 %). Vérifie tes "
                "seuils dans Préférences.") if mass else ""
        if not messagebox.askyesno(
            "Confirmer la suppression",
            f"Session : {s.name}\n"
            f"Dossier nettoyé : {wav_dir or '?'}\n"
            f"WAV retrouvés dans le tableur : "
            f"{'?' if n_match is None else n_match} sur {n_tot}\n\n"
            f"Sur {n_tot} fichiers WAV :\n"
            f"  • {n_del} seront SUPPRIMÉS définitivement  (~{go:.2f} Go)\n"
            f"  • {n_tot - n_del} seront conservés\n"
            f"{abs_line}\n"
            f"Seuils : chiro ≥ {t.threshold_chiros:.2f}  ortho ≥ {t.threshold_orthos:.2f}  "
            f"micromam ≥ {t.threshold_micromam:.2f}  oiseaux ≥ {t.threshold_oiseaux:.2f}\n"
            f"Silencieux : {t.silent_policy}   ·   Taxon inconnu : {t.unknown_action}\n\n"
            f"⚠ Suppression IRRÉVERSIBLE.{warn}\n\nContinuer ?",
            default=messagebox.NO, icon=messagebox.WARNING):
            return
        # Garde-fou mass-delete : au-delà de 80 %, le backend refuse la suppression
        # sauf autorisation EXPLICITE. On la demande via une 2e confirmation
        # consciente (cas légitime d'une nuit très majoritairement du bruit),
        # au lieu de laisser l'utilisateur dans un cul-de-sac.
        allow_mass = False
        if mass:
            if not messagebox.askyesno(
                "Suppression de masse",
                f"{n_del} des {n_tot} fichiers ({pct:.0f} %) seraient supprimés, "
                "c'est beaucoup.\n\n"
                "Si c'est bien voulu (nuit quasi exclusivement du bruit), confirme "
                "explicitement.\nSinon, annule et ajuste tes seuils dans Préférences.\n\n"
                "Supprimer quand même ?",
                default=messagebox.NO, icon=messagebox.WARNING):
                return
            allow_mass = True
        worker = run_cleanup(s.path, meta, self.settings, dry_run=False,
                             force=False, allow_mass_delete=allow_mass)

        def _on_cleanup_done(result, session_path=s.path):
            self._after_phase_done(result)
            from pathlib import Path as _P
            if (_P(session_path) / "_stats_before_cleanup.json").is_file() \
                    and not (result.get("errors") or result.get("error")):
                try:
                    from gui_cleanup_recap import CleanupRecapDialog
                    self.after(300, lambda: CleanupRecapDialog(self, session_path))
                except Exception:
                    pass

        dlg = RunDialog(self, title=f"Nettoyage · {s.name}",
                        worker=worker, on_done=_on_cleanup_done,
                        on_error=self._after_phase_failed)
        self._run_dialogs[f"cleanup:{s.path}"] = dlg

    def _after_phase_done(self, result: dict):
        """Callback appelé après la fin d'une phase : on rafraîchit la liste."""
        try:
            if self.detail_tabs.get() == "Historique":
                self.history_panel.refresh()
        except Exception:
            pass
        path = self.workspace_var.get().strip()
        if path and Path(path).is_dir():
            self.after(200, lambda: self._scan_workspace(path))

    def _after_phase_failed(self, _err: str) -> None:
        """Exception du fil : l'erreur reste affichée dans la fenêtre de
        suivi, la liste est rescannée (Préparer a pu renommer le dossier)."""
        self._after_phase_done({})

    def _open_validation_view(self, s: SessionState):
        """Ouvre la fenêtre de validation de la nuit."""
        initiales = self._guess_initiales(s.path)
        xlsx = find_observations_xlsx(s.path, initiales=initiales)
        if xlsx is None:
            messagebox.showwarning(
                "Pas d'observations",
                "Aucun fichier participation-*-observations*.xlsx trouvé "
                "dans ce dossier.\n\nLance d'abord ☁ Upload."
            )
            return
        ValidationView(
            self, session_path=s.path, xlsx_path=xlsx,
            chirosurf_path=self.settings.chirosurf_path,
            initiales=initiales,
        )

    def _open_synthesis_view(self, s: SessionState):
        """Ouvre la fenêtre de synthèse (contacts par espèce) de la nuit."""
        xlsx = find_observations_xlsx(s.path)
        if xlsx is None:
            messagebox.showwarning(
                "Pas d'observations",
                "Aucun tableur d'observations trouvé dans ce dossier.\n\n"
                "Lance d'abord ☁ Upload."
            )
            return
        SynthesisView(self, session_path=s.path, xlsx_path=xlsx)

    def _open_chirosurf_nights_for_path(self, session_path, session_name: str | None = None):
        """Prépare / liste les CSV nuit pour le logiciel externe (SPEC P4 / issues #3, #4.8)."""
        session_path = Path(session_path)
        name = session_name or session_path.name
        xlsx = find_observations_xlsx(session_path)
        if xlsx is None:
            messagebox.showwarning(
                "Pas d'observations",
                "Aucun tableur d'observations trouvé.\n"
                "Lance d'abord ☁ Upload.",
            )
            return
        try:
            from chirosurf_nights import (
                prepare_chirosurf_nights,
                prepare_chirosurf_launch,
                ChiroSurfLaunchError,
            )
            nights = prepare_chirosurf_nights(session_path, xlsx, force_raw=False)
        except Exception as e:
            messagebox.showerror(
                "CSV nuits",
                f"Impossible de préparer les CSV :\n{e}",
            )
            return
        if not nights:
            messagebox.showinfo(
                "CSV nuits",
                "Aucun contact exploitable dans le tableur.",
            )
            return

        # Dialog simple liste + actions
        dlg = ctk.CTkToplevel(self)
        dlg.title(f"CSV nuits · {name}")
        dlg.geometry("680x480")
        dlg.minsize(520, 360)
        bind_modal(dlg, self)
        ctk.CTkLabel(
            dlg, text="Préparer un CSV par nuit (optionnel)",
            font=ctk.CTkFont(size=14, weight="bold"), anchor="w",
        ).pack(fill="x", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            dlg, text="Coupure à midi : le matin du 17 reste la nuit du 16. "
                      "Ouvrir le CSV le copie à côté des WAV (Data_k), "
                      "dans le même dossier que les sons. Un _Vu déjà "
                      "produit (Nuit_1_…, dossier des CSV ou Data_k/) est "
                      "reconnu. Le récapitulatif ChiroTool, c'est Synthèse.",
            font=ctk.CTkFont(size=11), text_color=("gray40", "gray70"),
            wraplength=600, anchor="w", justify="left",
        ).pack(fill="x", padx=14, pady=(0, 8))

        box = ctk.CTkScrollableFrame(dlg, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=10, pady=4)

        def _open_folder():
            import subprocess, sys
            folder = nights[0].raw_path.parent
            try:
                if sys.platform.startswith("win"):
                    subprocess.Popen(["explorer", str(folder)])
                else:
                    subprocess.Popen(["xdg-open", str(folder)])
            except Exception as e:
                messagebox.showerror("Dossier", str(e), parent=dlg)

        def _regen():
            try:
                prepare_chirosurf_nights(session_path, xlsx, force_raw=True)
                messagebox.showinfo(
                    "Régénéré",
                    "CSV bruts régénérés (les _Vu existants sont conservés).",
                    parent=dlg)
                dlg.destroy()
                self._open_chirosurf_nights_for_path(session_path, name)
            except Exception as e:
                messagebox.showerror("Erreur", str(e), parent=dlg)

        from gui_validation import launch_chirosurf
        exe = self.settings.chirosurf_path

        for nf in nights:
            row = ctk.CTkFrame(box, fg_color=("#eef5ff", "#16263d"), corner_radius=6)
            row.pack(fill="x", pady=3, padx=2)
            row.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                row, text=nf.label, anchor="w",
                font=ctk.CTkFont(size=12),
            ).grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 2))

            def _open_synth(n=nf.night_index):
                dlg.destroy()
                SynthesisView(
                    self, session_path=session_path, xlsx_path=xlsx,
                    prefer_vu_night=n,
                )

            def _launch_csv(p: Path):
                try:
                    target = prepare_chirosurf_launch(session_path, p)
                except ChiroSurfLaunchError as e:
                    messagebox.showwarning(
                        "CSV nuits", str(e), parent=dlg,
                    )
                    return
                launch_chirosurf(exe, target, parent=dlg)

            def _open_raw(p=nf.raw_path):
                if not p.is_file():
                    messagebox.showwarning(
                        "CSV absent",
                        "Régénérez les CSV bruts d'abord.",
                        parent=dlg,
                    )
                    return
                _launch_csv(p)

            def _open_vu(p=nf.vu_path, has=nf.has_vu):
                if not has or not p.is_file():
                    messagebox.showinfo(
                        "Pas encore de _Vu",
                        "Ouvrez d'abord le CSV dans le logiciel externe. "
                        "Le _Vu apparaît à côté du CSV "
                        "(dans Data_k/ après ouverture depuis ChiroTool).",
                        parent=dlg,
                    )
                    return
                _launch_csv(p)

            # Boutons sous le libellé, alignés à gauche : sur un écran étroit
            # pack(side=right) les poussait hors cadre.
            btns = ctk.CTkFrame(row, fg_color="transparent")
            btns.grid(row=1, column=0, sticky="w", padx=8, pady=(0, 8))
            ctk.CTkButton(
                btns, text="Ouvrir le CSV", width=168, height=28,
                command=_open_raw,
            ).pack(side="left", padx=(0, 4))
            ctk.CTkButton(
                btns, text="📈 _Vu", width=78, height=28,
                fg_color=("#2ea043" if nf.has_vu else ("gray85", "gray25")),
                text_color=("white" if nf.has_vu else ("gray15", "gray90")),
                command=_open_vu,
            ).pack(side="left", padx=(0, 4))
            ctk.CTkButton(
                btns, text="Synthèse", width=88, height=28,
                command=_open_synth,
            ).pack(side="left")

        footer = ctk.CTkFrame(dlg, fg_color="transparent")
        footer.pack(fill="x", padx=12, pady=10)
        ctk.CTkButton(
            footer, text="📂 Ouvrir le dossier des CSV",
            command=_open_folder, height=32,
        ).pack(side="left")
        ctk.CTkButton(
            footer, text="Régénérer bruts", width=130, height=32,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            command=_regen,
        ).pack(side="left", padx=8)
        ctk.CTkButton(
            footer, text="Fermer", width=100, height=32,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            command=dlg.destroy,
        ).pack(side="right")

    def _guess_initiales(self, session_path: Path | None = None) -> str:
        """Initiales des copies de validation (2 lettres majuscules).

        Devinées une seule fois puis gardées dans les préférences : avant,
        elles venaient du pseudo du portail si le jeton était valide, sinon
        du nom Windows, et changeaient selon le réseau (copies ``_KG`` et
        ``_KE`` de la même nuit). Aucun appel réseau ici : cette méthode
        tourne sur le fil de l'interface.
        """
        settings = self.settings
        saved = (getattr(settings, "validation_initiales", None) or "").strip()
        if saved:
            return saved
        # Copie déjà validée dans cette nuit (``…-observations_KG.xlsx``) :
        # ses initiales sont reprises, la suite de la validation reste dans
        # le même fichier. Une seule lecture du dossier, sans réseau.
        ini = existing_copy_initiales(session_path) if session_path else ""
        if ini:
            settings.validation_initiales = ini
            try:
                save_settings(settings)
            except Exception:
                pass
            return ini
        # Nom d'utilisateur Windows
        try:
            u = os.environ.get("USERNAME") or os.environ.get("USER") or ""
            if u:
                ini = u[:2].upper()
        except Exception:
            ini = ""
        # Dernier recours : initiales neutres. Surtout PAS des initiales
        # codées en dur d'une personne : en diffusion publique, cela
        # attribuerait les validations d'un autre observateur à quelqu'un
        # d'autre (le suffixe se retrouve dans le nom du xlsx validé).
        ini = ini or "XX"
        settings.validation_initiales = ini
        try:
            save_settings(settings)
        except Exception:
            pass
        return ini

    def _view_on_map(self, s: SessionState):
        """Bascule sur l'onglet Carte et centre sur la session (FOCUS, SPEC §2)."""
        self.detail_tabs.set("Carte")
        # Points du même projet/dossier (manifests locaux — pas de full API)
        campaign_paths = []
        try:
            parent = s.path.parent
            if parent.is_dir():
                campaign_paths = [
                    p for p in parent.iterdir()
                    if p.is_dir() and not p.name.startswith("_")
                ]
        except Exception:
            campaign_paths = []
        # Focus immédiat (coords manifest / active_point) — ne dépend pas de l'API
        self.map_panel.focus_on_session(
            s, force=True, campaign_session_paths=campaign_paths)
        # Enrichissement optionnel en arrière-plan (marqueurs user)
        self.map_panel.load_sites_async()

    def _edit_meta(self, s: SessionState):
        """Ouvre le wizard pour éditer les metadata d'une session.
        Persiste dans le manifest si validé."""
        # Pendant un traitement de la même nuit, la fin de l'upload réécrit
        # le manifest chargé au départ (correction perdue), et Préparer peut
        # renommer le dossier (l'enregistrement recréerait l'ancien).
        if self._refuse_if_this_night_is_running(s):
            return
        prefill = None
        from manifest import Manifest
        m = Manifest.load(s.path)
        if m and m.meta:
            try:
                from datetime import datetime as _dt
                from naming import SessionMeta
                dt = _dt.fromisoformat(m.meta["date_debut"]) if m.meta.get("date_debut") else None
                prefill = SessionMeta(
                    date_debut=dt,
                    n_site_tadarida=m.meta.get("n_site_tadarida"),
                    n_point_fixe=m.meta.get("n_point_fixe"),
                    n_passage=m.meta.get("n_passage"),
                    n_enregistreur=m.meta.get("n_enregistreur"),
                    n_serie=m.meta.get("n_serie"),
                    nom_contrat=m.meta.get("nom_contrat"),
                )
            except (TypeError, ValueError):
                prefill = None
        if prefill is None:
            try:
                from rename import try_auto_meta
                auto, _msgs = try_auto_meta(s.path)
                prefill = auto
            except Exception:
                prefill = None

        meta = open_wizard(self, prefill=prefill, session_name=s.name,
                           session_path=s.path)
        if meta is None:
            return
        # Nuit déjà préparée : changer ici le carré, le point ou le passage
        # ne renomme pas les WAV. L'Upload serait refusé ensuite.
        try:
            from pipeline import files_identity_conflict
            diffs, _ident = files_identity_conflict(
                s.path, meta, data_k_first=True)
        except Exception:
            diffs = []
        if diffs:
            detail = "\n".join(
                f"  • {label} : {mv} saisi, {fv} dans les fichiers"
                for label, mv, fv in diffs)
            if not messagebox.askyesno(
                "Métadonnées différentes des fichiers",
                f"Session : {s.name}\n\n"
                f"Les WAV de cette nuit sont déjà nommés :\n{detail}\n\n"
                "Enregistrer ces métadonnées ne renomme pas les fichiers. "
                "Tant que les deux ne concordent pas, l'Upload sera refusé.\n\n"
                "Enregistrer quand même ?",
                default="no",
            ):
                return
        m = Manifest.load_or_create(s.path)
        m.set_meta(
            nom_contrat=meta.nom_contrat,
            date_debut=meta.date_debut.isoformat() if meta.date_debut else None,
            n_site_tadarida=meta.n_site_tadarida,
            n_point_fixe=meta.n_point_fixe,
            n_passage=meta.n_passage,
            n_enregistreur=meta.n_enregistreur,
            n_serie=meta.n_serie,
        )
        self._merge_point_selection_into_manifest(m, meta)
        self._persist_recording_conditions(m, meta)
        m.save(s.path)
        # Mémorise le contrat saisi pour l'autocomplétion future (LRU, 50 max)
        self._remember_contract(meta.nom_contrat)
        messagebox.showinfo(
            "Métadonnées enregistrées",
            f"Session : {s.name}\n\nLes métadonnées seront utilisées pour "
            f"les prochaines actions (préparation, upload, nettoyage)."
        )

    @staticmethod
    def _persist_recording_conditions(manifest, meta) -> None:
        """Écrit les conditions validées. None ne touche pas le cache existant.

        Un dict vide efface des conditions qui étaient seules dans le cache.
        """
        payload = getattr(meta, "_participation_payload", None)
        if payload is None:
            return
        manifest.set_meta(participation_payload=payload)

    @staticmethod
    def _merge_point_selection_into_manifest(m, meta) -> None:
        """Fusionne GPS / site_id d'un PointSelection dans le manifest (D8).

        Fallback : si le wizard n'a pas attaché de sélection mais qu'un
        ``active_point`` frais correspond au site+point de la meta, on
        reprend ses coords (cas « Préparer » sans repasser par le pick).
        """
        from point_selection import selection_matches_fields
        site = meta.n_site_tadarida
        point = meta.n_point_fixe
        ps = getattr(meta, "_point_selection", None)
        # Le champ saisi gagne. Un point retenu puis corrigé à la main ne
        # réécrit ni le carré, ni le point, ni le GPS (Z5 saisi, Z4 écrit).
        if not selection_matches_fields(ps, site, point):
            ps = None
        if ps is None or not getattr(ps, "has_coords", lambda: False)():
            try:
                from gui_map import load_active_point, active_point_is_fresh
                from point_selection import point_selection_from_active
                ap = load_active_point()
                if active_point_is_fresh(ap):
                    cand = point_selection_from_active(ap)
                    # Le point actif ne sert qu'au GPS d'un point identique.
                    if (cand and cand.has_coords()
                            and selection_matches_fields(cand, site, point)):
                        ps = cand
            except Exception:
                pass
        if ps is None:
            return
        try:
            fields = ps.to_manifest_meta()
            if fields.get("vigiechiro_site_id"):
                # L'Upload ne reprend cet identifiant que pour ce n° de
                # carré : corrigé ensuite à la main, il est relu.
                from pipeline import site_number_key
                fields["vigiechiro_site_numero"] = site_number_key(site)
            m.set_meta(**fields)
        except Exception:
            pass

    def _autodetect_materiels(self, workspace: Path) -> None:
        """Détecte un parc matériel à importer dans le workspace.

        Usage type "équipe partagée" : un BE pose son parc dans le dossier
        commun (E:\\Chiros-2026\\materiels.json), ChiroTool propose à chaque
        membre de l'importer la première fois qu'il scanne ce workspace.

        Logique :
          - Cherche un fichier JSON qui ressemble à un parc :
            ``materiels.json`` ou ``chirotool_materiels_*.json`` dans le
            workspace ou dans un sous-dossier de niveau 1.
          - Ne propose pas plus d'une fois pour le même fichier (mémorisé
            dans ``settings.materiels_seen_files``).
          - Propose : Importer (fusion) / Ignorer / Toujours ignorer ce fichier
        """
        from materiels import Materiel as _M
        from materiels import load_materiels as _load_mats
        from materiels import save_materiels as _save_mats
        import json as _json

        # Candidats : racine + 1 niveau de sous-dossier (pour ne pas scanner
        # toute l'arborescence)
        candidates: list[Path] = []
        for pattern in ("materiels.json", "chirotool_materiels_*.json"):
            candidates.extend(workspace.glob(pattern))
            candidates.extend(workspace.glob(f"*/{pattern}"))
        if not candidates:
            return

        seen = set(getattr(self.settings, "materiels_seen_files", None) or [])
        for path in candidates:
            key = str(path.resolve())
            if key in seen:
                continue

            # Parse + dédup avec parc local
            try:
                data = _json.loads(path.read_text(encoding="utf-8"))
                items = data.get("materiels") or []
            except Exception:
                continue
            if not items:
                continue

            local_ms = _load_mats()
            new_ms: list[_M] = []
            known = {f for f in _M.__dataclass_fields__}
            for raw in items:
                if not isinstance(raw, dict) or "id" not in raw:
                    continue
                try:
                    clean = {k: v for k, v in raw.items() if k in known}
                    clean["id"] = int(clean["id"])
                    new_ms.append(_M(**clean))
                except Exception:
                    continue
            if not new_ms:
                continue

            existing_ids = {m.id for m in local_ms}
            new_only = [m for m in new_ms if m.id not in existing_ids]
            already_present = len(new_ms) - len(new_only)

            # Si tous les IDs sont déjà connus : on mémorise pour ne plus
            # demander, sans intervention utilisateur.
            if not new_only:
                seen.add(key)
                self.settings.materiels_seen_files = sorted(seen)[-30:]
                save_settings(self.settings)
                continue

            # Demande utilisateur
            msg = (
                f"Un parc matériel a été trouvé dans le workspace :\n"
                f"   {path.name}\n\n"
                f"Contient {len(new_ms)} matériel(s) ({len(new_only)} nouveau(x), "
                f"{already_present} déjà connu(s)).\n\n"
                "L'importer dans ton parc local ?\n"
                "(les IDs déjà présents chez toi seront conservés)"
            )
            ok = messagebox.askyesno("Parc matériel détecté", msg, parent=self)
            seen.add(key)  # mémorise dans tous les cas
            self.settings.materiels_seen_files = sorted(seen)[-30:]
            save_settings(self.settings)
            if not ok:
                continue
            # Fusion : on ajoute uniquement les IDs absents
            merged = list(local_ms) + new_only
            merged.sort(key=lambda m: m.id)
            try:
                _save_mats(merged)
                messagebox.showinfo(
                    "Parc importé",
                    f"✓ {len(new_only)} matériel(s) ajouté(s) à ton parc.\n"
                    f"Total : {len(merged)} matériels.",
                    parent=self,
                )
            except Exception as e:
                messagebox.showerror("Erreur import", str(e), parent=self)

    def _remember_contract(self, name: str | None) -> None:
        """Ajoute le contrat à la liste des récents (LRU 50). Persiste."""
        if not name:
            return
        n = str(name).strip()
        if not n:
            return
        recents = list(self.settings.recent_contracts or [])
        if n in recents:
            recents.remove(n)
        recents.insert(0, n)
        self.settings.recent_contracts = recents[:50]
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _show_advanced(self, s: SessionState):
        """Popup détails techniques : flags, chemins, stats, manifest.

        Version CTkToplevel stylée (avant : messagebox natif illisible).
        """
        dlg = ctk.CTkToplevel(self)
        dlg.title("Détails avancés")
        dlg.geometry("640x520")
        dlg.minsize(520, 400)
        bind_modal(dlg, self)

        dlg.grid_columnconfigure(0, weight=1)
        dlg.grid_rowconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(dlg, fg_color="transparent")
        body.grid(row=0, column=0, sticky="nsew", padx=16, pady=(14, 6))
        body.grid_columnconfigure(1, weight=1)

        row = 0

        def _section(title: str):
            nonlocal row
            ctk.CTkLabel(
                body, text=title,
                font=ctk.CTkFont(size=13, weight="bold"),
                anchor="w",
            ).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(10, 4))
            row += 1

        def _kv(key: str, value: str, mono: bool = False):
            nonlocal row
            ctk.CTkLabel(
                body, text=key, width=140, anchor="w",
                text_color=("gray40", "gray60"),
                font=ctk.CTkFont(size=11),
            ).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)
            font = ctk.CTkFont(family="Consolas", size=11) if mono \
                else ctk.CTkFont(size=11)
            lbl = ctk.CTkLabel(
                body, text=value, anchor="w", justify="left",
                wraplength=440, font=font,
            )
            lbl.grid(row=row, column=1, sticky="w", pady=2)
            row += 1

        _section("Session")
        _kv("Nom", s.name)
        _kv("Campagne", s.campaign or "-")
        _kv("Chemin", str(s.path), mono=True)

        _section("Flags")
        _kv("renamed", "✓ oui" if s.flag_renamed else "non")
        _kv("TE×10 fait", "✓ oui" if s.flag_te10_done else
            "interrompu (relancer Préparer)"
            if getattr(s, "flag_te10_interrupted", False) else "non")
        _kv("analysé (xlsx)", "✓ oui" if s.flag_analyzed else "non")
        _kv("nettoyé", "✓ oui" if s.flag_cleaned else "non")

        _section("Volumétrie")
        _kv("Nb WAV", f"{s.n_wav:,}".replace(",", " "))
        if s.total_bytes:
            mb = s.total_bytes / (1024 * 1024)
            gb = s.total_bytes / (1024 ** 3)
            _kv("Taille totale", f"{gb:.2f} GB  ({mb:.0f} MB)")
        else:
            _kv("Taille totale", "-")

        # Manifest complet si dispo
        try:
            from manifest import Manifest
            m = Manifest.load(s.path)
            if m:
                _section("Manifest")
                _kv("Schema version", str(m.schema_version or "?"))
                _kv("Canonical name", m.canonical_name or "-", mono=True)
                _kv("N° actions", str(len(m.actions or [])))
                if m.meta:
                    meta = m.meta
                    if meta.get("nom_contrat"):
                        _kv("Contrat", str(meta["nom_contrat"]))
                    if meta.get("vigiechiro_participation_id"):
                        _kv("Participation ID",
                             str(meta["vigiechiro_participation_id"]), mono=True)
                    if meta.get("vigiechiro_site_id"):
                        _kv("Site ID", str(meta["vigiechiro_site_id"]), mono=True)
        except Exception:
            pass

        # Footer : copier chemin + fermer
        footer = ctk.CTkFrame(dlg, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 14))
        footer.grid_columnconfigure(0, weight=1)

        def _copy_path():
            try:
                dlg.clipboard_clear()
                dlg.clipboard_append(str(s.path))
                dlg.update()
                copy_btn.configure(text="✓ copié")
                dlg.after(1500, lambda: copy_btn.configure(text="📋 Copier le chemin"))
            except Exception:
                pass

        copy_btn = ctk.CTkButton(
            footer, text="📋 Copier le chemin", width=180, height=32,
            fg_color=("gray85", "gray25"),
            text_color=("gray15", "gray90"),
            hover_color=("gray75", "gray35"),
            command=_copy_path,
        )
        copy_btn.grid(row=0, column=0, sticky="w")

        # Si la session est nettoyée, propose d'ouvrir le récap visuel
        if s.flag_cleaned and (s.path / "_stats_before_cleanup.json").is_file():
            def _open_recap():
                try:
                    from gui_cleanup_recap import CleanupRecapDialog
                    CleanupRecapDialog(self, s.path)
                except Exception as e:
                    messagebox.showerror("Récap", f"Impossible d'ouvrir : {e}")
            ctk.CTkButton(
                footer, text="🧹 Récap nettoyage", width=180, height=32,
                fg_color=("gray85", "gray25"),
                text_color=("gray15", "gray90"),
                hover_color=("gray75", "gray35"),
                command=_open_recap,
            ).grid(row=0, column=1, sticky="w", padx=(8, 0))

        ctk.CTkButton(
            footer, text="Fermer", width=100, height=32,
            font=ctk.CTkFont(weight="bold"),
            command=dlg.destroy,
        ).grid(row=0, column=2, sticky="e")


_FAULT_FH = None   # garde le fichier faulthandler ouvert (sinon GC → désactivé)


def _install_crash_logger() -> Path | None:
    """Installe un fichier de log applicatif + capture les exceptions non gérées.

    Le log est rotatif (max 1 MB, 3 backups) dans le dossier de config :
    %APPDATA%\\ChiroTool\\chirotool.log (ou ChiroTool_data/chirotool.log
    en portable).

    Sans ça, un crash de la GUI (notamment en exe windowed où stdout/stderr
    sont None) disparaît silencieusement et l'utilisateur ne peut pas nous
    aider à diagnostiquer. Maintenant on a une trace exploitable.
    """
    import logging
    import sys as _sys
    import traceback as _tb
    from logging.handlers import RotatingFileHandler

    try:
        log_dir = config_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "chirotool.log"
        handler = RotatingFileHandler(
            log_path, maxBytes=1024 * 1024, backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        ))
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        # Évite les doublons si re-installé (rebuild dev)
        for h in list(root_logger.handlers):
            if isinstance(h, RotatingFileHandler):
                root_logger.removeHandler(h)
        root_logger.addHandler(handler)

        # Hook exceptions non rattrapées (incl. threads via threading.excepthook)
        def _excepthook(exc_type, exc_value, exc_tb):
            try:
                txt = "".join(_tb.format_exception(exc_type, exc_value, exc_tb))
                logging.critical("UNCAUGHT EXCEPTION:\n%s", txt)
            except Exception:
                pass
        _sys.excepthook = _excepthook
        try:
            import threading as _th
            def _thread_excepthook(args):
                try:
                    txt = "".join(_tb.format_exception(
                        args.exc_type, args.exc_value, args.exc_traceback))
                    logging.critical(
                        "UNCAUGHT THREAD EXCEPTION in %s:\n%s",
                        args.thread.name if args.thread else "?", txt)
                except Exception:
                    pass
            _th.excepthook = _thread_excepthook
        except Exception:
            pass

        # faulthandler : capture les crashs NATIFS (segfault, abort Tcl/Tk
        # « async handler deleted by the wrong thread », etc.) que excepthook
        # ne voit PAS. Sur un hard-close silencieux, le fichier ci-dessous
        # contiendra la pile de tous les threads → diagnostic définitif.
        try:
            import faulthandler
            import datetime as _dt
            global _FAULT_FH
            _FAULT_FH = open(log_dir / "chirotool_crash.log", "a",
                             encoding="utf-8", buffering=1)
            _FAULT_FH.write(f"\n===== session {_dt.datetime.now().isoformat()} "
                            f"=====\n")
            _FAULT_FH.flush()
            faulthandler.enable(file=_FAULT_FH, all_threads=True)
        except Exception:
            pass

        logging.info("=" * 60)
        logging.info("ChiroTool démarrage")
        return log_path
    except Exception:
        return None


def main() -> int:
    # Logger applicatif + capture crashes
    log_path = _install_crash_logger()

    # Lock d'instance unique (évite plusieurs .exe ouverts)
    lock, acquired = single_instance_acquire()
    if not acquired:
        # Une autre instance tourne déjà
        import tkinter as tk
        root = tk.Tk(); root.withdraw()
        messagebox.showwarning(
            "ChiroTool déjà ouvert",
            "Une autre instance de ChiroTool est déjà en cours d'exécution.\n"
            "Bascule dessus plutôt que d'en lancer une nouvelle."
        )
        return 1

    try:
        app = ChiroToolApp()
        try:
            app.mainloop()
        finally:
            if lock:
                try:
                    lock.close()
                except Exception:
                    pass
        if getattr(app, "_exit_now", False):
            # Fermeture confirmée pendant un traitement : arrêt réel.
            import logging as _logging
            _logging.shutdown()
            os._exit(0)
    except Exception:
        # Crash au démarrage de l'app : log + messagebox pour l'utilisateur
        import logging as _log
        import traceback as _tb
        _log.critical("Crash au démarrage : %s", _tb.format_exc())
        try:
            import tkinter as tk
            root = tk.Tk(); root.withdraw()
            msg = (
                "ChiroTool a rencontré une erreur fatale et doit fermer.\n\n"
                f"Détails enregistrés dans :\n{log_path}\n\n"
                "Tu peux partager ce fichier pour aider au diagnostic."
            )
            messagebox.showerror("Erreur fatale", msg)
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
