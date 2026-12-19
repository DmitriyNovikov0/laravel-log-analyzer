"""SSH/SFTP client for listing and downloading Laravel logs from remote servers."""

from __future__ import annotations

import base64
import hashlib
import os
import posixpath
import re
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import paramiko


@dataclass
class SshConfig:
    host: str
    port: int = 22
    username: str = "root"
    auth_method: str = "password"  # "password" | "key"
    password: str = ""
    key_path: str = ""
    key_passphrase: str = ""
    remote_path: str = "/var/www/html/storage/logs"
    tail_mb: int = 5  # 0 = download entire file
    timeout_sec: int = 15
    known_hosts_path: Optional[Path] = None  # None = default_known_hosts_path()


@dataclass(slots=True)
class RemoteLogFile:
    name: str
    remote_path: str
    size: int
    mtime: Optional[datetime]


class SshRemoteError(RuntimeError):
    """Raised when SSH/SFTP operations fail."""


class UnknownHostKeyError(SshRemoteError):
    """The server's host key is not known yet: the user must confirm its fingerprint.

    Accepting a key blindly (paramiko's AutoAddPolicy) would let anyone who can
    intercept the connection impersonate the server and capture the password.
    """

    def __init__(self, host: str, port: int, key: paramiko.PKey) -> None:
        self.host = host
        self.port = port
        self.key = key
        self.key_type = key.get_name()
        self.fingerprint = host_key_fingerprint(key)
        super().__init__(
            f"Сервер {host}:{port} ещё не известен. Отпечаток ключа "
            f"{self.key_type}: {self.fingerprint}"
        )


class HostKeyChangedError(SshRemoteError):
    """The server presented a key different from the saved one (possible MITM)."""


def host_key_fingerprint(key: paramiko.PKey) -> str:
    """OpenSSH-style SHA256 fingerprint, e.g. `SHA256:nThbg6kXUpJWGl7E1IGOCspRomTxdCARLviKw6E5SY8`."""
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def default_known_hosts_path() -> Path:
    """Per-user known_hosts file of the application (separate from ~/.ssh)."""
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or str(
        Path.home() / ".config"
    )
    return Path(base) / "LaravelLogAnalyzer" / "known_hosts"


def _known_hosts_name(host: str, port: int) -> str:
    return host if int(port) == 22 else f"[{host}]:{int(port)}"


def trust_host_key(
    host: str,
    port: int,
    key: paramiko.PKey,
    known_hosts_path: Optional[Path] = None,
) -> Path:
    """Remember `key` for host:port after the user has confirmed its fingerprint."""
    path = known_hosts_path or default_known_hosts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = paramiko.HostKeys()
    if path.is_file():
        keys.load(str(path))
    keys.add(_known_hosts_name(host.strip(), port), key.get_name(), key)
    keys.save(str(path))
    return path


class _RejectUnknownHostPolicy(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):  # noqa: D401 - paramiko API
        raise _UnknownKeySignal(key)


class _UnknownKeySignal(Exception):
    def __init__(self, key: paramiko.PKey) -> None:
        super().__init__("unknown host key")
        self.key = key


