# desktop-app/app/services/benchmark_logger.py

"""
Gameplay Telemetry & FPS History Service.

Records live gameplay sessions, tracking:
- Baseline FPS vs. Boosted Average FPS
- Peak FPS & 1% Low FPS (Frametime Consistency)
- Net FPS Gain (+XX.X% and +XX FPS)
- RAM Recovered and Background Optimizations Active
- Session Duration & Timestamps

Persists session archives to `desktop-app/app/data/gameplay_history.json`
with CSV export support.
"""

from __future__ import annotations

import csv
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_HISTORY_FILE = _DATA_DIR / "gameplay_history.json"
_LIVE_FPS_FILE = _DATA_DIR / "live_fps.json"


def _collect_sentinel_telemetry() -> Optional[Dict[str, Any]]:
    """Safely collect telemetry snapshot from the AI Sentinel service.

    Returns a dict with sentinel state, mode, event timeline (last 50 entries),
    anomaly classification, metrics health, and debug info.  Returns None if
    the sentinel is unavailable or any error occurs.
    """
    try:
        from sentinel.service import SentinelService
        svc = SentinelService.get_instance()

        # Event timeline – cap at 50 most recent to keep log size reasonable
        timeline = svc.get_event_timeline()
        timeline_tail = timeline[-50:] if len(timeline) > 50 else timeline

        # Metrics health snapshot
        try:
            metrics_health = svc.get_metrics_health()
        except Exception:
            metrics_health = {}

        # Advanced debug info
        try:
            debug_info = svc.get_advanced_debug_info()
        except Exception:
            debug_info = {}

        # Game detection info
        game_detection = {}
        try:
            from sentinel.game_detection import detect_active_game
            result = detect_active_game()
            if result is not None:
                game_detection = {
                    "confidence": result.confidence,
                    "detection_method": result.detection_method,
                    "window_mode": result.window_mode,
                }
        except Exception:
            pass

        return {
            "state": svc.get_state().name,
            "mode": svc.controller.mode.name,
            "session_id": svc.session_id,
            "is_running": svc.is_running(),
            "event_timeline": timeline_tail,
            "event_count": len(timeline),
            "anomaly": dict(svc._last_anomaly),
            "recommendation": dict(svc._last_recommendation),
            "blocked_operations_count": svc._blocked_operations_count,
            "metrics_health": metrics_health,
            "debug_info": debug_info,
            "game_detection": game_detection,
            "collected_at": time.time(),
        }
    except Exception:
        return None


def write_live_fps(data: Dict[str, Any]) -> None:
    """Persist current live FPS metrics for inter-process communication with atomic swap and retry."""
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        temp_file = _DATA_DIR / f"live_fps_{os.getpid()}_{threading.get_ident()}.tmp"
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(data, f)
        # Attempt atomic replace with backoff in case reader briefly holds handle on Windows NTFS
        for attempt in range(3):
            try:
                temp_file.replace(_LIVE_FPS_FILE)
                break
            except (PermissionError, OSError):
                if attempt < 2:
                    time.sleep(0.01)
                else:
                    try:
                        temp_file.unlink(missing_ok=True)
                    except Exception:
                        pass
    except Exception:
        pass


def read_live_fps() -> Optional[Dict[str, Any]]:
    """Read shared live FPS telemetry across processes safely."""
    try:
        if not _LIVE_FPS_FILE.exists():
            return None
        with open(_LIVE_FPS_FILE, "r", encoding="utf-8", errors="replace") as f:
            content = f.read().strip()
            if not content:
                return None
            
            data = json.loads(content)
            
            # Validation Step
            fps_confidence = data.get("fps_confidence")
            fps_state = data.get("fps_state")
            raw_fps = data.get("fps")
            
            # Missing or malformed payload
            if not isinstance(data, dict) or "ui_fps_text" not in data:
                return {
                    "fps": None,
                    "fps_confidence": "unavailable",
                    "fps_state": "ERROR",
                    "frame_source_status": "error",
                    "ui_fps_text": "Frame telemetry unavailable"
                }

            # Contradictory states
            if fps_confidence == "measured":
                if not isinstance(raw_fps, (int, float)) or raw_fps <= 0 or fps_state != "FPS_READY":
                    data["fps"] = None
                    data["fps_confidence"] = "unavailable"
                    data["ui_fps_text"] = "Frame telemetry unavailable"
            else:
                data["fps"] = None
                
            return data
    except Exception:
        return {
            "fps": None,
            "fps_confidence": "unavailable",
            "fps_state": "ERROR",
            "frame_source_status": "error",
            "ui_fps_text": "Frame telemetry unavailable"
        }


