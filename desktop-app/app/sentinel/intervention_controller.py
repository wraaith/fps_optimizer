from typing import Optional, Dict, Any
from .models import SentinelMode
from .state_machine import StateMachine
from .safety_manager import SafetyManager

class InterventionController:
    """The sole owner for executing optimizations during an active Sentinel session."""
    
    _instance: Optional['InterventionController'] = None

    @classmethod
    def get_instance(cls) -> 'InterventionController':
        if cls._instance is None:
            import threading
            if not hasattr(cls, "_singleton_lock"):
                cls._singleton_lock = threading.Lock()
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = InterventionController()
        return cls._instance

    def __init__(self):
        self.state_machine = StateMachine()
        self.safety = SafetyManager()
        self.mode = SentinelMode.MONITOR_ONLY
        self.active_interventions = []
        self.token_manager = None
        
    def set_mode(self, mode: SentinelMode):
        self.mode = mode
        
    def request_intervention(self, intervention_name: Any, args: Dict[str, Any] = None) -> Dict[str, Any]:
        """Requests execution of an intervention, gated by mode and safety."""
        args = args or {}
        name_str = intervention_name if isinstance(intervention_name, str) else getattr(intervention_name, "name", "unknown")
        
        is_sentinel_running = args.get("is_sentinel_running", True)
        
        # Controller enforcement: reject real process cleanup before mode-specific logic whenever Sentinel is running
        is_dry_run = args.get("dry_run", True)
        if name_str == "process_cleanup" and is_sentinel_running and not is_dry_run:
            return {
                "status": "blocked",
                "operation": "process_cleanup",
                "reason": "Sentinel is active",
                "system_changed": False,
                "rollback_available": False,
                "details": {}
            }

        # MONITOR_ONLY blocks all interventions EXCEPT process_cleanup when the service is stopped
        if self.mode == SentinelMode.MONITOR_ONLY:
            if not (name_str == "process_cleanup" and not is_sentinel_running):
                return {
                    "status": "blocked",
                    "operation": name_str,
                    "reason": "MONITOR_ONLY",
                    "system_changed": False,
                    "rollback_available": False,
                    "details": {}
                }

        # Evaluate safety gate when telemetry metrics are supplied
        metrics = args.get("metrics") or {}
        if not self.safety.is_safe_to_intervene(metrics, name_str):
            return {
                "status": "blocked",
                "operation": name_str,
                "reason": "Safety gate rejected intervention",
                "system_changed": False,
                "rollback_available": False,
                "details": {}
            }

        # Legacy typed interventions
        if name_str == "dns":
            from .interventions.legacy_interventions import DNSIntervention
            return DNSIntervention().execute(args).to_dict()
        elif name_str == "power_plan":
            from .interventions.legacy_interventions import PowerPlanIntervention
            return PowerPlanIntervention().execute(args).to_dict()
        elif name_str == "process_cleanup":
            from .interventions.legacy_interventions import ProcessCleanupIntervention
            tm = getattr(self, "token_manager", None) or args.get("token_manager")
            return ProcessCleanupIntervention(token_manager=tm).execute(args).to_dict()

        # Real system optimization interventions
        if name_str == "clear_standby_memory":
            try:
                from optimize.optimizer_service import clear_standby_memory as _clear_standby
                res = _clear_standby()
                ok = bool(res.get("success", False))
                return {
                    "status": "applied" if ok else "failed",
                    "operation": name_str,
                    "reason": None if ok else (res.get("error") or "Failed to clear standby memory"),
                    "system_changed": ok,
                    "rollback_available": False,
                    "details": res,
                }
            except Exception as e:
                return {
                    "status": "failed",
                    "operation": name_str,
                    "reason": str(e),
                    "system_changed": False,
                    "rollback_available": False,
                    "details": {},
                }
        elif name_str == "trim_all_working_sets":
            try:
                from optimize.optimizer_service import trim_all_working_sets as _trim_ws
                res = _trim_ws(exclude_pids=args.get("exclude_pids"))
                return {
                    "status": "applied",
                    "operation": name_str,
                    "system_changed": res.get("trimmed", 0) > 0,
                    "rollback_available": False,
                    "details": res,
                }
            except Exception as e:
                return {
                    "status": "failed",
                    "operation": name_str,
                    "reason": str(e),
                    "system_changed": False,
                    "rollback_available": False,
                    "details": {},
                }
        elif name_str == "lower_background_priority":
            try:
                from optimize.optimizer_service import lower_background_priority as _lower_prio
                res = _lower_prio(exclude_pids=args.get("exclude_pids"))
                return {
                    "status": "applied",
                    "operation": name_str,
                    "system_changed": res.get("lowered", 0) > 0,
                    "rollback_available": False,
                    "details": res,
                }
            except Exception as e:
                return {
                    "status": "failed",
                    "operation": name_str,
                    "reason": str(e),
                    "system_changed": False,
                    "rollback_available": False,
                    "details": {},
                }

        # Reject unknown string interventions instead of fabricating success
        if isinstance(intervention_name, str):
            return {
                "status": "failed",
                "operation": name_str,
                "reason": f"Unsupported intervention: {name_str}",
                "system_changed": False,
                "rollback_available": False,
                "details": {}
            }
            
        # For Phase 4 object interventions
        if hasattr(intervention_name, "execute"):
            try:
                res = intervention_name.execute()
                if hasattr(res, "to_dict"):
                    return res.to_dict()
                return res
            except Exception as e:
                return {
                    "status": "failed",
                    "operation": name_str,
                    "reason": str(e),
                    "system_changed": False,
                    "rollback_available": False,
                    "details": {}
                }
                
        return {
            "status": "failed",
            "operation": name_str,
            "reason": "Unknown intervention type",
            "system_changed": False,
            "rollback_available": False,
            "details": {}
        }
        
    def check_legacy_allowed(self, action_name: str) -> bool:
        """Gate legacy calls. If Sentinel is active and in Monitor Only, reject."""
        if self.mode == SentinelMode.MONITOR_ONLY:
            return False
        return True
