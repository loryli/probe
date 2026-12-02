"""Qwen 实时识别协议；音频及供应商异常正文不进入日志。"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from interview_assistant.config import Settings


class VoiceFailure(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message


class RealtimeASR:
    def __init__(self, connection: Any) -> None:
        self.connection = connection

    async def send(self, kind: str, **fields: object) -> None:
        message = {"event_id": str(uuid4()), "type": kind, **fields}
        await asyncio.wait_for(self.connection.send(json.dumps(message)), timeout=3)

    async def receive(self) -> dict[str, Any]:
        raw = await self.connection.recv()
        if not isinstance(raw, str):
            raise VoiceFailure("voice_provider_protocol", "语音服务返回了无法读取的事件。")
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise VoiceFailure("voice_provider_protocol", "语音服务返回了无法读取的事件。")
        kind = event.get("type")
        if not isinstance(kind, str):
            raise VoiceFailure("voice_provider_protocol", "语音服务事件类型无效。")
        if kind == "error" or kind.endswith(".failed"):
            raise VoiceFailure(
                "voice_provider_rejected", "语音识别未完成，请检查服务权限或改用文字。",
            )
        return event


@asynccontextmanager
async def connect_asr(settings: Settings) -> AsyncIterator[RealtimeASR]:
    # 关闭新入口时，缺少新增依赖也不阻止旧文字 / 分段服务启动。
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        raise VoiceFailure("voice_dependency_missing", "实时语音依赖未安装，请更新项目依赖。") from None

    assert settings.qwen_api_key is not None and settings.voice_asr_ws_url is not None
    # websockets DEBUG 包含帧正文；即便应用开启 DEBUG，也不允许记录录音和密钥。
    transport_log = logging.getLogger("interview_assistant.voice.transport")
    transport_log.disabled = True
    connection = None
    try:
        url = f"{settings.voice_asr_ws_url}?{urlencode({'model': settings.voice_asr_model})}"
        async with asyncio.timeout(10):
            connection = await connect(
                url,
                additional_headers={
                    "Authorization": f"Bearer {settings.qwen_api_key.get_secret_value()}",
                },
                proxy=True if settings.qwen_trust_env else None,
                compression=None,
                open_timeout=10,
                close_timeout=2,
                ping_interval=15,
                ping_timeout=20,
                max_size=65_536,
                max_queue=8,
                write_limit=32_768,
                logger=transport_log,
            )
            provider = RealtimeASR(connection)
            await provider.send("session.update", session={
                "input_audio_format": "pcm",
                "sample_rate": 16_000,
                "input_audio_transcription": {"language": "zh"},
                "turn_detection": {
                    "type": "server_vad", "threshold": 0.2, "silence_duration_ms": 800,
                },
            })
            while True:
                event = await provider.receive()
                if event.get("type") == "session.updated":
                    break
        yield provider
    except VoiceFailure:
        raise
    except Exception as error:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        if status in {401, 403}:
            raise VoiceFailure(
                "voice_provider_auth", "百炼语音鉴权失败，请核对密钥地域、业务空间和模型权限。",
            ) from None
        if status == 429:
            raise VoiceFailure(
                "voice_provider_rate_limit", "百炼语音请求受限，本次不会自动重试。",
            ) from None
        raise
    finally:
        if connection is not None:
            await connection.close()
