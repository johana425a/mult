"""Whole tasks with a scripted model in an installed DeepSteam. Run with the installed Python.

run.py <folder of the program> connect | tasks <name>... | lengths | log <since>
"""
import json, os, re, subprocess, sys, time, urllib.error, urllib.request
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(os.path.abspath("/tmp/e2e"))
APP = Path(sys.argv[1])
API, MODEL = "http://127.0.0.1:8011", "http://127.0.0.1:9911"
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BOOT = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); script = sys.argv[2]; sys.argv = sys.argv[2:]; "
        "runpy.run_path(script, run_name='__main__')")
TASKS = OrderedDict(
    quiz=("quiz.py", ["plain", "tex"], 120), paper=("quiz2.py", ["mimic"], 240), report=("research.py", ["plain", "native"], 240),
    chat=("chat.py", [], 400), bases=("kb.py", ["basic", "bad", "scan", "empty", "embed", "dup"], 400),
    readings=("rd_a.py", [], 300), book=("wbook.py", [], 200), course=("course.py", ["zh", "turns=16"], 240),
    sum=("solve.py", ["normal"], 100), drawing=("viz.py", ["good svg"], 100), audio=("ao.py", ["生化笔记"], 150),
    delete=("kb.py", ["del"], 60),
)


def call(method, path, body=None):
    request = urllib.request.Request(API + path, method=method, headers={"Content-Type": "application/json"},
                                     data=None if body is None else json.dumps(body).encode())
    try:
        with LOCAL.open(request, timeout=60) as answer:
            return answer.status, json.loads(answer.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")[:400]


def python(*arguments, **options):
    return [sys.executable, "-X", "utf8", "-B", "-c", BOOT, str(HERE), *arguments]


def model():
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        LOCAL.open(MODEL + "/v1/models", timeout=3).read()
        return
    except OSError:
        pass
    environment = dict(os.environ)
    environment["PATH"] = str(APP / "runtime" / "ffmpeg" / "bin") + os.pathsep + environment["PATH"]
    log = open(OUT / "fakellm.log", "ab")
    subprocess.Popen(python(str(HERE / "fakellm.py")), cwd=OUT, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    for _ in range(60):
        try:
            LOCAL.open(MODEL + "/v1/models", timeout=2).read()
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit("the scripted model did not start: " + (OUT / "fakellm.log").read_text("utf-8", "replace")[-1500:])


def connect():
    model()
    status, saved = call("GET", "/api/settings/catalog")
    catalog = saved["catalog"]
    print("services before:", {name: len(service.get("profiles") or []) for name, service in catalog["services"].items()})

    def profile(number, name, chosen, **more):
        return {"id": number, "name": name, "binding": "openai", "base_url": MODEL + "/v1", "api_key": "sk-fake", "api_version": "",
                "extra_headers": {}, "models": [chosen], **more}
    catalog["services"]["llm"].update(active_profile_id="p1", active_model_id="m1", profiles=[profile(
        "p1", "Scripted", {"id": "m1", "name": "fake", "model": "fake-model", "context_window": 128000})])
    catalog["services"]["embedding"].update(active_profile_id="e1", active_model_id="em1", profiles=[profile(
        "e1", "Scripted E", {"id": "em1", "name": "emb", "model": "fake-embedding", "dimension": "64"})])
    catalog["services"]["tts"].update(active_profile_id="t1", active_model_id="tm1", profiles=[profile(
        "t1", "Scripted V", {"id": "tm1", "name": "v", "model": "tts-1", "voice": "alloy"})])
    catalog["services"]["search"].update(active_profile_id="s1", profiles=[
        {"id": "s1", "name": "Scripted S", "provider": "searxng", "base_url": MODEL, "api_key": "", "models": []}])
    for method, path in (("PUT", "/api/settings/catalog"), ("POST", "/api/settings/apply")):
        status, said = call(method, path, {"catalog": catalog})
        print(method, path, status, said if status >= 400 else "")
    status, saved = call("GET", "/api/settings/catalog")
    print("services now:", {name: len(service.get("profiles") or []) for name, service in saved["catalog"]["services"].items()})


def tasks(names):
    model()
    worst = 0
    for name in names or TASKS:
        script, arguments, limit = TASKS[name]
        limit *= float(os.environ.get('SLOWER', 1))
        started = time.time()
        print(f"\n######## {name}: {script} {' '.join(arguments)}", flush=True)
        try:
            done = subprocess.run(python(str(HERE / script), *arguments), cwd=OUT, env={**os.environ, 'PYTHONUNBUFFERED': '1'},
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=limit)
            said, code = done.stdout, done.returncode
        except subprocess.TimeoutExpired as late:
            said, code = late.stdout or b"", "TIMEOUT"
        lines = said.decode("utf-8", "replace").splitlines()
        for line in lines[:150]:
            print("  " + line[:620])
        print(f"######## {name}: exit {code} after {time.time() - started:.0f}s ({len(lines)} lines)", flush=True)
        worst = worst or (1 if code else 0)
    return worst


def lengths():
    root = str(APP / "data")
    longest, files = [], 0
    for base, folders, names in os.walk("\\\\?\\" + root if os.name == "nt" else root):
        for name in folders + names:
            path = os.path.join(base, name).removeprefix("\\\\?\\")
            files += 1
            if len(path) >= 248:
                longest.append((len(path), path))
    print(f"{files} files and folders below data, {len(longest)} of 248 characters and more, {sum(n > 259 for n, _ in longest)} over 259")
    for length, path in sorted(longest, reverse=True)[:12]:
        print("  ", length, path)


def log(since):
    """What the services wrote that is more than information, the same line once."""
    logs = [path for place in ("data", "logs", "runtime/deeptutor-home") for path in (APP / place).rglob("deeptutor*.jsonl")]
    print("logs:", [f"{path.relative_to(APP)} {path.stat().st_size}" for path in logs])
    for path in logs:
        seen = OrderedDict()
        for line in path.read_text("utf-8", "replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if str(entry.get("level", "")).upper() not in ("WARNING", "ERROR", "CRITICAL") or str(entry.get("timestamp", ""))[:19] < since:
                continue
            text = str(entry.get("message") or "") + " | " + str(entry.get("exception") or entry.get("exc_info") or "")[-500:]
            key = re.sub(r"[0-9a-f]{6,}|\d+", "#", text)
            seen.setdefault(key, [0, entry.get("level"), entry.get("logger") or entry.get("module"), text])[0] += 1
        print(f"\n==== {path}: {len(seen)} different warnings and errors")
        for count, level, module, text in seen.values():
            print(f"  {count}x {level} {module}: {text[:900]}")
    for path in (OUT / "fakellm.log",):
        if path.exists():
            text = path.read_text("utf-8", "replace")
            print(f"\n==== {path}: {len(text)} characters, end:\n" + text[-1200:])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    what, rest = sys.argv[2], sys.argv[3:]
    if what == "connect":
        connect()
    elif what == "tasks":
        raise SystemExit(tasks(rest))
    elif what == "lengths":
        lengths()
    elif what == "log":
        log(rest[0] if rest else "")
