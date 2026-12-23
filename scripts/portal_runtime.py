"""Launch only competition services, never the user's personal learning app."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_paths import python_executable
from offline_tokenizer import configure_tokenizer_cache
from storage_paths import select_storage
from installation_identity import command_in_install
from runtime_lifecycle import process_rows, record_child, serialized, terminate_owned

ROOT = Path(__file__).resolve().parents[1]
PYTHON = python_executable('portal')
STORAGE = select_storage(ROOT)
STATE = STORAGE.process_root / 'portal-process.json'
LOG = STORAGE.logs / 'portal.log'
URL = 'http://127.0.0.1:3791'
EXPECTED_PORTS = {3791, 3792, 3793, 3794, 8011}
STARTUP_TIMEOUT = 180
SERVICE_PORTS = {'portal': 3791, 'deeptutor_ui': 3792, 'openmaic': 3793,
                 'renderer': 3794, 'harness': 3796,
                 'deeptutor_api': 8011}


def harness_installed():
    """An installed helper makes the sidecar a required service, not a demo."""
    return (ROOT / 'scripts' / 'harness_runtime.py').is_file()


def http_ready(url, timeout=3):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def harness_ready(timeout=3):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:3796/health', timeout=timeout) as response:
            body = json.load(response)
            return response.status == 200 and body.get('healthy') is True
    except Exception:
        return False


def startup_ready(result):
    """A recorded process or an empty service dictionary is not readiness."""
    services = result.get('services', {}).get('services', {})
    # Model credentials are optional at launch. Connecting a provider is a
    # user operation, never a prerequisite for opening the desktop application.
    required = ('deeptutor', 'openmaic')
    if not result.get('healthy') or not all(services.get(name, {}).get('ok') is True for name in required):
        return False
    listeners = result.get('listeners', [])
    if any(item.get('host') not in ('127.0.0.1', '::1') for item in listeners):
        return False
    expected_ports = EXPECTED_PORTS | ({3796} if harness_installed() else set())
    if not expected_ports.issubset({item.get('port') for item in listeners}):
        return False
    auxiliary = result.get('auxiliary_http', {})
    return (auxiliary.get('deeptutor_ui') is True and auxiliary.get('renderer') is True
            and (not harness_installed() or auxiliary.get('harness') is True))


def environment():
    env = os.environ.copy()
    for key in list(env):
        if key.endswith('_API_KEY') or key in {'OPENAI_BASE_URL', 'ANTHROPIC_AUTH_TOKEN'}:
            env.pop(key, None)
    env.update(PYTHONPATH=str(ROOT), PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    env.update(STORAGE.child_environment())
    env['EDUAGENT_DATA'] = str(STORAGE.data)
    return env


def listeners():
    import psutil
    ports = EXPECTED_PORTS | ({3796} if harness_installed() else set())
    return [{'host': conn.laddr.ip, 'port': conn.laddr.port, 'pid': conn.pid}
            for conn in psutil.net_connections(kind='inet')
            if conn.status == 'LISTEN' and conn.laddr.port in ports]


def conflicts(active, owned):
    unknown = {row['port'] for row in active
               if row['host'] not in ('127.0.0.1', '::1') or row['pid'] not in owned.get(row['port'], set())}
    return [{'service': name, 'port': port} for name, port in SERVICE_PORTS.items() if port in unknown]


def status(timeout=3):
    active = listeners()
    result = {'url': URL, 'healthy': False, 'listeners': active}
    if conflicts(active, recorded_processes()[0]):
        # Do not send application requests to an unrelated listener.
        result['unverified_listener'] = True
        return result
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(URL + '/api/status', timeout=min(6, timeout)) as response:
            payload = json.load(response)
            if isinstance(payload, dict) and isinstance(payload.get('services'), dict):
                result['healthy'] = response.status == 200
                result['services'] = payload
    except Exception:
        pass
    result['auxiliary_http'] = {
        'deeptutor_ui': http_ready('http://127.0.0.1:3792/chat', timeout),
        'renderer': http_ready('http://127.0.0.1:3794/health', timeout),
    }
    if harness_installed():
        result['auxiliary_http']['harness'] = harness_ready(timeout)
    return result


def recorded_processes():
    """Read only launch records; never accept an unrelated listener as ours."""
    import psutil
    render = ROOT / 'runtime' / 'render-service'
    if not (render / 'src' / 'main.ts').is_file():
        render = ROOT / 'upstream' / 'OpenMAIC' / 'render-service'
    records = [(STATE, {None: 3791}),
               (STORAGE.process_root / 'deeptutor-processes.json', {'frontend': 3792, 'backend': 8011}),
               (STORAGE.process_root / 'openmaic-process.json', {None: 3793}),
               (STORAGE.render_local(render) / 'process.json', {None: 3794})]
    if harness_installed():
        records.append((STORAGE.process_root / 'harness-state' / 'runtime.json', {None: 3796}))
    owned, stopped = {}, set()
    for filename, ports in records:
        try:
            entries = process_rows(filename)
        except OSError:
            continue
        for entry in entries:
            port = ports.get(entry.get('name')) if isinstance(entry, dict) else None
            if port is None:
                continue
            try:
                process = psutil.Process(entry['pid'])
                if abs(process.create_time() - entry['created']) > 0.01:
                    # The recorded process is gone and Windows reused its PID.
                    # Report it as stopped so startup fails fast instead of
                    # waiting out the whole readiness deadline.
                    stopped.add(port)
                    continue
                if not command_in_install(process.cmdline()[1:], ROOT):
                    continue
                if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                    stopped.add(port)
                    continue
                pids = {process.pid}
                # Renderer uses a Node launcher whose child owns the listener.
                for child in process.children(recursive=True):
                    try:
                        if command_in_install(child.cmdline(), ROOT):
                            pids.add(child.pid)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        # A short-lived child is not proof its parent died.
                        continue
                owned[port] = pids
            except psutil.NoSuchProcess:
                stopped.add(port)
            except (KeyError, TypeError, ValueError, psutil.AccessDenied):
                continue
    return owned, stopped


def missing_services(result, owned):
    """Safe diagnostic names and ports, without logs, credentials or lessons."""
    required = dict(SERVICE_PORTS)
    if not harness_installed():
        required.pop('harness')
    listeners = result.get('listeners', [])
    services = result.get('services', {}).get('services', {})
    auxiliary = result.get('auxiliary_http', {})
    missing = []
    for name, port in required.items():
        listening = any(item.get('port') == port and item.get('pid') in owned.get(port, set())
                        and item.get('host') in ('127.0.0.1', '::1') for item in listeners)
        healthy = (result.get('healthy') is True if name == 'portal' else
                   services.get('deeptutor', {}).get('ok') is True if name == 'deeptutor_api' else
                   auxiliary.get(name) is True if name in ('deeptutor_ui', 'renderer', 'harness') else
                   services.get(name, {}).get('ok') is True)
        if not listening or not healthy:
            missing.append({'service': name, 'port': port})
    return missing


def wait_for_startup(timeout=STARTUP_TIMEOUT, cancelled=None):
    """Wait for actual readiness; this loop never launches or replaces a process."""
    deadline = time.monotonic() + timeout
    last = {}
    missing = [{'service': name, 'port': port} for name, port in SERVICE_PORTS.items()
               if name != 'harness' or harness_installed()]
    while True:
        if cancelled is not None and cancelled():
            return {'ready': False, 'reason': 'cancelled', 'missing': missing}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {'ready': False, 'reason': 'timeout', 'missing': missing}
        # Four bounded local probes together fit within the remaining budget.
        last = status(timeout=min(3, max(.001, remaining / 4)))
        owned, stopped = recorded_processes()
        missing = missing_services(last, owned)
        if cancelled is not None and cancelled():
            return {'ready': False, 'reason': 'cancelled', 'missing': missing}
        if last.get('unverified_listener') or conflicts(last.get('listeners', []), owned):
            return {'ready': False, 'reason': 'unverified_listener', 'missing': missing}
        if startup_ready(last) and not missing:
            return {'ready': True, 'reason': 'ready', 'missing': []}
        exited = stopped & {item['port'] for item in missing}
        if exited:
            return {'ready': False, 'reason': 'service_exited', 'missing': missing, 'exited': sorted(exited)}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {'ready': False, 'reason': 'timeout', 'missing': missing}
        time.sleep(min(.5, remaining))


def _portal_process(*, strict=False):
    import psutil
    entries = process_rows(STATE, strict=strict)
    if not entries:
        return None
    item = entries[0]
    try:
        process = psutil.Process(item['pid'])
        command = process.cmdline()
        if (abs(process.create_time() - item['created']) <= 0.01
                and command_in_install(command[1:], ROOT)
                and any('portal.app:app' in part for part in command[1:])):
            return process
        if strict:
            raise RuntimeError('Portal process identity changed; no process was stopped')
    except psutil.NoSuchProcess:
        pass
    return None


def start_portal(*, coordinated=False):
    configure_tokenizer_cache(ROOT)
    if _portal_process() is not None:
        return None if coordinated else status()
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1', 3791)) == 0:
            raise RuntimeError('Port 3791 occupied by another process; refusing to replace it')
    STORAGE.prepare(LOG.parent, STATE.parent, STORAGE.data, STORAGE.temporary)
    env = environment()
    # Embedded Python intentionally ignores PYTHONPATH; insert this install's
    # application root in code rather than relying on the developer shell.
    launch_code = ('import sys; sys.path.insert(0, ' + repr(str(ROOT)) + '); '
                   'import uvicorn; uvicorn.run("portal.app:app", host="127.0.0.1", '
                   'port=3791, access_log=False, proxy_headers=False, '
                   'loop="integration.server_event_loop:server_loop_factory")')
    with LOG.open('ab') as output:
        proc = subprocess.Popen([str(PYTHON), '-I', '-B', '-c', launch_code], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    record_child(STATE, proc)
    if coordinated:
        return
    for _ in range(25):
        if proc.poll() is not None:
            raise RuntimeError('Portal startup failed; inspect logs/portal.log')
        time.sleep(0.5)
        result = status()
        if result['healthy']:
            return result
    raise RuntimeError('Portal has not become ready; its owned process remains recorded')


def stop_portal():
    process = _portal_process(strict=True)
    if process is not None:
        terminate_owned(process)
    STATE.unlink(missing_ok=True)


# Exit code of ``start-browser`` when the desktop window that owns the running
# portal is still open: the browser cannot write to that portal (ADR-0017), so
# the launcher points the learner to the window instead of opening a page.
DESKTOP_WINDOW_OPEN = 3


def _desktop_alive(launch):
    """True when the desktop window that started ``launch`` is still running.

    The desktop records ``<main pid>-<start ms>`` as its claim, together with
    the launch value it gave its services, and removes the claim on a clean
    exit. A claim whose process is gone (or whose PID was reused by a later
    process) belongs to a window that crashed.
    """
    import psutil
    folder = STORAGE.process_root / 'desktop-claims'
    try:
        journals = list(folder.glob('*.json'))
    except OSError:
        return False
    for journal in journals:
        try:
            value = json.loads(journal.read_text('utf-8'))
            if not isinstance(value, dict) or value.get('launch') != launch:
                continue
            pid, started_ms = (int(part) for part in str(value.get('claim', '')).split('-', 1))
            created = psutil.Process(pid).create_time()
        except (OSError, ValueError, TypeError, psutil.NoSuchProcess):
            continue
        except psutil.AccessDenied:
            return True  # cannot prove the window is gone; never stop its portal
        # The claim is taken while the window process starts.
        if -2 <= started_ms / 1000 - created <= 600:
            return True
    return False


def desktop_portal_owner():
    """'none', 'desktop_open' or 'orphaned' for the running portal.

    A portal started by the desktop accepts writes only from that window's
    renderer (portal/desktop_auth.py). A browser can use only a portal that
    this launcher started, or one whose desktop window has closed.
    """
    if _portal_process() is None:
        return 'none'
    rows = process_rows(STATE)
    launch = rows[0].get('desktop_launch') if rows else None
    if not launch:
        return 'none'
    return 'desktop_open' if _desktop_alive(launch) else 'orphaned'


@serialized(lambda: (STORAGE, STORAGE.process_root / 'services.lock'))
def _release_orphaned_desktop_portal():
    if desktop_portal_owner() != 'orphaned':
        return False
    stop_portal()
    return True


def start_for_browser():
    """Services for the browser fallback of Start-DeepSteam.ps1.

    A portal left by a closed desktop window is replaced by one this launcher
    owns (only the portal; other services keep running). While the window is
    open its portal is left alone and the launcher sends the learner there.
    """
    # Whatever started this launcher, the portal it starts is not a desktop's.
    os.environ.pop('DEEPSTEAM_DESKTOP_LAUNCH', None)
    if desktop_portal_owner() == 'desktop_open':
        return {'startup': {'ready': True, 'reason': 'desktop_window_open'}, 'browser': False}
    _release_orphaned_desktop_portal()
    report = start_services()
    if desktop_portal_owner() == 'desktop_open':
        # A desktop window started in the meantime and owns the portal.
        return {**report, 'startup': {'ready': True, 'reason': 'desktop_window_open'}, 'browser': False}
    return {**report, 'browser': True}


def _timing(service, phase, started, origin, exit_code=None):
    """Only bounded, public stage identifiers and monotonic durations."""
    return {'service': service, 'phase': phase,
            'started_after_seconds': round(max(0, started - origin), 3),
            'elapsed_seconds': round(max(0, time.monotonic() - started), 3),
            'exit_code': exit_code}


def _write_startup_timings(timings):
    """Diagnostics must never make a successful start fail or expose payloads."""
    try:
        STORAGE.logs.mkdir(parents=True, exist_ok=True)
        with (STORAGE.logs / 'startup-timings.jsonl').open('a', encoding='utf-8') as output:
            output.write(json.dumps({'timings': timings}, ensure_ascii=True) + '\n')
    except Exception:
        pass


def _start_upstream_service(filename, cancelled, origin, options=()):
    started = time.monotonic()
    result = {'service': filename}
    try:
        if cancelled is not None and cancelled():
            result.update(status='cancelled', exit_code=130)
        else:
            script = ROOT / 'scripts' / filename
            if not script.exists():
                result['status'] = 'not_installed'
            else:
                interpreter = python_executable('deeptutor') if filename == 'deeptutor_runtime.py' else PYTHON
                # Launchers record their PIDs first. The portal then waits once,
                # so a slow classroom does not get killed at its old 15s cutoff.
                command = [str(interpreter), '-I', '-B', str(script), 'start']
                if filename != 'harness_runtime.py':
                    command.append('--coordinated')
                command.extend(options)
                child = subprocess.run(command, cwd=ROOT,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, check=False)
                result['exit_code'] = child.returncode
    except KeyboardInterrupt:
        result.update(status='cancelled', exit_code=130)
    except Exception:
        # An OS error can contain paths, arguments or private environment data.
        # Keep a machine-readable failure without copying its raw message.
        result.update(status='launcher_failed', exit_code=None)
    result['timing'] = _timing(filename, 'launch', started, origin, result.get('exit_code'))
    return result


def upstream(action, cancelled=None, timings=None, origin=None):
    order = ['deeptutor_runtime.py', 'openmaic_runtime.py', 'render_runtime.py']
    if harness_installed():
        order.insert(0, 'harness_runtime.py')
    if action == 'stop':
        order.reverse()
    if action == 'start':
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        origin = time.monotonic() if origin is None else origin
        # Independent runtimes load together. The context manager always joins
        # every submitted worker, even on cancellation or a failed launcher, so
        # no delayed spawn can occur after this function has returned.
        interrupted = False
        with ThreadPoolExecutor(max_workers=len(order), thread_name_prefix='deepsteam-start') as executor:
            futures = [executor.submit(_start_upstream_service, filename, cancelled, origin)
                       for filename in order]
            try:
                for future in futures:
                    future.result()
            except KeyboardInterrupt:
                # Join inside the executor context first, then retain every
                # completed launcher's diagnostics before propagating Ctrl-C.
                interrupted = True
        results = [future.result() for future in futures]
        if timings is not None:
            timings.extend(result['timing'] for result in results)
        if interrupted or any(result.get('status') == 'cancelled' for result in results):
            raise KeyboardInterrupt
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        return results
    results = []
    for filename in order:
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        script = ROOT / 'scripts' / filename
        if not script.exists():
            results.append({'service': filename, 'status': 'not_installed'})
            continue
        try:
            interpreter = python_executable('deeptutor') if filename == 'deeptutor_runtime.py' else PYTHON
            child = subprocess.run([str(interpreter), '-I', '-B', str(script), action], cwd=ROOT,
                                   stdin=subprocess.DEVNULL, check=False)
            results.append({'service': filename, 'exit_code': child.returncode})
        except (OSError, subprocess.SubprocessError):
            # Keep trying the remaining independent services without printing paths.
            results.append({'service': filename, 'status': 'launcher_failed', 'exit_code': None})
    return results


@serialized(lambda: (STORAGE, STORAGE.process_root / 'services.lock'))
def start_services(timeout=STARTUP_TIMEOUT, cancelled=None):
    from repair_bundle import apply_pending
    apply_pending()
    origin = time.monotonic()
    timings = []
    exit_code = 1
    try:
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        occupied = conflicts(listeners(), recorded_processes()[0])
        if occupied:
            failure = {'ready': False, 'reason': 'unverified_listener', 'missing': occupied}
            return {'services': [], 'startup': failure, 'timings': timings}
        results = upstream('start', cancelled, timings=timings, origin=origin)
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        # An already-running Harness can pass public health checks even
        # when the launcher's authenticated /models request failed.
        if harness_installed() and not any(
                row.get('service') == 'harness_runtime.py' and row.get('exit_code') == 0
                for row in results):
            failure = {'ready': False, 'reason': 'harness_start_failed',
                       'missing': [{'service': 'harness', 'port': SERVICE_PORTS['harness']}]}
            return {'services': results, 'startup': failure, 'timings': timings}
        started = time.monotonic()
        portal_exit_code = 1
        try:
            start_portal(coordinated=True)
            portal_exit_code = 0
        except RuntimeError:
            # Its recorded process may still be initializing after the old fixed
            # window. Wait without a second launch; strict ownership checks below
            # distinguish that case from another program occupying the port.
            pass
        finally:
            timings.append(_timing('portal', 'launch', started, origin, portal_exit_code))
        # A nonzero launcher exit can be a slow, recorded child. Do not
        # wait out the full deadline for a missing script or a failed spawn.
        roles = {'deeptutor_runtime.py': ('deeptutor_api', 'deeptutor_ui'),
                 'render_runtime.py': ('renderer',), 'openmaic_runtime.py': ('openmaic',)}
        failed = [name for row in results if row.get('exit_code') != 0
                  for name in roles.get(row.get('service'), ())]
        if portal_exit_code:
            failed.append('portal')
        if failed:
            owned, _ = recorded_processes()
            absent = [{'service': name, 'port': SERVICE_PORTS[name]} for name in failed
                      if not owned.get(SERVICE_PORTS[name])]
            if absent:
                failure = {'ready': False, 'reason': 'service_start_failed', 'missing': absent}
                return {'services': results, 'startup': failure, 'timings': timings}
        started = time.monotonic()
        try:
            # One budget for the whole start. On a slow computer the Harness launcher alone can
            # use it up, because it waits for a Host that still works.
            readiness = wait_for_startup(max(timeout / 3, timeout - (time.monotonic() - origin)), cancelled)
            exit_code = 0 if readiness['ready'] else 130 if readiness['reason'] == 'cancelled' else 1
        finally:
            timings.append(_timing('all_services', 'readiness', started, origin, exit_code))
        return {'services': results, 'startup': readiness, 'timings': timings}
    except KeyboardInterrupt:
        exit_code = 130
        raise
    finally:
        timings.append(_timing('all_services', 'total', origin, origin, exit_code))
        _write_startup_timings(timings)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'start-browser', 'stop', 'status', 'start-portal', 'stop-portal', 'ensure-harness'])
    parser.add_argument('--replace-hung', action='store_true')
    args = parser.parse_args(argv)
    action = args.action
    if action in ('start', 'start-browser'):
        try:
            report = start_for_browser() if action == 'start-browser' else start_services()
        except KeyboardInterrupt:
            report = {'startup': {'ready': False, 'reason': 'cancelled'}}
            print(json.dumps(report, ensure_ascii=False))
            return 130
        except Exception:
            # Do not repeat raw child/log errors that can include secrets.
            print(json.dumps({'startup': {'ready': False, 'reason': 'startup_check_failed'}}, ensure_ascii=False))
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if report.get('browser') is False:
            return DESKTOP_WINDOW_OPEN
        return 0 if report['startup']['ready'] else 130 if report['startup']['reason'] == 'cancelled' else 1
    if action == 'status':
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0
    return _change_services(action, args.replace_hung)


@serialized(lambda: (STORAGE, STORAGE.process_root / 'services.lock'))
def _change_services(action, replace_hung=False):
    if action == 'stop':
        results = []
        try:
            stop_portal()
        except Exception:
            results.append({'service': 'portal', 'status': 'stop_failed', 'exit_code': 1})
        results.extend(upstream('stop'))
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0 if all(row.get('exit_code') == 0 for row in results) else 1
    elif action == 'start-portal':
        portal = start_portal()
        print(json.dumps(portal, ensure_ascii=False, indent=2))
        if not portal.get('healthy'):
            return 1
    elif action == 'stop-portal':
        stop_portal()
    elif action == 'ensure-harness':
        # The running portal asks for this when the Host has ended. Without its
        # portal the app is closing, and a new Host would be left behind.
        if not harness_installed() or _portal_process() is None:
            return 1
        result = _start_upstream_service('harness_runtime.py', None, time.monotonic(),
                                         ('--replace-hung',) if replace_hung else ())
        # Its own code for a silent Host tells the portal to keep watching it.
        return 1 if result.get('exit_code') is None else result['exit_code']
    return 0


if __name__ == '__main__':
    sys.exit(main())
