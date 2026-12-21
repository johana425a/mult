"""Per-launch desktop UI credential for the portal (ADR-0017).

The Electron main process creates a random value at every launch and writes
it to ``<state>/runtime/harness-state/desktop-ui-token``. That folder is
already a protected path for the agent's file tools. Electron adds the value
as the ``X-DeepSteam-UI-Token`` header only to requests that its own renderer
sends to the portal through the ``deepsteam://`` scheme. A local script, the
agent's browser or another program can forge an Origin header but does not
receive this value, so it cannot answer approval cards, change the access
level, start turns or change settings.

The portal requires the value only when the desktop launched it
(``DEEPSTEAM_DESKTOP_LAUNCH`` is present in its environment). A portal that a
developer starts by hand keeps the earlier Origin rules. The file is read
again whenever a presented value differs from the cached one, so a reused
portal accepts a restarted desktop. The value is never logged or returned.
"""
from __future__ import annotations

import hmac
import os
import re
from pathlib import Path

HEADER = 'x-deepsteam-ui-token'
TOKEN_FILE = 'desktop-ui-token'
INTERNAL_PREFIX = '/api/harness/internal/'
# Reading these returns private task state and the nonces of open cards.
PROTECTED_READS = ('/api/harness/workspaces', '/api/harness/workspace-management', '/api/harness/sessions',
                   '/api/harness/approvals', '/api/harness/jobs')
SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
_VALID = re.compile(r'[A-Za-z0-9_-]{32,200}')
DENIED = {'detail': 'Use the DeepSteam desktop window for this operation.', 'code': 'desktop_ui_required'}


def token_path(root):
    """The same state root that holds the Harness control token."""
    state = os.environ.get('DEEPSTEAM_STATE_ROOT')
    if not state:
        from scripts.storage_paths import select_storage
        state = str(select_storage(Path(root)).state_root)
    return Path(state) / 'runtime' / 'harness-state' / TOKEN_FILE


def _internal(path):
    # Internal routes authenticate the service bearer in every handler. A
    # dot segment cannot be used to reach a public route through this prefix.
    return path.startswith(INTERNAL_PREFIX) and '/./' not in path and '/../' not in path and '//' not in path


class DesktopUiGuard:
    def __init__(self, enforced, path_provider):
        self.enforced = bool(enforced)
        self._path = path_provider
        self._cached = None

    @classmethod
    def from_environment(cls, root):
        return cls(bool(os.environ.get('DEEPSTEAM_DESKTOP_LAUNCH')), lambda: token_path(root))

    def required(self, method, path, signed_delivery=False):
        if not self.enforced or method.upper() == 'OPTIONS' or _internal(path):
            return False
        if method.upper() not in SAFE_METHODS:
            return True
        if signed_delivery:
            return False
        return any(path == prefix or path.startswith(prefix + '/') or path.startswith(prefix + '?')
                   for prefix in PROTECTED_READS)

    def _read(self):
        try:
            value = Path(self._path()).read_text('utf-8').strip()
        except (OSError, UnicodeError):
            return None
        return value if _VALID.fullmatch(value) else None

    def valid(self, presented):
        if not isinstance(presented, str) or not _VALID.fullmatch(presented):
            return False
        for attempt in range(2):
            if self._cached and hmac.compare_digest(self._cached.encode(), presented.encode()):
                return True
            if attempt == 0:
                # A restarted desktop writes a new value; reread once.
                self._cached = self._read()
        return False

    def check(self, method, path, headers, signed_delivery=False):
        """None when allowed, otherwise the JSON body of a 403 response."""
        if not self.required(method, path, signed_delivery):
            return None
        return None if self.valid(headers.get(HEADER)) else dict(DENIED)
