"use strict";
// HellForge war server admin. No cookies: the token lives in sessionStorage and goes in X-Admin-Token.
const $ = (id) => document.getElementById(id);
const OWN = { 1: "超级地球", 2: "虫族", 3: "机器人", 4: "光能者" };
let S = null;            // /admin/api/state
let effById = new Map(); // id -> effect
let sel = null;          // selected planet index
let draft = null;        // {owner, effects[], camp} unsaved edit of the selected planet
const CTYPE = { 0: "标准解放", 3: "城市分区", 4: "防守" };
const CBADGE = { 0: "⚔ 解放", 3: "🏙 城市", 4: "🛡 防守" };
let tab = "list";
let oSel = null;       // selected assignment id32, or "new"
let oDraft = null;     // unsaved order being edited


function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) n.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return n;
}
function toast(msg, bad) { const t = $("toast"); t.textContent = msg; t.className = "toast" + (bad ? " bad" : ""); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), 4000); }
function token() { return sessionStorage.getItem("hfwarToken") || ""; }

async function api(method, path, body) {
  const opt = { method, headers: { "X-Admin-Token": token() }, cache: "no-store", credentials: "omit" };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch("/admin/api" + path, opt);
  let data = null; try { data = await r.json(); } catch (_) { /* empty */ }
  if (r.status === 401) { logout("令牌无效，请重新登录"); throw new Error("401"); }
  if (!r.ok) throw new Error((data && data.error) || ("HTTP " + r.status));
  return data;
}

function logout(msg) { sessionStorage.removeItem("hfwarToken"); $("app").classList.add("hidden"); $("login").classList.remove("hidden"); $("loginErr").textContent = msg || ""; }

$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  sessionStorage.setItem("hfwarToken", $("tokenInput").value);
  $("tokenInput").value = "";
  try { await load(); $("login").classList.add("hidden"); $("app").classList.remove("hidden"); }
  catch (err) { if (err.message !== "401") $("loginErr").textContent = err.message; }
});

async function load(keepSel) {
  S = await api("GET", "/state");
  effById = new Map(S.effects.map((e) => [e.id, e]));
  $("status").textContent = `底图 ${S.base === "official" ? "官方当前" : "冻结"}${S.officialFetchedUtc ? "（官方抓取 " + fmtTime(S.officialFetchedUtc) + "）" : ""} · sequence ${S.sequence} · 战争秒 ${S.warTime} · 定义 ${S.effects.length} 条`;
  $("setBase").value = S.configBase; $("setScope").value = S.settings.gweScope;
  $("setAutoPair").checked = S.settings.autoPairEffects === true;
  $("effTotal").textContent = S.effects.length;
  $("oOfficialAsg").checked = S.settings.officialAssignments !== false;
  $("oOfficialNews").checked = S.settings.officialNews !== false;
  $("oConfigFirst").checked = S.settings.configFirst === true;
  fillPickerFilters();
  if (!keepSel) { sel = null; draft = null; oSel = null; oDraft = null; }
  else if (sel !== null) { const p = planet(sel); draft = p ? freshDraft(p) : null; }
  if (keepSel && oSel === "new" && oDraft) { /* keep unsaved new draft */ }
  else if (keepSel && oSel !== null && oDraft && oDirty() && oSel !== "new") { /* keep unsaved edit */ }
  else if (keepSel && oSel !== null && oSel !== "new") {
    const found = (S.orders.assignments || []).find((a) => a.id32 === oSel);
    oDraft = found ? orderFrom(found) : null;
    if (!oDraft) oSel = null;
  }
  renderList(); renderMap(); renderEditor(); renderOrders();
}
function fmtTime(iso) { try { return new Date(iso).toLocaleString("zh-CN", { hour12: false }) + "（本机时区）"; } catch (_) { return iso; } }
function planet(i) { return S.planets.find((p) => p.index === i); }
function modified(p) { return p.configured; }
function pname(p) { return p.zh ? `${p.zh} ${p.en}` : p.en; }

// ---------- list ----------
function filtered() {
  const q = $("q").value.trim().toLowerCase(), o = $("fOwner").value;
  return S.planets.filter((p) => {
    if (o && String(p.owner) !== o) return false;
    if ($("fMod").checked && !modified(p)) return false;
    if ($("fEff").checked && !p.effects.length) return false;
    if ($("fCamp").checked && !p.campaign) return false;
    if (!q) return true;
    return String(p.index) === q || p.zh.toLowerCase().includes(q) || p.en.toLowerCase().includes(q) || p.sector.toLowerCase().includes(q);
  });
}
function renderList() {
  const box = $("list"); box.replaceChildren();
  for (const p of filtered()) {
    box.append(el("div", { class: "prow" + (p.index === sel ? " sel" : "") + (modified(p) ? " mod" : ""), onclick: () => pick(p.index) },
      el("span", { class: "idx" }, "#" + p.index),
      el("span", { class: "pn" }, p.zh || p.en, el("small", {}, p.zh ? p.en : ""),
        p.campaign ? el("span", { class: "cbadge t" + p.campaignType, title: campTitle(p) }, CBADGE[p.campaignType] || "⚔ 战役") : null),
      el("span", { class: "own o" + p.owner }, OWN[p.owner] || p.owner),
      el("span", { class: "ec" }, p.effects.length ? p.effects.length + " 效果" : "")));
  }
}
for (const id of ["q", "fOwner", "fMod", "fEff", "fCamp"]) $(id).addEventListener("input", () => { renderList(); renderMap(); });

// ---------- map ----------
function renderMap() {
  const svg = $("svg"); svg.replaceChildren();
  const NS = "http://www.w3.org/2000/svg";
  const show = new Set(filtered().map((p) => p.index));
  for (const p of S.planets) {
    if (p.x === null || p.x === undefined) continue;
    const c = document.createElementNS(NS, "circle");
    c.setAttribute("cx", p.x); c.setAttribute("cy", -p.y);
    c.setAttribute("r", p.index === sel ? 0.03 : (p.effects.length ? 0.019 : 0.013));
    c.setAttribute("class", "o" + p.owner);
    c.setAttribute("opacity", show.has(p.index) ? 1 : 0.15);
    if (modified(p)) c.classList.add("mod");
    if (p.index === sel) c.classList.add("sel");
    c.style.cursor = "pointer";
    c.addEventListener("click", () => pick(p.index));
    const t = document.createElementNS(NS, "title"); t.textContent = `#${p.index} ${pname(p)} · ${OWN[p.owner] || ""} · ${p.effects.length} 效果`;
    c.append(t); svg.append(c);
  }
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  if (tab !== "orders" && b.dataset.tab === "orders" && draft && sel !== null && dirty() && !confirm("当前星球有未保存的修改，切换到指令页将留在未保存状态。继续？")) return;
  if (tab === "orders" && b.dataset.tab !== "orders" && oDraft && oDirty() && !confirm("当前指令有未保存的修改，切换页面将留在未保存状态。继续？")) return;
  tab = b.dataset.tab; document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
  $("list").classList.toggle("hidden", tab !== "list");
  $("map").classList.toggle("hidden", tab !== "map");
  $("planetFilters").classList.toggle("hidden", tab === "orders");
  $("ordersPane").classList.toggle("hidden", tab !== "orders");
  showRightPane();
  if (tab === "map") renderMap();
  if (tab === "orders") renderOrders();
}));

