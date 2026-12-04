"""单 worker、当前题范围内的实时字幕；不创建或提交面试回答。"""

import asyncio
import base64
import binascii
import logging
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from interview_assistant.api.dependencies import DatabaseDependency, SettingsDependency
from interview_assistant.config import Settings
from interview_assistant.database import Database
from interview_assistant.interview.errors import InterviewError
from interview_assistant.interview.models import InterviewSession
from interview_assistant.interview.voice_drafts import VoiceDraftList, VoiceDraftRead, VoiceDraftStore
from interview_assistant.interview.voice_playback import PlaybackCache, PlaybackInfo, QuestionPlayback, current_speech
from interview_assistant.interview.voice_providers import RealtimeASR, VoiceFailure, connect_asr

router = APIRouter(prefix="/interviews", tags=["interview-voice"])
logger = logging.getLogger(__name__)
MAX_CHARS = 8_000
MAX_PCM = 180 * 16_000 * 2


class VoiceCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    v: Literal[1]
    type: Literal[
        "input.start", "input.audio", "input.finish", "input.cancel", "ping", "pong",
        "playback.start", "playback.stop", "playback.ack", "playback.drained",
    ]
    event_id: UUID
    turn_id: UUID
    attempt_id: UUID | None = None
    playback_id: UUID | None = None
    signature: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    allow_synthesis: bool = False
    seq: int | None = Field(default=None, ge=1)
    audio: str | None = Field(default=None, max_length=21_848)
    last_seq: int | None = Field(default=None, ge=0)
    reason: Literal["user", "limit", "pause", "hidden"] | None = None

    @model_validator(mode="after")
    def command_fields(self) -> "VoiceCommand":
        extra = self.model_fields_set - {"v", "type", "event_id", "turn_id", "attempt_id", "playback_id"}
        allowed = {
            "input.audio": {"seq", "audio"}, "input.finish": {"last_seq", "reason"},
            "playback.start": {"signature", "allow_synthesis"}, "playback.ack": {"seq"},
            "playback.drained": {"last_seq"},
        }.get(self.type, set())
        if extra - allowed or (self.type.startswith("input.") and self.attempt_id is None):
            raise ValueError("invalid voice command")
        if self.type.startswith("playback.") and (self.playback_id is None or self.attempt_id is not None):
            raise ValueError("playback_id is required")
        if self.type.startswith("input.") and self.playback_id is not None:
            raise ValueError("unexpected playback_id")
        if self.type == "playback.start" and self.signature is None:
            raise ValueError("signature is required")
        if self.type == "playback.ack" and self.seq is None:
            raise ValueError("seq is required")
        if self.type == "playback.drained" and self.last_seq is None:
            raise ValueError("last_seq is required")
        if self.type == "input.audio" and (self.seq is None or not self.audio):
            raise ValueError("audio and seq are required")
        if self.type == "input.finish" and self.last_seq is None:
            raise ValueError("last_seq is required")
        return self


class VoiceRuntime:
    """单 worker 占用与存活 owner；持久化唯一键另外防止收费重放。"""

    def __init__(self) -> None:
        self.active: set[asyncio.Task[Any]] = set()
        self.channels: dict[asyncio.Task[Any], tuple[str, str, str]] = {}
        self.owners: set[str] = set()
        self.maintenance_task: asyncio.Task[None] | None = None
        self.stopping = False
        self.playback_cache = PlaybackCache()

    def claim(self, session_id: str, peer_id: str, channel: str) -> bool:
        task = asyncio.current_task()
        if task is None or self.stopping or len(self.active) >= 8:
            return False
        # 一页可同时识别和播报；其他页面及同类重复连接仍拒绝。
        if any((scene, peer) != (session_id, peer_id) or kind == channel
               or kind == "single" or channel == "single"
               for scene, peer, kind in self.channels.values()):
            return False
        self.active.add(task)
        self.channels[task] = (session_id, peer_id, channel)
        return True

    async def start(self, database: Database) -> None:
        self.stopping = False
        store = VoiceDraftStore(database, self.owners)
        # 新表尚未迁移时不阻断原文字服务，不主动执行非 local 迁移。
        try:
            await store.maintain(recover_orphans=True)
        except (SQLAlchemyError, TimeoutError):
            logger.warning("Voice draft startup maintenance unavailable; check database migrations")
        self.maintenance_task = asyncio.create_task(self.maintain_loop(store))

    async def maintain_loop(self, store: VoiceDraftStore) -> None:
        failed = False
        while True:
            await asyncio.sleep(60)
            self.playback_cache.expire()
            try:
                await store.maintain()
                failed = False
            except (SQLAlchemyError, TimeoutError):
                if not failed:
                    logger.warning("Voice draft cleanup unavailable; expired drafts remain unreadable")
                failed = True

    async def close(self) -> None:
        self.stopping = True
        if self.maintenance_task is not None:
            self.maintenance_task.cancel()
            await asyncio.gather(self.maintenance_task, return_exceptions=True)
            self.maintenance_task = None
        tasks = tuple(self.active)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.playback_cache.clear()


