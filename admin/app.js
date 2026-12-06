"use strict";
// HellForge war server admin. No cookies: the token lives in sessionStorage and goes in X-Admin-Token.
const $ = (id) => document.getElementById(id);
const OWN = { 1: "超级地球", 2: "虫族", 3: "机器人", 4: "光能者" };
let S = null;            // /admin/api/state
let effById = new Map(); // id -> effect
let sel = null;          // selected planet index
let draft = null;        // {owner, effects[], camp} unsaved edit of the selected planet
let tab = "list";
let oSel = null;       // selected assignment id32, or "new"
let oDraft = null;     // unsaved order being edited
const moves = new Map(); // planet index -> {x, y}: unsaved map positions
let xSel = null;         // selected customPlanets index, or "new"
let xDraft = null;       // unsaved custom planet entry
let xOrig = null;        // JSON of the entry as loaded (dirty check)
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
  let r;
  try { r = await fetch("/admin/api" + path, opt); }
  catch (error) { throw new Error("后台连接失败", { cause: error }); }
  let data = null; try { data = await r.json(); } catch (_) { /* empty */ }
  if (r.status === 401) { logout("令牌无效，请重新登录"); throw new Error("401"); }
  if (!r.ok) throw new Error((data && data.error) || ("HTTP " + r.status));
  if (data === null) throw new Error("无法验证服务器响应");
  return data;
}

let loginError = "";
function showLoginError(message) {
  loginError = message || "";
  $("loginErr").textContent = localizedServerMessage(loginError);
}
function logout(message) {
  sessionStorage.removeItem("hfwarToken");
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
  showLoginError(message);
}

$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  sessionStorage.setItem("hfwarToken", $("tokenInput").value);
  $("tokenInput").value = "";
  try { await load(); showLoginError(""); $("login").classList.add("hidden"); $("app").classList.remove("hidden"); }
  catch (err) { if (err.message !== "401") showLoginError(err.message); }
});

async function load(keepSel, preservePlanetDraft = false) {
  const keepPlanetDraft = preservePlanetDraft && draft && sel !== null && dirty();
  S = await api("GET", "/state");
  effById = new Map(S.effects.map((e) => [e.id, e]));
  $("setBase").value = S.configBase; $("setScope").value = S.settings.gweScope;
  $("setAutoPair").checked = S.settings.autoPairEffects === true;
  $("effTotal").textContent = S.effects.length;
  $("oOfficialAsg").checked = S.settings.officialAssignments !== false;
  $("oOfficialNews").checked = S.settings.officialNews !== false;
  $("oConfigFirst").checked = S.settings.configFirst === true;
  if (!keepSel) { sel = null; draft = null; oSel = null; oDraft = null; }
  else if (sel !== null) {
    const p = planet(sel);
    if (!p) { sel = null; draft = null; rDraft = null; }
    else if (!keepPlanetDraft) draft = freshDraft(p);
  }
  if (keepSel && oSel === "new" && oDraft) { /* keep unsaved new draft */ }
  else if (keepSel && oSel !== null && oDraft && oDirty() && oSel !== "new") { /* keep unsaved edit */ }
  else if (keepSel && oSel !== null && oSel !== "new") {
    const found = (S.orders.assignments || []).find((a) => a.id32 === oSel);
    oDraft = found ? orderFrom(found) : null;
    if (!oDraft) oSel = null;
  }
  if (keepSel && xSel !== null && xSel !== "new" && !(xDraft && xDirty())) {
    const found = (S.customPlanets || []).find((e) => e.index === xSel);
    xDraft = found ? JSON.parse(JSON.stringify(found)) : null; xOrig = found ? JSON.stringify(found) : null;
    if (!xDraft) xSel = null;
  } else if (!keepSel) { xSel = null; xDraft = null; xOrig = null; }
  applyInterfaceLanguage();
}
function fmtTime(iso) { try { return new Date(iso).toLocaleString(interfaceLanguage, { hour12: false }) + uiText("（本机时区）"); } catch (_) { return iso; } }
function planet(i) { return S.planets.find((p) => p.index === i); }
function modified(p) { return p.configured; }
function displayName(names, fallback = "") {
  return names?.[interfaceLanguage] || fallback;
}
function pname(p) { return displayName(p.names, interfaceLanguage === "en" ? p.en : (p.zh || p.en)); }
function term(key, fallback) { return displayName(S?.gameTerms?.[key], uiText(fallback)); }
function ownerName(id) { return term({1: "superEarth", 2: "terminids", 3: "automatons", 4: "illuminate"}[id], OWN[id] || ""); }
function campaignName(id) { return term({0: "liberation", 3: "city", 4: "defense"}[id], S?.campaignTypes?.[id] || uiText("类型 ") + id); }
function regionSizeName(id, fallback) { return term(["settlement", "town", "city", "megaCity"][id], fallback); }
function effectName(e) {
  return localizedServerMessage(displayName(e.names, interfaceLanguage === "en" ? (e.en || e.zh) : (e.zh || e.en)));
}
function applyInterfaceLanguage() {
  $("interfaceLanguage").value = interfaceLanguage;
  localizePageLabels();
  showLoginError(loginError);
  for (const node of document.querySelectorAll("[data-game-term]")) {
    const { gameTerm, gameFallback } = node.dataset;
    node.textContent = term(gameTerm, gameFallback);
  }
  if (!S) return;
  if ($("reserveDlg").open) renderWarMeterStatus();
  const base = S.base === "official" ? uiText("官方当前") : uiText("冻结");
  const fetched = S.officialFetchedUtc ? uiText`（官方抓取 ${fmtTime(S.officialFetchedUtc)}）` : "";
  $("status").textContent = uiText`底图 ${base}${fetched} · sequence ${S.sequence} · 战争秒 ${S.warTime} · 定义 ${S.effects.length} 条`;
  $("defaultHint").textContent = uiText(DEFAULT_PAGES[tab].hint);
  $("cType").replaceChildren(...Object.keys(S.campaignTypes).map((id) => el("option", { value: id }, campaignName(id))));
  fillPickerFilters();
  renderList(); renderMap(); renderEditor(); renderOrders(); renderCustom();
}
$("interfaceLanguage").addEventListener("change", (event) => {
  const coordinates = ["pX", "pY"].map((id) => [$(id), $(id).value]);
  setInterfaceLanguage(event.target.value);
  $("toast").classList.add("hidden");
  applyInterfaceLanguage();
  for (const [field, value] of coordinates) field.value = value;
});

// ---------- list ----------
function filtered() {
  const q = $("q").value.trim().toLowerCase(), o = $("fOwner").value;
  return S.planets.filter((p) => {
    if (o && String(p.owner) !== o) return false;
    if ($("fMod").checked && !modified(p)) return false;
    if ($("fEff").checked && !p.effects.length) return false;
    if ($("fCamp").checked && !p.campaign) return false;
    if (!q) return true;
    if (["原点", "原點", "origin"].includes(q)) return p.atOrigin;
    if (["自创", "自創", "自訂", "custom"].includes(q)) return !!p.custom;
    return String(p.index) === q || [p.zh, p.en, p.sector, ...Object.values(p.names || {}), ...Object.values(p.sectorNames || {})]
      .some((name) => name.toLowerCase().includes(q));
  });
}
function renderList() {
  const box = $("list"); box.replaceChildren();
  for (const p of filtered()) {
    box.append(el("div", { class: "prow" + (p.index === sel ? " sel" : "") + (modified(p) ? " mod" : ""), onclick: () => pick(p.index) },
      el("span", { class: "idx" }, "#" + p.index),
      el("span", { class: "pn" }, pname(p), el("small", {}, interfaceLanguage !== "en" && pname(p).toLowerCase() !== p.en.toLowerCase() ? p.en : ""),
        p.campaign ? el("span", { class: "cbadge t" + p.campaignType, title: campTitle(p) }, campaignName(p.campaignType)) : null,
        p.custom ? el("span", { class: "kbadge", title: "config customPlanets" }, p.custom.mode === "override" ? uiText("覆盖") : uiText("自创")) : null,
        p.atOrigin ? el("span", { class: "kbadge inferred", title: uiText("坐标 (0,0)，星图上和超级地球重叠") }, uiText("原点")) : null,
        moves.has(p.index) ? el("span", { class: "kbadge inferred" }, uiText("坐标未保存")) : null),
      el("span", { class: "own o" + p.owner }, ownerName(p.owner) || p.owner),
      el("span", { class: "ec" }, p.effects.length ? p.effects.length + uiText(" 效果") : "")));
  }
}
for (const id of ["q", "fOwner", "fMod", "fEff", "fCamp"]) $(id).addEventListener("input", () => { renderList(); renderMap(); });

// ---------- map ----------
const NS = "http://www.w3.org/2000/svg";
const OVERLAP = 0.02;          // closer than this to another planet = overlap warning
const ORIGIN_FAN = 0.07;       // origin-stacked planets are drawn on a small ring around (0,0)
function posOf(p) { const m = moves.get(p.index); return m ? m : { x: p.x, y: p.y }; }
function clampPos(v) { return Math.max(-1, Math.min(1, v)); }
function snapPos(v) { return $("mSnap").checked ? Math.round(v * 100) / 100 : Math.round(v * 10000) / 10000; }
function overlapsOf(index, pos) {
  const out = [];
  for (const q of S.planets) {
    if (q.index === index || q.x === null || q.x === undefined) continue;
    const o = posOf(q);
    if (Math.hypot(o.x - pos.x, o.y - pos.y) < OVERLAP) out.push(q);
  }
  return out;
}
function svgPoint(evt) {
  const svg = $("svg"), pt = svg.createSVGPoint();
  pt.x = evt.clientX; pt.y = evt.clientY;
  const r = pt.matrixTransform(svg.getScreenCTM().inverse());
  return { x: clampPos(r.x), y: clampPos(-r.y) };
}
let dragging = null; // {index, moved}
function renderMap() {
  const svg = $("svg"); svg.replaceChildren();
  const show = new Set(filtered().map((p) => p.index));
  const stacked = S.planets.filter((p) => p.index !== 0 && !moves.has(p.index) && p.x === 0 && p.y === 0);
  const fan = new Map(stacked.map((p, i) => [p.index, (2 * Math.PI * i) / Math.max(stacked.length, 1) - Math.PI / 2]));
  const ring = document.createElementNS(NS, "circle");
  ring.setAttribute("cx", 0); ring.setAttribute("cy", 0); ring.setAttribute("r", 1); ring.setAttribute("class", "bound");
  svg.append(ring);
  for (const p of S.planets) {
    if (p.x === null || p.x === undefined) continue;
    const pos = posOf(p);
    let cx = pos.x, cy = -pos.y;
    const atOrigin = fan.has(p.index);
    if (atOrigin) {
      const a = fan.get(p.index); cx = Math.cos(a) * ORIGIN_FAN; cy = Math.sin(a) * ORIGIN_FAN;
      const ln = document.createElementNS(NS, "line");
      ln.setAttribute("x1", 0); ln.setAttribute("y1", 0); ln.setAttribute("x2", cx); ln.setAttribute("y2", cy); ln.setAttribute("class", "leader");
      svg.append(ln);
    }
    const c = document.createElementNS(NS, "circle");
    c.setAttribute("cx", cx); c.setAttribute("cy", cy);
    c.setAttribute("r", p.index === sel ? 0.03 : (p.effects.length ? 0.019 : 0.013));
    c.setAttribute("class", "o" + p.owner);
    c.setAttribute("opacity", show.has(p.index) ? 1 : 0.15);
    if (modified(p)) c.classList.add("mod");
    if (p.index === sel) c.classList.add("sel");
    if (atOrigin) c.classList.add("origin");
    if (moves.has(p.index)) c.classList.add("moved");
    if (p.custom && p.custom.mode !== "override") c.classList.add("custom");
    c.style.cursor = $("mDrag").checked ? "grab" : "pointer";
    c.addEventListener("pointerdown", (e) => {
      if (!$("mDrag").checked) return;
      e.preventDefault(); dragging = { index: p.index, moved: false };
      svg.setPointerCapture(e.pointerId);
    });
    c.addEventListener("click", () => { if (!dragging || !dragging.moved) pick(p.index); });
    const t = document.createElementNS(NS, "title");
    t.textContent = uiText`#${p.index} ${pname(p)} · ${ownerName(p.owner)} · ${p.effects.length} 效果 · (${pos.x}, ${pos.y})` + (atOrigin ? uiText(" · 实际坐标在原点 (0,0)，这里为了看得见画在旁边") : "") + (moves.has(p.index) ? uiText(" · 未保存的新位置") : "");
    c.append(t); svg.append(c);
  }
  renderPosBar();
}
$("svg").addEventListener("pointermove", (e) => {
  if (!dragging) return;
  const pt = svgPoint(e);
  moves.set(dragging.index, { x: snapPos(pt.x), y: snapPos(pt.y) });
  dragging.moved = true;
  renderMap();
  if (sel === dragging.index) renderPosBox();
});
function endDrag(e) {
  if (!dragging) return;
  const d = dragging;
  setTimeout(() => { if (dragging === d) dragging = null; }, 0);
  if (d.moved) { const p = planet(d.index); if (p && p.x === moves.get(d.index).x && p.y === moves.get(d.index).y) moves.delete(d.index); renderMap(); }
  if (d.moved && sel !== d.index) { sel = d.index; const p = planet(sel); draft = freshDraft(p); renderList(); renderEditor(); }
  else if (d.moved) renderPosBox();
}
$("svg").addEventListener("pointerup", endDrag);
$("svg").addEventListener("pointercancel", endDrag);
$("mDrag").addEventListener("change", renderMap);
function renderPosBar() {
  const n = moves.size;
  $("mPending").textContent = n ? uiText`未保存的位置改动 ${n} 颗：` + [...moves.keys()].map((i) => "#" + i).join(" ") : uiText("坐标没有未保存的改动");
  $("btnSavePos").disabled = !n; $("btnRevertPos").disabled = !n;
  const warns = [];
  for (const [i, pos] of moves) { const o = overlapsOf(i, pos); if (o.length) warns.push(uiText`#${i} 和 ${o.map((q) => "#" + q.index).join("、")} 重叠`); }
  $("mWarn").textContent = warns.join("；");
}
async function savePositions() {
  if (!moves.size) return;
  const positions = [...moves].map(([index, p]) => ({ index, x: p.x, y: p.y }));
  try {
    const r = await api("POST", "/positions", { positions });
    moves.clear(); toast(uiText`已保存 ${positions.length} 颗星的坐标，sequence ${r.sequence}。游戏约 1 分钟内拉到（是否立即重画星图未经实测）。`);
    await load(true);
  } catch (err) { if (err.message !== "401") toast(uiText("保存坐标失败：") + localizedServerMessage(err.message), true); }
}
function revertPositions() { moves.clear(); renderMap(); renderPosBox(); }
$("btnSavePos").addEventListener("click", savePositions);
$("btnRevertPos").addEventListener("click", revertPositions);
function renderPosBox() {
  const p = sel === null ? null : planet(sel);
  if (!p) return;
  const pos = posOf(p);
  $("pX").value = pos.x; $("pY").value = pos.y;
  const parts = [];
  if (moves.has(p.index)) parts.push(uiText`未保存：原 (${p.x}, ${p.y}) → 新 (${pos.x}, ${pos.y})`);
  else parts.push(uiText`当前 (${p.x}, ${p.y})`);
  if (p.atOrigin && !moves.has(p.index)) parts.push(uiText("在原点，和超级地球重叠，星图上看不见"));
  if (p.custom && p.custom.position) parts.push(uiText("坐标来自自创星球设置"));
  $("pPosState").textContent = parts.join(" · ");
  const o = overlapsOf(p.index, pos);
  $("pPosWarn").textContent = o.length ? uiText("⚠ 和 ") + o.map((q) => `#${q.index} ${pname(q)}`).join("、") + uiText(" 重叠（距离 < ") + OVERLAP + "）" : "";
  $("btnPosSave").disabled = !moves.size; $("btnPosRevert").disabled = !moves.has(p.index);
}
$("btnPosApply").addEventListener("click", () => {
  const x = Number($("pX").value), y = Number($("pY").value);
  if (!Number.isFinite(x) || !Number.isFinite(y)) { toast(uiText("坐标要填数字"), true); return; }
  moves.set(sel, { x: snapPos(clampPos(x)), y: snapPos(clampPos(y)) }); renderMap(); renderPosBox();
});
$("btnPosOrigin").addEventListener("click", () => { moves.set(sel, { x: 0, y: 0 }); renderMap(); renderPosBox(); });
$("btnPosSave").addEventListener("click", savePositions);
$("btnPosRevert").addEventListener("click", () => { moves.delete(sel); renderMap(); renderPosBox(); });
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  if (tab !== "orders" && b.dataset.tab === "orders" && draft && sel !== null && dirty() && !confirm(uiText("当前星球有未保存的修改，切换到指令页将留在未保存状态。继续？"))) return;
  if (tab === "orders" && b.dataset.tab !== "orders" && oDraft && oDirty() && !confirm(uiText("当前指令有未保存的修改，切换页面将留在未保存状态。继续？"))) return;
  tab = b.dataset.tab; document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
  $("defaultHint").textContent = uiText(DEFAULT_PAGES[tab].hint);
  $("list").classList.toggle("hidden", tab !== "list");
  $("map").classList.toggle("hidden", tab !== "map");
  $("planetFilters").classList.toggle("hidden", tab === "orders" || tab === "custom");
  $("ordersPane").classList.toggle("hidden", tab !== "orders");
  $("customPane").classList.toggle("hidden", tab !== "custom");
  showRightPane();
  if (tab === "map") renderMap();
  if (tab === "orders") renderOrders();
  if (tab === "custom") renderCustom();
}));

