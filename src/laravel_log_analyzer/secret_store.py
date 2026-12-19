"""Store secrets (AI API keys) in the OS credential vault via `keyring`.

On Windows this is the Credential Manager, on macOS the Keychain, on Linux the
Secret Service. Secrets are never written to QSettings (on Windows that is the
registry, in plain text).
"""

from __future__ import annotations

from typing import Optional

SERVICE_NAME = "LaravelLogAnalyzer"

try:  # keyring is optional: without it keys simply aren't persisted
    import keyring
    from keyring.errors import KeyringError
except ImportError:  # pragma: no cover - depends on environment
    keyring = None  # type: ignore[assignment]

    class KeyringError(Exception):  # type: ignore[no-redef]
        pass


def is_available() -> bool:
    if keyring is None:
        return False
    try:
        backend = keyring.get_keyring()
    except Exception:  # pragma: no cover
        return False
    # The "fail" backend means no usable vault on this system.
    return "fail" not in type(backend).__module__.lower()


def get_secret(name: str) -> Optional[str]:
    if not is_available():
        return None
    try:
        return keyring.get_password(SERVICE_NAME, name)
    except (KeyringError, RuntimeError):
        return None


def set_secret(name: str, value: str) -> bool:
    if not is_available():
        return False
    try:
        keyring.set_password(SERVICE_NAME, name, value)
        return True
    except (KeyringError, RuntimeError):
        return False


def delete_secret(name: str) -> None:
    if not is_available():
        return
    try:
        keyring.delete_password(SERVICE_NAME, name)
    except (KeyringError, RuntimeError):
        pass