// ---------- editor ----------
function pick(i) {
  if (draft && sel !== null && dirty() && !confirm("当前星球有未保存的修改，放弃？")) return;
  sel = i; const p = planet(i); draft = freshDraft(p);
  renderList(); renderMap(); renderEditor();
}
function dirty() { const p = planet(sel); return p && (draft.owner !== p.owner || draft.effects.join() !== p.effects.join() || campKey(draft.camp) !== campKey(campFrom(p))); }
function campKey(c) { return c.on ? JSON.stringify(c) : "off"; }

// ---------- campaign (CPV model) ----------
function campFrom(p) {
  const c = p.campaignConfig || {};
  const on = c.campaign === true || c.force_open === true;
  return { on, type: c.campaign_type ?? 0, race: c.campaign_race ?? (on ? 0 : ([2, 3, 4].includes(p.owner) ? p.owner : 0)), count: c.campaign_count ?? 20,
    src: c.defense_source ?? -1, hours: c.defense_hours ?? 48, level: c.defense_level ?? 20, dcount: c.defense_count ?? 38,
    init: c.initialize_regions === true, open: c.open_regions === true, force: c.force_open === true };
}
function freshDraft(p) { return { owner: p.owner, effects: [...p.effects], camp: campFrom(p) }; }
function campTitle(p) {
  return p.campaigns.map((c) => `${CTYPE[c.type] || "类型 " + c.type} · 阵营 ${OWN[c.race] || c.race} · ${c.count} 任务 · id ${c.id}`).join("\n");
}
function fmtLeft(sec) { const h = sec / 3600; return h >= 1 ? h.toFixed(1) + " 小时" : Math.round(sec / 60) + " 分钟"; }
function intIn(v, lo, hi) { return Number.isInteger(v) && v >= lo && v <= hi; }
function campChecks(p) {
  // Same rules as CPV normalize_targets / apply_defense (server checks again on save).
  const c = draft.camp, out = [];
  if (!c.on) {
    if ([2, 3, 4].includes(draft.owner) && !p.campaigns.length) out.push(["info", `归属是${OWN[draft.owner]}：保存后服务器自动加一条标准解放战役（阵营${OWN[draft.owner]}，任务数 20）。`]);
    return out;
  }
  if (!intIn(c.count, 1, 1000)) out.push(["err", "任务数要在 1 到 1000 之间"]);
  if (c.init && ![2, 3, 4].includes(c.race)) out.push(["err", "初始化分区需要明确选择作战敌人（不能是自动推断）"]);
  if (c.type === 4) {
    if (draft.owner !== 1) out.push(["err", "防守战役需要超级地球归属：把「归属」改回超级地球"]);
    if (![2, 3, 4].includes(c.race)) out.push(["err", "防守战役要明确选择敌人阵营"]);
    if (c.src < 0 || c.src === p.index) out.push(["err", "请选择另一颗敌方星球作为进攻来源"]);
    else { const s = planet(c.src); if (!s) out.push(["err", `进攻来源 #${c.src} 不在本次战况中`]);
      else if (s.owner !== c.race) out.push(["err", `进攻来源 #${c.src} 当前归属${OWN[s.owner] || s.owner}，与所选敌人阵营${OWN[c.race] || "?"}不符`]); }
    if (!intIn(c.hours, 1, 168)) out.push(["err", "防守时长要在 1 到 168 小时之间"]);
    if (!intIn(c.level, 1, 1000)) out.push(["err", "强度要在 1 到 1000 之间"]);
    if (!intIn(c.dcount, 1, 1000)) out.push(["err", "防守任务数要在 1 到 1000 之间"]);
    if (p.defense && !p.defenseState) out.push(["warn", "这颗星已有官方防守事件：保存后沿用它的时间，或改用其他星球"]);
  } else {
    if (c.type === 3 && !p.regionDefs && !p.regions.length) out.push(["warn", "这颗星没有原生分区定义，城市分区战会自动改成标准解放"]);
    if (p.regionDefs && !c.init) out.push(["info", `这颗星有 ${p.regionDefs} 个官方城市定义：按 CPV 规则会自动初始化分区（归属=敌人阵营）。只能改状态，不能改位置或数量`]);
    if (c.force) out.push(["info", "强制开放：归属会改成敌人阵营" + (c.race ? `（${OWN[c.race]}）` : "（自动推断，推断不出就用虫族）")]);
    else if (draft.owner === 1) out.push(["warn", "归属还是超级地球：解放战役一般要把归属改成敌方，或勾选「强制开放」"]);
  }
  const notes = p.campaignNotes || [];
  if ((c.init || c.open) && !p.regionDefs && !p.regions.length && !notes.some((n) => n.includes("分区"))) out.push(["warn", "这颗星没有分区，分区开关不起作用"]);
  for (const n of notes) out.push(["warn", "服务器（按已保存的配置）：" + n]);
  return out;
}

