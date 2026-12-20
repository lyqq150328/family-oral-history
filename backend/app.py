"""FastAPI 入口：提供碎片 API，并托管前端页面与 uploads 静态目录。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import illustration
from . import llm
from . import settings as app_settings
from . import xfyun_iat
from .database import (
    DB_PATH,
    FAMILIES_DIR,
    PROJECT_ROOT,
    create_family,
    ensure_family_db,
    family_db_path,
    get_connection,
    get_family,
    get_registry_connection,
    init_db,
    list_families as db_list_families,
)

FRONTEND_DIR = PROJECT_ROOT / "frontend"
UPLOADS_DIR = PROJECT_ROOT / "uploads"
AUDIO_DIR = UPLOADS_DIR / "audio"
ILLUSTRATIONS_DIR = UPLOADS_DIR / "illustrations"
IAT_LOG_PATH = PROJECT_ROOT / "data" / "xfyun_iat.log"
LLM_LOG_PATH = PROJECT_ROOT / "data" / "llm_generate.log"
PHONE_LOG_PATH = PROJECT_ROOT / "data" / "phone_bind.log"

# 单段录音上限 50MB（16kHz / 16bit / 单声道约 26 分钟）
MAX_AUDIO_BYTES = 50 * 1024 * 1024
FRAGMENT_COLUMNS = "id, audio_path, transcript, speaker, perspective, dialect, created_at"

# 家属端可编辑字段（transcript 只能由讯飞听写写入，不接受人工改动）
MAX_LABEL_LENGTH = 40
ALLOWED_DIALECTS = ("mandarin", "henanese", "sichuanese", "lmz")

# 手机绑定（本地演示模式：未接短信网关，验证码写入日志并由接口回传）
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
PHONE_CODE_TTL_SECONDS = 300
PHONE_RESEND_SECONDS = 60

logger = logging.getLogger("family_history.xfyun_iat")
llm_logger = logging.getLogger("family_history.llm")
phone_logger = logging.getLogger("family_history.phone")

# AI 叙事：单次生成请求的等待上限（秒），可用环境变量 LLM_TIMEOUT 调整
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "180"))
# AI 叙事：输入碎片数量上限（按 created_at 升序取前 N 条，MVP 验收为 3—5 条；0 表示不限制）
LLM_MAX_FRAGMENTS = int(os.environ.get("LLM_MAX_FRAGMENTS", "0") or "0")

# 后台转写状态（内存）：正在转写的 (家庭, 碎片)、最近一次失败信息
_transcribing_keys: set[str] = set()
_transcription_errors: dict[str, dict[str, Any]] = {}
_background_futures: set[asyncio.Future[Any]] = set()


def _frag_key(family_id: int, fragment_id: int) -> str:
    return f"{int(family_id)}:{int(fragment_id)}"


def _setup_logging() -> None:
    """讯飞听写 / AI 叙事日志同时输出到控制台与各自的日志文件（错误码一定可查）。"""
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        IAT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    for target_logger, log_path in (
        (logger, IAT_LOG_PATH),
        (llm_logger, LLM_LOG_PATH),
        (phone_logger, PHONE_LOG_PATH),
    ):
        target_logger.setLevel(logging.INFO)
        target_logger.propagate = False
        if target_logger.handlers:
            continue
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        target_logger.addHandler(stream_handler)
        try:
            file_handler = logging.FileHandler(log_path, encoding="utf-8")
            file_handler.setFormatter(formatter)
            target_logger.addHandler(file_handler)
        except OSError:
            pass


_setup_logging()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 启动时确保注册库（families / settings）、每个家庭的独立库与上传目录存在（重复执行安全）。
    init_db()
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    ILLUSTRATIONS_DIR.mkdir(parents=True, exist_ok=True)
    _setup_logging()
    yield


app = FastAPI(
    title="家声 · 家族口述史 API",
    description="家族口述史 MVP 的本地后端：维护 SQLite 中的声音碎片记录。",
    version="0.1.0",
    lifespan=lifespan,
)


# 本地 MVP 允许任意来源访问接口（便于直接双击 frontend/index.html 调试）。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
)


# ---------- 家庭注册表 / 手机绑定 / 家庭独立数据库 ----------

DEFAULT_FAMILY_ID = 1


def _ensure_family(family_id: int) -> dict[str, Any]:
    """校验家庭存在并返回注册表行；不存在返回 404。"""
    family = get_family(family_id)
    if family is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"家庭不存在（family_id={family_id}）"
        )
    return family


def _mask_phone(phone: str) -> str:
    digits = str(phone or "").strip()
    if len(digits) != 11:
        return ""
    return f"{digits[:3]}****{digits[-4:]}"


def _hash_phone_code(family_id: int, phone: str, code: str) -> str:
    return hashlib.sha256(f"family:{family_id}:{phone}:{code}".encode("utf-8")).hexdigest()


def _family_counts(family_id: int) -> dict[str, int]:
    try:
        with get_connection(family_id) as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total, "
                "COALESCE(SUM(CASE WHEN trim(transcript) != '' THEN 1 ELSE 0 END), 0) AS transcribed "
                "FROM fragments"
            ).fetchone()
        return {"fragment_count": int(row["total"] or 0), "transcribed_count": int(row["transcribed"] or 0)}
    except Exception:  # noqa: BLE001 - 统计失败不影响家庭列表
        return {"fragment_count": 0, "transcribed_count": 0}


def _public_family(row: dict[str, Any]) -> dict[str, Any]:
    family_id = int(row["id"])
    counts = _family_counts(family_id)
    phone = str(row.get("owner_phone") or "")
    return {
        "id": family_id,
        "name": row.get("name") or "",
        "owner_phone_masked": _mask_phone(phone),
        "phone_bound": bool(phone and row.get("phone_verified_at")),
        "phone_verified_at": row.get("phone_verified_at") or None,
        "fragment_count": counts["fragment_count"],
        "transcribed_count": counts["transcribed_count"],
        "database": family_db_path(family_id).relative_to(PROJECT_ROOT).as_posix(),
        "created_at": row.get("created_at"),
    }


def _family_response(family_id: int) -> dict[str, Any]:
    family = _ensure_family(family_id)
    return _public_family(family)


@app.get("/api/health", tags=["system"], summary="健康检查")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "message": "后端已运行",
        "database": DB_PATH.relative_to(PROJECT_ROOT).as_posix(),
        "families_dir": FAMILIES_DIR.relative_to(PROJECT_ROOT).as_posix(),
        "family_count": len(db_list_families()),
    }


class FamilyCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="家庭名称，如「李秀兰家」")


@app.get("/api/families", tags=["families"], summary="家庭列表（每个家庭一个独立 SQLite 库）")
def get_families() -> list[dict[str, Any]]:
    return [_public_family(row) for row in db_list_families()]


@app.post(
    "/api/families",
    tags=["families"],
    summary="新建家庭（自动创建 data/families/family_{id}.db）",
    status_code=status.HTTP_201_CREATED,
)
def post_family(payload: FamilyCreatePayload) -> dict[str, Any]:
    name = str(payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="家庭名称不能为空")
    if len(name) > 30:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="家庭名称过长（最多 30 个字符）")
    if any(row["name"] == name for row in db_list_families()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"已存在同名家庭「{name}」")
    row = create_family(name)
    logger.info("[家庭] 新建家庭 id=%s name=%r db=%s", row["id"], name, family_db_path(int(row["id"])).name)
    return _public_family(row)


@app.get("/api/families/{family_id}", tags=["families"], summary="单个家庭详情（含手机绑定状态）")
def get_family_detail(family_id: int) -> dict[str, Any]:
    return _family_response(family_id)


class PhoneCodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(..., description="11 位大陆手机号")


class PhoneVerifyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(..., description="11 位大陆手机号")
    code: str = Field(..., description="6 位短信验证码")


def _normalize_phone(raw: str) -> str:
    phone = re.sub(r"[\s\-()（）]", "", str(raw or ""))
    if not PHONE_RE.fullmatch(phone):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="手机号格式不正确：请输入 11 位大陆手机号"
        )
    return phone


@app.post("/api/families/{family_id}/phone/code", tags=["families"], summary="发送手机绑定验证码（本地演示模式）")
def send_phone_code(family_id: int, payload: PhoneCodePayload) -> dict[str, Any]:
    family = _ensure_family(family_id)
    phone = _normalize_phone(payload.phone)
    now = datetime.now(timezone.utc)

    with get_registry_connection() as connection:
        row = connection.execute(
            "SELECT phone_code_sent_at FROM families WHERE id = ?", (family_id,)
        ).fetchone()
        sent_at = str(row["phone_code_sent_at"] or "") if row else ""
        if sent_at:
            try:
                sent_dt = datetime.fromisoformat(sent_at.replace("Z", "+00:00"))
                elapsed = (now - sent_dt).total_seconds()
                if elapsed < PHONE_RESEND_SECONDS:
                    wait = int(PHONE_RESEND_SECONDS - elapsed) + 1
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"验证码发送过于频繁，请 {wait} 秒后再试",
                    )
            except ValueError:
                pass

        code = f"{secrets.randbelow(1_000_000):06d}"
        expires_at = (now + timedelta(seconds=PHONE_CODE_TTL_SECONDS)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        connection.execute(
            """
            UPDATE families
               SET phone_code_hash = ?, phone_code_expires_at = ?, phone_code_sent_at = ?
             WHERE id = ?
            """,
            (_hash_phone_code(family_id, phone, code), expires_at, now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", family_id),
        )
        connection.commit()

    masked = _mask_phone(phone)
    phone_logger.info(
        "[手机绑定] 发送验证码 family=%s(%s) phone=%s code=%s 有效期=%ss（本地演示模式，未接短信网关）",
        family_id, family["name"], masked, code, PHONE_CODE_TTL_SECONDS,
    )
    return {
        "sent": True,
        "family_id": family_id,
        "phone_masked": masked,
        "expires_in": PHONE_CODE_TTL_SECONDS,
        "resend_after": PHONE_RESEND_SECONDS,
        "mode": "local_demo",
        "dev_code": code,
        "message": "本地演示模式：未接入短信网关，验证码已写入 data/phone_bind.log 并在此直接返回。",
    }


@app.post("/api/families/{family_id}/phone/verify", tags=["families"], summary="校验验证码并绑定手机号")
def verify_phone_code(family_id: int, payload: PhoneVerifyPayload) -> dict[str, Any]:
    family = _ensure_family(family_id)
    phone = _normalize_phone(payload.phone)
    code = re.sub(r"\s+", "", str(payload.code or ""))
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="验证码应为 6 位数字")

    now = datetime.now(timezone.utc)
    with get_registry_connection() as connection:
        row = connection.execute(
            "SELECT phone_code_hash, phone_code_expires_at FROM families WHERE id = ?", (family_id,)
        ).fetchone()
        stored_hash = str(row["phone_code_hash"] or "") if row else ""
        expires_at = str(row["phone_code_expires_at"] or "") if row else ""
        if not stored_hash or not expires_at:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="尚未发送验证码，请先获取验证码")
        try:
            expires_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        except ValueError:
            expires_dt = now - timedelta(seconds=1)
        if now > expires_dt:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="验证码已过期，请重新获取")
        if not secrets.compare_digest(stored_hash, _hash_phone_code(family_id, phone, code)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="验证码不正确，请核对后重试")

        verified_at = now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        connection.execute(
            """
            UPDATE families
               SET owner_phone = ?, phone_verified_at = ?,
                   phone_code_hash = '', phone_code_expires_at = '', phone_code_sent_at = ''
             WHERE id = ?
            """,
            (phone, verified_at, family_id),
        )
        connection.commit()

    phone_logger.info("[手机绑定] 绑定成功 family=%s(%s) phone=%s", family_id, family["name"], _mask_phone(phone))
    return _family_response(family_id)


@app.delete("/api/families/{family_id}/phone", tags=["families"], summary="解除手机号绑定")
def unbind_phone(family_id: int) -> dict[str, Any]:
    family = _ensure_family(family_id)
    with get_registry_connection() as connection:
        connection.execute(
            """
            UPDATE families
               SET owner_phone = '', phone_verified_at = '',
                   phone_code_hash = '', phone_code_expires_at = '', phone_code_sent_at = ''
             WHERE id = ?
            """,
            (family_id,),
        )
        connection.commit()
    phone_logger.info("[手机绑定] 已解除 family=%s(%s)", family_id, family["name"])
    return _family_response(family_id)


@app.get("/api/fragments", tags=["fragments"], summary="获取某家庭的碎片列表")
def list_fragments(
    family_id: int = Query(DEFAULT_FAMILY_ID, ge=1, description="家庭 id（默认 1）"),
) -> list[dict[str, Any]]:
    """按创建时间倒序返回该家庭独立数据库中的全部碎片；没有记录时返回空数组 []。"""
    _ensure_family(family_id)
    with get_connection(family_id) as connection:
        rows = connection.execute(
            f"""
            SELECT {FRAGMENT_COLUMNS}
            FROM fragments
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()
    return [_decorate_transcript_status(dict(row), family_id) for row in rows]