// ---------- editor ----------
function pick(i) {
  if (((draft && sel !== null && dirty()) || (rDirty() && rSel !== i)) && !confirm(uiText("当前星球有未保存的修改，放弃？"))) return;
  if (rSel !== i) rDraft = null;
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
  return p.campaigns.map((c) => uiText`${campaignName(c.type)} · 阵营 ${ownerName(c.race) || c.race} · ${c.count} 任务 · id ${c.id}`).join("\n");
}
function fmtLeft(sec) { const h = sec / 3600; return h >= 1 ? h.toFixed(1) + uiText(" 小时") : Math.round(sec / 60) + uiText(" 分钟"); }
function intIn(v, lo, hi) { return Number.isInteger(v) && v >= lo && v <= hi; }
function campChecks(p) {
  // Same rules as CPV normalize_targets / apply_defense (server checks again on save).
  const c = draft.camp, out = [];
  if (!c.on) {
    if ([2, 3, 4].includes(draft.owner) && !p.campaigns.length) out.push(["info", uiText`归属是${ownerName(draft.owner)}：保存后服务器自动加一条标准解放战役（阵营${ownerName(draft.owner)}，任务数 20）。`]);
    return out;
  }
  if (!intIn(c.count, 1, 1000)) out.push(["err", uiText("任务数要在 1 到 1000 之间")]);
  if (c.init && ![2, 3, 4].includes(c.race)) out.push(["err", uiText("初始化分区需要明确选择作战敌人（不能是自动推断）")]);
  if (c.type === 4) {
    if (draft.owner !== 1) out.push(["err", uiText("防守战役需要超级地球归属：把「归属」改回超级地球")]);
    if (![2, 3, 4].includes(c.race)) out.push(["err", uiText("防守战役要明确选择敌人阵营")]);
    if (c.src < 0 || c.src === p.index) out.push(["err", uiText("请选择另一颗敌方星球作为进攻来源")]);
    else { const s = planet(c.src); if (!s) out.push(["err", uiText`进攻来源 #${c.src} 不在本次战况中`]);
      else if (s.owner !== c.race) out.push(["err", uiText`进攻来源 #${c.src} 当前归属${ownerName(s.owner) || s.owner}，与所选敌人阵营${ownerName(c.race) || "?"}不符`]); }
    if (!intIn(c.hours, 1, 168)) out.push(["err", uiText("防守时长要在 1 到 168 小时之间")]);
    if (!intIn(c.level, 1, 1000)) out.push(["err", uiText("强度要在 1 到 1000 之间")]);
    if (!intIn(c.dcount, 1, 1000)) out.push(["err", uiText("防守任务数要在 1 到 1000 之间")]);
    if (p.defense && !p.defenseState) out.push(["warn", uiText("这颗星已有官方防守事件：保存后沿用它的时间，或改用其他星球")]);
  } else {
    if (c.type === 3 && !p.regionDefs && !p.regions.length) out.push(["warn", uiText("这颗星没有原生分区定义，城市分区战会自动改成标准解放")]);
    if ((c.type === 0 || c.type === 3) && p.regionDefs && !c.init) out.push(["info", uiText`这颗星有 ${p.regionDefs} 个官方城市定义：按 CPV 规则会自动初始化分区（归属=敌人阵营）。只能改状态，不能改位置或数量`]);
    if (c.force) out.push(["info", uiText("强制开放：归属会改成敌人阵营") + (c.race ? `（${ownerName(c.race)}）` : uiText("（自动推断，推断不出就用虫族）"))]);
    else if ((c.type === 0 || c.type === 3) && draft.owner === 1) out.push(["warn", uiText("归属还是超级地球：解放战役一般要把归属改成敌方，或勾选「强制开放」")]);
  }
  const notes = p.campaignNotes || [];
  if ((c.init || c.open) && !p.regionDefs && !p.regions.length && !notes.some((n) => n.includes("分区"))) out.push(["warn", uiText("这颗星没有分区，分区开关不起作用")]);
  for (const n of notes) out.push(["warn", uiText("服务器（按已保存的配置）：") + localizedServerMessage(n)]);
  return out;
}

function renderOfficialRegions(p) {
  const box = $("cRegions");
  const defs = p.officialRegions || [];
  if (!defs.length) { box.classList.add("hidden"); box.replaceChildren(); return; }
  box.classList.remove("hidden");
  box.replaceChildren();
  const live = Object.fromEntries((p.regions || []).map((r) => [r.regionIndex, r]));
  box.append(el("div", { class: "cregion-caption" }, uiText`官方城市（WarInfo 定义，共 ${defs.length} 个；位置由客户端模板决定）`));
  const tbl = el("table", { class: "cregion-table" });
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  for (const h of [uiText("城市"), uiText("分区"), uiText("规格"), "settingsHash", "flags", uiText("归属"), uiText("血量"), uiText("可进入"), uiText("可用度")]) hr.append(el("th", {}, h));
  thead.append(hr); tbl.append(thead);
  const tb = document.createElement("tbody");
  for (const d of defs) {
    const s = live[d.regionIndex];
    const tr = document.createElement("tr");
    const note = p.custom && Array.isArray(p.custom.regions) ? (p.custom.regions[d.regionIndex] || {}).label : "";
    tr.append(el("td", {}, (displayName(d.names, d.name) || uiText("（未知名）")) + (note ? `（${note}）` : "")));
    tr.append(el("td", {}, String(d.regionIndex)));
    tr.append(el("td", {}, regionSizeName(d.regionSize, d.sizeZh || d.size || (d.regionSize == null ? "—" : uiText("规格 ") + d.regionSize))));
    tr.append(el("td", { class: "hash" }, d.settingsHash == null ? "—" : String(d.settingsHash)));
    tr.append(el("td", {}, d.flags == null ? "—" : String(d.flags)));
    tr.append(el("td", {}, s ? (ownerName(s.owner) || String(s.owner)) : uiText("（尚未写入 Status）")));
    tr.append(el("td", {}, s && s.health != null ? Number(s.health).toLocaleString(interfaceLanguage) : "—"));
    tr.append(el("td", {}, s ? (s.isAvailable ? uiText("是") : uiText("否")) : "—"));
    tr.append(el("td", {}, s && s.availabilityFactor != null ? String(s.availabilityFactor) : "—"));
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
  $("cHp").textContent = intIn(c.level, 1, 1000) ? uiText` 血量上限 ${(c.level * 50000).toLocaleString(interfaceLanguage)}` : "";
  const src = $("cSrc"); src.replaceChildren();
  if (![2, 3, 4].includes(c.race)) src.append(el("option", { value: -1 }, uiText("先选敌人阵营")));
  else {
    const near = new Set([...(p.waypoints || []), ...S.planets.filter((x) => (x.waypoints || []).includes(p.index)).map((x) => x.index)]);
    const opts = S.planets.filter((x) => x.owner === c.race && x.index !== p.index)
      .sort((a, b) => (near.has(b.index) - near.has(a.index)) || a.index - b.index);
    src.append(el("option", { value: -1 }, opts.length ? uiText`选择${ownerName(c.race)}星球（${opts.length} 颗）` : uiText`没有${ownerName(c.race)}星球`));
    for (const x of opts) src.append(el("option", { value: x.index, selected: x.index === c.src }, `#${x.index} ${pname(x)}${near.has(x.index) ? uiText("（相邻）") : ""}`));
    if (c.src >= 0 && !opts.some((x) => x.index === c.src)) src.append(el("option", { value: c.src, selected: true }, uiText`#${c.src}（归属不符）`));
  }
  const live = p.campaigns.length ? p.campaigns.map((x) => uiText`当前：${campaignName(x.type)} · ${ownerName(x.race) || x.race} · ${x.count} 任务`).join("；") : uiText("当前无战役");
  $("cLive").textContent = live + (p.defense ? uiText` · 防守剩 ${fmtLeft(p.defense.left)}（来源 ${p.defense.sources.map((s) => "#" + s).join(",") || "?"}）` : "");
  $("btnRestart").classList.toggle("hidden", !(c.type === 4 && p.defenseState));
  renderOfficialRegions(p);
  renderRegionEditor(p);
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
  if (key === "type" && draft.camp.type === 4) { draft.camp.force = false; if (draft.owner !== 1) toast(uiText("防守战役要求归属超级地球"), true); }
  if (key === "race" && draft.camp.src >= 0) { const s = planet(draft.camp.src); if (!s || s.owner !== draft.camp.race) draft.camp.src = -1; }
  renderEditor();
});
$("btnRestart").addEventListener("click", async () => {
  if (!confirm(uiText`重新开始 #${sel} 的防守？开始和到期时间会从现在重新计算。`)) return;
  try { const r = await api("POST", "/campaign/restart", { index: sel }); toast(r.restarted ? uiText`已重新开始，sequence ${r.sequence}` : uiText("没有可重置的防守")); await load(true); }
  catch (err) { if (err.message !== "401") toast(uiText("重置失败：") + localizedServerMessage(err.message), true); }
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
  if (unknown.length) msgs.push(uiText`未登记的效果 ID（仍会保存）：${unknown.join("、")}。游戏里可能没有效果。`);
  const suppress = [...new Set(d.effects.filter((id) => NO_MISSIONS.has(id)))];
  if (suppress.length) msgs.push(uiText`${suppress.join("、")} 可能导致该星不出任务。`);
  const cap = S.maxPerPlanet || 32;
  if (d.effects.length > cap) msgs.push(uiText`已经 ${d.effects.length} 条，超过常见上限 ${cap}，保存时仍会全部保留。`);
  const miss = missingPairs(d.effects);
  if (miss.length) msgs.push(uiText`缺少配对效果 ${miss.map((i) => "#" + i).join("、")}（不会自动添加，可点「补上缺失的配对」）。`);
  const strains = d.effects.filter((id) => [1430, 1431, 1433, 1434, 1303, 1310].includes(id));
  if (strains.length && d.owner !== 2) msgs.push(uiText("变种效果一般要放在虫族星球上。"));
  if (!p.campaign && !d.camp.on && d.owner === 1) msgs.push(uiText("这颗星没有战役，玩家进不了任务；要打的话把归属改成敌方，或在「战役」里开一场。"));
  return msgs;
}
function addEffectId(raw) {
  if (!draft) return;
  const id = Number(raw);
  if (!Number.isInteger(id)) { toast(uiText("请输入整数效果 ID"), true); return; }
  draft.effects.push(id);
  const mate = partnerOf(id);
  if (mate !== null && !draft.effects.includes(mate)) toast(uiText`#${id} 通常和 #${mate} 成对。不会自动添加，需要的话请点「补上缺失的配对」。`);
  $("eCustomId").value = "";
  renderEditor();
}
$("btnAddId").addEventListener("click", () => addEffectId($("eCustomId").value.trim()));
$("eCustomId").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addEffectId($("eCustomId").value.trim()); } });
$("btnAddPairs").addEventListener("click", () => {
  if (!draft) return;
  const miss = missingPairs(draft.effects);
  if (!miss.length) { toast(uiText("当前没有缺失的配对")); return; }
  draft.effects.push(...miss);
  toast(uiText("已补上 ") + miss.map((i) => "#" + i).join("、") + uiText("。保存后才会写入快照。"));
  renderEditor();
});
$("setAutoPair").addEventListener("change", (e) => saveSetting({ autoPairEffects: e.target.checked }));

