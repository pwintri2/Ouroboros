import docker
import os
import tempfile
import time
import uuid
import requests
from controller.reflector import Reflector


def _workspace_dir() -> str:
    return os.path.abspath(
        os.getenv("WINTRIP_WORKSPACE")
        or os.path.join(os.path.dirname(__file__), "..")
    )


def _to_host_path(container_path: str) -> str:
    """Translate container-local /workspace paths to host paths for Docker-out-of-Docker bind mounts."""
    abs_path = os.path.abspath(container_path)
    host_ws = (os.getenv("WINTRIP_HOST_WORKSPACE") or "").strip()
    if not host_ws:
        return abs_path
    ws = _workspace_dir()
    if abs_path == ws:
        return os.path.abspath(host_ws)
    prefix = ws + os.sep
    if abs_path.startswith(prefix):
        rel = os.path.relpath(abs_path, ws)
        return os.path.join(os.path.abspath(host_ws), rel)
    return abs_path


def _sandbox_temp_dir() -> str:
    """Return a host-visible temp directory when running inside a Docker backend container."""
    host_ws = (os.getenv("WINTRIP_HOST_WORKSPACE") or "").strip()
    if host_ws:
        shared_tmp = os.path.join(_workspace_dir(), "tmp", "sandbox")
        try:
            os.makedirs(shared_tmp, exist_ok=True)
        except OSError:
            pass
        if os.path.isdir(shared_tmp):
            return shared_tmp
    return tempfile.gettempdir()

# ---------------------------------------------------------------------------
# Sandbox hardening defaults (Phase 7.X — wintrip-soc-008)
# ---------------------------------------------------------------------------
# Alle code-executie containers draaien met deze beveiligingslimieten.
# web_ingest en network-dependent tools geven allow_network=True mee.
_SANDBOX_DEFAULTS = {
    "image":           "python:3.10-slim",
    "network_disabled": True,           # netwerk standaard UIT (expliciet opt-in)
    "mem_limit":       "256m",          # geheugen hard cap
    "memswap_limit":   "256m",          # swap eveneens begrensd
    "cpu_period":      100_000,         # 100ms scheduling window
    "cpu_quota":       50_000,          # max 50% van één CPU-kern
    "pids_limit":      64,              # max 64 processen (fork-bomb preventie)
    "read_only":       True,            # rootfs read-only (schrijven alleen via volumes)
    "tmpfs":           {"/tmp": "size=64m,mode=1777"},  # writable /tmp in geheugen
    "security_opt":    ["no-new-privileges:true"],
    "detach":          True,
}


