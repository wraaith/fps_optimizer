"""
Background metrics collector.

Runs background workers that collect:

- CPU usage
- CPU temperature
- GPU name
- GPU usage
- GPU temperature
- RAM usage
- FPS through PresentMon
- CPU power through PresentMon, when available
- GPU power through PresentMon, when available

The latest values are available through ``snapshot`` or ``get_metrics()``.
"""

import atexit
import collections
import csv
import math
import os
import subprocess
import threading
import time
from typing import Any, Dict, Optional

import psutil
from dataclasses import dataclass
from enum import Enum

try:
    import fps_optimizer_native as _native
except ImportError:
    _native = None

USING_NATIVE_TELEMETRY = _native is not None

from .gpu_monitor import GPUBackend, create_gpu_backend

def _py_percentile(sorted_vals, q: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = (q / 100.0) * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)

class TelemetryState(Enum):
    WAITING_FOR_GAME = "No supported game detected"
    ATTACHING = "Connecting to game telemetry"
    COLLECTING_FRAMES = "Measuring FPS…"
    FPS_READY = "FPS: <measured value>"
    STALE = "FPS unavailable"
    ERROR = "Frame telemetry unavailable"

@dataclass
class TelemetryConfig:
    FPS_WINDOW_SECONDS: float = 2.0
    MIN_VALID_FRAMES: int = 10
    MIN_ELAPSED_SECONDS: float = 0.5
    STALE_TIMEOUT_SECONDS: float = 2.0

@dataclass
class GameProcessIdentity:
    game_id: str
    pid: int
    executable_name: str
    verified_executable_path: bool
    process_start_time: float
    session_id: str

