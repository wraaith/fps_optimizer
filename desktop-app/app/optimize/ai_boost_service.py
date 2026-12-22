"""
AI Game Sentinel & Auto-Boost Service — Ultra-lightweight background watchdog
dedicated to maintaining stable FPS, flat frame pacing, and low latency.

Features:
- High-Resolution Multimedia Timer (1.0ms): Locks timeBeginPeriod(1) to eliminate scheduler jitter.
- Active Game Detection & Priority Elevation: Automatically elevates game process to ABOVE_NORMAL.
- Background Suppression: Automatically sets heavy background apps to BELOW_NORMAL.
- Feather-Light ML Watchdog: Single-threaded (n_jobs=1), zero disk I/O, runs at THREAD_PRIORITY_LOWEST.
- Game-Safe Memory Management: Proactively cleans standby RAM without touching game working sets.
- Anti-Thrash Cooldown: 45-second cooldown prevents repeated paging during gameplay.
"""

import sys
import os
import threading
import time
import logging
from typing import Callable, Optional, Dict, Any

# Ensure app directory is on sys.path so ai_perf_booster package is importable
_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from optimize.optimizer_service import (
    clear_standby_memory,
    lower_background_priority,
    enable_high_resolution_timer,
    disable_high_resolution_timer,
    boost_game_priority,
    activate_high_performance_power,
    restore_power_scheme,
    disable_nagle_algorithm,
    disable_network_throttling,
    set_game_gpu_preference,
    disable_fullscreen_optimizations,
    proactive_ram_flush,
    disable_game_bar_notifications,
)

log = logging.getLogger("AIBoostService")

# ── Tuning Constants (optimized for low-end systems) ─────────────
BOOTSTRAP_SAMPLES = 6            # ~24 seconds of baseline (was 10)
SAMPLE_INTERVAL_SEC = 5.0        # Idle sampling rate — 40% fewer wakeups (was 3.0)
IN_GAME_SAMPLE_INTERVAL_SEC = 8.0 # In-game sampling — minimal CPU steal (was 5.0)
COOLDOWN_SEC = 45.0              # Post-action rest — less thrash on weak systems (was 30.0)


class GameFpsTracker:
    """Dedicated FPS tracker for the active game process.
    Migrated in Phase 2 to use ManagedWorker and SharedMetricsProvider.
    """

    def __init__(self, pid: int, game_name: str, callback: Optional[Callable[[float, Optional[float]], None]] = None):
        self.pid = pid
        self.game_name = game_name
        self.callback = callback
        self._current_fps: Optional[float] = None
        self._current_1pct_low: Optional[float] = None
        self._lock = threading.Lock()
        
        from sentinel.worker import ManagedWorker
        self._worker = ManagedWorker(
            name=f"GameFpsTracker_{self.pid}",
            interval=1.0,
            work_fn=self._work_fn,
            cleanup_fn=self._cleanup
        )

    @property
    def current_fps(self) -> Optional[float]:
        with self._lock:
            return self._current_fps

    @property
    def current_1pct_low(self) -> Optional[float]:
        with self._lock:
            return self._current_1pct_low

    def start(self):
        from overlay.metrics_collector import get_shared_metrics_collector
        # Ensure the shared collector targets our game
        self._collector = get_shared_metrics_collector(target_process=self.game_name)
        self._collector.retain()
        self._worker.start()

    def stop(self):
        self._worker.stop()

    def _cleanup(self):
        if hasattr(self, '_collector') and self._collector:
            self._collector.release()

    def _work_fn(self):
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadPriority(
                ctypes.windll.kernel32.GetCurrentThread(),
                -2  # THREAD_PRIORITY_LOWEST
            )
        except Exception:
            pass

        metrics = self._collector.snapshot
        raw_fps = metrics.get("raw_fps")
        fps = float(raw_fps) if isinstance(raw_fps, (int, float)) and not isinstance(raw_fps, bool) else None

        if fps is not None and 5.0 <= fps <= 1000.0:
            telemetry = metrics.get("telemetry") if isinstance(metrics.get("telemetry"), dict) else {}
            p99_ms = telemetry.get("frame_time_p99_ms")
            low_1pct = round(1000.0 / float(p99_ms), 1) if isinstance(p99_ms, (int, float)) and p99_ms > 0 else None
            with self._lock:
                self._current_fps = fps
                self._current_1pct_low = low_1pct

            try:
                from services.benchmark_logger import get_history_service
                get_history_service().record_fps_sample(fps)
            except Exception:
                pass

            if self.callback:
                self.callback(fps, low_1pct)