class VoiceConnection:
    def __init__(
        self, ws: WebSocket, database: Database, settings: Settings,
        session_id: str, turn_id: str, connection_id: str, runtime: VoiceRuntime,
        channel: str | None = None,
    ) -> None:
        self.ws, self.database, self.settings = ws, database, settings
        self.session_id, self.turn_id, self.connection_id = session_id, turn_id, connection_id
        self.runtime = runtime
        self.channel = channel
        self.request_task = asyncio.current_task()
        self.outgoing: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=32)
        self.attempt_id = ""
        self.owner_token = str(uuid4())
        self.owns_attempt = False
        self.close_code = "voice_interrupted"
        self.drafts = VoiceDraftStore(database, runtime.owners)
        self.provider: RealtimeASR | None = None
        self.started = 0.0
        self.finishing = 0.0
        self.last_client = time.monotonic()
        self.last_seq = 0
        self.total_bytes = 0
        self.order: list[str] = []
        self.segments: dict[str, str | None] = {}
        self.reason = "user"
        self.frames_at = time.monotonic()
        self.frame_count = 0
        self.first_audio_at = 0.0
        self.first_text_ms: int | None = None
        self.input_lock = asyncio.Lock()
        self.draft_lock = asyncio.Lock()

    def event(self, kind: str, **fields: object) -> dict[str, object]:
        return {
            "v": 1, "type": kind, "event_id": str(uuid4()), "turn_id": self.turn_id,
            "connection_id": self.connection_id, "attempt_id": self.attempt_id, **fields,
        }

    async def emit(self, kind: str, **fields: object) -> None:
        await asyncio.wait_for(self.outgoing.put(self.event(kind, **fields)), timeout=1)

    def release_channel(self) -> None:
        if self.request_task is not None:
            self.runtime.channels.pop(self.request_task, None)

    async def require_turn(self) -> None:
        async with asyncio.timeout(3), self.database.sessions() as db:
            row = (await db.execute(select(
                InterviewSession.status, InterviewSession.current_turn_id,
            ).where(InterviewSession.id == self.session_id))).first()
        if row is None or row.status != "active" or row.current_turn_id != self.turn_id:
            raise VoiceFailure("voice_turn_changed", "场次已暂停、结束或当前题变化，请核对保留的字幕。")

    async def receive(self) -> VoiceCommand:
        message = await asyncio.wait_for(self.ws.receive(), timeout=45)
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        raw = message.get("text")
        if not isinstance(raw, str) or len(raw) > 24_000:
            raise VoiceFailure("voice_invalid_frame", "语音消息格式或大小不符合要求。")
        now = time.monotonic()
        if now - self.frames_at >= 1:
            self.frames_at, self.frame_count = now, 0
        self.frame_count += 1
        if self.frame_count > 35:
            raise VoiceFailure("voice_rate_limited", "语音发送过快，录音已停止，请核对字幕。")
        try:
            command = VoiceCommand.model_validate_json(raw)
        except ValidationError:
            raise VoiceFailure("voice_invalid_frame", "语音消息不符合当前协议。") from None
        if str(command.turn_id) != self.turn_id:
            raise VoiceFailure("voice_turn_changed", "录音不属于当前题。")
        self.last_client = now
        return command

    async def send_loop(self) -> None:
        while True:
            message = await self.outgoing.get()
            try:
                await asyncio.wait_for(self.ws.send_json(message), timeout=3)
            finally:
                self.outgoing.task_done()

    async def finish(self, reason: str) -> None:
        async with self.input_lock:
            if not self.finishing:
                self.reason = reason
                self.finishing = time.monotonic()
                assert self.provider is not None
                await self.require_turn()
                await self.save_draft("finalizing")
                await self.provider.send("session.finish")

    async def client_loop(self) -> None:
        while True:
            command = await self.receive()
            if command.type in {"ping", "pong"}:
                if command.type == "ping":
                    await self.emit("pong")
                continue
            if str(command.attempt_id) != self.attempt_id:
                raise VoiceFailure("voice_attempt_conflict", "录音标识与当前连接不一致。")
            if command.type == "input.start":
                status = "finalizing" if self.finishing else "capturing" if self.provider else "connecting"
                await self.emit("input.status", status=status)
            elif command.type == "input.cancel":
                await self.drafts.discard(self.session_id, self.attempt_id)
                await self.emit("voice.closed", reason="cancelled")
                return
            elif command.type == "input.finish":
                if self.provider is None:
                    raise VoiceFailure("voice_not_ready", "识别尚未就绪，没有接收音频。")
                if command.last_seq != self.last_seq:
                    raise VoiceFailure("voice_audio_gap", "录音片段未收齐，请核对已定稿字幕。")
                await self.finish(command.reason or "user")
            elif command.type == "input.audio":
                if self.provider is None:
                    raise VoiceFailure("voice_not_ready", "识别尚未就绪，没有接收音频。")
                if self.finishing:
                    raise VoiceFailure("voice_audio_closed", "录音已停止，未接收之后的音频。")
                assert command.seq is not None and command.audio is not None
                try:
                    pcm = base64.b64decode(command.audio, validate=True)
                except (ValueError, binascii.Error):
                    raise VoiceFailure("voice_invalid_audio", "音频编码无效。") from None
                if not pcm or len(pcm) % 2 or len(pcm) > 16_384:
                    raise VoiceFailure("voice_invalid_audio", "音频片段格式或大小不符合要求。")
                # 当前 WS 不重发音频；连续序号足以检测重复、缺失和乱序。
                if command.seq != self.last_seq + 1:
                    raise VoiceFailure("voice_audio_gap", "录音片段冲突或缺失，请核对字幕。")
                self.total_bytes += len(pcm)
                allowed_bytes = (time.monotonic() - self.started + 3) * 32_000
                if self.total_bytes > min(MAX_PCM, allowed_bytes):
                    raise VoiceFailure("voice_audio_limit", "录音超出时长或发送缓冲限制，请核对字幕。")
                async with self.input_lock:
                    if self.finishing:
                        raise VoiceFailure("voice_audio_closed", "录音已停止。")
                    if not self.first_audio_at:
                        self.first_audio_at = time.monotonic()
                    await self.provider.send("input_audio_buffer.append", audio=command.audio)
                self.last_seq = command.seq

    def add_segment(self, item_id: object, previous: object = None) -> str:
        if not isinstance(item_id, str) or not item_id or len(item_id) > 150:
            raise VoiceFailure("voice_provider_protocol", "语音段标识无效。")
        if item_id not in self.segments:
            if len(self.order) >= 128:
                raise VoiceFailure("voice_text_limit", "本次录音段落过多，请先核对文字。")
            self.segments[item_id] = None
            self.order.append(item_id)
        if isinstance(previous, str) and previous != item_id and previous in self.order:
            self.order.remove(item_id)
            self.order.insert(self.order.index(previous) + 1, item_id)
        return item_id

    async def save_draft(self, status: str | None = None) -> None:
        # finish 与段定稿可并行；串行取快照并写入，避免旧快照覆写已确认的新段。
        async with self.draft_lock:
            segments: list[dict[str, JsonValue]] = [
                {"segment_id": item, "text": self.segments[item]}
                for item in self.order if self.segments[item] is not None
            ]
            await self.drafts.save(
                self.attempt_id, self.owner_token, segments,
                status=status or ("finalizing" if self.finishing else "capturing"),
            )

    async def provider_loop(self) -> None:
        assert self.provider is not None
        while True:
            event = await self.provider.receive()
            kind = event.get("type")
            if kind in {"conversation.item.created", "input_audio_buffer.committed"}:
                item = event.get("item") or {}
                self.add_segment(event.get("item_id") or item.get("id"), event.get("previous_item_id"))
            elif kind in {"input_audio_buffer.speech_started", "input_audio_buffer.speech_stopped"}:
                await self.emit("input.speech_started" if kind.endswith("started") else "input.speech_stopped")
            elif kind in {
                "conversation.item.input_audio_transcription.text",
                "conversation.item.input_audio_transcription.completed",
            }:
                item_id = self.add_segment(event.get("item_id"))
                final = kind.endswith(".completed")
                if final:
                    text = event.get("transcript")
                else:
                    prefix, suffix = event.get("text", ""), event.get("stash", "")
                    if not isinstance(prefix, str) or not isinstance(suffix, str):
                        raise VoiceFailure("voice_provider_protocol", "语音预览文本格式无效。")
                    text = prefix + suffix
                if not isinstance(text, str) or len(text) > MAX_CHARS:
                    raise VoiceFailure("voice_text_limit", "识别文字超出上限，请核对后使用。")
                if text and self.first_text_ms is None and self.first_audio_at:
                    self.first_text_ms = int((time.monotonic() - self.first_audio_at) * 1000)
                if final:
                    if self.segments[item_id] is not None:
                        if self.segments[item_id] != text:
                            raise VoiceFailure("voice_segment_conflict", "同一语音段的定稿发生冲突，请核对已有文字。")
                        continue
                    self.segments[item_id] = text
                    if len("\n".join(value or "" for value in self.segments.values())) > MAX_CHARS:
                        raise VoiceFailure("voice_text_limit", "识别文字超出回答上限。")
                    # 只有数据库成功保存的定稿才向页面确认。
                    await self.save_draft()
                elif self.segments[item_id] is not None:
                    continue
                await self.emit(
                    "segment.final" if final else "transcript.preview",
                    segment_id=item_id, segment_order=list(self.order), text=text,
                )
            elif kind == "session.finished":
                if not self.finishing or any(value is None for value in self.segments.values()):
                    raise VoiceFailure("voice_incomplete", "识别未完整结束，请核对已定稿文字。")
                text = "\n".join(self.segments[item] or "" for item in self.order).strip()
                if not text:
                    raise VoiceFailure("voice_empty", "没有识别到可用文字，可以重录或继续打字。")
                await self.save_draft("ready")
                self.release_channel()
                await self.emit("input.finalized", text=text, reason=self.reason)
                logger.info(
                    "Voice completed; attempt_id=%s audio_bytes=%d elapsed_ms=%d first_text_ms=%s",
                    self.attempt_id, self.total_bytes, int((time.monotonic() - self.started) * 1000),
                    self.first_text_ms,
                )
                return

    async def guard_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            await self.require_turn()
            await self.drafts.require_open(self.attempt_id, self.owner_token, allow_ready=bool(self.finishing))
            now = time.monotonic()
            if now - self.last_client > 45:
                raise VoiceFailure("voice_connection_timeout", "语音连接已中断，请核对本页字幕。")
            if self.finishing and now - self.finishing > 5:
                raise VoiceFailure("voice_finalize_timeout", "尾句识别超时，可读取已保存的定稿后核对或补录。")
            if self.started and not self.finishing and now - self.started > 183:
                await self.finish("limit")

    async def provider_session(self) -> None:
        await self.require_turn()
        await self.drafts.require_open(self.attempt_id, self.owner_token)
        logger.info("Voice provider starting; attempt_id=%s", self.attempt_id)
        async with connect_asr(self.settings) as provider:
            await self.require_turn()
            await self.drafts.require_open(self.attempt_id, self.owner_token)
            self.provider = provider
            self.started = time.monotonic()
            await self.emit("input.ready")
            await self.provider_loop()

    async def relay(self) -> None:
        tasks = [asyncio.create_task(method()) for method in (
            self.send_loop, self.client_loop, self.provider_session, self.guard_loop,
        )]
        try:
            async with asyncio.timeout(210):
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                await asyncio.wait_for(self.outgoing.join(), timeout=3)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self) -> None:
        await self.ws.accept()
        try:
            command = await asyncio.wait_for(self.receive(), timeout=10)
            if self.channel is not None and command.type != f"{self.channel}.start":
                raise VoiceFailure("voice_channel_conflict", "语音连接类型与启动命令不一致。")
            if command.type == "playback.start":
                if not self.settings.voice_tts_configured:
                    raise VoiceFailure("tts_disabled", "云端读题未启用，可使用设备朗读或文字。")
                await QuestionPlayback(self, self.runtime.playback_cache).run(command)
                return
            if command.type != "input.start" or command.attempt_id is None:
                raise VoiceFailure("voice_start_required", "请先明确开始录音。")
            if not self.settings.voice_realtime_configured:
                raise VoiceFailure("voice_disabled", "实时识别未启用，可使用分段录音或文字。")
            self.attempt_id = str(command.attempt_id)
            await self.require_turn()
            self.runtime.owners.add(self.owner_token)
            existing = await self.drafts.create(
                self.attempt_id, self.session_id, self.turn_id, self.owner_token,
            )
            if existing is not None:
                await self.ws.send_json(self.event(
                    "input.restored", draft=existing.model_dump(mode="json"),
                ))
                return
            self.owns_attempt = True
            await self.relay()
        except WebSocketDisconnect:
            pass
        except Exception as error:
            if isinstance(error, VoiceFailure):
                failure = error
            elif isinstance(error, TimeoutError):
                failure = VoiceFailure("voice_timeout", "语音连接或收尾超时，请核对字幕后继续。")
            elif isinstance(error, SQLAlchemyError):
                failure = VoiceFailure("voice_draft_unavailable", "语音定稿保存失败，请检查数据库及迁移状态；已有定稿可稍后读取。")
            else:
                failure = VoiceFailure("voice_unavailable", "实时识别中断，可核对字幕或使用分段转写。")
            logger.warning("Voice stopped; attempt_id=%s code=%s", self.attempt_id, failure.code)
            self.close_code = failure.code
            try:
                await asyncio.wait_for(self.ws.send_json(self.event(
                    "voice.error", code=failure.code, message=failure.message,
                )), timeout=2)
            except (RuntimeError, WebSocketDisconnect, OSError, TimeoutError):
                pass
        finally:
            if self.owns_attempt:
                try:
                    await self.drafts.interrupt(self.attempt_id, self.owner_token, self.close_code)
                except (SQLAlchemyError, TimeoutError):
                    logger.warning("Voice draft close failed; attempt_id=%s", self.attempt_id)
            self.runtime.owners.discard(self.owner_token)
            try:
                await self.ws.close()
            except (RuntimeError, WebSocketDisconnect, OSError):
                pass


