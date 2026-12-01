"""War-level assignments (重要指令 / 次要命令 / 战略机遇 / 战略要务) for the HellForge war server.

Builds official v2 Assignment shapes for config.assignments, counts down expiresIn
from endsAt against status.time, and optionally emits a paired NewsFeed item or a
globalEvent briefing (major orders only, by default).

See /workspace/mo-research/MO_SPEC_zh.md. Kind titles other than MAJOR ORDER /
重要指令, and the War-endpoint delivery of minor/opportunity/imperative, are
inferred from community wiki — not from a captured official JSON of those kinds.
"""

from __future__ import annotations

import copy
from typing import Any

MEDAL_ID32 = 897894480
MEDAL_TYPE = 1
SETTING_TYPE_WAR = 4
MAX_ASSIGNMENTS = 16
MAX_TASKS = 8
MAX_REWARDS = 3
TITLE_BYTES = 255
BRIEF_BYTES = 1023
MAX_ID32 = 0xFFFFFFFF

# Panel kinds. "inferred" means the overrideTitle / War-array delivery is not
# confirmed by a live official assignment capture.
KINDS: dict[str, dict[str, Any]] = {
    "major": {
        "id": "major",
        "zh": "重要指令",
        "en": "Major Order",
        "title_en": "MAJOR ORDER",
        "title_zh": "重要指令",
        "news_en": "NEW MAJOR ORDER",
        "news_zh": "新重要指令",
        "default_hours": 72,
        "default_medals": 40,
        "briefing": True,
        "inferred": False,
    },
    "minor": {
        "id": "minor",
        "zh": "次要命令",
        "en": "Minor Order",
        "title_en": "MINOR ORDER",
        "title_zh": "次要命令",
        "news_en": "NEW MINOR ORDER",
        "news_zh": "新次要命令",
        "default_hours": 24,
        "default_medals": 15,
        "briefing": False,
        "inferred": True,
    },
    "opportunity": {
        "id": "opportunity",
        "zh": "战略机遇",
        "en": "Strategic Opportunity",
        "title_en": "STRATEGIC OPPORTUNITY",
        "title_zh": "战略机遇",
        "news_en": "NEW STRATEGIC OPPORTUNITY",
        "news_zh": "新战略机遇",
        "default_hours": 48,
        "default_medals": 20,
        "briefing": False,
        "inferred": True,
    },
    "imperative": {
        "id": "imperative",
        "zh": "战略要务",
        "en": "Strategic Imperative",
        "title_en": "STRATEGIC IMPERATIVE",
        "title_zh": "战略要务",
        "news_en": "NEW STRATEGIC IMPERATIVE",
        "news_zh": "新战略要务",
        "default_hours": 48,
        "default_medals": 20,
        "briefing": False,
        "inferred": True,
    },
}

TASK_TEMPLATES = {
    "liberate": {"type": 11, "zh": "解放星球", "flags": 0},
    "hold": {"type": 13, "zh": "到期守住", "flags": 1},
    "defend": {"type": 12, "zh": "防守成功次数", "flags": 0, "inferred": True},
    "kill": {"type": 3, "zh": "击杀敌人", "flags": 2},
}

PUBLIC_TOP = ("id32", "startTime", "progress", "expiresIn", "setting")
PUBLIC_SETTING = (
    "type", "overrideTitle", "overrideBrief", "taskDescription",
    "tasks", "rewards", "reward", "flags",
)
META_KEYS = ("_kind", "_briefing", "_newsId", "_lang", "endsAt")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_u32(v: Any) -> bool:
    return _is_int(v) and 0 <= v <= MAX_ID32


def clip_text(text: Any, limit: int) -> str:
    value = "" if text is None else str(text)
    while len(value.encode("utf-8")) > limit:
        value = value[:-1]
    return value


def kind_of(item: dict) -> str:
    raw = item.get("_kind") or item.get("kind")
    if isinstance(raw, str) and raw in KINDS:
        return raw
    title = ""
    setting = item.get("setting") if isinstance(item.get("setting"), dict) else {}
    title = str(setting.get("overrideTitle") or item.get("overrideTitle") or item.get("title") or "")
    for kid, meta in KINDS.items():
        if title in (meta["title_en"], meta["title_zh"]):
            return kid
    return "major"


