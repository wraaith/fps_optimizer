from __future__ import annotations
from ui.safe_view import SafeViewMixin
# desktop-app/app/ui/history_view.py

"""
History View — Telemetry Archive & Live Gameplay FPS Boost Log.
Displays recorded gameplay sessions, FPS gains, 1% low frame pacing,
and memory optimization metrics. Supports Cyber Mode & Performance Mode.
"""


from typing import Any, Dict
import tkinter.messagebox as mb
from tkinter import filedialog

import customtkinter as ctk

from services.benchmark_logger import get_history_service
from ui.theme_manager import get_font, get_theme, is_cyber_mode


class HistoryView(SafeViewMixin, ctk.CTkFrame):
    """Rich telemetry dashboard displaying historical gameplay FPS boost records."""

    def __init__(self, parent, **kwargs) -> None:
        theme = get_theme()
        super().__init__(parent, fg_color=theme["bg_main"], **kwargs)

        self._init_safe_view()
        self.history_service = get_history_service()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # ── Header ───────────────────────────────────────────────
        self.header_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.header_frame.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 10))
        self.header_frame.grid_columnconfigure(0, weight=1)

        self.title_label = ctk.CTkLabel(
            self.header_frame,
            text="History",
            font=get_font(24, "bold"),
            text_color=theme["text_title"],
            anchor="w",
        )
        self.title_label.grid(row=0, column=0, sticky="w")

        self.subtitle_label = ctk.CTkLabel(
            self.header_frame,
            text="Recorded game sessions, FPS results, and memory freed.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
        )
        self.subtitle_label.grid(row=1, column=0, sticky="w", pady=(2, 0))

        # Auto-boost logging indicator
        self.sentinel_pill_frame = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        self.sentinel_pill_frame.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        is_sentinel_on = self.history_service.is_sentinel_running()
        self.sentinel_status_badge = ctk.CTkLabel(
            self.sentinel_pill_frame,
            text="Auto Boost is recording sessions" if is_sentinel_on
            else "Auto Boost is off (turn it on in Boost to record sessions)",
            font=get_font(11, "bold"),
            fg_color="#14532d" if is_sentinel_on else theme["bg_card_inner"],
            text_color="#86efac" if is_sentinel_on else theme["text_secondary"],
            corner_radius=6,
            padx=10,
            pady=3,
        )
        self.sentinel_status_badge.pack(side="left")

        # ── Actions Bar ──────────────────────────────────────────
        self.actions_frame = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        self.actions_frame.grid(row=0, column=1, rowspan=2, sticky="e")

        self.export_btn = ctk.CTkButton(
            self.actions_frame,
            text="Export CSV",
            font=get_font(12, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            height=32,
            width=92,
            corner_radius=8,
            command=self._on_export_csv,
        )
        self.export_btn.pack(side="left", padx=(0, 8))

        self.clear_btn = ctk.CTkButton(
            self.actions_frame,
            text="Clear",
            font=get_font(12, "bold"),
            fg_color="#450a0a",
            hover_color="#7f1d1d",
            text_color="#fca5a5",
            height=32,
            width=72,
            corner_radius=8,
            command=self._on_clear_history,
        )
        self.clear_btn.pack(side="left")

        # ── KPI Summary Cards Grid ───────────────────────────────
        self.kpi_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.kpi_frame.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))
        for col in range(4):
            self.kpi_frame.grid_columnconfigure(col, weight=1)

        self._kpi_cards = {}
        self._build_kpi_cards()

        # ── Sessions Feed Frame ──────────────────────────────────
        self.feed_container = ctk.CTkScrollableFrame(
            self,
            fg_color=theme["bg_card"],
            corner_radius=12 if is_cyber_mode() else 8,
            border_width=1 if is_cyber_mode() else 0,
            border_color=theme.get("border_card", "#1e1e1e"),
        )
        self.feed_container.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 15))
        self.feed_container.grid_columnconfigure(0, weight=1)

        self.refresh()

    def _build_kpi_cards(self) -> None:
        theme = get_theme()
        is_cyber = is_cyber_mode()

        kpi_defs = [
            ("sessions", "TOTAL SESSIONS", "0", theme["text_primary"]),
            ("avg_boost", "AVG FPS GAIN", "+0.0%", "#00ff9f" if is_cyber else "#00ff00"),
            ("low_1pct", "1% LOW STABILITY", "--", "#38bdf8" if is_cyber else "#4fc3f7"),
            ("ram_freed", "TOTAL RAM FREED", "0 MB", "#c084fc" if is_cyber else "#d1c4e9"),
        ]

        for col, (key, label_text, default_val, text_col) in enumerate(kpi_defs):
            card = ctk.CTkFrame(
                self.kpi_frame,
                fg_color=theme["bg_card"],
                corner_radius=10 if is_cyber else 6,
                border_width=1 if is_cyber else 0,
                border_color=theme.get("border_card", "#1e1e1e"),
            )
            card.grid(row=0, column=col, padx=(0 if col == 0 else 6, 0 if col == 3 else 6), sticky="nsew")
            card.grid_columnconfigure(0, weight=1)

            lbl = ctk.CTkLabel(
                card,
                text=label_text,
                font=get_font(10, "bold"),
                text_color=theme["text_secondary"],
            )
            lbl.grid(row=0, column=0, padx=12, pady=(10, 2), sticky="w")

            val = ctk.CTkLabel(
                card,
                text=default_val,
                font=get_font(18, "bold", is_stat=True),
                text_color=text_col,
            )
            val.grid(row=1, column=0, padx=12, pady=(0, 10), sticky="w")

            self._kpi_cards[key] = {"card": card, "label": lbl, "val": val}

    def refresh(self) -> None:
        """Reload all metrics and session cards from history."""
        if not self.winfo_exists():
            return

        theme = get_theme()
        is_cyber = is_cyber_mode()
        metrics = self.history_service.get_summary_metrics()
        sessions = self.history_service.get_all_sessions()

        # Update KPI cards honestly
        self._kpi_cards["sessions"]["val"].configure(text=f"{metrics['total_sessions']}")
        if metrics["avg_boost_pct"] != 0.0:
            sign = "+" if metrics["avg_boost_pct"] > 0 else ""
            boost_str = f"{sign}{metrics['avg_boost_pct']}%"
            if metrics["avg_boost_fps"] != 0.0:
                fsign = "+" if metrics["avg_boost_fps"] > 0 else ""
                boost_str += f" ({fsign}{metrics['avg_boost_fps']:.0f} FPS)"
        else:
            boost_str = "--"
        self._kpi_cards["avg_boost"]["val"].configure(text=boost_str)

        low_str = f"{metrics['avg_1pct_low']:.0f} FPS Avg" if metrics["avg_1pct_low"] > 0 else "--"
        self._kpi_cards["low_1pct"]["val"].configure(text=low_str)

        ram_freed_val = metrics["total_ram_freed_mb"]
        ram_str = f"{ram_freed_val / 1024.0:.1f} GB" if ram_freed_val >= 1024 else f"{ram_freed_val:,.0f} MB"
        self._kpi_cards["ram_freed"]["val"].configure(text=ram_str)

        # Update Auto Game Boost badge consistently with __init__
        is_sentinel_on = self.history_service.is_sentinel_running()
        if is_sentinel_on:
            self.sentinel_status_badge.configure(
                text="Auto Boost is recording sessions",
                fg_color="#14532d",
                text_color="#86efac",
            )
        else:
            self.sentinel_status_badge.configure(
                text="Auto Boost is off (turn it on in Boost to record sessions)",
                fg_color=theme["bg_card_inner"],
                text_color=theme["text_secondary"],
            )

        for widget in self.feed_container.winfo_children():
            widget.destroy()

        if not sessions:
            self._render_empty_state()
            return

        for idx, s in enumerate(sessions):
            try:
                self._render_session_card(idx, s)
            except Exception:
                pass

    def _render_empty_state(self) -> None:
        theme = get_theme()
        frame = ctk.CTkFrame(self.feed_container, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=20, pady=40)

        ctk.CTkLabel(frame, text="No game sessions yet", font=get_font(16, "bold"), text_color=theme["text_title"]).pack(pady=(10, 6))
        ctk.CTkLabel(
            frame,
            text="Turn on Auto Game Boost in the Boost tab before playing.\nYour FPS averages, 1% lows, and memory freed will appear here automatically.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            justify="center",
        ).pack(pady=(0, 12))

    def _render_session_card(self, idx: int, session: Dict[str, Any]) -> None:
        theme = get_theme()
        card = ctk.CTkFrame(
            self.feed_container,
            fg_color=theme["bg_card_inner"],
            corner_radius=8,
            border_width=1,
            border_color=theme["border_card"],
        )
        card.pack(fill="x", padx=10, pady=(0, 10))
        card.grid_columnconfigure(0, weight=1)

        header_row = ctk.CTkFrame(card, fg_color="transparent")
        header_row.pack(fill="x", padx=14, pady=(12, 6))
        header_row.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header_row,
            text=session.get("game_name", "Unknown Game"),
            font=get_font(15, "bold"),
            text_color=theme["text_title"],
        ).grid(row=0, column=0, sticky="w")

        duration_min = float(session.get("duration_minutes") or 0.0)
        ctk.CTkLabel(
            header_row,
            text=f"{session.get('start_time', '')}  ·  {duration_min:.1f} min",
            font=get_font(11, "normal"),
            text_color=theme["text_secondary"],
        ).grid(row=0, column=1, sticky="e")

        stats_row = ctk.CTkFrame(card, fg_color="transparent")
        stats_row.pack(fill="x", padx=14, pady=(0, 8))
        stats_row.grid_columnconfigure(1, weight=1)

        baseline = session.get("baseline_fps")
        boosted = session.get("avg_fps")
        gain_fps = session.get("fps_gain")
        gain_pct = session.get("fps_gain_pct")
        low_1pct = session.get("low_1pct_fps")
        peak_fps = session.get("peak_fps")
        ram_freed = float(session.get("ram_freed_mb") or 0.0)
        est_tag = " (estimated)" if session.get("is_estimated") else ""

        base_str = f"{float(baseline):.0f} FPS" if baseline is not None else "--"
        avg_str = f"{float(boosted):.0f} FPS{est_tag}" if boosted is not None else "No FPS samples"
        ctk.CTkLabel(
            stats_row,
            text=f"Baseline: {base_str}  →  Avg: {avg_str}",
            font=get_font(13, "bold"),
            text_color=theme["text_primary"],
        ).grid(row=0, column=0, sticky="w")

        if gain_fps is not None and gain_pct is not None:
            g_f = float(gain_fps)
            g_p = float(gain_pct)
            sign = "+" if g_f >= 0 else ""
            bg = "#14532d" if g_f > 0 else ("#450a0a" if g_f < 0 else theme["bg_glass"])
            fg = "#86efac" if g_f > 0 else ("#fca5a5" if g_f < 0 else theme["text_secondary"])
            ctk.CTkLabel(
                stats_row,
                text=f"  {sign}{g_f:.0f} FPS ({sign}{g_p:.1f}%)  ",
                font=get_font(12, "bold"),
                fg_color=bg,
                text_color=fg,
                corner_radius=6,
            ).grid(row=0, column=1, sticky="e")

        sub_row = ctk.CTkFrame(card, fg_color="transparent")
        sub_row.pack(fill="x", padx=14, pady=(0, 8))
        sub_row.grid_columnconfigure((0, 1, 2, 3), weight=1)

        low_text = f"{float(low_1pct):.0f} FPS" if low_1pct is not None else "--"
        peak_text = f"{float(peak_fps):.0f} FPS" if peak_fps is not None else "--"
        stab_text = session.get("stability_score") or "--"
        sub_stats = [
            f"1% Low: {low_text}",
            f"Peak: {peak_text}",
            f"Pacing: {stab_text}",
            f"RAM freed: {ram_freed:,.0f} MB",
        ]
        for c_idx, sub_text in enumerate(sub_stats):
            ctk.CTkLabel(
                sub_row,
                text=sub_text,
                font=get_font(11, "normal"),
                text_color=theme["text_secondary"],
                anchor="w",
            ).grid(row=0, column=c_idx, sticky="w", padx=(0, 6))

        actions = session.get("actions_taken") or []
        if actions:
            tags_row = ctk.CTkFrame(card, fg_color="transparent")
            tags_row.pack(fill="x", padx=14, pady=(0, 10))
            for action in actions[:3]:
                ctk.CTkLabel(
                    tags_row,
                    text=action,
                    font=get_font(10, "normal"),
                    fg_color=theme["bg_glass"],
                    text_color=theme["text_secondary"],
                    corner_radius=4,
                    padx=6,
                    pady=2,
                ).pack(side="left", padx=(0, 6))

    def _on_clear_history(self) -> None:
        if mb.askyesno("Clear History", "Are you sure you want to clear all recorded gameplay sessions?"):
            self.history_service.clear_history()
            self.refresh()

    def _on_export_csv(self) -> None:
        if not self.history_service.get_all_sessions():
            mb.showinfo("Nothing to Export", "No gameplay sessions recorded yet.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")],
            initialfile="fps_boost_history.csv",
        )
        if path:
            ok = self.history_service.export_csv(path)
            if ok:
                mb.showinfo("Export Successful", f"Gameplay history exported to:\n{path}")
            else:
                mb.showerror("Export Failed", "Failed to export session history.")

    def apply_theme(self, is_cyber: bool = False) -> None:
        pass