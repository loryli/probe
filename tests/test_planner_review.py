"""计划复核：停用/恢复目标或调整优先级后，预算与追问额度必须由服务端重算。"""

import asyncio
from datetime import timedelta
from uuid import uuid4

from interview_assistant.config import Settings
from interview_assistant.database import utc_now
from interview_assistant.materials.models import Resume, ResumeVersion
from interview_assistant.planner.models import InterviewPlan
from interview_assistant.planner.prompt import RULE_PROMPT_VERSION, SCHEMA_VERSION
from interview_assistant.planner.schemas import (
    ObjectiveEdit,
    PlanInputs,
    PlanObjective,
    PlanOutput,
    PlanReview,
    PlanSnapshot,
    SnapshotFact,
    SnapshotProject,
    SnapshotQuestion,
)
from interview_assistant.planner.service import PlannerError, PlannerService


def question(index: int) -> SnapshotQuestion:
    return SnapshotQuestion(
        id=uuid4(), question_text=f"第 {index} 道题", content_version=1,
        standard_answer_text="", user_notes="", category="", tags=[], difficulty="medium",
    )


def build_bank_plan() -> tuple[PlanInputs, PlanSnapshot, PlanOutput]:
    questions = [question(index) for index in range(3)]
    inputs = PlanInputs(
        resume_id=None, project_ids=[], question_ids=[item.id for item in questions],
        direction="", project_ratio=0.0, duration_minutes=60, max_total_followups=0,
    )
    snapshot = PlanSnapshot(
        snapshot_version=2, resume_id=None, resume_name="", source_version=None,
        content_sha256="0" * 64, projects=[], questions=questions,
    )
    objectives = [
        PlanObjective(
            id=f"obj_0{index}", topic=f"目标 {index}", source_preference="question_bank",
            priority=priority, observable_evidence=[], project_fact_ids=[],
            question_ids=[questions[index - 1].id], time_budget_sec=0, max_followups=0,
            completion_rule="", followup_request=0,
        )
        for index, priority in ((1, "high"), (2, "low"), (3, "low"))
    ]
    output = PlannerService.assemble_output(
        objectives, inputs, snapshot, [], [], "rule",
    )
    return inputs, snapshot, output


def plan_row(
    plan_id: str, inputs: PlanInputs, snapshot: PlanSnapshot, output: PlanOutput,
    *, resume_id=None, source_version=None,
) -> InterviewPlan:
    now = utc_now()
    return InterviewPlan(
        id=plan_id, resume_id=resume_id, source_version=source_version,
        status="ready", revision=1,
        provider="rule", model="", prompt_version=RULE_PROMPT_VERSION,
        schema_version=SCHEMA_VERSION,
        inputs_json=inputs.model_dump(mode="json"),
        snapshot_json=snapshot.model_dump(mode="json"),
        result_json=output.model_dump(mode="json"),
        created_at=now, updated_at=now, expires_at=now + timedelta(hours=1),
    )


def test_review_recomputes_budget_and_preserves_total(bank):
    inputs, snapshot, output = build_bank_plan()
    plan_id = str(uuid4())

    async def scenario():
        async with bank.sessions() as session:
            session.add(plan_row(plan_id, inputs, snapshot, output))
            await session.commit()
        payload = PlanReview(expected_revision=1, objectives=[
            ObjectiveEdit(id="obj_01", enabled=True, priority="low"),
            ObjectiveEdit(id="obj_02", enabled=True, priority="high"),
            ObjectiveEdit(id="obj_03", enabled=True, priority="low"),
        ])
        async with bank.sessions() as session:
            service = PlannerService(
                session, Settings(_env_file=None, environment="test", database_url=None),
            )
            return await service.review(plan_id, payload)

    revised = asyncio.run(scenario())

    assert revised.revision == 2
    assert revised.status == "ready"
    budgets = {item.id: item.time_budget_sec for item in revised.result.objectives}
    assert budgets["obj_02"] > budgets["obj_01"]
    assert budgets["obj_01"] == budgets["obj_03"]
    assert sum(budgets.values()) == revised.result.source_time_budget_sec["question_bank"]
    assert revised.result.objective_order == ["obj_01", "obj_02", "obj_03"]
    assert all(item.max_followups == 0 for item in revised.result.objectives)