function renderOfficialRegions(p) {
  const box = $("cRegions");
  const defs = p.officialRegions || [];
  if (!defs.length) { box.classList.add("hidden"); box.replaceChildren(); return; }
  box.classList.remove("hidden");
  box.replaceChildren();
  const live = Object.fromEntries((p.regions || []).map((r) => [r.regionIndex, r]));
  box.append(el("div", { class: "cregion-caption" }, `官方城市（WarInfo 定义，共 ${defs.length} 个；位置由客户端模板决定）`));
  const tbl = el("table", { class: "cregion-table" });
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  for (const h of ["城市", "分区", "规格", "settingsHash", "归属", "血量", "可进入"]) hr.append(el("th", {}, h));
  thead.append(hr); tbl.append(thead);
  const tb = document.createElement("tbody");
  for (const d of defs) {
    const s = live[d.regionIndex];
    const tr = document.createElement("tr");
    tr.append(el("td", {}, d.name || "（未知名）"));
    tr.append(el("td", {}, String(d.regionIndex)));
    tr.append(el("td", {}, d.sizeZh || d.size || (d.regionSize == null ? "—" : "规格 " + d.regionSize)));
    tr.append(el("td", { class: "hash" }, d.settingsHash == null ? "—" : String(d.settingsHash)));
    tr.append(el("td", {}, s ? (OWN[s.owner] || String(s.owner)) : "（尚未写入 Status）"));
    tr.append(el("td", {}, s && s.health != null ? Number(s.health).toLocaleString() : "—"));
    tr.append(el("td", {}, s ? (s.isAvailable ? "是" : "否") : "—"));
    tb.append(tr);
  }
  tbl.append(tb);
  box.append(tbl);
}
function renderCamp(p) {
  const c = draft.camp;
  $("cOn").checked = c.on; $("cBody").classList.toggle("off", !c.on);
  $("cType").value = String(c.type); $("cRace").value = String(c.race);
  $("cCount").value = c.count; $("cHours").value = c.hours; $("cLevel").value = c.level; $("cDCount").value = c.dcount;
  $("cInit").checked = c.init; $("cOpen").checked = c.open; $("cForce").checked = c.force && c.type !== 4;
  $("cForce").disabled = c.type === 4;
  $("cDef").classList.toggle("hidden", c.type !== 4);
  $("cHp").textContent = intIn(c.level, 1, 1000) ? ` 血量上限 ${(c.level * 50000).toLocaleString()}` : "";
  const src = $("cSrc"); src.replaceChildren();
  if (![2, 3, 4].includes(c.race)) src.append(el("option", { value: -1 }, "先选敌人阵营"));
  else {
    const near = new Set([...(p.waypoints || []), ...S.planets.filter((x) => (x.waypoints || []).includes(p.index)).map((x) => x.index)]);
    const opts = S.planets.filter((x) => x.owner === c.race && x.index !== p.index)
      .sort((a, b) => (near.has(b.index) - near.has(a.index)) || a.index - b.index);
    src.append(el("option", { value: -1 }, opts.length ? `选择${OWN[c.race]}星球（${opts.length} 颗）` : `没有${OWN[c.race]}星球`));
    for (const x of opts) src.append(el("option", { value: x.index, selected: x.index === c.src }, `#${x.index} ${pname(x)}${near.has(x.index) ? "（相邻）" : ""}`));
    if (c.src >= 0 && !opts.some((x) => x.index === c.src)) src.append(el("option", { value: c.src, selected: true }, `#${c.src}（归属不符）`));
  }
  const live = p.campaigns.length ? p.campaigns.map((x) => `当前：${CTYPE[x.type] || "类型 " + x.type} · ${OWN[x.race] || x.race} · ${x.count} 任务`).join("；") : "当前无战役";
  $("cLive").textContent = live + (p.defense ? ` · 防守剩 ${fmtLeft(p.defense.left)}（来源 ${p.defense.sources.map((s) => "#" + s).join(",") || "?"}）` : "");
  $("btnRestart").classList.toggle("hidden", !(c.type === 4 && p.defenseState));
  renderOfficialRegions(p);
  const box = $("cMsgs"); box.replaceChildren();
  const checks = campChecks(p);
  for (const [k, m] of checks) box.append(el("li", { class: k }, m));
  return checks.some(([k]) => k === "err");
}
function campBody() {
  const c = draft.camp; if (!c.on) return null;
  const b = { campaign: true, campaign_type: c.type, campaign_race: c.race, campaign_count: c.count };
  if (c.type === 4) Object.assign(b, { defense_source: c.src, defense_hours: c.hours, defense_level: c.level, defense_count: c.dcount });
  if (c.init) b.initialize_regions = true; if (c.open) b.open_regions = true; if (c.force && c.type !== 4) b.force_open = true;
  return b;
}
const campInputs = { cType: ["type", Number], cRace: ["race", Number], cCount: ["count", Number], cSrc: ["src", Number], cHours: ["hours", Number],
  cLevel: ["level", Number], cDCount: ["dcount", Number], cInit: ["init", null], cOpen: ["open", null], cForce: ["force", null], cOn: ["on", null] };
for (const [id, [key, conv]] of Object.entries(campInputs)) $(id).addEventListener(conv ? "input" : "change", (e) => {
  if (!draft) return;
  draft.camp[key] = conv ? conv(e.target.value) : e.target.checked;
  if (key === "on" && draft.camp.on && !draft.camp.race && [2, 3, 4].includes(draft.owner)) draft.camp.race = draft.owner;
  if (key === "type" && draft.camp.type === 4) { draft.camp.force = false; if (draft.owner !== 1) toast("防守战役要求归属超级地球", true); }
  if (key === "race" && draft.camp.src >= 0) { const s = planet(draft.camp.src); if (!s || s.owner !== draft.camp.race) draft.camp.src = -1; }
  renderEditor();
});
$("btnRestart").addEventListener("click", async () => {
  if (!confirm(`重新开始 #${sel} 的防守？开始和到期时间会从现在重新计算。`)) return;
  try { const r = await api("POST", "/campaign/restart", { index: sel }); toast(r.restarted ? `已重新开始，sequence ${r.sequence}` : "没有可重置的防守"); await load(true); }
  catch (err) { if (err.message !== "401") toast("重置失败：" + err.message, true); }
});
function partnerOf(id) { for (const [a, b] of S.pairs || []) { if (a === id) return b; if (b === id) return a; } return null; }

const NO_MISSIONS = new Set([1228, 1229, 1230, 1241, 1252, 1352, 1418, 1190]);
function missingPairs(ids) {
  const have = new Set(ids), miss = [];
  for (const [a, b] of S.pairs || []) {
    if (have.has(a) !== have.has(b)) miss.push(have.has(a) ? b : a);
  }
  return miss;
}
function effectWarns(p, d) {
  const msgs = [];
  const unknown = [...new Set(d.effects.filter((id) => !effById.has(id)))];
  if (unknown.length) msgs.push(`未登记的效果 ID（仍会保存）：${unknown.join("、")}。游戏里可能没有效果。`);
  const risky = [...new Set(d.effects.filter((id) => (effById.get(id) || {}).risk))];
  if (risky.length) msgs.push(`${risky.join("、")} 在 HellForge 用的游戏 build 25480438 上可能缺少文本或资源（紫色问号/崩溃风险）。先单独找一颗星，主机和客机一起测。`);
  const suppress = [...new Set(d.effects.filter((id) => NO_MISSIONS.has(id)))];
  if (suppress.length) msgs.push(`${suppress.join("、")} 可能导致该星不出任务。`);
  const cap = S.maxPerPlanet || 32;
  if (d.effects.length > cap) msgs.push(`已经 ${d.effects.length} 条，超过常见上限 ${cap}，保存时仍会全部保留。`);
  const miss = missingPairs(d.effects);
  if (miss.length) msgs.push(`缺少配对效果 ${miss.map((i) => "#" + i).join("、")}（不会自动添加，可点「补上缺失的配对」）。`);
  const strains = d.effects.filter((id) => [1430, 1431, 1433, 1434, 1303, 1310].includes(id));
  if (strains.length && d.owner !== 2) msgs.push("变种效果一般要放在虫族星球上。");
  if (!p.campaign && !d.camp.on && d.owner === 1) msgs.push("这颗星没有战役，玩家进不了任务；要打的话把归属改成敌方，或在「战役」里开一场。");
  return msgs;
}
function addEffectId(raw) {
  if (!draft) return;
  const id = Number(raw);
  if (!Number.isInteger(id)) { toast("请输入整数效果 ID", true); return; }
  draft.effects.push(id);
  const mate = partnerOf(id);
  if (mate !== null && !draft.effects.includes(mate)) toast(`#${id} 通常和 #${mate} 成对。不会自动添加，需要的话请点「补上缺失的配对」。`);
  $("eCustomId").value = "";
  renderEditor();
}
$("btnAddId").addEventListener("click", () => addEffectId($("eCustomId").value.trim()));
$("eCustomId").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addEffectId($("eCustomId").value.trim()); } });
$("btnAddPairs").addEventListener("click", () => {
  if (!draft) return;
  const miss = missingPairs(draft.effects);
  if (!miss.length) { toast("当前没有缺失的配对"); return; }
  draft.effects.push(...miss);
  toast("已补上 " + miss.map((i) => "#" + i).join("、") + "。保存后才会写入快照。");
  renderEditor();
});
$("setAutoPair").addEventListener("change", (e) => saveSetting({ autoPairEffects: e.target.checked }));