def _validate_wav(data: bytes) -> None:
    """只接受 RIFF/WAVE 容器，避免把非 WAV 内容写进 uploads/audio/。"""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="audio 必须是有效的 WAV 文件（RIFF/WAVE 头）",
        )


def _next_audio_target() -> Path:
    """生成不重复的保存路径：uploads/audio/fragment_{timestamp}.wav。"""
    while True:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        target = AUDIO_DIR / f"fragment_{stamp}.wav"
        if not target.exists():
            return target


@app.post(
    "/api/fragments",
    tags=["fragments"],
    summary="保存一段口述录音（multipart/form-data）",
    status_code=status.HTTP_201_CREATED,
)
async def create_fragment(
    audio: UploadFile = File(..., description="WAV 音频文件（16kHz / 16bit / 单声道 PCM）"),
    speaker: str = Form("", description="口述者标签，如「李秀兰 · 退休教师」"),
    perspective: str = Form("", description="视角标签，如「妈妈讲外婆」"),
    dialect: str = Form("", description="方言参数：mandarin / henanese / sichuanese 等"),
    family_id: int = Form(DEFAULT_FAMILY_ID, description="家庭 id（默认 1）"),
) -> dict[str, Any]:
    """把 WAV 落盘到 uploads/audio/ 并在该家庭独立库的 fragments 表插入一条记录。"""
    _ensure_family(family_id)
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="音频文件过大（上限 50MB）")
    _validate_wav(data)

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    target = _next_audio_target()
    target.write_bytes(data)
    # 数据库里保存相对项目根目录的路径，对应静态地址 /uploads/audio/<文件名>
    audio_path = target.relative_to(PROJECT_ROOT).as_posix()

    try:
        with get_connection(family_id) as connection:
            cursor = connection.execute(
                """
                INSERT INTO fragments (audio_path, transcript, speaker, perspective, dialect)
                VALUES (?, '', ?, ?, ?)
                """,
                (audio_path, speaker.strip(), perspective.strip(), dialect.strip()),
            )
            connection.commit()
            row = connection.execute(
                f"SELECT {FRAGMENT_COLUMNS} FROM fragments WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
    except Exception:
        target.unlink(missing_ok=True)  # 入库失败时回滚已落盘的音频文件
        raise HTTPException(status_code=500, detail="保存碎片记录失败") from None

    if row is None:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="保存碎片记录失败")

    record = dict(row)
    record["family_id"] = family_id
    # WAV 已落盘且入库成功：放进后台线程做讯飞听写，避免阻塞本次 POST 响应。
    _schedule_transcription(family_id, record["id"], target, record["dialect"])
    record["transcript_status"] = "processing"
    return record


