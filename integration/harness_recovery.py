"""Bring the shared Harness Host back while the app is open (ADR 0025).

The desktop starts every service once. If the Host process ends later, each
conversation would fail until the app is restarted. The portal, which owns the
connection to the Host, starts it again when a conversation needs it.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import subprocess
import time

from integration.harness_bridge import HarnessError
from scripts.runtime_paths import python_executable

logger = logging.getLogger(__name__)
# harness_runtime.py waits up to 60 seconds for a new Host to become healthy.
START_SECONDS = 90
# After a failed start, wait before trying again so that a Host that cannot
# start does not add a long delay to every message.
COOLDOWN_SECONDS = 30


class HostRecovery:
    def __init__(self, root):
        self.root = Path(root)
        self.running = None
        self.retry_at = 0.0

    async def ensure(self, transport):
        """True when the Host answers, after starting it if its process ended."""
        if self.running is None:
            self.running = asyncio.create_task(self._ensure(transport))
            self.running.add_done_callback(self._finished)
        # One caller leaving must not stop the start that the others wait for.
        return await asyncio.shield(self.running)

    def _finished(self, _task):
        self.running = None

    async def _ensure(self, transport):
        if await self._healthy(transport):
            return True
        if time.monotonic() < self.retry_at:
            return False
        logger.warning('The Harness Host does not answer; starting it again.')
        if await asyncio.to_thread(self._start) and await self._healthy(transport):
            logger.warning('The Harness Host is running again.')
            return True
        self.retry_at = time.monotonic() + COOLDOWN_SECONDS
        logger.error('The Harness Host could not be started again; see harness.log.')
        return False

    @staticmethod
    async def _healthy(transport):
        try:
            health = await transport.host('GET', '/health', timeout=5)
        except HarnessError:
            return False
        return isinstance(health, dict) and health.get('healthy') is True

    def _start(self):
        # portal_runtime.py holds the lifecycle lock, refuses while the app is
        # closing, and never replaces a listener it does not own.
        try:
            return subprocess.run(
                [str(python_executable('portal')), '-I', '-B',
                 str(self.root / 'scripts' / 'portal_runtime.py'), 'ensure-harness'],
                cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                timeout=START_SECONDS, check=False).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
