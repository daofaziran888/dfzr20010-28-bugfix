"""场次归属解析。

成绩记录里的「对应场次」同时承载两种客户端写法：

* 新客户端：正式场次编号（数字编号 / 场次编号 / 登记编号），必须严格按场次定位，
  只能使用该场实际所属赛项和已经公布的组别，绝不能退化成按同名赛项匹配。
* 旧客户端：只填赛项名称。名称本身不能区分同一赛项下的多个预赛场，必须借助
  现场参赛登记（participation）或场次名单唯一判定；无法唯一判定时保留原始输入
  和判定依据，但不得归入任何一组。
"""
from __future__ import annotations

import re
from typing import Any

from app.store import store

_NUMERIC = re.compile(r"^(?:#\s*)?(\d+)$")
_SLOT_NUMERIC = re.compile(r"^(?:场次|第)?\s*#?\s*(\d+)\s*(?:场)?$")
_GROUP_TOKEN = re.compile(r"第\s*([0-9零一二三四五六七八九十百]+)\s*[场组]")
_GROUP_SUFFIX = re.compile(r"([A-Za-z0-9零一二三四五六七八九十]+)\s*组")

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def text(value: Any) -> str:
    return str(value or "").strip()


def first(row: dict[str, Any] | None, *keys: str) -> str:
    if not row:
        return ""
    for key in keys:
        value = text(row.get(key))
        if value:
            return value
    return ""


def normalise_group(value: Any) -> str:
    """组别归一：把「第1组」「第一组」「1组」都收敛到同一个键。"""
    raw = text(value)
    if not raw:
        return ""
    match = re.fullmatch(r"第?\s*([0-9零一二三四五六七八九十百两]+)\s*[组场]", raw)
    if match:
        number = _cn_to_int(match.group(1))
        if number is not None:
            return f"第{number}组"
    return raw


def _cn_to_int(token: str) -> int | None:
    token = text(token)
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if "十" in token:
        left, _, right = token.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    total = 0
    for char in token:
        if char not in _CN_DIGITS:
            return None
        total = total * 10 + _CN_DIGITS[char]
    return total


def parse_group_label(value: Any) -> str:
    """从「预赛第一场」「女子第一组」「A组」等文字中提取组别。"""
    source = text(value)
    if not source:
        return ""
    match = _GROUP_TOKEN.search(source)
    if match:
        number = _cn_to_int(match.group(1))
        if number is not None:
            return f"第{number}组"
        return f"第{match.group(1)}组"
    match = _GROUP_SUFFIX.search(source)
    if match:
        return f"{match.group(1)}组"
    return ""


def slot_event(slot: dict[str, Any] | None) -> str:
    return first(slot, "所属赛项", "赛项", "项目名称")


def slot_group(slot: dict[str, Any] | None) -> str:
    explicit = first(slot, "组别", "分组", "小组", "组别分类")
    if explicit:
        return explicit
    for key in ("场次名称", "名称", "备注说明"):
        parsed = parse_group_label(slot.get(key) if slot else "")
        if parsed:
            return parsed
    return ""


def slot_number(slot: dict[str, Any] | None) -> str:
    return text((slot or {}).get("id")) or first(slot, "场次编号")


def slot_published(slot: dict[str, Any] | None) -> bool:
    return bool(slot) and slot.get("status") == "已确认"


def slot_label(slot: dict[str, Any] | None) -> str:
    if not slot:
        return ""
    number = slot_number(slot)
    event = slot_event(slot)
    group = slot_group(slot)
    details = [part for part in (event, group) if part]
    if not details:
        return f"场次 {number}" if number else "未命名场次"
    if not number:
        return "（".join([details[0], "，".join(details[1:]) + "）"]) if len(details) > 1 else details[0]
    return f"场次 {number}（{'，'.join(details)}）"


def _numeric_value(reference: str) -> int | None:
    source = text(reference)
    match = _NUMERIC.fullmatch(source) or _SLOT_NUMERIC.fullmatch(source)
    if not match:
        return None
    return int(match.group(1))