class XfyunSettingsPayload(BaseModel):
    app_id: str | None = Field(default=None, description="讯飞应用 APPID")
    api_key: str | None = Field(default=None, description="APIKey；留空表示保持原值")
    api_secret: str | None = Field(default=None, description="APISecret；留空表示保持原值")


@app.get("/api/settings", tags=["settings"], summary="读取本地配置概览（密钥脱敏）")
def get_settings() -> dict[str, Any]:
    """只返回掩码与是否已配置，绝不回传 APIKey / APISecret / LLM api_key 明文。"""
    return {
        "xfyun": app_settings.public_xfyun_settings(),
        "llm": app_settings.public_llm_settings(),
    }


@app.put("/api/settings/xfyun", tags=["settings"], summary="保存讯飞听写凭据到本地 settings 表")
def update_xfyun_settings(payload: XfyunSettingsPayload) -> dict[str, Any]:
    try:
        updated = app_settings.save_xfyun_settings(payload.app_id, payload.api_key, payload.api_secret)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
    logger.info(
        "[讯飞听写] 本地配置已更新：configured=%s source=%s app_id=%s",
        updated["configured"],
        updated["source"],
        updated["app_id"] or "-",
    )
    return {"xfyun": updated}


class LlmSettingsPayload(BaseModel):
    base_url: str | None = Field(default=None, description="OpenAI 兼容接口地址，如 https://api.openai.com/v1")
    api_key: str | None = Field(default=None, description="API Key；留空表示保持原值")
    model: str | None = Field(default=None, description="模型名，如 gpt-4o-mini")