function renderEditor() {
  const p = sel === null ? null : planet(sel);
  if (tab === "orders" || tab === "custom") { $("empty").classList.add("hidden"); $("editor").classList.add("hidden"); return; }
  $("empty").classList.toggle("hidden", !!p); $("editor").classList.toggle("hidden", !p);
  $("orderEmpty").classList.add("hidden"); $("orderEditor").classList.add("hidden");
  if (!p) return;
  $("pName").textContent = `#${p.index} ${pname(p)}`;
  $("pMeta").textContent = uiText`${term("sector", uiText("星区"))} ${displayName(p.sectorNames, p.sector) || "?"} · 地貌 ${p.biome || "?"}${p.terrain ? uiText(" · 地形 ") + p.terrain : ""}${p.terrainHidden ? uiText("（隐藏地形）") : ""} · 底图归属 ${ownerName(p.baseOwner) || p.baseOwner} · ${p.campaign ? uiText("有战役") : uiText("无战役（不出任务）")}${p.configured ? uiText(" · 已在 config.json 里修改") : ""}`;
  const so = $("pOwner"); so.replaceChildren();
  for (const k of [1, 2, 3, 4]) so.append(el("option", { value: k, selected: draft.owner === k }, ownerName(k) + (k === p.baseOwner ? uiText("（底图）") : "")));
  $("pOwnerHint").textContent = draft.owner !== 1 && !draft.camp.on && !p.campaign ? uiText("改成敌方后，服务器会自动加一条标准解放战役") : "";
  const chips = $("pEffects"); chips.replaceChildren();
  for (const id of draft.effects) {
    const e = effById.get(id) || { zh: uiText("未定义 #") + id, type: "?" };
    const isBase = p.baseEffects.includes(id);
    chips.append(el("span", { class: "chip " + (isBase ? "base" : "add"), title: `${e.en || ""} ${e.community ? "· " + e.community : ""} · valueTypes ${JSON.stringify(e.valueTypes)} values ${JSON.stringify(e.values)}${isBase ? uiText(" · 底图原有") : uiText(" · 新增")}` },
      el("b", {}, id), effectName(e), el("b", {}, "t" + e.type),
      el("button", { class: "ghost", title: uiText("移除这条"), onclick: () => {
        const ix = draft.effects.indexOf(id);
        if (ix >= 0) draft.effects.splice(ix, 1);
        renderEditor(); } }, "×")));
  }
  if (!draft.effects.length) chips.append(el("span", { class: "hint" }, uiText("无效果")));
  const cap = S.maxPerPlanet || 32;
  const cnt = $("pCount");
  cnt.textContent = draft.effects.length > cap ? uiText`${draft.effects.length} 条（建议最多 ${cap}）` : uiText`${draft.effects.length} 条`;
  cnt.classList.toggle("full", draft.effects.length > cap);
  const w = $("pWarn"); const msgs = effectWarns(p, draft);
  w.textContent = msgs.join(" "); w.classList.toggle("hidden", !msgs.length);
  const campBad = renderCamp(p);
  $("btnSave").disabled = !dirty() || campBad;
  $("btnSave").title = campBad ? uiText("先解决「战役」里的红色问题") : "";
  renderPicker();
  renderPosBox();
}
$("pOwner").addEventListener("change", (e) => { draft.owner = Number(e.target.value); renderEditor(); });
$("btnUndo").addEventListener("click", () => { const p = planet(sel); draft = freshDraft(p); renderEditor(); });
$("btnSave").addEventListener("click", async () => {
  const p = planet(sel);
  try {
    const r = await api("POST", "/planet", { index: sel, owner: draft.owner === p.baseOwner ? null : draft.owner, effects: draft.effects, campaign: campBody() });
    const warn = (r.warnings || []).length ? uiText(" 注意：") + localizedNotices(r.warnings) : "";
    toast(uiText`已保存 #${sel}，sequence ${r.sequence}。玩家约 1 分钟内看到。${warn}`, !!warn); await load(true);
  } catch (err) { if (err.message !== "401") toast(uiText("保存失败：") + localizedServerMessage(err.message), true); }
});
$("btnReset").addEventListener("click", async () => {
  if (!confirm(uiText`把 #${sel} 恢复为底图（删除 config.json 里这颗星的修改）？`)) return;
  try { const r = await api("POST", "/planet/reset", { index: sel }); toast(r.unchanged ? uiText("本来就是底图") : uiText`已重置，sequence ${r.sequence}`); await load(true); }
  catch (err) { if (err.message !== "401") toast(uiText("重置失败：") + localizedServerMessage(err.message), true); }
});

// ---------- picker ----------
// Group order: the server's groupSort (敌人变种 by race: 虫族, 机器人, 光能者, 通用/未归类), else the group name;
// inside a group its "sort" (a variant pair together, map tag first), else the id.
const gKey = (e) => e.groupSort || e.group;
const eKey = (e) => e.sort ?? e.id * 10;
function effectOrder(a, b) { const x = gKey(a), y = gKey(b); return x < y ? -1 : x > y ? 1 : eKey(a) - eKey(b); }
const VARIANT_ALL = "敌人变种 ·*";
function groupName(group) { return group.split(" · ").map(part => uiText(part)).join(" · "); }
function groupMatches(e, g) { return !g || (g.endsWith("*") ? e.group.startsWith(g.slice(0, -1)) : e.group === g); }
function effectMatches(e, q) {
  if (!q) return true;
  if (/^\d+$/.test(q) && String(e.id).startsWith(q)) return true;
  return [e.zh, e.en, e.community, e.group, groupName(e.group), e.aliases, ...Object.values(e.names || {}), ...Object.values(e.gameTitle || {})].join(" ").toLowerCase().includes(q);
}
function fillPickerFilters() {
  const g = $("eGroup"), t = $("eType"), gv = g.value, tv = t.value;
  const groups = [...new Set(S.effects.slice().sort(effectOrder).map((e) => e.group))];
  const types = [...new Set(S.effects.map((e) => e.type))].sort((a, b) => a - b);
  const opts = [];
  for (const x of groups) {
    if (x.startsWith("敌人变种 · ") && !opts.some((o) => o.value === VARIANT_ALL))
      opts.push(el("option", { value: VARIANT_ALL }, uiText`敌人变种（全部，${S.effects.filter((e) => groupMatches(e, VARIANT_ALL)).length}）`));
    opts.push(el("option", { value: x }, uiText("{0}（{1}）", groupName(x), S.effects.filter((e) => e.group === x).length)));
  }
  g.replaceChildren(el("option", { value: "" }, uiText("全部分类")), ...opts);
  t.replaceChildren(el("option", { value: "" }, uiText("全部类型")), ...types.map((x) => el("option", { value: x }, "type " + x)));
  g.value = gv; t.value = tv;
}
function renderPicker() {
  const box = $("picker"); box.replaceChildren();
  const q = $("eq").value.trim().toLowerCase(), g = $("eGroup").value, t = $("eType").value;
  const rows = S.effects.filter((e) => groupMatches(e, g) && (!t || String(e.type) === t) && effectMatches(e, q))
    .sort(effectOrder);
  const byGroup = new Map();
  for (const e of rows) { if (!byGroup.has(e.group)) byGroup.set(e.group, []); byGroup.get(e.group).push(e); }
  for (const [grp, list] of byGroup.entries()) {
    box.append(el("div", { class: "ghead" }, `${groupName(grp)} · ${list.length}`));
    for (const e of list) {
      const has = draft.effects.includes(e.id);
      const title = displayName(e.gameTitle);
      const values = `valueTypes ${JSON.stringify(e.valueTypes)} values ${JSON.stringify(e.values)}`;
      box.append(el("div", { class: "erow" + (has ? " has" : ""), title: title ? `${title} · ${values}` : values,
        onclick: () => {
          if (has) return;
          draft.effects.push(e.id);
          const mate = partnerOf(e.id);
          if (mate !== null && !draft.effects.includes(mate)) toast(uiText`#${e.id} 通常和 #${mate} 成对。不会自动添加，需要的话请点「补上缺失的配对」。`);
          renderEditor(); } },
        el("span", { class: "idx" }, e.id), el("span", { class: "etype" }, "t" + e.type),
        el("span", {}, effectName(e), el("small", {}, interfaceLanguage !== "en" && e.en ? " " + e.en : "")), el("span", {})));
    }
  }
  if (!rows.length) box.append(el("div", { class: "emptyhint" }, uiText("没有匹配的效果")));
}
for (const id of ["eq", "eGroup", "eType"]) $(id).addEventListener("input", renderPicker);

