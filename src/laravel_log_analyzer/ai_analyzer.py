"""AI-powered Laravel error explanation with sensitive data redaction."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .models import LogEntry

AI_PRESETS: dict[str, dict[str, str]] = {
    "openai": {
        "label": "OpenAI (GPT)",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
        "env_key": "GEMINI_API_KEY",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "env_key": "OPENROUTER_API_KEY",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "ollama": {
        "label": "Ollama (локально, без ключа)",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5-coder:7b",
        "env_key": "",
    },
    "custom": {
        "label": "Другой OpenAI-совместимый API",
        "base_url": "http://localhost:8000/v1",
        "model": "gpt-4o-mini",
        "env_key": "",
    },
}

_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/]+=*")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_SECRET_KV_RE = re.compile(
    r'(?i)(["\']?(?:password|passwd|pwd|secret|api_?key|access_?token|refresh_?token|token|authorization|cookie|private_?key)["\']?\s*[:=]\s*)(["\']?)([^"\'\s,}\]]+)\2'
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_LONG_KEY_RE = re.compile(r"\b(?:sk|pk|rk|ghp|gho|github_pat|glpat|xox[abp]|AIza)[-_A-Za-z0-9]{16,}\b")
# scheme://user:password@host (DB / Redis / AMQP DSNs, URLs with credentials)
_URL_CREDS_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^\s:/@\"']+:)([^\s@/\"']+)(@)")
# Laravel APP_KEY and similar base64 secrets
_APP_KEY_RE = re.compile(r"\bbase64:[A-Za-z0-9+/]{20,}={0,2}")
# AWS access key IDs
_AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
# Private key blocks
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
)
# Bound values of SQL in Illuminate\Database\QueryException messages: they often
# contain personal data (names, phones, emails) of real users.
_SQL_BINDINGS_RE = re.compile(r"(?i)((?:values|in)\s*\()([^)]*)(\))")
_SQL_EQ_LITERAL_RE = re.compile(r"(=\s*)('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")
# Card-like numbers (13–19 digits, optional spaces/dashes)
_CARD_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
# Phone numbers in international format (+7 701 123 45 67, +1-202-555-0100)
_PHONE_RE = re.compile(r"(?<![\w+])\+\d[\d\s()\-]{8,16}\d\b")


@dataclass
class AiConfig:
    provider: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    redact_sensitive: bool = True
    timeout_sec: int = 45

    def resolved_api_key(self) -> str:
        if self.api_key.strip():
            return self.api_key.strip()
        preset = AI_PRESETS.get(self.provider, {})
        env_var = preset.get("env_key", "")
        if env_var:
            return os.environ.get(env_var, "").strip()
        return ""


class AiAnalysisError(RuntimeError):
    """Raised when AI analysis request fails."""


def redact_sensitive_text(text: str) -> str:
    """Mask passwords, tokens, API keys, emails, and IPs before sending logs to an LLM."""
    if not text:
        return text
    out = _PEM_RE.sub("<REDACTED_PRIVATE_KEY>", text)
    out = _BEARER_RE.sub(r"\1<REDACTED_TOKEN>", out)
    out = _JWT_RE.sub("<REDACTED_JWT>", out)
    out = _URL_CREDS_RE.sub(r"\1<REDACTED>\3", out)
    out = _APP_KEY_RE.sub("<REDACTED_APP_KEY>", out)
    out = _AWS_KEY_RE.sub("<REDACTED_KEY>", out)
    out = _LONG_KEY_RE.sub("<REDACTED_KEY>", out)
    out = _SECRET_KV_RE.sub(r"\1\2<REDACTED>\2", out)
    out = _EMAIL_RE.sub("<REDACTED_EMAIL>", out)
    out = _SQL_BINDINGS_RE.sub(r"\1<REDACTED_VALUES>\3", out)
    out = _SQL_EQ_LITERAL_RE.sub(r"\1'<REDACTED>'", out)
    out = _CARD_RE.sub("<REDACTED_NUMBER>", out)
    out = _PHONE_RE.sub("<REDACTED_PHONE>", out)
    out = _IP_RE.sub("<REDACTED_IP>", out)
    return out


def build_error_prompt(entry: LogEntry, redact: bool = True) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) focused on Laravel diagnostics."""
    system_prompt = (
        "Ты опытный Senior PHP/Laravel-инженер. Проанализируй запись из лога Laravel "
        "и ответь чётко, кратко и по делу на русском языке в формате Markdown со структурой:\n"
        "### 1. Причина ошибки\n"
        "### 2. Где искать проблему\n"
        "### 3. Как исправить (с коротким примером кода PHP/Laravel, если уместно)\n"
        "### 4. Как предотвратить повторение\n"
        "Не выдумывай факты, которых нет в логе; если данных недостаточно, укажи, что именно проверить."
    )

    # Prioritize application frames over vendor/ frames to save tokens and improve accuracy
    app_frames = [f.raw for f in entry.stack_trace if not f.is_vendor][:12]
    vendor_frames = [f.raw for f in entry.stack_trace if f.is_vendor][:6]

    parts = [
        f"Уровень: {entry.level}",
        f"Окружение: {entry.environment}",
        f"Время: {entry.timestamp_raw}",
    ]
    if entry.exception_class:
        parts.append(f"Исключение: {entry.exception_class}")
    if entry.file_location:
        parts.append(f"Локация: {entry.file_location}")
    parts.append(f"\nСообщение:\n{entry.message[:2000]}")

    if entry.context is not None:
        # Exclude huge 'exception' string from context since we send clean stack frames separately
        if isinstance(entry.context, dict):
            compact_ctx = {k: v for k, v in entry.context.items() if k != "exception"}
        else:
            compact_ctx = entry.context
        if compact_ctx:
            ctx_json = json.dumps(compact_ctx, ensure_ascii=False, indent=2)[:1500]
            parts.append(f"\nJSON-контекст:\n{ctx_json}")

    if app_frames:
        parts.append("\nStack trace (код приложения):\n" + "\n".join(app_frames))
    if vendor_frames:
        parts.append("\nStack trace (первые фреймы vendor/):\n" + "\n".join(vendor_frames))
    elif entry.stack_trace_raw and not app_frames:
        parts.append("\nStack trace:\n" + entry.stack_trace_raw[:2500])

    user_prompt = "\n".join(parts)
    if redact:
        user_prompt = redact_sensitive_text(user_prompt)

    return system_prompt, user_prompt


