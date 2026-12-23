"""Which certificates the web requests of Python trust (ADR 0100).

Security software that inspects encrypted traffic, and some school and company
networks, sign every answer with a certificate of their own. Windows and the
browsers trust it, but ``requests`` and ``httpx`` know only their bundled list:
web search, web pages, GitHub and MCP servers failed there. The same rule for
the Host is ``trustThisComputer`` in ``harness/model_network.mjs``.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def trust_this_computer() -> None:
    """Ask Windows first, then the bundled list. Verification stays on.

    Call it once, before the first request of the process. ``pip`` uses the same
    library. Without it the bundled list stays in charge, and the app starts.
    """
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception as error:  # noqa: BLE001 - no reason to keep the app from starting
        log.warning('The certificates of this computer are not used: %s', type(error).__name__)
