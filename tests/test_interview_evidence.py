"""目标证据账本：只接受真实回答中的逐字引用，并约束 covered 的最小证据。"""

from uuid import uuid4

from interview_assistant.interview.evidence import (
    coverage_complete,
    evidence_ledger,
    objective_history,
    valid_assessments,
)
from interview_assistant.interview.models import InterviewTurn
from interview_assistant.interview.schemas import ProbeAssessment, ProbeQuote
from interview_assistant.planner.schemas import PlanRuntimeObjective, ProbePoint

OBJECTIVE_ID = "obj_01"
ANSWER = "我们先用向量召回，再按业务规则重排，并用离线评估集核对召回率和准确率。"


def objective(*, required: tuple[str, ...] = ("p1", "p2")) -> PlanRuntimeObjective:
    return PlanRuntimeObjective(
        id=OBJECTIVE_ID,
        source="project",
        priority="high",
        topic="RAG 可靠性",
        time_budget_sec=600,
        max_followups=2,
        context="",
        project_fact_ids=[],
        question_ids=[],
        observable_evidence=[],
        completion_rule="",
        probe_points=[
            ProbePoint(id="p1", description="检索问题定位", required="p1" in required),
            ProbePoint(id="p2", description="质量验证", required="p2" in required),
            ProbePoint(id="p3", description="失败降级", required=False),
        ],
    )


def turn(
    sequence: int, role: str, text: str, *,
    objective_id: str | None = OBJECTIVE_ID,
    answers_turn_id: str | None = None,
    decision: dict | None = None,
) -> InterviewTurn:
    return InterviewTurn(
        id=str(uuid4()), session_id=str(uuid4()), sequence=sequence, role=role,
        objective_id=objective_id, text=text, answers_turn_id=answers_turn_id,
        is_followup=False, decision_json=decision,
    )


def assessment(point_id: str, status: str, turn_id: str, quote: str) -> ProbeAssessment:
    return ProbeAssessment(
        point_id=point_id, status=status,
        evidence=[ProbeQuote(turn_id=turn_id, quote=quote)],
    )


def test_valid_assessments_requires_saved_verbatim_answer():
    target = objective()
    question = turn(1, "interviewer", "请介绍检索方案")
    answer = turn(2, "candidate", ANSWER, answers_turn_id=question.id)
    other_question = turn(3, "interviewer", "另一个目标", objective_id="obj_02")
    other_answer = turn(4, "candidate", ANSWER, objective_id="obj_02",
                        answers_turn_id=other_question.id)
    future = turn(6, "candidate", ANSWER, answers_turn_id=question.id)
    turns = [question, answer, other_question, other_answer, future]

    accepted = valid_assessments(
        target,
        [
            assessment("p1", "covered", answer.id, "再按业务规则重排"),
            assessment("p2", "partial", other_answer.id, "用离线评估集核对召回率"),
            assessment("p1", "covered", future.id, "离线评估集核对召回率"),
            assessment("p9", "covered", answer.id, "离线评估集核对召回率"),
            # 一条判定里混入无效引用时整条排除，不把部分依据当成完整证据。
            ProbeAssessment(
                point_id="p2", status="covered",
                evidence=[
                    ProbeQuote(turn_id=answer.id, quote="离线评估集核对召回率"),
                    ProbeQuote(turn_id=other_answer.id, quote="离线评估集核对召回率"),
                ],
            ),
        ],
        turns,
        through_sequence=2,
    )

    assert [item.point_id for item in accepted] == ["p1"]
    assert accepted[0].evidence[0].quote == "再按业务规则重排"


def test_valid_assessments_rejects_padded_or_rewritten_quote():
    target = objective()
    question = turn(1, "interviewer", "请介绍检索方案")
    answer = turn(2, "candidate", ANSWER, answers_turn_id=question.id)

    accepted = valid_assessments(
        target,
        [
            assessment("p1", "covered", answer.id, " 再按业务规则重排 "),
            assessment("p2", "covered", answer.id, "再按业务规则重排并核对"),
        ],
        [question, answer],
        through_sequence=2,
    )

    assert accepted == []


