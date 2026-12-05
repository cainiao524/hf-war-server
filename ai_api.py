"""Authenticated, discoverable agent tools. No model provider or third-party dependency.

Every request passes through Admin.handle's authentication and transaction lock.
Proposals reuse the panel's validators against a detached WarState; only commit
writes live configuration. Tool schemas also drive the OpenAPI and MCP surfaces.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import secrets
import time
from typing import Any

import campaigns as camp
import orders

VERSION = "1.0.5"
PREFIX = "/admin/api/ai"
PLAN_TTL = 600
MAX_PLANS = 128


def obj(properties: dict, required: tuple = (), **extra: Any) -> dict:
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False, **extra}


def integer(low: int | None = None, high: int | None = None, **extra: Any) -> dict:
    return {"type": "integer", **({"minimum": low} if low is not None else {}),
            **({"maximum": high} if high is not None else {}), **extra}


def array(item: dict, **extra: Any) -> dict:
    return {"type": "array", "items": item, **extra}


def nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


BOOL = {"type": "boolean"}
TEXT = {"type": "string"}
INDEX = integer(0, 100000)
OWNER = integer(enum=[1, 2, 3, 4], description="1 超级地球，2 虫族，3 机器人，4 光能者。")
EFFECTS = array(integer(), description="效果 ID，顺序和重复保留；未知 ID 只警告。")
POSITION = obj({"x": {"type": "number", "minimum": -1, "maximum": 1},
                "y": {"type": "number", "minimum": -1, "maximum": 1}}, ("x", "y"))
CAMPAIGN = obj({
    "campaign": {"type": "boolean", "enum": [True]}, "force_open": BOOL, "campaign_type": integer(enum=list(camp.CAMPAIGN_TYPES)),
    "campaign_race": integer(enum=[0, 1, 2, 3, 4]), "campaign_count": integer(1, 1000),
    "defense_source": integer(0, 10000), "defense_hours": integer(1, 168),
    "defense_level": integer(1, 1000), "defense_count": integer(1, 1000),
    "initialize_regions": BOOL, "open_regions": BOOL,
}, ("campaign",), description="设置 campaign:true 开启；0 解放、1 侦察、2 剧情、3 城市分区、4 防守。防守需要 owner:1 和有效的敌方来源星。传 null 清除战役设置。")
REGION = obj({
    "settingsHash": integer(1, 0xFFFFFFFF), "regionSize": integer(0, 3),
    "maxHealth": integer(1, 2**31 - 1), "flags": integer(0),
    "damageMultiplier": {"type": "number", "minimum": 0}, "label": TEXT,
    "status": obj({"owner": OWNER, "health": integer(0), "regenPerSecond": {"type": "number", "minimum": 0},
                   "isAvailable": BOOL, "availabilityFactor": {"type": "number", "minimum": 0, "maximum": 1}}),
}, ("settingsHash",))
REGIONS = array(REGION, maxItems=32)
CUSTOM = obj({
    "index": INDEX, "mode": {"type": "string", "enum": ["new", "override"]},
    "label": TEXT, "note": TEXT, "settingsHash": integer(0, 0xFFFFFFFF),
    "planetNameId32": integer(0, 0xFFFFFFFF), "planetBiomeId32": integer(0, 0xFFFFFFFF),
    "position": POSITION, "hidden": BOOL, "unreachable": BOOL, "disabled": BOOL,
    "sector": integer(0, 10000), "waypoints": array(INDEX), "maxHealth": integer(1, 2**31 - 1),
    "health": integer(0, 2**31 - 1), "owner": OWNER, "initialOwner": OWNER,
    "regenPerSecond": {"type": "number", "minimum": 0}, "copyRegionsFrom": INDEX, "regions": REGIONS,
    "oldIndex": INDEX, "create": BOOL,
}, ("index",), description="替换一条自定义星球配置；先读取现有 custom 字段以保留其他属性。")
METER_VALUES = {
    "currentValue": integer(0, 0x7FFFFFFF), "maxValue": integer(1, 0x7FFFFFFF),
    "changePerSecond": {"type": "number", "minimum": -0x7FFFFFFF, "maximum": 0x7FFFFFFF},
}
SETTINGS = obj({
    "base": {"type": "string", "enum": ["official", "frozen"]},
    "gweScope": {"type": "string", "enum": ["all", "used"]},
    "liberationRace": {"type": "string", "enum": ["enemy", "superEarth"]},
    "globalResources": array(obj({
        "id32": integer(1, 0xFFFFFFFF), "flags": integer(0, 0xFFFFFFFF), **METER_VALUES,
    }, ("id32", "flags", *METER_VALUES)), maxItems=16,
        description="全银河资源覆写。同 ID 覆写底图资源，空数组清除自定义覆写。"),
    "warMeter": obj({
        "id32": integer(1, 0xFFFFFFFF),
        "override": nullable(obj(METER_VALUES, tuple(METER_VALUES))),
    }, ("id32", "override"), description="只改一项原生计量。1053905445 后备兵力、194773219 暗物质积聚、175685818 光能者舰队战力。override 为 null 时撤销该项覆写。"),
    **{k: BOOL for k in ("officialAssignments", "officialNews", "configFirst", "autoPairEffects")},
}, minProperties=1)
TASK = obj({"type": integer(0), "values": array(integer(), minItems=1),
            "valueTypes": array(integer(), minItems=1)}, ("type", "values", "valueTypes"))
REWARD = obj({"type": integer(0), "id32": integer(0, 0xFFFFFFFF), "amount": integer(0)}, ("amount",))
ORDER_SETTING = obj({"type": integer(enum=[4]), "overrideTitle": TEXT, "overrideBrief": TEXT,
                     "taskDescription": TEXT, "tasks": array(TASK, minItems=1, maxItems=orders.MAX_TASKS),
                     "rewards": array(REWARD, maxItems=orders.MAX_REWARDS), "reward": REWARD, "flags": integer(0)})
ASSIGNMENT = obj({
    "id32": integer(1, 0xFFFFFFFF), "kind": {"type": "string", "enum": ["major", "minor", "opportunity", "imperative"]},
    "title": TEXT, "brief": TEXT, "hours": integer(1, 720), "expiresIn": integer(1),
    "startTime": integer(0), "endsAt": integer(1), "tasks": array(TASK, minItems=1, maxItems=orders.MAX_TASKS),
    "medals": integer(0), "rewards": array(REWARD, maxItems=orders.MAX_REWARDS), "reward": REWARD,
    "setting": ORDER_SETTING, "progress": array(integer(0)), "flags": integer(0), "briefing": BOOL,
    "lang": {"type": "string", "enum": ["zh", "en"]},
    "_kind": TEXT, "_briefing": BOOL, "_lang": TEXT, "_newsId": integer(),
})
NEWS = obj({"id": integer(1), "message": TEXT, "published": integer(0),
            "type": integer(enum=[0]), "tagIds": array(integer())}, ("id", "message"))

ACTION_SPECS = {
    "update_planet": ("set_planet", obj({
        "index": INDEX, "owner": nullable(OWNER), "effects": EFFECTS,
        "addEffects": EFFECTS, "removeEffects": EFFECTS, "campaign": nullable(CAMPAIGN),
    }, ("index",), minProperties=2, description="仅更新提供的字段；owner:null 恢复底图归属。effects 替换全部效果；不能和 addEffects/removeEffects 同用。")),
    "reset_planet": ("reset_planet", obj({"index": INDEX}, ("index",))),
    "settings": ("settings", SETTINGS),
    "custom_planet": ("set_custom_planet", CUSTOM),
    "delete_custom_planet": ("delete_custom_planet", obj({"index": INDEX, "keepSettings": BOOL}, ("index",))),
    "planet_regions": ("set_planet_regions", obj({"index": INDEX, "regions": nullable(REGIONS)}, ("index", "regions"))),
    "orders": ("set_orders", obj({"assignments": array(ASSIGNMENT, maxItems=orders.MAX_ASSIGNMENTS), "news": array(NEWS, maxItems=orders.MAX_ASSIGNMENTS)},
                                 minProperties=1, description="替换提供的整个列表；省略的列表保持不变。先 get_config 并保留其他条目。")),
}
ACTION = {"oneOf": [obj({"action": {"type": "string", "enum": [name]}, "arguments": schema}, ("action", "arguments"))
                     for name, (_, schema) in ACTION_SPECS.items()]}
PAGE = {"query": {"type": "string", "maxLength": 200}, "offset": integer(0), "limit": integer(1, 100)}


def tool(name: str, description: str, schema: dict, read_only: bool = True, destructive: bool = False) -> dict:
    return {"name": name, "description": description, "inputSchema": schema,
            "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive,
                            "idempotentHint": read_only or name == "commit_changes", "openWorldHint": False}}


TOOLS = [
    tool("get_overview", "读取战局摘要、版本 revision、数量和使用流程。", obj({})),
    tool("search_planets", "按中文/英文名、编号、星区、地形查询星球；先查询再使用编号。", obj({**PAGE, "owner": OWNER})),
    tool("get_planet", "读取一颗星球的完整效果、归属、战役和自定义配置。", obj({"index": INDEX}, ("index",))),
    tool("search_effects", "按名称、ID、类别查询效果；返回已核实配对。未自动添加任何配对。", obj({**PAGE, "type": integer(0)})),
    tool("search_terrains", "查询地形模板 hash；隐藏地形在游戏内是否可用尚未验证。", obj(PAGE)),
    tool("search_regions", "查询当前底图的城市分区模板。", obj(PAGE)),
    tool("get_orders", "读取当前指令、新闻和任务模板。publicOnly:true 仅返回游戏快照已发布的指令和新闻。",
         obj({"publicOnly": BOOL})),
    tool("get_config", "读取完整自定义配置和 revision。", obj({})),
    tool("preview_changes", "试算一批有序改动，返回差异、警告和 10 分钟有效的 planId；不保存配置。", obj({
        "expectedRevision": TEXT, "changes": array(ACTION, minItems=1, maxItems=32),
    }, ("expectedRevision", "changes")), False),
    tool("commit_changes", "保存此前预览的 planId；版本冲突返回 409，必须重新读取和预览。同一 planId 重试不重复保存。", obj({
        "planId": {"type": "string", "minLength": 16, "maxLength": 128},
    }, ("planId",)), False, True),
]
BY_NAME = {t["name"]: t for t in TOOLS}


def validate(value: Any, schema: dict, where: str = "arguments") -> None:
    """The deliberately small JSON Schema subset used by the schemas above."""
    alternatives = schema.get("oneOf", schema.get("anyOf"))
    if alternatives is not None:
        errors, matches = [], 0
        for choice in alternatives:
            try:
                validate(value, choice, where)
                matches += 1
            except ValueError as error:
                errors.append(str(error))
        if matches and ("oneOf" not in schema or matches == 1):
            return
        raise ValueError(f"{where}: does not match an allowed schema ({'; '.join(errors)})")
    kind = schema.get("type")
    valid = {"object": isinstance(value, dict), "array": isinstance(value, list),
             "integer": type(value) is int, "number": type(value) in (int, float),
             "string": isinstance(value, str), "boolean": type(value) is bool, "null": value is None}
    if kind and not valid[kind]:
        raise ValueError(f"{where}: expected {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{where}: allowed values are {schema['enum']}")
    if kind in ("integer", "number"):
        if (isinstance(value, float) and not math.isfinite(value)) or value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            raise ValueError(f"{where}: number out of range")
    if kind in ("array", "string", "object"):
        suffix = {"array": "Items", "string": "Length", "object": "Properties"}[kind]
        if not schema.get("min" + suffix, 0) <= len(value) <= schema.get("max" + suffix, math.inf):
            raise ValueError(f"{where}: invalid length")
    if kind == "object":
        missing = set(schema.get("required", [])) - value.keys()
        unknown = value.keys() - schema.get("properties", {}).keys()
        if missing or (unknown and schema.get("additionalProperties") is False):
            raise ValueError(f"{where}: missing {sorted(missing)}, unknown {sorted(unknown)}")
        for key, item in value.items():
            if key in schema.get("properties", {}):
                validate(item, schema["properties"][key], f"{where}.{key}")
    if kind == "array":
        for i, item in enumerate(value):
            validate(item, schema["items"], f"{where}[{i}]")


def openapi(tools: list[dict] = TOOLS) -> dict:
    response = {"description": "JSON result; errors contain error and code.",
                "content": {"application/json": {"schema": {"type": "object"}}}}
    paths = {f"{PREFIX}/tools/{t['name']}": {"post": {
        "operationId": t["name"], "description": t["description"],
        "x-openai-isConsequential": t["name"] == "commit_changes",
        "requestBody": {"required": True, "content": {"application/json": {"schema": t["inputSchema"]}}},
        "responses": {str(c): response for c in (200, 400, 401, 403, 404, 409, 410, 429, 500)},
    }} for t in tools}
    return {"openapi": "3.1.0", "info": {"title": "HellForge War Agent API", "version": VERSION,
            "description": "Authenticated agent tools. Read → preview → commit; never invent IDs."},
            "servers": [{"url": "/"}], "security": [{"AgentToken": []}, {"AdminToken": []}], "paths": paths,
            "components": {"securitySchemes": {
                "AgentToken": {"type": "apiKey", "in": "header", "name": "X-AI-Token"},
                "AdminToken": {"type": "apiKey", "in": "header", "name": "X-Admin-Token"}}}}


class AgentError(ValueError):
    def __init__(self, status: int, code: str, message: str, **details: Any):
        self.status = status
        self.payload = {"ok": False, "code": code, "error": message, **details}
        super().__init__(message)


def revision(war: Any) -> str:
    raw = json.dumps(war.config, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{war.sequence}:{hashlib.sha256(raw).hexdigest()}"


def config_diff(before: dict, after: dict) -> list[dict]:
    """Show only changed rows of known configuration lists and preserve ordering differences."""
    out: list[dict] = []
    def walk(a: Any, b: Any, path: str) -> None:
        if a == b:
            return
        key = {"/planets": "index", "/customPlanets": "index", "/assignments": "id32", "/news": "id"}.get(path)
        if key and isinstance(a, list) and isinstance(b, list) and all(isinstance(v, dict) and type(v.get(key)) is int for v in a + b):
            left, right = {v[key]: v for v in a}, {v[key]: v for v in b}
            if len(left) == len(a) and len(right) == len(b):
                for i in sorted(left.keys() | right.keys()):
                    if left.get(i) != right.get(i):
                        out.append({"path": path, "match": {key: i},
                                    "op": "add" if i not in left else "remove" if i not in right else "replace",
                                    **({"before": left[i]} if i in left else {}), **({"after": right[i]} if i in right else {})})
                if [i for i in left if i in right] != [i for i in right if i in left]:
                    out.append({"path": path, "op": "reorder", "before": list(left), "after": list(right)})
                return
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(a.keys() | b.keys()):
                p = path + "/" + k.replace("~", "~0").replace("/", "~1")
                if k not in a:
                    out.append({"path": p, "op": "add", "after": b[k]})
                elif k not in b:
                    out.append({"path": p, "op": "remove", "before": a[k]})
                else:
                    walk(a[k], b[k], p)
        else:
            out.append({"path": path, "op": "replace", "before": a, "after": b})
    walk(before, after, "")
    return out


class AgentAPI:
    def __init__(self, admin: Any):
        from admin import AdminAuth
        self.admin = admin
        self.plans: dict[str, dict] = {}
        self.read_auth = AdminAuth("HF_WAR_AI_READ_TOKEN")
        self.write_auth = AdminAuth("HF_WAR_AI_WRITE_TOKEN")

    @property
    def enabled(self) -> bool:
        return self.read_auth.enabled or self.write_auth.enabled

    def role(self, headers: Any) -> str | None:
        supplied = headers.get("X-AI-Token")
        if supplied is not None:
            if self.read_auth.matches(supplied):
                return "read"  # fail closed if the two configured keys happen to match
            return "write" if self.write_auth.matches(supplied) else None
        return "write" if self.admin.auth.matches(headers.get("X-Admin-Token")) else None

    def discovery(self, route: str, role: str) -> tuple[int, dict]:
        tools = [t for t in TOOLS if role == "write" or t["annotations"]["readOnlyHint"]]
        if route == "openapi.json":
            return 200, openapi(tools)
        if route == "tools":
            return 200, {"version": VERSION, "role": role, "tools": tools}
        return 404, {"ok": False, "code": "not_found", "error": "unknown agent route"}

    def invoke(self, method: str, route: str, body: Any, role: str) -> tuple[int, dict]:
        if method != "POST" or not route.startswith("tools/"):
            return 404, {"ok": False, "code": "not_found", "error": "unknown agent route"}
        name = route[len("tools/"):]
        try:
            if name not in BY_NAME:
                raise AgentError(404, "unknown_tool", "unknown agent tool")
            if role != "write" and not BY_NAME[name]["annotations"]["readOnlyHint"]:
                raise AgentError(403, "read_only", "此 AI 令牌只能读取战况。")
            validate(body, BY_NAME[name]["inputSchema"])
            result = self.call(name, body)
            return 200, {"ok": True, **result}
        except AgentError as error:
            return error.status, error.payload
        except (ValueError, RecursionError) as error:
            return 400, {"ok": False, "code": "invalid_arguments", "error": str(error)}

    @staticmethod
    def page(rows: list[dict], args: dict, id_fields: tuple, text_fields: tuple) -> dict:
        def contains(value: Any, query: str) -> bool:
            if isinstance(value, dict):
                return any(contains(name, query) for name in value.values())
            return isinstance(value, str) and query in value.casefold()

        query = args.get("query", "").casefold().strip()
        number = query.removeprefix("#")
        if number.isascii() and number.isdigit():
            rows = [r for r in rows if any(r.get(k) == int(number) for k in id_fields)]
        elif query:
            rows = [r for r in rows if any(contains(r.get(k), query) for k in text_fields)]
        offset, limit = args.get("offset", 0), args.get("limit", 20)
        return {"items": rows[offset:offset + limit], "total": len(rows), "offset": offset,
                "nextOffset": offset + limit if offset + limit < len(rows) else None}

    def call(self, name: str, args: dict) -> dict:
        war = self.admin.war
        rev = revision(war)
        if name == "get_config":
            return {"revision": rev, "config": copy.deepcopy(war.config)}
        if name == "preview_changes":
            return self.preview(args, rev)
        if name == "commit_changes":
            return self.commit(args["planId"], rev)
        if name == "get_orders" and args.get("publicOnly") is True:
            snap = war.build_snapshot()
            return {"revision": revision(war), "orders": {"warTime": snap["status"]["time"],
                    "assignments": snap["assignments"], "news": snap["news"]}}
        state = self.admin.state()
        rev = revision(war)
        if name == "get_overview":
            return {"revision": rev, "version": VERSION, "sequence": state["sequence"], "base": state["base"],
                    "officialFetchedUtc": state["officialFetchedUtc"], "warTime": state["warTime"],
                    "settings": state["settings"], "owners": state["owners"],
                    "gameTerms": state["gameTerms"], "gameNameBuild": state["gameNameBuild"],
                    "counts": {"planets": len(state["planets"]), "effects": len(state["effects"])},
                    "workflow": "search/get → preview_changes(expectedRevision, changes) → commit_changes(planId)",
                    "planTtlSeconds": PLAN_TTL, "gameValidation": "Server validation only; not an in-game compatibility guarantee."}
        if name == "get_planet":
            planet = next((p for p in state["planets"] if p["index"] == args["index"]), None)
            if planet is None:
                raise AgentError(404, "unknown_planet", "planet not found")
            return {"revision": rev, "planet": planet}
        if name == "get_orders":
            return {"revision": rev, "orders": state["orders"]}
        if name == "search_planets":
            fields = ("index", "zh", "en", "names", "owner", "sector", "sectorNames", "biome", "terrain",
                      "effects", "campaignType", "configured")
            rows = [{k: p[k] for k in fields} for p in state["planets"] if "owner" not in args or p["owner"] == args["owner"]]
            ids, texts = ("index",), ("zh", "en", "names", "sector", "sectorNames", "biome", "terrain")
        elif name == "search_effects":
            rows = []
            for e in state["effects"]:
                if "type" in args and e["type"] != args["type"]:
                    continue
                partners = [b if a == e["id"] else a for a, b in state["pairs"] if e["id"] in (a, b)]
                rows.append({**e, "pairedWith": partners})
            ids, texts = ("id",), ("zh", "en", "names", "gameTitle", "community", "aliases", "group", "race")
        elif name == "search_terrains":
            rows = [{**t, "hidden": True} for t in self.admin.terrains["hidden"]]
            rows.extend({**t, "planetIndex": i, "hidden": False} for i, t in self.admin.terrains["indexed"].items())
            ids, texts = ("settingsHash", "planetIndex"), ("name", "names", "zh", "debug", "setup", "region")
        else:  # search_regions
            rows = state["regionCatalog"]
            ids, texts = ("settingsHash", "planetIndex"), ("name", "names", "sizeZh", "planetZh", "planetEn", "planetNames")
        return {"revision": rev, **self.page(rows, args, ids, texts)}

    def preview(self, args: dict, rev: str) -> dict:
        if args["expectedRevision"] != rev:
            raise AgentError(409, "revision_conflict", "配置或底图已更新，请重新读取并预览。", revision=rev)
        draft = copy.copy(self.admin)
        draft.war = self.admin.war.preview_copy()
        before = copy.deepcopy(draft.war.config)

        def capture(body: dict, why: str) -> dict:
            draft.war.config = copy.deepcopy(body)
            draft.war.build_snapshot()
            return {"ok": True}

        draft._write_config = capture
        results, warnings = [], []
        for i, change in enumerate(args["changes"]):
            action, body = change["action"], copy.deepcopy(change["arguments"])
            try:
                if action == "update_planet":
                    status, result = self.update_planet(draft, body)
                else:
                    status, result = getattr(draft, ACTION_SPECS[action][0])(body)
            except ValueError as error:
                raise AgentError(400, "invalid_change", str(error), changeIndex=i) from error
            if status != 200:
                raise AgentError(400, "invalid_change", result.get("error", "invalid change"), changeIndex=i)
            warnings.extend(result.get("warnings", []))
            results.append({"action": action, **result})
        check = draft.preview()
        for notes in draft.war.campaign_notes.values():
            warnings.extend(notes)
        if not check["ok"]:
            raise AgentError(400, "invalid_snapshot", "; ".join(check["problems"]))
        now = time.monotonic()
        self.plans = {k: v for k, v in self.plans.items() if v["expires"] > now}
        if len(self.plans) >= MAX_PLANS:
            raise AgentError(429, "too_many_plans", "待提交预览过多，请等待旧预览过期。")
        plan_id = secrets.token_urlsafe(24)
        response = {"planId": plan_id, "revision": rev, "expiresIn": PLAN_TTL,
                    "changes": config_diff(before, draft.war.config), "results": results,
                    "warnings": list(dict.fromkeys(warnings)),
                    "validation": {k: v for k, v in check.items() if k != "snapshot"}}
        self.plans[plan_id] = {"expires": now + PLAN_TTL, "revision": rev,
                               "config": draft.war.config, "warnings": response["warnings"]}
        return response

    @staticmethod
    def update_planet(draft: Any, body: dict) -> tuple[int, dict]:
        if "effects" in body and ("addEffects" in body or "removeEffects" in body):
            raise ValueError("effects 不能和 addEffects/removeEffects 同用")
        current = next((p for p in draft.war.config.get("planets", []) if isinstance(p, dict) and p.get("index") == body["index"]), {})
        keep_owner = "owner" not in body
        body.setdefault("owner", current.get("owner"))
        if "effects" in body:
            # An explicit replacement pins the full list, including its order.
            effect_config = {"clearEffects": True, "effects": body["effects"]}
        else:
            effect_config = {k: copy.deepcopy(current[k]) for k in ("effects", "removeEffects", "clearEffects") if k in current}
            removed, added = body.pop("removeEffects", []), body.pop("addEffects", [])
            remove_set = set(removed)
            if removed:
                if "effects" in effect_config:
                    effect_config["effects"] = [e for e in effect_config["effects"] if e not in remove_set]
                effect_config["removeEffects"] = list(dict.fromkeys(effect_config.get("removeEffects", []) + removed))
            if added:
                effect_config.setdefault("effects", []).extend(added)
            active = draft.war.build_snapshot()["status"]["planetActiveEffects"]
            body["effects"] = [r["galacticEffectId"] for r in active if r["index"] == body["index"] and r["galacticEffectId"] not in remove_set] + added
        return draft.set_planet(body, effect_config=effect_config, keep_owner=keep_owner)

    def commit(self, plan_id: str, rev: str) -> dict:
        plan = self.plans.get(plan_id)
        if plan is None:
            raise AgentError(404, "unknown_plan", "预览不存在，或服务已重启；请重新预览。")
        if plan["expires"] <= time.monotonic():
            del self.plans[plan_id]
            raise AgentError(410, "expired_plan", "预览已过期，请重新预览。")
        if "committed" in plan:
            return {**plan["committed"], "replayed": True}
        if plan["revision"] != rev:
            raise AgentError(409, "revision_conflict", "预览后配置或底图已更新，请重新读取并预览。", revision=rev)
        if self.admin.war.config == plan["config"]:
            result = {"ok": True, "unchanged": True, "sequence": self.admin.war.sequence}
        else:
            result = self.admin._write_config(plan["config"], "agent plan " + plan_id)
        result.update({"planId": plan_id, "revision": revision(self.admin.war),
                       "warnings": plan["warnings"], "replayed": False})
        plan["committed"] = copy.deepcopy(result)
        del plan["config"]
        return result
