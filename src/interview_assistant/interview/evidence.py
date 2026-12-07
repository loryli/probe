"""从本场真实回答重建有界的目标证据账本，不调用模型、不写长期记忆。"""

from pydantic import ValidationError

from interview_assistant.interview.models import InterviewTurn
from interview_assistant.interview.schemas import ProbeAssessment
from interview_assistant.planner.schemas import PlanRuntimeObjective


def valid_assessments(
    objective: PlanRuntimeObjective,
    assessments: list[ProbeAssessment],
    turns: list[InterviewTurn],
    *, through_sequence: int,
) -> list[ProbeAssessment]:
    """只接受本目标、已保存候选人回答的逐字引用；开场与其他目标不能充数。"""
    answers = {
        str(turn.id): turn.text for turn in turns
        if turn.role == "candidate" and turn.objective_id == objective.id
        and turn.answers_turn_id and turn.sequence <= through_sequence
    }
    return _valid_assessments(objective, assessments, answers)


def _valid_assessments(
    objective: PlanRuntimeObjective, assessments: list[ProbeAssessment], answers: dict[str, str],
) -> list[ProbeAssessment]:
    points = {point.id for point in objective.probe_points}
    accepted: dict[str, ProbeAssessment] = {}
    for item in assessments:
        if item.point_id not in points:
            continue
        # 任意引用失配便排除整条判定，不把“部分依据有效”包装为完整达标证据。
        if all(quote.quote.strip() and quote.quote == quote.quote.strip()
               and quote.quote in answers.get(str(quote.turn_id), "")
               for quote in item.evidence):
            accepted[item.point_id] = item
    return list(accepted.values())


def evidence_ledger(
    objective: PlanRuntimeObjective, turns: list[InterviewTurn],
) -> list[ProbeAssessment]:
    """每个考察点只保留最近有效判定；后续 partial/uncertain 可撤销先前 covered。"""
    ledger: dict[str, ProbeAssessment] = {}
    answers: dict[str, str] = {}
    for turn in sorted(turns, key=lambda item: item.sequence):
        if turn.role != "candidate" or turn.objective_id != objective.id:
            continue
        # 只累计已经走到的真实回答，后续轮次和其他目标仍不能作为当前判定依据。
        if turn.answers_turn_id:
            answers[str(turn.id)] = turn.text
        if not turn.decision_json:
            continue
        raw = turn.decision_json.get("point_assessments", [])
        if not isinstance(raw, list):
            continue
        parsed = []
        for item in raw[:4]:
            try:
                parsed.append(ProbeAssessment.model_validate(item))
            except (ValidationError, TypeError):
                continue
        for item in _valid_assessments(objective, parsed, answers):
            ledger[item.point_id] = item
    return list(ledger.values())


def coverage_complete(objective: PlanRuntimeObjective, ledger: list[ProbeAssessment]) -> bool:
    required = {point.id for point in objective.probe_points if point.required}
    covered = {item.point_id for item in ledger if item.status == "covered"}
    return bool(required) and required <= covered


def objective_history(
    objective: PlanRuntimeObjective, turns: list[InterviewTurn], *, before_sequence: int,
) -> list[dict[str, object]]:
    """最近六组问答保留轮次 ID；更早的已核对引用由账本携带，不伪装为全文。"""
    questions = {turn.id: turn.text for turn in turns if turn.role == "interviewer"}
    answers = [turn for turn in turns if turn.role == "candidate"
               and turn.objective_id == objective.id and turn.sequence < before_sequence]
    return [{
        "turn_id": str(turn.id), "sequence": turn.sequence,
        "question": questions.get(turn.answers_turn_id, "")[:240],
        "answer": turn.text[:600], "answer_truncated": len(turn.text) > 600,
    } for turn in sorted(answers, key=lambda item: item.sequence)[-6:]]
