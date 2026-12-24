"""Keys, addresses and model names as they were meant, without what came along when pasted.

Copied from a web page or a chat, a key often brings a zero-width space, a non-breaking space or
the full stop of its sentence, and an input method writes a full-width colon into an address. The
settings kept such a key and showed nothing, no request can carry it, and every question ended
with "the connection was interrupted" after three attempts. None of these characters belongs to
a key, an address or a model name. What can be seen and is still wrong stays as it was typed.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any
import unicodedata

# What a sentence, a list or a line of code puts around a value.
_AROUND = "\"'`“”‘’「」『』《》〈〉【】（）()<>,，、;；。．"
# Full-width letters and signs of an input method, and its full stop.
_TO_ASCII = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)} | {ord("。"): "."}
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)
# "https:/api…", "https//api…" and "https:api…" as well.
_WEB_SCHEME = re.compile(r"(https?|wss?)(?::/*|//+)", re.IGNORECASE)
# The documentation of a service shows the whole endpoint; the settings ask for what stands before.
_CHAT_ENDPOINT = re.compile(r"/+(?:chat/+completions|completions|responses|messages)/*$")
# As it stands in the header of a request.
_BEARER = re.compile(r"bearer\s+", re.IGNORECASE)
_HOST = re.compile(r"(\[[0-9a-f:]+\]|[\w-]+(?:\.[\w-]+)*)(:\d+)?(?=[/?#]|$)", re.IGNORECASE)


def _shown(text: str, *, spaces: bool) -> str:
    """Without the characters that nobody sees; ``spaces`` keeps the ones inside a name."""
    if not (text.isascii() and text.isprintable()):
        text = "".join(" " if char.isspace() else char for char in text)
        text = "".join(char for char in text if unicodedata.category(char) not in ("Cc", "Cf"))
    return text.strip() if spaces else text.replace(" ", "")


def clean_key(value: Any) -> Any:
    """A key, or a list of keys, that a request can carry whenever that is possible."""
    if isinstance(value, list):
        return [clean_key(item) for item in value]
    if not isinstance(value, str):
        return value
    key = _shown(value, spaces=True).strip(_AROUND)
    if header := _BEARER.match(key):
        key = key[header.end() :]
    return key.replace(" ", "").strip(_AROUND).translate(_TO_ASCII)


def can_be_sent(text: str) -> bool:
    """Whether the header of a request can hold ``text``: letters, digits and signs of ASCII."""
    return text.isascii() and text.isprintable()


def _is_near(host: str) -> bool:
    """This computer or one in the same house, where an address without https is expected."""
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return "." not in host or host.lower().endswith((".local", ".lan", ".internal"))
    return address.is_private or address.is_loopback


def clean_address(value: Any) -> Any:
    """An address that can be opened: ASCII signs, no spaces, and the scheme if it was left out."""
    if not isinstance(value, str):
        return value
    address = _shown(value, spaces=False).strip(_AROUND).translate(_TO_ASCII)
    if "/deployments/" not in address:  # Azure OpenAI reads the whole one.
        address = _CHAT_ENDPOINT.sub("", address)
    if written := _WEB_SCHEME.match(address):
        return f"{written[1]}://{address[written.end() :]}"
    host = _HOST.match(address)
    if _SCHEME.match(address) or not host:
        return address
    if "." not in host[1] and not host[2] and host[1].lower() != "localhost":
        return address  # A word, not an address.
    # A key must never leave the house unencrypted because of a guess.
    return f"{'http' if _is_near(host[1]) else 'https'}://{address}"


def clean_name(value: Any) -> Any:
    """The name of a model, or another word that has to match exactly."""
    return _shown(value, spaces=True).strip("“”‘’。，、；") if isinstance(value, str) else value


def clean_connection(item: dict[str, Any]) -> None:
    """Clean the fields of a connection, or of a profile with its models, in place."""
    for field, clean in (
        ("api_key", clean_key),
        ("base_url", clean_address),
        ("api_version", clean_name),
        ("app_id", clean_name),
    ):
        if item.get(field):
            item[field] = clean(item[field])
    overrides = item.get("service_overrides")
    for override in overrides.values() if isinstance(overrides, dict) else ():
        if isinstance(override, dict) and override.get("base_url"):
            override["base_url"] = clean_address(override["base_url"])
    for model in item.get("models") or ():
        if isinstance(model, dict) and model.get("model"):
            model["model"] = clean_name(model["model"])