async def get_voice_drafts(request: Request, database: DatabaseDependency) -> AsyncIterator[VoiceDraftStore]:
    if database is None:
        raise InterviewError("database_not_configured", "数据库尚未配置。", 503)
    runtime = cast(VoiceRuntime, request.app.state.voice_runtime)
    try:
        yield VoiceDraftStore(database, runtime.owners)
    except (SQLAlchemyError, TimeoutError):
        raise InterviewError("voice_draft_unavailable", "语音草稿暂不可用，请检查数据库及迁移状态。", 503) from None


DraftDependency = Annotated[VoiceDraftStore, Depends(get_voice_drafts)]


@router.get("/{session_id}/voice-drafts", response_model=VoiceDraftList,
            summary="只读当前题的有效实时语音定稿，不开麦、不调用模型")
async def list_voice_drafts(
    session_id: UUID, turn_id: UUID, response: Response, drafts: DraftDependency,
) -> VoiceDraftList:
    response.headers["Cache-Control"] = "no-store"
    return await drafts.list(str(session_id), str(turn_id))


@router.get("/{session_id}/voice-drafts/{attempt_id}", response_model=VoiceDraftRead,
            summary="只读实时语音尝试；过期或非当前题不返回正文")
async def read_voice_draft(
    session_id: UUID, attempt_id: UUID, response: Response, drafts: DraftDependency,
) -> VoiceDraftRead:
    response.headers["Cache-Control"] = "no-store"
    return await drafts.get(str(session_id), str(attempt_id))


