import threading
import tkinter as tk
import customtkinter as ctk

from ui.safe_view import SafeViewMixin
from ui.theme_manager import get_theme, get_font, on_theme_changed, remove_theme_listener
from network_stabilizer import NetworkStabilizerFeature
from network_stabilizer.constants import DNS_PRESETS


class StatCard(ctk.CTkFrame):
    """Compact key-value status card safe to update after destruction."""

    def __init__(self, parent, title: str, value: str = "--", subtext: str = "", icon: str = "", **kwargs):
        theme = get_theme()
        super().__init__(
            parent,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
            **kwargs,
        )
        self._is_destroyed = False
        label_text = f"{icon} {title}".strip() if icon else title
        ctk.CTkLabel(
            self,
            text=label_text,
            font=get_font(11, "bold"),
            text_color=theme["text_secondary"],
        ).pack(anchor="w", padx=14, pady=(12, 2))

        self.val_lbl = ctk.CTkLabel(
            self,
            text=value,
            font=get_font(18, "bold"),
            text_color=theme["text_primary"],
        )
        self.val_lbl.pack(anchor="w", padx=14)

        self.sub_lbl = ctk.CTkLabel(
            self,
            text=subtext,
            font=get_font(11, "normal"),
            text_color=theme["text_muted"],
        )
        self.sub_lbl.pack(anchor="w", padx=14, pady=(0, 12))

    def update_val(self, value: str, subtext: str = "", color: str = None):
        if self._is_destroyed:
            return
        try:
            if not self.winfo_exists():
                return
            self.val_lbl.configure(text=value, text_color=color or get_theme()["text_primary"])
            self.sub_lbl.configure(text=subtext)
        except tk.TclError:
            pass

    def destroy(self):
        self._is_destroyed = True
        super().destroy()