def default_flags(tasks: list[dict]) -> int:
    types = [t.get("type") for t in tasks if isinstance(t, dict)]
    if 13 in types:
        return 1
    if 3 in types:
        return 2
    return 0


def task_liberate(planet: int) -> dict:
    return {"type": 11, "values": [1, 1, int(planet)], "valueTypes": [3, 11, 12]}


def task_hold(planet: int) -> dict:
    return {"type": 13, "values": [1, 1, int(planet)], "valueTypes": [3, 11, 12]}


def task_defend(goal: int, race: int = 0, planet: int = 0) -> dict:
    """Community shape (type 12); not seen in an official JSON capture."""
    loc_type = 1 if planet else 0
    return {
        "type": 12,
        "values": [int(goal), int(race), loc_type, int(planet)],
        "valueTypes": [3, 1, 11, 12],
    }


def task_kill(goal: int, race: int = 0, weapon: int = 0) -> dict:
    """Official type-3 layout from the 2024-11-26 War assignment capture."""
    return {
        "type": 3,
        "values": [int(race), 1, int(goal), 0, 1, int(weapon), 0, 0, 0, 0],
        "valueTypes": [1, 2, 3, 4, 6, 5, 8, 9, 11, 12],
    }


def _as_int_list(raw: Any, name: str) -> list[int]:
    if not isinstance(raw, list):
        raise ValueError(f"{name} 必须是整数数组")
    out: list[int] = []
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f"{name} 必须是整数数组")
        out.append(v)
    return out


def _normalize_task(raw: Any, index: int, planets: set[int] | None) -> dict:
    if not isinstance(raw, dict):
        raise ValueError(f"任务 {index + 1} 不是对象")
    if not _is_int(raw.get("type")) or raw["type"] < 0:
        raise ValueError(f"任务 {index + 1} 的 type 无效")
    values = _as_int_list(raw.get("values"), f"任务 {index + 1} 的 values")
    value_types = _as_int_list(raw.get("valueTypes"), f"任务 {index + 1} 的 valueTypes")
    if len(values) != len(value_types):
        raise ValueError(f"任务 {index + 1} 的 values 与 valueTypes 长度不一致")
    if not values:
        raise ValueError(f"任务 {index + 1} 没有 values")
    if planets is not None:
        for val, typ in zip(values, value_types):
            if typ == 12 and val != 0 and val not in planets:
                raise ValueError(f"任务 {index + 1} 的星球编号 {val} 不在本次战况中")
    return {"type": raw["type"], "values": values, "valueTypes": value_types}


def _rewards_from(raw: dict) -> list[dict]:
    items: list[Any] = []
    if isinstance(raw.get("rewards"), list):
        items = raw["rewards"]
    elif isinstance(raw.get("reward"), dict):
        items = [raw["reward"]]
    elif _is_int(raw.get("medals")):
        if raw["medals"] > 0:
            items = [{"type": MEDAL_TYPE, "id32": MEDAL_ID32, "amount": raw["medals"]}]
        else:
            items = []
    out: list[dict] = []
    for item in items[:MAX_REWARDS]:
        if not isinstance(item, dict):
            raise ValueError("奖励必须是对象")
        typ = item.get("type", MEDAL_TYPE)
        id32 = item.get("id32", MEDAL_ID32)
        amount = item.get("amount")
        if not _is_int(typ) or typ < 0:
            raise ValueError("奖励 type 无效")
        if not _is_u32(id32):
            raise ValueError("奖励 id32 无效")
        if not _is_int(amount) or amount < 0:
            raise ValueError("奖励数量无效")
        if amount == 0:
            continue
        out.append({"type": typ, "id32": id32, "amount": amount})
    return out


def new_id32(existing: set[int]) -> int:
    """A stable-looking uint32 that is not 0 and not already used."""
    # Time-based + walk, so tests stay deterministic enough and collisions are rare.
    import time
    seed = (int(time.time() * 1000) ^ 0xA5A5C3C3) & MAX_ID32
    for step in range(1, 10000):
        cand = (seed + step * 9973) & MAX_ID32
        if cand and cand not in existing:
            return cand
    raise ValueError("无法分配新的 id32")


