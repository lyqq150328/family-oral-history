"""讯飞语音听写（流式版）WebAPI 客户端 —— 仅用标准库（socket + ssl + hmac）。

协议要点（https://www.xfyun.cn/doc/asr/voicedictation/API.html）：
  1. 鉴权：APIKey + APISecret 基于 HMAC-SHA256 生成 signature，再拼成 authorization，
     与 host、date（RFC1123 GMT）一起放进 WebSocket URL 的 query。
  2. 连接：wss://iat-api.xfyun.cn/v2/iat
  3. 数据：16kHz / 16bit / 单声道 PCM（WAV 去掉 44 字节头后的裸流），Base64 后放在
     data.audio；按 1280 字节（40ms）一帧切分：
       第一帧 data.status = 0（同时带 common 与 business）
       中间帧 data.status = 1
       最后一帧 data.status = 2
  4. 结果：逐帧读取 JSON，把 data.result.ws[].cw[].w 按顺序拼接；data.status == 2 结束。
     响应 code != 0 时抛出 XfyunIatError(code, message, sid)，由调用方打印到后端日志。

说明：MVP 阶段不做实时流式，WAV 落盘后把整段 PCM 分帧发送（帧间隔默认 40ms，可用
环境变量 XFYUN_IAT_INTERVAL 调整）。发送由独立线程按间隔推进，主线程同时读取响应：
服务端一旦返回业务错误帧或最终结果（status=2）就立即处理并关闭连接，避免继续盲发导致
连接被重置而丢失错误码原文。若线上分帧发送仍不稳定，可把帧间隔调大或改用更小的帧。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import select
import socket
import ssl
import struct
import threading
import time
import wave
from email.utils import formatdate
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

IAT_WS_URL = "wss://iat-api.xfyun.cn/v2/iat"
IAT_HOST = "iat-api.xfyun.cn"
IAT_PATH = "/v2/iat"

# 每帧 PCM 字节数：16kHz × 16bit × 单声道 = 32000 字节/秒 → 1280 字节 = 40ms
FRAME_BYTES = 1280
DEFAULT_FRAME_INTERVAL = 0.04  # 官方建议每 40ms 发送一帧（可用 XFYUN_IAT_INTERVAL 覆盖）

# 碎片 dialect → 讯飞 accent；历史值 sichuanese 也映射到 lmz（四川话）；未知值回退普通话
ACCENT_MAP = {
    "mandarin": "mandarin",
    "henanese": "henanese",
    "lmz": "lmz",
    "sichuanese": "lmz",
}
DEFAULT_ACCENT = "mandarin"


class XfyunIatError(Exception):
    """讯飞听写调用失败。code 为讯飞错误码（或本地错误标识），message 为原始描述。"""

    def __init__(self, code: str, message: str, sid: str | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = str(code)
        self.message = str(message)
        self.sid = sid


def accent_for_dialect(dialect: str | None) -> str:
    """按碎片记录的 dialect 取 accent：mandarin / henanese / lmz（四川话）。"""
    key = (dialect or "").strip().lower()
    return ACCENT_MAP.get(key, DEFAULT_ACCENT)


def build_auth_url(
    api_key: str,
    api_secret: str,
    *,
    url: str | None = None,
    method: str = "GET",
    now: float | None = None,
) -> str:
    """按讯飞签名规则生成带 authorization / date / host 的 WebSocket 地址。"""
    base_url = (url or os.environ.get("XFYUN_IAT_WS_URL") or IAT_WS_URL).strip() or IAT_WS_URL
    parsed = urlparse(base_url)
    host = parsed.netloc
    path = parsed.path or IAT_PATH
    date = formatdate(timeval=now, usegmt=True) if now is not None else formatdate(usegmt=True)

    # signature_origin: host: iat-api.xfyun.cn\ndate: {date}\nGET /v2/iat HTTP/1.1
    signature_origin = f"host: {host}\ndate: {date}\n{method} {path} HTTP/1.1"
    signature_sha = base64.b64encode(
        hmac.new(
            api_secret.encode("utf-8"), signature_origin.encode("utf-8"), hashlib.sha256
        ).digest()
    ).decode("ascii")

    authorization_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature_sha}"'
    )
    authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("ascii")

    query = urlencode({"authorization": authorization, "date": date, "host": host})
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{query}"


def read_wav_pcm(path: Path) -> bytes:
    """读取 WAV，校验 16kHz / 16bit / 单声道，返回裸 PCM 字节。"""
    try:
        with wave.open(str(path), "rb") as reader:
            channels = reader.getnchannels()
            sample_width = reader.getsampwidth()
            frame_rate = reader.getframerate()
            frames = reader.getnframes()
            pcm = reader.readframes(frames)
    except (wave.Error, EOFError, OSError) as exc:
        raise XfyunIatError("WAV_INVALID", f"无法解析 WAV 文件：{exc}") from exc

    if sample_width != 2:
        raise XfyunIatError("WAV_FORMAT", f"仅支持 16bit PCM，当前为 {sample_width * 8}bit")
    if channels != 1:
        raise XfyunIatError("WAV_FORMAT", f"仅支持单声道，当前为 {channels} 声道")
    if frame_rate != 16000:
        raise XfyunIatError("WAV_FORMAT", f"仅支持 16000Hz 采样率，当前为 {frame_rate}Hz")
    if not pcm:
        raise XfyunIatError("AUDIO_EMPTY", "WAV 里没有音频数据")
    return pcm


def build_frame_payloads(pcm: bytes, *, app_id: str, accent: str = DEFAULT_ACCENT) -> list[str]:
    """把完整 PCM 切成 1280 字节/帧，生成第一帧(status=0)、中间帧(1)、最后一帧(2)的 JSON。"""
    chunks = [pcm[i : i + FRAME_BYTES] for i in range(0, len(pcm), FRAME_BYTES)]
    if not chunks:
        raise XfyunIatError("AUDIO_EMPTY", "没有可发送的 PCM 数据")

    last_index = len(chunks) - 1
    payloads: list[str] = []
    for index, chunk in enumerate(chunks):
        if len(chunks) == 1:
            status = 2  # 只有一帧：直接作为最后一帧，同时携带 common / business
        elif index == 0:
            status = 0
        elif index == last_index:
            status = 2
        else:
            status = 1

        data = {
            "status": status,
            "format": "audio/L16;rate=16000",
            "encoding": "raw",
            "audio": base64.b64encode(chunk).decode("ascii"),
        }
        if index == 0:
            payload: dict[str, Any] = {
                "common": {"app_id": app_id},
                "business": {
                    "language": "zh_cn",
                    "domain": "iat",
                    "accent": accent,
                },
                "data": data,
            }
        else:
            payload = {"data": data}
        payloads.append(json.dumps(payload, ensure_ascii=False))
    return payloads


def extract_text(result: dict[str, Any] | None) -> str:
    """把 result.ws[].cw[].w 按顺序拼接成文本。"""
    if not isinstance(result, dict):
        return ""
    parts: list[str] = []
    for ws_item in result.get("ws") or []:
        if not isinstance(ws_item, dict):
            continue
        for cw_item in ws_item.get("cw") or []:
            if isinstance(cw_item, dict):
                word = cw_item.get("w")
                if isinstance(word, str) and word:
                    parts.append(word)
    return "".join(parts)


class _WebSocketClient:
    """极简 WebSocket 客户端（仅文本帧，支持 ws:// 与 wss://，够用即可）。"""

    def __init__(self, url: str, timeout: float = 30.0) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in ("ws", "wss"):
            raise XfyunIatError("WS_URL", f"不支持的 WebSocket 地址：{url}")
        self.url = url
        self.secure = parsed.scheme == "wss"
        self.host = parsed.hostname or ""
        self.port = parsed.port or (443 if self.secure else 80)
        self.host_header = parsed.netloc
        self.path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
        self.timeout = timeout
        self.sock: ssl.SSLSocket | socket.socket | None = None
        self.buf = b""
        # 发送线程与主线程共用同一 socket：写操作加锁，避免帧字节交错
        self._send_lock = threading.Lock()

    # ---- 连接与握手 ----
    def connect(self) -> "_WebSocketClient":
        try:
            raw = socket.create_connection((self.host, self.port), timeout=min(self.timeout, 15.0))
            if self.secure:
                context = ssl.create_default_context()
                self.sock = context.wrap_socket(raw, server_hostname=self.host)
            else:
                self.sock = raw
            self.sock.settimeout(self.timeout)

            key = base64.b64encode(os.urandom(16)).decode("ascii")
            request = (
                f"GET {self.path} HTTP/1.1\r\n"
                f"Host: {self.host_header}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "\r\n"
            )
            self.sock.sendall(request.encode("ascii"))

            head = b""
            while b"\r\n\r\n" not in head:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise XfyunIatError("HANDSHAKE_CLOSED", "WebSocket 握手时连接被服务端关闭")
                head += chunk
                if len(head) > 65536:
                    raise XfyunIatError("HANDSHAKE_INVALID", "WebSocket 握手响应过大")
        except XfyunIatError:
            self.close()
            raise
        except (OSError, ssl.SSLError) as exc:
            self.close()
            raise XfyunIatError(type(exc).__name__, f"连接 {self.host}:{self.port} 失败：{exc}") from exc

        header_part, _, rest = head.partition(b"\r\n\r\n")
        self.buf = rest
        status_line = header_part.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        parts = status_line.split(" ")
        if len(parts) < 2 or parts[1] != "101":
            body = self._drain_error_body()
            detail = body.decode("utf-8", "replace").strip() or header_part.decode("utf-8", "replace")
            self.close()
            code = parts[1] if len(parts) > 1 else "ERROR"
            raise XfyunIatError(f"HTTP_{code}", f"WebSocket 握手失败（{status_line}）：{detail[:400]}")

        # 握手完成后切回真正阻塞模式：Windows 下带超时的 socket 内部会切换成非阻塞，
        # 发送线程与接收线程并发操作时会偶发 WSAEWOULDBLOCK(10035)；超时改由 select 控制。
        self.sock.settimeout(None)
        return self

    def _drain_error_body(self, limit: int = 1200) -> bytes:
        data = self.buf
        try:
            if self.sock:
                self.sock.settimeout(0.5)
                while len(data) < limit:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        break
                    data += chunk
        except Exception:
            pass
        return data[:limit]

    # ---- 收发帧 ----
    def _recv_chunk(self, deadline: float | None) -> bytes:
        sock = self.sock
        if sock is None:
            raise XfyunIatError("WS_CLOSED", "WebSocket 连接已关闭")
        if deadline is not None:
            # TLS 层可能已缓存解密后的数据，select 之前先消费掉
            if self.secure:
                try:
                    if sock.pending() > 0:
                        return sock.recv(65536)
                except OSError as exc:
                    raise XfyunIatError("WS_ERROR", f"读取讯飞响应失败：{exc}") from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise XfyunIatError("TIMEOUT", f"等待讯飞响应超时（{self.timeout:.0f}s）")
            try:
                readable, _, _ = select.select([sock], [], [], remaining)
            except (OSError, ValueError) as exc:
                raise XfyunIatError("WS_ERROR", f"等待讯飞响应失败：{exc}") from exc
            if not readable:
                raise XfyunIatError("TIMEOUT", f"等待讯飞响应超时（{self.timeout:.0f}s）")
        try:
            chunk = sock.recv(65536)
        except (socket.timeout, TimeoutError) as exc:
            raise XfyunIatError("TIMEOUT", f"等待讯飞响应超时（{self.timeout:.0f}s）") from exc
        except OSError as exc:
            raise XfyunIatError("WS_ERROR", f"读取讯飞响应失败：{exc}") from exc
        if not chunk:
            raise XfyunIatError("WS_CLOSED", "讯飞服务端关闭了 WebSocket 连接")
        return chunk

    def _read_exact(self, size: int, deadline: float | None = None) -> bytes:
        while len(self.buf) < size:
            self.buf += self._recv_chunk(deadline)
        out, self.buf = self.buf[:size], self.buf[size:]
        return out

    def _frame_bytes(self, opcode: int, payload: bytes) -> bytes:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return bytes(header) + masked

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        data = self._frame_bytes(opcode, payload)
        with self._send_lock:
            if self.sock is None:
                raise XfyunIatError("WS_CLOSED", "WebSocket 连接已关闭")
            self.sock.sendall(data)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self, deadline: float | None = None) -> str | None:
        """读取一条完整消息（自动合并分片、应答 ping、解析 close）。"""
        parts: list[bytes] = []
        while True:
            first, second = self._read_exact(2, deadline)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2, deadline))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8, deadline))[0]
            mask = self._read_exact(4, deadline) if masked else None
            data = self._read_exact(length, deadline) if length else b""
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))

            if opcode == 0x9:  # ping → 原样回 pong
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 0
                reason = data[2:].decode("utf-8", "replace") if len(data) > 2 else ""
                raise XfyunIatError("WS_CLOSED", f"讯飞服务端关闭连接（close code={code} {reason}）".strip())
            if opcode in (0x1, 0x2, 0x0):
                parts.append(data)
                if fin:
                    return b"".join(parts).decode("utf-8", "replace")

    def close(self) -> None:
        sock = self.sock
        if sock is None:
            return
        self.sock = None
        locked = False
        try:
            # 只在能快速拿到写锁时补发 close 帧（1000），不阻塞关闭流程
            locked = self._send_lock.acquire(timeout=0.2)
            if locked:
                try:
                    sock.sendall(self._frame_bytes(0x8, b"\x03\xe8"))
                except Exception:
                    pass
        finally:
            if locked:
                self._send_lock.release()
        try:
            sock.close()
        except Exception:
            pass