def clear_live_fps() -> None:
    """Clear shared live FPS file on game exit with retry."""
    try:
        if _LIVE_FPS_FILE.exists():
            for _ in range(3):
                try:
                    _LIVE_FPS_FILE.unlink(missing_ok=True)
                    break
                except (PermissionError, OSError):
                    time.sleep(0.01)
    except Exception:
        pass


def get_hardware_predicted_fps(game_name: str = "") -> Optional[float]:
    """Retrieve expected baseline average FPS for this system's hardware configuration."""
    try:
        from services.predictor import predict_fps
        from services.system_scan import run_system_scan
        scan = run_system_scan(cached=True)
        cpu = scan.get("cpu", {}).get("name", "") if isinstance(scan.get("cpu"), dict) else scan.get("cpu_name", "")
        gpu = scan.get("gpu", {}).get("name", "") if isinstance(scan.get("gpu"), dict) else scan.get("gpu_name", "")
        ram = scan.get("ram", {}).get("total_gb", 16) if isinstance(scan.get("ram"), dict) else scan.get("ram_gb", 16)
        ram_int = int(round(float(ram or 16)))
        pred = predict_fps(
            cpu or "",
            gpu or "",
            ram_int,
            "1920x1080",
            "High"
        )
        if pred and pred.get("avg_fps"):
            return float(pred["avg_fps"])
    except Exception:
        pass
    return None


class GameplaySession:
    """Represents an active in-flight gameplay session."""

    def __init__(
        self,
        game_name: str,
        executable: str,
        baseline_fps: Optional[float] = None,
    ) -> None:
        self.id = f"session_{int(time.time())}"
        self.game_name = game_name
        self.executable = executable
        self.start_time = datetime.now()
        self.end_time: Optional[datetime] = None
        self.baseline_fps = float(baseline_fps) if baseline_fps and baseline_fps > 0 else None

        self.fps_samples: List[float] = []
        self.actions_taken: List[str] = []
        self.ram_freed_mb: float = 0.0

    def add_sample(self, fps: float) -> None:
        # Ignore paused/alt-tab freezes (< 5.0) and impossible spikes (> 1000.0).
        # Never invent a fake baseline from boosted samples.
        if fps and 5.0 <= fps <= 1000.0:
            self.fps_samples.append(round(float(fps), 1))

    def add_action(self, action: str, freed_mb: float = 0.0) -> None:
        if action and action not in self.actions_taken:
            self.actions_taken.append(action)
        if freed_mb > 0:
            self.ram_freed_mb += round(float(freed_mb), 1)

    def finalize(self) -> Dict[str, Any]:
        self.end_time = datetime.now()
        duration_sec = max(1.0, (self.end_time - self.start_time).total_seconds())
        duration_min = round(duration_sec / 60.0, 1)

        # Discard extreme outliers (loading screen freezes < 10 FPS)
        valid_samples = [s for s in self.fps_samples if s >= 10.0]
        if not valid_samples and self.fps_samples:
            valid_samples = self.fps_samples

        if valid_samples:
            samples_sorted = sorted(valid_samples)
            avg_fps = round(sum(valid_samples) / len(valid_samples), 1)
            peak_fps = round(max(valid_samples), 1)
            idx_1pct = max(0, int(len(samples_sorted) * 0.01))
            low_1pct_fps = round(samples_sorted[idx_1pct], 1)
            stability_ratio = min(1.0, max(0.0, (low_1pct_fps / avg_fps) if avg_fps > 0 else 0.0))
            stability_pct = f"{round(stability_ratio * 100.0, 1)}%"
        else:
            # No live FPS samples were captured — report None honestly instead of fabricating +12% gains.
            avg_fps = None
            peak_fps = None
            low_1pct_fps = None
            stability_pct = None

        baseline = self.baseline_fps
        if avg_fps is not None and baseline is not None and baseline > 0:
            fps_gain = round(avg_fps - baseline, 1)
            fps_gain_pct = round((fps_gain / baseline) * 100.0, 1)
        else:
            fps_gain = None
            fps_gain_pct = None

        record = {
            "id": self.id,
            "game_name": self.game_name,
            "executable": self.executable,
            "start_time": self.start_time.strftime("%Y-%m-%d %H:%M"),
            "end_time": self.end_time.strftime("%Y-%m-%d %H:%M"),
            "duration_minutes": duration_min,
            "baseline_fps": baseline,
            "avg_fps": avg_fps,
            "peak_fps": peak_fps,
            "low_1pct_fps": low_1pct_fps,
            "fps_gain": fps_gain,
            "fps_gain_pct": fps_gain_pct,
            "ram_freed_mb": round(self.ram_freed_mb, 1),
            "actions_taken": list(self.actions_taken),
            "stability_score": stability_pct,
            "samples_count": len(valid_samples),
            "is_estimated": False,
        }

        # Attach sentinel telemetry if available
        sentinel_data = _collect_sentinel_telemetry()
        if sentinel_data is not None:
            record["sentinel_telemetry"] = sentinel_data

        return record