// ---------- header actions ----------
async function saveSetting(body) {
  try { const r = await api("POST", "/settings", body); toast(uiText`已保存设置，sequence ${r.sequence}`); await load(true); }
  catch (err) { if (err.message !== "401") toast(uiText("设置失败：") + localizedServerMessage(err.message), true); }
}
$("setBase").addEventListener("change", (e) => saveSetting({ base: e.target.value }));
$("setScope").addEventListener("change", (e) => saveSetting({ gweScope: e.target.value }));
function renderWarMeterStatus() {
  const row = S.warMeters[$("warMeterId").value].active;
  $("warMeterStatus").textContent = row
    ? uiText`当前快照：${row.currentValue.toLocaleString(interfaceLanguage)} / ${row.maxValue.toLocaleString(interfaceLanguage)}`
    : uiText("当前快照未下发这项计量。");
}
function openWarMeter() {
  const id = $("warMeterId").value;
  const meter = S.warMeters[id];
  const values = meter.override || meter.active || meter.defaults;
  $("fleetMeterNote").classList.toggle("hidden", id !== "175685818");
  $("reserveEnabled").checked = !!meter.override;
  $("reserveFields").disabled = !meter.override;
  $("reserveCurrent").value = values.currentValue;
  $("reserveMax").value = values.maxValue;
  $("reserveRate").value = values.changePerSecond ?? 0;
  $("reserveError").textContent = "";
  renderWarMeterStatus();
}
$("btnReserve").addEventListener("click", () => {
  openWarMeter();
  $("reserveDlg").showModal();
});
$("warMeterId").addEventListener("change", openWarMeter);
$("reserveClose").addEventListener("click", () => $("reserveDlg").close());
$("reserveEnabled").addEventListener("change", (e) => { $("reserveFields").disabled = !e.target.checked; });
$("reserveForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const currentValue = $("reserveCurrent").valueAsNumber, maxValue = $("reserveMax").valueAsNumber;
  const override = $("reserveEnabled").checked
    ? { currentValue, maxValue, changePerSecond: $("reserveRate").valueAsNumber }
    : null;
  if (override && currentValue > maxValue) {
    $("reserveError").textContent = uiText("当前值不能超过上限。");
    return;
  }
  $("reserveSave").disabled = true;
  $("reserveError").textContent = "";
  try {
    const warMeter = { id32: Number($("warMeterId").value), override };
    const r = await api("POST", "/settings", { warMeter });
    await load(true, true);
    $("reserveDlg").close();
    toast(uiText`已保存设置，sequence ${r.sequence}`);
  } catch (err) {
    if (err.message !== "401") {
      const message = uiText("设置失败：") + localizedServerMessage(err.message);
      if ($("reserveDlg").open) $("reserveError").textContent = message;
      else toast(message, true);
    }
  } finally {
    $("reserveSave").disabled = false;
  }
});
$("btnReload").addEventListener("click", () => load(true).then(() => toast(uiText("已刷新"))).catch((e) => toast(e.message, true)));
$("btnLogout").addEventListener("click", () => logout(""));
$("btnExport").addEventListener("click", async () => {
  try { const cfg = await api("GET", "/config"); download("config.json", JSON.stringify(cfg, null, 2) + "\n"); }
  catch (err) { if (err.message !== "401") toast(localizedServerMessage(err.message), true); }
});
$("fileImport").addEventListener("change", async (e) => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  let cfg; try { cfg = JSON.parse(await f.text()); } catch (_) { toast(uiText("不是合法的 JSON"), true); return; }
  if (!confirm(uiText`用 ${f.name} 覆盖服务器的 config.json？（旧文件会备份到 data/config-backups/）`)) return;
  try { const r = await api("PUT", "/config", cfg); toast(uiText`已导入，sequence ${r.sequence}`); await load(); }
  catch (err) { if (err.message !== "401") toast(uiText("导入失败：") + localizedServerMessage(err.message), true); }
});
$("btnPreview").addEventListener("click", async () => {
  try {
    const r = await api("GET", "/preview");
    const c = r.counts;
    const body = $("dlgBody"); body.replaceChildren(
      el("p", { class: r.ok ? "ok" : "bad" }, r.ok ? uiText("✔ 快照有效：HellForge 后端会接受，所有星球效果 ID 都有定义。") : uiText("✘ 有问题：") + [...r.problems.map(localizedServerMessage), r.undefined.length ? uiText("未定义 ID ") + r.undefined.join(",") : ""].join("；")),
      el("p", {}, uiText`sequence ${c.sequence} · 战争秒 ${c.time} · 定义 ${c.gwe} · 星球效果 ${c.planetActiveEffects} · 主令 ${c.assignments} · 新闻 ${c.news}`),
      r.over32.length ? el("p", { class: "warn" }, uiText("超过 32 条的星球（已保留，仅提示）：") + r.over32.join(",")) : null,
      (r.undefined || []).length ? el("p", { class: "warn" }, uiText("快照中未登记定义的效果 ID（已保留，仅提示）：") + r.undefined.join(",")) : null,
      el("button", { onclick: () => download("snapshot.json", JSON.stringify(r.snapshot)) }, uiText("下载完整快照")),
      el("pre", {}, JSON.stringify({ ...r.snapshot, galacticWarEffects: uiText`[${c.gwe} 条，下载查看]`, warInfo: "{…}", status: { ...r.snapshot.status, planetStatus: "[…]", planetRegions: "[…]", planetAttacks: "[…]" } }, null, 2)));
    $("dlgTitle").textContent = uiText("快照预览（= 玩家拉到的 /v1/snapshot）"); $("dlg").showModal();
  } catch (err) { if (err.message !== "401") toast(localizedServerMessage(err.message), true); }
});
$("dlgClose").addEventListener("click", () => $("dlg").close());

// Page defaults are based on the active war without that page's overrides,
// not on an earlier save or the bundled example config.json.
const DEFAULT_PAGES = {
  list: { name: "星球列表", hint: "星球归属、效果、战役和分区", describe: a => uiText`移除 ${a.planetEntries} 条星球配置和 ${a.indices.length} 颗星的自定义分区，恢复底图与自创星球自身的默认值。保留坐标、地形和指令。` },
  map: { name: "星图", hint: "恢复默认坐标和隐藏状态", describe: a => uiText`移除 ${a.indices.length} 颗星的坐标和隐藏覆盖。现有星回到底图坐标，自创新星回到默认原点；保留地形、分区和战役。` },
  orders: { name: "指令", hint: "仅使用底图的指令和新闻", describe: a => uiText`清除 ${a.assignments} 条自定义指令和 ${a.news} 条自定义新闻。恢复附带官方指令和新闻、自定义不优先。冻结底图本身没有官方指令或新闻。` },
  custom: { name: "自创星球", hint: "移除新建星球和底图覆盖", describe: a => uiText`移除 ${a.indices.length} 条自创或覆盖配置，其中 ${a.removedPlanets.length} 颗新星会从战局消失，并清除它们的 ${a.linkedPlanetEntries} 条效果或战役配置。原有星球恢复底图地形、坐标及分区，保留其列表页配置。指令不会一并删除。` },
  settings: { name: "全局设置", hint: "", describe: a => uiText`恢复官方底图、发送全部效果定义、关闭自动补配对、解放战役使用敌人阵营。将更改 ${Object.keys(a.settings).length} 项设置；保留所有星球和指令配置。` },
};
function hasDefaultDraft(scope) {
  if (scope === "list") return (draft && dirty()) || rDirty() || $("eCustomId").value || $("rHash").value;
  if (scope === "map") {
    const p = sel !== null && planet(sel), pos = p && posOf(p);
    return moves.size || (pos && ($("pX").value !== String(pos.x ?? "") || $("pY").value !== String(pos.y ?? "")));
  }
  if (scope === "orders") return oDraft && oDirty();
  if (scope === "custom") return xDraft && xDirty();
  return false;
}
async function showPageDefaults(scope) {
  const page = DEFAULT_PAGES[scope], body = $("dlgBody"), dlg = $("dlg");
  if (!page || dlg.open) return;
  $("dlgTitle").textContent = uiText`恢复${uiText(page.name)}默认`;
  body.replaceChildren(el("p", {}, uiText("正在读取当前配置…"))); dlg.showModal();
  const marker = body.firstChild;
  try {
    const plan = await api("POST", "/page-defaults", { page: scope });
    if (!dlg.open || body.firstChild !== marker) return;
    const hasDraft = hasDefaultDraft(scope);
    const apply = el("button", { type: "button", class: "danger", disabled: !plan.changed && !hasDraft }, uiText("确认恢复默认"));
    const indices = [...new Set([...(plan.affected.planetIndices || []), ...(plan.affected.indices || [])])];
    body.replaceChildren(el("p", {}, page.describe(plan.affected)),
      ...(indices.length ? [el("p", { class: "hint" }, uiText("涉及星球：") + indices.map(i => "#" + i).join("、"))] : []),
      el("p", { class: "hint" }, plan.changed ? uiText("确认后保存到服务器，保存前会备份。") : uiText("服务器上的本页设置已经是默认值。")),
      el("p", { class: "hint" }, hasDraft ? uiText("本页对应的未保存草稿也将清除。") : ""), apply);
    apply.addEventListener("click", async () => {
      apply.disabled = true;
      try {
        const r = await api("POST", "/page-defaults", { page: scope, expectedRevision: plan.revision, apply: true });
        if (scope === "list") { draft = null; rDraft = null; $("eCustomId").value = ""; $("rHash").value = ""; }
        if (scope === "map") moves.clear();
        if (scope === "orders") { oSel = null; oDraft = null; $("oNewsMsg").value = ""; }
        if (scope === "custom") { xSel = null; xDraft = null; xOrig = null; rDraft = null; }
        if (scope === "settings" && !rDirty()) rDraft = null;
        // Rebuild the right-hand editor from the new baseline, but keep unrelated drafts.
        await load(true, scope !== "list");
        for (const i of moves.keys()) if (!planet(i)) moves.delete(i);
        if (scope === "custom") { renderList(); renderMap(); }
        dlg.close(); toast(uiText`${uiText(page.name)}已恢复默认${r.sequence ? uiText("，sequence {0}", r.sequence) : ""}`);
      } catch (err) {
        if (err.message !== "401") toast(uiText("恢复失败：") + localizedServerMessage(err.message), true);
        // A changed revision needs a new preview; never silently retry an old plan.
        dlg.close();
      }
    });
  } catch (err) { if (dlg.open && body.firstChild === marker) dlg.close(); if (err.message !== "401") toast(localizedServerMessage(err.message), true); }
}
$("btnPageDefaults").addEventListener("click", () => showPageDefaults(tab));
$("btnDefaultSettings").addEventListener("click", () => showPageDefaults("settings"));
function download(name, text) {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: "application/json" })), download: name });
  document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}
window.addEventListener("beforeunload", (e) => { if ((draft && sel !== null && dirty()) || (oDraft && oDirty()) || moves.size || (xDraft && xDirty()) || rDirty()) { e.preventDefault(); e.returnValue = ""; } });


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
function orderKindName(kind) { return kind.id === "major" ? term("majorOrder", kind.zh) : (interfaceLanguage === "en" ? kind.title_en : uiText(kind.zh)); }
function orderById(id) { return (S.orders.assignments || []).find((a) => a.id32 === id); }
function showRightPane() {
  const onOrders = tab === "orders" || tab === "custom";
  $("empty").classList.toggle("hidden", onOrders || sel !== null);
  $("editor").classList.toggle("hidden", onOrders || sel === null);
  $("customEmpty").classList.toggle("hidden", tab !== "custom" || !!xDraft);
  $("customEditor").classList.toggle("hidden", tab !== "custom" || !xDraft);
  $("orderEmpty").classList.toggle("hidden", tab !== "orders" || oDraft);
  $("orderEditor").classList.toggle("hidden", tab !== "orders" || !oDraft);
}