def is_numeric_reference(reference: Any) -> bool:
    return _numeric_value(reference) is not None


def _module_rows(module: str) -> list[dict[str, Any]]:
    """读取当前事务中的最新数据；没有事务时退化为普通只读查询。"""
    return store.read_current(module)


def _dedupe_slots(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result = []
    for slot in slots:
        key = text(slot.get("id"))
        if key in seen:
            continue
        seen.add(key)
        result.append(slot)
    return result


def slots_for_number(reference: Any) -> list[dict[str, Any]]:
    """按正式场次编号定位场次，不做任何赛项名称回退。"""
    source = text(reference)
    number = _numeric_value(source)
    slots = _module_rows("match_slot")
    matches: list[dict[str, Any]] = []
    if number is not None:
        for slot in slots:
            identifiers = {
                text(slot.get("id")),
                text(slot.get("id")).lstrip("0"),
            }
            number_field = text(slot.get("场次编号"))
            if number_field.isdigit():
                identifiers.add(str(int(number_field)))
            if str(number) in identifiers:
                matches.append(slot)
    else:
        for slot in slots:
            if source in {text(slot.get("场次编号")), text(slot.get("登记编号"))}:
                matches.append(slot)
    return _dedupe_slots(matches)


def _athlete_event(participant: str) -> str:
    if not participant:
        return ""
    athletes = _module_rows("athlete")
    athlete = next(
        (a for a in athletes if text(a.get("姓名")) == participant), None
    )
    return first(athlete, "报名项目") if athlete else ""


def _slot_from_loose_reference(
    reference: str, event: str = "", group: str = ""
) -> list[dict[str, Any]]:
    """解析现场登记里的场次引用（编号、场次名称或赛项+组别）。"""
    source = text(reference)
    if not source:
        return []
    if is_numeric_reference(source):
        return slots_for_number(source)
    exact = [
        slot for slot in _module_rows("match_slot")
        if source in {
            text(slot.get("场次编号")),
            text(slot.get("登记编号")),
            text(slot.get("场次名称")),
            text(slot.get("对阵双方")),
        }
    ]
    if exact:
        return _dedupe_slots(exact)
    # 现场登记可能只写赛项名称，此时用登记的组别再过滤一次。
    if event:
        candidates = [
            slot for slot in _module_rows("match_slot")
            if slot_event(slot) == event
        ]
        if group:
            candidates = [
                slot for slot in candidates
                if normalise_group(slot_group(slot)) == normalise_group(group)
            ]
        if len(candidates) == 1:
            return candidates
    return []


def _roster_names(slot: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for key in ("参赛名单", "参赛选手", "运动员名单", "选手名单", "现场登记"):
        value = slot.get(key)
        if not value:
            continue
        if isinstance(value, (list, tuple, set)):
            names.update(text(item) for item in value if text(item))
            continue
        names.update(
            item for item in re.split(r"[、,，;；/|\s]+", text(value)) if item
        )
    return names


def participant_slots(
    participant: str, event: str = "", exclude_score_id: Any = None
) -> list[dict[str, Any]]:
    """汇总能证明选手实际参加某场次的现场登记证据。"""
    participant = text(participant)
    if not participant:
        return []
    hits: list[dict[str, Any]] = []

    def add_from(record: dict[str, Any], name_keys: tuple[str, ...],
                 event_keys: tuple[str, ...], ref_keys: tuple[str, ...]) -> None:
        name = first(record, *name_keys)
        if not name or name != participant:
            return
        record_event = first(record, *event_keys)
        if event and record_event and record_event != event:
            return
        reference = first(record, *ref_keys)
        group = first(record, "组别", "分组")
        for slot in _slot_from_loose_reference(
            reference, event=record_event or event, group=group
        ):
            if event and slot_event(slot) != event:
                continue
            hits.append(slot)

    for record in _module_rows("participation"):
        if text(record.get("status")) == "已撤回":
            continue
        add_from(
            record,
            ("参赛方", "选手", "姓名", "运动员"),
            ("赛项", "所属赛项"),
            ("场次编号", "场次", "对应场次", "归属场次"),
        )

    for record in _module_rows("athlete"):
        if text(record.get("status")) == "已撤回":
            continue
        add_from(
            record,
            ("姓名",),
            ("赛项", "所属赛项", "报名项目"),
            ("实际参赛场次", "实际参加场次", "参赛场次", "场次编号", "现场场次"),
        )

    for record in _module_rows("match_slot"):
        if text(record.get("status")) == "已撤回":
            continue
        if event and slot_event(record) != event:
            continue
        if participant in _roster_names(record):
            hits.append(record)

    # 已确认的成绩记录本身也能证明该选手在该场次完赛，便于更正旧录分。
    for record in _module_rows("score_entry"):
        if text(record.get("status")) != "已确认":
            continue
        if exclude_score_id is not None and text(record.get("id")) == text(exclude_score_id):
            continue
        if first(record, "参赛方") != participant:
            continue
        if event and first(record, "赛项") != event:
            continue
        slot_id = first(record, "归属场次", "场次编号")
        if not slot_id:
            continue
        for slot in slots_for_number(slot_id):
            if event and slot_event(slot) != event:
                continue
            hits.append(slot)

    return _dedupe_slots(hits)


def _resolution(
    *,
    resolved: bool,
    kind: str,
    original: str,
    event: str = "",
    group: str = "",
    slot: dict[str, Any] | None = None,
    evidence: str = "",
    reason: str = "",
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "ok": kind != "error",
        "resolved": resolved,
        "unresolved": not resolved and kind != "error",
        "kind": kind,
        "original": original,
        "slot": slot,
        "slot_id": text(slot.get("id")) if slot else "",
        "event": event or (slot_event(slot) if slot else ""),
        "group": group or (slot_group(slot) if slot else ""),
        "published": slot_published(slot) if slot else False,
        "evidence": evidence,
        "reason": reason,
        "candidates": candidates or [],
    }


def _error(original: str, reason: str) -> dict[str, Any]:
    return _resolution(
        resolved=False, kind="error", original=original, reason=reason
    )


def resolve_reference(
    reference: Any,
    participant: str = "",
    explicit_number: Any = "",
    event_hint: str = "",
    exclude_score_id: Any = None,
) -> dict[str, Any]:
    """把登记值解析成唯一场次；数字编号严格按编号解释。"""
    original = text(reference)
    explicit = text(explicit_number)
    slots = _module_rows("match_slot")

    if explicit:
        matches = slots_for_number(explicit)
        if not matches:
            return _error(original, f"场次编号「{explicit}」不存在")
        if len(matches) > 1:
            labels = "、".join(f"场次 {slot.get('id')}" for slot in matches)
            return _resolution(
                resolved=False, kind="ambiguous", original=original,
                reason=f"场次编号「{explicit}」对应多个场次（{labels}），无法唯一定位",
                candidates=matches,
            )
        slot = matches[0]
        return _resolution(
            resolved=True, kind="场次编号", original=original, slot=slot,
            evidence=(
                f"按场次编号「{explicit}」定位到{slot_label(slot)}；"
                f"采用该场实际赛项「{slot_event(slot)}」"
                + (f"和已公布组别「{slot_group(slot)}」" if slot_group(slot) else "")
            ),
        )

    if is_numeric_reference(original):
        matches = slots_for_number(original)
        if not matches:
            return _error(original, f"场次编号「{original}」不存在")
        if len(matches) > 1:
            labels = "、".join(f"场次 {slot.get('id')}" for slot in matches)
            return _resolution(
                resolved=False, kind="ambiguous", original=original,
                reason=f"场次编号「{original}」对应多个场次（{labels}），无法唯一定位",
                candidates=matches,
            )
        slot = matches[0]
        return _resolution(
            resolved=True, kind="场次编号", original=original, slot=slot,
            evidence=(
                f"按正式场次编号「{original}」定位到{slot_label(slot)}；"
                f"采用该场实际赛项「{slot_event(slot)}」"
                + (f"和已公布组别「{slot_group(slot)}」" if slot_group(slot) else "")
            ),
        )

    # 非数字编号：可能是正式登记编号、场次名称或对阵双方。
    exact = [
        slot for slot in slots
        if original in {
            text(slot.get("场次编号")),
            text(slot.get("登记编号")),
            text(slot.get("场次名称")),
        }
    ]
    if exact:
        if len(exact) > 1:
            return _resolution(
                resolved=False, kind="ambiguous", original=original,
                reason=f"场次引用「{original}」对应多个场次，无法唯一定位",
                candidates=exact,
            )
        slot = exact[0]
        return _resolution(
            resolved=True, kind="场次编号", original=original, slot=slot,
            evidence=(
                f"按场次登记编号「{original}」定位到{slot_label(slot)}；"
                f"采用该场实际赛项「{slot_event(slot)}」"
            ),
        )

    event = original
    event_rows = [
        row for row in _module_rows("sport_event")
        if text(row.get("项目名称")) == event
    ]
    if not event_rows and event_hint:
        event = event_hint
        event_rows = [
            row for row in _module_rows("sport_event")
            if text(row.get("项目名称")) == event
        ]
    if not event_rows:
        # 旧客户端也可能填写对阵双方。
        pair_matches = [
            slot for slot in slots if text(slot.get("对阵双方")) == original
        ]
        if len(pair_matches) == 1:
            slot = pair_matches[0]
            return _resolution(
                resolved=True, kind="名称", original=original, slot=slot,
                evidence=f"按对阵双方「{original}」唯一定位到{slot_label(slot)}",
            )
        if len(pair_matches) > 1:
            return _resolution(
                resolved=False, kind="ambiguous", original=original,
                reason=f"对阵双方「{original}」对应多个场次，无法唯一定位",
                candidates=pair_matches,
            )
        return _error(original, f"对应场次「{original}」不存在")

    event_slots = [slot for slot in slots if slot_event(slot) == event]
    if not event_slots:
        return _error(original, f"对应场次「{original}」尚未编排任何场次")

    published = [slot for slot in event_slots if slot_published(slot)]
    if len(published) == 1:
        slot = published[0]
        return _resolution(
            resolved=True, kind="名称", original=original, slot=slot,
            evidence=(
                f"赛项「{event}」仅有一个已公布场次（{slot_label(slot)}），"
                "可将名称录入唯一归属"
            ),
        )

    if len(published) == 0:
        if len(event_slots) == 1:
            slot = event_slots[0]
            return _resolution(
                resolved=True, kind="名称", original=original, slot=slot,
                evidence=(
                    f"赛项「{event}」仅编排一个场次（{slot_label(slot)}），"
                    "但该场次尚未公布"
                ),
            )
        candidates = "、".join(slot_label(slot) for slot in event_slots)
        return _resolution(
            resolved=False, kind="legacy", original=original, event=event,
            reason=(
                f"赛项「{event}」有多个场次（{candidates}）且均未公布，"
                "名称录入无法唯一判定"
            ),
            candidates=event_slots,
        )

    # 多个已公布场次：只能依靠现场参赛记录唯一定位。
    evidence_slots = participant_slots(
        participant, event, exclude_score_id=exclude_score_id
    )
    evidence_slots = [slot for slot in evidence_slots if slot_published(slot)]
    if len(evidence_slots) == 1:
        slot = evidence_slots[0]
        return _resolution(
            resolved=True, kind="名称", original=original, slot=slot,
            evidence=(
                f"赛项「{event}」有多个已公布场次；现场参赛记录显示"
                f"「{participant}」仅参加{slot_label(slot)}"
            ),
        )
    if len(evidence_slots) > 1:
        labels = "、".join(slot_label(slot) for slot in evidence_slots)
        return _resolution(
            resolved=False, kind="ambiguous", original=original, event=event,
            reason=(
                f"现场参赛记录显示「{participant}」当日参加了多个场次（{labels}），"
                "名称录入无法唯一定位"
            ),
            candidates=evidence_slots,
        )
    candidates = "、".join(slot_label(slot) for slot in published)
    return _resolution(
        resolved=False, kind="legacy", original=original, event=event,
        reason=(
            f"赛项「{event}」有多个已公布场次（{candidates}），"
            "缺少可核对的现场参赛记录，名称录入无法唯一分配"
        ),
        candidates=published,
    )


def resolution_from_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """解析一条成绩记录；已定案记录优先使用当时保存的归属。"""
    raw = first(entry, "原始输入") or first(entry, "对应场次")
    participant = first(entry, "参赛方")
    explicit = raw if is_numeric_reference(raw) else ""

    stored_slot_id = first(entry, "归属场次", "场次编号")
    if stored_slot_id and text(entry.get("定案状态")) in ("已定案", "已确认"):
        matches = slots_for_number(stored_slot_id)
        if len(matches) == 1:
            slot = matches[0]
            return _resolution(
                resolved=True, kind="已定案", original=raw, slot=slot,
                evidence=first(entry, "归属依据"),
            )

    return resolve_reference(
        raw,
        participant=participant,
        explicit_number=explicit,
        event_hint=first(entry, "赛项"),
        exclude_score_id=entry.get("id"),
    )


def apply_resolution(entry: dict[str, Any], resolution: dict[str, Any]) -> None:
    """把解析结果写入成绩记录，保留原始输入和判定依据。"""
    entry["原始输入"] = resolution.get("original") or first(entry, "对应场次")
    entry["录入方式"] = (
        "场次编号" if resolution.get("kind") == "场次编号" else "名称"
    )
    if resolution.get("resolved") and resolution.get("slot"):
        slot = resolution["slot"]
        entry["场次编号"] = text(slot.get("id"))
        entry["归属场次"] = text(slot.get("id"))
        entry["赛项"] = slot_event(slot)
        entry["组别"] = slot_group(slot)
        entry["已公布"] = slot_published(slot)
        entry["定案状态"] = "已定案"
        entry["待归属"] = False
        entry["归属依据"] = resolution.get("evidence", "")
    else:
        entry["场次编号"] = ""
        entry["归属场次"] = ""
        entry["赛项"] = resolution.get("event") or first(entry, "赛项")
        entry["组别"] = ""
        entry["已公布"] = False
        entry["定案状态"] = (
            "无法唯一分配" if resolution.get("unresolved") else "待定案"
        )
        entry["待归属"] = bool(resolution.get("unresolved"))
        entry["归属依据"] = resolution.get("reason", "")


def completion_key(
    event: str, group: str, participant: str, slot_id: Any = ""
) -> str:
    """同一真实完赛记录的唯一键：赛项 + 组别 + 场次 + 选手。"""
    return "|".join(
        [
            text(event),
            normalise_group(group),
            text(participant),
            text(slot_id),
        ]
    )


def athlete_event(participant: str) -> str:
    return _athlete_event(participant)


_FIELD_EVENTS = (
    "跳远", "跳高", "铅球", "铁饼", "标枪", "链球", "三级跳",
    "撑杆跳", "举重",
)


def is_reverse(event_name: str) -> bool:
    """田赛按成绩降序（越大越好）；径赛/计时项目按升序（越小越好）。"""
    return any(keyword in text(event_name) for keyword in _FIELD_EVENTS)


def group_sort(value: Any) -> tuple[str, int, str]:
    """组别排序键：先按名称，再按提取出的组号。"""
    group = normalise_group(value)
    parsed = parse_group_label(group)
    number = _cn_to_int(parsed[1:-1]) if parsed.startswith("第") else None
    return (group, 0 if number is None else number, group)


# --------------------------------------------------------------------- 回执消费
def is_consumable(row: dict[str, Any] | None) -> bool:
    """排名端可消费的录分回执：已确认、归属唯一，且该场组别当前已公布。"""
    if not row:
        return False
    if row.get("status") != "已确认":
        return False
    if row.get("待归属"):
        return False
    slot_id = first(row, "归属场次", "场次编号")
    if not slot_id:
        return False
    matches = slots_for_number(slot_id)
    if len(matches) != 1 or not slot_published(matches[0]):
        return False
    return row.get("定案状态") == "已定案" or bool(row.get("回执状态") == "已出具")


def consumable_entries(
    event_name: str, rows: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    source = rows if rows is not None else _module_rows("score_entry")
    return [
        row for row in source
        if is_consumable(row) and first(row, "赛项") == text(event_name)
    ]


def dedupe_completions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一真实完赛记录只保留一条：优先保留更正后的后登记记录。"""
    chosen: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = completion_key(
            first(row, "赛项"), first(row, "组别"),
            first(row, "参赛方"), first(row, "归属场次"),
        )
        current = chosen.get(key)
        if current is None:
            chosen[key] = row
            continue
        preferred = (
            row if int(row.get("id", 0)) > int(current.get("id", 0)) else current
        )
        other = current if preferred is row else row
        preferred["重复归属"] = True
        preferred["去重依据"] = (
            f"与成绩记录 {other.get('id')} 为同一完赛记录，按更正后记录入榜"
        )
        chosen[key] = preferred
    return list(chosen.values())


def sorted_for_event(
    rows: list[dict[str, Any]], event_name: str
) -> list[dict[str, Any]]:
    reverse = is_reverse(event_name)

    def key(row: dict[str, Any]):
        value = float(str(row.get("得分", "0")).strip() or "0")
        return (
            group_sort(first(row, "组别")),
            -value if reverse else value,
        )

    return sorted(dedupe_completions(rows), key=key)


def ranked_with_group_positions(
    rows: list[dict[str, Any]], event_name: str
) -> list[tuple[dict[str, Any], int]]:
    """按组别分别排名：每组名次从 1 开始，组间不混排。"""
    ranked: list[tuple[dict[str, Any], int]] = []
    current_group = None
    position = 0
    for row in sorted_for_event(rows, event_name):
        group = normalise_group(first(row, "组别"))
        if group != current_group:
            current_group = group
            position = 0
        position += 1
        ranked.append((row, position))
    return ranked


def entry_targets(row: dict[str, Any], event: str, group: str = "") -> bool:
    if first(row, "赛项") != text(event):
        return False
    if group and normalise_group(first(row, "组别")) != normalise_group(group):
        return False
    return True


def pending_for_group(
    event: str, group: str = "", rows: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """尚未取得录分回执、且能定位到该组别的成绩记录。"""
    source = rows if rows is not None else _module_rows("score_entry")
    pending = []
    for row in source:
        if row.get("status") not in ("草稿", "待确认"):
            continue
        if row.get("status") == "已撤回":
            continue
        if row.get("待归属") or not first(row, "归属场次"):
            continue
        if not entry_targets(row, event, group):
            continue
        pending.append(row)
    return pending


def unresolved_for_event(
    event: str, group: str = "", rows: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """无法唯一分配的旧录分；可按候选组别筛选，防止渗入别的组。"""
    source = rows if rows is not None else _module_rows("score_entry")
    unresolved = []
    for row in source:
        if row.get("status") == "已撤回" or not row.get("待归属"):
            continue
        resolution = resolution_from_entry(row)
        if resolution.get("event") != text(event):
            continue
        if group:
            candidate_groups = {
                normalise_group(slot_group(slot))
                for slot in resolution.get("candidates") or []
            }
            if normalise_group(group) not in candidate_groups:
                continue
        unresolved.append(row)
    return unresolved


def ranking_rows(event: str, group: str = "") -> list[dict[str, Any]]:
    rows = []
    for row in _module_rows("ranking"):
        if text(row.get("计算依据")) != text(event):
            continue
        if row.get("status") != "已确认":
            continue
        if group and normalise_group(first(row, "组别")) != normalise_group(group):
            continue
        if not text(row.get("当前排名")):
            continue
        rows.append(row)
    return rows


def award_target(award: dict[str, Any]) -> tuple[str, str]:
    """从奖项名称还原赛项与组别。"""
    name = first(award, "奖项名称")
    event = first(award, "赛项", "关联赛项")
    if not event:
        events = _module_rows("sport_event")
        matches = [
            text(row.get("项目名称")) for row in events
            if text(row.get("项目名称")) and text(row.get("项目名称")) in name
        ]
        event = max(matches, key=len) if matches else ""
    group = first(award, "组别", "分组") or parse_group_label(name)
    return event, group


def award_readiness(award: dict[str, Any]) -> dict[str, Any]:
    """按录分处理状态判断该组别能否把有效名次交给奖项设置。"""
    event, group = award_target(award)
    if not event:
        return {
            "event": "", "group": group, "ready": False,
            "reason": "奖项名称未关联任何赛项", "pending": [], "unresolved": [],
            "rankings": [],
        }
    pending = pending_for_group(event, group)
    unresolved = unresolved_for_event(event, group)
    rankings = ranking_rows(event, group)
    if not rankings and not pending:
        # 没有现成排名时，用当前可消费回执判断是否已有有效名次。
        consumable = consumable_entries(event)
        if group:
            consumable = [
                row for row in consumable
                if normalise_group(first(row, "组别")) == normalise_group(group)
            ]
        if consumable:
            rankings = [
                {"排名规则": first(row, "参赛方"), "当前排名": str(position),
                 "组别": first(row, "组别"), "场次编号": first(row, "归属场次")}
                for row, position in ranked_with_group_positions(consumable, event)
            ]

    if award.get("status") == "已确认" and award.get("核发状态") == "已核发":
        return {
            "event": event, "group": group, "ready": False,
            "reason": "颁奖申请已开始核发，不能再变更名次",
            "pending": pending, "unresolved": unresolved, "rankings": rankings,
        }

    if unresolved:
        ids = "、".join(str(row.get("id")) for row in unresolved)
        return {
            "event": event, "group": group, "ready": False,
            "reason": (
                f"组别「{group or '全部'}」仍有无法唯一分配的旧录分（{ids}），"
                "须按现场参赛记录接续核对后再交接名次"
            ),
            "pending": pending, "unresolved": unresolved, "rankings": rankings,
        }

    if pending:
        names = "、".join(
            f"成绩记录 {row.get('id')}（{first(row, '参赛方')} "
            f"{first(row, '得分')}，{row.get('status')}）"
            for row in pending
        )
        return {
            "event": event, "group": group, "ready": False,
            "reason": (
                f"组别「{group or '全部'}」存在尚未取得录分回执的记录：{names}；"
                "须等更正核定后继续"
            ),
            "pending": pending, "unresolved": unresolved, "rankings": rankings,
        }

    if not rankings:
        return {
            "event": event, "group": group, "ready": False,
            "reason": f"组别「{group or '全部'}」暂无已确认的有效名次",
            "pending": pending, "unresolved": unresolved, "rankings": rankings,
        }

    return {
        "event": event, "group": group, "ready": True,
        "reason": (
            f"组别「{group or '全部'}」的录分回执均已核定，"
            f"可将有效名次交给奖项设置（当前第一名为"
            f"「{first(next((r for r in rankings if text(r.get('当前排名')) == '1'), {}), '排名规则')}」）"
        ),
        "pending": pending, "unresolved": unresolved, "rankings": rankings,
    }
