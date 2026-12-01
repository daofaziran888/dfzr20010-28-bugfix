"""奖项设置领域服务：按录分处理状态决定该组别能否交接有效名次。

颁奖申请只要尚未开始核发，赛务就可以依据排名端的录分确认回执判断现在是否
可以把这一组的有效名次交给奖项设置；一旦进入核发则冻结名次交接。
"""
from __future__ import annotations

from typing import Any

from app import scoring
from app.services.base import BaseModuleService


class AwardService(BaseModuleService):
    MODULE = "award"
    ENTITY = "奖项"
    OPERATION_TERM = "确认奖项"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "奖项名称", "奖励类别", "颁发对象", "颁奖顺序", "登记编号", "负责人",
        "生效版本", "备注说明", "赛项", "组别", "可交接", "交接依据",
    ]
    REQUIRED_FIELDS = ["奖项名称", "奖励类别", "颁发对象"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认奖项": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "核发名次": "已确认",
        "申请交接": "待确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action in ("确认奖项", "核发名次", "申请交接"):
            if entry.get("核发状态") == "已核发" and action != "核发名次":
                return "颁奖申请已开始核发，名次不能再变更"
            readiness = scoring.award_readiness(entry)
            if not readiness.get("ready"):
                return readiness.get("reason") or "该组别暂无可交接的有效名次"
            if action in ("核发名次", "申请交接"):
                rank = self._award_rank(entry)
                top = next(
                    (r for r in readiness.get("rankings") or []
                     if scoring.text(r.get("当前排名")) == (rank or "1")),
                    None,
                )
                if top is None:
                    return (
                        f"奖项「{scoring.first(entry, '奖项名称')}」在该组别暂无对应名次，"
                        "无法交接"
                    )
                if not (entry.get("颁发对象") or "").strip() in ("", "待定"):
                    expected = scoring.first(top, "排名规则")
                    if entry.get("颁发对象") != expected:
                        return (
                            f"奖项颁发对象「{entry.get('颁发对象')}」与该组别名次不一致，"
                            f"第{rank or '1'}名应为「{expected}」，请先更正奖项"
                        )
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        if action in ("确认奖项", "核发名次", "申请交接"):
            readiness = scoring.award_readiness(entry)
            entry["赛项"] = readiness.get("event", "")
            entry["组别"] = readiness.get("group", "")
            entry["可交接"] = bool(readiness.get("ready"))
            entry["交接依据"] = readiness.get("reason", "")
            if action == "核发名次":
                entry["核发状态"] = "已核发"
            rankings = readiness.get("rankings") or []
            rank = self._award_rank(entry) or "1"
            top = next(
                (r for r in rankings if scoring.text(r.get("当前排名")) == rank), None
            )
            if action in ("核发名次", "申请交接") and top:
                entry["颁发对象"] = scoring.first(top, "排名规则")

    @staticmethod
    def _award_rank(award: dict[str, Any]) -> str:
        name = scoring.first(award, "奖项名称")
        for rank, keyword in (("1", "冠军"), ("2", "亚军"), ("3", "季军")):
            if keyword in name:
                return rank
        return ""
