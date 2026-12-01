"""落库时的覆盖判定：模型说 covered 不能绕过必填考察点的引用核对。"""

import asyncio
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from interview_assistant.config import Settings
from interview_assistant.database import utc_now
from interview_assistant.interview.models import InterviewSession, InterviewTurn
from interview_assistant.interview.schemas import (
    DecisionDraft,
    ObjectiveProgress,
    ProbeAssessment,
    ProbeQuote,
    SessionProgress,
)
from interview_assistant.interview.service import InterviewService
from interview_assistant.planner.models import InterviewPlan
from interview_assistant.planner.schemas import (
    CandidateScope,
    PlanConstraints,
    PlanRuntime,
    PlanRuntimeObjective,
    PlanSnapshot,
    ProbePoint,
)

ANSWER = "我先看召回日志定位是召回不足还是排序问题，再用离线评估集核对召回率和准确率。"
QUOTE_1 = "我先看召回日志定位是召回不足还是排序问题"
QUOTE_2 = "用离线评估集核对召回率和准确率"


def runtime(*, max_followups: int) -> PlanRuntime:
    objective = PlanRuntimeObjective(
        id="obj_01", source="project", priority="high", topic="RAG 可靠性",
        time_budget_sec=600, max_followups=max_followups, context="",
        project_fact_ids=[], question_ids=[], observable_evidence=[], completion_rule="",
        probe_points=[
            ProbePoint(id="p1", description="检索问题定位"),
            ProbePoint(id="p2", description="质量验证"),
        ],
        switch_condition="必填点有证据后切换", questioning_policy="dynamic.v1",
    )
    resume_id = uuid4()
    return PlanRuntime(
        plan_id=uuid4(), plan_revision=1, status="confirmed", confirmed_at=utc_now(),
        resume_id=resume_id, source_version=1, schema_version="planner.v2",
        prompt_version="planner_prompt.v7", direction="",
        duration_target_sec=3600, opening_buffer_sec=60, closing_buffer_sec=60,
        source_time_budget_sec={"project": 3000, "question_bank": 600},
        constraints=PlanConstraints(max_total_followups=6, max_followups_per_objective=3),
        objectives=[objective],
        candidate_scope=CandidateScope(),
        materials=PlanSnapshot(
            snapshot_version=2, resume_id=resume_id, resume_name="简历",
            source_version=1, content_sha256="0" * 64, projects=[], questions=[],
        ),
    )


def assessment(point_id: str, turn_id: str, quote: str) -> ProbeAssessment:
    return ProbeAssessment(
        point_id=point_id, status="covered",
        evidence=[ProbeQuote(turn_id=turn_id, quote=quote)],
    )


async def prepare(bank, *, max_followups: int) -> tuple[str, str]:
    plan_id, session_id = str(uuid4()), str(uuid4())
    now = utc_now()
    progress = SessionProgress(
        objectives=[ObjectiveProgress(
            id="obj_01", status="active", asked=1, followups=0, cursor=0,
            started_elapsed_sec=0,
        )],
        followups_used=0, started_at=now, phase="technical",
    )
    question = InterviewTurn(
        id=str(uuid4()), session_id=session_id, sequence=1, role="interviewer",
        objective_id="obj_01", source="project", text="请介绍你的检索方案。",
        is_followup=False,
    )
    answer = InterviewTurn(
        id=str(uuid4()), session_id=session_id, sequence=2, role="candidate",
        objective_id="obj_01", text=ANSWER, answers_turn_id=question.id,
        is_followup=False,
    )
    async with bank.sessions() as session:
        session.add(InterviewPlan(
            id=plan_id, resume_id=None, source_version=None, status="confirmed",
            revision=1, provider="rule", model="", prompt_version="interview_rule.v2",
            schema_version="planner.v2", inputs_json={}, snapshot_json={}, result_json={},
            created_at=now, updated_at=now, expires_at=now + timedelta(hours=2),
        ))
        await session.flush()
        session.add(InterviewSession(
            id=session_id, plan_id=plan_id, plan_revision=1, status="active", revision=1,
            mode="model", provider="qwen", model="qwen",
            prompt_version="interview_prompt.v10", schema_version="interview_decision.v2",
            direction="", runtime_json=runtime(max_followups=max_followups).model_dump(mode="json"),
            progress_json=progress.model_dump(mode="json"), outline_json={"source": "fallback"},
            current_turn_id=question.id, started_at=now, created_at=now, updated_at=now,
        ))
        session.add(question)
        await session.flush()
        session.add(answer)
        await session.commit()
    return session_id, answer.id


