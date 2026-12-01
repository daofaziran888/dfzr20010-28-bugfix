"""业务逻辑测试：赛项→场次→成绩→排名链、场地/裁判冲突检测、申诉→成绩变更、运动员校验。"""
from __future__ import annotations

import importlib
import os
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def fresh_store(tmp_path):
    """为每个测试创建独立的临时数据库。"""
    db_path = str(tmp_path / "test.sqlite3")

    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        import app.services.base
        import app.services

        names = [
            "athlete", "award", "certificate", "contingency", "equipment",
            "legacy", "match_slot", "media_broadcast", "participation",
            "protest", "ranking", "referee", "score_entry", "sport_event",
            "summary", "team_roster", "timeline", "venue_plan", "volunteer",
        ]
        for n in names:
            importlib.reload(importlib.import_module(f"app.services.{n}"))
        importlib.reload(importlib.import_module("app.services"))

        yield mod_store.store


class TestSportEventChain:

    def test_01_create_event_with_venue_check(self, fresh_store):
        from app.services.sport_event import SportEventService
        svc = SportEventService()

        entry, missing = svc.create_entry({
            "项目名称": "女子100米",
            "组别分类": "成年组",
            "场地需求": "不存在的场地",
        })
        assert entry is None
        assert "不存在的场地" in missing[0]

        entry, missing = svc.create_entry({
            "项目名称": "女子100米",
            "组别分类": "成年组",
            "场地需求": "主体育场",
        })
        assert entry is not None
        assert missing == []
        assert entry["项目名称"] == "女子100米"

    def test_02_register_event_invalid_referee_count(self, fresh_store):
        """测试 2：登记赛项时裁判人数格式无效。"""
        from app.services.sport_event import SportEventService
        svc = SportEventService()

        entry, missing = svc.create_entry({
            "项目名称": "男子200米",
            "组别分类": "成年组",
            "场地需求": "主体育场",
            "裁判人数": "零",
        })
        assert entry is None
        assert "不是有效数字" in missing[0]

        entry2, missing2 = svc.create_entry({
            "项目名称": "男子200米",
            "组别分类": "成年组",
            "场地需求": "主体育场",
            "裁判人数": "3",
        })
        assert entry2 is not None
        assert missing2 == []

    def test_03_match_slot_venue_conflict(self, fresh_store):
        """测试 3：场次编排 - 同场地同时段冲突检测。"""
        from app.services.match_slot import MatchSlotService
        from app.store import store

        # 先确认裁判：创建新裁判确保可执裁时段匹配
        with store.edit("referee"):
            referees = store.rows("referee")
            new_id = max((int(r.get("id", 0)) for r in referees), default=0) + 1
            referees.append({
                "id": new_id, "status": "已确认", "pending": False, "abnormal": False,
                "裁判姓名": "何裁判", "执裁项目": "男子100米",
                "资格等级": "国家级", "可执裁时段": "2026-09-05",
                "登记编号": f"REFE-{new_id:04d}", "负责人": "测试",
                "生效版本": "v1.0", "备注说明": "测试裁判",
            })

        svc = MatchSlotService()
        entry, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-05",
            "对阵双方": "E组 vs F组",
            "场地名称": "主体育场",
            "裁判安排": "何裁判",
        })
        assert entry is not None
        result, msg = svc.run_action(entry["id"], "发布赛程")
        assert result is not None, msg
        assert result["status"] == "已确认"

        # 同一时段同一场地重复编排 - 应失败
        entry2, missing = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-05",
            "对阵双方": "G组 vs H组",
            "场地名称": "主体育场",
        })
        assert entry2 is None
        assert "已被场次" in missing[0]

    def test_04_match_slot_referee_conflict(self, fresh_store):
        """测试 4：场次编排 - 裁判同时段冲突检测。"""
        from app.services.match_slot import MatchSlotService
        svc = MatchSlotService()

        # 孙裁判可执裁时段 2026-09-02
        entry, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "A组 vs B组",
            "场地名称": "主体育场",
            "裁判安排": "孙裁判",
        })
        assert entry is not None
        result, msg = svc.run_action(entry["id"], "发布赛程")
        assert result is not None, msg
        assert result["status"] == "已确认"

        entry2, _ = svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "C组 vs D组",
            "场地名称": "田径场沙坑",
            "裁判安排": "孙裁判",
        })
        assert entry2 is not None
        result2, msg2 = svc.run_action(entry2["id"], "发布赛程")
        assert result2 is None
        assert "裁判冲突" in msg2

    def test_05_score_entry_triggers_ranking(self, fresh_store):
        """测试 5：成绩录入后自动触发排名重算。"""
        from app.services.match_slot import MatchSlotService
        from app.services.score_entry import ScoreEntryService
        from app.store import store

        match_svc = MatchSlotService()
        match, _ = match_svc.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-02",
            "对阵双方": "排名测试",
            "场地名称": "田径场沙坑",
            "裁判安排": "孙裁判",
        })
        assert match is not None
        mr, msg = match_svc.run_action(match["id"], "发布赛程")
        assert mr is not None, msg

        # 检查种子成绩
        rankings_before = store.cross_read("ranking")
        before_count = len([r for r in rankings_before
                            if (r.get("计算依据") or "").strip() == "男子100米"
                            and r.get("status") == "已确认"])

        score_svc = ScoreEntryService()
        s1, _ = score_svc.create_entry({
            "对应场次": "男子100米",
            "参赛方": "王飞人",
            "得分": "9.85",
        })
        assert s1 is not None
        r1, m1 = score_svc.run_action(s1["id"], "录入成绩")
        assert r1 is not None, m1

        s2, _ = score_svc.create_entry({
            "对应场次": "男子100米",
            "参赛方": "李快跑",
            "得分": "10.05",
        })
        assert s2 is not None
        r2, m2 = score_svc.run_action(s2["id"], "录入成绩")
        assert r2 is not None, m2

        # 验证排名已生成（新录入的两条有排名值）
        rankings = store.cross_read("ranking")
        rfe = [r for r in rankings
               if (r.get("计算依据") or "").strip() == "男子100米"
               and r.get("status") == "已确认"]
        assert len(rfe) >= 2, f"期望至少 2 条排名，实际 {len(rfe)} 条"
        # 验证每个排名记录有当前排名值
        for r in rfe:
            assert (r.get("当前排名") or "").strip() != ""
        # 验证 seed 排名和 new 排名存在
        assert any((rr.get("排名规则") or "").strip() == "王飞人" for rr in rfe)
        assert any((rr.get("排名规则") or "").strip() == "李快跑" for rr in rfe)
        # 新录入的两条应该有连续排名

    def test_06_athlete_team_roster_check(self, fresh_store):
        from app.services.athlete import AthleteService
        svc = AthleteService()

        entry, missing = svc.create_entry({
            "姓名": "张三",
            "所属队伍": "广州队",
            "参赛号码": "ATH-301",
            "报名项目": "男子100米",
        })
        assert entry is None
        assert "名册尚未审核" in missing[0]

        entry, missing = svc.create_entry({
            "姓名": "张三",
            "所属队伍": "北京队",
            "参赛号码": "ATH-301",
            "报名项目": "男子100米",
        })
        assert entry is not None
        assert missing == []

    def test_07_athlete_duplicate_bib(self, fresh_store):
        from app.services.athlete import AthleteService
        svc = AthleteService()

        entry, missing = svc.create_entry({
            "姓名": "李四",
            "所属队伍": "北京队",
            "参赛号码": "ATH-101",
            "报名项目": "男子100米",
        })
        assert entry is None
        assert "已被运动员" in missing[0]

    def test_08_athlete_event_not_confirmed(self, fresh_store):
        from app.services.athlete import AthleteService
        svc = AthleteService()

        entry, missing = svc.create_entry({
            "姓名": "王五",
            "所属队伍": "北京队",
            "参赛号码": "ATH-500",
            "报名项目": "男子铅球",
        })
        assert entry is None
        assert "尚未确认" in missing[0]

    def test_09_protest_freeze_scores(self, fresh_store):
        """测试 9：申诉成立后冻结成绩。创建时传入仲裁结果。"""
        from app.services.match_slot import MatchSlotService
        from app.services.protest import ProtestService
        from app.store import store

        ms = MatchSlotService()
        m, _ = ms.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-01",
            "对阵双方": "申诉测试组",
            "场地名称": "主体育场",
            "裁判安排": "周裁判",
        })
        assert m is not None
        mr, _ = ms.run_action(m["id"], "发布赛程")
        assert mr is not None

        svc = ProtestService()
        # 创建时直接传入仲裁结果，因为 LIST_FIELDS 包含"仲裁结果"
        entry, _ = svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "对手违例",
            "仲裁结果": "申诉成立，成绩无效",
        })
        assert entry is not None
        result, msg = svc.run_action(entry["id"], "仲裁申诉")
        assert result is not None, msg

        scores = store.cross_read("score_entry")
        frozen = [s for s in scores if s.get("frozen_by_protest") == str(entry["id"])]
        assert len(frozen) > 0
        for s in frozen:
            assert s["status"] == "已撤回"
            assert s["abnormal"] is True

    def test_10_protest_dismiss_unfreeze(self, fresh_store):
        """测试 10：申诉驳回后解冻成绩。创建时设置仲裁结果。"""
        from app.services.match_slot import MatchSlotService
        from app.services.protest import ProtestService
        from app.store import store

        ms = MatchSlotService()
        m, _ = ms.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-01",
            "对阵双方": "解冻测试组",
            "场地名称": "主体育场",
            "裁判安排": "周裁判",
        })
        assert m is not None
        mr, _ = ms.run_action(m["id"], "发布赛程")
        assert mr is not None

        svc = ProtestService()

        e1, _ = svc.create_entry({
            "申诉方": "上海队",
            "争议场次": "男子100米",
            "申诉理由": "计时器误差",
            "仲裁结果": "申诉成立，成绩无效",
        })
        assert e1 is not None
        svc.run_action(e1["id"], "仲裁申诉")

        e2, _ = svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "申诉复核",
            "仲裁结果": "申诉驳回，维持原判",
        })
        assert e2 is not None
        result, msg = svc.run_action(e2["id"], "仲裁申诉")
        assert result is not None, msg

        scores = store.cross_read("score_entry")
        frozen_by_2 = [s for s in scores if s.get("frozen_by_protest") == str(e2["id"])]
        assert len(frozen_by_2) == 0

    def test_11_referee_event_qualification_check(self, fresh_store):
        from app.services.referee import RefereeService
        svc = RefereeService()

        entry, missing = svc.create_entry({
            "裁判姓名": "刘裁判",
            "执裁项目": "男子100米",
            "资格等级": "国家级",
            "可执裁时段": "2026-09-01",
        })
        assert entry is not None
        assert missing == []

        entry2, missing2 = svc.create_entry({
            "裁判姓名": "马裁判",
            "执裁项目": "不存在的赛项",
            "资格等级": "一级",
        })
        assert entry2 is None
        assert "不存在" in missing2[0]

    def test_12_ranking_calculation_integration(self, fresh_store):
        from app.store import store
        result = store.recalculate_ranking(1)
        assert result["ok"] is True
        stats = result["data"]
        assert stats["event_name"] == "男子100米"
        rankings = stats["rankings"]
        if len(rankings) >= 2:
            assert rankings[0]["rank"] == 1
            assert rankings[1]["rank"] == 2

    def test_13_store_count_athletes_by_team(self, fresh_store):
        from app.store import store
        assert store.count_athletes_by_team(1) >= 2
        assert store.count_athletes_by_team(999) == 0

    def test_14_store_find_slots_by_time(self, fresh_store):
        from app.store import store
        assert len(store.find_slots_by_time(None, "2026-09-01")) >= 1
        assert store.find_slots_by_time(None, "") == []

    def test_15_store_get_scores_for_match(self, fresh_store):
        from app.store import store
        scores = store.get_scores_for_match(1)
        assert len(scores) >= 2
        for s in scores:
            assert s["status"] == "已确认"
            assert (s.get("对应场次") or "").strip() == "男子100米"

    def test_16_protest_affects_match_slot_status(self, fresh_store):
        """测试 16：申诉成立后对应场次状态废档。"""
        from app.services.match_slot import MatchSlotService
        from app.services.protest import ProtestService
        from app.store import store

        ms = MatchSlotService()
        match, _ = ms.create_entry({
            "所属赛项": "男子100米",
            "比赛时间": "2026-09-01",
            "对阵双方": "决赛组",
            "场地名称": "主体育场",
            "裁判安排": "周裁判",
        })
        assert match is not None
        mr, msg = ms.run_action(match["id"], "发布赛程")
        assert mr is not None, msg
        assert mr["status"] == "已确认"

        ps = ProtestService()
        protest, _ = ps.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "裁判判罚争议",
            "仲裁结果": "申诉成立，改判重赛",
        })
        assert protest is not None
        ps.run_action(protest["id"], "仲裁申诉")

        # 从数据库重新读取场次状态
        slot = store.find("match_slot", match["id"])
        assert slot is not None
        assert slot.get("status") == "已撤回"
        assert slot.get("abnormal") is True

