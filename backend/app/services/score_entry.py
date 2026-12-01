"""成绩录入领域服务：按场次归属校验成绩，并触发正确组别的排名重算。

录分记录既支持新客户端的正式场次编号，也兼容旧客户端只填赛项名称。
名称无法唯一定位时保留原始输入与判定依据，但不进入任何组别的排名；
确认后生成录分回执，排名端只消费赛项、组别准确且已公布的已确认回执。
"""
from __future__ import annotations

from typing import Any

from app import scoring
from app.services.base import BaseModuleService
from app.store import store


class ScoreEntryService(BaseModuleService):
    MODULE = "score_entry"
    ENTITY = "成绩记录"
    OPERATION_TERM = "录入成绩"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "对应场次", "参赛方", "得分", "排名", "登记编号", "负责人", "生效版本",
        "备注说明", "场次编号", "赛项", "组别", "原始输入", "录入方式",
        "定案状态", "归属依据",
    ]
    REQUIRED_FIELDS = ["对应场次", "参赛方", "得分"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "录入成绩": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "更正成绩": "待确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------ 创建
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = dict(values)
        explicit = scoring.first(values, "场次编号")
        if explicit:
            # 新客户端提供正式场次编号时，编号是唯一权威引用。
            values["对应场次"] = explicit
        elif not scoring.first(values, "对应场次"):
            values["对应场次"] = ""
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry["原始输入"] = explicit or scoring.first(entry, "对应场次")
        self._refresh_resolution(entry)
        return entry, []

    def _refresh_resolution(self, entry: dict[str, Any]) -> dict[str, Any]:
        """重新解析并写回场次归属字段。原始输入决定解释方式。"""
        original = scoring.first(entry, "原始输入") or scoring.first(entry, "对应场次")
        entry["原始输入"] = original
        resolution = scoring.resolve_reference(
            original,
            participant=scoring.first(entry, "参赛方"),
            event_hint=scoring.first(entry, "赛项"),
            exclude_score_id=entry.get("id"),
        )
        scoring.apply_resolution(entry, resolution)
        entry["归属状态"] = (
            "已归属"
            if resolution.get("resolved")
            else "无法唯一分配"
            if resolution.get("unresolved")
            else "待定案"
        )
        return resolution

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        reference = scoring.first(values, "对应场次")
        if reference:
            resolution = scoring.resolve_reference(
                reference,
                participant=scoring.first(values, "参赛方"),
                explicit_number=scoring.first(values, "场次编号"),
            )
            if resolution.get("kind") == "error":
                return resolution.get("reason") or f"对应场次「{reference}」不存在"

        participant = scoring.first(values, "参赛方")
        if participant:
            athletes = store.cross_read("athlete")
            athlete_match = next(
                (a for a in athletes
                 if (a.get("姓名") or "").strip() == participant
                 and a.get("status") == "已确认"),
                None
            )
            if athlete_match is None:
                return f"参赛方「{participant}」不存在或尚未确认"

        score = scoring.first(values, "得分")
        if score:
            try:
                float(score)
            except ValueError:
                return f"得分「{score}」不是有效数字"

        return None

    # ------------------------------------------------------------------ 动作
    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action in ("录入成绩", "提交确认", "更正成绩"):
            if entry.get("frozen_by_protest"):
                return f"成绩记录已被申诉「{entry.get('frozen_by_protest')}」冻结，无法修改"

            # 每次确认都按当前场次资料重新解析，避免沿用过期归属。
            resolution = self._refresh_resolution(entry)

            if resolution.get("kind") == "error":
                return resolution.get("reason") or "对应场次不存在"

            if resolution.get("resolved") and action == "录入成绩":
                slot = resolution.get("slot") or {}
                if not scoring.slot_published(slot):
                    return (
                        f"对应场次「{scoring.first(entry, '对应场次')}」"
                        f"（{scoring.slot_label(slot)}）尚未公布，无法确认成绩"
                    )

            if resolution.get("resolved"):
                event_name = resolution.get("event") or ""
                participant = scoring.first(entry, "参赛方")
                if participant and event_name:
                    athlete_event = scoring.athlete_event(participant)
                    if athlete_event and athlete_event != event_name:
                        return (
                            f"运动员「{participant}」报名项目为「{athlete_event}」，"
                            f"与场次{scoring.slot_label(resolution.get('slot'))}"
                            f"所属赛项「{event_name}」不匹配"
                        )

        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        if action == "录入成绩":
            self._issue_receipt(entry)
            event_name = scoring.first(entry, "赛项")
            if event_name:
                self._trigger_ranking_recalc(event_name)
        elif action == "更正成绩":
            entry["更正状态"] = "待核定"
            entry["更正说明"] = "更正已送达，尚未取得录分确认回执"

    def _issue_receipt(self, entry: dict[str, Any]) -> None:
        """确认后生成录分回执，标记实际消费的赛项与组别。"""
        resolved = bool(entry.get("归属场次")) and entry.get("定案状态") == "已定案"
        entry["回执状态"] = "已出具" if resolved else "无有效归属"
        entry["回执编号"] = scoring.first(entry, "登记编号") or f"SCOR-{entry.get('id', 0):04d}"
        entry["回执赛项"] = scoring.first(entry, "赛项")
        entry["回执组别"] = scoring.first(entry, "组别")
        entry["回执场次"] = scoring.first(entry, "归属场次")
        entry["回执得分"] = scoring.first(entry, "得分")
        entry["ranking_consumable"] = bool(
            resolved and entry.get("已公布") and entry.get("status") == "已确认"
        )

    # ------------------------------------------------------------------ 排名
    def _trigger_ranking_recalc(self, event_name: str) -> None:
        """按场次归属后的真实赛项和组别重算排名，名称与编号回执不会重复入榜。"""
        rows = store.rows("score_entry")
        entries = scoring.consumable_entries(event_name, rows)
        if not entries and not any(
            scoring.first(r, "赛项") == event_name for r in rows
        ):
            return

        ranked = scoring.ranked_with_group_positions(entries, event_name)

        with store.edit("ranking"):
            rankings = store.rows("ranking")
            rankings[:] = [
                r for r in rankings
                if (r.get("计算依据") or "").strip() != event_name.strip()
            ]
            for row, position in ranked:
                group = scoring.first(row, "组别")
                slot_id = scoring.first(row, "归属场次")
                new_id = max((int(r.get("id", 0)) for r in rankings), default=0) + 1
                rankings.append({
                    "id": new_id,
                    "status": "已确认",
                    "pending": False,
                    "abnormal": False,
                    "计算依据": event_name,
                    "排名规则": scoring.first(row, "参赛方"),
                    "当前排名": str(position),
                    "计算时间": "录分回执触发",
                    "登记编号": f"RANK-{new_id:04d}",
                    "负责人": "系统自动",
                    "生效版本": "v1.0",
                    "组别": group,
                    "场次编号": slot_id,
                    "录分回执": scoring.first(row, "回执编号"),
                    "备注说明": (
                        f"按录分回执 {scoring.first(row, '回执编号')} 计算，"
                        f"组别={group or '未标注'}，得分={scoring.first(row, '得分')}"
                    ),
                })

        for row, position in ranked:
            row["排名"] = str(position)
