"""实时语音草稿持久化；短事务提交发生在字幕定稿事件之前。"""

import asyncio
from datetime import datetime, timedelta
from typing import Literal, cast
from uuid import UUID, uuid4

from pydantic import BaseModel, JsonValue
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from interview_assistant.database import Database, utc_now
from interview_assistant.interview.errors import InterviewError
from interview_assistant.interview.models import InterviewSession, InterviewTranscription, InterviewVoiceAttempt
from interview_assistant.interview.voice_providers import VoiceFailure

RUNNING = ("capturing", "finalizing")
DRAFT_TTL = timedelta(minutes=30)
DraftStatus = Literal["capturing", "finalizing", "ready", "interrupted", "cancelled", "expired"]


class VoiceSegmentRead(BaseModel):
    segment_id: str
    text: str


class VoiceDraftRead(BaseModel):
    attempt_id: UUID
    turn_id: UUID
    status: DraftStatus
    segments: list[VoiceSegmentRead]
    transcript: str
    error_code: str | None
    is_current: bool
    expires_at: datetime
    created_at: datetime


class VoiceDraftList(BaseModel):
    items: list[VoiceDraftRead]


class VoiceDraftStore:
    def __init__(self, database: Database, owners: set[str]) -> None:
        self.database, self.owners = database, owners

    async def maintain(self, *, recover_orphans: bool = False) -> None:
        """启动时收束遗留任务；周期清理只处理过期正文，不重新识别。"""
        now = utc_now()
        async with asyncio.timeout(5), self.database.sessions() as db, db.begin():
            if recover_orphans:
                # 仅在 lifespan 对外接收请求之前执行；限单 worker。
                await db.execute(update(InterviewVoiceAttempt).where(
                    InterviewVoiceAttempt.status.in_(RUNNING),
                ).values(status="interrupted", error_code="voice_process_restarted", updated_at=now))
            ids = list(await db.scalars(select(InterviewVoiceAttempt.id).where(
                InterviewVoiceAttempt.expires_at <= now,
                InterviewVoiceAttempt.status != "expired",
            ).order_by(InterviewVoiceAttempt.expires_at).limit(200)))
            if ids:
                await db.execute(update(InterviewVoiceAttempt).where(
                    InterviewVoiceAttempt.id.in_(ids), InterviewVoiceAttempt.expires_at <= now,
                ).values(status="expired", segments_json=[], error_code="voice_draft_expired", updated_at=now))
            # 旧分段转写保持原状态/幂等语义，只清除到期文字。
            legacy_ids = list(await db.scalars(select(InterviewTranscription.request_id).where(
                InterviewTranscription.expires_at <= now,
                InterviewTranscription.transcript.is_not(None),
            ).order_by(InterviewTranscription.expires_at).limit(200)))
            if legacy_ids:
                await db.execute(update(InterviewTranscription).where(
                    InterviewTranscription.request_id.in_(legacy_ids),
                    InterviewTranscription.expires_at <= now,
                ).values(transcript=None))

    async def require_open(self, attempt_id: str, owner: str, *, allow_ready: bool = False) -> None:
        async with asyncio.timeout(3), self.database.sessions() as db:
            row = (await db.execute(select(
                InterviewVoiceAttempt.status, InterviewVoiceAttempt.expires_at,
            ).where(InterviewVoiceAttempt.id == attempt_id,
                    InterviewVoiceAttempt.owner_token == owner))).first()
        allowed = (*RUNNING, "ready") if allow_ready else RUNNING
        if row is None or row.status not in allowed or row.expires_at <= utc_now():
            raise VoiceFailure("voice_draft_closed", "这次语音已丢弃、关闭或过期，采集已停止。")

    def view(self, row: InterviewVoiceAttempt, current_turn: str | None) -> VoiceDraftRead:
        status = row.status
        code = row.error_code
        if row.expires_at <= utc_now():
            status, code = "expired", "voice_draft_expired"
        elif status in RUNNING and row.owner_token not in self.owners:
            status, code = "interrupted", "voice_interrupted"
        visible = row.turn_id == current_turn and status not in {"expired", "cancelled"}
        segments = [VoiceSegmentRead.model_validate(item) for item in row.segments_json] if visible else []
        return VoiceDraftRead(
            attempt_id=UUID(row.id), turn_id=UUID(row.turn_id), status=cast(DraftStatus, status),
            segments=segments, transcript="\n".join(item.text for item in segments).strip(),
            error_code=code, is_current=row.turn_id == current_turn,
            expires_at=row.expires_at, created_at=row.created_at,
        )

    async def create(
        self, attempt_id: str, session_id: str, turn_id: str, owner: str,
    ) -> VoiceDraftRead | None:
        """返回 None 才允许首次调用供应商；唯一键重放永远只读取。"""
        now = utc_now()
        try:
            async with asyncio.timeout(3), self.database.sessions() as db, db.begin():
                db.add(InterviewVoiceAttempt(
                    id=attempt_id, session_id=session_id, turn_id=turn_id, owner_token=owner,
                    status="capturing", segments_json=[], error_code=None,
                    created_at=now, updated_at=now, expires_at=now + DRAFT_TTL,
                ))
            return None
        except IntegrityError:
            existing = await self.get(session_id, attempt_id)
            if str(existing.turn_id) != turn_id:
                raise VoiceFailure("voice_attempt_conflict", "录音标识不属于当前题。") from None
            return existing

    async def save(
        self, attempt_id: str, owner: str, segments: list[dict[str, JsonValue]],
        *, status: str = "capturing", error_code: str | None = None,
    ) -> None:
        async with asyncio.timeout(3), self.database.sessions() as db, db.begin():
            result = await db.execute(update(InterviewVoiceAttempt).where(
                InterviewVoiceAttempt.id == attempt_id,
                InterviewVoiceAttempt.owner_token == owner,
                InterviewVoiceAttempt.status.in_(RUNNING),
                InterviewVoiceAttempt.expires_at > utc_now(),
            ).values(
                status=status, segments_json=segments, error_code=error_code, updated_at=utc_now(),
            ))
            if result.rowcount != 1:
                raise VoiceFailure("voice_draft_closed", "这份语音草稿已关闭或过期，请核对已定稿文字。")

    async def interrupt(self, attempt_id: str, owner: str, code: str) -> None:
        # 不覆写 ready / cancelled，也不拿尚未成功写入的本页字幕覆盖已存草稿。
        async with asyncio.timeout(3), self.database.sessions() as db, db.begin():
            await db.execute(update(InterviewVoiceAttempt).where(
                InterviewVoiceAttempt.id == attempt_id,
                InterviewVoiceAttempt.owner_token == owner,
                InterviewVoiceAttempt.status.in_(RUNNING),
            ).values(status="interrupted", error_code=code, updated_at=utc_now()))

    async def get(self, session_id: str, attempt_id: str) -> VoiceDraftRead:
        async with asyncio.timeout(3), self.database.sessions() as db:
            row = await db.get(InterviewVoiceAttempt, attempt_id)
            session = await db.get(InterviewSession, session_id)
            if row is None or row.session_id != session_id or session is None:
                raise InterviewError("voice_draft_not_found", "未找到这份语音草稿。", 404)
            return self.view(row, session.current_turn_id if session.status != "completed" else None)

    async def list(self, session_id: str, turn_id: str) -> VoiceDraftList:
        async with asyncio.timeout(3), self.database.sessions() as db:
            session = await db.get(InterviewSession, session_id)
            if session is None:
                raise InterviewError("session_not_found", "场次不存在。", 404)
            if session.current_turn_id != turn_id or session.status == "completed":
                return VoiceDraftList(items=[])
            rows = await db.scalars(select(InterviewVoiceAttempt).where(
                InterviewVoiceAttempt.session_id == session_id,
                InterviewVoiceAttempt.turn_id == turn_id,
                InterviewVoiceAttempt.status.not_in(("cancelled", "expired")),
                InterviewVoiceAttempt.expires_at > utc_now(),
            ).order_by(InterviewVoiceAttempt.created_at.desc(), InterviewVoiceAttempt.id).limit(20))
            return VoiceDraftList(items=[self.view(row, turn_id) for row in rows])

    async def discard(self, session_id: str, attempt_id: str, turn_id: str | None = None) -> None:
        now = utc_now()
        try:
            async with asyncio.timeout(3), self.database.sessions() as db, db.begin():
                row = await db.get(InterviewVoiceAttempt, attempt_id)
                if row is None and turn_id is not None:
                    session = await db.get(InterviewSession, session_id)
                    if session is None or session.current_turn_id != turn_id or session.status == "completed":
                        raise InterviewError("voice_turn_changed", "当前题已变化，请重新读取本场状态。", 409)
                    # 连接尚在启动时先写取消标识，迟到 start 只能读到 cancelled。
                    row = InterviewVoiceAttempt(
                        id=attempt_id, session_id=session_id, turn_id=turn_id,
                        owner_token=str(uuid4()), status="cancelled", segments_json=[],
                        error_code=None, created_at=now, updated_at=now, expires_at=now + DRAFT_TTL,
                    )
                    db.add(row)
                if row is None or row.session_id != session_id or (turn_id is not None and row.turn_id != turn_id):
                    raise InterviewError("voice_draft_not_found", "未找到这份语音草稿。", 404)
                # 保留唯一标识；撤销后迟到的定稿无法重新写入。
                row.status, row.segments_json = "cancelled", []
                row.error_code, row.updated_at = None, now
        except IntegrityError:
            # 并发 start 抢先创建时，改为取消它；不调用供应商、不删除幂等键。
            async with asyncio.timeout(3), self.database.sessions() as db, db.begin():
                statement = update(InterviewVoiceAttempt).where(
                    InterviewVoiceAttempt.id == attempt_id, InterviewVoiceAttempt.session_id == session_id,
                )
                if turn_id is not None:
                    statement = statement.where(InterviewVoiceAttempt.turn_id == turn_id)
                result = await db.execute(statement.values(
                    status="cancelled", segments_json=[], error_code=None, updated_at=now,
                ))
                if result.rowcount != 1:
                    raise InterviewError("voice_draft_not_found", "未找到这份语音草稿。", 404) from None