def _sanitize_host(host: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", host.strip()) or "remote"


def _connect_ssh(cfg: SshConfig) -> paramiko.SSHClient:
    if not cfg.host.strip():
        raise SshRemoteError("Укажите адрес хоста (IP или домен сервера).")
    if not cfg.username.strip():
        raise SshRemoteError("Укажите имя пользователя SSH.")

    client = paramiko.SSHClient()
    # Trust keys from the user's ~/.ssh/known_hosts and from our own file;
    # anything else must be confirmed by the user (see UnknownHostKeyError).
    try:
        client.load_system_host_keys()
    except (OSError, paramiko.SSHException):
        pass
    app_known_hosts = cfg.known_hosts_path or default_known_hosts_path()
    if app_known_hosts.is_file():
        try:
            client.load_host_keys(str(app_known_hosts))
        except (OSError, paramiko.SSHException):
            pass
    client.set_missing_host_key_policy(_RejectUnknownHostPolicy())

    kwargs: dict[str, object] = {
        "hostname": cfg.host.strip(),
        "port": int(cfg.port),
        "username": cfg.username.strip(),
        "timeout": cfg.timeout_sec,
        "banner_timeout": cfg.timeout_sec,
        "auth_timeout": cfg.timeout_sec,
        "allow_agent": False,
        "look_for_keys": False,
    }

    if cfg.auth_method == "key":
        if not cfg.key_path.strip():
            raise SshRemoteError("Выберите файл приватного SSH-ключа.")
        key_file = Path(cfg.key_path.strip())
        if not key_file.is_file():
            raise SshRemoteError(f"Файл SSH-ключа не найден: {key_file}")
        kwargs["key_filename"] = str(key_file)
        if cfg.key_passphrase:
            kwargs["passphrase"] = cfg.key_passphrase
    else:
        if not cfg.password:
            raise SshRemoteError("Введите пароль для SSH-подключения.")
        kwargs["password"] = cfg.password

    try:
        client.connect(**kwargs)
        return client
    except _UnknownKeySignal as sig:
        client.close()
        raise UnknownHostKeyError(cfg.host.strip(), int(cfg.port), sig.key) from None
    except paramiko.BadHostKeyException as exc:
        client.close()
        raise HostKeyChangedError(
            f"ВНИМАНИЕ: ключ сервера {cfg.host}:{cfg.port} изменился!\n"
            f"Ожидался {host_key_fingerprint(exc.expected_key)}, "
            f"получен {host_key_fingerprint(exc.key)}.\n\n"
            "Это может быть переустановка сервера, но также и перехват соединения. "
            "Подключение остановлено. Если смена ключа ожидаема, удалите старую "
            f"запись для этого хоста из файла {app_known_hosts} "
            "(или ~/.ssh/known_hosts)."
        ) from exc
    except paramiko.AuthenticationException as exc:
        raise SshRemoteError(
            "Ошибка аутентификации SSH: неверный логин, пароль или ключ."
        ) from exc
    except TimeoutError as exc:
        raise SshRemoteError(
            f"Таймаут подключения к {cfg.host}:{cfg.port} ({cfg.timeout_sec} сек)."
        ) from exc
    except (paramiko.SSHException, OSError) as exc:
        raise SshRemoteError(f"Не удалось подключиться по SSH: {exc}") from exc


def list_remote_logs(cfg: SshConfig) -> list[RemoteLogFile]:
    """List .log files inside `cfg.remote_path` (or return single file if path is a file)."""
    remote_target = (cfg.remote_path or "").strip() or "/var/www/html/storage/logs"
    client = _connect_ssh(cfg)
    try:
        sftp = client.open_sftp()
        try:
            try:
                st = sftp.stat(remote_target)
            except FileNotFoundError as exc:
                raise SshRemoteError(
                    f"Путь на сервере не найден: {remote_target}"
                ) from exc
            except PermissionError as exc:
                raise SshRemoteError(
                    f"Нет прав доступа к пути на сервере: {remote_target}"
                ) from exc

            files: list[RemoteLogFile] = []
            if stat.S_ISREG(st.st_mode or 0):
                files.append(
                    RemoteLogFile(
                        name=posixpath.basename(remote_target),
                        remote_path=remote_target,
                        size=int(st.st_size or 0),
                        mtime=(
                            datetime.fromtimestamp(st.st_mtime)
                            if st.st_mtime
                            else None
                        ),
                    )
                )
                return files

            for attr in sftp.listdir_attr(remote_target):
                if stat.S_ISDIR(attr.st_mode or 0):
                    continue
                fname = attr.filename
                lower = fname.lower()
                if not (lower.endswith(".log") or ".log." in lower):
                    continue
                full_remote = posixpath.join(remote_target, fname)
                files.append(
                    RemoteLogFile(
                        name=fname,
                        remote_path=full_remote,
                        size=int(attr.st_size or 0),
                        mtime=(
                            datetime.fromtimestamp(attr.st_mtime)
                            if attr.st_mtime
                            else None
                        ),
                    )
                )

            files.sort(
                key=lambda f: f.mtime or datetime.min,
                reverse=True,
            )
            return files
        finally:
            sftp.close()
    finally:
        client.close()


def download_remote_logs(
    cfg: SshConfig,
    remote_files: Sequence[RemoteLogFile],
    dest_dir: str | Path,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> list[Path]:
    """
    Download selected remote logs into `dest_dir`.
    If `cfg.tail_mb > 0`, downloads at most the last `tail_mb` megabytes of each file
    (aligning to the next newline so records are never cut in half).
    """
    if not remote_files:
        return []

    out_dir = Path(dest_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    host_prefix = _sanitize_host(cfg.host)
    limit_bytes = max(0, int(cfg.tail_mb)) * 1024 * 1024

    downloaded: list[Path] = []
    total_files = len(remote_files)

    client = _connect_ssh(cfg)
    try:
        sftp = client.open_sftp()
        try:
            for idx, rfile in enumerate(remote_files, start=1):
                if progress_cb:
                    progress_cb(idx - 1, total_files, rfile.name)

                local_path = out_dir / f"{host_prefix}__{rfile.name}"
                with sftp.open(rfile.remote_path, "rb") as rf:
                    file_size = rfile.size
                    if file_size <= 0:
                        try:
                            file_size = int(rf.stat().st_size or 0)
                        except Exception:
                            file_size = 0

                    if limit_bytes > 0 and file_size > limit_bytes:
                        rf.seek(file_size - limit_bytes)
                        # Discard first potentially partial line
                        rf.readline()

                    with local_path.open("wb") as lf:
                        while True:
                            chunk = rf.read(65536)
                            if not chunk:
                                break
                            lf.write(chunk)

                downloaded.append(local_path)
                if progress_cb:
                    progress_cb(idx, total_files, rfile.name)
        finally:
            sftp.close()
    except SshRemoteError:
        raise
    except Exception as exc:
        raise SshRemoteError(f"Ошибка при скачивании файла по SFTP: {exc}") from exc
    finally:
        client.close()

    return downloaded
