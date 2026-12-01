"""现场参赛登记：记录选手实际参加的场次，供旧名称录分唯一定位场次归属。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ParticipationService(BaseModuleService):
    MODULE = "participation"
    ENTITY = "现场参赛记录"
    OPERATION_TERM = "确认参赛"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "参赛方", "赛项", "场次编号", "组别", "检录时间", "登记编号",
        "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["参赛方", "赛项"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认参赛": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        participant = (values.get("参赛方") or "").strip()
        if participant:
            athletes = store.cross_read("athlete")
            if not any(
                (a.get("姓名") or "").strip() == participant for a in athletes
            ):
                return f"参赛方「{participant}」不存在"
        event_name = (values.get("赛项") or "").strip()
        if event_name:
            events = store.cross_read("sport_event")
            if not any(e.get("项目名称") == event_name for e in events):
                return f"赛项「{event_name}」不存在"
        slot_ref = (values.get("场次编号") or "").strip()
        if slot_ref:
            slots = store.cross_read("match_slot")
            if not any(
                str(s.get("id")) == slot_ref
                or (s.get("场次编号") or "").strip() == slot_ref
                for s in slots
            ):
                return f"场次「{slot_ref}」不存在"
        return None