class TestSlotAttributionAndReceipts:
    """场次归属校验：数字编号严格定位、名称录入按现场记录唯一判定。"""

    def _confirm(self, values):
        from app.services.score_entry import ScoreEntryService
        svc = ScoreEntryService()
        entry, missing = svc.create_entry(values)
        assert entry is not None, missing
        result, message = svc.run_action(entry["id"], "录入成绩")
        return svc, entry, result, message

    def test_17_numeric_reference_uses_slot_event_only(self, fresh_store):
        """数字编号只能使用该场实际所属赛项和已公布组别。"""
        from app.store import store
        with store.edit("match_slot"):
            slots = store.rows("match_slot")
            slots.append({
                "id": 9, "status": "已确认", "pending": False, "abnormal": False,
                "所属赛项": "女子跳远", "比赛时间": "2026-09-03 09:00",
                "对阵双方": "各选手独立参赛", "组别": "第二组",
                "场地名称": "田径场沙坑", "登记编号": "MATC-0009",
                "负责人": "测试", "生效版本": "v1.0", "备注说明": "第二组跳远",
            })
        svc, entry, result, message = self._confirm(
            {"场次编号": "9", "参赛方": "赵跳跃", "得分": "6.80",
             "对应场次": "女子跳远"}
        )
        assert result is not None, message
        # 名称路径按「同名赛项的登记依据」判定，但数字编号必须只认场次 9。
        assert entry["归属场次"] == "9"
        assert entry["赛项"] == "女子跳远"
        assert entry["组别"] == "第二组"
        assert entry["录入方式"] == "场次编号"

    def test_18_numeric_reference_does_not_fall_back_to_name(self, fresh_store):
        """场次 9 属于女子跳远，即使填了男子100米也不能按同名赛项归入 100 米组。"""
        from app.store import store
        with store.edit("match_slot"):
            store.rows("match_slot").append({
                "id": 9, "status": "已确认", "pending": False, "abnormal": False,
                "所属赛项": "女子跳远", "比赛时间": "2026-09-03 09:00",
                "对阵双方": "各选手独立参赛", "组别": "第二组",
                "场地名称": "田径场沙坑", "登记编号": "MATC-0009",
                "负责人": "测试", "生效版本": "v1.0", "备注说明": "第二组跳远",
            })
        from app.services.score_entry import ScoreEntryService
        svc = ScoreEntryService()
        entry, missing = svc.create_entry({
            "对应场次": "9", "参赛方": "王飞人", "得分": "9.70",
            "备注说明": "误填同名赛项",
        })
        assert entry is not None, missing
        assert entry["赛项"] == "女子跳远"
        assert entry["组别"] == "第二组"
        # 王飞人报名的是男子100米，不能借同名场次混入跳远组。
        result, message = svc.run_action(entry["id"], "录入成绩")
        assert result is None
        assert "不匹配" in message

    def test_19_legacy_name_uses_participation_evidence(self, fresh_store):
        """旧名称录入：现场登记可证明只参加第一组，即可唯一定位。"""
        from app.store import store
        # 预赛第二组由另一位选手参加，与王飞人无关。
        with store.edit("participation"):
            store.rows("participation").append({
                "id": 9, "status": "已确认", "pending": False, "abnormal": False,
                "参赛方": "赵跳跃", "赛项": "男子100米", "场次编号": "3",
                "组别": "第二组", "登记编号": "PART-0009",
                "负责人": "测试", "生效版本": "v1.0", "备注说明": "第二组检录",
            })
        svc, entry, result, message = self._confirm({
            "对应场次": "男子100米", "参赛方": "王飞人", "得分": "9.86",
        })
        assert result is not None, message
        assert entry["归属场次"] == "1"
        assert entry["组别"] == "第一组"
        assert "现场参赛记录" in entry["归属依据"]

        # 名称录入已定案后，仍可查到原始输入和当时的判定依据。
        assert entry["原始输入"] == "男子100米"
        assert entry["录入方式"] == "名称"
        assert entry["场次编号"] == "1"

    def test_20_same_completion_not_ranked_twice(self, fresh_store):
        """名称与编号两条确认路径落到同一完赛记录，只入榜一次。"""
        from app.store import store
        svc, first, result, message = self._confirm({
            "对应场次": "1", "参赛方": "王飞人", "得分": "9.81",
        })
        assert result is not None, message
        _, second, result2, message2 = self._confirm({
            "对应场次": "男子100米", "参赛方": "王飞人", "得分": "9.81",
        })
        assert result2 is not None, message2
        rankings = [
            r for r in store.cross_read("ranking")
            if r.get("计算依据") == "男子100米"
            and r.get("排名规则") == "王飞人"
        ]
        assert len(rankings) == 1
        assert rankings[0]["组别"] == "第一组"
        assert first["归属场次"] == second["归属场次"] == "1"

    def test_21_correction_pending_blocks_award_and_full_ranking_allows_it(self, fresh_store):
        """9.81 完整原榜与 9.79 更正的颁奖交接判断。"""
        from app.services.score_entry import ScoreEntryService
        from app.services.award import AwardService
        from app.store import store

        svc, original, result, message = self._confirm({
            "对应场次": "1", "参赛方": "王飞人", "得分": "9.81",
        })
        assert result is not None, message

        svc_correction = ScoreEntryService()
        correction, missing = svc_correction.create_entry({
            "对应场次": "男子100米", "参赛方": "王飞人", "得分": "9.79",
        })
        assert correction is not None, missing
        sent, sent_message = svc_correction.run_action(correction["id"], "更正成绩")
        assert sent is not None, sent_message

        award_svc = AwardService()
        blocked, blocked_message = award_svc.run_action(1, "申请交接")
        assert blocked is None
        assert "尚未取得录分回执" in blocked_message

        # 更正核定后才可交接。
        confirmed, confirmed_message = svc_correction.run_action(correction["id"], "录入成绩")
        assert confirmed is not None, confirmed_message
        allowed, allowed_message = award_svc.run_action(1, "申请交接")
        assert allowed is not None, allowed_message
        assert allowed["可交接"] is True

        ranks = sorted(
            (r["当前排名"], r["排名规则"], r["录分回执"], r["备注说明"])
            for r in store.cross_read("ranking")
            if r.get("计算依据") == "男子100米"
        )
        assert [rule for _, rule, _, _ in ranks].count("王飞人") == 1
        # 更正核定后按 9.79 入榜，而不是仍用 9.81。
        wang = next(row for row in ranks if row[1] == "王飞人")
        assert f"SCOR-{correction['id']:04d}" == wang[2]
        assert "9.79" in wang[3]

    def test_22_two_groups_same_day_legacy_record_stays_unresolved(self, fresh_store):
        """同一选手当日跑了两组，旧名称录入无法唯一定位，不能入任何一组。"""
        from app.store import store
        with store.edit("participation"):
            store.rows("participation").append({
                "id": 9, "status": "已确认", "pending": False, "abnormal": False,
                "参赛方": "王飞人", "赛项": "男子100米", "场次编号": "3",
                "组别": "第二组", "登记编号": "PART-0009",
                "负责人": "测试", "生效版本": "v1.0", "备注说明": "同日上午第二组",
            })
        svc, entry, result, message = self._confirm({
            "对应场次": "男子100米", "参赛方": "王飞人", "得分": "9.78",
        })
        assert result is not None, message
        assert entry["待归属"] is True
        assert entry["归属场次"] == ""
        assert entry["定案状态"] == "无法唯一分配"
        assert "多个场次" in entry["归属依据"]

        rankings = [
            r for r in store.cross_read("ranking")
            if r.get("计算依据") == "男子100米"
            and r.get("排名规则") == "王飞人"
        ]
        assert all(r.get("当前排名") != "1" or r.get("组别") != "第二组" for r in rankings)
        assert not any(r.get("组别") == "第二组" for r in rankings)

    def test_23_unresolved_record_keeps_evidence_and_does_not_leak(self, fresh_store):
        """无法唯一分配的旧录分保留接续依据，且不渗入错误的一组。"""
        from app.scoring import award_readiness, resolution_from_entry
        from app.store import store

        svc, entry, result, message = self._confirm({
            "对应场次": "男子100米", "参赛方": "李快跑", "得分": "10.11",
            "备注说明": "旧客户端未提供现场记录",
        })
        assert result is not None, message
        # 李快跑只在第一组有现场记录，故可唯一定位；构造真正无法判定的情况。
        resolution = resolution_from_entry(entry)
        assert resolution["resolved"] is True
        assert resolution["group"] == "第一组"

        # 删除现场记录后，已确认成绩本身仍是完赛凭据；去掉凭据才真正无法判定。
        with store.edit("participation"):
            rows = store.rows("participation")
            rows[:] = [r for r in rows if r.get("参赛方") != "李快跑"]
        with store.edit("score_entry"):
            for row in store.rows("score_entry"):
                if row.get("参赛方") == "李快跑":
                    row["status"] = "已撤回"
        from app.services.score_entry import ScoreEntryService
        svc2 = ScoreEntryService()
        pending_entry, missing = svc2.create_entry({
            "对应场次": "男子100米", "参赛方": "李快跑", "得分": "10.12",
        })
        assert pending_entry is not None, missing
        confirmed, confirmed_message = svc2.run_action(pending_entry["id"], "录入成绩")
        assert confirmed is not None, confirmed_message
        assert pending_entry["待归属"] is True
        assert "缺少可核对的现场参赛记录" in pending_entry["归属依据"]

        award = store.find("award", 1)
        readiness = award_readiness(award)
        # 无法唯一分配的旧录分让本组名次交接保持阻断，并保留接续依据。
        assert readiness["ready"] is False
        assert "无法唯一分配" in readiness["reason"]
        assert [row["id"] for row in readiness["unresolved"]] == [pending_entry["id"]]
        # 未定案的名称录入不能进入第二组排名。
        second_group = [
            r for r in store.cross_read("ranking")
            if r.get("组别") == "第二组"
        ]
        assert second_group == []