@router.delete("/{session_id}/voice-drafts/{attempt_id}", status_code=204,
               summary="丢弃实时语音草稿正文，保留幂等标识")
async def discard_voice_draft(
    session_id: UUID, attempt_id: UUID, drafts: DraftDependency, turn_id: UUID | None = None,
) -> Response:
    await drafts.discard(str(session_id), str(attempt_id), str(turn_id) if turn_id is not None else None)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.websocket("/{session_id}/voice")
async def voice_socket(
    websocket: WebSocket, session_id: UUID, turn_id: UUID, connection_id: UUID,
    duplex_id: UUID | None = None, channel: Literal["input", "playback"] | None = None,
) -> None:
    settings = cast(Settings, websocket.app.state.settings)
    database = cast(Database | None, websocket.app.state.database)
    runtime = cast(VoiceRuntime, websocket.app.state.voice_runtime)
    if (not (settings.voice_realtime_configured or settings.voice_tts_configured) or database is None
            or (duplex_id is not None and channel is None)
            or websocket.headers.get("origin") not in settings.resolved_voice_origins):
        await websocket.close(code=1008)
        return
    connection = VoiceConnection(
        websocket, database, settings, str(session_id), str(turn_id), str(connection_id), runtime,
        channel,
    )
    try:
        await connection.require_turn()
    except (VoiceFailure, SQLAlchemyError, TimeoutError):
        await websocket.close(code=1008)
        return
    if not runtime.claim(str(session_id), str(duplex_id or connection_id), channel or "single"):
        await websocket.accept()
        await websocket.send_json(connection.event(
            "voice.error", code="voice_busy", message="已有语音连接在使用，请先停止原录音或播报后再试。",
        ))
        await websocket.close(code=1008)
        return
    try:
        await connection.run()
    finally:
        task = asyncio.current_task()
        if task is not None:
            runtime.active.discard(task)
            runtime.channels.pop(task, None)


@router.get("/{session_id}/voice-playback", response_model=PlaybackInfo,
            summary="读取当前正式问题的播放配置与缓存状态，不调用合成服务")
async def voice_playback_info(
    session_id: UUID, turn_id: UUID, request: Request, response: Response,
    settings: SettingsDependency, database: DatabaseDependency,
) -> PlaybackInfo:
    if database is None or not settings.voice_tts_configured:
        raise InterviewError("tts_disabled", "云端读题未配置，可使用设备朗读或文字。", 503)
    response.headers["Cache-Control"] = "no-store"
    try:
        _, signature = await current_speech(database, settings, str(session_id), str(turn_id))
    except VoiceFailure as error:
        raise InterviewError(error.code, error.message, 409) from None
    except (SQLAlchemyError, TimeoutError):
        raise InterviewError("tts_database_unavailable", "当前问题暂时无法读取，请检查数据库状态。", 503) from None
    runtime = cast(VoiceRuntime, request.app.state.voice_runtime)
    return PlaybackInfo(
        signature=signature, cached=runtime.playback_cache.get(signature) is not None,
        sample_rate=settings.voice_tts_sample_rate,
    )