class SandboxExecutor:
    def __init__(self):
        print("🛡️  [Sandbox]: Initialisatie van de Virtuele Quarantaine...")
        self.reflector = None
        try:
            self.client = docker.from_env()
            self.client.ping()
            print("✅ [Sandbox]: Docker connectie succesvol. De kooi is klaar.")
            self._ensure_image("python:3.10-slim")
        except Exception as e:
            print(f"❌ [Sandbox FOUT]: Kan Docker niet bereiken. Draait Docker Desktop? Error: {e}")
            self.client = None

    def _ensure_image(self, image_name):
        try:
            self.client.images.get(image_name)
        except docker.errors.ImageNotFound:
            print(f"⏳ [Sandbox]: Basis image '{image_name}' wordt gedownload. Dit duurt even...")
            self.client.images.pull(image_name)
            print(f"✅ [Sandbox]: Image '{image_name}' klaar voor gebruik.")

    def run_python_code(self, code: str, timeout: int = 15, return_dict: bool = False,
                        task_name: str = "Sandbox Execution", allow_network: bool = False):
        """
        Draait AI-gegeneerde Python code in een tijdelijke, geïsoleerde container.
        """
        if not self.client:
            msg = "FOUT: Sandbox (Docker) is niet beschikbaar of draait niet."
            return {"status": "error", "logs": msg, "exit_code": -1, "timed_out": False, "error_type": "docker_offline", "duration_seconds": 0.0} if return_dict else msg

        print("\n" + "="*40)
        print("🚧 [Sandbox]: AI Code wordt in quarantaine geplaatst...")
        
        sandbox_tmp = _sandbox_temp_dir()
        script_path = os.path.join(sandbox_tmp, f"sandbox_{uuid.uuid4().hex}.py")
        with open(script_path, mode="w", encoding="utf-8") as temp_script:
            temp_script.write(code)

        container = None
        started_at = time.time()
        
        result_dict = {
            "status": "pending",
            "logs": "",
            "exit_code": -1,
            "timed_out": False,
            "error_type": None,
            "duration_seconds": 0.0
        }
        
        try:
            # Veilige datatunnel maken indien deze niet bestaat
            data_dir = os.path.abspath(os.path.join(_workspace_dir(), "data", "speeltuin"))
            os.makedirs(data_dir, exist_ok=True)
            host_script_path = _to_host_path(script_path)
            host_data_dir = _to_host_path(data_dir)
            
            print("⚙️  [Sandbox]: Container wordt opgestart en code wordt uitgevoerd...")
            # Bouw hardened container-configuratie op basis van _SANDBOX_DEFAULTS
            container_config = dict(_SANDBOX_DEFAULTS)
            container_config["command"] = "python /script.py"
            container_config["volumes"] = {
                host_script_path: {"bind": "/script.py", "mode": "ro"},
                host_data_dir:    {"bind": "/app/data",  "mode": "rw"},
            }
            # Netwerk: alleen inschakelen als de aanroeper dat expliciet vraagt
            # (bijv. web_ingest). Code-executie altijd netwerk-loos.
            container_config["network_disabled"] = not allow_network

            container = self.client.containers.run(**container_config)
            
            # Wacht op de container met harde read timeout protectie
            result = container.wait(timeout=timeout)
            result_dict["exit_code"] = result.get('StatusCode', -1)
            result_dict["logs"] = container.logs().decode('utf-8', errors='replace')
            
            if result_dict["exit_code"] == 0:
                result_dict["status"] = "success"
                print("✅ [Sandbox]: Code succesvol uitgevoerd zonder errors.")
            else:
                result_dict["status"] = "error"
                result_dict["error_type"] = "runtime_error"
                print("⚠️ [Sandbox]: Code is gecrasht in de container!")
                
        except Exception as e:
            error_str = str(e).lower()
            if "timed out" in error_str or "timeout" in error_str:
                result_dict["status"] = "timeout"
                result_dict["timed_out"] = True
                result_dict["error_type"] = "ReadTimeout"
                print(f"⏳ [Sandbox]: Tijdslimiet ({timeout}s) verstreken! Oneindige loop of slow process. Container wordt getermineerd...")
                try:
                    container.kill()
                    result_dict["logs"] = container.logs().decode('utf-8', errors='replace')
                except Exception:
                    result_dict["logs"] = "[Time-out: Geen terminal logs beschikbaar na geforceerde stop]"
            else:
                result_dict["status"] = "error"
                result_dict["error_type"] = "fatal_sandbox_error"
                result_dict["logs"] = f"[SANDBOX FATAL ERROR]: {str(e)}"
                print(f"💥 [Sandbox KRIEKIE]: {str(e)}")
            
        finally:
            result_dict["duration_seconds"] = round(time.time() - started_at, 2)
            
            if container:
                try:
                    container.remove(force=True)
                    print("🗑️  [Sandbox]: Container vernietigd.")
                except Exception:
                    pass
                    
            if os.path.exists(script_path):
                os.remove(script_path)
                
        # Integratie: Sla falende traces op in geheugen via Reflector
        if result_dict["status"] in ["error", "timeout"]:
            if not self.reflector:
                self.reflector = Reflector()
            print(f"🪞 [Sandbox]: Failover log opslaan voor latere inspectie...")
            self.reflector.evaluate_action(
                task_name=f"{task_name} ({result_dict['error_type']})",
                result_raw_output=result_dict["logs"],
                expected_outcome=f"Exit code 0 binnen {timeout} seconden"
            )
            
        print("="*40 + "\n")
        
        # Compatibiliteitslaag zodat huidige aanroepende code via Virtual_team of router.py niet crasht
        if not return_dict:
            if result_dict["status"] == "success":
                return result_dict["logs"].strip()
            elif result_dict["status"] == "timeout":
                return f"[SANDBOX TIME-OUT na {result_dict['duration_seconds']}s]:\n{result_dict['logs']}".strip()
            else:
                return f"[SANDBOX ERROR (Code {result_dict['exit_code']})]:\n{result_dict['logs']}".strip()
                
        return result_dict