async def apply(bank, session_id: str, answer_id: str, decision: DecisionDraft) -> str | None:
    async with bank.sessions() as session:
        service = InterviewService(
            session, Settings(_env_file=None, environment="test", database_url=None),
        )
        return await service._apply(session_id, answer_id, decision, 0, None)


async def snapshot(bank, session_id: str) -> tuple[str, dict, list[InterviewTurn]]:
    async with bank.sessions() as session:
        row = await session.get(InterviewSession, session_id, populate_existing=True)
        turns = list(await session.scalars(
            select(InterviewTurn).where(InterviewTurn.session_id == session_id)
            .order_by(InterviewTurn.sequence)
        ))
        answer = next(item for item in turns if item.role == "candidate")
        return row.status, dict(answer.decision_json or {}), turns


def test_complete_evidence_accepts_covered_and_finishes(bank):
    session_id, answer_id = asyncio.run(prepare(bank, max_followups=2))
    decision = DecisionDraft(
        objective_status="covered",
        point_assessments=[
            assessment("p1", answer_id, QUOTE_1),
            assessment("p2", answer_id, QUOTE_2),
        ],
    )

    saved = asyncio.run(apply(bank, session_id, answer_id, decision))
    status, saved_decision, _ = asyncio.run(snapshot(bank, session_id))

    assert saved is None
    assert status == "completed"
    assert saved_decision["objective_status"] == "covered"
    assert saved_decision["action"] == "complete"
    assert {item["point_id"] for item in saved_decision["point_assessments"]} == {"p1", "p2"}
    assert saved_decision["coverage_note"] == ""


def test_missing_required_point_downgrades_and_asks_gap_question(bank):
    session_id, answer_id = asyncio.run(prepare(bank, max_followups=2))
    decision = DecisionDraft(
        objective_status="covered",
        point_assessments=[assessment("p1", answer_id, QUOTE_1)],
    )

    saved = asyncio.run(apply(bank, session_id, answer_id, decision))
    status, saved_decision, turns = asyncio.run(snapshot(bank, session_id))

    assert status == "active"
    assert saved is not None and "质量验证" in saved
    assert saved_decision["objective_status"] == "partial"
    assert saved_decision["action"] == "follow_up"
    assert "证据不足" in saved_decision["coverage_note"]
    followup = next(item for item in turns if item.is_followup)
    assert followup.objective_id == "obj_01"
    assert followup.sequence == 3
    assert {item["point_id"] for item in saved_decision["point_assessments"]} == {"p1"}


def test_invalid_quote_is_not_accepted_and_gap_is_kept(bank):
    session_id, answer_id = asyncio.run(prepare(bank, max_followups=2))
    decision = DecisionDraft(
        objective_status="partial",
        point_assessments=[
            assessment("p1", answer_id, QUOTE_1),
            assessment("p2", answer_id, "我先查看召回日志再决定"),
        ],
    )

    asyncio.run(apply(bank, session_id, answer_id, decision))
    status, saved_decision, turns = asyncio.run(snapshot(bank, session_id))

    assert status == "completed"
    assert "部分考察点引用未通过校验" in saved_decision["coverage_note"]
    assert "仍有必填证据缺口" in saved_decision["coverage_note"]
    assert {item["point_id"] for item in saved_decision["point_assessments"]} == {"p1"}
    assert not any(item.is_followup for item in turns)


def test_zero_followup_quota_still_advances_with_gap_note(bank):
    session_id, answer_id = asyncio.run(prepare(bank, max_followups=0))
    decision = DecisionDraft(
        objective_status="covered",
        point_assessments=[assessment("p1", answer_id, QUOTE_1)],
    )

    saved = asyncio.run(apply(bank, session_id, answer_id, decision))
    status, saved_decision, _ = asyncio.run(snapshot(bank, session_id))

    assert saved is None
    assert status == "completed"
    assert saved_decision["objective_status"] == "partial"
    assert saved_decision["action"] == "complete"
    assert "证据不足" in saved_decision["coverage_note"]
    assert "仍有必填证据缺口" in saved_decision["coverage_note"]