def _ends_at(item: dict, setting_expires: Any, start: Any, war_time: int) -> int:
    if _is_int(item.get("endsAt")):
        return item["endsAt"]
    if _is_int(item.get("hours")):
        hours = item["hours"]
        if not 1 <= hours <= 24 * 30:
            raise ValueError("期限小时数必须在 1 到 720 之间")
        base = start if _is_int(start) else war_time
        return base + hours * 3600
    if _is_int(setting_expires):
        if setting_expires <= 0:
            raise ValueError("expiresIn 必须是正整数")
        base = start if _is_int(start) else war_time
        # New or edited items: treat expiresIn as remaining from war_time if no start,
        # or as remaining from now (war_time) so saving "72 hours left" works.
        return war_time + setting_expires
    raise ValueError("请设置期限（小时、expiresIn 或 endsAt）")


def normalize(item: dict, war_time: int, planets: set[int] | None = None, existing_ids: set[int] | None = None) -> dict:
    """Return a config-ready assignment (official fields + meta). Raises ValueError."""
    if not isinstance(item, dict):
        raise ValueError("指令必须是对象")
    kind = kind_of(item)
    meta = KINDS[kind]
    lang = item.get("_lang") or item.get("lang") or "zh"
    if lang not in ("zh", "en"):
        lang = "zh"

    setting_in = item["setting"] if isinstance(item.get("setting"), dict) else item
    tasks_in = setting_in.get("tasks") if "tasks" in setting_in else item.get("tasks")
    if not isinstance(tasks_in, list) or not tasks_in:
        raise ValueError("至少要有一个任务")
    if len(tasks_in) > MAX_TASKS:
        raise ValueError(f"每条指令最多 {MAX_TASKS} 个任务")
    tasks = [_normalize_task(t, i, planets) for i, t in enumerate(tasks_in)]

    start = item.get("startTime")
    if start is None:
        start = war_time
    if not _is_int(start) or start < 0:
        raise ValueError("startTime 必须是非负整数（战争秒）")

    ends = _ends_at(item, setting_in.get("expiresIn", item.get("expiresIn")), start, war_time)
    left = ends - war_time
    if left <= 0:
        raise ValueError("这条指令已经到期，请延长期限")

    flags = setting_in.get("flags", item.get("flags"))
    if flags is None:
        flags = default_flags(tasks)
    if not _is_int(flags) or flags < 0:
        raise ValueError("flags 必须是非负整数")

    title = setting_in.get("overrideTitle", item.get("overrideTitle") or item.get("title"))
    if title is None or title == "":
        title = meta["title_zh"] if lang == "zh" else meta["title_en"]
    title = clip_text(title, TITLE_BYTES)
    if not title:
        raise ValueError("标题不能为空")
    brief = clip_text(setting_in.get("overrideBrief", item.get("overrideBrief") or item.get("brief") or ""), BRIEF_BYTES)
    task_desc = setting_in.get("taskDescription", item.get("taskDescription"))
    if task_desc is None:
        task_desc = "Designated planets must be under Super Earth control when order expires." if any(t["type"] == 13 for t in tasks) else ""
    task_desc = clip_text(task_desc, BRIEF_BYTES)

    rewards = _rewards_from(item if "medals" in item or "rewards" in item or "reward" in item else setting_in)
    reward = rewards[0] if rewards else None

    progress = item.get("progress")
    if progress is None:
        progress = [0] * len(tasks)
    else:
        progress = _as_int_list(progress, "progress")
        if len(progress) != len(tasks):
            raise ValueError("progress 必须与任务数量一致")
        if any(n < 0 for n in progress):
            raise ValueError("progress 不能为负")

    typ = setting_in.get("type", item.get("type", SETTING_TYPE_WAR))
    if typ != SETTING_TYPE_WAR:
        raise ValueError(f"战争级指令的 setting.type 必须是 {SETTING_TYPE_WAR}（个人指令不能写入快照）")

    id32 = item.get("id32") if _is_u32(item.get("id32")) and item["id32"] != 0 else None
    used = set(existing_ids or ())
    if id32 is None:
        id32 = new_id32(used)
    elif id32 in used:
        raise ValueError(f"指令 id32 {id32} 重复")

    briefing = item.get("_briefing", item.get("briefing"))
    if briefing is None:
        briefing = bool(meta["briefing"])
    if not isinstance(briefing, bool):
        raise ValueError("_briefing 必须是 true 或 false")

    news_id = item.get("_newsId")
    if news_id is not None and not _is_int(news_id):
        raise ValueError("_newsId 必须是整数")

    setting: dict[str, Any] = {
        "type": SETTING_TYPE_WAR,
        "overrideTitle": title,
        "overrideBrief": brief,
        "taskDescription": task_desc,
        "tasks": tasks,
        "rewards": rewards,
        "flags": flags,
    }
    if reward is not None:
        setting["reward"] = reward

    out: dict[str, Any] = {
        "id32": id32,
        "startTime": start,
        "progress": progress,
        "expiresIn": left,
        "endsAt": ends,
        "setting": setting,
        "_kind": kind,
        "_briefing": briefing,
        "_lang": lang,
    }
    if news_id is not None:
        out["_newsId"] = news_id
    return out


