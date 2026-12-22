import ctypes
import sys
import threading
from dataclasses import dataclass
from typing import Optional

try:
    import fps_optimizer_native as _native
except ImportError:
    _native = None


@dataclass
class TimerContext:
    """Identifies the requester of a high-resolution multimedia timer."""
    source: str = "default"
    resolution_ms: int = 1


class TimerManager:
    """
    Thread-safe manager for Windows multimedia timer resolution (timeBeginPeriod).
    Ensures balanced begin/end calls and exposes state for diagnostics.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.owns_timer: bool = False
        self.timer_period_ms: Optional[int] = None
        self.timer_request_count: int = 0
        self._owner_source: Optional[str] = None

        self._winmm = None
        if sys.platform == "win32" and _native is None:
            try:
                self._winmm = ctypes.windll.winmm
                self._winmm.timeBeginPeriod.argtypes = [ctypes.c_uint]
                self._winmm.timeBeginPeriod.restype = ctypes.c_uint
                self._winmm.timeEndPeriod.argtypes = [ctypes.c_uint]
                self._winmm.timeEndPeriod.restype = ctypes.c_uint
            except Exception:
                pass

    def begin(self, ctx_or_ms=1) -> bool:
        """Request a higher timer resolution. Accepts either an int (ms) or TimerContext."""
        if isinstance(ctx_or_ms, TimerContext):
            resolution_ms = max(1, int(ctx_or_ms.resolution_ms))
            source = ctx_or_ms.source
        else:
            resolution_ms = max(1, int(ctx_or_ms))
            source = "default"

        with self._lock:
            if self.owns_timer:
                return True

            ok = False
            if _native is not None:
                ok = bool(_native.time_begin_period(resolution_ms))
            elif self._winmm:
                ok = self._winmm.timeBeginPeriod(resolution_ms) == 0

            if ok:
                self.owns_timer = True
                self.timer_period_ms = resolution_ms
                self._owner_source = source
                self.timer_request_count += 1
                return True
            return False

    def end(self, source: Optional[str] = None) -> bool:
        """Release the timer resolution. Safe to call multiple times."""
        with self._lock:
            if not self.owns_timer or self.timer_period_ms is None:
                return True
            if source is not None and self._owner_source not in (None, source):
                return False

            ok = False
            if _native is not None:
                ok = bool(_native.time_end_period(self.timer_period_ms))
            elif self._winmm:
                ok = self._winmm.timeEndPeriod(self.timer_period_ms) == 0

            if ok:
                self.owns_timer = False
                self.timer_period_ms = None
                self._owner_source = None
                return True
            return False

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self.owns_timer

    def get_state(self) -> dict:
        with self._lock:
            return {
                "owns_timer": self.owns_timer,
                "timer_period_ms": self.timer_period_ms,
                "timer_request_count": self.timer_request_count,
                "owner_source": self._owner_source,
            }
