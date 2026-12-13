"""OS credential-vault helpers for IBKR paper trading login (never persisted in repo files)."""
from __future__ import annotations

from typing import Any

from systematic_trading.config import AppSettings

PAPER_KEYRING_SERVICE = "systematic-trading-ib-paper"


def _resolve_keyring(keyring_backend: Any = None) -> Any:
    if keyring_backend is not None:
        return keyring_backend
    try:
        import keyring
    except ImportError as exc:
        raise RuntimeError(
            "Python 'keyring' package is not installed. "
            r"Install it with: .\.venv\Scripts\python.exe -m pip install keyring"
        ) from exc
    return keyring


def mask_username(username: str | None) -> str | None:
    clean = (username or "").strip()
    if not clean:
        return None
    if len(clean) <= 2:
        return clean[0] + "***"
    return clean[:2] + "***"


def _backend_name(backend: Any) -> str | None:
    get_keyring = getattr(backend, "get_keyring", None)
    if callable(get_keyring):
        try:
            active = get_keyring()
            return f"{type(active).__module__}.{type(active).__name__}"
        except Exception:
            return None
    return type(backend).__name__


def set_paper_password(username: str, password: str, *, keyring_backend: Any = None) -> None:
    user = (username or "").strip()
    if not user:
        raise ValueError("IB paper username must not be empty.")
    if not password:
        raise ValueError("IB paper password must not be empty.")
    backend = _resolve_keyring(keyring_backend)
    backend.set_password(PAPER_KEYRING_SERVICE, user, password)


def get_paper_password(username: str | None, *, keyring_backend: Any = None) -> str:
    user = (username or "").strip()
    if not user:
        raise ValueError("ST_IB_PAPER_USERNAME is not configured.")
    backend = _resolve_keyring(keyring_backend)
    secret = backend.get_password(PAPER_KEYRING_SERVICE, user)
    if not secret:
        raise ValueError(
            f"No IB paper password found in OS keyring for '{mask_username(user)}'. "
            r"Store it via: .\.venv\Scripts\python.exe scripts\manage_ib_paper_credentials.py set"
        )
    return str(secret)


def has_paper_password(username: str | None, *, keyring_backend: Any = None) -> bool:
    user = (username or "").strip()
    if not user:
        return False
    try:
        backend = _resolve_keyring(keyring_backend)
        return bool(backend.get_password(PAPER_KEYRING_SERVICE, user))
    except Exception:
        return False


def delete_paper_password(username: str | None, *, keyring_backend: Any = None) -> bool:
    user = (username or "").strip()
    if not user:
        raise ValueError("IB paper username must not be empty.")
    backend = _resolve_keyring(keyring_backend)
    try:
        existing = backend.get_password(PAPER_KEYRING_SERVICE, user)
    except Exception:
        existing = None
    if not existing:
        return False
    try:
        backend.delete_password(PAPER_KEYRING_SERVICE, user)
        return True
    except Exception:
        return False


def credential_status(settings: AppSettings, *, keyring_backend: Any = None) -> dict[str, Any]:
    """Return non-secret credential readiness for operator & API inspection."""
    user = (settings.ib_paper_username or "").strip()
    username_configured = bool(user)
    username_hint = mask_username(user)
    keyring_installed = False
    backend_name: str | None = None
    password_stored = False
    error: str | None = None

    try:
        backend = _resolve_keyring(keyring_backend)
        keyring_installed = True
        backend_name = _backend_name(backend)
        if username_configured:
            password_stored = bool(backend.get_password(PAPER_KEYRING_SERVICE, user))
    except Exception as exc:
        error = str(exc)

    ready = username_configured and keyring_installed and password_stored
    if not username_configured:
        message = "ST_IB_PAPER_USERNAME is not set in .env or environment."
    elif not keyring_installed:
        message = error or "Python 'keyring' package is unavailable."
    elif error:
        message = f"Keyring lookup error: {error}"
    elif not password_stored:
        message = (
            f"Password not yet stored in OS keyring for '{username_hint}'. "
            r"Run: .\.venv\Scripts\python.exe scripts\manage_ib_paper_credentials.py set"
        )
    else:
        message = f"Paper password stored securely in OS keyring for '{username_hint}'."

    return {
        "service_name": PAPER_KEYRING_SERVICE,
        "username_configured": username_configured,
        "username_hint": username_hint,
        "keyring_installed": keyring_installed,
        "backend_name": backend_name,
        "password_stored": password_stored,
        "ready": ready,
        "message": message,
    }
