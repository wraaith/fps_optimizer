from typing import Any, Dict


class SafetyManager:
    """Evaluates telemetry guardrails before executing an intervention."""

    def is_safe_to_intervene(self, metrics: Dict[str, Any], intervention_name: str) -> bool:
        """Determines if applying an intervention is safe based on available telemetry."""
        if not metrics:
            return True

        cpu_temp = metrics.get("cpu_temp")
        if isinstance(cpu_temp, (int, float)) and cpu_temp >= 95.0:
            return False

        cpu_usage = metrics.get("cpu_usage", metrics.get("cpu_percent"))
        if intervention_name in ("clear_standby_memory", "trim_all_working_sets"):
            if isinstance(cpu_usage, (int, float)) and cpu_usage >= 98.0:
                return False
            ram_pct = metrics.get("ram_usage", metrics.get("mem_percent"))
            if isinstance(ram_pct, (int, float)) and ram_pct < 20.0:
                return False

        return True
