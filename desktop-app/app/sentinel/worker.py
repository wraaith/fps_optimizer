import threading
import logging
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class ManagedWorker:
    """A lifecycle-managed background worker thread with synchronized state transitions."""

    def __init__(
        self,
        name: str,
        work_fn: Callable,
        interval: float = 1.0,
        cleanup_fn: Optional[Callable] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ):
        self.name = name
        self.work_fn = work_fn
        self.interval = interval
        self.cleanup_fn = cleanup_fn
        self.on_error = on_error

        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()  # Set = running, Clear = paused

        self.thread: Optional[threading.Thread] = None
        self.lock = threading.Lock()
        self.status = "IDLE"  # IDLE, RUNNING, PAUSED, STOPPING, STOPPED, ERROR

    def start(self) -> bool:
        with self.lock:
            if self.status in ("RUNNING", "PAUSED") and self.thread and self.thread.is_alive():
                return False
            if self.thread and self.thread.is_alive():
                return False

            self.stop_event.clear()
            self.pause_event.set()
            self.status = "RUNNING"

            self.thread = threading.Thread(target=self._run, name=self.name, daemon=True)
            self.thread.start()
            return True

    def stop(self, timeout: float = 5.0):
        with self.lock:
            if self.status in ("IDLE", "STOPPED"):
                return
            self.status = "STOPPING"
            self.stop_event.set()
            self.pause_event.set()  # Wake up if paused
            thread = self.thread

        if thread and thread.is_alive() and threading.current_thread() != thread:
            thread.join(timeout=timeout)
            if thread.is_alive():
                logger.warning("Worker %s did not terminate cleanly within %ss", self.name, timeout)

        with self.lock:
            if self.status == "STOPPING":
                self.status = "STOPPED"

    def pause(self):
        with self.lock:
            if self.status == "RUNNING":
                self.pause_event.clear()
                self.status = "PAUSED"

    def resume(self):
        with self.lock:
            if self.status == "PAUSED":
                self.pause_event.set()
                self.status = "RUNNING"

    def _run(self):
        try:
            while not self.stop_event.is_set():
                self.pause_event.wait()
                if self.stop_event.is_set():
                    break
                self.work_fn()
                self.stop_event.wait(self.interval)
        except Exception as e:
            logger.exception("Unhandled exception in worker %s: %s", self.name, e)
            with self.lock:
                self.status = "ERROR"
            if self.on_error is not None:
                try:
                    self.on_error(e)
                except Exception:
                    pass
        finally:
            if self.cleanup_fn:
                try:
                    self.cleanup_fn()
                except Exception as e:
                    logger.exception("Error in cleanup for worker %s: %s", self.name, e)
            with self.lock:
                if self.status != "ERROR":
                    self.status = "STOPPED"