class FrameTelemetryEngine:
    def __init__(self, config: TelemetryConfig = None, identity_check_interval: float = 0.0):
        self.lock = threading.Lock()
        self.config = config or TelemetryConfig()
        self.identity_check_interval = max(0.0, float(identity_check_interval))
        self._last_identity_check = 0.0
        self.identity: Optional[GameProcessIdentity] = None
        self._native_buf = (
            _native.FrameBuffer(
                window_seconds=self.config.FPS_WINDOW_SECONDS,
                min_valid_frames=self.config.MIN_VALID_FRAMES,
                min_elapsed_seconds=self.config.MIN_ELAPSED_SECONDS,
                max_samples=600,
            )
            if _native is not None
            else None
        )
        self.reset()
        
    def reset(self):
        with self.lock:
            self.identity = None
            self._last_identity_check = 0.0
            
            # Use a deque to store (present_start, ms_between) in Python fallback mode
            self.frame_samples = collections.deque(maxlen=600)
            if self._native_buf is not None:
                self._native_buf.reset()
            self.last_present_start = 0.0
            
            self.state = TelemetryState.WAITING_FOR_GAME
            self.fps = None
            self.p50 = None
            self.p95 = None
            self.p99 = None
            
    def get_sample_count(self) -> int:
        with self.lock:
            return self._native_buf.len() if self._native_buf is not None else len(self.frame_samples)

    def _is_valid_identity(self, pid: int) -> bool:
        if self.identity is None or self.identity.pid != pid:
            return False

        if self.identity_check_interval > 0.0:
            now_mono = time.monotonic()
            if self._last_identity_check > 0.0 and (now_mono - self._last_identity_check) < self.identity_check_interval:
                return True
            self._last_identity_check = now_mono

        # Verify the process is still alive and the start time hasn't changed (PID reuse)
        try:
            p = psutil.Process(pid)
            if not p.is_running():
                return False
            if p.create_time() != self.identity.process_start_time:
                return False
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return False
            
        return True

    def set_target_game(self, game_id: str, executable: str, pid: int):
        with self.lock:
            try:
                p = psutil.Process(pid)
                create_time = p.create_time()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                return # Can't bind to dead/inaccessible process
                
            if self.identity is None or self.identity.pid != pid or self.identity.process_start_time != create_time:
                self.identity = GameProcessIdentity(
                    game_id=game_id,
                    pid=pid,
                    executable_name=executable,
                    verified_executable_path=True,
                    process_start_time=create_time,
                    session_id=f"sess_{int(time.time())}_{pid}"
                )
                self._last_identity_check = 0.0
                self.frame_samples.clear()
                if self._native_buf is not None:
                    self._native_buf.reset()
                self.last_present_start = 0.0
                self.fps = None
                self.p50 = self.p95 = self.p99 = None
                self.state = TelemetryState.ATTACHING

    def mark_game_exit(self):
        with self.lock:
            self.identity = None
            self._last_identity_check = 0.0
            self.frame_samples.clear()
            if self._native_buf is not None:
                self._native_buf.reset()
            self.fps = None
            self.p50 = self.p95 = self.p99 = None
            self.state = TelemetryState.WAITING_FOR_GAME

    def mark_error(self):
        with self.lock:
            self.frame_samples.clear()
            if self._native_buf is not None:
                self._native_buf.reset()
            self.fps = None
            self.p50 = self.p95 = self.p99 = None
            self.state = TelemetryState.ERROR

    def process_frame(self, pid: int, executable: str, ms_between: float, present_start: float):
        with self.lock:
            if not self._is_valid_identity(pid):
                return # Discard: Not the target process, dead process, or PID reused

            if ms_between is None or present_start is None:
                return

            if self._native_buf is not None:
                accepted, discontinuity = self._native_buf.push_frame(float(ms_between), float(present_start))
                if not accepted:
                    return
                if discontinuity:
                    self.fps = None
                    self.p50 = self.p95 = self.p99 = None
                    self.state = TelemetryState.COLLECTING_FRAMES
                self.last_present_start = float(present_start)
                return

            if not math.isfinite(ms_between) or ms_between <= 0:
                return # Discard: Invalid duration
                
            if not math.isfinite(present_start):
                return # Discard: Invalid timestamp
                
            if present_start <= self.last_present_start:
                return # Discard: Duplicate or non-monotonic timestamp
                
            # Discontinuity check
            if present_start - self.last_present_start > self.config.FPS_WINDOW_SECONDS:
                self.frame_samples.clear()
                self.fps = None
                self.p50 = self.p95 = self.p99 = None
                self.state = TelemetryState.COLLECTING_FRAMES
                
            self.last_present_start = present_start
            
            current_time = time.time()
            self._prune_samples(current_time)
            
            self.frame_samples.append((present_start, ms_between))
            self._update_metrics(current_time)

    def _prune_samples(self, current_time: float):
        # We prune based on present_start relative to the latest present_start, 
        # but since we compare current_time we assume present_start is comparable to time.time().
        # Actually, PresentMon TimeInSeconds is system uptime or QPC based.
        # Since we use elapsed time between samples, let's prune based on the latest sample's timestamp
        if not self.frame_samples:
            return
            
        latest_ts = self.frame_samples[-1][0]
        while self.frame_samples and (latest_ts - self.frame_samples[0][0] > self.config.FPS_WINDOW_SECONDS):
            self.frame_samples.popleft()

    def _update_metrics(self, current_time: float):
        if not self.frame_samples:
            self.fps = None
            self.p50 = self.p95 = self.p99 = None
            if self.identity is not None:
                self.state = TelemetryState.STALE
            else:
                self.state = TelemetryState.WAITING_FOR_GAME
            return
            
        # We also need a freshness check relative to real wall clock time.
        # PresentMon events come in. If the last event came in > STALE_TIMEOUT_SECONDS ago, it's stale.
        # We don't have the exact wall-clock time of the frame, but we can track when we last processed a frame.
        # However, to be strict, if `current_time` (which is wall clock) advances too much since the last frame was processed, it's stale.
        # For simplicity, we just use the caller's periodic check in `get_state()` with `current_time` and a last_processed_wall_time.
        pass

    def get_state(self, current_wall_time: float = None, last_processed_wall_time: float = None) -> dict:
        with self.lock:
            if current_wall_time is None:
                current_wall_time = time.time()
                
            sample_count = self._native_buf.len() if self._native_buf is not None else len(self.frame_samples)
            if self.identity is None:
                self.state = TelemetryState.WAITING_FOR_GAME
                self.fps = None
            elif self.state == TelemetryState.ERROR:
                self.fps = None
                self.p50 = self.p95 = self.p99 = None
            elif last_processed_wall_time is not None and (current_wall_time - last_processed_wall_time > self.config.STALE_TIMEOUT_SECONDS):
                self.state = TelemetryState.STALE
                self.fps = None
                self.p50 = self.p95 = self.p99 = None
            elif sample_count == 0:
                if self.state not in (TelemetryState.ATTACHING, TelemetryState.ERROR):
                    self.state = TelemetryState.COLLECTING_FRAMES
                self.fps = None
                self.p50 = self.p95 = self.p99 = None
            elif sample_count < self.config.MIN_VALID_FRAMES:
                self.state = TelemetryState.COLLECTING_FRAMES
                self.fps = None
                self.p50 = self.p95 = self.p99 = None
            elif self._native_buf is not None:
                ready, fps, p50, p95, p99 = self._native_buf.compute_metrics()
                if not ready:
                    self.state = TelemetryState.COLLECTING_FRAMES
                    self.fps = None
                    self.p50 = self.p95 = self.p99 = None
                else:
                    self.fps = fps
                    self.p50 = p50
                    self.p95 = p95
                    self.p99 = p99
                    self.state = TelemetryState.FPS_READY
            else:
                latest_ts = self.frame_samples[-1][0]
                first_ts = self.frame_samples[0][0]
                elapsed = latest_ts - first_ts
                
                if elapsed < self.config.MIN_ELAPSED_SECONDS:
                    self.state = TelemetryState.COLLECTING_FRAMES
                    self.fps = None
                else:
                    self.fps = round((len(self.frame_samples) - 1) / elapsed, 1)
                    ms_values = sorted(s[1] for s in self.frame_samples)
                    try:
                        self.p50 = round(_py_percentile(ms_values, 50.0), 2)
                        self.p95 = round(_py_percentile(ms_values, 95.0), 2)
                        self.p99 = round(_py_percentile(ms_values, 99.0), 2)
                    except Exception:
                        self.p50 = self.p95 = self.p99 = None
                    self.state = TelemetryState.FPS_READY
            
            fps_confidence = "unavailable"
            if self.state == TelemetryState.FPS_READY and self.fps is not None:
                fps_confidence = "measured"
                
            ui_text = self.state.value
            if fps_confidence == "measured":
                ui_text = f"FPS: {self.fps}"
                
            pid = self.identity.pid if self.identity else None
            executable = self.identity.executable_name if self.identity else None
            game_id = self.identity.game_id if self.identity else None
                
            return {
                "game_id": game_id,
                "pid": pid,
                "executable_name": executable,
                "executable_path_verified": True if pid else False,
                "frame_source": "PresentMon" if pid else None,
                "frame_source_status": self.state.name.lower(),
                "fps_state": self.state.name,
                "valid_frame_samples": sample_count,
                "fps": self.fps,
                "frame_time_p50_ms": self.p50,
                "frame_time_p95_ms": self.p95,
                "frame_time_p99_ms": self.p99,
                "fps_confidence": fps_confidence,
                "reason": self.state.name,
                "ui_fps_text": ui_text
            }