function renderEditor() {
  const p = sel === null ? null : planet(sel);
  if (tab === "orders") { $("empty").classList.add("hidden"); $("editor").classList.add("hidden"); return; }
  $("empty").classList.toggle("hidden", !!p); $("editor").classList.toggle("hidden", !p);
  $("orderEmpty").classList.add("hidden"); $("orderEditor").classList.add("hidden");
  if (!p) return;
  $("pName").textContent = `#${p.index} ${pname(p)}`;
  $("pMeta").textContent = `星区 ${p.sector || "?"} · 地貌 ${p.biome || "?"} · 底图归属 ${OWN[p.baseOwner] || p.baseOwner} · ${p.campaign ? "有战役" : "无战役（不出任务）"}${p.configured ? " · 已在 config.json 里修改" : ""}`;
  const so = $("pOwner"); so.replaceChildren();
  for (const k of [1, 2, 3, 4]) so.append(el("option", { value: k, selected: draft.owner === k }, OWN[k] + (k === p.baseOwner ? "（底图）" : "")));
  $("pOwnerHint").textContent = draft.owner !== 1 && !draft.camp.on && !p.campaign ? "改成敌方后，服务器会自动加一条标准解放战役" : "";
  const chips = $("pEffects"); chips.replaceChildren();
  for (const id of draft.effects) {
    const e = effById.get(id) || { zh: "未定义 #" + id, type: "?" };
    const isBase = p.baseEffects.includes(id);
    chips.append(el("span", { class: "chip " + (isBase ? "base" : "add"), title: `${e.en || ""} ${e.community ? "· " + e.community : ""} · valueTypes ${JSON.stringify(e.valueTypes)} values ${JSON.stringify(e.values)}${isBase ? " · 底图原有" : " · 新增"}` },
      el("b", {}, id), e.zh, el("b", {}, "t" + e.type), e.risk ? el("span", { class: "risk" }, "旧版HF未核实") : null,
      el("button", { class: "ghost", title: "移除这条", onclick: () => {
        const ix = draft.effects.indexOf(id);
        if (ix >= 0) draft.effects.splice(ix, 1);
        renderEditor(); } }, "×")));
  }
  if (!draft.effects.length) chips.append(el("span", { class: "hint" }, "无效果"));
  const cap = S.maxPerPlanet || 32;
  const cnt = $("pCount");
  cnt.textContent = draft.effects.length > cap ? `${draft.effects.length} 条（建议最多 ${cap}）` : `${draft.effects.length} 条`;
  cnt.classList.toggle("full", draft.effects.length > cap);
  const w = $("pWarn"); const msgs = effectWarns(p, draft);
  w.textContent = msgs.join(" "); w.classList.toggle("hidden", !msgs.length);
  const campBad = renderCamp(p);
  $("btnSave").disabled = !dirty() || campBad;
  $("btnSave").title = campBad ? "先解决「战役」里的红色问题" : "";
  renderPicker();
}
$("pOwner").addEventListener("change", (e) => { draft.owner = Number(e.target.value); renderEditor(); });
$("btnUndo").addEventListener("click", () => { const p = planet(sel); draft = freshDraft(p); renderEditor(); });
$("btnSave").addEventListener("click", async () => {
  const p = planet(sel);
  try {
    const r = await api("POST", "/planet", { index: sel, owner: draft.owner === p.baseOwner ? null : draft.owner, effects: draft.effects, campaign: campBody() });
    const warn = (r.warnings || []).length ? " 注意：" + r.warnings.join("；") : "";
    toast(`已保存 #${sel}，sequence ${r.sequence}。玩家约 1 分钟内看到。${warn}`, !!warn); await load(true);
  } catch (err) { if (err.message !== "401") toast("保存失败：" + err.message, true); }
});
$("btnReset").addEventListener("click", async () => {
  if (!confirm(`把 #${sel} 恢复为底图（删除 config.json 里这颗星的修改）？`)) return;
  try { const r = await api("POST", "/planet/reset", { index: sel }); toast(r.unchanged ? "本来就是底图" : `已重置，sequence ${r.sequence}`); await load(true); }
  catch (err) { if (err.message !== "401") toast("重置失败：" + err.message, true); }
});

// ---------- picker ----------
function fillPickerFilters() {
  const g = $("eGroup"), t = $("eType"), gv = g.value, tv = t.value;
  const groups = [...new Set(S.effects.map((e) => e.group))].sort();
  const types = [...new Set(S.effects.map((e) => e.type))].sort((a, b) => a - b);
  g.replaceChildren(el("option", { value: "" }, "全部分类"), ...groups.map((x) => el("option", { value: x }, `${x}（${S.effects.filter((e) => e.group === x).length}）`)));
  t.replaceChildren(el("option", { value: "" }, "全部类型"), ...types.map((x) => el("option", { value: x }, "type " + x)));
  g.value = gv; t.value = tv;
}
function renderPicker() {
  const box = $("picker"); box.replaceChildren();
  const q = $("eq").value.trim().toLowerCase(), g = $("eGroup").value, t = $("eType").value, hide = $("eHideRisk").checked;
  const rows = S.effects.filter((e) => (!g || e.group === g) && (!t || String(e.type) === t) && !(hide && e.risk) &&
    (!q || String(e.id) === q || String(e.id).startsWith(q) && /^\d+$/.test(q) || (e.zh + " " + e.en + " " + e.community).toLowerCase().includes(q)));
  const byGroup = new Map();
  for (const e of rows) { if (!byGroup.has(e.group)) byGroup.set(e.group, []); byGroup.get(e.group).push(e); }
  for (const [grp, list] of [...byGroup.entries()].sort()) {
    box.append(el("div", { class: "ghead" }, `${grp} · ${list.length}`));
    for (const e of list) {
      const has = draft.effects.includes(e.id);
      box.append(el("div", { class: "erow" + (has ? " has" : ""), title: `valueTypes ${JSON.stringify(e.valueTypes)} values ${JSON.stringify(e.values)}`,
        onclick: () => {
          if (has) return;
          draft.effects.push(e.id);
          const mate = partnerOf(e.id);
          if (mate !== null && !draft.effects.includes(mate)) toast(`#${e.id} 通常和 #${mate} 成对。不会自动添加，需要的话请点「补上缺失的配对」。`);
          renderEditor(); } },
        el("span", { class: "idx" }, e.id), el("span", { class: "etype" }, "t" + e.type),
        el("span", {}, e.zh, el("small", {}, " " + (e.en || ""))), e.risk ? el("span", { class: "risk" }, "旧版HF未核实") : el("span", {})));
    }
  }
  if (!rows.length) box.append(el("div", { class: "emptyhint" }, "没有匹配的效果"));
}
for (const id of ["eq", "eGroup", "eType", "eHideRisk"]) $(id).addEventListener("input", renderPicker);

