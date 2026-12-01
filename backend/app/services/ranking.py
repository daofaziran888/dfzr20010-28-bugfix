"""排名计算领域服务：按录分确认回执重算准确组别，并控制名次交接。

排名端不再按「对应场次」的原始文字匹配，而是消费成绩记录的录分确认回执：
只接受场次归属唯一、赛项与组别准确且场次已公布的回执；名称与编号两条确认
路径落到同一真实完赛时只入榜一次。
"""
from __future__ import annotations

from typing import Any

from app import scoring
from app.services.base import BaseModuleService
from app.store import store


class RankingService(BaseModuleService):
    MODULE = "ranking"
    ENTITY = "排名结果"
    OPERATION_TERM = "确认排名"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "计算依据", "排名规则", "当前排名", "计算时间", "登记编号", "负责人",
        "生效版本", "备注说明", "组别", "场次编号", "录分回执",
    ]
    REQUIRED_FIELDS = ["计算依据", "排名规则", "当前排名"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认排名": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "确认排名":
            event_name = (entry.get("计算依据") or "").strip()
            event = self._find_event(event_name)
            if event is None:
                return f"计算依据「{event_name}」对应的赛项不存在"
            receipts = scoring.consumable_entries(event_name, store.cross_read("score_entry"))
            if not receipts:
                return f"赛项「{event_name}」暂无已确认的录分回执，无法生成排名"
            group = scoring.first(entry, "组别")
            pending = scoring.pending_for_group(event_name, group)
            if pending:
                ids = "、".join(str(row.get("id")) for row in pending)
                return (
                    f"赛项「{event_name}」{(f'组别「{group}」' if group else '')}"
                    f"仍有未取得录分回执的成绩记录（{ids}），须完成核定后再确认排名"
                )
            unresolved = scoring.unresolved_for_event(event_name, group)
            if unresolved:
                ids = "、".join(str(row.get("id")) for row in unresolved)
                return (
                    f"赛项「{event_name}」{(f'组别「{group}」' if group else '')}"
                    f"仍有无法唯一分配的旧录分（{ids}），须先接续核对"
                )
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        if action == "确认排名":
            event_name = (entry.get("计算依据") or "").strip()
            # 当前动作已在 ranking 事务内，直接改本事务中的排名表，避免嵌套事务覆盖。
            rankings = store.rows("ranking")
            self._write_rankings(event_name, rankings)
            refreshed = next(
                (
                    row for row in rankings
                    if int(row.get("id", 0)) == int(entry_id)
                ),
                None,
            )
            if refreshed is not None:
                entry.clear()
                entry.update(refreshed)
            self._notify_awards(entry)

    # ------------------------------------------------------------------ 重算
    def _write_rankings(
        self, event_name: str, rankings: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """在给定排名表上按录分回执重算，原地更新并返回入榜成绩。"""
        event_name = (event_name or "").strip()
        if not event_name:
            return []
        rows = store.rows("score_entry")
        receipts = scoring.consumable_entries(event_name, rows)
        ranked = scoring.ranked_with_group_positions(receipts, event_name)

        if not ranked and not any(
            scoring.first(row, "赛项") == event_name for row in rows
        ):
            return []

        rankings[:] = [
            r for r in rankings
            if (r.get("计算依据") or "").strip() != event_name
        ]
        for row, position in ranked:
            new_id = max((int(r.get("id", 0)) for r in rankings), default=0) + 1
            rankings.append({
                "id": new_id,
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "计算依据": event_name,
                "排名规则": scoring.first(row, "参赛方"),
                "当前排名": str(position),
                "计算时间": "录分确认回执重算",
                "登记编号": f"RANK-{new_id:04d}",
                "负责人": "系统自动",
                "生效版本": "v1.0",
                "组别": scoring.first(row, "组别"),
                "场次编号": scoring.first(row, "归属场次"),
                "录分回执": scoring.first(row, "回执编号"),
                "备注说明": (
                    f"消费录分回执 {scoring.first(row, '回执编号')}；"
                    f"组别={scoring.first(row, '组别') or '未标注'}；"
                    f"得分={scoring.first(row, '得分')}"
                ),
            })
        return [row for row, _ in ranked]

    def recalculate(self, event_name: str) -> list[dict[str, Any]]:
        """用录分确认回执重算准确组别，同一条完赛记录只入榜一次。"""
        with store.edit("ranking"):
            return self._write_rankings(event_name, store.rows("ranking"))

    # ------------------------------------------------------------------ 奖项
    def _notify_awards(self, entry: dict[str, Any]) -> None:
        """排名确认后，把可分配的名次通知到对应组别的奖项设置。"""
        event_name = (entry.get("计算依据") or "").strip()
        participant = (entry.get("排名规则") or "").strip()
        rank_str = (entry.get("当前排名") or "").strip()
        group = scoring.first(entry, "组别")
        if not (event_name and rank_str):
            return
        with store.edit("award"):
            awards = store.rows("award")
            for award in awards:
                award_event, award_group = scoring.award_target(award)
                if award_event != event_name:
                    continue
                if (group and award_group
                        and scoring.normalise_group(award_group)
                        != scoring.normalise_group(group)):
                    continue
                readiness = scoring.award_readiness(award)
                if not readiness.get("ready"):
                    award["可交接"] = False
                    award["交接依据"] = readiness.get("reason", "")
                    continue
                matched_rank = self._award_rank(award)
                if matched_rank and matched_rank != rank_str:
                    continue
                if (award.get("颁发对象") or "").strip() in ("", "待定"):
                    award["颁发对象"] = participant
                    award["pending"] = True
                award["可交接"] = True
                award["交接依据"] = readiness.get("reason", "")

    @staticmethod
    def _award_rank(award: dict[str, Any]) -> str:
        name = scoring.first(award, "奖项名称")
        for rank, keyword in (("1", "冠军"), ("2", "亚军"), ("3", "季军")):
            if keyword in name:
                return rank
        return ""

    @staticmethod
    def _find_event(event_name: str) -> dict[str, Any] | None:
        return next(
            (e for e in store.cross_read("sport_event")
             if e.get("项目名称") == event_name),
            None,
        )
