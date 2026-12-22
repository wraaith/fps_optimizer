import os
import subprocess
import sys
import threading

import customtkinter as ctk
try:
    import pywinstyles
except ImportError:
    pywinstyles = None

from optimize.optimize_view import OptimizeView
from ui.history_view import HistoryView
from ui.network_view import NetworkView
from ui.theme_manager import get_theme, get_font, on_theme_changed


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


class MainWindow(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("FPS Optimizer")
        w, h = 1040, 680
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        x = max(0, (screen_w - w) // 2)
        y = max(0, (screen_h - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(900, 560)

        theme = get_theme()
        self.configure(fg_color=theme["bg_root"])

        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._ui_suspended = False
        self._last_window_state = self.state()
        self._pending_restore_refresh = None
        self._resize_job = None
        self._resize_guard = False
        self._active_theme = None

        self.debug_counters = {
            "configure_events": 0,
            "debounced_resize_calls": 0,
            "theme_apply_calls": 0,
            "font_create_calls": 0,
            "withdraw_calls": 0,
            "deiconify_calls": 0,
            "active_after_jobs": 0,
            "widget_rebuilds": 0,
            "periodic_ui_refreshes": 0,
            "update_calls": 0,
            "update_idletasks_calls": 0,
        }
        self._debug_mode = "--debug" in sys.argv

        self.bind("<Map>", self._on_window_state_event)
        self.bind("<Unmap>", self._on_window_state_event)
        self.bind("<Configure>", self._on_root_configure)

        self._overlay_proc = None
        self.overlay_settings = {
            "theme": "minimalist_dark",
            "text_color": "#22c55e",
            "bg_mode": "solid",
            "bg_opacity": 0.90,
            "font_size": 14,
            "scale": 1.0,
            "position": "top-right",
            "layout": "vertical",
            "click_through": True,
            "show_fps": True,
            "show_gpu": True,
            "show_gpu_temp": True,
            "show_gpu_pwr": True,
            "show_cpu": True,
            "show_cpu_temp": True,
            "show_cpu_pwr": True,
            "show_ram": True,
        }

        # ── Clean 3-tab Sidebar ─────────────────────────────────
        self.sidebar = ctk.CTkFrame(
            self,
            width=210,
            corner_radius=0,
            fg_color=theme["bg_sidebar"],
            border_width=0,
        )
        self.sidebar.grid(row=0, column=0, sticky="ns")
        self.sidebar.grid_propagate(False)

        header = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        header.pack(pady=(22, 22), padx=18, fill="x")

        ctk.CTkLabel(
            header,
            text="FPS Optimizer",
            font=get_font(19, "bold"),
            text_color=theme["text_title"],
        ).pack(anchor="w")

        ctk.CTkLabel(
            header,
            text="Simple PC & game tuning",
            font=get_font(11, "normal"),
            text_color=theme["text_secondary"],
        ).pack(anchor="w", pady=(2, 0))

        self.nav_buttons = []
        self._active_nav_btn = None

        self.optimize_button = ctk.CTkButton(
            self.sidebar, text="Boost", command=self.show_optimize,
            fg_color=theme["nav_btn_fg"], hover_color=theme["nav_btn_hover"],
            text_color=theme["nav_btn_text"], font=get_font(13, "bold"),
            height=40, corner_radius=8, anchor="w",
        )
        self.optimize_button.pack(pady=3, padx=12, fill="x")
        self.nav_buttons.append(self.optimize_button)

        self.network_button = ctk.CTkButton(
            self.sidebar, text="Network", command=self.show_network,
            fg_color=theme["nav_btn_fg"], hover_color=theme["nav_btn_hover"],
            text_color=theme["nav_btn_text"], font=get_font(13, "bold"),
            height=40, corner_radius=8, anchor="w",
        )
        self.network_button.pack(pady=3, padx=12, fill="x")
        self.nav_buttons.append(self.network_button)

        self.history_button = ctk.CTkButton(
            self.sidebar, text="History", command=self.show_history,
            fg_color=theme["nav_btn_fg"], hover_color=theme["nav_btn_hover"],
            text_color=theme["nav_btn_text"], font=get_font(13, "bold"),
            height=40, corner_radius=8, anchor="w",
        )
        self.history_button.pack(pady=3, padx=12, fill="x")
        self.nav_buttons.append(self.history_button)

        ctk.CTkFrame(self.sidebar, fg_color="transparent").pack(fill="both", expand=True)

        # ── Sidebar Overlay Toggle ──────────────────────────────
        self.overlay_card = ctk.CTkFrame(
            self.sidebar,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        self.overlay_card.pack(pady=(0, 16), padx=12, fill="x")

        self._overlay_status = ctk.CTkLabel(
            self.overlay_card,
            text="FPS Overlay: Off",
            font=get_font(11, "bold"),
            text_color=theme["text_secondary"],
        )
        self._overlay_status.pack(pady=(10, 6), padx=10)

        self.overlay_btn = ctk.CTkButton(
            self.overlay_card,
            text="Start Overlay",
            fg_color=theme["action_btn_fg"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["action_btn_text"],
            font=get_font(12, "bold"),
            height=34,
            corner_radius=8,
            command=self._toggle_overlay,
        )
        self.overlay_btn.pack(pady=(0, 10), padx=10, fill="x")

        # ── Main Content Area ───────────────────────────────────
        self.main_frame = ctk.CTkFrame(self, fg_color=theme["bg_main"], corner_radius=0)
        self.main_frame.grid(row=0, column=1, sticky="nsew", padx=0, pady=0)
        self.main_frame.grid_columnconfigure(0, weight=1)
        self.main_frame.grid_rowconfigure(0, weight=1)

        self.current_view = None

        self._stop_overlay()
        self.show_optimize()

        on_theme_changed(self._apply_theme_to_ui)

        if pywinstyles is not None:
            try:
                pywinstyles.set_opacity(self, value=1.0)
                pywinstyles.change_header_color(self, color=theme["bg_root"])
                pywinstyles.change_border_color(self, color=theme["border_card"])
            except Exception:
                pass

        self.protocol("WM_DELETE_WINDOW", self._close_app)

    def _on_root_configure(self, event):
        if event.widget != self:
            return
        if self._debug_mode:
            self.debug_counters["configure_events"] += 1

    def _on_window_state_event(self, event):
        if event.widget != self:
            return

        current_state = self.state()
        if self._last_window_state == current_state and self._ui_suspended == (current_state == "iconic"):
            return

        self._last_window_state = current_state

        if current_state == "iconic":
            self._ui_suspended = True
            if self._pending_restore_refresh is not None:
                try:
                    self.after_cancel(self._pending_restore_refresh)
                except Exception:
                    pass
                self._pending_restore_refresh = None
        elif current_state in ("normal", "zoomed"):
            self._ui_suspended = False
            if self._pending_restore_refresh is not None:
                try:
                    self.after_cancel(self._pending_restore_refresh)
                except Exception:
                    pass
            self._pending_restore_refresh = self.after_idle(self._apply_deferred_ui_refresh)

    def _apply_deferred_ui_refresh(self):
        self._pending_restore_refresh = None
        if self._debug_mode:
            self.debug_counters["periodic_ui_refreshes"] += 1

        if self.current_view and hasattr(self.current_view, "refresh"):
            try:
                self.current_view.refresh()
            except Exception:
                pass

    def _set_active_nav_button(self, active_btn):
        self._active_nav_btn = active_btn
        theme = get_theme()
        for btn in self.nav_buttons:
            if btn == active_btn:
                btn.configure(
                    fg_color=theme["nav_btn_active_fg"],
                    border_width=1,
                    border_color=theme["nav_btn_active_border"],
                    text_color=theme["nav_btn_active_text"],
                )
            else:
                btn.configure(
                    fg_color="transparent",
                    border_width=0,
                    text_color=theme["nav_btn_text"],
                )

    def _apply_theme_to_ui(self, is_cyber: bool = False):
        if self.state() == "iconic":
            return
        theme = get_theme()
        self.configure(fg_color=theme["bg_root"])
        self.sidebar.configure(fg_color=theme["bg_sidebar"])
        self.main_frame.configure(fg_color=theme["bg_main"])
        self.overlay_card.configure(fg_color=theme["bg_card"], border_color=theme["border_card"])
        self._set_active_nav_button(self._active_nav_btn)
        self._refresh_overlay_controls()
        if self.current_view and hasattr(self.current_view, "apply_theme"):
            self.current_view.apply_theme(False)

    def _refresh_overlay_controls(self):
        theme = get_theme()
        if self._is_overlay_running():
            self._overlay_status.configure(text="FPS Overlay: On", text_color=theme["accent_green"])
            self.overlay_btn.configure(
                text="Stop Overlay",
                fg_color=theme["accent_crimson"],
                hover_color="#dc2626",
                text_color="#ffffff",
            )
        else:
            self._overlay_status.configure(text="FPS Overlay: Off", text_color=theme["text_secondary"])
            self.overlay_btn.configure(
                text="Start Overlay",
                fg_color=theme["action_btn_fg"],
                hover_color=theme["action_btn_hover"],
                text_color=theme["action_btn_text"],
            )

    # ── View Switching ──────────────────────────────────────────

    def _clear_main(self):
        if self.current_view is not None and hasattr(self.current_view, "destroy"):
            try:
                self.current_view.destroy()
            except Exception:
                pass
        for widget in self.main_frame.winfo_children():
            try:
                widget.destroy()
            except Exception:
                pass
        self.current_view = None

    def show_optimize(self):
        self._clear_main()
        self._set_active_nav_button(self.optimize_button)
        self.current_view = OptimizeView(self.main_frame)
        self.current_view.grid(row=0, column=0, sticky="nsew", padx=20, pady=18)

    def show_network(self):
        self._clear_main()
        self._set_active_nav_button(self.network_button)
        self.current_view = NetworkView(self.main_frame)
        self.current_view.grid(row=0, column=0, sticky="nsew", padx=20, pady=18)

    def show_history(self):
        self._clear_main()
        self._set_active_nav_button(self.history_button)
        self.current_view = HistoryView(self.main_frame)
        self.current_view.grid(row=0, column=0, sticky="nsew", padx=20, pady=18)

    def apply_overlay_settings(self, settings: dict):
        self.overlay_settings = settings
        if self._is_overlay_running():
            self._stop_overlay()
            self._start_overlay()
        else:
            self._overlay_status.configure(text="Overlay settings saved", text_color=get_theme()["accent_cyan"])

    # ── Overlay Management ──────────────────────────────────────

    def _is_overlay_running(self) -> bool:
        return self._overlay_proc is not None and self._overlay_proc.poll() is None

    def _toggle_overlay(self):
        if self._is_overlay_running():
            self._stop_overlay()
        else:
            self._start_overlay()

    def _start_overlay(self):
        if self._is_overlay_running():
            return

        main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
        try:
            env = os.environ.copy()
            env["FPS_OVERLAY_THEME"] = self.overlay_settings.get("theme", "minimalist_dark")
            env["FPS_OVERLAY_TEXT_COLOR"] = self.overlay_settings["text_color"]
            env["FPS_OVERLAY_BG_MODE"] = self.overlay_settings["bg_mode"]
            env["FPS_OVERLAY_BG_OPACITY"] = str(self.overlay_settings["bg_opacity"])
            env["FPS_OVERLAY_FONT_SIZE"] = str(self.overlay_settings["font_size"])
            env["FPS_OVERLAY_SCALE"] = str(self.overlay_settings["scale"])
            env["FPS_OVERLAY_POSITION"] = self.overlay_settings["position"]
            env["FPS_OVERLAY_LAYOUT"] = self.overlay_settings.get("layout", "vertical")
            env["FPS_OVERLAY_CLICK_THROUGH"] = str(self.overlay_settings["click_through"])
            env["FPS_OVERLAY_SHOW_FPS"] = str(self.overlay_settings["show_fps"])
            env["FPS_OVERLAY_SHOW_GPU"] = str(self.overlay_settings["show_gpu"])
            env["FPS_OVERLAY_SHOW_GPU_TEMP"] = str(self.overlay_settings["show_gpu_temp"])
            env["FPS_OVERLAY_SHOW_GPU_PWR"] = str(self.overlay_settings["show_gpu_pwr"])
            env["FPS_OVERLAY_SHOW_CPU"] = str(self.overlay_settings["show_cpu"])
            env["FPS_OVERLAY_SHOW_CPU_TEMP"] = str(self.overlay_settings["show_cpu_temp"])
            env["FPS_OVERLAY_SHOW_CPU_PWR"] = str(self.overlay_settings["show_cpu_pwr"])
            env["FPS_OVERLAY_SHOW_RAM"] = str(self.overlay_settings["show_ram"])

            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            self._overlay_proc = subprocess.Popen(
                [sys.executable, main_py, "--overlay"],
                cwd=os.path.dirname(main_py),
                creationflags=creationflags,
                env=env,
            )
            self._refresh_overlay_controls()
        except Exception as e:
            self._overlay_status.configure(text=f"Error: {e}", text_color=get_theme()["accent_crimson"])

    def _stop_overlay(self, async_orphan_cleanup: bool = True):
        if self._overlay_proc is not None:
            try:
                self._overlay_proc.terminate()
                try:
                    self._overlay_proc.wait(timeout=0.6)
                except Exception:
                    self._overlay_proc.kill()
            except Exception:
                pass
            self._overlay_proc = None

        def _orphan_cleanup_worker():
            from sentinel.service import SentinelService
            res = SentinelService.get_instance().request_intervention("process_cleanup", {
                "legacy_mode": True,
                "dry_run": True,
            })
            if res.get("status") == "blocked":
                print(f"[UI] Process cleanup blocked: {res.get('reason')}")
            else:
                details = res.get("details", {})
                candidates = len(details.get("candidates", []))
                rej = len(details.get("rejected", []))
                print(f"[UI] Process cleanup dry_run. Candidates: {candidates}, Rejected: {rej}.")

        if async_orphan_cleanup:
            threading.Thread(target=_orphan_cleanup_worker, daemon=True).start()
        else:
            _orphan_cleanup_worker()

        try:
            self._refresh_overlay_controls()
        except Exception:
            pass

    def _close_app(self):
        if self._pending_restore_refresh is not None:
            try:
                self.after_cancel(self._pending_restore_refresh)
            except Exception:
                pass
            self._pending_restore_refresh = None
        try:
            self.withdraw()
        except Exception:
            pass
        try:
            if self.current_view and hasattr(self.current_view, "destroy"):
                self.current_view.destroy()
                self.current_view = None
        except Exception:
            pass
        try:
            from sentinel.service import SentinelService
            SentinelService.get_instance().emergency_stop()
        except Exception:
            pass
        try:
            self._stop_overlay(async_orphan_cleanup=False)
        except Exception:
            pass
        try:
            self.quit()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