// ---------- header actions ----------
async function saveSetting(body) {
  try { const r = await api("POST", "/settings", body); toast(`已保存设置，sequence ${r.sequence}`); await load(true); }
  catch (err) { if (err.message !== "401") toast("设置失败：" + err.message, true); }
}
$("setBase").addEventListener("change", (e) => saveSetting({ base: e.target.value }));
$("setScope").addEventListener("change", (e) => saveSetting({ gweScope: e.target.value }));
$("btnReload").addEventListener("click", () => load(true).then(() => toast("已刷新")).catch((e) => toast(e.message, true)));
$("btnLogout").addEventListener("click", () => logout(""));
$("btnExport").addEventListener("click", async () => {
  try { const cfg = await api("GET", "/config"); download("config.json", JSON.stringify(cfg, null, 2) + "\n"); }
  catch (err) { if (err.message !== "401") toast(err.message, true); }
});
$("fileImport").addEventListener("change", async (e) => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  let cfg; try { cfg = JSON.parse(await f.text()); } catch (_) { toast("不是合法的 JSON", true); return; }
  if (!confirm(`用 ${f.name} 覆盖服务器的 config.json？（旧文件会备份到 data/config-backups/）`)) return;
  try { const r = await api("PUT", "/config", cfg); toast(`已导入，sequence ${r.sequence}`); await load(); }
  catch (err) { if (err.message !== "401") toast("导入失败：" + err.message, true); }
});
$("btnPreview").addEventListener("click", async () => {
  try {
    const r = await api("GET", "/preview");
    const c = r.counts;
    const body = $("dlgBody"); body.replaceChildren(
      el("p", { class: r.ok ? "ok" : "bad" }, r.ok ? "✔ 快照有效：HellForge 后端会接受，所有星球效果 ID 都有定义。" : "✘ 有问题：" + [...r.problems, r.undefined.length ? "未定义 ID " + r.undefined.join(",") : ""].join("；")),
      el("p", {}, `sequence ${c.sequence} · 战争秒 ${c.time} · 定义 ${c.gwe} · 星球效果 ${c.planetActiveEffects} · 主令 ${c.assignments} · 新闻 ${c.news}`),
      r.over32.length ? el("p", { class: "warn" }, "超过 32 条的星球（已保留，仅提示）：" + r.over32.join(",")) : null,
      (r.undefined || []).length ? el("p", { class: "warn" }, "快照中未登记定义的效果 ID（已保留，仅提示）：" + r.undefined.join(",")) : null,
      r.risk.length ? el("p", { class: "risk" }, "用到 build 25480438 风险 ID：" + r.risk.join(", ")) : null,
      el("button", { onclick: () => download("snapshot.json", JSON.stringify(r.snapshot)) }, "下载完整快照"),
      el("pre", {}, JSON.stringify({ ...r.snapshot, galacticWarEffects: `[${c.gwe} 条，下载查看]`, warInfo: "{…}", status: { ...r.snapshot.status, planetStatus: "[…]", planetRegions: "[…]", planetAttacks: "[…]" } }, null, 2)));
    $("dlgTitle").textContent = "快照预览（= 玩家拉到的 /v1/snapshot）"; $("dlg").showModal();
  } catch (err) { if (err.message !== "401") toast(err.message, true); }
});
$("dlgClose").addEventListener("click", () => $("dlg").close());
function download(name, text) {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: "application/json" })), download: name });
  document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}
window.addEventListener("beforeunload", (e) => { if ((draft && sel !== null && dirty()) || (oDraft && oDirty())) { e.preventDefault(); e.returnValue = ""; } });

if (token()) load().then(() => { $("login").classList.add("hidden"); $("app").classList.remove("hidden"); }).catch(() => {});


// ---------- orders (重要指令 / 次要命令 / 战略机遇 / 战略要务) ----------
const KIND_HELP = {
  major: "重要指令走官方 War 接口，setting.type = 4，标题为「重要指令 / MAJOR ORDER」（已用官方实时样本核实）。保存后会按战争钟对 expiresIn 倒计时。默认配套新闻，并生成一条 globalEvent 简报（无过场影像 id，以免缺失资源）。",
  minor: "次要命令的标题和投递方式是【推断】：Wiki 写明它与重要指令并行、没有标准简报弹窗、改由 Dispatch 通知，但没有抓到过官方原始 assignment JSON。按战争级 type 4 写入快照，不是个人指令（个人指令走 /v2/Assignment/Player，当前战争服务器发不了）。",
  opportunity: "战略机遇的标题和投递方式是【推断】：Wiki 年谱与「到期守住某星」的玩法已记录，同样没有官方原始 assignment 样本。默认不生成简报弹窗，只发配套新闻。",
  imperative: "战略要务的新闻标题「NEW STRATEGIC IMPERATIVE / 新战略要务」已在官方 NewsFeed 核实；assignment 的 overrideTitle / type 4 写法仍是【推断】，与战略机遇同一套投递。"
};
const RACES = [{v:0,n:"任意阵营"},{v:2,n:"虫族"},{v:3,n:"机器人"},{v:4,n:"光能者"}];

function orderKinds() { return (S.orders && S.orders.kinds) || []; }
function kindMeta(id) { return orderKinds().find((k) => k.id === id) || orderKinds()[0] || {id:"major", zh:"重要指令", title_zh:"重要指令", title_en:"MAJOR ORDER", inferred:false, default_hours:72, default_medals:40, briefing:true}; }
function orderById(id) { return (S.orders.assignments || []).find((a) => a.id32 === id); }
function showRightPane() {
  const onOrders = tab === "orders";
  $("empty").classList.toggle("hidden", onOrders || sel !== null);
  $("editor").classList.toggle("hidden", onOrders || sel === null);
  $("orderEmpty").classList.toggle("hidden", !onOrders || oDraft);
  $("orderEditor").classList.toggle("hidden", !onOrders || !oDraft);
}