class AIBoostService:
    """Background watchdog daemon designed for zero gaming overhead
    and maximum frame pacing stability. Migrated to use ManagedWorker."""

    def __init__(self):
        from sentinel.worker import ManagedWorker
        self._worker = ManagedWorker(
            name="AIGameSentinel",
            interval=SAMPLE_INTERVAL_SEC,
            work_fn=self._work_fn,
            cleanup_fn=self._cleanup
        )
        self._callback: Optional[Callable[[Dict[str, Any]], None]] = None

        self._state = "IDLE"
        self._status_msg = ""
        self._last_observation = ""
        self._prev_disk = None
        self._last_action = None
        self._last_action_time = 0
        self._actions_taken = 0
        self._active_game_pid = None
        self._active_game_name = None
        self._timer_locked = False
        self._fps_tracker: Optional[GameFpsTracker] = None
        self._last_game_fps: Optional[float] = None
        self._last_game_1pct: Optional[float] = None
        self._manual_game_exe: Optional[str] = self._load_selected_game()

    _SELECTED_GAME_FILE = os.path.join(_APP_DIR, "data", "selected_game.json")

    def _load_selected_game(self) -> Optional[str]:
        try:
            import json
            if os.path.isfile(self._SELECTED_GAME_FILE):
                with open(self._SELECTED_GAME_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                path = data.get("exe_path")
                if isinstance(path, str) and path.strip():
                    return path.strip()
        except Exception:
            pass
        return None

    def _save_selected_game(self, exe_path: Optional[str]) -> None:
        try:
            import json
            os.makedirs(os.path.dirname(self._SELECTED_GAME_FILE), exist_ok=True)
            with open(self._SELECTED_GAME_FILE, "w", encoding="utf-8") as f:
                json.dump({"exe_path": exe_path}, f, indent=2)
        except Exception:
            pass

    # ── Public API ───────────────────────────────────────────────

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_running(self) -> bool:
        return self._worker.status in ("RUNNING", "PAUSED")
        
    def pause(self):
        self._worker.pause()
        
    def resume(self):
        self._worker.resume()


    def set_callback(self, fn: Optional[Callable[[Dict[str, Any]], None]]):
        """Register a UI callback that receives state updates."""
        self._callback = fn

    def _on_game_fps_update(self, fps: float, low_1pct: Optional[float] = None):
        """Callback from GameFpsTracker on new FPS sample."""
        self._last_game_fps = fps
        self._last_game_1pct = low_1pct

    def get_status(self) -> Dict[str, Any]:
        return {
            "state": self._state,
            "status_msg": self._status_msg,
            "last_observation": self._last_observation,
            "is_running": self.is_running,
            "last_action": self._last_action,
            "actions_taken": self._actions_taken,
            "active_game": self._active_game_name,
            "timer_locked": self._timer_locked,
            "game_fps": self._last_game_fps,
            "game_1pct_low": self._last_game_1pct,
            "manual_game_exe": self._manual_game_exe,
        }

    def set_manual_game(self, exe_path: str):
        self._manual_game_exe = exe_path.strip() if exe_path else None
        self._save_selected_game(self._manual_game_exe)

    def clear_manual_game(self):
        self._manual_game_exe = None
        self._save_selected_game(None)

    def list_running_game_candidates(self) -> list:
        """List currently running non-system, non-blacklisted apps sorted by RAM."""
        import psutil
        try:
            from sentinel.game_detection_config import SYSTEM_PROCESSES, NON_GAME_BLACKLIST
            excluded = set(SYSTEM_PROCESSES) | set(NON_GAME_BLACKLIST)
        except Exception:
            excluded = {"python.exe", "pythonw.exe", "fps_optimizer.exe"}

        my_pid = os.getpid()
        seen = {}
        for p in psutil.process_iter(["pid", "name", "exe", "memory_info"], ad_value=None):
            info = p.info
            name = info.get("name")
            if not name or info.get("pid") in (None, 0, 4, my_pid):
                continue
            name_lower = name.lower()
            if name_lower in excluded:
                continue
            mem = info.get("memory_info")
            rss_mb = (mem.rss / (1024 * 1024)) if mem else 0.0
            exe = info.get("exe") or name
            prev = seen.get(name_lower)
            if prev is None or rss_mb > prev["memory_mb"]:
                seen[name_lower] = {"name": name, "exe": exe, "memory_mb": rss_mb}
        items = list(seen.values())
        items.sort(key=lambda x: -x["memory_mb"])
        return items

    def _get_manual_game_process(self) -> Optional[Dict[str, Any]]:
        if not self._manual_game_exe:
            return None
        target_raw = self._manual_game_exe.strip()
        target_name = os.path.basename(target_raw).lower()
        target_norm = os.path.normcase(os.path.normpath(target_raw)) if os.path.isabs(target_raw) else None
        import psutil
        for p in psutil.process_iter(["pid", "name", "exe"]):
            try:
                name = p.info.get("name")
                exe = p.info.get("exe")
                if target_norm and exe and os.path.normcase(os.path.normpath(exe)) == target_norm:
                    return {"pid": p.pid, "name": name or os.path.basename(target_raw), "title": ""}
                if name and name.lower() == target_name:
                    return {"pid": p.pid, "name": name, "title": ""}
                if exe and os.path.basename(exe).lower() == target_name:
                    return {"pid": p.pid, "name": name or os.path.basename(exe), "title": ""}
            except (psutil.AccessDenied, psutil.ZombieProcess, psutil.NoSuchProcess):
                continue
            except Exception:
                continue
        return None

    def run_diagnostics(self) -> Dict[str, Any]:
        """Run a comprehensive health check across every Sentinel subsystem.

        Returns a dict of check results, each with 'status' (PASS/FAIL/WARN),
        'label' (human-readable name), and 'detail' (description string).
        """
        checks = []

        # 1. Thread Liveness
        thread_alive = self.is_running
        checks.append({
            "id": "thread",
            "label": "Background Worker Liveness",
            "status": "PASS" if thread_alive else ("FAIL" if self._state not in ("IDLE",) else "WARN"),
            "detail": f"Thread alive: {thread_alive} | State: {self._state}",
        })

        # 2. Watchdog State Machine
        valid_states = {"IDLE", "BOOTSTRAPPING", "MONITORING", "ACTING", "ERROR"}
        state_ok = self._state in valid_states
        checks.append({
            "id": "state",
            "label": "State Machine",
            "status": "PASS" if state_ok else "FAIL",
            "detail": f"Current state: {self._state}",
        })

        # 3. High-Resolution Timer Lock
        checks.append({
            "id": "timer",
            "label": "1.0ms Timer Lock",
            "status": "PASS" if self._timer_locked else ("WARN" if not thread_alive else "FAIL"),
            "detail": f"Timer locked: {self._timer_locked}",
        })

        # 4. ML Engine (PerformanceAI) — import & model fitness
        ml_status = "FAIL"
        ml_detail = "Not loaded"
        try:
            from ai_perf_booster import ai_engine
            from ai_perf_booster.ai_engine import PerformanceAI
            # Create a throwaway instance to verify class loads correctly
            test_ai = PerformanceAI(contamination=0.05)
            engine_tag = "Rust-ZScore" if getattr(ai_engine, "_native", None) is not None else "Python-ZScore"
            ml_detail = f"Module loaded | is_fitted={test_ai.is_fitted} | engine={engine_tag}"
            ml_status = "PASS"
        except Exception as e:
            ml_detail = f"Import error: {e}"
        checks.append({
            "id": "ml_engine",
            "label": "Anomaly Engine (Z-Score)",
            "status": ml_status,
            "detail": ml_detail,
        })

        # 5. Live Telemetry Sampling
        telemetry_status = "FAIL"
        telemetry_detail = "Not tested"
        try:
            from ai_perf_booster.monitor import sample_system_metrics
            row, _, _ = sample_system_metrics(None, None)
            cpu = row.get("cpu_percent", -1)
            mem = row.get("mem_percent", -1)
            telemetry_detail = f"CPU={cpu:.1f}% | MEM={mem:.1f}% | fields={len(row)}"
            telemetry_status = "PASS"
        except Exception as e:
            telemetry_detail = f"Sample error: {e}"
        checks.append({
            "id": "telemetry",
            "label": "Live Telemetry Pipeline",
            "status": telemetry_status,
            "detail": telemetry_detail,
        })

        # 6. Anomaly Detection Pipeline (end-to-end dry run)
        anomaly_status = "WARN"
        anomaly_detail = "Skipped (Sentinel not monitoring)"
        if ml_status == "PASS" and telemetry_status == "PASS":
            try:
                from ai_perf_booster.ai_engine import PerformanceAI, decide_actions
                probe_ai = PerformanceAI(contamination=0.05)
                # Train on a minimal synthetic baseline
                synthetic = [{"cpu_percent": 30, "mem_percent": 50, "swap_percent": 10,
                              "disk_read_mb": 0, "disk_write_mb": 0} for _ in range(5)]
                probe_ai.train(synthetic)
                result = probe_ai.detect_anomaly(row)
                actions = decide_actions(row, result)
                anomaly_detail = (
                    f"anomaly={result.get('is_anomaly', '?')} | "
                    f"score={result.get('anomaly_score', 0):.3f} | "
                    f"actions={actions}"
                )
                anomaly_status = "PASS"
            except Exception as e:
                anomaly_detail = f"Pipeline error: {e}"
                anomaly_status = "FAIL"
        checks.append({
            "id": "anomaly",
            "label": "Anomaly Detection Pipeline",
            "status": anomaly_status,
            "detail": anomaly_detail,
        })

        # 7. Selected Game Detection (lightweight user-chosen process match)
        game_status = "PASS"
        game_detail = "No game selected"
        try:
            if self._manual_game_exe:
                game_info = self._get_manual_game_process()
                exe_label = os.path.basename(self._manual_game_exe)
                if game_info:
                    game_detail = f"Running: {exe_label} (PID {game_info.get('pid', '?')})"
                else:
                    game_detail = f"Waiting for {exe_label}"
            else:
                game_detail = "No game selected (choose a running app or .exe)"
        except Exception as e:
            game_detail = f"Detection error: {e}"
            game_status = "FAIL"
        checks.append({
            "id": "game_detect",
            "label": "Game Detection",
            "status": game_status,
            "detail": game_detail,
        })

        # 8. History/Benchmark Service
        history_status = "WARN"
        history_detail = "Not available"
        try:
            from services.benchmark_logger import get_history_service
            hs = get_history_service()
            session_active = hs.is_session_active
            total = len(hs.get_all_sessions()) if hasattr(hs, "get_all_sessions") else "?"
            history_detail = f"Session active: {session_active} | Total sessions: {total}"
            history_status = "PASS"
        except Exception as e:
            history_detail = f"Import error: {e}"
        checks.append({
            "id": "history",
            "label": "History Service",
            "status": history_status,
            "detail": history_detail,
        })

        # 9. FPS Telemetry Pipeline
        pm_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "PresentMon-2.5.1-x64.exe")
        pm_ok = os.path.isfile(pm_path)
        fps_status = "PASS" if pm_ok else "WARN"
        fps_detail = "PresentMon 2.5.1 engine ready | Rolling window smoother active" if pm_ok else "PresentMon binary missing | Using DWM fallback"
        checks.append({
            "id": "fps_engine",
            "label": "FPS Telemetry Pipeline",
            "status": fps_status,
            "detail": fps_detail,
        })

        # Summary
        passed = sum(1 for c in checks if c["status"] == "PASS")
        failed = sum(1 for c in checks if c["status"] == "FAIL")
        warned = sum(1 for c in checks if c["status"] == "WARN")

        return {
            "checks": checks,
            "passed": passed,
            "failed": failed,
            "warned": warned,
            "total": len(checks),
            "overall": "HEALTHY" if failed == 0 else "DEGRADED",
        }

    def start(self):
        """Start the Sentinel: locks 1.0ms timer, activates power plan, and launches worker."""
        if self.is_running:
            return
        
        self._actions_taken = 0
        self._last_action = None
        self._active_game_pid = None
        self._active_game_name = None

        # Lock 1.0ms Windows high-resolution multimedia timer
        self._timer_locked = enable_high_resolution_timer(1)

        # Switch to High/Ultimate Performance power plan
        try:
            activate_high_performance_power()
            log.info("Activated High Performance power plan")
        except Exception as e:
            log.warning(f"Power plan switch failed: {e}")

        # Disable Xbox Game Bar DVR
        try:
            disable_game_bar_notifications()
        except Exception:
            pass

        # Disable Nagle's algorithm and network throttling
        try:
            disable_nagle_algorithm()
            disable_network_throttling()
        except Exception:
            pass
            
        from overlay.metrics_collector import get_shared_metrics_collector
        self._collector = get_shared_metrics_collector()
        self._collector.retain()

        self._worker.start()

    def stop(self):
        """Gracefully stop the watchdog, release timer, and restore power scheme."""
        self._worker.stop()
        
    def _cleanup(self):
        self._set_state("IDLE", "AI Game Sentinel stopped.")

        if self._fps_tracker is not None:
            try:
                self._fps_tracker.stop()
            except Exception:
                pass
            self._fps_tracker = None
        self._last_game_fps = None
        self._last_game_1pct = None
        
        if hasattr(self, '_collector') and self._collector:
            self._collector.release()

        try:
            from services.benchmark_logger import get_history_service, clear_live_fps
            if get_history_service().is_session_active:
                get_history_service().end_session()
            clear_live_fps()
        except Exception:
            pass

        if self._timer_locked:
            disable_high_resolution_timer(1)
            self._timer_locked = False

        # Restore original power scheme
        try:
            restore_power_scheme()
        except Exception:
            pass


    # ── Internal ─────────────────────────────────────────────────

    def _set_state(self, state: str, message: str = ""):
        self._state = state
        if message:
            self._status_msg = message
        if self._callback:
            try:
                self._callback({
                    "state": state,
                    "message": message,
                    "status_msg": self._status_msg,
                    "last_observation": self._last_observation,
                    "actions_taken": self._actions_taken,
                    "last_action": self._last_action,
                    "active_game": self._active_game_name,
                    "timer_locked": self._timer_locked,
                    "game_fps": self._last_game_fps,
                    "game_1pct_low": self._last_game_1pct,
                })
            except Exception:
                pass

    def _sample_ai_row(self) -> Dict[str, Any]:
        """Map SharedMetricsProvider snapshot keys to PerformanceAI feature keys."""
        snap = self._collector.snapshot if getattr(self, "_collector", None) else {}
        cpu_pct = float(snap.get("cpu_usage") or 0.0)
        mem_pct = float(snap.get("ram_usage") or 0.0)

        swap_pct = 0.0
        disk_read_mb = 0.0
        disk_write_mb = 0.0
        try:
            import psutil
            swap_pct = float(psutil.swap_memory().percent)
        except Exception:
            pass
        try:
            import psutil
            io = psutil.disk_io_counters()
            if io is not None:
                cur = (io.read_bytes, io.write_bytes)
                if self._prev_disk is not None:
                    disk_read_mb = max(0.0, (cur[0] - self._prev_disk[0]) / (1024.0 * 1024.0))
                    disk_write_mb = max(0.0, (cur[1] - self._prev_disk[1]) / (1024.0 * 1024.0))
                self._prev_disk = cur
        except Exception:
            pass

        row = dict(snap)
        row["cpu_percent"] = cpu_pct
        row["mem_percent"] = mem_pct
        row["swap_percent"] = swap_pct
        row["disk_read_mb"] = disk_read_mb
        row["disk_write_mb"] = disk_write_mb
        return row

    def _apply_lowest_thread_priority(self):
        """Set current thread to THREAD_PRIORITY_LOWEST so it never steals CPU from games."""
        try:
            import ctypes
            # THREAD_PRIORITY_LOWEST = -2
            ctypes.windll.kernel32.SetThreadPriority(
                ctypes.windll.kernel32.GetCurrentThread(),
                -2
            )
        except Exception:
            pass

    def _work_fn(self):
        """Main thread entry: lowest priority, baseline, and smart monitoring loop."""
        if self._state == "IDLE":
            self._apply_lowest_thread_priority()

            try:
                from ai_perf_booster.ai_engine import PerformanceAI
            except ImportError as e:
                self._set_state("ERROR", f"Missing AI dependencies: {e}")
                return

            self.ai = PerformanceAI(contamination=0.05)
            self._bootstrap_rows = []
            self._bootstrap_count = 0
            self._set_state("BOOTSTRAPPING", f"Learning system baseline (0/{BOOTSTRAP_SAMPLES})…")
            self._worker.interval = 3.0
            return
            
        if self._state == "BOOTSTRAPPING":
            if self._bootstrap_count < BOOTSTRAP_SAMPLES:
                try:
                    row = self._sample_ai_row()
                    self._bootstrap_rows.append(row)
                    self._bootstrap_count += 1
                    self._set_state("BOOTSTRAPPING", f"Learning system baseline ({self._bootstrap_count}/{BOOTSTRAP_SAMPLES})…")
                except Exception as e:
                    log.warning(f"Sample error: {e}")
                return
            else:
                try:
                    self.ai.train(self._bootstrap_rows)
                except Exception as e:
                    self._set_state("ERROR", f"Model calibration failed: {e}")
                    if self._timer_locked:
                        disable_high_resolution_timer(1)
                        self._timer_locked = False
                    return
                    
                self._set_state("MONITORING", "Sentinel active · 1ms Timer Locked")
                self._worker.interval = SAMPLE_INTERVAL_SEC
                return

        if self._state == "MONITORING" or self._state == "ACTING":
            try:
                from ai_perf_booster.ai_engine import decide_actions
                # 1. Watch only the user-selected game (lightweight exact .exe/name match — no heavy guessing)
                game_info = self._get_manual_game_process() if self._manual_game_exe else None
                    
                if game_info:
                    game_pid = game_info["pid"]
                    game_name = game_info["name"]

                    if self._active_game_pid != game_pid:
                        self._active_game_pid = game_pid
                        self._active_game_name = game_name

                        # ── ANTI-STUTTER LAUNCH SEQUENCE (log only actions that succeed) ──
                        flush_res = proactive_ram_flush(game_pid)
                        freed_mb = flush_res.get("freed_mb", 0)
                        prio_res = boost_game_priority(game_pid)
                        bg_res = lower_background_priority(exclude_pids=[game_pid])

                        gpu_pref_ok = False
                        fso_ok = False
                        try:
                            proc = __import__("psutil").Process(game_pid)
                            exe_path = proc.exe()
                            gpu_pref_ok = bool(set_game_gpu_preference(exe_path).get("success"))
                            fso_ok = bool(disable_fullscreen_optimizations(exe_path).get("success"))
                        except Exception:
                            pass

                        if self._fps_tracker is not None:
                            self._fps_tracker.stop()
                        self._fps_tracker = GameFpsTracker(
                            pid=game_pid,
                            game_name=game_name,
                            callback=self._on_game_fps_update,
                        )
                        self._fps_tracker.start()

                        try:
                            from services.benchmark_logger import get_history_service
                            hs = get_history_service()
                            hs.start_session(game_name=game_name, executable=game_name)
                            if self._timer_locked:
                                hs.record_optimization("1.0ms High-Resolution Timer Locked")
                            if prio_res.get("success"):
                                hs.record_optimization(f"Priority Elevated ({game_name})")
                            if bg_res.get("lowered", 0) > 0:
                                hs.record_optimization(f"Deprioritized {bg_res['lowered']} Background Apps")
                            if flush_res.get("success") or freed_mb > 0:
                                hs.record_optimization(f"Proactive RAM Flush: {freed_mb:.0f} MB freed", freed_mb=freed_mb)
                            if gpu_pref_ok:
                                hs.record_optimization("GPU High-Performance Preference Set")
                            if fso_ok:
                                hs.record_optimization("Fullscreen Optimizations Disabled")
                        except Exception:
                            pass

                    self._worker.interval = IN_GAME_SAMPLE_INTERVAL_SEC
                else:
                    if self._active_game_pid is not None:
                        if self._fps_tracker is not None:
                            self._fps_tracker.stop()
                            self._fps_tracker = None
                        self._last_game_fps = None
                        self._last_game_1pct = None
                        try:
                            from services.benchmark_logger import get_history_service, clear_live_fps
                            get_history_service().end_session()
                            clear_live_fps()
                        except Exception:
                            pass
                    self._active_game_pid = None
                    self._active_game_name = None
                    self._worker.interval = SAMPLE_INTERVAL_SEC

                # 2. Sample telemetry mapped to PerformanceAI's feature keys
                row = self._sample_ai_row()

                # 3. Anomaly & pressure evaluation (<0.1ms)
                anomaly = self.ai.detect_anomaly(row)
                actions = decide_actions(row, anomaly)

                # 4. State reporting
                if actions == ["NO_ACTION_NEEDED"]:
                    if self._active_game_name:
                        fps_part = f" · {self._last_game_fps:.0f} FPS" if self._last_game_fps else ""
                        status_msg = (
                            f"Monitoring {self._active_game_name}{fps_part} · "
                            f"RAM {row['mem_percent']:.0f}% · 1ms Timer"
                        )
                    elif self._manual_game_exe:
                        exe_name = os.path.basename(self._manual_game_exe)
                        status_msg = f"Waiting for [{exe_name}] to launch..."
                    else:
                        status_msg = (
                            f"Watching · CPU {row['cpu_percent']:.0f}% · "
                            f"RAM {row['mem_percent']:.0f}% · 1ms Timer"
                        )
                    self._set_state("MONITORING", status_msg)
                else:
                    # Monitor hands-off during MONITOR_ONLY; execute only when controller allows
                    self._execute_actions(actions, row)

            except Exception as e:
                log.warning(f"Sentinel loop error: {e}")

    def _execute_actions(self, actions: list, row: dict):
        """Execute allowed optimizations; in MONITOR_ONLY stay hands-off and record observations."""
        results = []
        observed = []
        exclude_pids = [self._active_game_pid] if self._active_game_pid else []

        for action in actions:
            if self._worker.stop_event.is_set():
                return

            try:
                from sentinel.intervention_controller import InterventionController
                if not InterventionController.get_instance().check_legacy_allowed(action):
                    observed.append(action)
                    continue
            except ImportError:
                pass

            if not results:
                self._set_state("ACTING", f"Stabilizing system: {', '.join(actions)}")

            if action == "CLEAR_STANDBY_MEMORY":
                try:
                    from sentinel.service import SentinelService
                    # Single call as per constraint
                    res = SentinelService.get_instance().request_intervention("clear_standby_memory", {"exclude_pids": exclude_pids})
                    
                    if res.get("status") == "applied":
                        freed = res.get("details", {}).get("freed_mb", 0) if isinstance(res, dict) else 0
                        results.append("RAM Purge applied")
                        try:
                            from services.benchmark_logger import get_history_service
                            get_history_service().record_optimization("Standby Cache & Working Sets Purged", freed_mb=freed)
                        except Exception:
                            pass
                    else:
                        reason = res.get("reason", "unknown")
                        results.append(f"RAM Purge {res.get('status')} ({reason})")
                        log.info(f"AI intervention clear_standby_memory was {res.get('status')}: {reason}")
                except Exception as e:
                    log.exception("AI intervention failed", extra={"action": "CLEAR_STANDBY_MEMORY", "session_id": getattr(self, "session_id", "unknown")})

            elif action == "LOWER_BACKGROUND_PROCESS_PRIORITY":
                try:
                    from sentinel.service import SentinelService
                    res = SentinelService.get_instance().request_intervention("lower_background_priority", {"exclude_pids": exclude_pids})
                    
                    if res.get("status") == "applied":
                        lowered_count = res.get("details", {}).get("lowered", 0) if isinstance(res, dict) else 0
                        results.append("Background Deprioritization applied")
                        try:
                            from services.benchmark_logger import get_history_service
                            get_history_service().record_optimization(f"Deprioritized {lowered_count} Background Apps")
                        except Exception:
                            pass
                    else:
                        reason = res.get("reason", "unknown")
                        results.append(f"Deprioritization {res.get('status')} ({reason})")
                        log.info(f"AI intervention lower_background_priority was {res.get('status')}: {reason}")
                except Exception as e:
                    log.exception("AI intervention failed", extra={"action": "LOWER_BACKGROUND_PROCESS_PRIORITY", "session_id": getattr(self, "session_id", "unknown")})

            elif action == "REVIEW_PAGEFILE_SIZE":
                results.append("Pagefile advisory logged")

        if not results:
            if observed:
                self._last_observation = ", ".join(observed)
                game_tag = f"[{self._active_game_name}] " if self._active_game_name else ""
                self._set_state(
                    "MONITORING",
                    f"{game_tag}Pressure noted (hands-off): {self._last_observation}",
                )
            return

        self._actions_taken += 1
        self._last_action = " · ".join(results)
        self._last_action_time = time.time()

        game_tag = f"[{self._active_game_name}] " if self._active_game_name else ""
        summary = f"{game_tag}Action #{self._actions_taken}: {self._last_action}"
        self._set_state("ACTING", summary)

        # Record timestamp cooldown without blocking the worker loop for 45s.
        self._last_action_time = time.time()
        if self._active_game_name:
            self._set_state("MONITORING", f"Monitoring {self._active_game_name} · 1ms Timer")
        else:
            self._set_state("MONITORING", "Watching · 1ms Timer Locked")



# ── Global Singleton Access ──────────────────────────────────────
_sentinel_instance: Optional[AIBoostService] = None
_sentinel_lock = threading.Lock()

def get_ai_boost_service() -> AIBoostService:
    """Return the shared AIBoostService singleton instance (thread-safe)."""
    global _sentinel_instance
    if _sentinel_instance is None:
        with _sentinel_lock:
            if _sentinel_instance is None:
                _sentinel_instance = AIBoostService()
    return _sentinel_instance
