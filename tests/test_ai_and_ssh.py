"""Unit tests for AI error analyzer (with redaction) and SSH/SFTP remote log client."""

from __future__ import annotations

import io
import json
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from laravel_log_analyzer.ai_analyzer import (
    AiAnalysisError,
    AiConfig,
    build_error_prompt,
    explain_log_entry,
    redact_sensitive_text,
)
from laravel_log_analyzer.parser import LaravelLogParser
from laravel_log_analyzer.remote_ssh import (
    SshConfig,
    download_remote_logs,
    list_remote_logs,
)

SAMPLE_LOG = (
    '[2026-04-12 14:00:00] production.ERROR: Auth failed for admin@corp.io from 192.168.10.5 '
    '{"password":"SuperSecret123","authorization":"Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456.sig123456",'
    '"exception":"[object] (RuntimeException(code: 0): Bad token at /var/www/app/Services/AuthService.php:44)\n'
    '[stacktrace]\n'
    '#0 /var/www/vendor/laravel/framework/Pipeline.php(100): handle()\n'
    '#1 /var/www/app/Services/AuthService.php(44): verify()\n'
    '#2 {main}"}\n'
)


def test_redact_sensitive_text() -> None:
    raw = (
        "email=user@example.com ip=10.0.0.42 "
        '{"password": "my_password", "api_key": "sk-1234567890abcdef123456"} '
        "Authorization: Bearer tok_abc12345"
    )
    cleaned = redact_sensitive_text(raw)
    assert "user@example.com" not in cleaned
    assert "10.0.0.42" not in cleaned
    assert "my_password" not in cleaned
    assert "sk-1234567890abcdef123456" not in cleaned
    assert "tok_abc12345" not in cleaned
    assert "<REDACTED_EMAIL>" in cleaned
    assert "<REDACTED_IP>" in cleaned


def test_build_prompt_and_explain_openai_and_gemini() -> None:
    entry = LaravelLogParser().parse_text(SAMPLE_LOG)[0]
    sys_p, user_p = build_error_prompt(entry, redact=True)
    assert "Laravel" in sys_p
    assert "AuthService.php" in user_p
    assert "admin@corp.io" not in user_p
    assert "SuperSecret123" not in user_p
    assert "192.168.10.5" not in user_p

    # Mock OpenAI-compatible response
    fake_openai_resp = json.dumps(
        {"choices": [{"message": {"content": "### 1. Причина ошибки\nНеверный токен."}}]}
    )
    with patch(
        "laravel_log_analyzer.ai_analyzer._execute_http", return_value=fake_openai_resp
    ):
        res = explain_log_entry(
            entry,
            AiConfig(provider="openai", model="gpt-4o-mini", api_key="test-key"),
        )
        assert "Причина ошибки" in res

    # Mock Gemini response
    fake_gemini_resp = json.dumps(
        {"candidates": [{"content": {"parts": [{"text": "### 1. Причина\nОшибка Auth."}]}}]}
    )
    with patch(
        "laravel_log_analyzer.ai_analyzer._execute_http", return_value=fake_gemini_resp
    ):
        res = explain_log_entry(
            entry,
            AiConfig(provider="gemini", model="gemini-2.5-flash", api_key="test-key"),
        )
        assert "Ошибка Auth" in res

    # Missing API key raises friendly error for OpenAI
    with pytest.raises(AiAnalysisError):
        explain_log_entry(
            entry,
            AiConfig(provider="openai", model="gpt-4o-mini", api_key=""),
        )


def test_ssh_list_and_tail_download(tmp_path: Path) -> None:
    # Build mock SFTP client
    fake_sftp = MagicMock()
    fake_sftp.stat.return_value = SimpleNamespace(st_mode=stat.S_IFDIR)
    fake_sftp.listdir_attr.return_value = [
        SimpleNamespace(
            filename="laravel-2026-04-11.log",
            st_mode=stat.S_IFREG,
            st_size=1200,
            st_mtime=1700000100,
        ),
        SimpleNamespace(
            filename="laravel-2026-04-12.log",
            st_mode=stat.S_IFREG,
            st_size=2500,
            st_mtime=1700000200,
        ),
        SimpleNamespace(
            filename="notes.txt",
            st_mode=stat.S_IFREG,
            st_size=50,
            st_mtime=1700000300,
        ),
    ]

    log_bytes = (
        b"[2026-04-12 00:00:01] prod.INFO: Old line\n"
        b"[2026-04-12 00:00:02] prod.ERROR: New error\n"
    )
    fake_sftp.open.return_value = io.BytesIO(log_bytes)

    fake_client = MagicMock()
    fake_client.open_sftp.return_value = fake_sftp

    cfg = SshConfig(
        host="prod.example.com",
        username="deploy",
        password="secret",
        remote_path="/var/www/storage/logs",
        tail_mb=5,
    )

    with patch("laravel_log_analyzer.remote_ssh._connect_ssh", return_value=fake_client):
        files = list_remote_logs(cfg)
        assert [f.name for f in files] == [
            "laravel-2026-04-12.log",
            "laravel-2026-04-11.log",
        ]

        downloaded = download_remote_logs(cfg, [files[0]], tmp_path)
        assert len(downloaded) == 1
        assert downloaded[0].name == "prod.example.com__laravel-2026-04-12.log"
        assert b"New error" in downloaded[0].read_bytes()


# --------------------------------------------------------------------------- security