# ── CPU temperature helpers ─────────────────────────────────────


_wmi_client = None
_wmi_failed = False
_wmi_temp = None
_wmi_lock = threading.Lock()
_wmi_check_started = False

def _update_wmi_temp_loop():
    global _wmi_client, _wmi_failed, _wmi_temp
    
    _com_inited = False
    try:
        import pythoncom
        pythoncom.CoInitialize()
        _com_inited = True
    except Exception:
        pass
        
    try:
        import wmi
        if _wmi_client is None:
            _wmi_client = wmi.WMI(namespace=r"root\wmi")
            
        while not _wmi_failed:
            sensors = _wmi_client.MSAcpi_ThermalZoneTemperature()
            if not sensors:
                _wmi_failed = True
                break
                
            kelvin_tenths = sensors[0].CurrentTemperature
            celsius = kelvin_tenths / 10.0 - 273.15
            
            if 0 < celsius < 150:
                _wmi_temp = round(celsius, 1)
            else:
                _wmi_temp = None
                
            time.sleep(4.0)  # 4s is plenty for temperature (was 2.0, saves CPU on low-end)
    except Exception:
        _wmi_failed = True
        _wmi_temp = None
    finally:
        _wmi_client = None
        if _com_inited:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass

def _try_wmi_cpu_temp() -> Optional[float]:
    """Try reading CPU temperature through WMI (non-blocking)."""
    global _wmi_check_started, _wmi_failed, _wmi_temp

    if _wmi_failed:
        return None

    with _wmi_lock:
        if not _wmi_check_started:
            _wmi_check_started = True
            t = threading.Thread(
                target=_update_wmi_temp_loop,
                name="WMICpuTemp",
                daemon=True,
            )
            t.start()

    return _wmi_temp


