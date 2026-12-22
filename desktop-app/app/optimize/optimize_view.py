import os
import threading
import time
import customtkinter as ctk

from ui.safe_view import SafeViewMixin
from ui.theme_manager import get_theme, get_font
from optimize.ai_boost_service import get_ai_boost_service
from optimize.optimizer_service import (
    clear_standby_memory,
    get_current_available_ram_mb,
    get_memory_breakdown,
    get_top_memory_consumers,
    terminate_processes,
    trim_all_working_sets,
)


class OptimizeView(SafeViewMixin, ctk.CTkFrame):
    """Simple, universally usable home screen: PC specs, RAM boost, auto-boost, and background apps."""

    def __init__(self, master, **kwargs):
        theme = get_theme()
        super().__init__(master, fg_color="transparent", **kwargs)
        self._init_safe_view()

        self.ai_service = get_ai_boost_service()
        self._telemetry_stop = threading.Event()
        self._pk_cbs = []
        self._hw_info = None
        self._fps_panel_open = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Two clean states inside the same frame: dashboard & background-app manager
        self.dashboard_frame = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.dashboard_frame.grid(row=0, column=0, sticky="nsew")
        self.dashboard_frame.grid_columnconfigure(0, weight=1)

        self.apps_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.apps_frame.grid_columnconfigure(0, weight=1)
        self.apps_frame.grid_rowconfigure(2, weight=1)

        self._build_dashboard(theme)
        self._build_apps_subview(theme)

        self._start_background_loaders()

    # ── Dashboard UI ────────────────────────────────────────────

    def _build_dashboard(self, theme: dict):
        # Header
        header = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Boost",
            font=get_font(24, "bold"),
            text_color=theme["text_title"],
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            header,
            text="Free memory, enable automatic game boosting, and close heavy background apps.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        # ── Card 1: PC Specs & Quick FPS Estimate ───────────────
        specs_card = ctk.CTkFrame(
            self.dashboard_frame,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        specs_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        specs_card.grid_columnconfigure(0, weight=1)

        specs_top = ctk.CTkFrame(specs_card, fg_color="transparent")
        specs_top.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        specs_top.grid_columnconfigure(0, weight=1)

        self.specs_lbl = ctk.CTkLabel(
            specs_top,
            text="Scanning PC hardware...",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
            justify="left",
        )
        self.specs_lbl.grid(row=0, column=0, sticky="w")

        self.fps_toggle_btn = ctk.CTkButton(
            specs_top,
            text="Estimate FPS",
            width=116,
            height=30,
            corner_radius=8,
            font=get_font(12, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self._toggle_fps_panel,
        )
        self.fps_toggle_btn.grid(row=0, column=1, sticky="e", padx=(12, 0))

        # Expandable compact FPS predictor panel
        self.fps_panel = ctk.CTkFrame(
            specs_card,
            fg_color=theme["bg_card_inner"],
            corner_radius=8,
        )
        self.fps_panel.grid_columnconfigure((0, 1, 2, 3), weight=0)
        self.fps_panel.grid_columnconfigure(4, weight=1)

        self.res_menu = ctk.CTkOptionMenu(
            self.fps_panel,
            values=["1280x720", "1920x1080", "2560x1440", "3840x2160"],
            width=130,
            height=30,
            font=get_font(12, "normal"),
        )
        self.res_menu.set("1920x1080")
        self.res_menu.grid(row=0, column=0, padx=(12, 8), pady=10)

        self.settings_menu = ctk.CTkOptionMenu(
            self.fps_panel,
            values=["Low", "Medium", "High", "Ultra"],
            width=110,
            height=30,
            font=get_font(12, "normal"),
        )
        self.settings_menu.set("High")
        self.settings_menu.grid(row=0, column=1, padx=(0, 8), pady=10)

        self.predict_btn = ctk.CTkButton(
            self.fps_panel,
            text="Calculate",
            width=96,
            height=30,
            corner_radius=8,
            font=get_font(12, "bold"),
            fg_color=theme["action_btn_fg"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["action_btn_text"],
            command=self._run_fps_estimate,
        )
        self.predict_btn.grid(row=0, column=2, padx=(0, 12), pady=10)

        self.fps_result_lbl = ctk.CTkLabel(
            self.fps_panel,
            text="Pick resolution & quality to estimate expected FPS.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
        )
        self.fps_result_lbl.grid(row=0, column=4, sticky="w", padx=(0, 12), pady=10)

        # ── Card 2: Memory & Quick Boost ────────────────────────
        ram_card = ctk.CTkFrame(
            self.dashboard_frame,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        ram_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        ram_card.grid_columnconfigure(0, weight=1)

        ram_top = ctk.CTkFrame(ram_card, fg_color="transparent")
        ram_top.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        ram_top.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            ram_top,
            text="Memory",
            font=get_font(15, "bold"),
            text_color=theme["text_primary"],
        ).grid(row=0, column=0, sticky="w")

        self.hud_ram_val = ctk.CTkLabel(
            ram_top,
            text="Reading...",
            font=get_font(13, "bold"),
            text_color=theme["accent_cyan"],
        )
        self.hud_ram_val.grid(row=0, column=1, sticky="e")

        self.ram_bar = ctk.CTkProgressBar(
            ram_card,
            height=10,
            corner_radius=5,
            fg_color=theme["bg_card_inner"],
            progress_color=theme["accent_primary"],
        )
        self.ram_bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        self.ram_bar.set(0.0)

        ram_bot = ctk.CTkFrame(ram_card, fg_color="transparent")
        ram_bot.grid(row=2, column=0, sticky="ew", padx=16, pady=(2, 14))
        ram_bot.grid_columnconfigure(0, weight=1)

        self.ram_detail_lbl = ctk.CTkLabel(
            ram_bot,
            text="Clears cached standby memory and trims idle background apps.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
        )
        self.ram_detail_lbl.grid(row=0, column=0, sticky="w")

        self.boost_btn = ctk.CTkButton(
            ram_bot,
            text="Free RAM Now",
            width=140,
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            fg_color=theme["action_btn_fg"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["action_btn_text"],
            command=self._on_free_ram_click,
        )
        self.boost_btn.grid(row=0, column=1, sticky="e", padx=(12, 0))

        self.tweak_feed = ctk.CTkLabel(
            ram_card,
            text="",
            font=get_font(11, "normal"),
            text_color=theme["accent_green"],
            anchor="w",
        )
        self.tweak_feed.grid(row=3, column=0, sticky="w", padx=16, pady=(0, 10))

        # ── Row 3: Two simple side-by-side action cards ─────────
        grid_row = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        grid_row.grid(row=3, column=0, sticky="ew")
        grid_row.grid_columnconfigure((0, 1), weight=1)

        # Card 3: Auto Game Boost (Sentinel)
        ai_card = ctk.CTkFrame(
            grid_row,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        ai_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ai_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            ai_card,
            text="Auto Game Boost",
            font=get_font(15, "bold"),
            text_color=theme["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 2))

        ctk.CTkLabel(
            ai_card,
            text="Pick the game you want optimized. Boost activates automatically whenever that game is running.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            wraplength=330,
            justify="left",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 8))

        self.ai_status_lbl = ctk.CTkLabel(
            ai_card,
            text="Status: Off",
            font=get_font(12, "bold"),
            text_color=theme["text_secondary"],
        )
        self.ai_status_lbl.grid(row=2, column=0, sticky="w", padx=16, pady=(0, 8))

        self._running_game_map = {}
        picker_row = ctk.CTkFrame(ai_card, fg_color="transparent")
        picker_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 6))
        picker_row.grid_columnconfigure(0, weight=1)

        self.running_game_menu = ctk.CTkOptionMenu(
            picker_row,
            values=["Select running game..."],
            height=30,
            font=get_font(11, "normal"),
            command=self._on_running_game_selected,
        )
        self.running_game_menu.set("Select running game...")
        self.running_game_menu.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.refresh_games_btn = ctk.CTkButton(
            picker_row,
            text="↻",
            width=32,
            height=30,
            corner_radius=6,
            font=get_font(13, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self._refresh_running_games,
        )
        self.refresh_games_btn.grid(row=0, column=1, padx=(0, 6))

        self.ai_manual_btn = ctk.CTkButton(
            picker_row,
            text="Browse .exe",
            width=88,
            height=30,
            corner_radius=6,
            font=get_font(11, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self._open_manual_exe_dialog,
        )
        self.ai_manual_btn.grid(row=0, column=2)

        saved_exe = self.ai_service.get_status().get("manual_game_exe")
        target_text = f"Target: {os.path.basename(saved_exe)}" if saved_exe else "Target: None selected"
        self.ai_target_lbl = ctk.CTkLabel(
            ai_card,
            text=target_text,
            font=get_font(11, "normal"),
            text_color=theme["accent_cyan"] if saved_exe else theme["text_muted"],
        )
        self.ai_target_lbl.grid(row=4, column=0, sticky="w", padx=16, pady=(0, 10))

        self.ai_action_btn = ctk.CTkButton(
            ai_card,
            text="Turn On Auto Boost",
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            fg_color=theme["action_btn_fg"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["action_btn_text"],
            command=self._toggle_auto_boost,
        )
        self.ai_action_btn.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 16))

        # Card 4: Close Background Apps
        apps_card = ctk.CTkFrame(
            grid_row,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        apps_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        apps_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            apps_card,
            text="Background Apps",
            font=get_font(15, "bold"),
            text_color=theme["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 2))

        ctk.CTkLabel(
            apps_card,
            text="See which apps use the most memory and manually close ones you don't need while playing. System & anti-cheat apps stay protected.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            wraplength=330,
            justify="left",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 12))

        ctk.CTkFrame(apps_card, fg_color="transparent", height=44).grid(row=2, column=0)

        self.manage_apps_btn = ctk.CTkButton(
            apps_card,
            text="Manage Background Apps",
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self.show_process_killer,
        )
        self.manage_apps_btn.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 16))

    # ── Background Apps Subview ─────────────────────────────────

    def _build_apps_subview(self, theme: dict):
        top = ctk.CTkFrame(self.apps_frame, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        top.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(
            top,
            text="← Back",
            width=76,
            height=32,
            corner_radius=8,
            font=get_font(12, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self.show_dashboard,
        ).grid(row=0, column=0, padx=(0, 12))

        ctk.CTkLabel(
            top,
            text="Background Apps",
            font=get_font(20, "bold"),
            text_color=theme["text_title"],
        ).grid(row=0, column=1, sticky="w")

        self.pk_rescan_btn = ctk.CTkButton(
            top,
            text="Refresh",
            width=88,
            height=32,
            corner_radius=8,
            font=get_font(12, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self._pk_load_procs,
        )
        self.pk_rescan_btn.grid(row=0, column=2)

        self.pk_status_lbl = ctk.CTkLabel(
            self.apps_frame,
            text="Select apps you want to close. Protected Windows & anti-cheat processes are excluded.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
        )
        self.pk_status_lbl.grid(row=1, column=0, sticky="ew", pady=(0, 8))

        self.pk_scroll = ctk.CTkScrollableFrame(
            self.apps_frame,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        self.pk_scroll.grid(row=2, column=0, sticky="nsew")
        self.pk_scroll.grid_columnconfigure(0, weight=1)

        footer = ctk.CTkFrame(self.apps_frame, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        footer.grid_columnconfigure(0, weight=1)

        self.pk_summary_lbl = ctk.CTkLabel(
            footer,
            text="0 apps selected · 0 MB",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
        )
        self.pk_summary_lbl.grid(row=0, column=0, sticky="w")

        self.pk_term_btn = ctk.CTkButton(
            footer,
            text="Close Selected",
            width=150,
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            state="disabled",
            fg_color=theme["bg_card_inner"],
            hover_color="#dc2626",
            text_color="#ffffff",
            command=self._pk_do_terminate,
        )
        self.pk_term_btn.grid(row=0, column=1, sticky="e")

    # ── Navigation ──────────────────────────────────────────────

    def show_dashboard(self):
        self.apps_frame.grid_forget()
        self.dashboard_frame.grid(row=0, column=0, sticky="nsew")

    def show_process_killer(self):
        self.dashboard_frame.grid_forget()
        self.apps_frame.grid(row=0, column=0, sticky="nsew")
        self._pk_load_procs()

    # ── Telemetry & Hardware Loaders ────────────────────────────

    def _start_background_loaders(self):
        threading.Thread(target=self._load_hardware_specs, daemon=True).start()
        threading.Thread(target=self._telemetry_loop, daemon=True).start()
        self._refresh_running_games()

    def _load_hardware_specs(self):
        try:
            from services.system_scan import run_system_scan
            info = run_system_scan()
            self._hw_info = info
            self.schedule_ui_callback(0, self._render_hardware_specs, info)
        except Exception:
            self.schedule_ui_callback(0, self._render_hardware_specs, None)

    def _render_hardware_specs(self, info):
        if self._is_destroyed or not self.winfo_exists():
            return
        if not info:
            self.specs_lbl.configure(text="PC specs unavailable right now.")
            return
        cpu = info.get("cpu", {}).get("name", "Unknown CPU")
        gpu = info.get("gpu", {}).get("name", "Unknown GPU")
        ram_gb = info.get("ram", {}).get("total_gb", "?")
        self.specs_lbl.configure(text=f"CPU: {cpu}   ·   GPU: {gpu}   ·   RAM: {ram_gb} GB")

    def _telemetry_loop(self):
        while not self._telemetry_stop.is_set():
            try:
                mb = get_memory_breakdown()
                ai_stat = self.ai_service.get_status()
                self.schedule_ui_callback(0, self._update_hud_display, mb, ai_stat)
            except Exception:
                pass
            if self._telemetry_stop.wait(1.5):
                break

    def _update_hud_display(self, mb: dict, ai_stat: dict):
        if self._is_destroyed or not self.winfo_exists():
            return
        try:
            top = self.winfo_toplevel()
            if getattr(top, "_ui_suspended", False):
                return
        except Exception:
            pass

        theme = get_theme()
        pct = float(mb.get("percent", 0))
        used_gb = mb.get("used_mb", 0) / 1024.0
        total_gb = mb.get("total_mb", 0) / 1024.0
        cached_mb = mb.get("cached_approx_mb", 0)

        try:
            self.hud_ram_val.configure(text=f"{used_gb:.1f} / {total_gb:.1f} GB ({pct:.0f}%)")
            self.ram_bar.set(max(0.0, min(1.0, pct / 100.0)))
            color = theme["accent_crimson"] if pct >= 85 else (theme["accent_amber"] if pct >= 70 else theme["accent_primary"])
            self.ram_bar.configure(progress_color=color)
            if cached_mb > 0:
                self.ram_detail_lbl.configure(text=f"System cache / standby: ~{cached_mb:,.0f} MB")
            else:
                avail_gb = mb.get("available_mb", 0) / 1024.0
                self.ram_detail_lbl.configure(text=f"Available memory: {avail_gb:.1f} GB")

            if self.ai_service.is_running:
                status_text = ai_stat.get("status_msg") or "Watching for games..."
                self.ai_status_lbl.configure(text=f"Status: {status_text}", text_color=theme["accent_green"])
                self.ai_action_btn.configure(
                    text="Turn Off Auto Boost",
                    fg_color=theme["accent_crimson"],
                    hover_color="#dc2626",
                )
            else:
                self.ai_status_lbl.configure(text="Status: Off", text_color=theme["text_secondary"])
                self.ai_action_btn.configure(
                    text="Turn On Auto Boost",
                    fg_color=theme["action_btn_fg"],
                    hover_color=theme["action_btn_hover"],
                )
        except Exception:
            pass

    # ── Quick FPS Estimator ─────────────────────────────────────

    def _toggle_fps_panel(self):
        if self._fps_panel_open:
            self.fps_panel.grid_forget()
            self._fps_panel_open = False
            self.fps_toggle_btn.configure(text="Estimate FPS")
        else:
            self.fps_panel.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))
            self._fps_panel_open = True
            self.fps_toggle_btn.configure(text="Hide Estimator")

    def _run_fps_estimate(self):
        info = self._hw_info
        if not info:
            self.fps_result_lbl.configure(text="Still scanning hardware — try again in a second.")
            return
        try:
            from services.predictor import predict_fps
            gpu_info = info.get("gpu", {})
            cpu_name = info.get("cpu", {}).get("name", "")
            gpu_name = gpu_info.get("name", "")
            ram_gb = int(round(float(info.get("ram", {}).get("total_gb", 16))))
            res = self.res_menu.get()
            quality = self.settings_menu.get()
            pred = predict_fps(
                cpu=cpu_name,
                gpu=gpu_name,
                ram_gb=ram_gb,
                resolution=res,
                settings=quality,
                gpu_vram=gpu_info.get("vram_gb"),
                gpu_bandwidth=gpu_info.get("bandwidth_gbs"),
                gpu_tdp=gpu_info.get("tdp_w"),
            )
            if pred["avg_fps"] is None:
                self.fps_result_lbl.configure(text="No close benchmark match found for this GPU.")
            else:
                conf = pred["confidence"].replace("_", " ")
                self.fps_result_lbl.configure(
                    text=f"Estimated: {pred['avg_fps']} FPS avg ({pred['min_fps']}–{pred['max_fps']}) · {conf} confidence",
                    text_color=get_theme()["accent_green"],
                )
        except Exception as e:
            self.fps_result_lbl.configure(text=f"Could not estimate FPS: {e}", text_color=get_theme()["accent_crimson"])

    # ── Free RAM Action ─────────────────────────────────────────

    def _on_free_ram_click(self):
        theme = get_theme()
        self.boost_btn.configure(state="disabled", text="Working...")
        self.tweak_feed.configure(text="Clearing standby memory and trimming idle apps...", text_color=theme["text_secondary"])
        ram_before = get_current_available_ram_mb()

        def _worker():
            selected_game = self.ai_service._get_manual_game_process()
            exclude_pids = [selected_game["pid"]] if selected_game else []

            if self.ai_service.is_running:
                self.schedule_ui_callback(
                    0,
                    self._on_free_ram_done,
                    {"success": False, "error": "Auto Game Boost is active and managing memory."},
                    {"trimmed": 0},
                    ram_before,
                )
                return

            sb_res = clear_standby_memory()
            tr_res = trim_all_working_sets(exclude_pids=exclude_pids)
            time.sleep(0.35)
            self.schedule_ui_callback(0, self._on_free_ram_done, sb_res, tr_res, ram_before)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_free_ram_done(self, sb_res: dict, tr_res: dict, ram_before: float):
        if self._is_destroyed or not self.winfo_exists():
            return
        theme = get_theme()
        self.boost_btn.configure(state="normal", text="Free RAM Now")
        ram_after = get_current_available_ram_mb()
        freed_mb = max(0.0, ram_after - ram_before)
        trimmed = tr_res.get("trimmed", 0)

        if sb_res.get("success"):
            self.tweak_feed.configure(
                text=f"Freed ~{freed_mb:,.0f} MB (standby cleared, {trimmed} background apps trimmed).",
                text_color=theme["accent_green"],
            )
        else:
            err = sb_res.get("error") or ""
            if "auto game boost" in err.lower():
                self.tweak_feed.configure(text=err, text_color=theme["accent_amber"])
            else:
                hint = " (run as Admin for full standby clear)" if "admin" in err.lower() or "privilege" in err.lower() else ""
                self.tweak_feed.configure(
                    text=f"Trimmed {trimmed} apps (~{freed_mb:,.0f} MB freed){hint}.",
                    text_color=theme["accent_amber"],
                )

    # ── Auto Game Boost (user-chosen game, auto-activates when running) ──

    def _refresh_running_games(self):
        def _scan():
            items = self.ai_service.list_running_game_candidates()
            self.schedule_ui_callback(0, self._render_running_games, items)

        threading.Thread(target=_scan, daemon=True).start()

    def _render_running_games(self, items: list):
        if self._is_destroyed or not self.winfo_exists():
            return
        mapping = {}
        labels = []
        for item in items:
            lbl = f"{item['name']} ({item['memory_mb']:.0f} MB)"
            labels.append(lbl)
            mapping[lbl] = item["exe"]
        self._running_game_map = mapping
        if not labels:
            self.running_game_menu.configure(values=["No running games found"])
            self.running_game_menu.set("No running games found")
        else:
            self.running_game_menu.configure(values=labels)
            self.running_game_menu.set("Select running game...")

    def _on_running_game_selected(self, choice: str):
        exe = self._running_game_map.get(choice)
        if not exe:
            return
        self.ai_service.set_manual_game(exe)
        self.ai_target_lbl.configure(
            text=f"Target: {os.path.basename(exe)}",
            text_color=get_theme()["accent_cyan"],
        )

    def _toggle_auto_boost(self):
        from sentinel.service import SentinelService
        svc = SentinelService.get_instance()
        if self.ai_service.is_running:
            svc.stop()
            return
        if not self.ai_service.get_status().get("manual_game_exe"):
            self.ai_status_lbl.configure(
                text="Select a running game or browse for its .exe first.",
                text_color=get_theme()["accent_amber"],
            )
            return
        svc.start()

    def _open_manual_exe_dialog(self):
        top = None
        prev_topmost = False
        try:
            top = self.winfo_toplevel()
            prev_topmost = bool(top.attributes("-topmost"))
            top.attributes("-topmost", True)
        except Exception:
            pass
        try:
            file_path = ctk.filedialog.askopenfilename(
                title="Select Game Executable",
                filetypes=[("Executable Files", "*.exe"), ("All files", "*.*")],
            )
        finally:
            if top is not None:
                try:
                    top.attributes("-topmost", prev_topmost)
                except Exception:
                    pass
        if self._is_destroyed or not self.winfo_exists():
            return
        if file_path and os.path.isfile(file_path) and file_path.lower().endswith(".exe"):
            self.ai_service.set_manual_game(file_path)
            self.ai_target_lbl.configure(
                text=f"Target: {os.path.basename(file_path)}",
                text_color=get_theme()["accent_cyan"],
            )

    # ── Grouped Background Apps Manager ─────────────────────────

    def _pk_update_selection_summary(self):
        selected = [row for row in self._pk_cbs if row[0].get()]
        app_count = len(selected)
        proc_count = sum(len(row[1]) for row in selected)
        tot_mb = sum(row[3] for row in selected)
        theme = get_theme()
        if app_count == 0:
            self.pk_summary_lbl.configure(text="0 apps selected · 0 MB")
            self.pk_term_btn.configure(state="disabled", text="Close Selected", fg_color=theme["bg_card_inner"])
        else:
            self.pk_summary_lbl.configure(text=f"{app_count} app(s) ({proc_count} processes) · ~{tot_mb:,.0f} MB")
            self.pk_term_btn.configure(state="normal", text=f"Close {proc_count} Process(es)", fg_color=theme["accent_crimson"])

    def _pk_load_procs(self):
        self.pk_rescan_btn.configure(state="disabled")
        for w in self.pk_scroll.winfo_children():
            w.destroy()
        self._pk_cbs.clear()
        self.pk_status_lbl.configure(text="Scanning running apps...")

        def _scan():
            procs = get_top_memory_consumers(30)
            from utils.icon_extractor import get_cached_icon
            for p in procs:
                if p.get("exe"):
                    get_cached_icon(p["exe"])
            self.schedule_ui_callback(0, self._pk_render_procs, procs)

        threading.Thread(target=_scan, daemon=True).start()

    def _pk_render_procs(self, procs: list):
        if self._is_destroyed or not self.winfo_exists():
            return
        for w in self.pk_scroll.winfo_children():
            w.destroy()
        self._pk_cbs.clear()

        theme = get_theme()
        if not procs:
            ctk.CTkLabel(
                self.pk_scroll,
                text="No eligible background apps found.",
                font=get_font(13, "normal"),
                text_color=theme["text_secondary"],
            ).grid(row=0, column=0, pady=30)
            self.pk_rescan_btn.configure(state="normal")
            self._pk_update_selection_summary()
            return

        from utils.icon_extractor import get_cached_icon
        from sentinel.game_detection_config import CAUTION_PROCESSES

        for row_idx, p in enumerate(procs):
            row = ctk.CTkFrame(self.pk_scroll, fg_color=theme["bg_card_inner"], corner_radius=8)
            row.grid(row=row_idx, column=0, padx=10, pady=4, sticky="ew")
            row.grid_columnconfigure(0, weight=1)

            left = ctk.CTkFrame(row, fg_color="transparent")
            left.grid(row=0, column=0, sticky="w")

            pil_icon = get_cached_icon(p.get("exe"))
            if pil_icon:
                icon = ctk.CTkImage(pil_icon, size=(28, 28))
                ctk.CTkLabel(left, text="", image=icon).pack(side="left", padx=(10, 8), pady=8)
            else:
                ctk.CTkFrame(left, width=28, height=28, fg_color="transparent").pack(side="left", padx=(10, 8), pady=8)

            count = len(p["pids"])
            label = f"{p['name']} ({count} instances)" if count > 1 else p["name"]
            cb = ctk.CTkCheckBox(
                left,
                text=label,
                font=get_font(13, "normal"),
                text_color=theme["text_primary"],
                command=self._pk_update_selection_summary,
            )
            cb.pack(side="left", padx=(0, 6), pady=8)

            cls = p.get("classification")
            if cls == "bloat":
                ctk.CTkLabel(row, text="Background", font=get_font(11, "bold"), text_color=theme["accent_crimson"]).grid(row=0, column=1, padx=6)
            elif cls == "heavy":
                ctk.CTkLabel(row, text="High RAM", font=get_font(11, "bold"), text_color=theme["accent_amber"]).grid(row=0, column=1, padx=6)

            if cls == "caution":
                warn = CAUTION_PROCESSES.get(p["name"].lower(), "May affect Windows functionality")
                ctk.CTkLabel(
                    row,
                    text=f"Warning: {warn}",
                    font=get_font(11, "normal"),
                    text_color=theme["accent_amber"],
                ).grid(row=1, column=0, columnspan=3, sticky="w", padx=(46, 10), pady=(0, 8))

            ctk.CTkLabel(
                row,
                text=f"{p['memory_mb']:,.0f} MB",
                font=get_font(12, "bold"),
                text_color=theme["text_primary"],
            ).grid(row=0, column=2, padx=12, pady=8, sticky="e")

            self._pk_cbs.append((cb, p["pids"], p["name"], p["memory_mb"], p["create_times"]))

        self.pk_status_lbl.configure(text=f"Showing top {len(procs)} apps by memory usage. Select any you want to close.")
        self.pk_rescan_btn.configure(state="normal")
        self._pk_update_selection_summary()

    def _pk_do_terminate(self):
        selected = [row for row in self._pk_cbs if row[0].get()]
        if not selected:
            return
        self.pk_term_btn.configure(state="disabled", text="Closing...")
        import psutil
        pids_to_kill = []
        for _, pids, _, _, cts in selected:
            for pid in pids:
                try:
                    if psutil.Process(pid).create_time() == cts.get(pid):
                        pids_to_kill.append(pid)
                except Exception:
                    continue
        ram_before = get_current_available_ram_mb()

        def _kill():
            res = terminate_processes(pids_to_kill)
            time.sleep(0.7)
            self.schedule_ui_callback(0, self._pk_on_kill_done, res, ram_before)

        threading.Thread(target=_kill, daemon=True).start()

    def _pk_on_kill_done(self, res: dict, ram_before: float):
        if self._is_destroyed or not self.winfo_exists():
            return
        freed = max(0.0, get_current_available_ram_mb() - ram_before)
        ok = res.get("success", 0)
        fail = res.get("failed", 0)
        msg = f"Closed {ok} process(es) (~{freed:,.0f} MB freed)."
        if fail:
            msg += f" {fail} could not be closed."
        self.pk_status_lbl.configure(text=msg)
        self._pk_load_procs()

    # ── Lifecycle ───────────────────────────────────────────────

    def refresh(self):
        try:
            mb = get_memory_breakdown()
            self._update_hud_display(mb, self.ai_service.get_status())
        except Exception:
            pass

    def apply_theme(self, is_cyber: bool = False):
        pass

    def destroy(self):
        self._telemetry_stop.set()
        super().destroy()
