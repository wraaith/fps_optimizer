import subprocess
import threading
from typing import List, Dict

_service_cache_lock = threading.Lock()
_service_cache: Dict[int, List[str]] = {}

def refresh_all_service_mappings():
    """Fetches all service mappings in a single tasklist call to prevent N subprocess spawns."""
    global _service_cache
    try:
        out = subprocess.check_output(
            ["tasklist", "/svc"],
            text=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW
        )
        mapping = {}
        for line in out.splitlines():
            parts = line.split()
            # tasklist /svc format: Image Name, PID, Services
            # Example: svchost.exe 1234 AudioSrv, Dhcp
            if len(parts) >= 3 and parts[0].lower() == "svchost.exe":
                try:
                    pid = int(parts[1])
                    services_str = line.split(None, 2)[2] if len(line.split(None, 2)) > 2 else ""
                    if services_str and services_str != "N/A":
                        mapping[pid] = [s.strip() for s in services_str.split(",") if s.strip()]
                except ValueError:
                    pass
                    
        with _service_cache_lock:
            _service_cache = mapping
    except Exception:
        pass

def get_hosted_services(pid: int) -> List[str]:
    """Returns the cached services for a PID. Must call refresh_all_service_mappings first."""
    with _service_cache_lock:
        return _service_cache.get(pid, [])