def transcribe_pcm(
    pcm: bytes,
    *,
    app_id: str,
    api_key: str,
    api_secret: str,
    accent: str = DEFAULT_ACCENT,
) -> dict[str, Any]:
    """把整段 16k/16bit/单声道 PCM 通过讯飞听写流式接口转成文本。

    返回 {"text", "sid", "frames"}；失败抛 XfyunIatError（含 code / message / sid）。
    """
    messages = build_frame_payloads(pcm, app_id=app_id, accent=accent)
    audio_seconds = len(pcm) / 32000.0
    try:
        interval = float(os.environ.get("XFYUN_IAT_INTERVAL", DEFAULT_FRAME_INTERVAL))
    except ValueError:
        interval = DEFAULT_FRAME_INTERVAL
    interval = max(0.0, min(interval, 1.0))

    # 总超时：音频时长 + 余量（至少 20 秒；长音频按 2 倍时长兜底）
    timeout = max(20.0, audio_seconds * 2 + 15.0)
    auth_url = build_auth_url(api_key, api_secret)

    client = _WebSocketClient(auth_url, timeout=timeout)
    sid: str | None = None
    text_parts: list[str] = []
    finished = False
    send_failed: list[BaseException] = []
    stop_sending = threading.Event()

    def _send_all_frames() -> None:
        """发送线程：按帧间隔把 status 0 → 1… → 2 依次发完；主线程同时读取响应。"""
        try:
            for index, message in enumerate(messages):
                if stop_sending.is_set():
                    return
                client.send_text(message)
                if index < len(messages) - 1 and interval > 0:
                    stop_sending.wait(interval)
        except BaseException as exc:  # noqa: BLE001 - 交给主线程判断并记录
            send_failed.append(exc)

    try:
        client.connect()

        # 发送与接收并行：服务端一旦返回业务错误帧（如 code=11200）或最终结果，
        # 主线程立即处理并关闭连接，不会因继续盲发后续帧而被 RST 冲掉错误原文。
        sender = threading.Thread(target=_send_all_frames, name="xfyun-iat-sender", daemon=True)
        sender.start()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                raw = client.recv_text(deadline)
            except XfyunIatError as exc:
                if send_failed and exc.code in ("WS_CLOSED", "WS_ERROR", "TIMEOUT"):
                    raise XfyunIatError(
                        "SEND_FAILED", f"音频发送中断：{send_failed[0]}"
                    ) from send_failed[0]
                raise
            if raw is None:
                continue
            try:
                response = json.loads(raw)
            except json.JSONDecodeError:
                continue

            code = response.get("code")
            if code not in (0, "0", None):
                raise XfyunIatError(
                    str(code),
                    str(response.get("message") or ""),
                    response.get("sid"),
                )
            sid = sid or response.get("sid")
            data = response.get("data") or {}
            chunk_text = extract_text(data.get("result"))
            if chunk_text:
                text_parts.append(chunk_text)
            if data.get("status") == 2:
                finished = True
                break

        if not finished:
            detail = f"音频发送中断：{send_failed[0]}" if send_failed else f"共发送 {len(messages)} 帧"
            raise XfyunIatError("TIMEOUT", f"等待讯飞听写最终结果超时（{detail}）")

        return {"text": "".join(text_parts), "sid": sid, "frames": len(messages)}
    finally:
        stop_sending.set()
        client.close()