def test_review_rejects_disabled_bank_objective_and_inactive_plan(bank):
    inputs, snapshot, output = build_bank_plan()
    plan_id = str(uuid4())

    async def scenario():
        async with bank.sessions() as session:
            session.add(plan_row(plan_id, inputs, snapshot, output))
            await session.commit()

        async def reviewed(objectives, revision=1):
            async with bank.sessions() as session:
                service = PlannerService(
                    session, Settings(_env_file=None, environment="test", database_url=None),
                )
                try:
                    await service.review(
                        plan_id, PlanReview(expected_revision=revision, objectives=objectives),
                    )
                except PlannerError as error:
                    return error
                return None

        stale = await reviewed([
            ObjectiveEdit(id="obj_01", enabled=True, priority="high"),
            ObjectiveEdit(id="obj_02", enabled=True, priority="low"),
            ObjectiveEdit(id="obj_03", enabled=True, priority="low"),
        ], revision=99)
        disabled = await reviewed([
            ObjectiveEdit(id="obj_01", enabled=True, priority="high"),
            ObjectiveEdit(id="obj_02", enabled=False, priority="low"),
            ObjectiveEdit(id="obj_03", enabled=True, priority="low"),
        ])
        none = await reviewed([
            ObjectiveEdit(id="obj_01", enabled=False, priority="high"),
            ObjectiveEdit(id="obj_02", enabled=False, priority="low"),
            ObjectiveEdit(id="obj_03", enabled=False, priority="low"),
        ])

        async with bank.sessions() as session:
            row = await session.get(InterviewPlan, plan_id)
            row.status = "confirmed"
            row.confirmed_at = utc_now()
            await session.commit()
        async with bank.sessions() as session:
            confirmed_revision = (await session.get(InterviewPlan, plan_id)).revision
        confirmed = await reviewed([
            ObjectiveEdit(id="obj_01", enabled=True, priority="high"),
            ObjectiveEdit(id="obj_02", enabled=True, priority="low"),
            ObjectiveEdit(id="obj_03", enabled=True, priority="low"),
        ], revision=confirmed_revision)
        return stale, disabled, none, confirmed

    stale, disabled, none, confirmed = asyncio.run(scenario())

    assert (stale.code, stale.status) == ("revision_conflict", 409)
    assert (disabled.code, disabled.status) == ("question_bank_keep_originals", 422)
    assert (none.code, none.status) == ("no_active_objectives", 422)
    assert (confirmed.code, confirmed.status) == ("plan_not_ready", 409)


def build_mixed_plan() -> tuple[PlanInputs, PlanSnapshot, PlanOutput]:
    resume_id, project_id, fact_id = uuid4(), uuid4(), uuid4()
    questions = [question(1), question(2)]
    inputs = PlanInputs(
        resume_id=resume_id, source_version=1, project_ids=[project_id],
        question_ids=[item.id for item in questions],
        direction="", project_ratio=0.5, duration_minutes=60, max_total_followups=None,
    )
    snapshot = PlanSnapshot(
        snapshot_version=2, resume_id=resume_id, resume_name="简历", source_version=1,
        content_sha256="1" * 64,
        projects=[SnapshotProject(
            id=project_id, revision=1, name="项目", summary="", duration="", role="",
            tech_stack=[], facts=[SnapshotFact(
                id=fact_id, fact_type="背景", content="事实",
                source_kind="resume", evidence_quote="原文",
            )],
        )],
        questions=questions,
    )
    objectives = [
        PlanObjective(
            id="obj_p", topic="项目目标", source_preference="project", priority="high",
            observable_evidence=[], project_fact_ids=[fact_id], question_ids=[],
            time_budget_sec=0, max_followups=2, completion_rule="", followup_request=2,
        ),
        PlanObjective(
            id="obj_b", topic="题库目标", source_preference="question_bank", priority="medium",
            observable_evidence=[], project_fact_ids=[],
            question_ids=[questions[0].id], time_budget_sec=0, max_followups=1,
            completion_rule="", followup_request=1,
        ),
    ]
    return inputs, snapshot, PlannerService.assemble_output(
        objectives, inputs, snapshot, [], [], "rule",
    )


