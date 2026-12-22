import logging
import queue
import threading
import tkinter as tk
from typing import Callable

logger = logging.getLogger(__name__)


class SafeViewMixin:
    """
    Mixin for CustomTkinter views providing lifecycle-safe, thread-safe UI callbacks
    with automatic pruning and guaranteed cancellation upon destroy().
    """

    def _init_safe_view(self):
        self._is_destroyed = False
        self._after_ids = set()
        self._after_lock = threading.Lock()
        self._ui_queue = queue.Queue()
        self._pump_scheduled = False

    def _drain_ui_queue(self):
        with self._after_lock:
            self._pump_scheduled = False
        if self._is_destroyed:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        while True:
            try:
                callback, args, kwargs = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback(*args, **kwargs)
            except tk.TclError:
                pass
            except Exception as e:
                cb_name = getattr(callback, "__name__", repr(callback))
                logger.exception("UI callback error in %s: %s", cb_name, e)

    def schedule_ui_callback(self, delay_ms: int, callback: Callable, *args, **kwargs) -> str:
        """Schedule a callback safely from either the main thread or background threads."""
        if getattr(self, "_is_destroyed", True):
            return ""

        if threading.current_thread() is not threading.main_thread() and delay_ms <= 0:
            self._ui_queue.put((callback, args, kwargs))
            with self._after_lock:
                if self._pump_scheduled:
                    return "queued"
                self._pump_scheduled = True
            try:
                after_id = self.after(0, self._drain_ui_queue)
                with self._after_lock:
                    self._after_ids.add(after_id)
                return after_id
            except Exception:
                with self._after_lock:
                    self._pump_scheduled = False
                return ""

        holder = [None]

        def _safe_wrapper():
            aid = holder[0]
            if aid is not None:
                with self._after_lock:
                    self._after_ids.discard(aid)
            if getattr(self, "_is_destroyed", True):
                return
            try:
                if not self.winfo_exists():
                    return
                callback(*args, **kwargs)
            except tk.TclError:
                pass
            except Exception as e:
                cb_name = getattr(callback, "__name__", repr(callback))
                logger.exception("UI callback error in %s: %s", cb_name, e)

        try:
            if not self.winfo_exists():
                return ""
            after_id = self.after(delay_ms, _safe_wrapper)
            holder[0] = after_id
            with self._after_lock:
                self._after_ids.add(after_id)
            return after_id
        except tk.TclError:
            return ""
        except Exception:
            return ""

    def cancel_all_ui_callbacks(self):
        """Cancel all pending scheduled UI callbacks."""
        with self._after_lock:
            ids = list(self._after_ids)
            self._after_ids.clear()
            self._pump_scheduled = False
        for after_id in ids:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
            except Exception:
                pass
        if hasattr(self, "_ui_queue"):
            while True:
                try:
                    self._ui_queue.get_nowait()
                except queue.Empty:
                    break

    def destroy(self):
        """Mark view destroyed, cancel all callbacks, and destroy the underlying widget."""
        if getattr(self, "_is_destroyed", False):
            return
        self._is_destroyed = True
        self.cancel_all_ui_callbacks()
        try:
            super().destroy()
        except tk.TclError:
            pass
        except Exception:
            pass