function defaultTitle(kind, lang) { const m = kindMeta(kind); return lang === "en" ? m.title_en : m.title_zh; }
function freshOrder(kind) {
  const m = kindMeta(kind || "major");
  return {
    _kind: m.id, _lang: "zh", _briefing: !!m.briefing, _news: true, _newsId: null, newsMessage: null,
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
    newsMessage: (S.orders.news || []).find(n => n.id === raw._newsId)?.message ?? null,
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
  const saved = orderFrom(raw);
  return oDraft._news !== saved._news || (oDraft._news && oDraft.newsMessage !== saved.newsMessage)
    || JSON.stringify(orderPayload(oDraft)) !== JSON.stringify(orderPayload(saved));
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
  if (o.officialPresent) hint.push(uiText`官方当前还有 ${o.officialPresent} 条指令` + (S.settings.officialAssignments === false ? uiText("（已隐藏，不写入快照）") : uiText("（会写入快照）")));
  if (o.staleOfficialNews) hint.push(uiText("已缓存的官方新闻是战争早期的旧条目；附带官方新闻时，从时间戳 0 拉新闻的客户端可能先看到它们。发布自定义新闻时建议关掉「附带官方新闻」，或打开「自定义排在前面」。"));
  $("oOfficialHint").textContent = hint.join(" ");
  const box = $("orderList"); box.replaceChildren();
  const rows = o.assignments || [];
  if (!rows.length) box.append(el("div", { class: "emptyhint" }, uiText("还没有自定义指令")));
  for (const a of rows) {
    const k = kindMeta(a._kind);
    const left = a._expiresIn;
    const s = a.setting || {};
    const line = el("div", { class: "orow" + (oSel === a.id32 ? " sel" : "") + (a._expired ? " expired" : ""), onclick: () => pickOrder(a.id32) },
      el("div", {},
        el("span", { class: "kbadge" + (k.inferred ? " inferred" : "") }, orderKindName(k) + (k.inferred ? uiText(" · 推断") : "")),
        el("span", { class: "otitle" }, s.overrideTitle || ("#" + a.id32)),
        el("small", {}, uiText`id32 ${a.id32} · ${a._expired ? uiText("已到期") : (left != null ? uiText("剩余 ") + fmtLeft(left) : "")} · ${(s.tasks||[]).length} 个任务`)),
      el("span", { class: "hint" }, a._briefing ? uiText("简报") : "")
    );
    box.append(line);
  }
  const live = (o.snapshot || []).length, cap = o.max || 16;
  if (rows.length) box.append(el("p", { class: "hint" }, uiText`快照中现有 ${live} / ${cap} 条（含${S.settings.officialAssignments === false ? uiText("已隐藏的") : ""}官方）。`));
  renderOrderEditor();
}

function pickOrder(id) {
  if (oDraft && oDirty() && !confirm(uiText("当前指令有未保存的修改，放弃？"))) return;
  const raw = orderById(id);
  if (!raw) return;
  oSel = id; oDraft = orderFrom(raw); renderOrders();
}
$("btnNewOrder").addEventListener("click", () => {
  if (oDraft && oDirty() && !confirm(uiText("当前指令有未保存的修改，放弃？"))) return;
  oSel = "new"; oDraft = freshOrder("major"); renderOrders();
});

function planetOptions(selected) {
  const frag = [];
  frag.push(el("option", { value: "", selected: !selected }, uiText("选择星球")));
  for (const p of S.planets) {
    frag.push(el("option", { value: p.index, selected: Number(selected) === p.index }, `#${p.index} ${pname(p)}`));
  }
  return frag;
}

function renderOrderEditor() {
  showRightPane();
  if (tab !== "orders" || !oDraft) return;
  const d = oDraft, k = kindMeta(d._kind);
  $("oName").textContent = oSel === "new" ? uiText("新建指令") : (d.title || (uiText("指令 #") + d.id32));
  $("oMeta").textContent = orderKindName(k) + (k.inferred ? uiText("（格式为推断，尚未用官方 JSON 核实）") : uiText("（标题与 type 已用官方样本核实）")) + (d.id32 ? " · id32 " + d.id32 : "");
  const selKind = $("oKind");
  selKind.replaceChildren(...orderKinds().map((m) => el("option", { value: m.id }, orderKindName(m) + (m.inferred ? uiText("（推断）") : ""))));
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
  $("oNewsMsg").value = d._news ? (d.newsMessage ?? suggestedNews(d)) : "";
  $("oHelp").textContent = uiText(KIND_HELP[d._kind] || "");
  $("oTaskCount").textContent = `${d.tasks.length} / ${(S.orders.maxTasks || 8)}`;
  const box = $("oTasks"); box.replaceChildren();
  d.tasks.forEach((t, i) => box.append(taskRow(t, i)));
  if (!d.tasks.length) box.append(el("div", { class: "hint" }, uiText("用上面的按钮添加任务。解放和守住要选星球；击杀类无法根据任务结束报告自动累计进度。")));
  $("btnDeleteOrder").classList.toggle("hidden", oSel === "new");
  $("btnSaveOrder").disabled = d.tasks.length === 0;
}

function taskRow(t, i) {
  const name = {liberate:uiText("解放星球"), hold:uiText("到期守住"), defend:uiText("防守成功次数（推断）"), kill:uiText("击杀敌人")}[t.tmpl] || (uiText("类型 ") + t.type);
  const row = el("div", { class: "otask" }, el("span", { class: "tname" }, name));
  if (t.tmpl === "liberate" || t.tmpl === "hold") {
    const sel = el("select", { onchange: (e) => { t.planet = Number(e.target.value); } });
    sel.append(...planetOptions(t.planet));
    row.append(el("label", {}, uiText("星球"), sel));
  }
  if (t.tmpl === "defend") {
    row.append(el("label", {}, uiText("成功次数"), el("input", { type: "number", min: 1, max: 1000000, value: t.goal || 1, oninput: (e) => { t.goal = Number(e.target.value); } })));
    const race = el("select", { onchange: (e) => { t.race = Number(e.target.value); } });
    for (const r of RACES) race.append(el("option", { value: r.v, selected: Number(t.race||0) === r.v }, ownerName(r.v) || uiText(r.n)));
    row.append(el("label", {}, uiText("阵营"), race));
    const ps = el("select", { onchange: (e) => { t.planet = e.target.value === "" ? 0 : Number(e.target.value); } });
    ps.append(...planetOptions(t.planet));
    row.append(el("label", {}, uiText("星球（可选）"), ps));
  }
  if (t.tmpl === "kill") {
    row.append(el("label", {}, uiText("击杀数量"), el("input", { type: "number", min: 1, max: 1000000000, value: t.goal || 1, oninput: (e) => { t.goal = Number(e.target.value); } })));
    const race = el("select", { onchange: (e) => { t.race = Number(e.target.value); } });
    for (const r of RACES) race.append(el("option", { value: r.v, selected: Number(t.race||0) === r.v }, ownerName(r.v) || uiText(r.n)));
    row.append(el("label", {}, uiText("阵营"), race));
    row.append(el("label", {}, uiText("武器 id32（0=不限）"), el("input", { type: "number", min: 0, value: t.weapon || 0, oninput: (e) => { t.weapon = Number(e.target.value); } })));
  }
  row.append(el("button", { class: "ghost small", type: "button", onclick: () => { oDraft.tasks.splice(i, 1); if (!oDraft._flagsManual) oDraft.flags = suggestedFlags(oDraft.tasks); renderOrderEditor(); } }, uiText("移除")));
  return row;
}

document.querySelectorAll(".order-templates button").forEach((b) => b.addEventListener("click", () => {
  if (!oDraft) return;
  if (oDraft.tasks.length >= (S.orders.maxTasks || 8)) { toast(uiText("每条指令最多 ") + (S.orders.maxTasks || 8) + uiText(" 个任务"), true); return; }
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
  renderOrderEditor();
});
$("oTitle").addEventListener("input", (e) => { if (!oDraft) return; oDraft.title = e.target.value; oDraft._titleManual = true; });
$("oHours").addEventListener("input", (e) => { if (!oDraft) return; oDraft.hours = Number(e.target.value); oDraft._hoursManual = true; oDraft.endsAt = undefined; });
$("oBrief").addEventListener("input", (e) => { if (!oDraft) return; oDraft.brief = e.target.value; if (oDraft._news && oDraft.newsMessage === null) $("oNewsMsg").value = suggestedNews(oDraft); });
$("oTaskDesc").addEventListener("input", (e) => { if (!oDraft) return; oDraft.taskDesc = e.target.value; });
$("oMedals").addEventListener("input", (e) => { if (!oDraft) return; oDraft.medals = Number(e.target.value); oDraft._medalsManual = true; });
$("oFlags").addEventListener("input", (e) => { if (!oDraft) return; oDraft.flags = Number(e.target.value); oDraft._flagsManual = true; });
$("oId32").addEventListener("input", (e) => { if (!oDraft || (oSel !== "new" && oDraft.id32)) return; const n = Number(e.target.value); oDraft.id32 = n > 0 ? n : null; });
$("oBriefing").addEventListener("change", (e) => { if (!oDraft) return; oDraft._briefing = e.target.checked; });
$("oNews").addEventListener("change", (e) => { if (!oDraft) return; oDraft._news = e.target.checked; if (e.target.checked && !$("oNewsMsg").value) $("oNewsMsg").value = suggestedNews(oDraft); renderOrderEditor(); });
$("oNewsMsg").addEventListener("input", e => { if (oDraft) oDraft.newsMessage = e.target.value; });

$("btnUndoOrder").addEventListener("click", () => {
  if (oSel === "new") oDraft = freshOrder(oDraft ? oDraft._kind : "major");
  else { const raw = orderById(oSel); oDraft = raw ? orderFrom(raw) : freshOrder("major"); }
  $("oNewsMsg").value = ""; renderOrderEditor();
});
$("btnDeleteOrder").addEventListener("click", async () => {
  if (oSel === "new" || !oDraft) return;
  if (!confirm(uiText("删除这条自定义指令？配套新闻（若有）会一并删除。"))) return;
  const keep = (S.orders.assignments || []).filter((a) => a.id32 !== oSel);
  const dropNews = oDraft._newsId;
  const news = (S.orders.news || []).filter((n) => n.id !== dropNews);
  try {
    const r = await api("POST", "/orders", { assignments: keep, news });
    toast(warnToast(uiText("已删除"), r)); oSel = null; oDraft = null; await load(true);
  } catch (err) { if (err.message !== "401") toast(uiText("删除失败：") + localizedServerMessage(err.message), true); }
});
$("btnSaveOrder").addEventListener("click", async () => {
  if (!oDraft) return;
  if (!oDraft.tasks.length) { toast(uiText("请先添加任务"), true); return; }
  if (oDraft.tasks.some((t) => (t.tmpl === "liberate" || t.tmpl === "hold") && !t.planet)) { toast(uiText("解放/守住任务请选择星球"), true); return; }
  const payload = orderPayload(oDraft);
  if (oSel !== "new") payload.id32 = oSel;
  const list = (S.orders.assignments || []).map((a) => a.id32 === payload.id32 ? payload : a);
  if (oSel === "new") list.push(payload);
  let news = (S.orders.news || []).map((n) => ({ ...n }));
  if (oDraft._news) {
    const nid = oDraft._newsId || nextNewsId(news);
    payload._newsId = nid;
    const item = { id: nid, published: S.orders.warTime, type: 0, tagIds: [], message: oDraft.newsMessage ?? suggestedNews(oDraft) };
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
    toast(warnToast(uiText("指令已保存，玩家约 1 分钟内看到"), r), !!(r.warnings || []).length);
    const saved = (r.assignments || []).find((a) => a.id32 === payload.id32) || (r.assignments || []).at(-1);
    oSel = saved ? saved.id32 : oSel; oDraft = null; await load(true);
  } catch (err) { if (err.message !== "401") toast(uiText("保存失败：") + localizedServerMessage(err.message), true); }
});
function nextNewsId(news) {
  const used = news.map((n) => n.id).filter((x) => typeof x === "number");
  return Math.max(9000, ...used, 9000) + 1;
}
function warnToast(head, r) { return head + uiText("，sequence {0}", r.sequence) + ((r.warnings || []).length ? uiText("。注意：") + localizedNotices(r.warnings) : ""); }

$("oOfficialAsg").addEventListener("change", (e) => saveSetting({ officialAssignments: e.target.checked }));
$("oOfficialNews").addEventListener("change", (e) => saveSetting({ officialNews: e.target.checked }));
$("oConfigFirst").addEventListener("change", (e) => saveSetting({ configFirst: e.target.checked }));


// ---------- appearance: theme / glass / accent (localStorage; not secret) ----------
const ACCENTS = ["#a78bfa", "#60a5fa", "#34d399", "#f2c94c", "#fb7185", "#f97316", "#22d3ee"];
const MOT = { accent: "#d2102b", ink: "#ffffff" };   // Ministry of Truth red/black style (default)
const DEFAULT_LOOK = { style: "mot", mode: "dark", glass: "frosted", accent: ACCENTS[0], stars: true };
const pref = Object.assign({}, DEFAULT_LOOK,
  (() => { try { return JSON.parse(localStorage.getItem("hfwarLook") || "{}"); } catch (_) { return {}; } })());
const mq = window.matchMedia("(prefers-color-scheme: light)");
function inkFor(hex) { const n = parseInt(hex.slice(1), 16); const l = (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255; return l > 0.6 ? "#14121f" : "#ffffff"; }
function applyLook() {
  const root = document.documentElement;
  if (!["mot", "glass"].includes(pref.style)) pref.style = "mot";
  const mot = pref.style === "mot";
  root.dataset.style = pref.style;
  root.dataset.theme = mot ? "dark" : (pref.mode === "auto" ? (mq.matches ? "light" : "dark") : pref.mode);
  root.dataset.glass = pref.glass;
  if (!/^#[0-9a-f]{6}$/i.test(pref.accent)) pref.accent = ACCENTS[0];
  root.style.setProperty("--accent", mot ? MOT.accent : pref.accent);
  root.style.setProperty("--accent-ink", mot ? MOT.ink : inkFor(pref.accent));
  document.querySelectorAll("#segStyle button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.style));
  document.querySelectorAll("#segMode button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.mode));
  document.querySelectorAll("#segGlass button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.glass));
  document.querySelectorAll("#accents button").forEach((b) => b.classList.toggle("on", b.dataset.v === pref.accent));
  $("accentPick").value = pref.accent; $("starsOn").checked = pref.stars;
  $("btnResetLook").disabled = Object.entries(DEFAULT_LOOK).every(([k,v]) => pref[k] === v);
  localStorage.setItem("hfwarLook", JSON.stringify(pref));
  stars.reset();
}
ACCENTS.forEach((c, i) => $("accents").append(el("button", { class: "a" + i, "data-v": c, title: c, onclick: () => { pref.accent = c; applyLook(); } })));
document.querySelectorAll("#segStyle button").forEach((b) => b.addEventListener("click", () => { pref.style = b.dataset.v; applyLook(); }));
document.querySelectorAll("#segMode button").forEach((b) => b.addEventListener("click", () => { pref.mode = b.dataset.v; applyLook(); }));
document.querySelectorAll("#segGlass button").forEach((b) => b.addEventListener("click", () => { pref.glass = b.dataset.v; applyLook(); }));
$("accentPick").addEventListener("input", (e) => { pref.accent = e.target.value; applyLook(); });
$("starsOn").addEventListener("change", (e) => { pref.stars = e.target.checked; applyLook(); });
$("btnResetLook").addEventListener("click", () => { Object.assign(pref, DEFAULT_LOOK); applyLook(); toast(uiText("已恢复默认外观")); });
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
      if (document.documentElement.dataset.style === "mot") ctx.globalAlpha *= 0.5;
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



// ---------- 地形模板（data/terrains.json：165 条隐藏行 + 现有星球） ----------
const REGION_ZH = { region_arctic: "冰川", region_coniferous: "针叶林", region_deciduous: "落叶林", region_magma: "熔岩", region_moor: "荒原",
  region_oasis: "绿洲", region_primordial: "原始丛林", region_sandy: "沙漠", region_swamp: "沼泽", region_rift: "裂隙", region_bug_hiveworld: "虫巢",
  region_superearth: "超级地球", region_generation_testing: "生成测试" };
const TERRAIN_GROUP = { featured: "隐藏地形 · UVP / 寂域 / 教程（火星）/ 异常", dev: "隐藏地形 · 开发测试行 DEV", template: "隐藏地形 · 生态模板行（无名 / 通用）", unused: "隐藏地形 · 未上战场的星" };
function hiddenTerrains() { return S.hiddenTerrains || (S.terrainPresets || []).map((t) => ({ ...t, kind: "featured" })); }
function hiddenTerrain(h) { return hiddenTerrains().find((t) => t.settingsHash === h); }
function regionZh(r) { return uiText(REGION_ZH[r] || (r || "").replace(/^region_/, "")); }
function regionInfo(h) {
  const r = (S.terrainRegions || {})[String(h)];
  if (!r) return { short: uiText("分区未知"), long: uiText("城市分区：未知（分区是服务器 WarInfo 按星球编号定义的，这一行在战况数据里没有编号，静态数据推不出来）") };
  if (!r.count) return { short: uiText("无分区"), long: uiText`城市分区：0（底图 WarInfo 里 #${r.planet} 没有 planetRegions）` };
  const parts = ["巨型城市", "城市", "小镇", "聚落"].filter((k) => r.sizes[k]).map((k) => `${uiText(k)} ${r.sizes[k]}`);
  for (const k of Object.keys(r.sizes)) if (!["巨型城市", "城市", "小镇", "聚落"].includes(k)) parts.push(`size ${k}: ${r.sizes[k]}`);
  return { short: uiText`分区 ${r.count}（${parts.join(" / ")}）`, long: uiText`城市分区：${r.count} 个（${parts.join("、")}），来自底图 WarInfo 里 #${r.planet} 的 planetRegions；换地形不会带上分区，要用「复制城市分区自 ${r.planet}」` };
}
function terrainLabel(t) {
  const nm = (displayName(t.names, interfaceLanguage === "en" ? t.name : t.zh || t.name) || uiText("（无名）")) + " · " + t.debug;
  return `${nm} · ${t.setup}${t.region ? " / " + regionZh(t.region) : ""} · ${regionInfo(t.settingsHash).short} · ${t.settingsHash}`;
}
function terrainDesc(h) {
  if (!h) return "";
  const t = hiddenTerrain(h);
  if (t) return uiText`隐藏地形：${t.name || uiText("（无名）")}，debug ${t.debug}，setup ${t.setup}，region ${t.region || "?"}${t.row !== undefined ? uiText`，planet_data 第 ${t.row} 行` : ""}${t.note ? uiText("；{0}", t.note) : ""}。` +
    (t.name ? uiText("名字按 debug_name 从 hd2-datamined 对上（build ") + (S.terrainNameBuild || "26088801") + uiText("），") : "") + uiText("settingsHash 来自 host-ops catalog_data.c。") + " " + regionInfo(h).long + uiText("。");
  const q = S.planets.find((p) => p.settingsHash === h && !p.terrainHidden);
  if (q) return uiText`现有星球 #${q.index} ${pname(q)} 的地形：${q.terrain || q.biome || "?"}（选它等于复制那颗星的名字和地形）。` + regionInfo(h).long + uiText("。");
  return uiText("目录外的 settingsHash：不在 438 行里，游戏里会怎样未知（实验）。");
}

// ---------- 自创星球 (config customPlanets) ----------
const X_HELP = {
  new: "新建：用一个底图里没有的编号新增一颗星。settingsHash 选客户端里已有的地形模板（含 UVP、寂域源头、教程火星等隐藏行），游戏里的名字和地形都由它决定。服务器会同时写 planetInfos 和 planetStatus（同一编号、同一坐标）。保存后在「列表」里选中它，用原来的战役 / 城市分区 / 防守、效果和变种编辑器配置；任务组和具体任务由 host-ops F11 在入口星上选。【未验证】HellForge 下游戏是否接受新编号还没有实测。",
  override: "覆盖：改底图里已有星球的字段，只改你填了的项。常用：换地形模板（settingsHash）、把 264/265 这类在原点的星挪出来、或把星藏到原点当入口星。删除这条设置就恢复底图。",
};
function xDirty() { return xDraft && JSON.stringify(xDraft) !== xOrig; }
function customLabel(e) { const p = planet(e.index); return e.label || (p ? pname(p) : "#" + e.index); }
function renderCustom() {
  if (!S) return;
  const box = $("customList"); box.replaceChildren();
  const list = S.customPlanets || [];
  if (!list.length) box.append(el("p", { class: "hint" }, uiText("还没有自创星球或覆盖设置。")));
  for (const e of list) {
    const preset = hiddenTerrain(e.settingsHash);
    box.append(el("div", { class: "prow" + (e.index === xSel ? " sel" : ""), onclick: () => pickCustom(e.index) },
      el("span", { class: "idx" }, "#" + e.index),
      el("span", { class: "pn" }, customLabel(e), el("small", {}, preset ? " " + (preset.name || preset.debug) : (e.settingsHash ? " hash " + e.settingsHash : ""))),
      el("span", { class: "kbadge" }, e.mode === "override" ? uiText("覆盖") : uiText("新建")),
      el("span", { class: "ec" }, e.hidden ? uiText("原点") : (e.position ? `(${e.position.x}, ${e.position.y})` : ""))));
  }
  showRightPane();
  renderCustomEditor();
}
function pickCustom(i) {
  if (xDraft && xDirty() && !confirm(uiText("当前自创星球有未保存的修改，放弃？"))) return;
  const found = (S.customPlanets || []).find((e) => e.index === i);
  xSel = i; xDraft = JSON.parse(JSON.stringify(found)); xOrig = JSON.stringify(found);
  renderCustom();
}
function nextFreeIndex() {
  const used = new Set([...(S.baseIndices || []), ...(S.customPlanets || []).map((e) => e.index)]);
  let i = 274; while (used.has(i)) i++; return i;
}
$("btnNewCustom").addEventListener("click", () => {
  if (xDraft && xDirty() && !confirm(uiText("当前自创星球有未保存的修改，放弃？"))) return;
  const t = hiddenTerrains()[0];
  xSel = "new"; xDraft = { index: nextFreeIndex(), mode: "new", label: t ? t.name + uiText("（自创）") : "", settingsHash: t ? t.settingsHash : 0, hidden: true, initialOwner: 1, owner: 1 };
  xOrig = "{}"; renderCustom();
});
$("btnNewOverride").addEventListener("click", () => {
  if (xDraft && xDirty() && !confirm(uiText("当前自创星球有未保存的修改，放弃？"))) return;
  const idx = sel !== null && (S.baseIndices || []).includes(sel) ? sel : 264;
  xSel = "new"; xDraft = { index: idx, mode: "override" }; xOrig = "{}"; renderCustom();
});
function optNum(v) { if (v === "" || v === null || v === undefined) return undefined; const n = Number(v); return Number.isFinite(n) ? n : NaN; }
function setOrDel(key, v) { if (v === undefined) delete xDraft[key]; else xDraft[key] = v; }
function xChecks() {
  const d = xDraft, out = [];
  const inBase = (S.baseIndices || []).includes(d.index);
  if (!Number.isInteger(d.index) || d.index < 0) out.push(["err", uiText("星球编号要是非负整数")]);
  if (d.mode === "new" && inBase) out.push(["err", uiText`#${d.index} 已在底图里：改用「覆盖现有星球」`]);
  if (d.mode === "override" && !inBase) out.push(["err", uiText`#${d.index} 不在底图里：改用「新建」`]);
  if (d.mode === "new" && !d.settingsHash) out.push(["err", uiText("新建需要地形模板 settingsHash")]);
  for (const k of ["settingsHash", "planetNameId32", "planetBiomeId32", "sector", "maxHealth", "health", "copyRegionsFrom"])
    if (k in d && !Number.isInteger(d[k])) out.push(["err", uiText`${k} 要是整数`]);
  if ("regenPerSecond" in d && !(d.regenPerSecond >= 0)) out.push(["err", uiText("regenPerSecond 要是非负数")]);
  if (d.position && (Math.abs(d.position.x) > 1 || Math.abs(d.position.y) > 1 || !Number.isFinite(d.position.x) || !Number.isFinite(d.position.y))) out.push(["err", uiText("坐标要在 -1..1 之间")]);
  const others = new Set([...(S.baseIndices || []), ...(S.customPlanets || []).map((e) => e.index)]);
  for (const w of d.waypoints || []) if (!others.has(w) || w === d.index) out.push(["warn", uiText`waypoint #${w} 不存在或是自己，保存后会被去掉`]);
  if (d.position && !d.hidden) { const o = overlapsOf(d.index, d.position); if (o.length) out.push(["warn", uiText("和 ") + o.map((q) => "#" + q.index).join("、") + uiText(" 重叠")]); }
  if (d.hidden) out.push(["info", uiText("藏在原点 (0,0)：星图上和超级地球重叠，可以当 host-ops 入口星用（入口必须是战况里有的星）")]);
  if (d.unreachable) out.push(["warn", uiText("1190「无法抵达」可能让这颗星不出任务")]);
  if ("planetNameId32" in d || "planetBiomeId32" in d) out.push(["warn", uiText("planetNameId32 / planetBiomeId32 的含义没有核实")]);
  const preset = hiddenTerrain(d.settingsHash);
  if (d.settingsHash && !preset && !S.planets.some((p) => p.settingsHash === d.settingsHash)) out.push(["warn", uiText("这个 settingsHash 不在 438 行目录（隐藏地形 + 现有星球）里，实验")]);
  if (preset && preset.kind === "dev") out.push(["info", uiText("DEV 开发测试行：开发用地图，能不能正常出任务未知")]);
  if (d.mode === "new") out.push(["info", uiText("【未验证】HellForge 下游戏是否接受新编号、能否开局，需要在游戏里实测")]);
  for (const n of (S.customNotes || {})[String(d.index)] || []) out.push(["warn", uiText("服务器（按已保存的配置）：") + localizedServerMessage(n)]);
  return out;
}
function renderCustomEditor() {
  if (!xDraft) return;
  const d = xDraft;
  $("xName").textContent = xSel === "new" ? (d.mode === "new" ? uiText("新建星球") : uiText("覆盖现有星球")) : `#${d.index} ${customLabel(d)}`;
  const p = planet(d.index);
  $("xMeta").textContent = p ? uiText`当前快照：settingsHash ${p.settingsHash} · 坐标 (${p.x}, ${p.y}) · ${ownerName(p.owner) || p.owner} · ${p.campaign ? uiText("有战役") : uiText("无战役")}` : uiText("保存后出现在列表和星图里");
  $("xHelp").textContent = uiText(X_HELP[d.mode] || "");
  $("xMode").value = d.mode; $("xIndex").value = d.index; $("xLabel").value = d.label || "";
  renderTerrainSelect();
  $("xPresetSrc").textContent = uiText("地形来源：") + (S.terrainSource || S.terrainPresetSource || "");
  $("xTerrainInfo").textContent = terrainDesc(d.settingsHash);
  $("xHash").value = d.settingsHash ?? ""; $("xRegions").value = d.copyRegionsFrom ?? "";
  $("xNameId").value = d.planetNameId32 ?? ""; $("xBiomeId").value = d.planetBiomeId32 ?? "";
  const pos = d.position || (p ? { x: p.x, y: p.y } : { x: 0, y: 0 });
  $("xX").value = pos.x; $("xY").value = pos.y; $("xX").disabled = $("xY").disabled = !!d.hidden;
  $("xSector").value = d.sector ?? ""; $("xWay").value = (d.waypoints || []).join(", ");
  $("xHidden").checked = !!d.hidden; $("xUnreach").checked = !!d.unreachable; $("xDisabled").checked = !!d.disabled;
  $("xInitOwner").value = d.initialOwner ?? ""; $("xOwner").value = d.owner ?? "";
  $("xMaxHp").value = d.maxHealth ?? ""; $("xHp").value = d.health ?? ""; $("xRegen").value = d.regenPerSecond ?? "";
  const msgs = xChecks(); const ul = $("xMsgs"); ul.replaceChildren(...msgs.map(([k, m]) => el("li", { class: k }, m)));
  const bad = msgs.some(([k]) => k === "err");
  $("btnSaveCustom").disabled = bad || (xSel !== "new" && !xDirty());
  $("btnUndoCustom").disabled = !xDirty();
  $("btnDeleteCustom").disabled = xSel === "new";
  $("btnEditCampaign").disabled = !p;
}
function renderTerrainSelect() {
  const d = xDraft, ps = $("xPreset"), f = ($("xPresetFilter").value || "").trim().toLowerCase();
  const ok = (label, h) => !f || h === d.settingsHash || label.toLowerCase().includes(f);
  ps.replaceChildren(el("option", { value: "" }, d.mode === "override" ? uiText("（不改地形）") : uiText("（自己填 settingsHash）")));
  const groups = new Map();
  for (const t of hiddenTerrains()) {
    const g = t.kind === "unused" ? `${uiText(TERRAIN_GROUP.unused)} · ${regionZh(t.region)}` : uiText(TERRAIN_GROUP[t.kind] || TERRAIN_GROUP.template);
    const label = [terrainLabel(t), t.name, t.zh, ...Object.values(t.names || {}), t.group].join(" ") + (t.group === "tutorial" ? " 火星 mars" : "") + " 隐藏";
    if (!ok(label, t.settingsHash)) continue;
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(el("option", { value: t.settingsHash, selected: t.settingsHash === d.settingsHash }, terrainLabel(t)));
  }
  const n = [...groups.values()].reduce((a, b) => a + b.length, 0);
  for (const [g, opts] of groups) ps.append(el("optgroup", { label: `${g}（${opts.length}）` }, ...opts));
  const hid = new Set(hiddenTerrains().map((t) => t.settingsHash));
  const seen = new Set();
  const donors = S.planets.filter((q) => q.settingsHash && !hid.has(q.settingsHash) && !seen.has(q.settingsHash) && seen.add(q.settingsHash))
    .map((q) => [q, `#${q.index} ${pname(q)} · ${q.terrain || q.biome || "?"} · ${regionInfo(q.settingsHash).short} · ${q.settingsHash}`]).filter(([q, l]) => ok([l, q.zh, q.en, ...Object.values(q.names || {})].join(" "), q.settingsHash));
  if (donors.length) ps.append(el("optgroup", { label: uiText`现有星球的地形（${donors.length}）` }, ...donors.map(([q, l]) => el("option", { value: q.settingsHash, selected: q.settingsHash === d.settingsHash && !hid.has(d.settingsHash) }, l))));
  $("xPresetFilter").title = f ? uiText`筛出隐藏地形 ${n} 条、现有星球 ${donors.length} 颗` : uiText`隐藏地形 ${hid.size} 条`;
}
$("xPresetFilter").addEventListener("input", () => { if (xDraft) renderTerrainSelect(); });
function bindX(id, fn, ev) { $(id).addEventListener(ev || "change", (e) => { fn(e.target); renderCustomEditor(); }); }
bindX("xMode", (t) => { xDraft.mode = t.value; });
bindX("xIndex", (t) => { xDraft.index = Number(t.value); });
bindX("xLabel", (t) => { setOrDel("label", t.value.trim() || undefined); }, "input");
bindX("xPreset", (t) => { if (t.value) xDraft.settingsHash = Number(t.value); else if (xDraft.mode === "override") delete xDraft.settingsHash; });
bindX("xHash", (t) => { setOrDel("settingsHash", optNum(t.value.trim())); });
bindX("xRegions", (t) => { setOrDel("copyRegionsFrom", optNum(t.value)); });
bindX("xNameId", (t) => { setOrDel("planetNameId32", optNum(t.value.trim())); });
bindX("xBiomeId", (t) => { setOrDel("planetBiomeId32", optNum(t.value.trim())); });
function xPos() { const x = optNum($("xX").value), y = optNum($("xY").value); if (x === undefined || y === undefined) delete xDraft.position; else xDraft.position = { x: snapPos(clampPos(x)), y: snapPos(clampPos(y)) }; }
bindX("xX", xPos); bindX("xY", xPos);
bindX("xSector", (t) => { setOrDel("sector", optNum(t.value)); });
bindX("xWay", (t) => { const w = t.value.split(/[,，\s]+/).filter(Boolean).map(Number); setOrDel("waypoints", w.length ? w : undefined); });
bindX("xHidden", (t) => { if (t.checked) xDraft.hidden = true; else delete xDraft.hidden; });
bindX("xUnreach", (t) => { if (t.checked) xDraft.unreachable = true; else delete xDraft.unreachable; });
bindX("xDisabled", (t) => { if (t.checked) xDraft.disabled = true; else delete xDraft.disabled; });
bindX("xInitOwner", (t) => { setOrDel("initialOwner", optNum(t.value)); });
bindX("xOwner", (t) => { setOrDel("owner", optNum(t.value)); });
bindX("xMaxHp", (t) => { setOrDel("maxHealth", optNum(t.value)); });
bindX("xHp", (t) => { setOrDel("health", optNum(t.value)); });
bindX("xRegen", (t) => { setOrDel("regenPerSecond", optNum(t.value)); });
$("btnAutoWay").addEventListener("click", () => {
  const pos = xDraft.position || { x: Number($("xX").value), y: Number($("xY").value) };
  if (xDraft.hidden) { toast(uiText("藏在原点时不连线"), true); return; }
  const near = S.planets.filter((q) => q.index !== xDraft.index && !q.atOrigin && q.x !== null)
    .map((q) => [Math.hypot(q.x - pos.x, q.y - pos.y), q.index]).sort((a, b) => a[0] - b[0]).slice(0, 2).map((a) => a[1]);
  xDraft.waypoints = near; renderCustomEditor();
});
$("btnUndoCustom").addEventListener("click", () => {
  if (xSel === "new") { xSel = null; xDraft = null; xOrig = null; }
  else { xDraft = JSON.parse(xOrig); }
  renderCustom();
});
$("btnSaveCustom").addEventListener("click", async () => {
  // Editing always names the entry it edits (oldIndex), so keeping or changing the number both work;
  // the 新建 form says create:true so it can't silently overwrite an existing entry.
  const body = { ...xDraft }; if (xSel === "new") body.create = true; else body.oldIndex = xSel;
  try {
    const r = await api("POST", "/custom-planet", body);
    xSel = r.entry.index; xOrig = JSON.stringify(r.entry); xDraft = JSON.parse(xOrig);
    const warn = (r.warnings || []).length ? uiText(" 注意：") + localizedNotices(r.warnings) : "";
    toast(uiText`已保存 #${r.entry.index}，sequence ${r.sequence}。${warn}`, false);
    await load(true);
  } catch (err) { if (err.message !== "401") toast(uiText("保存失败：") + localizedServerMessage(err.message), true); }
});
$("btnDeleteCustom").addEventListener("click", async () => {
  const d = xDraft;
  const msg = d.mode === "new" ? uiText`删除自创星球 #${d.index}？它在列表里的战役 / 效果设置也一起删除。` : uiText`删除 #${d.index} 的覆盖设置（恢复底图的地形 / 坐标等）？`;
  if (!confirm(msg)) return;
  try { const r = await api("POST", "/custom-planet/delete", { index: xSel }); xSel = null; xDraft = null; xOrig = null; toast(uiText`已删除，sequence ${r.sequence}`); await load(true); }
  catch (err) { if (err.message !== "401") toast(uiText("删除失败：") + localizedServerMessage(err.message), true); }
});
$("btnEditCampaign").addEventListener("click", () => {
  const i = xDraft.index;
  document.querySelector('.tabs button[data-tab="list"]').click();
  if (tab === "list") { pick(i); const row = document.querySelector("#list .prow.sel"); if (row) row.scrollIntoView({ block: "center" }); }
});

// ---------- 城市分区编辑（customPlanets[].regions，POST /planet-regions） ----------
let rSel = null, rDraft = null, rOrig = "[]";
const SIZE_ZH = { 0: uiText("聚落"), 1: uiText("小镇"), 2: uiText("城市"), 3: uiText("巨型城市") };
const SIZE_HP = { 0: 100000, 1: 200000, 2: 400000, 3: 600000 };
function regionTpl(h) { return (S.regionCatalog || []).find((c) => c.settingsHash === h); }
function rDirty() { return rDraft !== null && JSON.stringify(rDraft) !== rOrig; }
function rConfigured(p) { return !!(p.custom && Array.isArray(p.custom.regions)); }
function rInit(p) {
  rSel = p.index;
  if (rConfigured(p)) rDraft = JSON.parse(JSON.stringify(p.custom.regions));
  else rDraft = (p.officialRegions || []).slice().sort((a, b) => a.regionIndex - b.regionIndex)
    .map((d) => ({ settingsHash: d.settingsHash, regionSize: d.regionSize, maxHealth: d.maxHealth, flags: d.flags, damageMultiplier: d.damageMultiplier }));
  rOrig = JSON.stringify(rDraft);
}
function tplLabel(c) {
  const pl = planet(c.planetIndex);
  return uiText`${displayName(c.names, c.name) || uiText("（未知名）")} · ${regionSizeName(c.regionSize, c.sizeZh || uiText("规格 ") + c.regionSize)} · 血量 ${Number(c.maxHealth).toLocaleString(interfaceLanguage)}${c.flags ? " · flags " + c.flags : ""} · 来自 #${c.planetIndex} ${pl ? pname(pl) : ""} 第 ${c.regionIndex} 格 · ${c.settingsHash}`;
}
// The enemy race a planet is fought against (owner, else its campaign / campaign config), 0 = none.
function enemyRace(p) {
  if ([2, 3, 4].includes(p.owner)) return p.owner;
  const c = (p.campaigns || []).find((x) => [2, 3, 4].includes(x.race));
  if (c) return c.race;
  const cc = p.campaignConfig || {};
  return [2, 3, 4].includes(cc.campaign_race) ? cc.campaign_race : 0;
}
function rChecks(p) {
  const out = [];
  const live = Object.fromEntries((p.regions || []).map((r) => [r.regionIndex, r]));
  const enemy = enemyRace(p);
  const fights = enemy && (p.campaign || (p.campaigns || []).length || (p.campaignConfig || {}).campaign === true || (p.campaignConfig || {}).force_open === true || [2, 3, 4].includes(p.owner));
  if (rDraft.length > 8) out.push(["warn", uiText`${rDraft.length} 个分区：官方单星最多 8 个，更多能不能显示未知`]);
  const seen = new Map();
  rDraft.forEach((r, i) => {
    if (!Number.isInteger(r.settingsHash) || r.settingsHash <= 0) out.push(["err", uiText`第 ${i} 格：settingsHash 要是正整数`]);
    if (r.maxHealth !== undefined && !(Number.isInteger(r.maxHealth) && r.maxHealth >= 2)) out.push(["err", uiText`第 ${i} 格：maxHealth 要是 ≥2 的整数`]);
    if (r.flags !== undefined && !(Number.isInteger(r.flags) && r.flags >= 0)) out.push(["err", uiText`第 ${i} 格：flags 要是非负整数`]);
    const st = r.status;
    if (st) {
      const mh = r.maxHealth ?? regionTpl(r.settingsHash)?.maxHealth ?? SIZE_HP[r.regionSize ?? 2];
      if (st.health !== undefined && !(Number.isInteger(st.health) && st.health >= 0 && st.health <= mh)) out.push(["err", uiText`第 ${i} 格：血量要是 0..${mh} 的整数`]);
      if (st.availabilityFactor !== undefined && !(st.availabilityFactor >= 0 && st.availabilityFactor <= 1)) out.push(["err", uiText`第 ${i} 格：可用度要在 0..1`]);
    }
    const cur = st || live[i];
    if (!cur) {
      if (fights) out.push(["info", uiText`第 ${i} 格：还没有分区状态行；保存后服务器按战役补上（${ownerName(enemy)}占领、可进入）`]);
      else out.push(["warn", uiText`第 ${i} 格：没有分区状态行（Status），游戏里不会出这个城市的行动。把「状态」改成「自定」并选敌方归属，或给这颗星开战役`]);
    } else if (enemy && cur.owner === 1 && cur.isAvailable !== false) {
      out.push(["warn", uiText`第 ${i} 格：归属超级地球。官方数据里敌方星上的超级地球城市都是「不可进入」（已解放），一般不出城市行动；要打城市就把归属改成${ownerName(enemy)}`]);
    } else if (cur.isAvailable === false) {
      out.push(["info", uiText`第 ${i} 格：不可进入，游戏里这个城市不出行动`]);
    }
    const fl = r.flags ?? regionTpl(r.settingsHash)?.flags ?? 0;
    if (fl === 1 && enemy !== 3) out.push(["warn", uiText`第 ${i} 格：flags=1。官方只有生化斯坦 8 城和 #158 第 3 格是 1（推断是机器人巨型工厂类分区）；敌人不是机器人时可能不出城市任务，建议把 flags 改成 0（未实测）`]);
    if (!regionTpl(r.settingsHash)) out.push(["warn", uiText`第 ${i} 格：${r.settingsHash} 不在官方分区目录里，客户端可能没有这个模板（实验）`]);
    if (seen.has(r.settingsHash)) out.push(["warn", uiText`第 ${i} 格和第 ${seen.get(r.settingsHash)} 格是同一个模板（同名城市）`]);
    else seen.set(r.settingsHash, i);
  });
  const shared = rDraft.filter((r) => (S.regionCatalog || []).some((c) => c.settingsHash === r.settingsHash && c.planetIndex !== p.index));
  if (shared.length) out.push(["info", uiText`${shared.length} 个分区借用了别的星的城市模板（同名城市会出现在两颗星上；官方也有先例：BASE CAMP 8 同时在 #53 和 #226）`]);
  if (rConfigured(p)) out.push(["info", uiText("这颗星的分区来自 config（customPlanets）；「恢复底图分区」可删掉这项设置")]);
  out.push(["info", uiText("【未验证】游戏是否接受新增 / 搬来的分区、地面上城市出现在哪，需要进游戏实测")]);
  return out;
}
function numOrUndef(v) { const t = String(v).trim(); if (t === "") return undefined; const n = Number(t); return Number.isFinite(n) ? n : NaN; }
function renderRegionEditor(p) {
  if (!p) return;
  if (rSel !== p.index || rDraft === null) rInit(p);
  const box = $("rTable"); box.replaceChildren();
  $("rState").textContent = (rConfigured(p) ? uiText("已自定义") : uiText("底图")) + uiText` · ${rDraft.length} 个分区` + (rDirty() ? uiText(" · 未保存") : "");
  const tbl = el("table", { class: "cregion-table rtable" });
  const hr = el("tr", {}, ...[uiText("格"), uiText("城市（模板名）"), uiText("面板备注"), uiText("规格"), "maxHealth", "flags", uiText("状态"), uiText("归属"), uiText("血量"), uiText("可进入"), uiText("可用度"), ""].map((h) => el("th", {}, h)));
  tbl.append(el("thead", {}, hr));
  const tb = el("tbody", {});
  const live = Object.fromEntries((p.regions || []).map((r) => [r.regionIndex, r]));
  rDraft.forEach((r, i) => {
    const tpl = regionTpl(r.settingsHash);
    const upd = (fn) => (e) => { fn(e.target); renderRegionEditor(p); };
    const size = el("select", { onchange: upd((t) => { r.regionSize = Number(t.value); }) },
      ...[3, 2, 1, 0].map((k) => el("option", { value: k, selected: (r.regionSize ?? tpl?.regionSize ?? 2) === k }, regionSizeName(k, SIZE_ZH[k]))));
    const st = r.status;
    const mode = el("select", { onchange: upd((t) => { if (t.value === "keep") delete r.status; else r.status = r.status || { owner: enemyRace(p) || 1, health: r.maxHealth ?? tpl?.maxHealth ?? SIZE_HP[r.regionSize ?? 2], isAvailable: true, availabilityFactor: 1 }; }) },
      el("option", { value: "keep", selected: !st }, live[i] ? uiText("保留当前") : uiText("不写")), el("option", { value: "set", selected: !!st }, uiText("自定")));
    const owner = el("select", { disabled: !st, onchange: upd((t) => { r.status.owner = Number(t.value); }) },
      ...(!st && !live[i] ? [el("option", { value: "", selected: true }, "—")] : []),
      ...[1, 2, 3, 4].map((k) => el("option", { value: k, selected: (st ? st.owner : live[i]?.owner) === k }, ownerName(k))));
    const hp = el("input", { type: "number", min: 0, step: 1, disabled: !st, value: st ? (st.health ?? "") : (live[i]?.health ?? ""), onchange: upd((t) => { const v = numOrUndef(t.value); if (v === undefined) delete r.status.health; else r.status.health = v; }) });
    const av = el("input", { type: "checkbox", disabled: !st, checked: st ? st.isAvailable !== false : !!live[i]?.isAvailable, onchange: upd((t) => { r.status.isAvailable = t.checked; }) });
    const fac = el("input", { type: "number", min: 0, max: 1, step: 0.05, disabled: !st, value: st ? (st.availabilityFactor ?? "") : (live[i]?.availabilityFactor ?? ""), onchange: upd((t) => { const v = numOrUndef(t.value); if (v === undefined) delete r.status.availabilityFactor; else r.status.availabilityFactor = v; }) });
    const mh = el("input", { type: "number", min: 2, step: 1, value: r.maxHealth ?? "", placeholder: String(tpl?.maxHealth ?? SIZE_HP[r.regionSize ?? 2]), onchange: upd((t) => { const v = numOrUndef(t.value); if (v === undefined) delete r.maxHealth; else r.maxHealth = v; }) });
    const fl = el("input", { type: "number", min: 0, step: 1, value: r.flags ?? "", placeholder: String(tpl?.flags ?? 0), onchange: upd((t) => { const v = numOrUndef(t.value); if (v === undefined) delete r.flags; else r.flags = v; }) });
    const lab = el("input", { maxlength: 120, value: r.label || "", placeholder: uiText("只在面板显示"), onchange: upd((t) => { const v = t.value.trim(); if (v) r.label = v; else delete r.label; }) });
    const btns = el("span", { class: "rrow-btns" },
      el("button", { class: "small", title: uiText("上移"), disabled: i === 0, onclick: () => { [rDraft[i - 1], rDraft[i]] = [rDraft[i], rDraft[i - 1]]; renderRegionEditor(p); } }, "↑"),
      el("button", { class: "small danger", title: uiText("删除这个分区"), onclick: () => { rDraft.splice(i, 1); renderRegionEditor(p); } }, "✕"));
    tb.append(el("tr", {}, el("td", {}, String(i)), el("td", {}, (tpl?.name || uiText("（目录外）")) + " ", el("small", { class: "hash" }, String(r.settingsHash))),
      el("td", {}, lab), el("td", {}, size), el("td", {}, mh), el("td", {}, fl), el("td", {}, mode), el("td", {}, owner), el("td", {}, hp), el("td", {}, av), el("td", {}, fac), el("td", {}, btns)));
  });
  tbl.append(tb);
  box.append(rDraft.length ? tbl : el("p", { class: "hint" }, uiText("没有分区。用上面的模板添加，或整颗复制。")));
  renderRegionTpl();
  const cp = $("rCopy"), donors = [...new Set((S.regionCatalog || []).map((c) => c.planetIndex))];
  cp.replaceChildren(...donors.map((i) => { const q = planet(i); const n = (S.regionCatalog || []).filter((c) => c.planetIndex === i); return el("option", { value: i }, uiText`#${i} ${q ? pname(q) : ""} · ${n.length} 个（${[3, 2, 1, 0].map((k) => n.filter((c) => c.regionSize === k).length ? SIZE_ZH[k] + " " + n.filter((c) => c.regionSize === k).length : "").filter(Boolean).join(" / ")}）`); }));
  const msgs = rChecks(p);
  $("rMsgs").replaceChildren(...msgs.map(([k, m]) => el("li", { class: k }, m)));
  $("btnRegSave").disabled = !rDirty() || msgs.some(([k]) => k === "err");
  $("btnRegUndo").disabled = !rDirty();
  $("btnRegReset").disabled = !rConfigured(p);
}
function renderRegionTpl() {
  const f = ($("rTplFilter").value || "").trim().toLowerCase(), s = $("rTpl"), keep = s.value;
  s.replaceChildren();
  for (const k of [3, 2, 1, 0]) {
    const opts = (S.regionCatalog || []).filter((c) => c.regionSize === k).map((c) => [c, tplLabel(c)])
      .filter(([c, label]) => !f || [label, c.name, c.planetEn, c.planetZh,
        ...Object.values(c.names || {}), ...Object.values(c.planetNames || {})].join(" ").toLowerCase().includes(f));
    if (opts.length) s.append(el("optgroup", { label: `${regionSizeName(k, SIZE_ZH[k])}（${opts.length}）` }, ...opts.map(([c, l]) => el("option", { value: c.planetIndex + ":" + c.regionIndex }, l))));
  }
  if ([...s.options].some((o) => o.value === keep)) s.value = keep;
}
function pickedTpl() { const [pi, ri] = ($("rTpl").value || ":").split(":").map(Number); return (S.regionCatalog || []).find((c) => c.planetIndex === pi && c.regionIndex === ri); }
function regionPlanet() { return sel === null ? null : planet(sel); }
$("rTplFilter").addEventListener("input", renderRegionTpl);
$("btnRegAdd").addEventListener("click", () => { const c = pickedTpl(), p = regionPlanet(); if (!c || !p) return; rDraft.push({ settingsHash: c.settingsHash, regionSize: c.regionSize, maxHealth: c.maxHealth, flags: c.flags, damageMultiplier: c.damageMultiplier }); renderRegionEditor(p); });
$("btnRegCopy").addEventListener("click", () => { const i = Number($("rCopy").value), p = regionPlanet(); if (!p) return;
  for (const c of (S.regionCatalog || []).filter((x) => x.planetIndex === i).sort((a, b) => a.regionIndex - b.regionIndex)) rDraft.push({ settingsHash: c.settingsHash, regionSize: c.regionSize, maxHealth: c.maxHealth, flags: c.flags, damageMultiplier: c.damageMultiplier });
  renderRegionEditor(p); });
$("btnRegAddHash").addEventListener("click", () => { const p = regionPlanet(), h = Number($("rHash").value.trim()); if (!p || !Number.isInteger(h) || h <= 0) { toast(uiText("settingsHash 要是正整数"), true); return; }
  const k = Number($("rSize").value); rDraft.push({ settingsHash: h, regionSize: k, maxHealth: SIZE_HP[k] }); renderRegionEditor(p); });
$("btnRegUndo").addEventListener("click", () => { const p = regionPlanet(); if (p) { rDraft = null; renderRegionEditor(p); } });
async function saveRegions(regions) {
  const p = regionPlanet(); if (!p) return;
  try {
    const r = await api("POST", "/planet-regions", { index: p.index, regions });
    rDraft = null;
    toast(regions === null ? uiText`已恢复 #${p.index} 的底图分区，sequence ${r.sequence}` : uiText`已保存 #${p.index} 的 ${regions.length} 个分区，sequence ${r.sequence}。游戏内效果未经实测。`);
    await load(true);
  } catch (err) { if (err.message !== "401") toast(uiText("保存分区失败：") + localizedServerMessage(err.message), true); }
}
$("btnRegSave").addEventListener("click", () => saveRegions(rDraft));
$("btnRegReset").addEventListener("click", () => { if (confirm(uiText("删掉这颗星的分区设置，恢复底图分区？"))) saveRegions(null); });

// ---------- searchable dropdowns: every <select> opens a type-to-filter list ----------
// The native <select> stays the source of truth (options are still built by the code above); this only
// replaces its popup. Picking sets select.value and fires "change" like a native pick.
const combo = (() => {
  // No result cap: every matching option is rendered (the longest list, terrains, is ~440 rows).
  let box = null, input = null, listEl = null, cur = null, items = [], rows = [], hi = -1;
  function build() {
    box = el("div", { class: "combo hidden", role: "dialog" });
    input = el("input", { type: "search", class: "combo-q", placeholder: uiText("输入筛选：名称 / ID / hash…"), autocomplete: "off", spellcheck: "false" });
    listEl = el("div", { class: "combo-list", role: "listbox" });
    box.append(input, listEl);
    document.body.append(box);
    input.addEventListener("input", render);
    input.addEventListener("keydown", onKey);
    listEl.addEventListener("mousedown", (e) => e.preventDefault());
    document.addEventListener("mousedown", (e) => { if (cur && !box.contains(e.target) && e.target !== cur) close(); }, true);
    addEventListener("resize", () => cur && place());
    document.addEventListener("scroll", (e) => { if (cur && !box.contains(e.target)) place(); }, true);
  }
  function optionsOf(sel) {
    const out = [];
    for (const node of sel.children) {
      if (node.tagName === "OPTGROUP") for (const o of node.children) out.push({ o, g: node.label });
      else if (node.tagName === "OPTION") out.push({ o: node, g: "" });
    }
    return out;
  }
  function render() {
    const terms = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const all = optionsOf(cur);
    const hit = all.filter(({ o, g }) => { const s = (o.textContent + " " + o.value + " " + g).toLowerCase(); return terms.every((t) => s.includes(t)); });
    items = hit;
    rows = [];
    hi = -1;
    const frag = document.createDocumentFragment();
    let lastG = null;
    items.forEach((it, i) => {
      if (it.g !== lastG) { lastG = it.g; if (it.g) frag.append(el("div", { class: "combo-g" }, it.g)); }
      const row = el("div", { class: "combo-o" + (it.o.selected ? " cur" : "") + (it.o.disabled ? " dis" : ""), role: "option", "data-i": i,
        onclick: () => pick(i), onmousemove: () => { if (hi !== i) setHi(i); } }, it.o.textContent || uiText("（空）"));
      rows.push(row);
      frag.append(row);
    });
    if (!items.length) frag.append(el("div", { class: "combo-none" }, uiText("没有匹配的选项")));
    listEl.replaceChildren(frag);
    const s = items.findIndex((it) => it.o.selected);
    setHi(terms.length ? items.findIndex((it) => !it.o.disabled) : (s >= 0 ? s : 0), true);
  }
  function setHi(i, scroll) {
    if (rows[hi]) rows[hi].classList.remove("hi");
    hi = i;
    const r = rows[i];
    if (r) { r.classList.add("hi"); if (scroll) r.scrollIntoView({ block: "nearest" }); }
  }
  function move(d) {
    if (!items.length) return;
    let i = hi;
    for (let n = 0; n < items.length; n++) { i = (i + d + items.length) % items.length; if (!items[i].o.disabled) break; }
    setHi(i, true);
  }
  function pick(i) {
    const it = items[i]; if (!it || it.o.disabled) return;
    const sel = cur; close();
    if (sel.value !== it.o.value || sel.selectedIndex !== it.o.index) {
      sel.selectedIndex = it.o.index;
      sel.dispatchEvent(new Event("input", { bubbles: true }));
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
    sel.focus();
  }
  function onKey(e) {
    if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
    else if (e.key === "PageDown") { e.preventDefault(); move(10); }
    else if (e.key === "PageUp") { e.preventDefault(); move(-10); }
    else if (e.key === "Enter") { e.preventDefault(); pick(hi); }
    else if (e.key === "Escape") { e.preventDefault(); const s = cur; close(); s && s.focus(); }
    else if (e.key === "Tab") { close(); }
  }
  function place() {
    const r = cur.getBoundingClientRect();
    const w = Math.min(Math.max(r.width, 320), innerWidth - 16);
    const below = innerHeight - r.bottom - 8, above = r.top - 8;
    const up = below < 260 && above > below;
    const h = Math.max(160, Math.min(420, up ? above : below));
    box.style.width = w + "px";
    box.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
    box.style.maxHeight = h + "px";
    if (up) { box.style.top = ""; box.style.bottom = (innerHeight - r.top + 2) + "px"; }
    else { box.style.bottom = ""; box.style.top = (r.bottom + 2) + "px"; }
  }
  function open(sel, seed) {
    if (!box) build();
    if (sel.disabled || sel.multiple) return;
    cur = sel; sel.setAttribute("aria-expanded", "true");
    input.value = seed || "";
    box.classList.remove("hidden"); place(); render();
    input.focus();
  }
  function close() { if (!cur) return; cur.setAttribute("aria-expanded", "false"); cur = null; box.classList.add("hidden"); }
  // Selects inside a modal <dialog> are left to the native dropdown: the
  // custom popup lives in the document and is painted below the dialog's
  // top layer, so it would open invisible behind the dialog.
  document.addEventListener("mousedown", (e) => {
    const s = e.target.closest && e.target.closest("select");
    if (!s || e.button !== 0 || s.disabled || s.multiple || s.closest("dialog")) return;
    e.preventDefault();
    if (cur === s) close(); else open(s);
  });
  document.addEventListener("keydown", (e) => {
    const s = e.target;
    if (!(s instanceof HTMLSelectElement) || s.disabled || s.multiple || cur === s || e.ctrlKey || e.metaKey || s.closest("dialog")) return;
    if (e.key === "Enter" || e.key === " " || e.key === "F4" || (e.altKey && e.key === "ArrowDown")) { e.preventDefault(); open(s); }
    else if (e.key.length === 1 && !e.altKey) { e.preventDefault(); open(s, e.key); }
  });
  return { open, close, isOpen: () => !!cur };
})();

applyInterfaceLanguage();
if (token()) load().then(() => { $("login").classList.add("hidden"); $("app").classList.remove("hidden"); }).catch(() => {});
