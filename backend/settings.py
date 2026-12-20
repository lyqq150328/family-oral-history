"""本地配置读写：讯飞听写凭据、大语言模型（OpenAI 兼容）配置存 SQLite settings 表，
支持环境变量 / .env 回退。

读取优先级：SQLite settings 表 > 进程环境变量 > 项目根目录 .env 文件。
APIKey / APISecret 只在后端内部使用，对外只返回脱敏后的掩码。
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from .database import PROJECT_ROOT, get_registry_connection as get_connection

XFYUN_FIELDS = ("app_id", "api_key", "api_secret")

# 对外字段名 → settings 表的 key
DB_KEY_MAP = {
    "app_id": "xfyun_app_id",
    "api_key": "xfyun_api_key",
    "api_secret": "xfyun_api_secret",
}

# 对外字段名 → 环境变量 / .env 的键名
ENV_KEY_MAP = {
    "app_id": "XFYUN_APPID",
    "api_key": "XFYUN_API_KEY",
    "api_secret": "XFYUN_API_SECRET",
}

# 大语言模型（OpenAI 兼容接口）：base_url / api_key / model
LLM_FIELDS = ("base_url", "api_key", "model")

LLM_DB_KEY_MAP = {
    "base_url": "llm_base_url",
    "api_key": "llm_api_key",
    "model": "llm_model",
}

LLM_ENV_KEY_MAP = {
    "base_url": "LLM_BASE_URL",
    "api_key": "LLM_API_KEY",
    "model": "LLM_MODEL",
}

ENV_FILE = PROJECT_ROOT / ".env"
MAX_VALUE_LENGTH = 256


def _read_dotenv() -> dict[str, str]:
    """读取项目根目录 .env（KEY=VALUE 简单格式；不存在或不可读时返回空）。"""
    values: dict[str, str] = {}
    if not ENV_FILE.is_file():
        return values
    try:
        for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def _db_settings() -> dict[str, str]:
    try:
        with get_connection() as connection:
            rows = connection.execute("SELECT key, value FROM settings").fetchall()
        return {row["key"]: row["value"] for row in rows if row["value"]}
    except sqlite3.Error:
        return {}


def _resolve_fields(
    fields: tuple[str, ...],
    db_key_map: dict[str, str],
    env_key_map: dict[str, str],
    db_values: dict[str, str],
    dotenv_values: dict[str, str],
) -> tuple[dict[str, str], dict[str, str]]:
    """按 数据库 > 环境变量 > .env 的顺序解析一组配置字段，并记录每项来源。"""
    config: dict[str, str] = {}
    sources: dict[str, str] = {}
    for field in fields:
        value = str(db_values.get(db_key_map[field], "")).strip()
        if value:
            config[field] = value
            sources[field] = "database"
            continue
        value = str(
            os.environ.get(env_key_map[field]) or dotenv_values.get(env_key_map[field]) or ""
        ).strip()
        config[field] = value
        sources[field] = "env" if value else "none"
    return config, sources


def _summarize_source(
    sources: dict[str, str], config: dict[str, str], required: tuple[str, ...]
) -> str:
    used = {sources[field] for field in required if config.get(field)}
    if not used:
        return "none"
    if used == {"database"}:
        return "database"
    if used <= {"env"}:
        return "env"
    return "mixed"


def _upsert_settings(updates: dict[str, str]) -> None:
    if not updates:
        return
    with get_connection() as connection:
        connection.executemany(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            list(updates.items()),
        )
        connection.commit()


def get_xfyun_config() -> dict[str, Any]:
    """后端内部使用：返回完整凭据与来源（含明文密钥，切勿直接返回给前端）。"""
    db_values = _db_settings()
    dotenv_values = _read_dotenv()
    config, sources = _resolve_fields(
        XFYUN_FIELDS, DB_KEY_MAP, ENV_KEY_MAP, db_values, dotenv_values
    )
    config["sources"] = sources  # type: ignore[assignment]
    config["configured"] = all(config[field] for field in XFYUN_FIELDS)
    return config


def mask_secret(value: str) -> str:
    """脱敏：保留首尾各 4 位，中间用圆点遮住；过短则全部遮住。"""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 10:
        return "•" * len(text)
    return f"{text[:4]}{'•' * 6}{text[-4:]}"


def public_xfyun_settings() -> dict[str, Any]:
    """可安全返回给前端的讯飞配置概览（不含 APIKey / APISecret 明文）。"""
    config = get_xfyun_config()
    return {
        "configured": bool(config["configured"]),
        "source": _summarize_source(config["sources"], config, XFYUN_FIELDS),
        "app_id": config["app_id"],
        "app_id_set": bool(config["app_id"]),
        "api_key_set": bool(config["api_key"]),
        "api_secret_set": bool(config["api_secret"]),
        "api_key_masked": mask_secret(config["api_key"]),
        "api_secret_masked": mask_secret(config["api_secret"]),
        "env_file": str(ENV_FILE.name),
    }


def save_xfyun_settings(
    app_id: str | None = None,
    api_key: str | None = None,
    api_secret: str | None = None,
) -> dict[str, Any]:
    """保存到 settings 表；留空（None / 空字符串）表示保持原值不变。"""
    updates: dict[str, str] = {}
    for field, value in (("app_id", app_id), ("api_key", api_key), ("api_secret", api_secret)):
        if value is None:
            continue
        clean = str(value).strip()
        if not clean:
            continue
        if len(clean) > MAX_VALUE_LENGTH:
            raise ValueError(f"{field} 过长（最多 {MAX_VALUE_LENGTH} 个字符）")
        updates[DB_KEY_MAP[field]] = clean

    _upsert_settings(updates)
    return public_xfyun_settings()


# ---------- 大语言模型（OpenAI 兼容 Chat Completions） ----------


def get_llm_config() -> dict[str, Any]:
    """后端内部使用：返回完整 LLM 配置（含明文 api_key，切勿直接返回给前端）。

    base_url 与 model 必填；api_key 可为空（本地模型 / 免密钥网关）。
    """
    db_values = _db_settings()
    dotenv_values = _read_dotenv()
    config, sources = _resolve_fields(
        LLM_FIELDS, LLM_DB_KEY_MAP, LLM_ENV_KEY_MAP, db_values, dotenv_values
    )
    config["sources"] = sources  # type: ignore[assignment]
    config["configured"] = bool(config.get("base_url") and config.get("model"))
    return config


def public_llm_settings() -> dict[str, Any]:
    """可安全返回给前端的 LLM 配置概览（api_key 只回掩码）。"""
    config = get_llm_config()
    return {
        "configured": bool(config["configured"]),
        "source": _summarize_source(config["sources"], config, ("base_url", "model")),
        "base_url": config["base_url"],
        "model": config["model"],
        "base_url_set": bool(config["base_url"]),
        "model_set": bool(config["model"]),
        "api_key_set": bool(config["api_key"]),
        "api_key_masked": mask_secret(config["api_key"]),
        "env_file": str(ENV_FILE.name),
    }


def save_llm_settings(
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """保存 LLM 配置到 settings 表；留空（None / 空字符串）表示保持原值不变。"""
    updates: dict[str, str] = {}
    for field, value in (("base_url", base_url), ("api_key", api_key), ("model", model)):
        if value is None:
            continue
        clean = str(value).strip()
        if not clean:
            continue
        if len(clean) > MAX_VALUE_LENGTH:
            raise ValueError(f"{field} 过长（最多 {MAX_VALUE_LENGTH} 个字符）")
        if field == "base_url":
            lowered = clean.lower()
            if not (lowered.startswith("http://") or lowered.startswith("https://")):
                raise ValueError("base_url 必须以 http:// 或 https:// 开头")
            clean = clean.rstrip("/")
        updates[LLM_DB_KEY_MAP[field]] = clean

    _upsert_settings(updates)
    return public_llm_settings()
