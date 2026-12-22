"""The installer label, the release identity and the build records name one version."""
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parents[1]


def installer_version() -> str:
    source = (ROOT / 'installer' / 'DeepSteamSetup.cs').read_text('utf-8')
    match = re.search(r'internal const string Version = "([^"]+)";', source)
    assert match, 'installer Version constant not found'
    return match.group(1)


def test_installer_version_matches_release_identity():
    identity = json.loads((ROOT / 'RELEASE-IDENTITY.json').read_text('utf-8'))
    assert installer_version() == identity['version']
    assert identity['paired_installed_version'] == identity['version']


def test_build_records_follow_the_identity():
    identity = json.loads((ROOT / 'RELEASE-IDENTITY.json').read_text('utf-8'))
    for name in ('LOCAL-BUILD-INFO.json', 'PACKAGE-MANIFEST.json'):
        record = json.loads((ROOT / name).read_text('utf-8'))
        assert record['version'] == identity['version'], name
    local = json.loads((ROOT / 'LOCAL-BUILD-INFO.json').read_text('utf-8'))
    assert local['paired_installed_version'] == identity['version']


def test_installer_version_is_a_safe_label():
    # DisplayVersion and the side-by-side folder name accept only this alphabet.
    assert re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', installer_version())
