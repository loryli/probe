"""只读汇总计划与场次指标，供第四批「优化前后」对比使用。

用法：
    python tools/interview_metrics.py [--db data/interview.sqlite3] [--json]

不连接模型、不写数据库；失败计划单独计入样本量，不参与均值。
"""

import argparse
import json
import sqlite3
from collections import defaultdict
from statistics import mean
from pathlib import Path


def load(db: str) -> tuple[list[dict], list[dict]]:
    con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    plans = [dict(row) for row in con.execute(
        "select id, status, prompt_version, created_at, inputs_json, result_json"
        " from interview_plan where deleted_at is null order by created_at"
    )]
    sessions = [dict(row) for row in con.execute(
        "select id, plan_id, status, mode, progress_json, runtime_json, created_at"
        " from interview_session order by created_at"
    )]
    turns = [dict(row) for row in con.execute(
        "select id, session_id, sequence, role, objective_id, is_followup, text,"
        " answers_turn_id, decision_json, elapsed_ms"
        " from interview_turn order by session_id, sequence"
    )]
    con.close()
    by_session = defaultdict(list)
    for item in turns:
        by_session[item["session_id"]].append(item)
    for item in sessions:
        item["turns"] = by_session[item["id"]]
    return plans, sessions


def plan_metrics(plans: list[dict]) -> dict[str, dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in plans:
        if row["status"] == "failed":
            continue
        result = json.loads(row["result_json"] or "{}")
        objectives = result.get("objectives") or []
        if not objectives:
            continue
        groups[row["prompt_version"]].append({
            "objectives": len(objectives),
            "probes": sum(len(item.get("probe_points") or []) for item in objectives),
            "required": sum(
                1 for item in objectives for point in item.get("probe_points") or []
                if point.get("required", True)
            ),
            "dynamic": sum(item.get("questioning_policy") == "dynamic.v1" for item in objectives),
            "facts": sum(len(item.get("project_fact_ids") or []) for item in objectives),
            "questions": sum(len(item.get("question_ids") or []) for item in objectives),
            "budget": sum(item.get("time_budget_sec") or 0 for item in objectives),
        })
    return groups


def probed_objectives(plans: list[dict]) -> dict[tuple[str, str], bool]:
    """目标是否声明了考察点；题库 legacy 目标没有考察点，不参与引用完整性分母。"""
    mapping: dict[tuple[str, str], bool] = {}
    for row in plans:
        result = json.loads(row["result_json"] or "{}")
        for item in result.get("objectives") or []:
            mapping[(row["id"], item["id"])] = bool(item.get("probe_points"))
    return mapping


def evidence_complete(objective: dict, turns: list[dict]) -> bool:
    """按证据账本判定目标是否真的达标，口径与 `interview/evidence.py` 一致。

    运行时 `status=covered` 只表示该目标的问题问完了，不代表必填考察点
    都有本目标回答的逐字引用；这里逐轮重放判定，避免把推进当成达标。
    """
    points = {
        point["id"]: point.get("required", True)
        for point in objective.get("probe_points") or []
    }
    required = {point_id for point_id, needed in points.items() if needed}
    if not required:
        return False
    answers = {
        item["id"]: item["text"] for item in turns
        if item["role"] == "candidate" and item["objective_id"] == objective.get("id")
        and item["answers_turn_id"]
    }
    ledger: dict[str, str] = {}
    for turn in sorted(
        (item for item in turns
         if item["role"] == "candidate"
         and item["objective_id"] == objective.get("id")
         and item["decision_json"]),
        key=lambda item: item["sequence"],
    ):
        raw = (json.loads(turn["decision_json"]) or {}).get("point_assessments") or []
        accepted: dict[str, str] = {}
        for item in raw[:4]:
            if not isinstance(item, dict) or item.get("point_id") not in points:
                continue
            quotes = item.get("evidence") or []
            if not quotes:
                continue
            # 任一引用失配即整条排除，与落库校验保持同一严格度。
            if all(
                isinstance(quote, dict) and quote.get("quote")
                and quote["quote"] == quote["quote"].strip()
                and quote["quote"] in answers.get(quote.get("turn_id"), "")
                for quote in quotes
            ):
                accepted[item["point_id"]] = item.get("status") or ""
        ledger.update(accepted)
    return required <= {point_id for point_id, status in ledger.items() if status == "covered"}


def session_metrics(sessions: list[dict], plans: list[dict]) -> list[dict]:
    versions = {row["id"]: row["prompt_version"] for row in plans}
    probed = probed_objectives(plans)
    rows = []
    for session in sessions:
        turns = session["turns"]
        answers = [item for item in turns if item["role"] == "candidate"]
        asked = [item for item in turns if item["role"] == "interviewer"]
        decisions = [json.loads(item["decision_json"]) for item in answers if item["decision_json"]]
        progress = json.loads(session["progress_json"] or "{}")
        runtime = json.loads(session["runtime_json"] or "{}")
        expected = runtime.get("objectives") or []
        states = progress.get("objectives") or []
        normalized = ["".join(item["text"].split()).casefold() for item in asked]
        covered = [item for item in decisions if item.get("objective_status") == "covered"]
        covered_probed = [
            item for item in answers
            if item["decision_json"]
            and probed.get((session["plan_id"], item["objective_id"]), False)
            and json.loads(item["decision_json"]).get("objective_status") == "covered"
        ]
        with_quotes = [
            item for item in covered_probed
            if json.loads(item["decision_json"]).get("point_assessments")
            and all(
                point.get("evidence")
                for point in json.loads(item["decision_json"])["point_assessments"]
            )
        ]
        latencies = [item["elapsed_ms"] for item in answers if item["elapsed_ms"] is not None]
        evidenced = sum(1 for item in expected if evidence_complete(item, turns))
        # 无考察点的 legacy 目标只能按推进状态计，与产品展示口径一致。
        legacy = sum(
            1 for item in expected if not item.get("probe_points")
            and next((state.get("status") for state in states
                      if state.get("id") == item.get("id")), "") == "covered"
        )
        rows.append({
            "id": session["id"][:8],
            "status": session["status"],
            "mode": session["mode"],
            "version": versions.get(session["plan_id"], "?"),
            "turns": len(turns),
            "answers": len(answers),
            "followups": sum(1 for item in asked if item["is_followup"]),
            "objectives": f"{evidenced + legacy}/{len(expected)}" if expected else "-",
            "covered": len(covered),
            "quoted": (
                f"{len(with_quotes)}/{len(covered_probed)}" if covered_probed else "-"
            ),
            "gaps": sum("缺口" in (item.get("coverage_note") or "") for item in decisions),
            "duplicates": len(asked) - len(set(normalized)),
            "latency": f"{mean(latencies):.0f}" if latencies else "-",
        })
    return rows


def markdown(plans: list[dict], sessions: list[dict]) -> str:
    groups = plan_metrics(plans)
    failed = sum(1 for item in plans if item["status"] == "failed")
    lines = [
        "## 计划结构",
        "",
        "| 提示词版本 | 可用计划 | 平均目标 | 考察点/目标 | 必填点占比 | dynamic 目标 | 引用事实 | 引用题目 | 总预算(min) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for version in sorted(groups):
        rows = groups[version]
        probes = sum(item["probes"] for item in rows)
        required = sum(item["required"] for item in rows)
        objectives = sum(item["objectives"] for item in rows)
        dynamic = sum(item["dynamic"] for item in rows)
        lines.append(
            f"| {version} | {len(rows)} | {objectives / len(rows):.1f} | "
            f"{probes / objectives:.2f} | {(required / probes if probes else 0):.0%} | "
            f"{dynamic}/{objectives} | {sum(item['facts'] for item in rows) / len(rows):.1f} | "
            f"{sum(item['questions'] for item in rows) / len(rows):.1f} | "
            f"{sum(item['budget'] for item in rows) / len(rows) / 60:.0f} |"
        )
    lines += ["", f"失败计划：{failed} 份（不参与均值）。", "", "## 场次", ""]
    rows = session_metrics(sessions, plans)
    if not rows:
        lines.append("暂无场次样本。")
        return "\n".join(lines)
    lines += [
        "| 场次 | 状态 | 模式 | 计划版本 | 轮次 | 回答 | 追问 | 证据达标 | covered | 带引用 | 缺口说明 | 重复问 | 平均耗时(ms) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for item in rows:
        lines.append(
            f"| {item['id']} | {item['status']} | {item['mode']} | {item['version']} | "
            f"{item['turns']} | {item['answers']} | {item['followups']} | {item['objectives']} | "
            f"{item['covered']} | {item['quoted']} | {item['gaps']} | {item['duplicates']} | "
            f"{item['latency']} |"
        )
    lines += [
        "",
        "说明：`证据达标` 逐轮重放引用核对后统计必填点全部有逐字引用的目标，"
        "不再把运行时 `status=covered`（问题问完）当作达标；无考察点的 legacy 目标"
        "仍按推进状态计；`covered` 统计判定为完整的轮次；`带引用` 只看声明了考察点的目标，"
        "分母是这类目标被判定 covered 的次数，题库 legacy 目标不计入；"
        "`缺口说明` 统计 `coverage_note` 含「缺口」的轮次；`重复问` 为归一化后完全相同的面试官文本数。",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/interview.sqlite3")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    plans, sessions = load(args.db)
    if args.json:
        print(json.dumps({
            "plans": plan_metrics(plans),
            "sessions": session_metrics(sessions, plans),
        }, ensure_ascii=False, indent=2))
    else:
        print(markdown(plans, sessions))


if __name__ == "__main__":
    main()