@app.put("/api/settings/llm", tags=["settings"], summary="保存大语言模型（OpenAI 兼容）配置到本地 settings 表")
def update_llm_settings(payload: LlmSettingsPayload) -> dict[str, Any]:
    try:
        updated = app_settings.save_llm_settings(payload.base_url, payload.api_key, payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
    llm_logger.info(
        "[AI叙事] 本地配置已更新：configured=%s source=%s base_url=%s model=%s",
        updated["configured"],
        updated["source"],
        updated["base_url"] or "-",
        updated["model"] or "-",
    )
    return {"llm": updated}


def _record_transcription_error(
    family_id: int,
    fragment_id: int,
    code: str,
    message: str,
    sid: str | None = None,
) -> None:
    logger.error(
        "[讯飞听写] 错误 family=%s id=%s code=%s message=%s sid=%s",
        family_id,
        fragment_id,
        code,
        message,
        sid or "-",
    )
    _transcription_errors[_frag_key(family_id, fragment_id)] = {
        "code": str(code),
        "message": str(message),
        "sid": str(sid) if sid else None,
    }


def _run_transcription(family_id: int, fragment_id: int, audio_file: Path, dialect: str) -> None:
    """后台线程：读取 WAV 的 PCM → 调讯飞听写 → 把拼接文本写回该家庭库的 fragments.transcript。"""
    key = _frag_key(family_id, fragment_id)
    started = time.perf_counter()
    try:
        config = app_settings.get_xfyun_config()
        if not config["configured"]:
            logger.warning(
                "[讯飞听写] 未配置 APPID/APIKey/APISecret，跳过转写 family=%s id=%s"
                "（可在页面「配置 / 讯飞听写」填写，或写入 .env / 环境变量）",
                family_id,
                fragment_id,
            )
            _transcription_errors[key] = {
                "code": "NOT_CONFIGURED",
                "message": "未配置讯飞 APPID / APIKey / APISecret",
                "sid": None,
            }
            return

        pcm = xfyun_iat.read_wav_pcm(audio_file)
        dialect_key = (dialect or "").strip().lower()
        accent = xfyun_iat.accent_for_dialect(dialect)
        if dialect_key and dialect_key not in xfyun_iat.ACCENT_MAP:
            logger.warning(
                "[讯飞听写] 未识别的 dialect=%r，accent 回退为 %s（id=%s）",
                dialect,
                accent,
                fragment_id,
            )

        logger.info(
            "[讯飞听写] 开始 id=%s dialect=%s accent=%s 音频=%.2fs（PCM %d 字节）",
            fragment_id,
            dialect or "-",
            accent,
            len(pcm) / 32000.0,
            len(pcm),
        )
        result = xfyun_iat.transcribe_pcm(
            pcm,
            app_id=config["app_id"],
            api_key=config["api_key"],
            api_secret=config["api_secret"],
            accent=accent,
        )
        text = (result.get("text") or "").strip()
        if not text:
            raise xfyun_iat.XfyunIatError(
                "EMPTY_RESULT",
                "讯飞返回成功（code=0）但未识别到文字，可能录音过短或没有清晰语音",
                result.get("sid"),
            )

        with get_connection(family_id) as connection:
            connection.execute(
                "UPDATE fragments SET transcript = ? WHERE id = ?", (text, fragment_id)
            )
            connection.commit()
        _transcription_errors.pop(key, None)
        logger.info(
            "[讯飞听写] 成功 family=%s id=%s sid=%s accent=%s 帧数=%s 耗时=%.2fs 文本=%r",
            family_id,
            fragment_id,
            result.get("sid") or "-",
            accent,
            result.get("frames"),
            time.perf_counter() - started,
            text,
        )
    except xfyun_iat.XfyunIatError as exc:
        _record_transcription_error(family_id, fragment_id, exc.code, exc.message, exc.sid)
    except Exception as exc:  # noqa: BLE001 - 后台线程兜底，确保错误码一定进日志
        _record_transcription_error(family_id, fragment_id, type(exc).__name__, str(exc) or "未知异常")
    finally:
        _transcribing_keys.discard(key)


def _schedule_transcription(family_id: int, fragment_id: int, audio_file: Path, dialect: str) -> None:
    """POST 保存成功后立即返回，转写放进默认线程池后台执行。"""
    key = _frag_key(family_id, fragment_id)
    _transcribing_keys.add(key)
    _transcription_errors.pop(key, None)
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(
        None, _run_transcription, family_id, fragment_id, audio_file, dialect
    )
    _background_futures.add(future)
    future.add_done_callback(_background_futures.discard)


class FragmentUpdatePayload(BaseModel):
    """家属端编辑请求体：只接受这三个字段，额外字段（如 transcript）直接 422。"""

    model_config = ConfigDict(extra="forbid")

    speaker: str | None = Field(default=None, description="口述者标签；省略保持原值，空串清空")
    perspective: str | None = Field(default=None, description="视角标签；省略保持原值，空串清空")
    dialect: str | None = Field(default=None, description="mandarin / henanese / sichuanese")


def _decorate_transcript_status(
    record: dict[str, Any], family_id: int = DEFAULT_FAMILY_ID
) -> dict[str, Any]:
    """给记录附加 family_id / transcript_status / transcript_error（列表与单条接口共用）。"""
    fragment_id = record.get("id")
    key = _frag_key(family_id, int(fragment_id)) if fragment_id is not None else ""
    error_info: dict[str, Any] | None = None
    if (record.get("transcript") or "").strip():
        transcript_status = "done"
    elif key in _transcribing_keys:
        transcript_status = "processing"
    elif key in _transcription_errors:
        error_info = dict(_transcription_errors[key])
        code = error_info.get("code")
        if code == "NOT_CONFIGURED":
            transcript_status = "skipped"
        elif code == "EMPTY_RESULT":
            transcript_status = "empty"
        else:
            transcript_status = "error"
    else:
        transcript_status = "empty"
    record["family_id"] = family_id
    record["transcript_status"] = transcript_status
    record["transcript_error"] = error_info
    return record


@app.get("/api/fragments/{fragment_id}", tags=["fragments"], summary="获取单条碎片（附转写状态）")
def get_fragment(
    fragment_id: int,
    family_id: int = Query(DEFAULT_FAMILY_ID, ge=1, description="家庭 id"),
) -> dict[str, Any]:
    """返回单条记录；额外附带 transcript_status 与 transcript_error 供前端轮询转写进度。"""
    _ensure_family(family_id)
    with get_connection(family_id) as connection:
        row = connection.execute(
            f"SELECT {FRAGMENT_COLUMNS} FROM fragments WHERE id = ?", (fragment_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="碎片不存在")
    return _decorate_transcript_status(dict(row), family_id)


@app.patch(
    "/api/fragments/{fragment_id}",
    tags=["fragments"],
    summary="家属端编辑口述者 / 视角 / 方言（不改动转写文本）",
)
def update_fragment(
    fragment_id: int,
    payload: FragmentUpdatePayload,
    family_id: int = Query(DEFAULT_FAMILY_ID, ge=1, description="家庭 id"),
) -> dict[str, Any]:
    """局部更新 speaker / perspective / dialect；transcript 保持讯飞原始结果，绝不在此修改。

    字段省略表示保持原值；传空字符串可清空 speaker / perspective；dialect 只接受
    mandarin / henanese / sichuanese（及历史值 lmz）。未知字段（如 transcript）返回 422。
    """
    _ensure_family(family_id)
    provided = payload.model_fields_set
    if not provided:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="至少提供 speaker / perspective / dialect 之一",
        )

    updates: dict[str, str] = {}
    for field in ("speaker", "perspective"):
        if field not in provided or getattr(payload, field) is None:
            continue
        value = str(getattr(payload, field)).strip()
        if len(value) > MAX_LABEL_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{field} 过长（最多 {MAX_LABEL_LENGTH} 个字符）",
            )
        updates[field] = value

    if "dialect" in provided and payload.dialect is not None:
        dialect = str(payload.dialect).strip().lower()
        if dialect not in ALLOWED_DIALECTS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="dialect 仅支持 mandarin（普通话）/ henanese（河南话）/ sichuanese（四川话）",
            )
        updates["dialect"] = dialect

    if not updates:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="没有可更新的字段（speaker / perspective / dialect 均未提供有效值）",
        )

    with get_connection(family_id) as connection:
        exists = connection.execute(
            "SELECT 1 FROM fragments WHERE id = ?", (fragment_id,)
        ).fetchone()
        if exists is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="碎片不存在")

        assignments = ", ".join(f"{column} = ?" for column in updates)
        # 列名来自上面的固定白名单，值全部走参数绑定；SQL 不涉及 transcript 列。
        connection.execute(
            f"UPDATE fragments SET {assignments} WHERE id = ?",
            (*updates.values(), fragment_id),
        )
        connection.commit()
        row = connection.execute(
            f"SELECT {FRAGMENT_COLUMNS} FROM fragments WHERE id = ?", (fragment_id,)
        ).fetchone()

    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="碎片不存在")

    record = _decorate_transcript_status(dict(row), family_id)
    logger.info(
        "[碎片编辑] family=%s id=%s 更新字段=%s speaker=%r perspective=%r dialect=%r（transcript 未改动）",
        family_id,
        fragment_id,
        ",".join(updates),
        record["speaker"],
        record["perspective"],
        record["dialect"],
    )
    return record