def remaining(item: dict, war_time: int) -> int | None:
    if not isinstance(item, dict):
        return None
    if _is_int(item.get("endsAt")):
        return item["endsAt"] - war_time
    left = item.get("expiresIn")
    if _is_int(left):
        return left
    return None


def public_assignment(item: dict, war_time: int) -> dict | None:
    """Official v2 shape for the snapshot, or None if expired / unusable."""
    if not isinstance(item, dict):
        return None
    left = remaining(item, war_time)
    if left is None or left <= 0:
        return None
    setting = item.get("setting")
    if not isinstance(setting, dict):
        return None
    if not _is_u32(item.get("id32")) or not item["id32"]:
        return None
    out: dict[str, Any] = {
        "id32": item["id32"],
        "progress": list(item["progress"]) if isinstance(item.get("progress"), list) else [],
        "expiresIn": left,
        "setting": {k: copy.deepcopy(setting[k]) for k in PUBLIC_SETTING if k in setting},
    }
    if _is_int(item.get("startTime")):
        out["startTime"] = item["startTime"]
    if "reward" not in out["setting"] and out["setting"].get("rewards"):
        out["setting"]["reward"] = copy.deepcopy(out["setting"]["rewards"][0])
    if "rewards" not in out["setting"]:
        out["setting"]["rewards"] = [copy.deepcopy(out["setting"]["reward"])] if out["setting"].get("reward") else []
    if "flags" not in out["setting"]:
        out["setting"]["flags"] = 0
    if "type" not in out["setting"]:
        out["setting"]["type"] = SETTING_TYPE_WAR
    return out


def briefing_event(item: dict, war_time: int) -> dict | None:
    """A Status.globalEvents briefing row for a major order (official field set)."""
    if not isinstance(item, dict) or item.get("_briefing") is not True:
        return None
    pub = public_assignment(item, war_time)
    if pub is None:
        return None
    setting = pub["setting"]
    ends = item["endsAt"] if _is_int(item.get("endsAt")) else war_time + pub["expiresIn"]
    id32 = pub["id32"]
    return {
        "eventId": 800000000 + (id32 % 100000000),
        "id32": (id32 ^ 0xA5A5A5A5) & MAX_ID32,
        "portraitId32": 0,
        "title": setting.get("overrideTitle") or "",
        "titleId32": 0,
        "message": setting.get("overrideBrief") or "",
        "messageId32": 0,
        "race": 1,
        "flag": 1,
        "introMediaId32": 0,
        "outroMediaId32": 0,
        "assignmentId32": id32,
        "effectIds": [],
        "planetIndices": [],
        "expireTime": ends,
    }


def suggest_news(item: dict, war_time: int, news_id: int) -> dict:
    kind = KINDS[kind_of(item)]
    lang = item.get("_lang") or "zh"
    heading = kind["news_zh"] if lang == "zh" else kind["news_en"]
    setting = item.get("setting") if isinstance(item.get("setting"), dict) else {}
    brief = (setting.get("overrideBrief") or "").strip()
    start = item["startTime"] if _is_int(item.get("startTime")) else war_time
    message = f"<i=3>{heading}</i>"
    if brief:
        message += "\n\n" + brief
    return {
        "id": news_id,
        "published": start if start <= war_time else war_time,
        "type": 0,
        "tagIds": [],
        "message": message,
    }


