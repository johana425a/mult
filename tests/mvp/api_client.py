"""Minimal API client for the MVP test platform.

No third-party dependency: urllib keeps the runner usable inside the packaged
runtime. UI journeys can be added later without changing this contract.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ApiError(RuntimeError):
    def __init__(self, method: str, url: str, status: int, body: str) -> None:
        super().__init__(f"{method} {url} -> {status}: {body[:300]}")
        self.status = status
        self.body = body


class Client:
    def __init__(self, base_url: str = "http://127.0.0.1:8011", timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except HTTPError as error:
            raise ApiError(method, request.full_url, error.code, error.read().decode("utf-8")) from error
        except URLError as error:
            raise RuntimeError(f"cannot reach {request.full_url}: {error}") from error

    def get(self, path: str, **headers: str) -> Any:
        return self.request("GET", path, headers=headers or None)

    def put(self, path: str, body: dict[str, Any], **headers: str) -> Any:
        return self.request("PUT", path, body=body, headers=headers or None)

    def post(self, path: str, body: dict[str, Any], **headers: str) -> Any:
        return self.request("POST", path, body=body, headers=headers or None)