class TestSlotScopedSideEffects:

    def test_24_confirm_is_idempotent_for_duplicate_paths(self, fresh_store):
        """重复确认同一记录不会产生第二条回执或第二名次。"""
        from app.store import store
        from app.services.score_entry import ScoreEntryService
        svc = ScoreEntryService()
        entry, _ = svc.create_entry({
            "对应场次": "1", "参赛方": "王飞人", "得分": "9.81",
        })
        svc.run_action(entry["id"], "录入成绩")
        before = len([
            r for r in store.cross_read("ranking")
            if r.get("计算依据") == "男子100米"
            and r.get("排名规则") == "王飞人"
        ])
        svc.run_action(entry["id"], "录入成绩")
        after = len([
            r for r in store.cross_read("ranking")
            if r.get("计算依据") == "男子100米"
            and r.get("排名规则") == "王飞人"
        ])
        assert before == after == 1

    def test_25_protest_numeric_slot_only_freezes_that_slot(self, fresh_store):
        """按场次编号申诉只冻结该场，不波及同赛项的另一预赛场。"""
        from app.store import store
        from app.services.protest import ProtestService

        target = [
            s for s in store.cross_read("score_entry")
            if s.get("场次编号") == "3"
        ]
        assert target == []  # 第二组尚无成绩
        ps = ProtestService()
        protest, missing = ps.create_entry({
            "申诉方": "北京队", "争议场次": "3",
            "申诉理由": "第二组计时争议", "仲裁结果": "申诉成立，成绩无效",
        })
        assert protest is not None, missing
        result, message = ps.run_action(protest["id"], "仲裁申诉")
        assert result is not None, message

        slots = {s["id"]: s["status"] for s in store.cross_read("match_slot")}
        assert slots[3] == "已撤回"
        assert slots[1] == "已确认"
        # 第一组的成绩不应被冻结。
        first_scores = [
            s for s in store.cross_read("score_entry")
            if s.get("归属场次") == "1"
        ]
        assert first_scores
        assert all(s.get("frozen_by_protest") is None for s in first_scores)

    def test_26_award_blocked_after_issuance_started(self, fresh_store):
        """颁奖申请已开始核发后，赛务不能再变更名次交接。"""
        from app.store import store
        from app.services.award import AwardService

        with store.edit("award"):
            award = store.find("award", 1)
            award["核发状态"] = "已核发"
        svc = AwardService()
        result, message = svc.run_action(1, "申请交接")
        assert result is None
        assert "不能再变更" in message or "已开始核发" in message

    def test_27_ranking_consumes_receipts_not_raw_text(self, fresh_store):
        """排名按回执的组别重算，而不是按「对应场次」原始文字。"""
        from app.store import store
        from app.services.score_entry import ScoreEntryService
        from app.services.ranking import RankingService

        svc = ScoreEntryService()
        for values in (
            {"对应场次": "3", "参赛方": "王飞人", "得分": "9.90"},
            {"对应场次": "1", "参赛方": "王飞人", "得分": "9.95"},
            {"对应场次": "1", "参赛方": "李快跑", "得分": "10.00"},
        ):
            entry, missing = svc.create_entry(values)
            assert entry is not None, missing
            confirmed, message = svc.run_action(entry["id"], "录入成绩")
            assert confirmed is not None, message

        RankingService().recalculate("男子100米")
        rankings = [
            r for r in store.cross_read("ranking")
            if r.get("计算依据") == "男子100米"
        ]
        by_group: dict[str, list[str]] = {}
        for row in rankings:
            by_group.setdefault(row["组别"], []).append(row["排名规则"])
        assert by_group["第一组"] == ["王飞人", "李快跑"]
        assert by_group["第二组"] == ["王飞人"]
        # 径赛按计时升序：9.95 快于 10.00，9.90 是第二组第一。
        first_group = [
            r for r in rankings if r["组别"] == "第一组"
        ]
        assert [(r["排名规则"], r["当前排名"]) for r in first_group] == [
            ("王飞人", "1"), ("李快跑", "2"),
        ]
        assert all((r.get("录分回执") or "").startswith("SCOR-") for r in rankings)


