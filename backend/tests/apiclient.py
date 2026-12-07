"""A TestClient that passes the API's security checks (app/security.py):
a loopback Host and, on every request, this session's CSRF token."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.security import CSRF_HEADER

API_BASE = "http://127.0.0.1:8000"


def api_client(app: FastAPI, **kwargs) -> TestClient:
    client = TestClient(app, base_url=API_BASE, **kwargs)
    res = client.get("/session")
    assert res.status_code == 200, res.text
    client.headers[CSRF_HEADER] = res.json()["csrf_token"]
    return client