def _try_psutil_cpu_temp() -> Optional[float]:
    """Try reading CPU temperature through psutil."""

    try:
        temperatures = psutil.sensors_temperatures()

        if temperatures:
            for entries in temperatures.values():
                if entries:
                    return round(entries[0].current, 1)

    except Exception:
        pass

    return None


def get_cpu_temp() -> Optional[float]:
    """Return the best available CPU temperature."""

    temperature = _try_psutil_cpu_temp()

    if temperature is not None:
        return temperature

    return _try_wmi_cpu_temp()


# ── PresentMon helpers ──────────────────────────────────────────


def get_presentmon_path() -> str:
    """Return the path to the bundled PresentMon executable."""

    app_dir = os.path.dirname(
        os.path.dirname(
            os.path.abspath(__file__)
        )
    )

    return os.path.join(
        app_dir,
        "bin",
        "PresentMon-2.5.1-x64.exe",
    )


def _normalise_header(value: str) -> str:
    """Normalize a PresentMon CSV header for reliable lookup."""

    return "".join(
        character.lower()
        for character in value.strip().lstrip("\ufeff")
        if character.isalnum()
    )


def _find_column(
    normalized_row: Dict[str, str],
    *possible_names: str,
) -> Optional[str]:
    """Return a CSV value using multiple possible column names.

    Expects *normalized_row* to already have normalised keys
    (via ``_normalise_header``).
    """
    for name in possible_names:
        value = normalized_row.get(_normalise_header(name))

        if value is not None and value != "":
            return value

    return None


def _parse_float(value: Optional[str]) -> Optional[float]:
    """Convert a CSV value to float safely."""

    if value is None:
        return None

    cleaned = (
        value.strip()
        .replace(",", "")
        .replace(" ms", "")
        .replace(" W", "")
        .replace("%", "")
    )

    if not cleaned or cleaned.lower() in {
        "na",
        "n/a",
        "null",
        "none",
        "-",
    }:
        return None

    try:
        return float(cleaned)
    except (TypeError, ValueError):
        return None


# ── Metrics collector ────────────────────────────────────────────


_shared_instance: Optional['MetricsCollector'] = None
_shared_lock = threading.Lock()

def get_shared_metrics_collector(target_process: Optional[str] = None) -> 'MetricsCollector':
    """Get or create the singleton SharedMetricsProvider."""
    global _shared_instance
    with _shared_lock:
        if _shared_instance is None:
            _shared_instance = MetricsCollector(target_process=target_process)
        elif target_process and not _shared_instance._target_process:
            _shared_instance._target_process = target_process.strip().lower()
        return _shared_instance