class TestAwardHandoff:

    def test_28_award_object_must_match_group_rank(self, fresh_store):
        """奖项颁发对象与该组别名次不一致时不得交接名次。"""
        from app.store import store
        from app.services.score_entry import ScoreEntryService
        from app.services.award import AwardService

        svc = ScoreEntryService()
        entry, _ = svc.create_entry({
            "对应场次": "1", "参赛方": "王飞人", "得分": "10.50",
        })
        svc.run_action(entry["id"], "录入成绩")

        award = store.find("award", 1)
        award["颁发对象"] = "王飞人"
        result, message = AwardService().run_action(1, "申请交接")
        assert result is None
        assert "不一致" in message

        with store.edit("award"):
            store.find("award", 1)["颁发对象"] = "待定"
        result, message = AwardService().run_action(1, "申请交接")
        assert result is not None, message
        assert store.find("award", 1)["颁发对象"] == "李快跑"

    def test_29_award_keeps_unresolved_legacy_record_visible(self, fresh_store):
        """无法唯一分配的旧录分仍在交接依据中可见，不会静默渗入。"""
        from app.store import store
        from app.services.score_entry import ScoreEntryService
        from app.services.award import AwardService

        with store.edit("participation"):
            store.rows("participation").append({
                "id": 50, "status": "已确认", "pending": False, "abnormal": False,
                "参赛方": "王飞人", "赛项": "男子100米", "场次编号": "3",
                "组别": "第二组", "登记编号": "PART-0050",
                "负责人": "测试", "生效版本": "v1.0", "备注说明": "当日两组",
            })
        svc = ScoreEntryService()
        entry, missing = svc.create_entry({
            "对应场次": "男子100米", "参赛方": "王飞人", "得分": "9.72",
        })
        assert entry is not None, missing
        assert entry["待归属"] is True

        result, message = AwardService().run_action(1, "申请交接")
        assert result is None
        assert "无法唯一分配" in message
        # 该旧录分未进入任何组别的排名。
        assert not any(
            r.get("组别") == "第二组" for r in store.cross_read("ranking")
        )