class NetworkView(SafeViewMixin, ctk.CTkFrame):
    """Clean 2-tab Network view: Overview & Ping, and Tweaks & Restore."""

    def __init__(self, master, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self._init_safe_view()

        self.feature = NetworkStabilizerFeature()
        self._ping_cancel_event = None
        self.tab_keys = ["overview", "tweaks"]
        self.tab_labels = {
            "overview": "Overview & Ping",
            "tweaks": "Tweaks & Restore",
        }
        self._tabs = {}
        self._tab_btns = {}

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_tabs()
        self.switch_tab("overview")
        self._refresh_overview()
        self._sync_tweak_states()
        on_theme_changed(self.apply_theme)

    def _build_header(self):
        theme = get_theme()
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(hdr, text="Network", font=get_font(24, "bold"), text_color=theme["text_title"]).pack(anchor="w")
        ctk.CTkLabel(
            hdr,
            text="Check ping stability, apply safe reversible Windows tweaks, or restore defaults.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
        ).pack(anchor="w", pady=(2, 0))

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        for key in self.tab_keys:
            btn = ctk.CTkButton(
                bar,
                text=self.tab_labels[key],
                height=34,
                corner_radius=8,
                font=get_font(12, "bold"),
                fg_color="transparent",
                hover_color=theme["bg_card_inner"],
                text_color=theme["text_secondary"],
                command=lambda k=key: self.switch_tab(k),
            )
            btn.pack(side="left", padx=(0, 8))
            self._tab_btns[key] = btn

    def _build_tabs(self):
        self._tabs["overview"] = self._build_overview_tab()
        self._tabs["tweaks"] = self._build_tweaks_tab()

    def switch_tab(self, tab_key: str):
        if self._is_destroyed or tab_key not in self._tabs:
            return
        theme = get_theme()
        for k, frame in self._tabs.items():
            if k == tab_key:
                frame.grid(row=2, column=0, sticky="nsew")
                self._tab_btns[k].configure(
                    fg_color=theme["nav_btn_active_fg"],
                    text_color=theme["nav_btn_active_text"],
                    border_width=1,
                    border_color=theme["nav_btn_active_border"],
                )
            else:
                frame.grid_forget()
                self._tab_btns[k].configure(
                    fg_color="transparent",
                    text_color=theme["text_secondary"],
                    border_width=0,
                )
        if tab_key == "tweaks":
            self._sync_tweak_states()

    # ── Tab 1: Overview & Ping ──────────────────────────────────

    def _build_overview_tab(self) -> ctk.CTkScrollableFrame:
        theme = get_theme()
        tab = ctk.CTkScrollableFrame(self, fg_color="transparent")
        tab.grid_columnconfigure((0, 1, 2), weight=1)

        self.card_conn = StatCard(tab, "Connection", "Checking...", "")
        self.card_conn.grid(row=0, column=0, sticky="ew", padx=(0, 6), pady=(0, 12))

        self.card_ping = StatCard(tab, "Ping (1.1.1.1)", "--", "Press Test Ping")
        self.card_ping.grid(row=0, column=1, sticky="ew", padx=6, pady=(0, 12))

        self.card_loss = StatCard(tab, "Jitter / Loss", "--", "Waiting")
        self.card_loss.grid(row=0, column=2, sticky="ew", padx=(6, 0), pady=(0, 12))

        box = ctk.CTkFrame(
            tab,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        box.grid(row=1, column=0, columnspan=3, sticky="ew")
        box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(box, text="Quick Connection Test", font=get_font(15, "bold"), text_color=theme["text_primary"]).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2)
        )
        self.ping_status_lbl = ctk.CTkLabel(
            box,
            text="Pings Cloudflare DNS (1.1.1.1) to check latency, jitter, and packet loss.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
        )
        self.ping_status_lbl.grid(row=1, column=0, sticky="w", padx=16, pady=(0, 12))

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 16))

        self.ping_btn = ctk.CTkButton(
            btn_row,
            text="Test Ping",
            width=130,
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            fg_color=theme["action_btn_fg"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["action_btn_text"],
            command=self._run_ping_test,
        )
        self.ping_btn.pack(side="left")

        self.net_info_lbl = ctk.CTkLabel(
            btn_row,
            text="",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
        )
        self.net_info_lbl.pack(side="left", padx=14)
        return tab

    def _refresh_overview(self):
        def _worker():
            conn = self.feature.tweaks.detect_connection_type()
            dns = self.feature.tweaks.capture_dns_settings()
            gw = self.feature.diagnostics.get_default_gateway()
            self.schedule_ui_callback(0, self._render_overview, conn, dns, gw)

        threading.Thread(target=_worker, daemon=True).start()

    def _render_overview(self, conn: dict, dns: dict, gw: str):
        if self._is_destroyed or not self.winfo_exists():
            return
        self.card_conn.update_val(conn.get("name", "Unknown"), conn.get("type", ""))
        if dns.get("success"):
            servers = ", ".join(dns.get("servers", [])) or "Automatic"
            dns_text = f"{servers} ({dns.get('mode', 'auto')})"
        else:
            dns_text = "Unavailable"
        self.net_info_lbl.configure(text=f"Gateway: {gw or 'N/A'}   ·   DNS: {dns_text}")

    def _run_ping_test(self):
        self.ping_btn.configure(state="disabled", text="Testing...")
        self.ping_status_lbl.configure(text="Running ping probe (6 packets)...", text_color=get_theme()["text_secondary"])
        cancel_ev = threading.Event()
        self._ping_cancel_event = cancel_ev

        def _worker():
            res = self.feature.diagnostics.ping_target_bounded(
                "1.1.1.1", probe_count=6, timeout_sec=1.2, cancel_event=cancel_ev
            )
            self.schedule_ui_callback(0, self._on_ping_done, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ping_done(self, res: dict):
        if self._is_destroyed or not self.winfo_exists():
            return
        theme = get_theme()
        self.ping_btn.configure(state="normal", text="Test Ping")
        loss = float(res.get("loss_pct", 100.0))
        avg = float(res.get("avg_ms", 0.0))
        jitter = float(res.get("adjacent_jitter_ms", 0.0))

        if loss >= 100.0:
            self.card_ping.update_val("Timeout", "No reply from 1.1.1.1", theme["accent_crimson"])
            self.card_loss.update_val("100% loss", "Check internet", theme["accent_crimson"])
            self.ping_status_lbl.configure(text="Could not reach 1.1.1.1 (ICMP may be blocked or offline).", text_color=theme["accent_amber"])
            return

        if avg < 45 and loss == 0 and jitter < 10:
            color = theme["accent_green"]
            verdict = "Great for online gaming."
        elif loss < 2 and avg < 90:
            color = theme["accent_amber"]
            verdict = "Usable, though slight latency or jitter spikes."
        else:
            color = theme["accent_crimson"]
            verdict = "High latency or packet loss — consider wired Ethernet."

        self.card_ping.update_val(f"{avg:.0f} ms", f"p95: {res.get('p95_ms', 0):.0f} ms", color)
        self.card_loss.update_val(f"{jitter:.1f} ms", f"{loss:.1f}% packet loss", color)
        self.ping_status_lbl.configure(text=verdict, text_color=color)

    # ── Tab 2: Tweaks & Restore (combined) ──────────────────────

    def _build_tweaks_tab(self) -> ctk.CTkScrollableFrame:
        theme = get_theme()
        tab = ctk.CTkScrollableFrame(self, fg_color="transparent")
        tab.grid_columnconfigure(0, weight=1)

        # Safe bundle + Restore together
        safe_card = ctk.CTkFrame(
            tab,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        safe_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        safe_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(safe_card, text="Safe Tweaks & Restore", font=get_font(15, "bold"), text_color=theme["text_primary"]).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2)
        )
        ctk.CTkLabel(
            safe_card,
            text="Flushes DNS cache, turns off Xbox GameDVR background capture, and enables the High Performance power plan. Buttons lock automatically once applied or restored.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            wraplength=680,
            justify="left",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 12))

        btns = ctk.CTkFrame(safe_card, fg_color="transparent")
        btns.grid(row=2, column=0, sticky="w", padx=16, pady=(0, 12))

        self.apply_safe_btn = ctk.CTkButton(
            btns,
            text="Apply Safe Tweaks",
            width=165,
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            fg_color=theme["accent_green"],
            hover_color="#16a34a",
            text_color="#052e16",
            command=self._apply_safe_tweaks,
        )
        self.apply_safe_btn.pack(side="left", padx=(0, 10))

        self.restore_btn = ctk.CTkButton(
            btns,
            text="Nothing to Restore",
            width=190,
            height=36,
            corner_radius=8,
            font=get_font(13, "bold"),
            state="disabled",
            fg_color=theme["bg_card_inner"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["text_muted"],
            command=self._do_restore,
        )
        self.restore_btn.pack(side="left", padx=(0, 10))

        self.flush_dns_btn = ctk.CTkButton(
            btns,
            text="Flush DNS Only",
            width=128,
            height=36,
            corner_radius=8,
            font=get_font(12, "bold"),
            fg_color=theme["bg_card_inner"],
            hover_color=theme["bg_glass"],
            text_color=theme["text_primary"],
            command=self._flush_dns,
        )
        self.flush_dns_btn.pack(side="left")

        self.tweaks_status_lbl = ctk.CTkLabel(
            safe_card,
            text="",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
            anchor="w",
        )
        self.tweaks_status_lbl.grid(row=3, column=0, sticky="w", padx=16, pady=(0, 12))

        # DNS switcher card
        dns_card = ctk.CTkFrame(
            tab,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        dns_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        dns_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(dns_card, text="DNS Server", font=get_font(15, "bold"), text_color=theme["text_primary"]).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2)
        )
        ctk.CTkLabel(
            dns_card,
            text="Switch to a fast public DNS or reset back to your router's automatic DHCP setting.",
            font=get_font(12, "normal"),
            text_color=theme["text_secondary"],
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 10))

        dns_row = ctk.CTkFrame(dns_card, fg_color="transparent")
        dns_row.grid(row=2, column=0, sticky="w", padx=16, pady=(0, 14))

        options = ["Automatic (DHCP)"] + [k for k in DNS_PRESETS.keys() if k != "Automatic (DHCP)"]
        self.dns_menu = ctk.CTkOptionMenu(dns_row, values=options, width=210, height=34, font=get_font(12, "normal"))
        self.dns_menu.set("Automatic (DHCP)")
        self.dns_menu.pack(side="left", padx=(0, 10))

        self.apply_dns_btn = ctk.CTkButton(
            dns_row,
            text="Apply DNS",
            width=110,
            height=34,
            corner_radius=8,
            font=get_font(12, "bold"),
            fg_color=theme["action_btn_fg"],
            hover_color=theme["action_btn_hover"],
            text_color=theme["action_btn_text"],
            command=self._apply_dns,
        )
        self.apply_dns_btn.pack(side="left")

        # Applied changes log card
        log_card = ctk.CTkFrame(
            tab,
            fg_color=theme["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=theme["border_card"],
        )
        log_card.grid(row=2, column=0, sticky="ew")
        log_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(log_card, text="Change History", font=get_font(13, "bold"), text_color=theme["text_primary"]).grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 6)
        )
        self.log_box = ctk.CTkTextbox(
            log_card,
            height=150,
            fg_color=theme["bg_card_inner"],
            text_color=theme["text_primary"],
            font=get_font(11, "normal"),
        )
        self.log_box.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 14))
        return tab

    def _set_all_buttons_busy(self):
        for btn in (self.apply_safe_btn, self.restore_btn, self.flush_dns_btn, self.apply_dns_btn):
            try:
                btn.configure(state="disabled")
            except Exception:
                pass

    def _sync_tweak_states(self):
        """Drive Apply & Restore button states directly from the persisted change ledger."""
        if self._is_destroyed or not self.winfo_exists():
            return
        theme = get_theme()
        active = self.feature.snapshots.load_applied_changes()
        safe_applied = any(c.get("category") in ("game_dvr", "power_plan") for c in active)
        has_active = len(active) > 0

        if safe_applied:
            self.apply_safe_btn.configure(
                state="disabled",
                text="Applied ✓",
                fg_color="#14532d",
                text_color="#86efac",
            )
        else:
            self.apply_safe_btn.configure(
                state="normal",
                text="Apply Safe Tweaks",
                fg_color=theme["accent_green"],
                text_color="#052e16",
            )

        if has_active:
            self.restore_btn.configure(
                state="normal",
                text="Restore Previous Settings",
                fg_color=theme["action_btn_fg"],
                text_color=theme["action_btn_text"],
            )
        else:
            self.restore_btn.configure(
                state="disabled",
                text="Nothing to Restore",
                fg_color=theme["bg_card_inner"],
                text_color=theme["text_muted"],
            )

        self.flush_dns_btn.configure(state="normal")
        self.apply_dns_btn.configure(state="normal")
        self._refresh_change_log()

    def _refresh_change_log(self):
        if self._is_destroyed or not self.winfo_exists():
            return
        changes = self.feature.snapshots.get_change_log()
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        if not changes:
            self.log_box.insert("end", "No network or system changes recorded yet.\n")
        else:
            for c in reversed(changes):
                label = c.get("setting") or c.get("setting_name") or c.get("category", "Setting")
                self.log_box.insert("end", f"[{c.get('status', '?')}] {label} ({c.get('target', '')})\n")
        self.log_box.configure(state="disabled")

    def _apply_safe_tweaks(self):
        self._set_all_buttons_busy()
        self.apply_safe_btn.configure(text="Applying...")
        self.tweaks_status_lbl.configure(text="Applying safe tweaks...", text_color=get_theme()["text_secondary"])

        def _worker():
            res = self.feature.apply_safe_optimization()
            self.schedule_ui_callback(0, self._on_action_done, res.get("success", False), res.get("message", "Done."))

        threading.Thread(target=_worker, daemon=True).start()

    def _flush_dns(self):
        self._set_all_buttons_busy()

        def _worker():
            res = self.feature.tweaks.flush_dns()
            msg = "DNS cache flushed." if res.get("success") else f"Failed: {res.get('error', 'run as Admin')}"
            self.schedule_ui_callback(0, self._on_action_done, res.get("success", False), msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_dns(self):
        choice = self.dns_menu.get()
        self._set_all_buttons_busy()
        self.tweaks_status_lbl.configure(text=f"Applying DNS: {choice}...", text_color=get_theme()["text_secondary"])

        def _worker():
            if choice == "Automatic (DHCP)":
                res = self.feature.tweaks.revert_dns_to_dhcp()
            else:
                preset = DNS_PRESETS.get(choice, {})
                primary = preset.get("primary") if isinstance(preset, dict) else (preset[0] if preset else None)
                secondary = preset.get("secondary") if isinstance(preset, dict) else (preset[1] if len(preset) > 1 else None)
                if not primary:
                    self.schedule_ui_callback(0, self._on_action_done, False, "Invalid DNS preset.")
                    return
                res = self.feature.tweaks.apply_dns_servers(primary, secondary, provider_name=choice)
            ok = bool(res.get("success", False))
            msg = f"DNS updated to {choice}." if ok else f"Failed: {res.get('error', 'run as Admin')}"
            self.schedule_ui_callback(0, self._on_action_done, ok, msg)
            self._refresh_overview()

        threading.Thread(target=_worker, daemon=True).start()

    def _do_restore(self):
        self._set_all_buttons_busy()
        self.restore_btn.configure(text="Restoring...")
        self.tweaks_status_lbl.configure(text="Restoring previous settings...", text_color=get_theme()["text_secondary"])

        def _worker():
            res = self.feature.restore_previous_state()
            ok = bool(res.get("success", True))
            msg = res.get("message") or ("Settings restored to default." if ok else "Some settings could not be restored (run as Admin).")
            self.schedule_ui_callback(0, self._on_action_done, ok, msg)
            self._refresh_overview()

        threading.Thread(target=_worker, daemon=True).start()

    def _on_action_done(self, ok: bool, msg: str):
        if self._is_destroyed or not self.winfo_exists():
            return
        theme = get_theme()
        self.tweaks_status_lbl.configure(text=msg, text_color=theme["accent_green"] if ok else theme["accent_amber"])
        self._sync_tweak_states()

    def apply_theme(self, is_cyber: bool = False):
        pass

    def destroy(self):
        if self._ping_cancel_event is not None:
            self._ping_cancel_event.set()
        remove_theme_listener(self.apply_theme)
        try:
            self.feature.cancel_active_diagnostics()
        except Exception:
            pass
        # Call super().destroy() BEFORE setting _is_destroyed so SafeViewMixin.destroy() doesn't short-circuit
        super().destroy()
        self._is_destroyed = True
