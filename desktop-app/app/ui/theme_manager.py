# desktop-app/app/ui/theme_manager.py

"""
Theme Manager — single clean, modern dark palette for universal readability.

Keeps legacy compatibility helpers (``is_cyber_mode``, ``set_cyber_mode``,
``PERFORMANCE_THEME``, ``CYBER_THEME``) so existing callers and tests keep
working without branching on multiple themes.
"""

from typing import Callable, Dict, List, Any
import customtkinter as ctk

_listeners: List[Callable[[bool], None]] = []

# ── Unified Dark Palette ─────────────────────────────────────────────

DARK_THEME: Dict[str, Any] = {
    "name": "dark",
    "is_cyber": False,
    # Backgrounds
    "bg_root": "#0d1117",
    "bg_sidebar": "#111620",
    "bg_main": "#0d1117",
    "bg_card": "#151b26",
    "bg_card_inner": "#1c2433",
    "bg_glass": "#222c3e",
    # Borders & geometry
    "border_card": "#263144",
    "border_glow": "#3b82f6",
    "border_purple": "#263144",
    "border_pink": "#263144",
    "border_green": "#263144",
    "border_amber": "#263144",
    "border_width": 1,
    "corner_radius": 10,
    # Text
    "text_title": "#f8fafc",
    "text_primary": "#e2e8f0",
    "text_secondary": "#94a3b8",
    "text_muted": "#64748b",
    # Accents
    "accent_primary": "#3b82f6",
    "accent_hover": "#2563eb",
    "accent_text": "#ffffff",
    "accent_cyan": "#38bdf8",
    "accent_purple": "#818cf8",
    "accent_green": "#22c55e",
    "accent_amber": "#f59e0b",
    "accent_crimson": "#ef4444",
    # Buttons
    "nav_btn_fg": "transparent",
    "nav_btn_hover": "#1c2433",
    "nav_btn_text": "#cbd5e1",
    "nav_btn_active_fg": "#1e293b",
    "nav_btn_active_text": "#ffffff",
    "nav_btn_active_border": "#3b82f6",
    "action_btn_fg": "#3b82f6",
    "action_btn_hover": "#2563eb",
    "action_btn_text": "#ffffff",
    # Typography
    "font_family": "Segoe UI",
    "font_family_stat": "Segoe UI",
}

# Compatibility aliases
PERFORMANCE_THEME: Dict[str, Any] = DARK_THEME
CYBER_THEME: Dict[str, Any] = DARK_THEME

_font_cache: Dict[tuple, ctk.CTkFont] = {}


def is_cyber_mode() -> bool:
    """Always False — app now uses a single clean dark theme."""
    return False


def set_cyber_mode(enabled: bool) -> None:
    """Compatibility no-op that still notifies listeners cleanly if invoked."""
    _notify_listeners()


def get_theme() -> Dict[str, Any]:
    """Return the active theme dictionary."""
    return DARK_THEME


def get_font(size: int = 14, weight: str = "bold", is_stat: bool = False) -> ctk.CTkFont:
    """Return a cached CTkFont using Segoe UI."""
    family = DARK_THEME["font_family_stat"] if is_stat else DARK_THEME["font_family"]
    key = (family, size, weight)
    if key not in _font_cache:
        _font_cache[key] = ctk.CTkFont(family=family, size=size, weight=weight)
    return _font_cache[key]


def on_theme_changed(listener: Callable[[bool], None]) -> None:
    """Register a callback for theme change notifications."""
    if listener not in _listeners:
        _listeners.append(listener)


def remove_theme_listener(listener: Callable[[bool], None]) -> None:
    """Unregister a theme listener callback."""
    if listener in _listeners:
        _listeners.remove(listener)


def _notify_listeners() -> None:
    dead_listeners = []
    for listener in tuple(_listeners):
        try:
            bound_self = getattr(listener, "__self__", None)
            if bound_self is not None and hasattr(bound_self, "winfo_exists"):
                if not bound_self.winfo_exists():
                    dead_listeners.append(listener)
                    continue
            listener(False)
        except Exception:
            dead_listeners.append(listener)

    for dead in dead_listeners:
        remove_theme_listener(dead)