class BenchmarkHistoryService:
    """Singleton service that records, stores, and exports gameplay telemetry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_session: Optional[GameplaySession] = None
        self._history: List[Dict[str, Any]] = []
        self._ensure_storage()
        self._load_history()

    def _ensure_storage(self) -> None:
        try:
            _DATA_DIR.mkdir(parents=True, exist_ok=True)
            if not _HISTORY_FILE.exists():
                with open(_HISTORY_FILE, "w", encoding="utf-8") as f:
                    json.dump([], f, indent=2)
        except Exception:
            pass

    def _load_history(self) -> None:
        with self._lock:
            if not _HISTORY_FILE.exists():
                self._history = []
                return
            try:
                with open(_HISTORY_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self._history = loaded if isinstance(loaded, list) else []
            except Exception:
                try:
                    backup = _HISTORY_FILE.with_suffix(f".corrupt_{int(time.time())}")
                    os.replace(_HISTORY_FILE, backup)
                except Exception:
                    pass
                self._history = []

    def _save_history(self) -> None:
        try:
            temp_file = _HISTORY_FILE.with_suffix(f".tmp_{os.getpid()}_{threading.get_ident()}")
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(self._history, f, indent=2)
            for attempt in range(3):
                try:
                    temp_file.replace(_HISTORY_FILE)
                    break
                except (PermissionError, OSError):
                    if attempt < 2:
                        time.sleep(0.01)
                    else:
                        try:
                            temp_file.unlink(missing_ok=True)
                        except Exception:
                            pass
        except Exception:
            pass

    def is_sentinel_running(self) -> bool:
        """Return True only if AI Game Sentinel is actively running."""
        try:
            from optimize.ai_boost_service import get_ai_boost_service
            service = get_ai_boost_service()
            return bool(service.is_running and service.state in ("MONITORING", "ACTING", "BOOTSTRAPPING", "TRAINING"))
        except Exception:
            return False

    # ── Active Session API ───────────────────────────────────────

    def start_session(
        self,
        game_name: str,
        executable: str,
        baseline_fps: Optional[float] = None,
        force: bool = False,
    ) -> Optional[GameplaySession]:
        """Start tracking a new live gameplay session.
        Only records if Sentinel is actively running, unless force=True."""
        if not force and not self.is_sentinel_running():
            return None

        # If baseline wasn't passed, attempt to query hardware baseline from benchmark database
        if baseline_fps is None or baseline_fps <= 0:
            baseline_fps = get_hardware_predicted_fps(game_name)

        with self._lock:
            # Finalize previous unclosed session if exists
            if self._active_session is not None:
                finalized = self._active_session.finalize()
                self._history.insert(0, finalized)
                self._save_history()

            session = GameplaySession(
                game_name=game_name,
                executable=executable,
                baseline_fps=baseline_fps,
            )
            self._active_session = session
            return session

    def record_fps_sample(self, fps: float) -> None:
        """Feed a live FPS sample into the active session only if Sentinel is running."""
        if not self.is_sentinel_running():
            return
        with self._lock:
            if self._active_session is not None:
                self._active_session.add_sample(fps)

    def record_optimization(self, action: str, freed_mb: float = 0.0) -> None:
        """Record an optimization action taken during the active session."""
        with self._lock:
            if self._active_session is not None:
                self._active_session.add_action(action, freed_mb)

    def end_session(self) -> Optional[Dict[str, Any]]:
        """Conclude the active session and persist to storage."""
        clear_live_fps()
        with self._lock:
            session = self._active_session
            self._active_session = None
        if session is None:
            return None
        finalized = session.finalize()
        with self._lock:
            self._history.insert(0, finalized)
            self._save_history()
        return finalized

    @property
    def is_session_active(self) -> bool:
        with self._lock:
            return self._active_session is not None

    @property
    def active_session(self) -> Optional[GameplaySession]:
        with self._lock:
            return self._active_session

    # ── History Queries ──────────────────────────────────────────

    def get_all_sessions(self) -> List[Dict[str, Any]]:
        """Return list of all recorded gameplay sessions (newest first)."""
        with self._lock:
            return list(self._history)

    def get_summary_metrics(self) -> Dict[str, Any]:
        """Compute aggregate summary KPIs across all sessions."""
        with self._lock:
            sessions = self._history
            if not sessions:
                return {
                    "total_sessions": 0,
                    "avg_boost_pct": 0.0,
                    "avg_boost_fps": 0.0,
                    "avg_1pct_low": 0.0,
                    "total_ram_freed_mb": 0.0,
                    "total_hours_played": 0.0,
                }

            total_sessions = len(sessions)
            gain_pcts = [float(s["fps_gain_pct"]) for s in sessions if s.get("fps_gain_pct") is not None]
            gain_fps_vals = [float(s["fps_gain"]) for s in sessions if s.get("fps_gain") is not None]
            low_1pct_vals = [float(s["low_1pct_fps"]) for s in sessions if s.get("low_1pct_fps") is not None]
            total_ram_freed = sum(float(s.get("ram_freed_mb") or 0.0) for s in sessions)
            total_minutes = sum(float(s.get("duration_minutes") or 0.0) for s in sessions)

            return {
                "total_sessions": total_sessions,
                "avg_boost_pct": round(sum(gain_pcts) / len(gain_pcts), 1) if gain_pcts else 0.0,
                "avg_boost_fps": round(sum(gain_fps_vals) / len(gain_fps_vals), 1) if gain_fps_vals else 0.0,
                "avg_1pct_low": round(sum(low_1pct_vals) / len(low_1pct_vals), 1) if low_1pct_vals else 0.0,
                "total_ram_freed_mb": round(total_ram_freed, 1),
                "total_hours_played": round(total_minutes / 60.0, 1),
            }

    def clear_history(self) -> None:
        """Clear all session records."""
        with self._lock:
            self._history = []
            self._save_history()

    def export_csv(self, filepath: str) -> bool:
        """Export session history to a CSV file."""
        with self._lock:
            if not self._history:
                return False
            try:
                fieldnames = [
                    "id", "game_name", "executable", "start_time", "end_time",
                    "duration_minutes", "baseline_fps", "avg_fps", "peak_fps",
                    "low_1pct_fps", "fps_gain", "fps_gain_pct", "ram_freed_mb",
                    "stability_score", "samples_count", "actions_taken"
                ]
                with open(filepath, "w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                    writer.writeheader()
                    for s in self._history:
                        row = dict(s)
                        if isinstance(row.get("actions_taken"), list):
                            row["actions_taken"] = " | ".join(row["actions_taken"])
                        writer.writerow(row)
                return True
            except Exception:
                return False


# ── Global Singleton Access ──────────────────────────────────────────
_history_service_instance: Optional[BenchmarkHistoryService] = None
_history_service_lock = threading.Lock()

def get_history_service() -> BenchmarkHistoryService:
    """Return the shared BenchmarkHistoryService instance (thread-safe)."""
    global _history_service_instance
    if _history_service_instance is None:
        with _history_service_lock:
            if _history_service_instance is None:
                _history_service_instance = BenchmarkHistoryService()
    return _history_service_instance