def test_evidence_ledger_keeps_latest_assessment_per_point():
    target = objective()
    question = turn(1, "interviewer", "请介绍检索方案")
    first = turn(2, "candidate", ANSWER, answers_turn_id=question.id)
    first.decision_json = {
        "point_assessments": [
            {"point_id": "p1", "status": "covered",
             "evidence": [{"turn_id": first.id, "quote": "再按业务规则重排"}]},
            {"point_id": "p2", "status": "partial",
             "evidence": [{"turn_id": first.id, "quote": "离线评估集核对召回率"}]},
            {"point_id": "p3", "status": "uncertain",
             "evidence": [{"turn_id": first.id, "quote": "离线评估集核对召回率"}]},
            {"point_id": "p9", "status": "covered",
             "evidence": [{"turn_id": first.id, "quote": "离线评估集核对召回率"}]},
        ],
    }
    followup = turn(3, "interviewer", "那检索失败时怎么降级？")
    followup.is_followup = True
    answer = turn(4, "candidate", ANSWER, answers_turn_id=followup.id, decision={
        "point_assessments": [
            {"point_id": "p1", "status": "partial",
             "evidence": [{"turn_id": first.id, "quote": "离线评估集核对召回率"}]},
        ],
    })

    ledger = {item.point_id: item for item in evidence_ledger(
        target, [question, first, followup, answer],
    )}

    assert ledger["p1"].status == "partial"
    assert ledger["p2"].status == "partial"
    assert ledger["p3"].status == "uncertain"
    assert "p9" not in ledger


def test_evidence_ledger_skips_malformed_decisions():
    target = objective()
    question = turn(1, "interviewer", "请介绍检索方案")
    answer = turn(2, "candidate", ANSWER, answers_turn_id=question.id, decision={
        "point_assessments": [
            {"point_id": "p1", "status": "covered"},
            {"point_id": "p2", "status": "unknown",
             "evidence": [{"turn_id": str(uuid4()), "quote": "离线评估集核对召回率"}]},
            "not-a-dict",
        ],
    })

    assert evidence_ledger(target, [question, answer]) == []


def test_coverage_complete_requires_every_required_point():
    target = objective()
    turn_id = str(uuid4())

    complete = [
        assessment("p1", "covered", turn_id, "再按业务规则重排"),
        assessment("p2", "covered", turn_id, "离线评估集核对召回率"),
        assessment("p3", "partial", turn_id, "离线评估集核对召回率"),
    ]
    assert coverage_complete(target, complete) is True
    assert coverage_complete(target, complete[:1]) is False
    assert coverage_complete(target, []) is False
    # 没有必填点时不能把「空要求」当成已覆盖。
    optional_only = objective(required=())
    assert coverage_complete(optional_only, complete) is False


def test_objective_history_is_bounded_to_six_recent_answers_of_target():
    target = objective()
    turns = []
    for index in range(8):
        question = turn(index * 2 + 1, "interviewer", f"问题 {index}")
        turns.append(question)
        turns.append(turn(
            index * 2 + 2, "candidate", f"回答 {index} " + "细节" * 10,
            answers_turn_id=question.id,
        ))
    turns.append(turn(20, "candidate", "别的问题", objective_id="obj_02",
                      answers_turn_id=turns[0].id))

    history = objective_history(target, turns, before_sequence=17)

    assert [item["sequence"] for item in history] == [6, 8, 10, 12, 14, 16]
    assert history[-1]["question"] == "问题 7"
    assert history[-1]["answer_truncated"] is False
    turns[-2].text = "长" * 700
    assert objective_history(target, turns, before_sequence=17)[-1]["answer_truncated"] is True
    assert len(objective_history(target, turns, before_sequence=17)[-1]["answer"]) == 600
