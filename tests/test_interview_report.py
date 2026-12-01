"""模型复盘分支冒烟：曾因 REPORT_MAX_TOKENS 未定义直接 500，规则降级路径掩盖了它。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from interview_assistant.ai.qwen import QwenModel
from interview_assistant.config import Settings
from interview_assistant.database import utc_now
from interview_assistant.interview.models import InterviewAnalysisJob
from interview_assistant.interview.reporting import REPORT_MAX_TOKENS, ReportService
from interview_assistant.planner.text import plain_text
from interview_assistant.interview.schemas import (
    ObjectiveProgress,
    ReportDraft,
    ReportEvaluation,
    SessionProgress,
)
from interview_assistant.planner.schemas import (
    CandidateScope,
    PlanConstraints,
    PlanRuntime,
    PlanRuntimeObjective,
    PlanSnapshot,
    ProbePoint,
)

ANSWER = "我先看召回日志定位问题，再用离线评估集核对召回率和准确率。"
QUOTE_1 = "我先看召回日志定位问题"
QUOTE_2 = "用离线评估集核对召回率和准确率"


def settings() -> Settings:
    return Settings(
        _env_file=None, environment="test", database_url=None, qwen_api_key="sk-unit-test",
        qwen_model="qwen-plus",
    )


def runtime() -> PlanRuntime:
    resume_id = uuid4()
    return PlanRuntime(
        plan_id=uuid4(), plan_revision=1, status="confirmed", confirmed_at=None,
        resume_id=resume_id, source_version=1, schema_version="planner.v2",
        prompt_version="planner_prompt.v7", direction="",
        duration_target_sec=3600, opening_buffer_sec=60, closing_buffer_sec=60,
        source_time_budget_sec={"project": 3000, "question_bank": 600},
        constraints=PlanConstraints(max_total_followups=6, max_followups_per_objective=3),
        objectives=[],
        candidate_scope=CandidateScope(),
        materials=PlanSnapshot(
            snapshot_version=2, resume_id=resume_id, resume_name="简历",
            source_version=1, content_sha256="0" * 64, projects=[], questions=[],
        ),
    )


def call_model_report(draft: ReportDraft):
    service = ReportService(SimpleNamespace(settings=settings()))
    mocked = AsyncMock(return_value=draft)
    with patch.object(QwenModel, "generate", mocked):
        content, error = asyncio.run(service._model_report(runtime(), [], 600))
    return content, error, mocked


def test_model_report_uses_report_token_budget() -> None:
    draft = ReportDraft(
        overall="mixed", summary="两场样本的总体表现",
        evaluations=[
            ReportEvaluation(objective_id="obj_01", status="covered", comment="有依据"),
            ReportEvaluation(objective_id="obj_99", status="covered", comment="编造的目标"),
        ],
    )

    content, error, mocked = call_model_report(draft)

    assert error is None
    assert content is not None
    assert content.summary == "两场样本的总体表现"
    assert mocked.await_args.kwargs["max_tokens"] == REPORT_MAX_TOKENS
    # 模型编造的目标 ID 不进入报告。
    assert [item.objective_id for item in content.evaluations] == []


def turn_pair(assessments: list[dict], question_id: str, answer_id: str) -> list[SimpleNamespace]:
    question = SimpleNamespace(
        id=question_id, role="interviewer", objective_id="obj_01", sequence=1,
        is_followup=False, text="请介绍检索方案。", answers_turn_id=None,
        input_tokens=0, output_tokens=0,
    )
    answer = SimpleNamespace(
        id=answer_id, role="candidate", objective_id="obj_01", sequence=2,
        is_followup=False, text=ANSWER, answers_turn_id=question_id,
        input_tokens=0, output_tokens=0,
        decision_json={"point_assessments": assessments},
    )
    return [question, answer]


def probed_objective() -> PlanRuntimeObjective:
    return PlanRuntimeObjective(
        id="obj_01", source="project", priority="high", topic="RAG 可靠性",
        time_budget_sec=600, max_followups=2, context="",
        project_fact_ids=[], question_ids=[], observable_evidence=[], completion_rule="",
        probe_points=[
            ProbePoint(id="p1", description="检索问题定位"),
            ProbePoint(id="p2", description="质量验证"),
        ],
        switch_condition="", questioning_policy="dynamic.v1",
    )


def legacy_objective() -> PlanRuntimeObjective:
    return PlanRuntimeObjective(
        id="obj_02", source="question_bank", priority="low", topic="八股题",
        time_budget_sec=600, max_followups=0, context="",
        project_fact_ids=[], question_ids=[], observable_evidence=[], completion_rule="",
        probe_points=[], switch_condition="", questioning_policy="legacy",
    )


def stats_for(assessments: list[dict]) -> dict[str, int]:
    plan = runtime()
    plan.objectives = [probed_objective(), legacy_objective()]
    progress = SessionProgress(
        objectives=[
            ObjectiveProgress(id="obj_01", status="covered", asked=1, followups=0, cursor=0),
            ObjectiveProgress(id="obj_02", status="covered", asked=1, followups=0, cursor=1),
        ],
        followups_used=0, started_at=utc_now(),
    )
    question_id, answer_id = str(uuid4()), str(uuid4())
    filled = [
        {**item, "evidence": [
            {**quote, "turn_id": answer_id} for quote in item["evidence"]
        ]}
        for item in assessments
    ]
    return ReportService._report_stats(
        plan, progress, turn_pair(filled, question_id, answer_id), 600,
    )


def test_report_stats_count_evidence_not_progress_status() -> None:
    partial = stats_for([{
        "point_id": "p1", "status": "covered",
        "evidence": [{"quote": QUOTE_1}],
    }])
    # 两个目标运行时都是 covered，但 obj_01 缺 p2 的依据：只算 legacy 的 1 个。
    assert partial["objective_total"] == 2
    assert partial["objective_covered"] == 1

    complete = stats_for([
        {"point_id": "p1", "status": "covered", "evidence": [{"quote": QUOTE_1}]},
        {"point_id": "p2", "status": "covered", "evidence": [{"quote": QUOTE_2}]},
    ])
    assert complete["objective_covered"] == 2


def test_model_report_keeps_answer_tail_and_saved_analysis() -> None:
    question_id, answer_id = str(uuid4()), str(uuid4())
    prefix = "前半段说明。" * 300
    middle = "中段关键证据：失败请求会进入隔离队列，由补偿任务按原顺序重放。"
    suffix = "后半段结论。" * 300
    answer = prefix + middle + suffix
    turns = turn_pair([], question_id, answer_id)
    turns[1].text = answer
    analysis = InterviewAnalysisJob(
        turn_id=answer_id,
        status="ready",
        result_json={
            "schema_version": "turn_analysis.v1",
            "turn_id": answer_id,
            "knowledge_points": [{"topic": "失败重试", "coverage": "partial"}],
            "observations": [{
                "type": "strength",
                "topic": "失败重试",
                "statement": "说明了隔离队列和顺序重放补偿。",
                "confidence": 0.82,
                "evidence": [{"turn_id": answer_id, "quote": middle}],
            }],
            "technical_accuracy": {
                "label": "plausible_incomplete",
                "reason": "有重试顺序，但未说明幂等键。",
                "evidence": [],
            },
            "followup_suggestions": ["补充幂等键如何避免重复写入"],
            "warnings": [],
        },
    )
    rounds = ReportService._report_rounds(turns, analysis_jobs=[analysis])
    service = ReportService(SimpleNamespace(settings=settings()))
    mocked = AsyncMock(return_value=ReportDraft(overall="mixed", summary="保留首尾证据"))

    with patch.object(QwenModel, "generate", mocked):
        _, error = asyncio.run(service._model_report(runtime(), rounds, 600))

    assert error is None
    payload = json.loads(mocked.await_args.kwargs["messages"][1].content)
    round_payload = payload["rounds"][0]
    omitted = len(plain_text(answer)) - 1200
    assert round_payload["answer_truncated"] is True
    assert round_payload["omitted_chars"] == omitted
    assert round_payload["answer"].startswith(prefix[:600])
    assert round_payload["answer"].endswith(suffix[-600:])
    assert f"[中间省略 {omitted} 字，以下保留回答后半段]" in round_payload["answer"]
    assert middle not in round_payload["answer"]
    analysis_payload = round_payload["analysis"]
    assert analysis_payload["status"] == "ready"
    assert analysis_payload["result"]["observations"][0]["evidence"][0]["quote"] == middle
    assert analysis_payload["result"]["technical_accuracy"]["reason"] == "有重试顺序，但未说明幂等键。"


def test_report_rounds_do_not_truncate_short_answer() -> None:
    question_id, answer_id = str(uuid4()), str(uuid4())

    rounds = ReportService._report_rounds(turn_pair([], question_id, answer_id))

    assert rounds[0]["answer"] == plain_text(ANSWER)
    assert rounds[0]["answer_truncated"] is False
    assert rounds[0]["omitted_chars"] == 0
    assert rounds[0]["analysis"] == {"status": "missing"}


def test_report_analysis_distinguishes_unavailable_states() -> None:
    for status in ("pending", "running", "failed"):
        job = InterviewAnalysisJob(turn_id=str(uuid4()), status=status)
        assert ReportService._report_analysis(job) == {"status": status}

    no_result = InterviewAnalysisJob(turn_id=str(uuid4()), status="ready", result_json=None)
    invalid_result = InterviewAnalysisJob(
        turn_id=str(uuid4()), status="ready", result_json={"schema_version": "unknown"},
    )
    assert ReportService._report_analysis(no_result) == {"status": "unavailable"}
    assert ReportService._report_analysis(invalid_result) == {"status": "unavailable"}
