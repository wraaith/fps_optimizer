from typing import Any, Dict

class SafetyManager:
    """Evaluates basic safety guardrails before executing an intervention."""

    def is_safe_to_intervene(self, metrics: Dict[str, Any], intervention_name: str) -> bool:
        """Determines if applying an intervention is currently safe based on telemetry."""
        if not metrics:
            return True

        # Avoid trimming/flushing memory when system is already critically starved on CPU
        # or reporting an explicit thermal limit flag.
        if metrics.get("thermal_throttling"):
            return False

        cpu_temp = metrics.get("cpu_temp")
        if isinstance(cpu_temp, (int, float)) and cpu_temp >= 95.0:
            return False

        if intervention_name in ("clear_standby_memory", "trim_all_working_sets"):
            ram_pct = metrics.get("ram_usage")
            # Avoid unnecessary working-set thrash when memory is already plentiful
            if isinstance(ram_pct, (int, float)) and ram_pct < 20.0:
                return False

        return True