def _fake_connect_presenting(key):
    """Replace SSHClient.connect with one that 'receives' `key` from the server."""

    def fake_connect(self, hostname, port=22, **_kwargs):
        name = hostname if port == 22 else f"[{hostname}]:{port}"
        known = self.get_host_keys().get(name) or self._system_host_keys.get(name)
        if known is None or key.get_name() not in known:
            self._policy.missing_host_key(self, name, key)
        elif known[key.get_name()] != key:
            import paramiko

            raise paramiko.BadHostKeyException(name, key, known[key.get_name()])

    return fake_connect


def test_unknown_host_key_requires_confirmation(tmp_path: Path) -> None:
    import paramiko

    from laravel_log_analyzer.remote_ssh import (
        HostKeyChangedError,
        UnknownHostKeyError,
        _connect_ssh,
        trust_host_key,
    )

    server_key = paramiko.RSAKey.generate(1024)
    known_hosts = tmp_path / "known_hosts"
    cfg = SshConfig(
        host="prod.example.com", port=2222, username="deploy", password="x",
        known_hosts_path=known_hosts,
    )

    with patch.object(paramiko.SSHClient, "load_system_host_keys"), patch.object(
        paramiko.SSHClient, "connect", _fake_connect_presenting(server_key)
    ):
        # 1. Unknown server -> refuse and report the fingerprint.
        with pytest.raises(UnknownHostKeyError) as info:
            _connect_ssh(cfg)
        err = info.value
        assert err.host == "prod.example.com" and err.port == 2222
        assert err.fingerprint.startswith("SHA256:")
        assert not known_hosts.exists()

        # 2. After the user confirms, the key is remembered and connect succeeds.
        trust_host_key(err.host, err.port, err.key, known_hosts)
        assert "[prod.example.com]:2222" in known_hosts.read_text()
        _connect_ssh(cfg).close()

    # 3. A different key for the same host is a hard error (possible MITM).
    other_key = paramiko.RSAKey.generate(1024)
    with patch.object(paramiko.SSHClient, "load_system_host_keys"), patch.object(
        paramiko.SSHClient, "connect", _fake_connect_presenting(other_key)
    ):
        with pytest.raises(HostKeyChangedError, match="изменился"):
            _connect_ssh(cfg)


def test_gemini_key_is_sent_in_header_not_url() -> None:
    entry = LaravelLogParser().parse_text(SAMPLE_LOG)[0]
    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        body = json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})
        return io.BytesIO(body.encode())

    cfg = AiConfig(
        provider="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-2.5-flash",
        api_key="AIzaSECRETSECRETSECRET123",
    )
    with patch("laravel_log_analyzer.ai_analyzer.urllib.request.urlopen", fake_urlopen):
        assert explain_log_entry(entry, cfg) == "ok"
    assert "AIzaSECRET" not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "AIzaSECRETSECRETSECRET123"


def test_redaction_covers_dsn_sql_bindings_and_app_key() -> None:
    raw = (
        "SQLSTATE[23000] (Connection: mysql, SQL: insert into users (name, phone) "
        "values (Ivan Petrov, 77011234567)) where email = 'x@y.kz' "
        "DSN mysql://root:S3cr3t@db:3306/app "
        "APP_KEY=base64:abcdefghijklmnopqrstuvwxyz0123456789ABCD= "
        "card 4111 1111 1111 1111 phone +7 701 123 45 67 AKIAABCDEFGHIJKLMNOP "
        "at /var/www/app/Http/Kernel.php:12 laravel 10.2.3"
    )
    out = redact_sensitive_text(raw)
    for secret in ("Ivan Petrov", "S3cr3t", "abcdefghijklmnop", "4111 1111",
                   "701 123 45 67", "AKIAABCDEFGHIJKLMNOP", "x@y.kz"):
        assert secret not in out, secret
    # Diagnostics that the model needs must survive.
    assert "/var/www/app/Http/Kernel.php:12" in out
    assert "10.2.3" in out and "SQLSTATE[23000]" in out
    assert "mysql://root:<REDACTED>@db:3306/app" in out


def test_secret_store_uses_keyring(monkeypatch) -> None:
    import keyring
    from keyring.backend import KeyringBackend

    from laravel_log_analyzer import secret_store

    class MemoryKeyring(KeyringBackend):
        priority = 1
        store: dict = {}

        def get_password(self, service, username):
            return self.store.get((service, username))

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    previous = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    try:
        assert secret_store.is_available()
        assert secret_store.set_secret("ai_api_key", "sk-test")
        assert secret_store.get_secret("ai_api_key") == "sk-test"
        secret_store.delete_secret("ai_api_key")
        assert secret_store.get_secret("ai_api_key") is None
    finally:
        keyring.set_keyring(previous)


def test_ssh_download_dir_is_private_and_cleaned(monkeypatch, tmp_path: Path) -> None:
    import tempfile

    from laravel_log_analyzer.ui import session_temp

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(session_temp, "_session_dir", None)
    legacy = tmp_path / "laravel_log_analyzer_ssh"
    legacy.mkdir()
    (legacy / "old.log").write_text("pii")

    d = session_temp.ssh_download_dir()
    assert d.is_dir() and d.parent == tmp_path and d != legacy
    (d / "prod.log").write_text("pii")
    session_temp.cleanup_session_dir()
    assert not d.exists()
    session_temp.cleanup_legacy_dir()
    assert not legacy.exists()
