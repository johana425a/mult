"""Only for one trial on GitHub's throwaway computer: the real setting of Windows is changed, never on anybody's own."""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / 'tests', ROOT / 'upstream' / 'DeepTutor'):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from test_host_transport import Provider, models_of_a_far_service, provider, relay, run, surroundings  # noqa: E402,F401
from integration import host_transport  # noqa: E402
from integration.model_connection import _proxy  # noqa: E402
from scripts import storage_paths  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true', reason='only there')
KEY = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
CHILD = '''
import sys, os
sys.path[:0] = [r"{root}", r"{root}/scripts"]
from scripts.storage_paths import follow_windows_proxy
follow_windows_proxy()
import urllib.request, httpx
print(os.environ.get("HTTP_PROXY", "(not set)"), flush=True)
for line in sys.stdin:
    page = line.strip()
    try: a = httpx.get(page, timeout=5).status_code
    except Exception as error: a = type(error).__name__
    try: b = urllib.request.urlopen(page, timeout=5).status
    except Exception as error: b = type(error).__name__
    print(os.environ.get("HTTP_PROXY", "(not set)"), a, b, flush=True)
'''


@pytest.fixture
def setting():
    import winreg
    names = ('ProxyEnable', 'ProxyServer', 'ProxyOverride')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        before = {}
        for name in names:
            try:
                before[name] = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                before[name] = None

    def switch(server=None, past=None):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            winreg.SetValueEx(key, 'ProxyEnable', 0, winreg.REG_DWORD, int(server is not None))
            if server is not None:
                winreg.SetValueEx(key, 'ProxyServer', 0, winreg.REG_SZ, server)
                winreg.SetValueEx(key, 'ProxyOverride', 0, winreg.REG_SZ, past or '')
    print('before:', before)
    yield switch
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        for name, value in before.items():
            if value is None:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(key, name, 0, value[1], value[0])


def test_the_real_setting(provider, relay, setting, monkeypatch):  # noqa: F811
    def tunnel(request):
        request.send_response(200)
        request.end_headers()
    monkeypatch.setattr(Provider, 'do_CONNECT', tunnel, raising=False)
    for name in list(os.environ):
        if name.lower().endswith('_proxy'):
            monkeypatch.delenv(name)
    setting()
    told = storage_paths.StoragePaths(ROOT, ROOT).child_environment()
    print({name: value for name, value in told.items() if 'PROXY' in name.upper()})
    assert told[storage_paths.PROXY_FROM_WINDOWS] == '1' and told['HTTP_PROXY'] == ''
    for name, value in told.items():
        if 'PROXY' in name.upper():
            monkeypatch.setenv(name, value)
    child = subprocess.Popen([sys.executable, '-u', '-c', CHILD.format(root=ROOT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, encoding='utf-8', env=dict(os.environ))
    page = 'http://pages.example.test/page'

    def look():
        child.stdin.write(page + '\n')
        child.stdin.flush()
        said = child.stdout.readline().strip()
        print('child:', said, flush=True)
        return said
    try:
        print('child starts with:', child.stdout.readline().strip())
        assert look().split()[1:] == ['ConnectError', 'URLError']
        with pytest.raises(Exception):
            run(models_of_a_far_service())
        address = provider.url.removeprefix('http://')
        setting(address, '192.168.*;<local>')
        assert _proxy('https://models.example.test/v1') == provider.url
        assert _proxy('http://192.168.1.20:11434/v1') is None and _proxy('http://study-pc:1234/v1') is None
        assert run(models_of_a_far_service()) == {'ok': True}
        time.sleep(3)
        assert look() == f'{provider.url} 200 200'
        setting(f'http={address};https={address};socks=127.0.0.1:1080')
        assert run(models_of_a_far_service()) == {'ok': True}
        setting('socks=127.0.0.1:1080')
        assert _proxy('https://models.example.test/v1') == 'socks5://127.0.0.1:1080'
        time.sleep(3)
        assert look().split()[-2:] == ['ConnectError', 'URLError']
        setting('')
        assert _proxy('https://models.example.test/v1') is None
        setting()
        assert _proxy('https://models.example.test/v1') is None
        with pytest.raises(Exception):
            run(models_of_a_far_service())
        assert host_transport.HostWay.direct == []
    finally:
        child.stdin.close()
        child.wait(20)
