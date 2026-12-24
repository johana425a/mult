"""Competition-only launcher. Original integration code, 2026-10-10.

Uses official DeepTutor 1.6.14 and this project's independent Python venv.
Writable state follows the explicit local storage config when selected.
Default auth is native disabled mode: loopback only.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_paths import node_executable
from installation_identity import command_in_install
from runtime_lifecycle import atomic_record, process_rows, record_child, serialized, terminate_owned
from offline_tokenizer import configure_tokenizer_cache
from storage_paths import select_storage, set_socks_aside

ROOT = Path(__file__).resolve().parents[1]
STORAGE = select_storage(ROOT)
HOME = STORAGE.deeptutor_home
CONTENT = STORAGE.deeptutor_content
PACKAGES = ROOT / "runtime" / "deeptutor-packages"
LOGS = STORAGE.logs
STATE = STORAGE.process_root / "deeptutor-processes.json"
NATIVE_FRONTEND_MANIFEST = ROOT / "runtime" / "native-frontend.json"
NODE = node_executable().parent
FFMPEG = ROOT / "runtime" / "ffmpeg" / "bin"
API = "http://127.0.0.1:8011"
WEB = "http://127.0.0.1:3792"


def configure_environment():
    configure_tokenizer_cache(ROOT)
    # Never inherit keys or runtime roots from the personal installation.
    for name in list(os.environ):
        if name.startswith(("DEEPTUTOR_", "AUTH_", "CORS_", "POCKETBASE_", "LLM_", "EMBEDDING_")) or name.endswith("_API_KEY") or name in {"OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "BACKEND_PORT", "FRONTEND_PORT", "NEXT_PUBLIC_API_BASE", "NEXT_PUBLIC_API_BASE_EXTERNAL", "NEXT_PUBLIC_AUTH_ENABLED", "PUBLIC_API_BASE", "DISABLE_SSL_VERIFY"}:
            os.environ.pop(name, None)
    os.environ.update(STORAGE.child_environment())
    set_socks_aside()
    language = "zh" if os.environ.get("DEEPSTEAM_DEFAULT_LANGUAGE") == "zh" else "en"
    os.environ.update({
        "DEEPTUTOR_HOME": str(HOME), "DEEPTUTOR_WORKSPACE_ROOT": str(CONTENT),
        "DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS": str(CONTENT),
        "BACKEND_PORT": "8011", "FRONTEND_PORT": "3792",
        "DEEPTUTOR_VERSION_CHECK_ENABLED": "false",
        "DEEPTUTOR_API_BASE_URL": API, "NEXT_PUBLIC_API_BASE": API,
        "NEXT_TELEMETRY_DISABLED": "1", "HOSTNAME": "127.0.0.1", "PORT": "3792",
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "DEEPSTEAM_HARNESS_CORE": "1",
        "DEEPSTEAM_DEFAULT_LANGUAGE": language,
        "NEXT_PUBLIC_DEEPSTEAM_DEFAULT_LANGUAGE": os.environ.get("NEXT_PUBLIC_DEEPSTEAM_DEFAULT_LANGUAGE", language),
        "TEMP": str(STORAGE.deeptutor_temporary), "TMP": str(STORAGE.deeptutor_temporary),
    })
    os.environ["PATH"] = str(NODE) + os.pathsep + os.environ.get("PATH", "")
    # Voice input, local videos and audio overviews start "ffmpeg" by name. The
    # app ships one for the lesson renderer; an ffmpeg of the person's own wins.
    if FFMPEG.is_dir() and str(FFMPEG) not in os.environ["PATH"].split(os.pathsep):
        os.environ["PATH"] += os.pathsep + str(FFMPEG)
    os.environ["PYTHONPATH"] = os.pathsep.join((str(PACKAGES), str(ROOT)))
    # Embedded Python's ._pth already lists these paths after site-packages.
    # Move them, rather than merely checking membership, so the app has one
    # authoritative implementation instead of silently importing a stale copy.
    for path in (str(ROOT), str(PACKAGES)):
        while path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
    STORAGE.prepare(HOME, CONTENT, LOGS, STORAGE.deeptutor_temporary, STORAGE.cache)


def initialize():
    configure_environment()
    from deeptutor.services.setup import init_user_directories
    from deeptutor.services.config import get_runtime_settings_service
    init_user_directories()
    settings = get_runtime_settings_service()
    marker = HOME / ".contest-initialized"
    system = settings.load_system(include_process_overrides=False)
    system.update(backend_port=8011, frontend_port=3792, version_check_enabled=False,
                  cors_origins=[WEB, "http://127.0.0.1:3791"])
    if not marker.exists():
        system["sandbox_allow_subprocess"] = False
    settings.save_system(system)
    if not marker.exists():
        auth = settings.load_auth(include_process_overrides=False)
        auth.update(enabled=False, cookie_secure=False)
        settings.save_auth(auth)
        # Preserve native settings UI, but importing documents must not silently
        # invoke a remote captioning model before a user configures a provider.
        parsing = settings.load_document_parsing(include_process_overrides=False)
        parsing.update(image_caption=False, engine="text_only")
        settings.save_document_parsing(parsing)
        marker.write_text("Isolated competition installation; native auth disabled on loopback.\n", encoding="utf-8")
    enabled = bool(settings.load_auth(include_process_overrides=False).get("enabled"))
    os.environ["DEEPTUTOR_AUTH_ENABLED"] = str(enabled).lower()
    os.environ["AUTH_ENABLED"] = str(enabled).lower()
    os.environ["NEXT_PUBLIC_AUTH_ENABLED"] = str(enabled).lower()
    return enabled


def probe(url):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=3) as response:
            return response.status
    except Exception:
        return None


def bootstrap_dependencies():
    """Install official pinned packages into an independent venv.

    Kept for source users. The installer provisions clean runtime packages;
    normal start never downloads or copies another application's dependencies.
    """
    import venv
    target = ROOT / "runtime" / "deeptutor-venv"
    venv.EnvBuilder(with_pip=True).create(target)
    # Keep workstation pip sources out of the bootstrap and its build workers.
    # --isolated alone still allows global and per-venv configuration files.
    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    environment["PIP_CONFIG_FILE"] = os.devnull
    if os.environ.get("PIP_PROXY"):
        environment.setdefault("HTTPS_PROXY", os.environ["PIP_PROXY"])
    if os.environ.get("PIP_CERT"):
        environment.setdefault("REQUESTS_CA_BUNDLE", os.environ["PIP_CERT"])
    client_cert = ["--client-cert", os.environ["PIP_CLIENT_CERT"]] if os.environ.get("PIP_CLIENT_CERT") else []
    subprocess.run([str(target / "Scripts" / "python.exe"), "-I", "-B", "-m", "pip", "--isolated", "install",
                    "--index-url", "https://pypi.org/simple", *client_cert, "deeptutor==1.6.14",
                    "-r", str(ROOT / "requirements-demo.txt")], check=True, env=environment)
    report = {"source": "https://pypi.org/simple", "package": "deeptutor==1.6.14",
              "destination": str(target), "personal_home_content_or_credentials_copied": False}
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "deeptutor-runtime-bootstrap.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


def owned_process(item):
    import psutil
    try:
        process = psutil.Process(item["pid"])
        if abs(process.create_time() - item["created"]) > 0.01:
            return None
        command = process.cmdline()
        if item.get("name") == "backend":
            if not command_in_install(command[1:], ROOT / "scripts" / "deeptutor_backend.py"):
                return None
        elif item.get("name") == "frontend":
            if not command_in_install(command[1:], ROOT):
                return None
        else:
            return None
        return process
    except psutil.NoSuchProcess:
        return None


def status():
    configure_environment()
    import psutil
    state = process_rows(STATE)
    listeners = [{"address": c.laddr.ip, "port": c.laddr.port, "pid": c.pid}
                 for c in psutil.net_connections(kind="inet")
                 if c.status == "LISTEN" and c.laddr.port in (8011, 3792)]
    result = {"frontend_http": probe(WEB), "backend_http": probe(API + "/api/auth/status"),
              "listeners": listeners, "managed": [{**p, "owned_alive": owned_process(p) is not None} for p in state],
              "home": str(HOME), "content": str(CONTENT), "version": "1.6.14"}
    if NATIVE_FRONTEND_MANIFEST.exists():
        manifest, _ = read_native_frontend(NATIVE_FRONTEND_MANIFEST)
        result.update(frontend_mode="native-source", native_build_id=manifest["build_id"])
    else:
        result["frontend_mode"] = "missing"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if any(c["address"] != "127.0.0.1" for c in listeners):
        raise SystemExit("Unexpected non-loopback listener. Stop the competition services.")
    return result


@serialized(lambda: (STORAGE, STATE.with_suffix(".lock")))
def start(*, coordinated=False):
    ports = {"backend": 8011, "frontend": 3792}
    # A prior session can still own just one half. Leave that PID in its
    # original desktop claim and record it alongside the replacement.
    retained = {p["name"]: p for p in process_rows(STATE)
                if p.get("name") in ports and owned_process(p) is not None}
    if retained.keys() == ports.keys():
        return None if coordinated else status()
    for name, port in ports.items():
        if name in retained:
            continue
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(f"Port {port} belongs to another process; not replacing it.")
    initialize()
    backend_code = ('import sys,runpy; sys.path.insert(0, ' + repr(str(ROOT / "scripts")) + '); '
                    'runpy.run_path(' + repr(str(ROOT / "scripts" / "deeptutor_backend.py")) + ', run_name="__main__")')
    commands = []
    if "backend" not in retained:
        commands.append(("backend", [sys.executable, "-I", "-B", "-c", backend_code], HOME))
    if "frontend" not in retained:
        frontend = resolve_frontend()
        commands.append(("frontend", frontend.command, frontend.cwd))
    processes = list(retained.values())
    for name, command, cwd in commands:
        with (LOGS / ("deeptutor-" + name + ".log")).open("ab") as output:
            child = subprocess.Popen(command, cwd=cwd, env=os.environ.copy(), stdin=subprocess.DEVNULL,
                                     stdout=output, stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        processes.append(record_child(STATE, child, previous=processes, name=name))
    if coordinated:
        return  # The portal waits for all six services under one health deadline.
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if any(owned_process(p) is None for p in processes):
            raise RuntimeError("A service exited. Inspect logs/deeptutor-*.log.")
        if probe(API + "/api/auth/status") == 200 and probe(WEB) == 200:
            return status()
        time.sleep(1)
    raise RuntimeError("Startup is not healthy yet; inspect logs and status before restarting.")


def read_native_frontend(manifest_path):
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    root = Path(manifest["root"])
    if not root.is_absolute():
        root = ROOT / root
    root = root.resolve()
    permitted = (ROOT / "runtime" / "native-frontends").resolve()
    if not root.is_relative_to(permitted) or not (root / "server.js").is_file():
        raise ValueError("Native frontend must be a complete staged build inside this project.")
    if manifest.get("api_base") != API:
        raise ValueError("Native frontend build targets a different backend.")
    return manifest, root


def resolve_frontend():
    if not NATIVE_FRONTEND_MANIFEST.exists():
        # The stock DeepTutor screens are not DeepSteam's and are not shipped (ADR 0027).
        raise RuntimeError("DeepSteam's screens are missing. Repair or reinstall DeepSteam.")
    from deeptutor.runtime.launcher import FrontendRuntime
    _, root = read_native_frontend(NATIVE_FRONTEND_MANIFEST)
    # Native auth status is fetched by the browser at runtime; the Next
    # proxy prefers DEEPTUTOR_AUTH_ENABLED exported by initialize().
    return FrontendRuntime("native-source", [str(NODE / "node.exe"), str(root / "server.js")], root)


@serialized(lambda: (STORAGE, STATE.with_suffix(".lock")))
def activate_native_frontend(manifest_path):
    """Switch only the owned frontend; leave backend process/data untouched."""
    initialize()
    manifest, new_root = read_native_frontend(manifest_path)
    if not STATE.exists():
        raise RuntimeError("Start the existing instance before activating a staged frontend.")
    state = json.loads(STATE.read_text(encoding="utf-8"))
    backend_before = [dict(p) for p in state["processes"] if p["name"] == "backend"]
    frontend = next((p for p in state["processes"] if p["name"] == "frontend"), None)
    process = owned_process(frontend) if frontend else None
    if process is None:
        raise RuntimeError("Existing frontend ownership cannot be verified; no process was stopped.")
    import psutil
    old_command = process.cmdline()
    old_cwd = process.cwd()
    children = process.children(recursive=True)
    for member in children + [process]:
        try:
            member.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(children + [process], timeout=8)
    if alive:
        raise RuntimeError("Previous owned frontend has not stopped; refusing a replacement.")

    def launch(command, cwd):
        with (LOGS / "deeptutor-frontend.log").open("ab") as output:
            child = subprocess.Popen(command, cwd=cwd, env=os.environ.copy(), stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        entry = record_child(STATE, child, previous=backend_before, name="frontend")
        state["processes"] = [*backend_before, entry]
        return child

    child = launch([str(NODE / "node.exe"), str(new_root / "server.js")], new_root)
    ready = False
    for _ in range(30):
        if child.poll() is not None:
            break
        if probe(WEB + "/chat") == 200 and probe(WEB + "/education") == 200:
            ready = True
            break
        time.sleep(1)
    if not ready:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=8)
        launch(old_command, old_cwd)
        raise RuntimeError("New native frontend failed health checks; original frontend was relaunched.")
    if NATIVE_FRONTEND_MANIFEST.exists():
        prior = NATIVE_FRONTEND_MANIFEST.with_name("native-frontend-before-" + str(time.time_ns()) + ".json")
        shutil.copy2(NATIVE_FRONTEND_MANIFEST, prior)
    atomic_record(NATIVE_FRONTEND_MANIFEST, manifest)
    report = {"build_id": manifest["build_id"], "previous_frontend_command": old_command,
              "new_frontend_command": [str(NODE / "node.exe"), str(new_root / "server.js")],
              "backend_before": backend_before,
              "backend_after": [p for p in state["processes"] if p["name"] == "backend"],
              "backend_process_preserved": all(owned_process(p) is not None for p in backend_before)}
    (ROOT / "reports" / "native-ui-runtime-activation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return status()


@serialized(lambda: (STORAGE, STATE.with_suffix(".lock")))
def stop():
    if not STATE.exists():
        return
    for item in process_rows(STATE, strict=True):
        process = owned_process(item)
        if process is None:
            continue
        terminate_owned(process)
    STATE.unlink()
    print("Competition DeepTutor stopped; saved learning data preserved.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "start", "stop", "status", "bootstrap-dependencies", "activate-native"])
    parser.add_argument("manifest", nargs="?")
    parser.add_argument("--coordinated", action="store_true")
    args = parser.parse_args()
    if args.action == "activate-native":
        if not args.manifest:
            parser.error("activate-native requires a staged build manifest")
        activate_native_frontend(args.manifest)
    elif args.action == "start":
        start(coordinated=args.coordinated)
    else:
        {"init": initialize, "stop": stop, "status": status,
         "bootstrap-dependencies": bootstrap_dependencies}[args.action]()
