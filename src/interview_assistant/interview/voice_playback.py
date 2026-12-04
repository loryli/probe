"""当前正式问题的流式播放；缓存与播放标识只在单 worker 内保留。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from collections import OrderedDict
from contextlib import aclosing
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select

from interview_assistant.config import Settings
from interview_assistant.database import Database
from interview_assistant.interview.models import InterviewSession, InterviewTurn
from interview_assistant.interview.voice_providers import VoiceFailure, synthesize_speech

if TYPE_CHECKING:
    from interview_assistant.interview.voice import VoiceCommand, VoiceConnection

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachedSpeech:
    chunks: tuple[bytes, ...]
    expires: float


@dataclass
class PlaybackRecord:
    signature: str
    status: str
    expires: float


class PlaybackCache:
    def __init__(self) -> None:
        self.entries: OrderedDict[str, CachedSpeech] = OrderedDict()
        self.records: dict[str, PlaybackRecord] = {}
        self.size = 0

    def expire(self) -> None:
        now = time.monotonic()
        for expired in [key for key, item in self.entries.items() if item.expires <= now]:
            self.size -= sum(map(len, self.entries.pop(expired).chunks))
        self.records = {key: item for key, item in self.records.items() if item.expires > now}

    def get(self, key: str) -> CachedSpeech | None:
        self.expire()
        item = self.entries.get(key)
        if item is not None:
            self.entries.move_to_end(key)
        return item

    def put(self, key: str, chunks: list[bytes]) -> None:
        size = sum(map(len, chunks))
        self.get(key)
        if key in self.entries:
            self.size -= sum(map(len, self.entries.pop(key).chunks))
        while self.entries and (self.size + size > 10 * 1024 * 1024 or len(self.entries) >= 8):
            _, removed = self.entries.popitem(last=False)
            self.size -= sum(map(len, removed.chunks))
        self.entries[key] = CachedSpeech(tuple(chunks), time.monotonic() + 1800)
        self.size += size

    def begin(self, playback_id: str, signature: str) -> PlaybackRecord | None:
        now = time.monotonic()
        self.expire()
        old = self.records.get(playback_id)
        if old is not None:
            if old.signature != signature:
                raise VoiceFailure("tts_playback_conflict", "播放标识与原问题或语音配置不一致。")
            return old
        if len(self.records) >= 256:
            raise VoiceFailure("tts_rate_limit", "本时段播放尝试较多，请稍后再试或使用设备朗读。")
        self.records[playback_id] = PlaybackRecord(signature, "starting", now + 1800)
        return None

    def clear(self) -> None:
        self.entries.clear()
        self.records.clear()
        self.size = 0


class PlaybackInfo(BaseModel):
    signature: str
    cached: bool
    sample_rate: int


async def current_speech(
    database: Database, settings: Settings, session_id: str, turn_id: str,
) -> tuple[str, str]:
    async with asyncio.timeout(3), database.sessions() as db:
        text = await db.scalar(select(InterviewTurn.text).join(
            InterviewSession, InterviewSession.id == InterviewTurn.session_id,
        ).where(
            InterviewSession.id == session_id, InterviewSession.status == "active",
            InterviewSession.current_turn_id == turn_id, InterviewTurn.id == turn_id,
            InterviewTurn.role == "interviewer",
        ))
    if not text or not text.strip():
        raise VoiceFailure("tts_turn_changed", "当前没有可播放的正式问题，请读取本场状态。")
    if len(text) > 2000:
        raise VoiceFailure("tts_text_limit", "本题文字较长，请使用设备朗读或看题作答。")
    signature = hashlib.sha256(json.dumps([
        session_id, turn_id, text, settings.voice_tts_model, settings.voice_tts_voice,
        settings.voice_tts_sample_rate, settings.voice_tts_rate, "pcm16le-mono",
    ], ensure_ascii=False).encode()).hexdigest()
    return text, signature


class QuestionPlayback:
    def __init__(self, host: VoiceConnection, cache: PlaybackCache) -> None:
        self.host, self.cache = host, cache
        self.playback_id = ""
        self.signature = ""
        self.sent = 0
        self.acked = 0
        self.finished = False
        self.status = "failed"
        self.credit = asyncio.Condition()

    async def emit(self, kind: str, **fields: object) -> None:
        await self.host.emit(kind, playback_id=self.playback_id, **fields)

    async def send_audio(self, chunk: bytes) -> None:
        async with self.credit:
            await asyncio.wait_for(self.credit.wait_for(lambda: self.sent - self.acked < 12), timeout=10)
            self.sent += 1
        await self.emit("playback.audio", seq=self.sent, audio=base64.b64encode(chunk).decode("ascii"))

    async def audio_loop(self, text: str, cached: CachedSpeech | None) -> None:
        await self.emit(
            "playback.started", format="pcm16le", channels=1,
            sample_rate=self.host.settings.voice_tts_sample_rate, cached=cached is not None,
        )
        if cached is not None:
            for chunk in cached.chunks:
                await self.send_audio(chunk)
        else:
            logger.info("TTS provider starting; playback_id=%s", self.playback_id)
            chunks = []
            async with aclosing(synthesize_speech(self.host.settings, text)) as speech:
                async for chunk in speech:
                    chunks.append(chunk)
                    await self.send_audio(chunk)
            self.cache.put(self.signature, chunks)
        self.finished = True
        self.cache.records[self.playback_id].status = "synthesized"
        await self.emit("playback.finished", last_seq=self.sent)

    async def client_loop(self) -> None:
        while True:
            command = await self.host.receive()
            if command.type in {"ping", "pong"}:
                if command.type == "ping":
                    await self.emit("pong")
                continue
            if str(command.playback_id) != self.playback_id:
                raise VoiceFailure("tts_playback_conflict", "播放标识与当前连接不一致。")
            if command.type == "playback.start":
                await self.emit("playback.status", status="synthesized" if self.finished else "playing")
            elif command.type == "playback.stop":
                self.status = "stopped"
                self.host.release_channel()
                return
            elif command.type == "playback.ack":
                assert command.seq is not None
                if command.seq > self.sent:
                    raise VoiceFailure("tts_sequence", "播放进度超出已发送音频。")
                async with self.credit:
                    self.acked = max(self.acked, command.seq)
                    self.credit.notify_all()
            elif command.type == "playback.drained":
                if not self.finished or command.last_seq != self.sent or self.acked != self.sent:
                    raise VoiceFailure("tts_incomplete", "音频尚未完整播放，请核对当前问题。")
                self.status = "played"
                self.host.release_channel()
                await self.emit("playback.ended")
                return
            else:
                raise VoiceFailure("tts_invalid_event", "播放期间不能上传录音。")

    async def guard_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            await self.host.require_turn()
            if time.monotonic() - self.host.last_client > 30:
                raise VoiceFailure("tts_client_timeout", "播放连接已中断，已停止云端播报。")

    async def run(self, command: VoiceCommand) -> None:
        self.playback_id = str(command.playback_id)
        text, self.signature = await current_speech(
            self.host.database, self.host.settings, self.host.session_id, self.host.turn_id,
        )
        if command.signature != self.signature:
            raise VoiceFailure("tts_turn_changed", "当前问题或语音配置已变化，请重新点击播放。")
        old = self.cache.begin(self.playback_id, self.signature)
        if old is not None:
            await asyncio.wait_for(self.host.ws.send_json(self.host.event(
                "playback.status", playback_id=self.playback_id, status=old.status, replay=True,
            )), timeout=3)
            return
        tasks: list[asyncio.Task[None]] = []
        try:
            cached = self.cache.get(self.signature)
            if cached is None and not command.allow_synthesis:
                raise VoiceFailure("tts_confirmation_required", "缓存已失效，重新合成可能计费；请再次明确确认。")
            tasks = [asyncio.create_task(self.host.send_loop()), asyncio.create_task(self.client_loop()),
                     asyncio.create_task(self.guard_loop()), asyncio.create_task(self.audio_loop(text, cached))]
            pending = set(tasks)
            async with asyncio.timeout(165):
                while pending:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    # 合成完成后继续等设备 drained；其他协程结束意味着停止或播放完成。
                    if any(task is not tasks[3] for task in done):
                        # 停播先取消上游生产者，再尽力发送已排队的终态。
                        for task in tasks[1:]:
                            if task not in done:
                                task.cancel()
                        await asyncio.gather(*tasks[1:], return_exceptions=True)
                        await asyncio.wait_for(self.host.outgoing.join(), timeout=3)
                        return
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.cache.records[self.playback_id].status = self.status