class MetricsCollector:
    """
    Collect hardware and performance metrics in background threads.
    Now acts as a SharedMetricsProvider using reference counting.
    """

    def __init__(
        self,
        interval: float = 1.0,
        target_process: Optional[str] = None,
    ):
        self._interval = max(0.1, float(interval))

        self._lock = threading.Lock()

        self._snapshot: Dict[str, Any] = {
            "cpu_usage": None,
            "cpu_temp": None,
            "gpu_name": None,
            "gpu_temp": None,
            "gpu_usage": None,
            "ram_usage": None,
            "fps": None,
            "cpu_power_w": None,
            "gpu_power_w": None,
            "timestamp": 0.0,
        }

        self._gpu: Optional[GPUBackend] = None

        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._pm_process: Optional[subprocess.Popen] = None
        self._pm_thread: Optional[threading.Thread] = None
        self._pm_stop_event = threading.Event()

        self._current_cpu_w: Optional[float] = None
        self._current_gpu_w: Optional[float] = None

        self._telemetry_engine = FrameTelemetryEngine(identity_check_interval=0.25)
        self._last_processed_wall_time = 0.0
        self._last_ipc_write = 0.0
        
        self._presentmon_started = False
        
        self._consumers = 0

        self._target_process = (
            target_process
            or os.getenv("FPS_OVERLAY_TARGET_PROCESS")
            or ""
        ).strip().lower()

        atexit.register(self.stop)

    @property
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._snapshot)

    def get_metrics(self) -> Dict[str, Any]:
        return self.snapshot

    def retain(self):
        """Add a consumer and start the collector if needed."""
        with self._lock:
            self._consumers += 1
            if self._consumers == 1:
                self._start_internal()
                
    def release(self):
        """Remove a consumer and stop the collector if empty."""
        with self._lock:
            if self._consumers > 0:
                self._consumers -= 1
            if self._consumers == 0:
                self._stop_internal()

    def start(self) -> None:
        """Legacy start() - acts as a retain."""
        self.retain()

    def stop(self) -> None:
        """Legacy stop() - forces stop regardless of consumers (e.g. at exit)."""
        with self._lock:
            self._consumers = 0
            self._stop_internal()

    def _start_internal(self) -> None:
        if self._running:
            return

        self._running = True
        self._stop_event.clear()
        self._pm_stop_event.clear()

        try:
            self._gpu = create_gpu_backend()
            gpu_name = self._gpu.get_name()
            self._snapshot["gpu_name"] = gpu_name
        except Exception:
            self._gpu = None

        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        self._thread = threading.Thread(
            target=self._loop,
            name="MetricsCollector",
            daemon=True,
        )
        self._thread.start()
        self._start_presentmon()

    def _stop_internal(self) -> None:
        was_running = self._running
        self._running = False
        self._stop_event.set()
        self._pm_stop_event.set()

        if not was_running and self._pm_process is None:
            return

        self._stop_presentmon()

        if self._gpu is not None:
            try:
                self._gpu.shutdown()
            except Exception:
                pass

        if (
            self._thread is not None
            and self._thread.is_alive()
            and self._thread is not threading.current_thread()
        ):
            self._thread.join(timeout=2.0)
        self._thread = None

    def _start_presentmon(self) -> None:
        if self._presentmon_started:
            return

        presentmon_path = get_presentmon_path()
        if not os.path.isfile(presentmon_path):
            return

        try:
            self._pm_process = subprocess.Popen(
                [
                    presentmon_path,
                    "--output_stdout",
                    "--no_console_stats",
                    "--stop_existing_session",
                    "--v1_metrics",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                text=True,
                universal_newlines=True,
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._presentmon_started = True
            self._pm_thread = threading.Thread(
                target=self._read_presentmon_output,
                name="PresentMonReader",
                daemon=True,
            )
            self._pm_thread.start()
        except Exception:
            self._pm_process = None
            self._presentmon_started = False

    def _stop_presentmon(self) -> None:
        process = self._pm_process
        self._pm_process = None
        self._presentmon_started = False

        if process is not None:
            try:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                    process.wait(timeout=1.0)
                except Exception:
                    pass
            except Exception:
                pass

        reader = self._pm_thread
        if (
            reader is not None
            and reader.is_alive()
            and reader is not threading.current_thread()
        ):
            reader.join(timeout=2.0)
        self._pm_thread = None

    _IGNORED_APPS = None  # Loaded dynamically from config

    @classmethod
    def _get_ignored_apps(cls):
        if cls._IGNORED_APPS is None:
            try:
                from sentinel.game_detection_config import NON_GAME_BLACKLIST, SYSTEM_PROCESSES
                cls._IGNORED_APPS = NON_GAME_BLACKLIST | SYSTEM_PROCESSES
            except ImportError:
                cls._IGNORED_APPS = frozenset({
                    "dwm.exe", "explorer.exe", "unknown", "desktop window manager",
                    "python.exe", "pythonw.exe", "fps_optimizer.exe", "chrome.exe",
                    "msedge.exe", "firefox.exe", "brave.exe", "discord.exe",
                    "spotify.exe", "code.exe", "devenv.exe", "cmd.exe",
                    "powershell.exe", "pwsh.exe", "taskmgr.exe", "shellexperiencehost.exe",
                    "searchhost.exe", "startmenuexperiencehost.exe", "applicationframehost.exe",
                    "lockapp.exe", "notepad.exe", "calculator.exe", "slack.exe",
                    "teams.exe", "steamwebhelper.exe",
                })
        return cls._IGNORED_APPS

    def _is_target_application(self, application: str) -> bool:
        application = application.strip().lower()
        if not application or application in self._get_ignored_apps():
            return False
        if not self._target_process:
            return True
        return (
            application == self._target_process
            or os.path.basename(application) == self._target_process
        )
        
    def _find_pid_for_process(self, application: str) -> Optional[int]:
        if not application: return None
        for proc in psutil.process_iter(['pid', 'name']):
            try:
                if proc.info['name'].lower() == application.lower():
                    return proc.info['pid']
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        return None

    def _read_presentmon_output(self) -> None:
        process = self._pm_process
        if process is None or process.stdout is None:
            return

        def _handle_row(application, pid, ms_between, present_start, cpu_power, gpu_power):
            if not self._is_target_application(application or "") or pid is None:
                return

            # Bind telemetry engine to this process
            current_state = self._telemetry_engine.get_state()
            if current_state["pid"] != pid:
                self._telemetry_engine.set_target_game(
                    game_id=self._target_process or application or "Game",
                    executable=application or "Unknown.exe",
                    pid=pid
                )

            if ms_between is not None and present_start is not None:
                self._telemetry_engine.process_frame(
                    pid=pid,
                    executable=application,
                    ms_between=ms_between,
                    present_start=present_start
                )
                now = time.time()
                self._last_processed_wall_time = now

                state = self._telemetry_engine.get_state(
                    current_wall_time=now,
                    last_processed_wall_time=self._last_processed_wall_time,
                )
                if state["fps_confidence"] == "measured":
                    try:
                        from services.benchmark_logger import get_history_service, write_live_fps
                        hs = get_history_service()
                        if hs.is_session_active and hs.is_sentinel_running():
                            hs.record_fps_sample(state["fps"])
                        # Throttle live_fps.json writes to ~4Hz instead of every rendered frame
                        if now - self._last_ipc_write >= 0.25:
                            self._last_ipc_write = now
                            write_live_fps(state)
                    except Exception:
                        pass
            else:
                self._telemetry_engine.mark_error()

            if cpu_power is not None:
                with self._lock:
                    self._current_cpu_w = round(cpu_power, 1)

            if gpu_power is not None:
                with self._lock:
                    self._current_gpu_w = round(gpu_power, 1)

        try:
            # Fast zero-dict Rust CSV parser path
            if _native is not None:
                header_map = None
                for raw_line in process.stdout:
                    if self._pm_stop_event.is_set():
                        break
                    if header_map is None:
                        header_map = _native.PresentMonHeaderMap.from_line(raw_line)
                        continue
                    parsed = header_map.parse_row(raw_line)
                    if parsed is None:
                        continue
                    app, pid, ms_between, present_start, cpu_power, gpu_power = parsed
                    _handle_row(app, pid, ms_between, present_start, cpu_power, gpu_power)
                return

            # Pure-Python CSV fallback
            csv_reader = csv.reader(
                line for line in process.stdout
                if line.strip() and not line.lstrip().startswith("//")
            )
            headers = None

            for fields in csv_reader:
                if self._pm_stop_event.is_set():
                    break

                if not fields:
                    continue

                cleaned_fields = [field.strip() for field in fields]

                if headers is None:
                    normalized_headers = {_normalise_header(f) for f in cleaned_fields}
                    if "application" in normalized_headers and any(c in normalized_headers for c in ("msbetweenpresents", "msbetweenpresent", "presentstart")):
                        headers = cleaned_fields
                    continue

                if len(cleaned_fields) < len(headers):
                    continue

                row = dict(zip(headers, cleaned_fields))
                norm_row = {_normalise_header(k): v.strip() for k, v in row.items() if k is not None}
                application = _find_column(norm_row, "Application", "ApplicationName", "ProcessName")
                pid_str = _find_column(norm_row, "ProcessId", "ProcessID")

                pid = None
                try:
                    pid = int(pid_str) if pid_str else None
                except ValueError:
                    pass

                ms_between_str = _find_column(norm_row, "MsBetweenPresents", "MsBetweenPresent")
                present_start_str = _find_column(norm_row, "PresentStartTime", "PresentStart", "TimeInSeconds")
                ms_between = _parse_float(ms_between_str) if ms_between_str else None
                present_start = _parse_float(present_start_str) if present_start_str else None
                cpu_power = _parse_float(_find_column(norm_row, "CpuPowerW", "CPU Power (W)", "CpuPower", "CPU Power"))
                gpu_power = _parse_float(_find_column(norm_row, "GpuPowerW", "GPU Power (W)", "GpuPower", "GPU Power"))

                _handle_row(application, pid, ms_between, present_start, cpu_power, gpu_power)

        except Exception:
            pass

    def _loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                data: Dict[str, Any] = {}

                try:
                    data["cpu_usage"] = psutil.cpu_percent(interval=None)
                except Exception:
                    data["cpu_usage"] = None

                try:
                    data["cpu_temp"] = get_cpu_temp()
                except Exception:
                    data["cpu_temp"] = None

                if self._gpu is not None:
                    try:
                        data["gpu_name"] = self._gpu.get_name()
                    except Exception:
                        data["gpu_name"] = None

                    try:
                        data["gpu_temp"] = self._gpu.get_temperature()
                    except Exception:
                        data["gpu_temp"] = None

                    try:
                        data["gpu_usage"] = self._gpu.get_usage_percent()
                    except Exception:
                        data["gpu_usage"] = None
                else:
                    data["gpu_name"] = None
                    data["gpu_temp"] = None
                    data["gpu_usage"] = None

                try:
                    data["ram_usage"] = psutil.virtual_memory().percent
                except Exception:
                    data["ram_usage"] = None

                with self._lock:
                    telemetry_state = self._telemetry_engine.get_state(current_wall_time=time.time(), last_processed_wall_time=self._last_processed_wall_time)
                    data["fps"] = telemetry_state.get("ui_fps_text")
                    data["raw_fps"] = telemetry_state.get("fps")
                    data["telemetry"] = telemetry_state
                    data["cpu_power_w"] = self._current_cpu_w
                    data["gpu_power_w"] = self._current_gpu_w
                    data["timestamp"] = time.time()
                    self._snapshot.update(data)
                
                if self._stop_event.wait(self._interval):
                    break
        finally:
            pass