function defaultTitle(kind, lang) { const m = kindMeta(kind); return lang === "en" ? m.title_en : m.title_zh; }
function freshOrder(kind) {
  const m = kindMeta(kind || "major");
  return {
    _kind: m.id, _lang: "zh", _briefing: !!m.briefing, _news: true, _newsId: null,
    id32: null, title: m.title_zh, brief: "", taskDesc: "", hours: m.default_hours,
    flags: 0, medals: m.default_medals, tasks: [], startTime: S.orders.warTime,
    _flagsManual: false, _hoursManual: false, _medalsManual: false, _titleManual: false
  };
}
function orderFrom(raw) {
  const s = raw.setting || {};
  const left = raw._expiresIn != null ? raw._expiresIn : raw.expiresIn;
  const hours = left > 0 ? Math.max(1, Math.round(left / 3600)) : (kindMeta(raw._kind).default_hours);
  const medals = (s.rewards && s.rewards[0] && s.rewards[0].amount) || (s.reward && s.reward.amount) || 0;
  return {
    _kind: raw._kind || "major", _lang: raw._lang || (/[A-Z]{3,}/.test(s.overrideTitle || "") && !/[\u4e00-\u9fff]/.test(s.overrideTitle || "") ? "en" : "zh"),
    _briefing: raw._briefing !== false && raw._briefing !== undefined ? !!raw._briefing : !!kindMeta(raw._kind || "major").briefing,
    _news: raw._newsId != null, _newsId: raw._newsId || null,
    id32: raw.id32, title: s.overrideTitle || "", brief: s.overrideBrief || "", taskDesc: s.taskDescription || "",
    hours, flags: s.flags || 0, medals, tasks: (s.tasks || []).map(taskFromOfficial),
    startTime: raw.startTime, endsAt: raw.endsAt,
    _flagsManual: true, _hoursManual: true, _medalsManual: true, _titleManual: true
  };
}
function taskFromOfficial(t) {
  const typ = t.type, vals = t.values || [], vtypes = t.valueTypes || [];
  const at = (vt) => { const i = vtypes.indexOf(vt); return i >= 0 ? vals[i] : 0; };
  if (typ === 11) return { tmpl: "liberate", type: 11, planet: at(12) };
  if (typ === 13) return { tmpl: "hold", type: 13, planet: at(12) };
  if (typ === 12) return { tmpl: "defend", type: 12, goal: at(3) || vals[0] || 1, race: at(1), planet: at(12) };
  if (typ === 3) return { tmpl: "kill", type: 3, goal: at(3) || 1, race: at(1), weapon: at(5) };
  return { tmpl: "kill", type: typ, goal: at(3) || 1, race: at(1), planet: at(12), weapon: at(5) };
}
function taskToOfficial(t) {
  if (t.tmpl === "liberate") return { type: 11, values: [1, 1, Number(t.planet)||0], valueTypes: [3, 11, 12] };
  if (t.tmpl === "hold") return { type: 13, values: [1, 1, Number(t.planet)||0], valueTypes: [3, 11, 12] };
  if (t.tmpl === "defend") return { type: 12, values: [Number(t.goal)||1, Number(t.race)||0, t.planet ? 1 : 0, Number(t.planet)||0], valueTypes: [3, 1, 11, 12] };
  return { type: 3, values: [Number(t.race)||0, 1, Number(t.goal)||1, 0, 1, Number(t.weapon)||0, 0, 0, 0, 0], valueTypes: [1, 2, 3, 4, 6, 5, 8, 9, 11, 12] };
}
function suggestedFlags(tasks) {
  const types = tasks.map((t) => t.type);
  if (types.includes(13)) return 1;
  if (types.includes(3)) return 2;
  return 0;
}
function oDirty() {
  if (!oDraft) return false;
  if (oSel === "new") return true;
  const raw = orderById(oSel);
  if (!raw) return true;
  return JSON.stringify(orderPayload(oDraft)) !== JSON.stringify(orderPayload(orderFrom(raw)));
}
function orderPayload(d) {
  const out = {
    _kind: d._kind, _lang: d._lang, _briefing: d._briefing,
    startTime: d.startTime, hours: Number(d.hours) || 1,
    overrideTitle: d.title, overrideBrief: d.brief, taskDescription: d.taskDesc,
    flags: Number(d.flags) || 0, medals: Number(d.medals) || 0,
    tasks: d.tasks.map(taskToOfficial), progress: d.tasks.map(() => 0)
  };
  if (d.id32) out.id32 = d.id32;
  if (d._newsId) out._newsId = d._newsId;
  if (d.endsAt) out.endsAt = d.endsAt;
  return out;
}

function renderOrders() {
  if (!S || !S.orders) return;
  const hint = [];
  const o = S.orders;
  if (o.officialPresent) hint.push(`官方当前还有 ${o.officialPresent} 条指令` + (S.settings.officialAssignments === false ? "（已隐藏，不写入快照）" : "（会写入快照）"));
  if (o.staleOfficialNews) hint.push("已缓存的官方新闻是战争早期的旧条目；附带官方新闻时，从时间戳 0 拉新闻的客户端可能先看到它们。发布自定义新闻时建议关掉「附带官方新闻」，或打开「自定义排在前面」。");
  $("oOfficialHint").textContent = hint.join(" ");
  const box = $("orderList"); box.replaceChildren();
  const rows = o.assignments || [];
  if (!rows.length) box.append(el("div", { class: "emptyhint" }, "还没有自定义指令"));
  for (const a of rows) {
    const k = kindMeta(a._kind);
    const left = a._expiresIn;
    const s = a.setting || {};
    const line = el("div", { class: "orow" + (oSel === a.id32 ? " sel" : "") + (a._expired ? " expired" : ""), onclick: () => pickOrder(a.id32) },
      el("div", {},
        el("span", { class: "kbadge" + (k.inferred ? " inferred" : "") }, k.zh + (k.inferred ? " · 推断" : "")),
        el("span", { class: "otitle" }, s.overrideTitle || ("#" + a.id32)),
        el("small", {}, `id32 ${a.id32} · ${a._expired ? "已到期" : (left != null ? "剩余 " + fmtLeft(left) : "")} · ${(s.tasks||[]).length} 个任务`)),
      el("span", { class: "hint" }, a._briefing ? "简报" : "")
    );
    box.append(line);
  }
  const live = (o.snapshot || []).length, cap = o.max || 16;
  if (rows.length) box.append(el("p", { class: "hint" }, `快照中现有 ${live} / ${cap} 条（含${S.settings.officialAssignments === false ? "已隐藏的" : ""}官方）。`));
  renderOrderEditor();
}

function pickOrder(id) {
  if (oDraft && oDirty() && !confirm("当前指令有未保存的修改，放弃？")) return;
  const raw = orderById(id);
  if (!raw) return;
  oSel = id; oDraft = orderFrom(raw); renderOrders();
}
$("btnNewOrder").addEventListener("click", () => {
  if (oDraft && oDirty() && !confirm("当前指令有未保存的修改，放弃？")) return;
  oSel = "new"; oDraft = freshOrder("major"); renderOrders();
});

function planetOptions(selected) {
  const frag = [];
  frag.push(el("option", { value: "", selected: !selected }, "选择星球"));
  for (const p of S.planets) {
    frag.push(el("option", { value: p.index, selected: Number(selected) === p.index }, `#${p.index} ${pname(p)}`));
  }
  return frag;
}

function renderOrderEditor() {
  showRightPane();
  if (tab !== "orders" || !oDraft) return;
  const d = oDraft, k = kindMeta(d._kind);
  $("oName").textContent = oSel === "new" ? "新建指令" : (d.title || ("指令 #" + d.id32));
  $("oMeta").textContent = k.zh + (k.inferred ? "（格式为推断，尚未用官方 JSON 核实）" : "（标题与 type 已用官方样本核实）") + (d.id32 ? " · id32 " + d.id32 : "");
  const selKind = $("oKind");
  if (!selKind.options.length) {
    for (const m of orderKinds()) selKind.append(el("option", { value: m.id }, m.zh + (m.inferred ? "（推断）" : "")));
  }
  selKind.value = d._kind;
  $("oLang").value = d._lang;
  $("oTitle").value = d.title;
  $("oHours").value = d.hours;
  $("oId32").value = d.id32 || "";
  $("oId32").disabled = oSel !== "new" && !!d.id32;
  $("oBrief").value = d.brief;
  $("oTaskDesc").value = d.taskDesc;
  $("oMedals").value = d.medals;
  $("oFlags").value = d._flagsManual ? d.flags : suggestedFlags(d.tasks);
  if (!d._flagsManual) d.flags = suggestedFlags(d.tasks);
  $("oBriefing").checked = d._briefing;
  $("oNews").checked = d._news;
  $("oNewsBox").classList.toggle("hidden", !d._news);
  if (d._news) {
    const existing = (S.orders.news || []).find((n) => n.id === d._newsId);
    $("oNewsMsg").value = (existing && existing.message) ? existing.message : suggestedNews(d);
  } else {
    $("oNewsMsg").value = "";
  }
  $("oHelp").textContent = KIND_HELP[d._kind] || "";
  $("oTaskCount").textContent = `${d.tasks.length} / ${(S.orders.maxTasks || 8)}`;
  const box = $("oTasks"); box.replaceChildren();
  d.tasks.forEach((t, i) => box.append(taskRow(t, i)));
  if (!d.tasks.length) box.append(el("div", { class: "hint" }, "用上面的按钮添加任务。解放和守住要选星球；击杀类无法根据任务结束报告自动累计进度。"));
  $("btnDeleteOrder").classList.toggle("hidden", oSel === "new");
  $("btnSaveOrder").disabled = d.tasks.length === 0;
}