# ---------- 第 6 轮：POST /api/generate —— 按视角聚合碎片，调用大语言模型生成叙事 ----------

NARRATIVE_SYSTEM_PROMPT = """你是一位以斯蒂芬·茨威格心理传记笔法写作的叙事者。你的任务是基于给定的口述碎片，以指定视角生成一段传记叙事。茨威格风格的核心是：不罗列生平事件，而是从碎片中选取能够揭示人物性格的瞬间，追问人物在特定处境中的内在动机、矛盾与选择。叙事要具体、有场景感，避免“善良”“坚强”“伟大”这类概括性形容词。
你必须严格遵守以下输出格式，不得合并：
【叙事正文】 只使用碎片中明确出现的事实、原话和细节。任何为了叙事连贯而添加的心理阐释、场景连接、氛围描写、因果推断，一律不得写入这一部分。
【推断与补充】 逐条列出你在叙事正文中没有写入、但为了叙事连贯而想到的内容，每条标注“推断”或“补充”，并说明它基于哪条碎片或哪个空白。让读者可以自行判断保留或删除。
视角约束：严格以指定视角（如“妈妈”）的认知边界叙述，不写入该视角不可能知道的信息。碎片中如果有方言词汇或口语表达，在叙事正文中至少保留一处原样引用，不要全部转写为标准书面语。

补充硬性要求（与上文同时生效）：
1. 叙事正文中每一个非直接引语的描述性短语，必须能在碎片文本或原始音频转写中找到依据，否则必须归入推断部分。
2. 输出只包含【叙事正文】与【推断与补充】两个部分，先后顺序固定，不要添加其他标题、前言或后记，不得合并。
3. 【推断与补充】至少列出 2 条，每条单独一行，以“推断：”或“补充：”开头，写明依据的碎片编号（如“#001”）或明确指出这是碎片未提及的空白；不得只写“无”“没有”之类的空话。即使叙事正文的语句都来自碎片，也要写出你在连贯叙事时所做的处理：例如把两条碎片里的不同说法视为同一件事、把碎片里的称呼换成指定视角下的称谓、在片段之间补出的时间先后或因果衔接，并注明各自依据的碎片编号。
4. 叙事正文不得出现碎片中没有的具体事实（人名、地名、年份、职业、事件、数字、亲属关系等）；为了叙事连贯需要交代时，只能写进【推断与补充】并标注“推断”。
5. 不要把不同碎片中没有明确说明是同一对象的人名、地名、机构名或事件直接合并为同一件事，也不要添加碎片未写明的因果或时间关系；若为了叙事连贯必须这样处理，只能在【推断与补充】中说明，叙事正文保持碎片原样。
6. 直接引用碎片原话时请使用引号并逐字保留原文（包括人称代词、方言词与语气词），不得在引号内改写称谓或替换字词；需要按视角转换称谓时，把引文以外的转述写成该视角的说法，引号内保持原样。
7. 按指定视角转换称呼时，只能改变称谓，不能改变所指的人：碎片里的“我 / 俺”指说话人，“你 / 你妈”指听者或听者的亲属；改写后必须核对所指对象没有变，拿不准时保留原话引用，严禁把碎片中属于他人的经历写成叙述者自己的经历。
8. 叙事正文要写成一段连贯的叙事散文：把多条碎片按时间与主题自然衔接起来，可以保留一两处方言原话引用，但不要把每条碎片整段照抄或逐条罗列；衔接处只使用碎片中出现过的动作、时间词、称谓与细节，不要为了文采添加碎片没有的场景、氛围、评价或心理活动。"""

_SECTION_NARRATIVE_RE = re.compile(r"【\s*叙事正文\s*】")
_SECTION_INFERENCE_RE = re.compile(r"【\s*推断与补充\s*】")
_LIST_BULLET_RE = re.compile(r"^\s*(?:[-*•·]|(?:\d+|[一二三四五六七八九十]+)[.、)）])\s*")
_INLINE_LABEL_RE = re.compile(r"(?=(?:推断|补充)\s*[：:])")


class GeneratePayload(BaseModel):
    """POST /api/generate 请求体。

    - 只传 perspective：第 6 轮口径，按 perspective 聚合该视角下 transcript 非空的碎片。
    - 传 speaker（可选再传 subject_name）：第 7 轮对比视角口径，按口述者聚合同一组原始碎片，
      perspective 只作为本次叙事的视角约束（同一组碎片可用不同 perspective 分别生成）。
    """

    model_config = ConfigDict(extra="forbid")

    perspective: str = Field(..., description="视角标签，如「妈妈讲外婆」「外婆自述」")
    speaker: str | None = Field(
        default=None,
        description="口述者标签；提供时按 speaker 聚合同一组碎片（对比视角模式），不再按 perspective 过滤碎片",
    )
    subject_name: str | None = Field(
        default=None,
        description="传主姓名（如「张翠花」）；提供时提示词要求叙事优先用姓名指称传主，而不是只用关系称谓",
    )
    warmth: int = Field(
        default=50,
        ge=0,
        le=100,
        description="文字温度 0—100：越低越克制冷静（档案体），越高越温暖抒情（不改变事实边界）",
    )
    family_id: int = Field(default=DEFAULT_FAMILY_ID, ge=1, description="家庭 id（读取对应家庭独立库）")


# 文字温度：分档说明（接口随响应返回，提示词与前端共用同一套文案）
_WARMTH_BANDS: tuple[tuple[int, str, str], ...] = (
    (24, "清冷 · 档案体", "句子短、少形容词，像一份整理过的口述档案，情绪压在事实后面"),
    (44, "克制", "平静叙述，偶尔一处细节流露情绪，不铺陈、不感叹"),
    (64, "温润", "语气柔和，允许有节制的体贴与画面感，但不过分渲染"),
    (84, "温暖", "笔触带暖意，可写出人物之间的照拂与牵挂，用词更亲近"),
    (100, "炽热", "浓烈而深情，可充分写出岁月里的疼惜与敬意，但意象必须落在碎片已有的事实上"),
)


def _warmth_info(warmth: int) -> dict[str, Any]:
    value = max(0, min(100, int(warmth)))
    for upper, label, desc in _WARMTH_BANDS:
        if value <= upper:
            return {"value": value, "label": label, "description": desc}
    return {"value": value, "label": _WARMTH_BANDS[-1][1], "description": _WARMTH_BANDS[-1][2]}