def _call_openai_compatible(
    config: AiConfig, system_prompt: str, user_prompt: str
) -> str:
    base = config.base_url.rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"

    api_key = config.resolved_api_key()
    if config.provider not in ("ollama", "custom") and not api_key:
        raise AiAnalysisError(
            "Не указан API-ключ. Откройте «Настройки ИИ» и введите ключ "
            "(или выберите локальную Ollama)."
        )

    payload = {
        "model": config.model.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    body = _execute_http(req, config.timeout_sec)

    try:
        data = json.loads(body)
        choices = data.get("choices") or []
        if not choices:
            raise AiAnalysisError(f"Модель вернула пустой ответ: {body[:300]}")
        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise AiAnalysisError("Модель вернула пустой текст ответа.")
        return str(content).strip()
    except json.JSONDecodeError as exc:
        raise AiAnalysisError(f"Некорректный JSON-ответ от API: {exc}") from exc


def _call_gemini(config: AiConfig, system_prompt: str, user_prompt: str) -> str:
    api_key = config.resolved_api_key()
    if not api_key:
        raise AiAnalysisError(
            "Не указан API-ключ Google Gemini. Откройте «Настройки ИИ» и введите ключ."
        )

    base = config.base_url.rstrip("/")
    model = config.model.strip()
    # The key goes in a header, not the URL: URLs end up in proxy logs,
    # error messages and tracebacks.
    url = f"{base}/models/{urllib.parse.quote(model, safe='-._')}:generateContent"

    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {"temperature": 0.2},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    body = _execute_http(req, config.timeout_sec)

    try:
        data = json.loads(body)
        candidates = data.get("candidates") or []
        if not candidates:
            raise AiAnalysisError(f"Gemini вернул пустой ответ: {body[:300]}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        if not text:
            raise AiAnalysisError("Gemini вернул пустой текст ответа.")
        return text
    except json.JSONDecodeError as exc:
        raise AiAnalysisError(f"Некорректный JSON-ответ от Gemini: {exc}") from exc


def _execute_http(req: urllib.request.Request, timeout_sec: int) -> str:
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        if exc.code in (401, 403):
            raise AiAnalysisError(
                f"Ошибка авторизации API (HTTP {exc.code}). Проверьте API-ключ и права доступа.\n{err_body}"
            ) from exc
        if exc.code == 429:
            raise AiAnalysisError(
                f"Превышен лимит запросов или квота API (HTTP 429).\n{err_body}"
            ) from exc
        raise AiAnalysisError(f"Ошибка HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise AiAnalysisError(
            f"Не удалось подключиться к API ({exc.reason}). Проверьте URL, интернет или запуск Ollama."
        ) from exc
    except TimeoutError as exc:
        raise AiAnalysisError(
            f"Превышено время ожидания ответа от ИИ ({timeout_sec} сек)."
        ) from exc


def explain_log_entry(entry: LogEntry, config: AiConfig) -> str:
    """Send a Laravel log entry to the configured LLM and return Markdown explanation."""
    if not config.model.strip():
        raise AiAnalysisError("Не указано имя модели в настройках ИИ.")
    system_prompt, user_prompt = build_error_prompt(
        entry, redact=config.redact_sensitive
    )
    if config.provider == "gemini":
        return _call_gemini(config, system_prompt, user_prompt)
    return _call_openai_compatible(config, system_prompt, user_prompt)