function taskRow(t, i) {
  const name = {liberate:"解放星球", hold:"到期守住", defend:"防守成功次数（推断）", kill:"击杀敌人"}[t.tmpl] || ("类型 " + t.type);
  const row = el("div", { class: "otask" }, el("span", { class: "tname" }, name));
  if (t.tmpl === "liberate" || t.tmpl === "hold") {
    const sel = el("select", { onchange: (e) => { t.planet = Number(e.target.value); } });
    sel.append(...planetOptions(t.planet));
    row.append(el("label", {}, "星球", sel));
  }
  if (t.tmpl === "defend") {
    row.append(el("label", {}, "成功次数", el("input", { type: "number", min: 1, max: 1000000, value: t.goal || 1, oninput: (e) => { t.goal = Number(e.target.value); } })));
    const race = el("select", { onchange: (e) => { t.race = Number(e.target.value); } });
    for (const r of RACES) race.append(el("option", { value: r.v, selected: Number(t.race||0) === r.v }, r.n));
    row.append(el("label", {}, "阵营", race));
    const ps = el("select", { onchange: (e) => { t.planet = e.target.value === "" ? 0 : Number(e.target.value); } });
    ps.append(...planetOptions(t.planet));
    row.append(el("label", {}, "星球（可选）", ps));
  }
  if (t.tmpl === "kill") {
    row.append(el("label", {}, "击杀数量", el("input", { type: "number", min: 1, max: 1000000000, value: t.goal || 1, oninput: (e) => { t.goal = Number(e.target.value); } })));
    const race = el("select", { onchange: (e) => { t.race = Number(e.target.value); } });
    for (const r of RACES) race.append(el("option", { value: r.v, selected: Number(t.race||0) === r.v }, r.n));
    row.append(el("label", {}, "阵营", race));
    row.append(el("label", {}, "武器 id32（0=不限）", el("input", { type: "number", min: 0, value: t.weapon || 0, oninput: (e) => { t.weapon = Number(e.target.value); } })));
  }
  row.append(el("button", { class: "ghost small", type: "button", onclick: () => { oDraft.tasks.splice(i, 1); if (!oDraft._flagsManual) oDraft.flags = suggestedFlags(oDraft.tasks); renderOrderEditor(); } }, "移除"));
  return row;
}

document.querySelectorAll(".order-templates button").forEach((b) => b.addEventListener("click", () => {
  if (!oDraft) return;
  if (oDraft.tasks.length >= (S.orders.maxTasks || 8)) { toast("每条指令最多 " + (S.orders.maxTasks || 8) + " 个任务", true); return; }
  const tmpl = b.dataset.tmpl;
  const row = tmpl === "liberate" ? { tmpl, type: 11, planet: 0 }
    : tmpl === "hold" ? { tmpl, type: 13, planet: 0 }
    : tmpl === "defend" ? { tmpl, type: 12, goal: 1, race: 0, planet: 0 }
    : { tmpl: "kill", type: 3, goal: 1000, race: 2, weapon: 0 };
  oDraft.tasks.push(row);
  if (!oDraft._flagsManual) oDraft.flags = suggestedFlags(oDraft.tasks);
  renderOrderEditor();
}));

function suggestedNews(d) {
  const m = kindMeta(d._kind);
  const heading = d._lang === "en" ? m.news_en : m.news_zh;
  return `<i=3>${heading}</i>` + (d.brief && d.brief.trim() ? "\n\n" + d.brief.trim() : "");
}

$("oKind").addEventListener("change", () => {
  if (!oDraft) return;
  const prev = kindMeta(oDraft._kind), next = kindMeta($("oKind").value);
  if (!oDraft._titleManual || oDraft.title === prev.title_zh || oDraft.title === prev.title_en || !oDraft.title)
    oDraft.title = oDraft._lang === "en" ? next.title_en : next.title_zh;
  if (!oDraft._hoursManual) oDraft.hours = next.default_hours;
  if (!oDraft._medalsManual) oDraft.medals = next.default_medals;
  oDraft._kind = next.id;
  oDraft._briefing = !!next.briefing;
  renderOrderEditor();
});
$("oLang").addEventListener("change", () => {
  if (!oDraft) return;
  const prevLang = oDraft._lang, next = $("oLang").value, m = kindMeta(oDraft._kind);
  if (!oDraft._titleManual || oDraft.title === (prevLang === "en" ? m.title_en : m.title_zh))
    oDraft.title = next === "en" ? m.title_en : m.title_zh;
  oDraft._lang = next;
  if (oDraft._news) $("oNewsMsg").value = suggestedNews(oDraft);
  renderOrderEditor();
});
$("oTitle").addEventListener("input", (e) => { if (!oDraft) return; oDraft.title = e.target.value; oDraft._titleManual = true; });
$("oHours").addEventListener("input", (e) => { if (!oDraft) return; oDraft.hours = Number(e.target.value); oDraft._hoursManual = true; oDraft.endsAt = undefined; });
$("oBrief").addEventListener("input", (e) => { if (!oDraft) return; oDraft.brief = e.target.value; if (oDraft._news) $("oNewsMsg").value = suggestedNews(oDraft); });
$("oTaskDesc").addEventListener("input", (e) => { if (!oDraft) return; oDraft.taskDesc = e.target.value; });
$("oMedals").addEventListener("input", (e) => { if (!oDraft) return; oDraft.medals = Number(e.target.value); oDraft._medalsManual = true; });
$("oFlags").addEventListener("input", (e) => { if (!oDraft) return; oDraft.flags = Number(e.target.value); oDraft._flagsManual = true; });
$("oId32").addEventListener("input", (e) => { if (!oDraft || (oSel !== "new" && oDraft.id32)) return; const n = Number(e.target.value); oDraft.id32 = n > 0 ? n : null; });
$("oBriefing").addEventListener("change", (e) => { if (!oDraft) return; oDraft._briefing = e.target.checked; });
$("oNews").addEventListener("change", (e) => { if (!oDraft) return; oDraft._news = e.target.checked; if (e.target.checked && !$("oNewsMsg").value) $("oNewsMsg").value = suggestedNews(oDraft); renderOrderEditor(); });