def _warmth_lines(warmth: int) -> str:
    """文字温度要求：只调节语气、节奏与用词冷暖，不突破事实边界。"""
    info = _warmth_info(warmth)
    return (
        f"文字温度：{info['value']}/100（{info['label']}）。{info['description']}。"
        "文字温度只影响语气、句式节奏和用词的冷暖，不得改变事实边界："
        "仍然不得添加碎片中没有的事实、场景或人物心理活动；"
        "任何为烘托温度而想到的心理阐释或场景衔接，只能写入【推断与补充】。"
    )


# 对比视角模式的口述者标签长度上限（口述者标签本体仍以家属端编辑的 40 字为主）
MAX_SPEAKER_LENGTH = 80

_FIRST_PERSON_RE = re.compile(r"(自述|自传|自白|自叙|自道|讲自己|说自己|回忆自己|我这一生|口述自己)")
_THIRD_PERSON_RE = re.compile(r"(讲|说|谈|忆|眼中的|眼里的|记忆中的|口中的)")


def _perspective_rule(perspective: str) -> str:
    """按视角标签生成明确的「视角约束」段落（写进 user prompt，并随接口返回）。

    - 「外婆自述」类 → 第一人称自述约束（只写传主本人亲历、亲感、亲口说过的事）
    - 「妈妈讲外婆」类 → 第三人称转述约束（只写讲述人在场见闻与亲耳听传主说过的话）
    - 其余 → 通用认知边界约束
    """
    text = perspective.strip()
    if _FIRST_PERSON_RE.search(text):
        return (
            f"本次视角约束（{text}）：第一人称自述。用“我”来叙述，叙述者就是传主本人；"
            "只写传主亲历、亲见、亲耳听到、亲身感受或亲口说过的内容，不写传主不在场时发生的事，"
            "不借他人或全知视角补写传主不可能知道的细节、他人的内心活动；"
            "传主自己的心理活动也只能依据碎片原话，或明确标注为“推断”写入【推断与补充】。"
        )
    if _THIRD_PERSON_RE.search(text):
        return (
            f"本次视角约束（{text}）：第三人称转述。叙述者是「{text}」中承担“讲 / 说 / 忆”的那个人"
            "（如“妈妈讲外婆”里的妈妈），以晚辈或旁观者的身份讲传主；"
            "只能写这位叙述者亲眼所见、亲耳所闻、亲身在场经历，或亲耳听传主说过的话；"
            "传主的内心活动只能通过其原话、外在举动或明确标注为“推断”的内容呈现，"
            "不得直接写成全知事实，不得写叙述者不可能知道的场景、细节或他人心理。"
        )
    return (
        f"本次视角约束（{text}）：严格以「{text}」这一视角的认知边界叙述，"
        "只写该视角能够知道、看到、听到或亲口说过的内容，不写该视角不可能知道的信息。"
    )


def _subjectivity_lines(subject_name: str) -> str:
    """人物主体性要求：优先用姓名指称传主，关系称谓只作补充。"""
    name = subject_name.strip()
    return (
        f"人物主体性要求：传主姓名是「{name}」。请把{name}写成一个有名字、有来历的具体的人："
        f"叙事正文中优先用「{name}」指称传主，关系称谓（如外婆、妈妈、她）只在交代亲属关系或避免重复时使用；"
        "不要让“外婆”“妈妈”这类关系角色盖过她的姓名，也不要用角色标签代替一个具体的人。"
    )


def _format_time_for_prompt(value: Any) -> str:
    """把记录里的 UTC 时间转成本地时间字符串（解析失败时原样返回）。"""
    text = str(value or "").strip()
    if not text:
        return "（未知）"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return text


def _build_material_text(
    fragments: list[dict[str, Any]], *, include_perspective: bool = True
) -> str:
    """把同一组碎片拼成素材文本：编号 / 口述者 /（视角）/ 方言 / 时间 / 原始转写。

    对比视角模式下同一组碎片的归档 perspective 标签可能与本次叙述视角不同，
    此时 include_perspective=False，避免模型把归档标签误当成叙述视角。
    """
    blocks: list[str] = []
    for fragment in fragments:
        fragment_id = int(fragment["id"])
        speaker = str(fragment.get("speaker") or "").strip() or "（未填写）"
        perspective = str(fragment.get("perspective") or "").strip() or "（未填写）"
        dialect = str(fragment.get("dialect") or "").strip() or "（未填写）"
        transcript = str(fragment.get("transcript") or "").strip()
        lines = [f"碎片 #{fragment_id:03d}", f"口述者：{speaker}"]
        if include_perspective:
            lines.append(f"视角：{perspective}")
        lines.extend(
            [
                f"方言：{dialect}",
                f"收录时间：{_format_time_for_prompt(fragment.get('created_at'))}",
                f"原始转写：\n{transcript}",
            ]
        )
        blocks.append("\n".join(lines))
    return "\n\n---\n\n".join(blocks)


