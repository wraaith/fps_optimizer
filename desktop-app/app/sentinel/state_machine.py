import threading
from collections import deque
from datetime import datetime
from typing import Deque, Dict, Any
from .models import SentinelState


class StateMachine:
    """Thread-safe Sentinel state machine with type validation and transition history."""

    def __init__(self, initial_state: SentinelState = SentinelState.IDLE):
        self._lock = threading.Lock()
        self._current_state = initial_state
        self._history: Deque[Dict[str, Any]] = deque(maxlen=100)

    @property
    def current_state(self) -> SentinelState:
        with self._lock:
            return self._current_state

    @current_state.setter
    def current_state(self, new_state: SentinelState) -> None:
        self.transition_to(new_state)

    def transition_to(self, new_state: SentinelState, reason: str = "") -> bool:
        """Validate and transition to ``new_state`` under lock."""
        if not isinstance(new_state, SentinelState):
            raise TypeError(f"Expected SentinelState, got {type(new_state).__name__}")
        with self._lock:
            prev = self._current_state
            if prev == new_state:
                return False
            self._current_state = new_state
            self._history.append({
                "from": prev.name,
                "to": new_state.name,
                "reason": reason,
                "timestamp": datetime.now().isoformat(),
            })
            return True

    def get_history(self) -> list:
        with self._lock:
            return list(self._history)