$("btnUndoOrder").addEventListener("click", () => {
  if (oSel === "new") oDraft = freshOrder(oDraft ? oDraft._kind : "major");
  else { const raw = orderById(oSel); oDraft = raw ? orderFrom(raw) : freshOrder("major"); }
  $("oNewsMsg").value = ""; renderOrderEditor();
});
$("btnDeleteOrder").addEventListener("click", async () => {
  if (oSel === "new" || !oDraft) return;
  if (!confirm("删除这条自定义指令？配套新闻（若有）会一并删除。")) return;
  const keep = (S.orders.assignments || []).filter((a) => a.id32 !== oSel);
  const dropNews = oDraft._newsId;
  const news = (S.orders.news || []).filter((n) => n.id !== dropNews);
  try {
    const r = await api("POST", "/orders", { assignments: keep, news });
    toast(warnToast("已删除", r)); oSel = null; oDraft = null; await load(true);
  } catch (err) { if (err.message !== "401") toast("删除失败：" + err.message, true); }
});
$("btnSaveOrder").addEventListener("click", async () => {
  if (!oDraft) return;
  if (!oDraft.tasks.length) { toast("请先添加任务", true); return; }
  if (oDraft.tasks.some((t) => (t.tmpl === "liberate" || t.tmpl === "hold") && !t.planet)) { toast("解放/守住任务请选择星球", true); return; }
  const payload = orderPayload(oDraft);
  if (oSel !== "new") payload.id32 = oSel;
  const list = (S.orders.assignments || []).map((a) => a.id32 === payload.id32 ? payload : a);
  if (oSel === "new") list.push(payload);
  let news = (S.orders.news || []).map((n) => ({ ...n }));
  if (oDraft._news) {
    const nid = oDraft._newsId || nextNewsId(news);
    payload._newsId = nid;
    const item = { id: nid, published: S.orders.warTime, type: 0, tagIds: [], message: $("oNewsMsg").value || suggestedNews(oDraft) };
    const ix = news.findIndex((n) => n.id === nid);
    if (ix >= 0) news[ix] = item; else news.push(item);
  } else if (oDraft._newsId) {
    news = news.filter((n) => n.id !== oDraft._newsId);
    delete payload._newsId;
  }
  // replace the edited slot again now that _newsId may have been set
  const list2 = list.map((a) => (a.id32 && payload.id32 && a.id32 === payload.id32 && a !== payload) ? payload : a);
  if (oSel === "new" && !list2.includes(payload)) {
    /* already pushed */
  }
  try {
    const r = await api("POST", "/orders", { assignments: list, news });
    toast(warnToast("指令已保存，玩家约 1 分钟内看到", r), !!(r.warnings || []).length);
    const saved = (r.assignments || []).find((a) => a.id32 === payload.id32) || (r.assignments || []).at(-1);
    oSel = saved ? saved.id32 : oSel; oDraft = null; await load(true);
  } catch (err) { if (err.message !== "401") toast("保存失败：" + err.message, true); }
});
function nextNewsId(news) {
  const used = news.map((n) => n.id).filter((x) => typeof x === "number");
  return Math.max(9000, ...used, 9000) + 1;
}
function warnToast(head, r) { return head + `，sequence ${r.sequence}` + ((r.warnings || []).length ? "。注意：" + r.warnings.join("；") : ""); }

$("oOfficialAsg").addEventListener("change", (e) => saveSetting({ officialAssignments: e.target.checked }));
$("oOfficialNews").addEventListener("change", (e) => saveSetting({ officialNews: e.target.checked }));
$("oConfigFirst").addEventListener("change", (e) => saveSetting({ configFirst: e.target.checked }));


// ---------- appearance: theme / glass / accent (localStorage; not secret) ----------
const ACCENTS = ["#a78bfa", "#60a5fa", "#34d399", "#f2c94c", "#fb7185", "#f97316", "#22d3ee"];
const pref = Object.assign({ mode: "dark", glass: "frosted", accent: ACCENTS[0], stars: true },
  (() => { try { return JSON.parse(localStorage.getItem("hfwarLook") || "{}"); } catch (_) { return {}; } })());
const mq = window.matchMedia("(prefers-color-scheme: light)");
function inkFor(hex) { const n = parseInt(hex.slice(1), 16); const l = (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255; return l > 0.6 ? "#14121f" : "#ffffff"; }
function applyLook() {
  const root = document.documentElement;
  root.dataset.theme = pref.mode === "auto" ? (mq.matches ? "light" : "dark") : pref.mode;
  root.dataset.glass = pref.glass;
  if (!/^#[0-9a-f]{6}$/i.test(pref.accent)) pref.accent = ACCENTS[0];
  root.style.setProperty("--accent", pref.accent);
  root.style.setProperty("--accent-ink", inkFor(pref.accent));
  document.querySelectorAll("#segMode button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.mode));
  document.querySelectorAll("#segGlass button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.glass));
  document.querySelectorAll("#accents button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.accent));
  $("accentPick").value = pref.accent; $("starsOn").checked = pref.stars;
  localStorage.setItem("hfwarLook", JSON.stringify(pref));
  stars.reset();
}
ACCENTS.forEach((c, i) => $("accents").append(el("button", { class: "a" + i, "data-v": c, title: c, onclick: () => { pref.accent = c; applyLook(); } })));
document.querySelectorAll("#segMode button").forEach((b) => b.addEventListener("click", () => { pref.mode = b.dataset.v; applyLook(); }));
document.querySelectorAll("#segGlass button").forEach((b) => b.addEventListener("click", () => { pref.glass = b.dataset.v; applyLook(); }));
$("accentPick").addEventListener("input", (e) => { pref.accent = e.target.value; applyLook(); });
$("starsOn").addEventListener("change", (e) => { pref.stars = e.target.checked; applyLook(); });
const togglePanel = () => $("themePanel").classList.toggle("hidden");
$("btnTheme").addEventListener("click", togglePanel); $("btnThemeLogin").addEventListener("click", togglePanel);
$("themeClose").addEventListener("click", togglePanel);
mq.addEventListener("change", () => { if (pref.mode === "auto") applyLook(); });

// ---------- generated starfield (canvas, no external assets) ----------
const stars = (() => {
  const cv = $("stars"), ctx = cv.getContext("2d");
  let pts = [], raf = 0, w = 0, h = 0;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  function seed() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = cv.width = innerWidth * dpr; h = cv.height = innerHeight * dpr;
    const n = Math.round((innerWidth * innerHeight) / 2600);
    pts = Array.from({ length: n }, () => ({ x: Math.random() * w, y: Math.random() * h, r: (Math.random() ** 3 * 1.6 + 0.3) * dpr,
      a: Math.random() * 0.7 + 0.2, t: Math.random() * Math.PI * 2, s: Math.random() * 0.02 + 0.004, v: (Math.random() * 0.06 + 0.01) * dpr }));
  }
  function frame(animate) {
    const light = document.documentElement.dataset.theme === "light";
    ctx.clearRect(0, 0, w, h);
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#a78bfa";
    for (const p of pts) {
      if (animate) { p.t += p.s; p.x += p.v; if (p.x > w) p.x = 0; }
      const tw = 0.55 + 0.45 * Math.sin(p.t);
      ctx.globalAlpha = p.a * tw * (light ? 0.55 : 1);
      ctx.fillStyle = p.r > 1.4 ? accent : (light ? "#4a4f7a" : "#ffffff");
      ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalAlpha = 1;
    if (animate && pref.stars && !still.matches && !document.hidden) raf = requestAnimationFrame(() => frame(true));
  }
  function reset() { cancelAnimationFrame(raf); if (!pts.length) seed(); frame(pref.stars && !still.matches); }
  addEventListener("resize", () => { seed(); reset(); });
  document.addEventListener("visibilitychange", reset);
  return { reset };
})();
applyLook();