def _build_generation_messages(
    perspective: str,
    fragments: list[dict[str, Any]],
    *,
    speaker: str | None = None,
    subject_name: str | None = None,
    perspective_rule: str | None = None,
    warmth: int = 50,
) -> list[dict[str, str]]:
    """组装 OpenAI 兼容 messages：system 为固定提示词，user 为指定视角 + 碎片素材 + 本次视角约束。

    - 第 6 轮（未传 speaker）：素材来自 perspective 匹配的碎片。
    - 第 7 轮（传了 speaker）：素材是同一口述者的一整组碎片，供不同视角并置对比；
      提示词中只替换「指定视角 / 视角约束 / 人物主体性」部分，不更换素材。
    """
    speaker_key = (speaker or "").strip()
    speaker_mode = bool(speaker_key)
    material = _build_material_text(fragments, include_perspective=not speaker_mode)
    rule = perspective_rule or _perspective_rule(perspective)

    if speaker_mode:
        intro = (
            f"指定视角：{perspective}\n"
            f"素材：以下 {len(fragments)} 条口述碎片均来自同一口述者「{speaker_key}」且转写文本非空，"
            "按收录时间（created_at）从早到晚排列。这组素材会同时用于多个视角的对比呈现，"
            "本次只按「指定视角」写作；碎片原始转写保留口语与方言词，未做润色与标点规范化：\n\n"
        )
    else:
        intro = (
            f"指定视角：{perspective}\n"
            f"素材：以下是从 fragments 表中取出的 {len(fragments)} 条口述碎片，perspective 均为"
            f"「{perspective}」且转写文本非空，按收录时间（created_at）从早到晚排列。"
            "转写文本是原始语音识别结果，保留口语与方言词，未做润色与标点规范化：\n\n"
        )

    extras: list[str] = []
    if subject_name and subject_name.strip():
        extras.append(_subjectivity_lines(subject_name))
    extras.append(rule)
    extras.append(_warmth_lines(warmth))
    if speaker_mode:
        extras.append(
            "对比要求：只按当前视角写出你的理解与侧重点，不必兼顾、调和或回应其他视角；"
            "如果你的心理阐释、因果推断与其他视角不同，照实写进【推断与补充】即可，不要为了折中而削弱差异。"
        )

    user_content = (
        f"{intro}{material}\n\n"
        + "\n".join(extras)
        + f"\n\n请以「{perspective}」这一视角，严格按系统提示词的格式输出：先【叙事正文】，"
        "后【推断与补充】（逐条列出，写明依据的碎片编号或指出空白）。"
    )
    return [
        {"role": "system", "content": NARRATIVE_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def _parse_narrative_sections(content: str) -> dict[str, Any]:
    """把模型输出拆成「叙事正文」与「推断与补充」两块（保留原文，不做改写/融合）。"""
    text = str(content or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    warnings: list[str] = []

    narrative_match = _SECTION_NARRATIVE_RE.search(text)
    inference_match = _SECTION_INFERENCE_RE.search(text)

    narrative = ""
    inferences_raw = ""
    if narrative_match and inference_match and narrative_match.start() < inference_match.start():
        narrative = text[narrative_match.end() : inference_match.start()]
        inferences_raw = text[inference_match.end() :]
    elif narrative_match and not inference_match:
        narrative = text[narrative_match.end() :]
        warnings.append("模型输出缺少【推断与补充】标记，推断与补充为空。")
    elif inference_match and not narrative_match:
        narrative = text[: inference_match.start()]
        inferences_raw = text[inference_match.end() :]
        warnings.append("模型输出缺少【叙事正文】标记，已取【推断与补充】之前的文字作为正文。")
    else:
        narrative = text
        warnings.append("模型未按格式输出【叙事正文】/【推断与补充】标记，原始返回整体显示在叙事正文中。")

    narrative = narrative.lstrip("*：: \n\t").rstrip("* \n\t").strip()
    inferences_raw = inferences_raw.lstrip("*：: \n\t").strip()

    items: list[str] = []
    for raw_line in inferences_raw.split("\n"):
        line = raw_line.replace("**", "").strip()
        if not line:
            continue
        for part in _INLINE_LABEL_RE.split(line):
            item = _LIST_BULLET_RE.sub("", part).strip()
            if item:
                items.append(item)

    if not items and not inferences_raw:
        warnings.append("推断与补充非空要求未满足：模型没有返回该部分的任何内容。")

    return {
        "narrative": narrative,
        "inferences": items,
        "inferences_raw": inferences_raw,
        "warnings": warnings,
    }


@app.post(
    "/api/generate",
    tags=["generate"],
    summary="聚合 transcript 非空的碎片并调用大语言模型生成叙事（传 speaker 时按口述者聚合，供对比视角使用）",
)
def generate_narrative(payload: GeneratePayload) -> dict[str, Any]:
    """生成一段叙事，返回分开的「叙事正文」与「推断与补充」两块。

    - 第 6 轮口径（省略 speaker）：取 perspective 匹配且 transcript 非空的碎片。
    - 第 7 轮对比视角口径（提供 speaker）：取 speaker 匹配且 transcript 非空的同一组碎片，
      perspective 仅作为本次叙事的视角约束；两个不同 perspective 各自调用一次即可共享素材并置展示。
      subject_name 用于强调传主姓名（人物主体性）。
    """
    perspective = str(payload.perspective or "").strip()
    if not perspective:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="perspective 不能为空")
    if len(perspective) > MAX_LABEL_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"perspective 过长（最多 {MAX_LABEL_LENGTH} 个字符）",
        )

    # speaker 为 None 表示第 6 轮按 perspective 聚合；显式传空字符串视为参数错误
    speaker: str | None = None
    if payload.speaker is not None:
        speaker = str(payload.speaker).strip()
        if not speaker:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="speaker 不能为空字符串（对比视角模式请填写口述者；按 perspective 聚合请省略 speaker）",
            )
        if len(speaker) > MAX_SPEAKER_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"speaker 过长（最多 {MAX_SPEAKER_LENGTH} 个字符）",
            )

    subject_name: str | None = None
    if payload.subject_name is not None:
        subject_name = str(payload.subject_name).strip()
        if len(subject_name) > MAX_LABEL_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"subject_name 过长（最多 {MAX_LABEL_LENGTH} 个字符）",
            )
        if not subject_name:
            subject_name = None

    family_id = int(payload.family_id or DEFAULT_FAMILY_ID)
    _ensure_family(family_id)
    warmth = int(payload.warmth)
    warmth_info = _warmth_info(warmth)

    with get_connection(family_id) as connection:
        if speaker is not None:
            # 对比视角模式：同一组原始碎片 = 同一口述者名下全部 transcript 非空的碎片
            rows = connection.execute(
                f"""
                SELECT {FRAGMENT_COLUMNS}
                FROM fragments
                WHERE trim(speaker) = ? AND trim(transcript) != ''
                ORDER BY created_at ASC, id ASC
                """,
                (speaker,),
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT {FRAGMENT_COLUMNS}
                FROM fragments
                WHERE trim(perspective) = ? AND trim(transcript) != ''
                ORDER BY created_at ASC, id ASC
                """,
                (perspective,),
            ).fetchall()
    fragments = [dict(row) for row in rows]
    if not fragments:
        if speaker is not None:
            detail = (
                f"口述者「{speaker}」下没有可用的口述碎片："
                "需要存在 speaker 匹配且 transcript 非空的碎片（可先完成录音转写或在家属端修改口述者标签）"
            )
        else:
            detail = (
                f"视角「{perspective}」下没有可用的口述碎片："
                "需要存在 perspective 匹配且 transcript 非空的碎片（可先完成录音转写或在家属端修改视角标签）"
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)
    if LLM_MAX_FRAGMENTS > 0:
        fragments = fragments[:LLM_MAX_FRAGMENTS]

    config = app_settings.get_llm_config()
    if not config["configured"]:
        llm_logger.warning(
            "[AI叙事] 未配置大语言模型（base_url / model），跳过生成 perspective=%s", perspective
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "未配置大语言模型：请先在页面「配置 / 大语言模型」填写 base_url、api_key、model"
                "（或写入环境变量 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL）"
            ),
        )

    selection = "speaker" if speaker is not None else "perspective"
    fragment_ids = [int(fragment["id"]) for fragment in fragments]
    perspective_rule = _perspective_rule(perspective)
    messages = _build_generation_messages(
        perspective,
        fragments,
        speaker=speaker,
        subject_name=subject_name,
        perspective_rule=perspective_rule,
        warmth=warmth,
    )
    # 采样温度随文字温度微调：0.2（冷·克制）→ 0.65（热·舒展）
    sample_temperature = round(0.2 + (warmth / 100.0) * 0.45, 2)
    llm_logger.info(
        "[AI叙事] 开始生成 mode=%s family=%s perspective=%r speaker=%r subject=%r warmth=%s(%s) "
        "碎片=%s 模型=%s temperature=%s",
        selection,
        family_id,
        perspective,
        speaker or "-",
        subject_name or "-",
        warmth,
        warmth_info["label"],
        fragment_ids,
        config["model"],
        sample_temperature,
    )

    started = time.perf_counter()
    try:
        result = llm.chat_completion(
            config, messages, temperature=sample_temperature, timeout=LLM_TIMEOUT
        )
    except llm.LlmError as exc:
        llm_logger.error(
            "[AI叙事] 生成失败 mode=%s perspective=%r speaker=%r 碎片=%s code=%s message=%s",
            selection,
            perspective,
            speaker or "-",
            fragment_ids,
            exc.code,
            exc.message,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"大语言模型调用失败（{exc.code}）：{exc.message}",
        ) from None

    parsed = _parse_narrative_sections(result["content"])
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    llm_logger.info(
        "[AI叙事] 成功 mode=%s perspective=%r speaker=%r subject=%r 碎片=%s 模型=%s 耗时=%.2fs "
        "叙事字数=%d 推断条数=%d 警告=%s",
        selection,
        perspective,
        speaker or "-",
        subject_name or "-",
        fragment_ids,
        result["model"],
        elapsed_ms / 1000.0,
        len(parsed["narrative"]),
        len(parsed["inferences"]),
        parsed["warnings"] or "-",
    )

    return {
        "perspective": perspective,
        "selection": selection,
        "family_id": family_id,
        "speaker": speaker,
        "subject_name": subject_name,
        "perspective_rule": perspective_rule,
        "warmth": warmth,
        "warmth_label": warmth_info["label"],
        "warmth_description": warmth_info["description"],
        "sample_temperature": sample_temperature,
        "model": result["model"],
        "endpoint": result["endpoint"],
        "generated_at": generated_at,
        "elapsed_ms": elapsed_ms,
        "fragment_count": len(fragments),
        "fragment_ids": fragment_ids,
        "fragments": [
            {
                "id": int(fragment["id"]),
                "speaker": fragment["speaker"],
                "perspective": fragment["perspective"],
                "dialect": fragment["dialect"],
                "created_at": fragment["created_at"],
                "transcript": fragment["transcript"],
            }
            for fragment in fragments
        ],
        "narrative": parsed["narrative"],
        "inferences": parsed["inferences"],
        "inferences_raw": parsed["inferences_raw"],
        "warnings": parsed["warnings"],
        "usage": result.get("usage"),
    }


class IllustrationPayload(BaseModel):
    """POST /api/generate/illustration：根据叙事正文与文字温度生成本地 SVG 记忆画面。"""

    model_config = ConfigDict(extra="forbid")

    narrative: str = Field(..., description="叙事正文（用于提取取景母题与题句）")
    subject_name: str | None = Field(default=None, description="传主姓名，写在竖排题签上")
    warmth: int = Field(default=50, ge=0, le=100, description="文字温度 0—100，决定画面冷暖色调")
    family_id: int = Field(default=DEFAULT_FAMILY_ID, ge=1, description="家庭 id（仅用于日志与归属）")


@app.post("/api/generate/illustration", tags=["generate"], summary="生成叙事画面（水墨记忆画面 SVG）")
def generate_illustration(payload: IllustrationPayload) -> dict[str, Any]:
    narrative = str(payload.narrative or "").strip()
    if not narrative:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="narrative 不能为空：请先生成叙事正文")
    if len(narrative) > 4000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="narrative 过长（最多 4000 字）")
    family_id = int(payload.family_id or DEFAULT_FAMILY_ID)
    _ensure_family(family_id)
    subject_name = (payload.subject_name or "").strip()[:40]
    warmth = int(payload.warmth)

    built = illustration.build_illustration_svg(
        narrative=narrative,
        subject_name=subject_name,
        warmth=warmth,
        seed_text=f"{family_id}:{time.time_ns()}",
    )
    ILLUSTRATIONS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    filename = f"illustration_{stamp}_{secrets.token_hex(2)}.svg"
    (ILLUSTRATIONS_DIR / filename).write_text(built["svg"], encoding="utf-8")

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    url = f"/uploads/illustrations/{filename}"
    llm_logger.info(
        "[AI画面] 生成成功 family=%s subject=%r warmth=%s scene=%s motifs=%s 文件=%s",
        family_id, subject_name or "-", warmth, built["scene"], built["motifs"] or "-", filename,
    )
    return {
        "url": url,
        "filename": filename,
        "scene": built["scene"],
        "scene_label": built["scene_label"],
        "motifs": built["motifs"],
        "palette": built["palette"],
        "width": built["width"],
        "height": built["height"],
        "warmth": warmth,
        "warmth_label": _warmth_info(warmth)["label"],
        "subject_name": subject_name or None,
        "generated_at": generated_at,
        "family_id": family_id,
    }


# 保存到 uploads/audio/ 的录音通过 /uploads/audio/<文件名> 访问（碎片列表里的 <audio> 播放器即用此地址）。
# 生成的画面保存在 uploads/illustrations/，同样经 /uploads/illustrations/<文件名> 访问。
app.mount("/uploads", StaticFiles(directory=UPLOADS_DIR), name="uploads")

# 放在最后：根路径托管 frontend/，访问 / 时自动返回 index.html。
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


if __name__ == "__main__":
    # 启动方式：python -m backend.app [--port 8000] [--open]
    import argparse
    import os
    import socket
    import threading
    import webbrowser

    import uvicorn

    def port_in_use(host: str, port: int) -> bool:
        probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            return sock.connect_ex((probe_host, port)) == 0

    parser = argparse.ArgumentParser(description="启动 家声 · 家族口述史 MVP 本地服务")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = parser.parse_args()

    url = f"http://localhost:{args.port}"
    if port_in_use(args.host, args.port):
        print(f"端口 {args.port} 已被占用：服务可能已在运行，请直接访问 {url}")
        if args.open:
            webbrowser.open(url)
        raise SystemExit(0)

    if args.open:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    print()
    print("  家声 · 家族口述史 MVP 已启动")
    print(f"  页面地址: {url}")
    print(f"  接口地址: {url}/api/fragments")
    print("  按 Ctrl+C 停止服务")
    print()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