def test_review_disables_mixed_bank_objective_and_moves_budget(bank):
    inputs, snapshot, output = build_mixed_plan()
    plan_id = str(uuid4())
    now = utc_now()

    async def scenario():
        async with bank.sessions() as session:
            session.add(Resume(
                id=str(inputs.resume_id), name="简历", source_text="",
                source_file_name="", content_version=1, revision=1,
                created_at=now, updated_at=now,
            ))
            await session.flush()
            session.add(ResumeVersion(
                resume_id=str(inputs.resume_id), version=1, name="简历",
                source_text="", source_file_name="", content_sha256="1" * 64,
                created_at=now,
            ))
            await session.flush()
            session.add(plan_row(
                plan_id, inputs, snapshot, output,
                resume_id=str(inputs.resume_id), source_version=1,
            ))
            await session.commit()
        payload = PlanReview(expected_revision=1, objectives=[
            ObjectiveEdit(id="obj_p", enabled=True, priority="high"),
            ObjectiveEdit(id="obj_b", enabled=False, priority="medium"),
        ])
        async with bank.sessions() as session:
            service = PlannerService(
                session, Settings(_env_file=None, environment="test", database_url=None),
            )
            return await service.review(plan_id, payload)

    revised = asyncio.run(scenario())

    assert revised.revision == 2
    assert [item.id for item in revised.result.objectives] == ["obj_p"]
    assert [item.id for item in revised.result.excluded_objectives] == ["obj_b"]
    assert revised.result.source_time_budget_sec == {"project": 3480, "question_bank": 0}
    assert revised.result.objectives[0].time_budget_sec == 3480
    assert revised.result.objectives[0].max_followups == 2
    assert any("预算已重新分配" in note for note in revised.result.notes.system)


def test_assemble_output_moves_bank_budget_to_project_when_bank_objective_disabled():
    resume_id = uuid4()
    project_id = uuid4()
    fact_id = uuid4()
    questions = [question(1), question(2)]
    inputs = PlanInputs(
        resume_id=resume_id, source_version=1, project_ids=[project_id],
        question_ids=[item.id for item in questions],
        direction="", project_ratio=0.5, duration_minutes=60, max_total_followups=None,
    )
    snapshot = PlanSnapshot(
        snapshot_version=2, resume_id=resume_id, resume_name="简历", source_version=1,
        content_sha256="1" * 64,
        projects=[SnapshotProject(
            id=project_id, revision=1, name="项目", summary="", duration="", role="",
            tech_stack=[], facts=[SnapshotFact(
                id=fact_id, fact_type="背景", content="事实",
                source_kind="resume", evidence_quote="原文",
            )],
        )],
        questions=questions,
    )

    def objectives():
        return [
            PlanObjective(
                id="obj_p", topic="项目目标", source_preference="project", priority="high",
                observable_evidence=[], project_fact_ids=[fact_id], question_ids=[],
                time_budget_sec=0, max_followups=2, completion_rule="", followup_request=2,
            ),
            PlanObjective(
                id="obj_b", topic="题库目标", source_preference="question_bank", priority="medium",
                observable_evidence=[], project_fact_ids=[],
                question_ids=[questions[0].id], time_budget_sec=0, max_followups=1,
                completion_rule="", followup_request=1,
            ),
        ]

    full = PlannerService.assemble_output(objectives(), inputs, snapshot, [], [], "rule")
    project_only = PlannerService.assemble_output(
        objectives()[:1], inputs, snapshot, [], [], "rule",
    )

    assert full.source_time_budget_sec == {"project": 1740, "question_bank": 1740}
    assert project_only.source_time_budget_sec == {"project": 3480, "question_bank": 0}
    assert project_only.objectives[0].time_budget_sec == 3480
    assert full.constraints.max_total_followups == project_only.constraints.max_total_followups
    assert full.coverage is not None and full.coverage.projects_used == 1