def normalize_news(item: dict, war_time: int) -> dict:
    if not isinstance(item, dict):
        raise ValueError("新闻必须是对象")
    if not _is_int(item.get("id")) or item["id"] <= 0:
        raise ValueError("新闻 id 必须是正整数")
    published = item.get("published", war_time)
    if not _is_int(published) or published < 0:
        raise ValueError("新闻 published 必须是非负整数（战争秒）")
    typ = item.get("type", 0)
    if typ != 0:
        raise ValueError("新闻 type 必须是 0")
    tags = item.get("tagIds", [])
    if tags is None:
        tags = []
    if not isinstance(tags, list) or any(not _is_int(t) for t in tags):
        raise ValueError("新闻 tagIds 必须是整数数组")
    message = item.get("message", "")
    if not isinstance(message, str):
        raise ValueError("新闻 message 必须是字符串")
    return {"id": item["id"], "published": published, "type": 0, "tagIds": list(tags), "message": message}


def validate_public(item: dict, planets: set[int] | None = None) -> list[str]:
    """Warnings/errors for a snapshot assignment (official shape)."""
    notes: list[str] = []
    if not isinstance(item, dict):
        return ["error: assignment is not an object"]
    if not _is_u32(item.get("id32")) or not item["id32"]:
        notes.append("error: assignment id32 must be a uint32 other than 0")
    if not _is_int(item.get("expiresIn")):
        notes.append("error: assignment expiresIn must be an integer")
    elif item["expiresIn"] <= 0:
        notes.append("error: assignment expiresIn must be positive")
    setting = item.get("setting")
    if not isinstance(setting, dict):
        notes.append("error: assignment has no setting object")
        return notes
    if setting.get("type") != SETTING_TYPE_WAR:
        notes.append(f"warning: assignment {item.get('id32')} setting.type is {setting.get('type')}, expected {SETTING_TYPE_WAR}")
    title = setting.get("overrideTitle") or ""
    if not isinstance(title, str) or not title:
        notes.append(f"error: assignment {item.get('id32')} has no overrideTitle")
    elif len(title.encode("utf-8")) > TITLE_BYTES:
        notes.append(f"error: assignment {item.get('id32')} overrideTitle exceeds {TITLE_BYTES} bytes")
    brief = setting.get("overrideBrief") or ""
    if isinstance(brief, str) and len(brief.encode("utf-8")) > BRIEF_BYTES:
        notes.append(f"error: assignment {item.get('id32')} overrideBrief exceeds {BRIEF_BYTES} bytes")
    tasks = setting.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        notes.append(f"error: assignment {item.get('id32')} has no tasks")
        tasks = []
    if len(tasks) > MAX_TASKS:
        notes.append(f"error: assignment {item.get('id32')} has more than {MAX_TASKS} tasks")
    for i, task in enumerate(tasks):
        if not isinstance(task, dict) or not _is_int(task.get("type")):
            notes.append(f"error: assignment {item.get('id32')} task {i} is invalid")
            continue
        values, types = task.get("values"), task.get("valueTypes")
        if not isinstance(values, list) or not isinstance(types, list) or len(values) != len(types):
            notes.append(f"error: assignment {item.get('id32')} task {i} values/valueTypes mismatch")
            continue
        if planets is not None:
            for val, typ in zip(values, types):
                if typ == 12 and _is_int(val) and val != 0 and val not in planets:
                    notes.append(f"error: assignment {item.get('id32')} task {i} planet {val} is unknown")
    progress = item.get("progress")
    if not isinstance(progress, list) or len(progress) != len(tasks):
        notes.append(f"error: assignment {item.get('id32')} progress length must match tasks")
    rewards = setting.get("rewards") if isinstance(setting.get("rewards"), list) else (
        [setting["reward"]] if isinstance(setting.get("reward"), dict) else []
    )
    if len(rewards) > MAX_REWARDS:
        notes.append(f"error: assignment {item.get('id32')} has more than {MAX_REWARDS} rewards")
    if not _is_int(setting.get("flags")):
        notes.append(f"warning: assignment {item.get('id32')} has no integer flags")
    return notes


def kinds_public() -> list[dict]:
    return [
        {k: v for k, v in meta.items()}
        for meta in KINDS.values()
    ]


def next_news_id(existing: list[dict], start: int = 9000) -> int:
    used = {n.get("id") for n in existing if isinstance(n, dict) and _is_int(n.get("id"))}
    cand = max([start, *(i for i in used if isinstance(i, int))] or [start]) + 1
    while cand in used:
        cand += 1
    return cand
