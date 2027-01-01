/* ⚠ 修改前必读：项目根目录 AGENTS.md（三条铁律）。
   神兽闪光 → 停止后不再按键；开关打开时程序直接退出（不重启）。
   任何自动恢复/重试/重启逻辑都不得覆盖引擎里 _safety_stop / _boss_shiny_hit 的决定。*/
/* 极巨大冒险自动化 - 前端 */
const $ = (s) => document.querySelector(s);
const BOOT_AT = Date.now();
const BOOT_MS = 5000;
const booting = () => Date.now() - BOOT_AT < BOOT_MS;
const $$ = (s) => Array.from(document.querySelectorAll(s));

const S = {
  page: "home",
  state: null,
  profiles: [],
  species: [],
  currentId: localStorage.getItem("gd_active") || "",
  editingId: localStorage.getItem("gd_active") || "",
  current: null,
  dirty: false,
  logs: [],
  logInfo: null,
  lastLogId: 0,
  feedIds: new Set(),
  observing: false,
  obsData: null,
  drawer: "",
  rect: null,            // 识别页框选（1920×1080 坐标）
  singleStep: localStorage.getItem("gd_step") === "1",
  settingsLoaded: false,
  autoTimer: 0,
  bannerKey: "",
  bannerClosedKey: "",
  statusManualOpen: false,
  hostModeFeedback: "",   // 切换后的“已切换至…”反馈，直到下一次切换
  hostModeSaving: null,   // 开房方式保存 Promise，避免 fillSettings 读到旧值
  hostModeVersion: 0,     // 用户在读取设置期间又切了方式时，保留用户刚选的模式
  hostAuth: { state: "", message: "" },  // 局域网权限：checking / ok / error
  lanAuthBusy: false,
  lanAuthChecked: false,  // 本次页面生命周期已经做过一次只读预检
  lanDiag: null,          // 用户点「检查连接」后的只读诊断结果
  lanDiagBusy: false,
  debugLanStarting: false,
  debugLanCancelling: false,
  debugLanLocalRunning: false,
  debugLanStartAt: 0,
  spriteVersion: 0,
  spriteStyle: "official",
  errorNoticeKey: "",
  floatMode: false,
  floatExpanded: false,
  floatPinned: true,
  floatDragging: false,
  floatAlert: false,
  floatCache: null,
  _floatQueue: null,
  _floatShowTimer: 0,
  _floatHideTimer: 0,
  _floatPressTimer: 0,
  _floatPressPointer: null,
  _floatPressX: 0,
  _floatPressY: 0,
  _floatDragPointer: null,
  _floatDragDirty: false,
  _floatFlowShown: "",
};

const MOVE_LABEL = ["第 1 招", "第 2 招", "第 3 招", "第 4 招"];
const RIGHT_LABEL = ["第 1 条", "第 2 条", "第 3 条"];
const BALL_OPTS = Array.from({ length: 9 }, (_, i) => [String(i), String(i)]);
const STAGE_NAME = ["阶段1", "阶段2", "阶段3"];
const batchLine = (n) => `${RIGHT_LABEL[n.route - 1]} · 第 ${n.move} 招 · ${n.capture === "ball" ? (n.swap_after ? "抓·带走" : "抓·不带走") : "不抓"}`;

/* ---------------- 基础 ---------------- */
const TEST_FAKE_APIS = new Set([
  "capture_start", "capture_stop", "capture_restart", "capture_probe",
  "pad_service_start", "pad_service_stop", "pad_connect", "pad_disconnect",
  "pad_restart_bluetooth", "pad_press", "pad_tap", "pad_flash", "board_soft_reset", "board_flash",
  "host_start", "host_stop", "host_restart", "engine_start", "engine_stop",
  "debug_recover", "debug_lan_start", "debug_lan_cancel",
  "observe", "lan_firewall_ensure", "lan_firewall_probe",
  "lan_diagnostics",
]);

/* 界面缩放：只影响显示，不影响任何刷闪逻辑 */
const UI_ZOOM = { auto: 0, compact: .9, normal: 1, comfortable: 1.06, large: 1.12, xlarge: 1.2 };
function applyUiScale(value) {
  const v = Object.prototype.hasOwnProperty.call(UI_ZOOM, value) ? value : "auto";
  let zoom = UI_ZOOM[v];
  if (v === "auto") zoom = window.innerWidth < 1100 ? .94 : 1;
  document.documentElement.style.setProperty("--ui-zoom", String(zoom));
  document.documentElement.dataset.uiscale = v;
  try { localStorage.setItem("gd_ui_scale", v); } catch (e) {}
  const sel = document.getElementById("selUiScale");
  if (sel) sel.value = v;
}
try { applyUiScale(localStorage.getItem("gd_ui_scale") || "auto"); } catch (e) {}
window.addEventListener("resize", () => {
  try { if ((localStorage.getItem("gd_ui_scale") || "auto") === "auto") applyUiScale("auto"); } catch (e) {}
});

async function api(name, body, timeoutMs) {
  if (S.mockHardware) {
    if (name === "preview") return { jpeg: null, signal: false, capture: {}, test_mode: true };
    if (TEST_FAKE_APIS.has(name)) {
      toast("测试模式：已模拟「" + name + "」，没有连接真实硬件");
      if (name === "observe") return { ok: true, page: "测试模式", label: "测试模式（无硬件）", why: "按钮有反应，但不连接采集卡/手柄/开房板", next: "仅用于看 UI" };
      return { ok: true, test_mode: true, note: "测试模式模拟" };
    }
  }
  // 加超时：某个请求卡住（后端某一刻阻塞）时，轮询链不能跟着一起死。
  const ctl = new AbortController();
  const ms = Number(timeoutMs) > 0 ? Number(timeoutMs) : 15000;
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; ctl.abort(); }, ms);
  try {
    const res = await fetch(`/api/${name}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body === undefined ? [] : body),
      signal: ctl.signal,
    });
    const data = await res.json().catch(() => ({ ok: false, error: "返回不是 JSON" }));
    if (!data.ok) throw new Error(data.error || "请求失败");
    return data.result;
  } catch (err) {
    if (timedOut) throw new Error(`请求超时（${Math.round(ms / 1000)} 秒），请检查网络后重试`);
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

let toastTimer = 0;
function toast(msg, bad) {
  const el = $("#toast");
  el.textContent = String(msg || "");
  el.classList.toggle("bad", !!bad);
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), bad ? 3600 : 2200);
}

async function apiOk(name, body) {
  const r = await api(name, body);
  if (r && typeof r === "object" && r.ok === false) {
    throw new Error(r.error || r.message || "操作失败");
  }
  return r;
}

function askConfirm(title, text, okText = "确定", cancelText = "取消") {
  return new Promise((resolve) => {
    const box = document.getElementById("confirmModal");
    if (!box) { resolve(window.confirm(text)); return; }
    const t = document.getElementById("confirmTitle");
    const p = document.getElementById("confirmText");
    const ok = document.getElementById("confirmOk");
    const cancel = document.getElementById("confirmCancel");
    if (t) t.textContent = title;
    if (p) p.textContent = text;
    if (ok) ok.textContent = okText;
    if (cancel) cancel.textContent = cancelText;
    box.hidden = false;
    requestAnimationFrame(() => box.classList.add("show"));
    const done = (val) => {
      box.classList.remove("show");
      setTimeout(() => { box.hidden = true; }, 120);
      ok && ok.removeEventListener("click", yes);
      cancel && cancel.removeEventListener("click", no);
      box.removeEventListener("click", outside);
      document.removeEventListener("keydown", key);
      resolve(val);
    };
    const yes = () => done(true);
    const no = () => done(false);
    const outside = (ev) => { if (ev.target === box) done(false); };
    const key = (ev) => { if (ev.key === "Escape") done(false); };
    ok && ok.addEventListener("click", yes);
    cancel && cancel.addEventListener("click", no);
    box.addEventListener("click", outside);
    document.addEventListener("keydown", key);
    setTimeout(() => cancel && cancel.focus(), 30);
  });
}

function askText(title, text, value = "", okText = "确定", cancelText = "取消") {
  return new Promise((resolve) => {
    const box = document.getElementById("promptModal");
    if (!box) { resolve(null); return; }
    const t = document.getElementById("promptTitle");
    const p = document.getElementById("promptText");
    const input = document.getElementById("promptInput");
    const ok = document.getElementById("promptOk");
    const cancel = document.getElementById("promptCancel");
    if (t) t.textContent = title;
    if (p) p.textContent = text || "";
    if (input) input.value = value || "";
    if (ok) ok.textContent = okText;
    if (cancel) cancel.textContent = cancelText;
    box.hidden = false;
    requestAnimationFrame(() => box.classList.add("show"));
    const done = (val) => {
      box.classList.remove("show");
      setTimeout(() => { box.hidden = true; }, 120);
      ok && ok.removeEventListener("click", yes);
      cancel && cancel.removeEventListener("click", no);
      box.removeEventListener("click", outside);
      input && input.removeEventListener("keydown", key);
      resolve(val);
    };
    const yes = () => done(input ? input.value : "");
    const no = () => done(null);
    const outside = (ev) => { if (ev.target === box) done(null); };
    const key = (ev) => {
      if (ev.key === "Escape") { ev.preventDefault(); done(null); }
      else if (ev.key === "Enter") { ev.preventDefault(); done(input ? input.value : ""); }
    };
    ok && ok.addEventListener("click", yes);
    cancel && cancel.addEventListener("click", no);
    box.addEventListener("click", outside);
    input && input.addEventListener("keydown", key);
    setTimeout(() => { if (input) { input.focus(); input.select(); } }, 30);
  });
}

/* 按钮“处理中”状态：禁用 + 文案 + 结束后恢复，避免点了没反应 */
async function actBtn(sel, busyText, fn) {
  const el = typeof sel === "string" ? $(sel) : sel;
  if (!el) return fn();
  if (el.dataset.busy === "1") return;
  const old = el.textContent;
  el.dataset.busy = "1";
  el.disabled = true;
  el.classList.add("busy");
  if (busyText) el.textContent = busyText;
  try {
    return await fn();
  } finally {
    delete el.dataset.busy;
    el.classList.remove("busy");
    if (busyText) el.textContent = old;
    const e = (S.state && S.state.engine) || {};
    if (el.id === "btnPrimary" || el.id === "btnSecondary") el.disabled = false;
  }
}

function padConnected() {
  const pad = (S.state && S.state.pad) || {};
  return !!pad.connected;
}

/* 所有虚拟按键都走这里：没连先提示，发失败也提示 */
async function padTap(key, quiet) {
  if (!padConnected()) {
    toast("手柄没连接：去「设置 → 手柄服务」启动，并确认板子通电", true);
    return false;
  }
  try {
    await apiOk("pad_tap", [key, 90]);
    if (!quiet) toast("已按 " + key);
    return true;
  } catch (e) {
    toast("按键没发出去：" + e.message, true);
    return false;
  }
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function fmtDur(sec) {
  const t = Math.max(0, Math.round(Number(sec) || 0));
  const p = (n) => String(n).padStart(2, "0");
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const s = t % 60;
  // 满 1 小时就以小时为最大单位：1:05:32
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}

function fmtStorage(n) {
  const v = Math.max(0, Number(n) || 0);
  if (v >= 1073741824) return (v / 1073741824).toFixed(2) + " GB";
  if (v >= 1048576) return (v / 1048576).toFixed(1) + " MB";
  if (v >= 1024) return Math.round(v / 1024) + " KB";
  return Math.round(v) + " B";
}

/* 名字 → 固定色相：40 多只神兽不用图片也能一眼区分 */
function hueOf(name) {
  let h = 7;
  for (const ch of String(name || "")) h = (h * 31 + ch.codePointAt(0)) % 360;
  return h;
}
function paintHue(el, name) {
  if (el) el.style.setProperty("--h", hueOf(name));
}

/* 深浅色：默认深色，选择存本地 */
function applyTheme(t) {
  document.documentElement.dataset.theme = t === "light" ? "light" : "dark";
  try { localStorage.setItem("gd_theme", document.documentElement.dataset.theme); } catch (e) { /* 隐私模式 */ }
}
$("#btnTheme").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
});

/* 引擎状态 → 五个阶段里第几个（0..4），空串表示不在这条线上 */
function stepIndex(state) {
  const s = String(state || "");
  // 先认「阶段N」：选路/战斗/捕获/结算都可能发生在同一阶段，不能一律算最终段。
  const m = s.match(/阶段\s*([123])/) || s.match(/第\s*([123])\s*批/);
  if (m) return Number(m[1]);
  if (/最终段|最终战|BOSS|神兽|结算|收尾|闪光/.test(s)) return 4;
  if (/第\s*3|第3/.test(s)) return 3;
  if (/第\s*2|第2/.test(s)) return 2;
  if (/第\s*1|第1|租借|等队友|选路|进洞|洞口|开房|匹配/.test(s)) return 1;
  return -1;
}

const STEP_BOUNDS = [7.2, 29.4, 52.9, 70.7, 100];
const STEP_SECONDS = [47, 145, 153, 116, 191];

const PHASES = ["洞口准备", "匹配中", "选租借", "分岔选路", "事件", "战斗中", "处理宝可梦", "结算", "收尾"];

/* 按“阶段块”点亮：当前=黑底，走过=绿 */
/* 5 段整体进度：0 前置准备 1 阶段1 2 阶段2 3 阶段3 4 最终段 */
function renderSteps(root, step) {
  if (!root) return;
  const now = Number(step);
  root.querySelectorAll("i").forEach((el) => {
    const i = Number(el.dataset.step);
    el.className = (now < 0 || !isFinite(now)) ? "" : (i < now ? "done" : (i === now ? "now" : ""));
  });
}

function renderPhases(root, phase) {
  if (!root) return;
  const now = PHASES.indexOf(String(phase || ""));
  root.querySelectorAll("i").forEach((el) => {
    const key = el.dataset.phase || el.textContent.trim();
    const i = PHASES.indexOf(key);
    el.className = now < 0 ? "" : (i < now ? "done" : (i === now ? "now" : ""));
  });
}

function activeProfile() {
  return S.profiles.find((p) => p.id === S.currentId) || null;
}

/* 抽屉里正在编辑哪一套。和 currentId 分开：
   点卡片只是"打开配置"，不该顺手把上阵的宝可梦换掉。 */
function editingProfile() {
  return S.profiles.find((p) => p.id === (S.editingId || S.currentId)) || null;
}

/* 运行中的显示身份必须来自后端实际启动的快照；本地 currentId 只是“下次开始”的选择。
   两者分离后，编辑/保存/粘贴另一只宝可梦的配置绝不会把运行页显示成错误对象。 */
function shownProfile(s) {
  const state = s || S.state || {};
  const rp = state.run_profile;
  if ((state.engine || {}).running && rp && rp.id) return rp;
  return activeProfile();
}


/* ---------------- 属性 / 精灵（与 UI 试作三 对齐） ---------------- */
const TYPES = {
  144:["ice","flying"],145:["electric","flying"],146:["fire","flying"],150:["psychic"],
  243:["electric"],244:["fire"],245:["water"],249:["psychic","flying"],250:["fire","flying"],
  380:["dragon","psychic"],381:["dragon","psychic"],382:["water"],383:["ground"],384:["dragon","flying"],
  480:["psychic"],481:["psychic"],482:["psychic"],483:["steel","dragon"],484:["water","dragon"],
  485:["fire","steel"],487:["ghost","dragon"],488:["psychic"],641:["flying"],642:["electric","flying"],
  643:["dragon","fire"],644:["dragon","electric"],645:["ground","flying"],646:["dragon","ice"],
  716:["fairy"],717:["dark","flying"],718:["dragon","ground"],785:["electric","fairy"],
  786:["psychic","fairy"],787:["grass","fairy"],788:["water","fairy"],791:["psychic","steel"],
  792:["psychic","ghost"],793:["rock","poison"],794:["bug","fighting"],795:["bug","fighting"],
  796:["electric"],797:["steel","flying"],798:["grass","steel"],799:["dark","dragon"],
  800:["psychic"],805:["rock","steel"],806:["fire","ghost"]
};
const TYPECOLOR = {normal:"#9A9A6E",fire:"#E0603C",water:"#3F8AD0",grass:"#4FA35B",electric:"#D9A81E",
  ice:"#4FA3B0",fighting:"#C24C4C",poison:"#9B5AA0",ground:"#C08A3E",flying:"#8C9BD6",psychic:"#DE6C8E",
  bug:"#8C9636",rock:"#9C8A48",ghost:"#6E62A0",dragon:"#5A6BD0",dark:"#6B5A4C",steel:"#7E8A98",fairy:"#D0729C"};
const TNAME = {normal:"一般",fighting:"格斗",psychic:"超能力",flying:"飞行",poison:"毒",ground:"地面",
  rock:"岩石",bug:"虫",ghost:"幽灵",steel:"钢",fire:"火",water:"水",grass:"草",electric:"电",ice:"冰",
  dragon:"龙",dark:"恶",fairy:"妖精"};
function tileStyle(types) {
  const t = types || [];
  const a = TYPECOLOR[t[0]] || "#8B929B", b = TYPECOLOR[t[1]] || a;
  return `background:linear-gradient(140deg,${a},${b});box-shadow:inset 0 0 0 1px rgba(255,255,255,.25),0 4px 10px rgba(20,23,28,.18)`;
}
function chips(types) {
  return (types || []).map((t) => `<span class="type t-${t}" style="background:${TYPECOLOR[t] || "#8B929B"}">${TNAME[t] || t}</span>`).join("");
}

/* seg 分段控件的滑动块（与顶部 dock 同一套动效） */
function syncSegs() {
  document.documentElement.classList.add("segs");
  document.querySelectorAll(".seg").forEach((seg) => {
    let g = seg.querySelector(":scope > i.sglow");
    if (!g) { g = document.createElement("i"); g.className = "sglow"; seg.insertBefore(g, seg.firstChild); }
    const on = seg.querySelector("b.on");
    if (!on) { g.style.opacity = "0"; return; }
    const sr = seg.getBoundingClientRect(), r = on.getBoundingClientRect();
    if (!r.width) return;
    g.style.opacity = "1";
    g.style.left = (r.left - sr.left) + "px";
    g.style.top = (r.top - sr.top) + "px";
    g.style.width = r.width + "px";
    g.style.height = r.height + "px";
  });
}
document.addEventListener("click", (ev) => {
  if (ev.target.closest(".seg b")) setTimeout(syncSegs, 30);
});
window.addEventListener("resize", () => { try { syncSegs(); moveDockGlow(); } catch (e) {} });

function spriteImg(id, label, cls = "px") {
  const v = S.spriteVersion ? `?v=${S.spriteVersion}` : "";
  const klass = cls === "px" && S.spriteStyle !== "pixel" ? "" : cls;
  return `<img class="${klass}" src="/api/sprite/${id}.png${v}" alt="" loading="lazy"`
    + ` onerror="this.style.display='none';var f=this.nextElementSibling;if(f)f.style.display='grid'">`
    + `<i class="fallback" style="display:none">${esc(String(label || id))}</i>`;
}
/* ---------------- 页面切换 ---------------- */
function go(page) {
  if (page === "mons") page = "plan";
  if (page === "settings") { openSettings(); return; }
  if (!["home", "run", "plan"].includes(page)) page = "run";
  S.page = page;
  $$(".page").forEach((p) => p.classList.toggle("on", p.id === "page-" + page));
  $$("#nav button").forEach((b) => b.classList.toggle("on", b.dataset.page === page));
  const hash = page === "plan" ? "mons" : page;
  if (location.hash !== "#" + hash) history.replaceState(null, "", "#" + hash);
  moveDockGlow();
  renderRunBubble(S.state || {});
  syncRunActionsDock();
  if (page === "plan") {
    // 宝可梦页：先刷新图鉴墙；配置抽屉只在用户点卡片时打开
    renderMons();
    renderPresets();
  } else if (page === "home") {
    renderHome();
    // 主页的“最近闪光”只在这里拉一次，不额外加高频轮询
    refreshShots(true).catch(() => {});
  }
}

$("#nav").addEventListener("click", (ev) => {
  const b = ev.target.closest("button[data-page]");
  if (b) go(b.dataset.page);
});
$("#brand").addEventListener("click", () => go("home"));
if ($("#mon")) $("#mon").addEventListener("click", () => go("plan"));

/* dock 选中块跟着当前 tab 滑动 */
function moveDockGlow() {
  const dock = $("#nav"), glow = $("#dglow");
  if (!dock || !glow) return;
  const on = dock.querySelector(".dtab.on");
  if (!on) return;
  const d = dock.getBoundingClientRect(), r = on.getBoundingClientRect();
  glow.style.width = r.width + "px";
  glow.style.left = (r.left - d.left) + "px";
  glow.style.transform = "none";
  document.documentElement.classList.remove("no-glow");
}
window.addEventListener("resize", () => { try { moveDockGlow(); } catch (e) {} });

/* ---------------- 轮询 ---------------- */
async function refreshState() {
  try {
    const s = await api("state");
    S.state = s;
    showRunErrorNotice(s.engine || {});
    if (s.just_updated && s.just_updated.version && !S._justUpdatedShown) {
      S._justUpdatedShown = true;
      toast(`已更新到 v${s.just_updated.version}（${s.just_updated.mode === "incremental" ? "增量" : "完整"}更新）`);
    }
    S.testMode = !!s.test_mode;
    S.mockHardware = !!s.mock_hardware;
    const testBadge = document.getElementById("testBadge");
    if (testBadge) {
      testBadge.hidden = !S.testMode;
      testBadge.textContent = S.mockHardware ? "测试模式 · 无硬件" : "源码模式";
    }
    renderChrome(s);
    renderRun(s);
    renderHome();
    renderSettingsStatus(s);
    applyRunLock(s);
    renderRunBubble(s);
    loadProfilesIfNeeded(s);
    if (!S._profilesPollAt || Date.now() - S._profilesPollAt > 4000) {
      S._profilesPollAt = Date.now();
      loadProfiles(false);
    }
  } catch (err) {
    /* 后端没起来时别刷屏 */
  }
}

let _pollStarted = false;
async function pollState() {
  try { await refreshState(); } catch (e) { /* 轮询链不能断 */ }
  setTimeout(pollState, 1000);
}
function startPolling() {
  if (_pollStarted) return;      // 只允许一条轮询链
  _pollStarted = true;
  pollState();                   // 注意：这里必须进循环，不能只刷一次
}

/* 界面预览开关（存 localStorage）：关掉后不再请求 /api/preview，省 JPEG 编码与解码 */
S.previewOn = localStorage.getItem("dsh.preview") === "1";   // 默认不拉预览

function applyPreviewOff() {
  const off = !S.previewOn;
  const fg = document.getElementById("preview");
  const bg = document.getElementById("previewBg");
  const ns = document.getElementById("stageNoSignal");
  const stage = document.getElementById("stageBox");
  // 关掉预览就**整块收起**：不再显示"预览已关闭"的占位块，也不留空白。
  // 同时写内联 display，防止别处的 display 规则把 [hidden] 顶掉。
  if (stage) {
    stage.hidden = off;
    stage.style.display = off ? "none" : "";
  }
  if (fg) fg.style.display = off ? "none" : "";
  if (bg) bg.style.display = off ? "none" : "";
  if (ns && off) ns.hidden = true;
  const sw = document.getElementById("swPreview");
  if (sw) sw.checked = !off;
}

let _pvStarted = false;
function startPreview() {
  if (_pvStarted) return;      // 只允许一条预览链（每次切开关都会调一次，别重复起）
  _pvStarted = true;
  pollPreview();               // 原来这里误写成递归，导致预览链从没真正启动
}

if ($("#btnStageClose")) {
  $("#btnStageClose").addEventListener("click", () => {
    S.previewOn = false;
    try { localStorage.setItem("dsh.preview", "0"); } catch (e) { /* 忽略 */ }
    applyPreviewOff();
    const sw = document.getElementById("swPreview");
    if (sw) sw.checked = false;
    toast("已关闭画面预览");
  });
}

async function pollPreview() {
  // 小窗没开画面、大窗预览也关着时，直接跳过（不请求 /api/preview）
  if (!S.previewOn && !(S.mini && S.mv !== false && !document.hidden)) {
    setTimeout(pollPreview, 1200);
    return;
  }
  if (!S.previewOn) {
    setTimeout(pollPreview, 1200);
    return;
  }
  // 窗口被最小化/切走时不拉预览，省掉 JPEG 编码和 WebView2 解码（玩游戏时很关键）
  if (document.hidden) {
    setTimeout(pollPreview, 1500);
    return;
  }
  if (S.page === "run" || S.drawer === "vision") {
    try {
      const r = await api("preview", [900]);
      if (r.jpeg) {
        const bg = $("#previewBg"), fg = $("#preview");
        if (bg) bg.src = r.jpeg;
        const mf = document.getElementById("mpFrame");
        const vn = document.getElementById("mpVnone");
        if (mf && S.mv !== false) {
          mf.src = r.jpeg; mf.hidden = false;
          if (vn) vn.hidden = true;
        } else if (vn) {
          vn.hidden = false;
          if (mf) mf.hidden = true;      // 没有新帧时不要留旧画面，只显示「无画面」
        }
        if (fg) {
          fg.src = r.jpeg;
          // 无信号时由 .stage.nosig 统一盖掉，这里别写死透明度，否则恢复信号后要等下一次才回来
          if (r.signal) fg.style.removeProperty("opacity");
        }

      }
    } catch (err) { /* ignore */ }
  }
  setTimeout(pollPreview, 300);
}

async function pollLogs() {
  try {
    const rows = await api("get_logs", [200]);
    S.logs = rows;
    renderFeed();
    if (S.drawer === "logs") renderLogDrawer();
  } catch (err) { /* ignore */ }
  setTimeout(pollLogs, 1500);
}

async function pollObserve() {
  if (!S.observing) return;
  try {
    const r = await api("observe", [S.currentId]);
    S.obsData = r;
    renderObserve(r);
  } catch (err) {
    S.obsData = { label: "观察失败", why: String(err.message || ""), next: "检查后端是否在运行" };
    renderObserve(S.obsData);
  }
  setTimeout(pollObserve, 900);
}

async function pollProbe() {
  if (S.drawer === "vision") {
    try {
      const r = await api("probe", [""]);
      renderScores(r.scores || {});
      if (r.jpeg && $("#vPrev") && !S.rect) $("#vPrev").src = r.jpeg;
    } catch (err) { /* ignore */ }
  }
  setTimeout(pollProbe, 1200);
}

/* ---------------- 顶栏 / 状态框 ---------------- */
function chipEl(el, state, hint) {
  if (!el) return;
  el.classList.remove("ok", "on", "warn", "neutral", "bad", "info", "done");
  el.classList.add(state || "neutral");
  if (hint) el.title = hint;
}

function lanAuthLabel(state) {
  if (state === "ok") return "已放行";
  if (state === "checking") return "正在检查…";
  if (state === "need_admin") return "需要管理员授权";
  if (state === "error") return "检查失败";
  return "待检查";
}

function lanAuthTone(state) {
  if (state === "ok") return "ok";
  if (state === "checking") return "info";
  if (state === "need_admin" || state === "error") return "warn";
  return "muted";
}

/* 房间是按哪种方式真正启动的。设置可以先切，正在跑的旧方式房间必须明确提示，
   不能让界面把“已切换设置”误当成“当前房间已经切换”。 */
function hostModeMismatch(host) {
  if (!host || !host.running || typeof host.running_use_lan !== "boolean") return false;
  return !!host.running_use_lan !== currentHostLan();
}

function lanLinkInfo(host, lan = currentHostLan()) {
  if (!lan) return { text: "—", tone: "muted", note: "" };
  if (!host || !host.running) {
    if (host && host.lan_stage === "no_browse") {
      return { text: "上次没收到 Switch 广播", tone: "warn",
               note: "开房进程等不到 Switch 的局域网广播，已退出；请确认 Switch 已开启本地功能并进入极巨大冒险联机界面，电脑与 Switch 在同一局域网。" };
    }
    if (host && String(host.error || "").trim()) {
      return { text: "上次开房失败", tone: "warn", note: String(host.error) };
    }
    return { text: "未启动开房", tone: "muted",
             note: "开始刷或按当前方式开房后，这里会显示 Switch 是否已连上。" };
  }
  if (host.running_use_lan === false) {
    return { text: "旧房间是板子方式", tone: "warn",
             note: "当前房间不是用本地局域网方式启动的；关闭房间或开始新一趟后会自动按当前方式重开。" };
  }
  if (host.lan_connected) {
    return { text: "Switch 已接入", tone: "ok",
             note: "Switch 已连进房间；进入极巨大冒险后会自动继续。" };
  }
  if (host.lan_broadcast_seen) {
    return { text: "已收到 Switch 广播", tone: "info",
             note: "已收到 Switch 的局域网发现包，正在建立连接…" };
  }
  if (host.lan_stage === "left") {
    return { text: "Switch 已断开", tone: "warn",
             note: "Switch 已离开房间；请重新进入本地联机。" };
  }
  return { text: "等待 Switch 广播", tone: "warn",
           note: "还没收到 Switch 的局域网广播。请确认 Switch 已开启本地功能（游戏「设置」界面同时按 L + R + 按下左摇杆），并进入「极巨大冒险」联机界面开始搜索；电脑与 Switch 要在同一局域网。" };
}

/* 权限未确认时不能启动：进程能起来，但 Switch 广播很可能被防火墙挡住。
   已经看到 Switch 接入则说明链路真的通了，直接视为可用。 */
function lanAuthReady(s = S.state || {}) {
  if (!currentHostLan()) return true;
  const host = (s && s.host) || {};
  if (host.running && host.running_use_lan && host.lan_connected) return true;
  return !!(S.hostAuth && S.hostAuth.state === "ok");
}

function readiness(s) {
  const cap = s.capture || {}, pad = s.pad || {};
  return {
    cap: !!(cap.running && cap.signal),
    pad: !!pad.connected,
    plan: !!activeProfile(),
    lanAuth: lanAuthReady(s),
  };
}

/* 当前开房方式：设置页/右上角共用同一份状态；默认板子，不从启动流程申请任何管理员权限。 */
function currentHostLan() {
  if (S.settings && S.settings.host && typeof S.settings.host.use_lan === "boolean") {
    return !!S.settings.host.use_lan;
  }
  const st = S.state || {};
  if (st.host && typeof st.host.use_lan === "boolean") return !!st.host.use_lan;
  if (st.board && typeof st.board.use_lan === "boolean") return !!st.board.use_lan;
  return false;
}

function hostModeLabel(lan = currentHostLan()) {
  return lan ? "本地局域网开房" : "板子开房";
}

function paintHostMode() {
  const lan = currentHostLan();
  const value = lan ? "lan" : "radio";
  segValue($("#hostMode"), value);
  segValue($("#hostModeTop"), value);
  const feedback = String(S.hostModeFeedback || "");
  const auth = S.hostAuth || {};
  const authLabel = lan ? lanAuthLabel(auth.state || "") : "";
  const topNote = $("#topHostModeNote");
  if (topNote) {
    topNote.textContent = feedback
      ? [feedback, authLabel].filter(Boolean).join(" · ")
      : (lan ? "当前：本地局域网开房" + (authLabel ? " · " + authLabel : "") : "当前：板子开房");
  }
  const switchNote = $("#hostModeSwitch");
  if (switchNote) {
    switchNote.textContent = feedback || (lan ? "当前方式：本地局域网开房" : "当前方式：板子开房");
  }
  const tip = $("#hostModeTip");
  if (tip) {
    tip.textContent = lan
      ? "本地局域网开房：电脑与 Switch 连接同一局域网；Switch 需开启本地功能并进入联机界面。"
      : "板子开房：需要插好开房板，并放好 Switch 密钥（prod.keys / title.keys）。";
  }
  const hint = $("#hostLanHint");
  if (hint) hint.hidden = !lan;
  const panel = $("#lanStatusPanel");
  if (panel) panel.hidden = !lan;
  const perm = $("#lanPermText");
  if (perm) {
    perm.textContent = lan ? authLabel : "—";
    perm.className = "mh-value " + (lan ? lanAuthTone(auth.state || "") : "muted");
  }
  const permBtn = $("#btnLanPerm");
  if (permBtn) {
    permBtn.disabled = !!S.lanAuthBusy || !lan;
    permBtn.textContent = S.lanAuthBusy ? "检查中…" : (auth.state === "ok" ? "重新检查" : "申请授权");
  }
  const authEl = $("#hostModeAuth");
  if (authEl) {
    const authMsg = (lan && auth.message) ? String(auth.message) : "";
    authEl.hidden = !authMsg;
    authEl.textContent = authMsg;
    authEl.className = "modeauth " + String(auth.state || "");
  }
  const host = S.state && S.state.host ? S.state.host : {};
  const link = lanLinkInfo(host, lan);
  const linkEl = $("#lanLinkText");
  if (linkEl) {
    linkEl.textContent = lan ? link.text : "—";
    linkEl.className = "mh-value " + (lan ? link.tone : "muted");
  }
  const linkNote = $("#lanLinkNote");
  if (linkNote) linkNote.textContent = lan ? link.note : "—";
  const diagNote = $("#lanDiagNote");
  if (diagNote) {
    const diag = (lan && S.lanDiag) ? S.lanDiag : null;
    const warnings = (diag && Array.isArray(diag.warnings))
      ? diag.warnings.filter(Boolean) : [];
    const extras = [];
    if (diag && Array.isArray(diag.ips) && diag.ips.length) {
      extras.push("本机 IPv4：" + diag.ips.map((x) => x && x.address).filter(Boolean).join("、"));
    }
    if (diag && Array.isArray(diag.nintendo_peers) && diag.nintendo_peers.length) {
      extras.push("发现 Nintendo 设备：" + diag.nintendo_peers
        .map((x) => x && x.ip).filter(Boolean).join("、"));
    }
    if (diag && typeof diag.listening === "boolean") {
      extras.push(diag.listening ? "开房进程已监听 UDP 30000" : "开房进程未监听 UDP 30000");
    }
    if (diag && diag.firewall && diag.firewall.ready === true) extras.push("Windows 防火墙已放行");
    const pieces = [extras.join("；"), warnings.join("；")].filter(Boolean);
    diagNote.hidden = pieces.length === 0;
    diagNote.textContent = pieces.join("。");
  }
  const diagBtn = $("#btnLanDiag");
  if (diagBtn) {
    diagBtn.disabled = !!S.lanDiagBusy || !lan;
    diagBtn.textContent = S.lanDiagBusy ? "检查中…" : "检查连接";
  }
  const comboBtn = $("#btnLanCombo");
  if (comboBtn) {
    const st = S.state || {};
    const padOk = !!(st.pad && st.pad.connected);
    const busy = !!((st.engine || {}).running || S.observing);
    comboBtn.disabled = !lan || !padOk || busy;
    comboBtn.title = !padOk ? "手柄未连接"
      : (busy ? "请先停止任务/观察，再发送组合键" : "只能用于 Switch 游戏内「设置」界面");
  }
  const now = $("#hostModeNow");
  if (now) now.textContent = hostModeLabel(lan);
}

function refreshHostPanels() {
  // 权限/模式切换不能被某一个面板的渲染异常卡住；各面板独立刷新。
  try { paintHostMode(); } catch (e) { console.error("paintHostMode", e); }
  if (!S.state) return;
  try { renderChrome(S.state); } catch (e) { console.error("renderChrome", e); }
  try { renderRun(S.state); } catch (e) { console.error("renderRun", e); }
  try { renderHome(); } catch (e) { console.error("renderHome", e); }
  try { renderSettingsStatus(S.state); } catch (e) { console.error("renderSettingsStatus", e); }
}

/* 只读预检：启动时（局域网已选中）或用户点「重新检查」才会调用，不申请管理员权限。 */
async function probeLanAuthorization(force = false) {
  if (S.lanAuthBusy || !currentHostLan()) return;
  if (!force && S.hostAuth && S.hostAuth.state === "ok") return;
  S.lanAuthBusy = true;
  S.hostAuth = { state: "checking", message: "正在只读检查本地局域网开房权限（不会申请管理员权限）…" };
  refreshHostPanels();
  try {
    const r = await api("lan_firewall_probe", [], 30000);
    if (r && r.test_mode) {
      S.hostAuth = { state: "ok", message: "测试模式：不修改防火墙，也不会申请管理员权限。" };
    } else if (r && r.ok && r.ready) {
      S.hostAuth = {
        state: "ok",
        message: "Windows 防火墙已放行本地局域网开房；开房时不会再重复检查，也不会弹管理员授权。",
      };
    } else if (r && r.ok) {
      const n = Array.isArray(r.blocks) ? r.blocks.length : 0;
      S.hostAuth = {
        state: "need_admin",
        message: n
          ? `需要管理员授权：Windows 防火墙仍有 ${n} 条阻止规则。点右侧「申请授权」放行一次即可。`
          : "需要管理员授权：Windows 防火墙还没有放行本地局域网开房。点右侧「申请授权」放行一次即可。",
      };
    } else {
      S.hostAuth = {
        state: "error",
        message: "权限检查失败：" + ((r && r.error) || "未知原因") + "。请点右侧「申请授权」重试。",
      };
    }
  } catch (err) {
    S.hostAuth = {
      state: "error",
      message: "权限检查失败：" + err.message + "。请点右侧「申请授权」重试。",
    };
  } finally {
    S.lanAuthBusy = false;
    S.lanAuthChecked = true;
    refreshHostPanels();
  }
}

/* 用户明确点击局域网方式/「申请授权」时才调用：后端先只读探测，确实需要才弹一次 UAC。 */
async function ensureLanAuthorization(force = false) {
  if (S.lanAuthBusy || !currentHostLan()) return;
  if (!force && S.hostAuth && S.hostAuth.state === "ok") return;
  S.lanAuthBusy = true;
  S.lanAuthChecked = true;
  S.hostAuth = {
    state: "checking",
    message: "正在请求管理员授权：Windows 会弹出一次 UAC 确认，用来放行本地局域网开房；放行后不会再重复检查或弹窗。",
  };
  refreshHostPanels();
  try {
    // 只有管理员授权流程需要长时间等待：默认请求超时 15 秒会把 UAC 弹窗误判成超时。
    const r = await api("lan_firewall_ensure", [], 180000);
    if (r && r.test_mode) {
      S.hostAuth = { state: "ok", message: "测试模式：不修改防火墙，也不会申请管理员权限。" };
    } else if (r && r.ok) {
      S.hostAuth = {
        state: "ok",
        message: r.already
          ? "Windows 防火墙已放行本地局域网开房，无需管理员权限。"
          : "管理员授权完成：Windows 防火墙已放行本地局域网开房，之后不会再弹授权。",
      };
      if (!r.already && currentHostLan()) toast("管理员授权完成，本地局域网开房已放行");
    } else {
      const err = String((r && r.error) || "管理员授权未完成");
      S.hostAuth = {
        state: "need_admin",
        message: err.includes("重试") ? err : err + " 请点右侧「申请授权」重试。",
      };
      if (currentHostLan()) toast("本地局域网开房还需要管理员授权", true);
    }
  } catch (err) {
    S.hostAuth = {
      state: "error",
      message: "管理员授权失败：" + err.message + "。请点右侧「申请授权」重试。",
    };
    if (currentHostLan()) toast("本地局域网开房还需要管理员授权", true);
  } finally {
    S.lanAuthBusy = false;
    refreshHostPanels();
  }
}

async function lanPermAction() {
  if (!currentHostLan() || S.lanAuthBusy) return;
  const state = (S.hostAuth && S.hostAuth.state) || "";
  if (state === "ok") await probeLanAuthorization(true);
  else await ensureLanAuthorization(true);
}

/* 只应作用于 Switch 游戏内「设置」界面：一次性把 L、R、左摇杆按下同时发给手柄。
   不会自动导航菜单，也不会在任务运行中抢发按键。 */
async function lanComboAction() {
  if (!currentHostLan()) return;
  const st = S.state || {};
  const pad = st.pad || {};
  const e = st.engine || {};
  if (e.running || S.observing) {
    toast("请先停止任务/观察，再发送本地模式组合键", true);
    return;
  }
  if (!pad.connected) {
    toast("手柄没连接，无法发送本地模式组合键", true);
    return;
  }
  try {
    await apiOk("pad_tap", [["L", "R", "LSTICK"], 280]);
    toast("已发送 L + R + 按下左摇杆；请确认 Switch 停在游戏内「设置」界面，然后回到极巨大冒险联机界面");
  } catch (err) {
    toast("发送本地模式组合键失败：" + err.message, true);
  }
}

/* 用户点「检查连接」时的只读诊断，不申请权限、不启动/停止进程。 */
async function runLanDiagnostics() {
  if (S.lanDiagBusy || !currentHostLan()) return;
  S.lanDiagBusy = true;
  S.lanDiag = null;
  paintHostMode();
  try {
    const r = await api("lan_diagnostics", [], 45000);
    if (r && r.test_mode) {
      S.lanDiag = { warnings: ["测试模式：未连接真实硬件，不执行真实连接检查。"], switch_steps: [] };
      toast("测试模式：没有执行真实连接检查");
    } else {
      S.lanDiag = r || {};
      const ws = (r && r.warnings) || [];
      if (ws.length) toast(ws[0], true);
      else toast("本地局域网开房检查正常");
      const fw = r && r.firewall;
      if (fw && fw.ok === false) {
        S.hostAuth = {
          state: "error",
          message: "权限检查失败：" + (fw.error || "未知原因") + "。",
        };
      } else if (fw && fw.ready === false) {
        S.hostAuth = {
          state: "need_admin",
          message: "需要管理员授权：Windows 防火墙还没有放行本地局域网开房。点右侧「申请授权」放行一次即可。",
        };
      } else if (fw && fw.ready === true && (!S.hostAuth || S.hostAuth.state !== "ok")) {
        S.hostAuth = {
          state: "ok",
          message: "Windows 防火墙已放行本地局域网开房；开房时不会再重复检查。",
        };
      }
      S.lanAuthChecked = true;
    }
  } catch (err) {
    S.lanDiag = { warnings: ["连接检查失败：" + err.message], switch_steps: [] };
    toast("局域网连接检查失败：" + err.message, true);
  } finally {
    S.lanDiagBusy = false;
    refreshHostPanels();
  }
}

async function switchHostMode(useLan) {
  useLan = !!useLan;
  const wasLan = currentHostLan();
  const stateHost = (S.state && S.state.host) || {};
  const stateEngine = (S.state && S.state.engine) || {};

  // 已经是同一种方式：只给反馈。权限已放行时绝不重复探测，更不会重复弹 UAC。
  if (wasLan === useLan) {
    if (!useLan) {
      S.hostModeFeedback = "当前已是板子开房";
      paintHostMode();
      toast(S.hostModeFeedback);
      return;
    }
    S.hostModeFeedback = "当前已是本地局域网开房";
    paintHostMode();
    toast(S.hostModeFeedback);
    if (!(S.hostAuth && S.hostAuth.state === "ok")) {
      S.lanAuthChecked = true;
      await ensureLanAuthorization(true);
    }
    return;
  }

  S.hostModeVersion = (S.hostModeVersion || 0) + 1;
  S.hostModeFeedback = useLan ? "已切换至本地局域网" : "已切换至板子";
  S.lanDiag = null;
  S.settings = S.settings || {};
  S.settings.host = { ...(S.settings.host || {}), use_lan: useLan };
  if (useLan && (!S.hostAuth || S.hostAuth.state !== "ok")) {
    S.hostAuth = { state: "", message: "" };
  }
  if (useLan) S.lanAuthChecked = true;
  paintHostMode();
  refreshHostPanels();
  toast(S.hostModeFeedback);

  // 正在跑的旧方式房间不能被界面“切换”掉，必须明确告诉用户重开才会生效。
  if (stateHost.running && typeof stateHost.running_use_lan === "boolean"
      && stateHost.running_use_lan !== useLan) {
    toast(stateEngine.running
      ? "方式已保存；当前任务仍用旧方式，下一趟会自动按新方式重开"
      : "方式已保存；当前房间仍是旧方式，开始刷或重新开房时会按新方式重开", true);
  }

  const saving = (async () => {
    try {
      const saved = await api("save_settings", [{ host: { use_lan: useLan } }]);
      if (saved && typeof saved === "object") S.settings = saved;
      return true;
    } catch (err) {
      toast("保存开房方式失败：" + err.message, true);
      S.hostModeFeedback = "开房方式保存失败，请重试";
      paintHostMode();
      return false;
    }
  })();
  S.hostModeSaving = saving;
  let savedOk = false;
  try {
    savedOk = await saving;
  } finally {
    if (S.hostModeSaving === saving) S.hostModeSaving = null;
  }
  // 只有首次切到本地局域网、且权限尚未确认时才请求管理员授权。
  // 已放行（例如上次已经授权过）时跳过，开房前不会再次检查。
  if (savedOk && useLan && !(S.hostAuth && S.hostAuth.state === "ok")) {
    await ensureLanAuthorization(true);
  }
}

function renderChrome(s) {
  const cap = s.capture || {}, pad = s.pad || {}, host = s.host || {}, board = s.board || {};
  const e = s.engine || {};
  const ver = document.getElementById("appVer");
  if (ver && s.version) ver.textContent = "v" + String(s.version);
  const ready = readiness(s);
  const blocked = !ready.cap || !ready.pad || !ready.plan || !ready.lanAuth;

  // 灯的三态：灰=没连上 / 蓝=连上待命 / 绿=真的在产出
  const capStale = Number(cap.stale || 0);
  const capHint = !cap.running ? (cap.error || "采集卡没启动")
    : (cap.nosignal ? "OBS 无信号"
      : (capStale > 3 ? `画面停了 ${capStale.toFixed(0)} 秒`
        : (cap.signal ? "有画面" : "收不到画面（黑帧）")));
  const padHint = pad.connected ? (pad.link === "bluetooth" ? "蓝牙已连" : String(pad.link || "已连接"))
    : (pad.error || "手柄没连");
  const lan = currentHostLan();
  let auth = S.hostAuth || {};
  const hostConnected = !!(host.running && host.running_use_lan && host.lan_connected);
  if (hostConnected && auth.state !== "ok") {
    // 已经真的看到 Switch 接入，说明当前链路是通的；旧的“待授权”不能继续误导。
    S.hostAuth = { state: "ok", message: "Switch 已接入，本地局域网开房正常。" };
    S.lanAuthChecked = true;
    auth = S.hostAuth;
  }
  const authOk = auth.state === "ok" || hostConnected;
  if (lan && !hostConnected && !S.lanAuthChecked && !S.lanAuthBusy) {
    // 只做一次只读预检，不会申请管理员权限；用户点「申请授权」才会弹 UAC。
    S.lanAuthChecked = true;
    setTimeout(() => { try { probeLanAuthorization(); } catch (e) { /* 忽略 */ } }, 0);
  }
  const mismatch = hostModeMismatch(host);
  const link = lanLinkInfo(host, lan);
  const lastNoBrowse = !!(lan && !host.running && host.lan_stage === "no_browse");
  const hostErrorText = String(host.error || "").trim();
  const lastHostError = !!(lan && !host.running && hostErrorText && !lastNoBrowse);
  let hostHint;
  if (lan) {
    if (host.running) {
      hostHint = mismatch
        ? "本地局域网开房 · 当前房间仍是板子方式，需重开"
        : `本地局域网开房 · ${link.text}`;
    } else if (lastNoBrowse) {
      hostHint = "本地局域网开房 · 上次没收到 Switch 广播";
    } else if (lastHostError) {
      hostHint = "本地局域网开房 · " + hostErrorText;
    } else if (auth.state === "ok") {
      hostHint = "本地局域网开房 · 权限已放行，开始后等 Switch 广播";
    } else if (auth.state === "need_admin") {
      hostHint = "本地局域网开房 · 需要管理员授权";
    } else if (auth.state === "error") {
      hostHint = "本地局域网开房 · 权限检查失败";
    } else {
      hostHint = "本地局域网开房 · 正在检查权限";
    }
  } else {
    hostHint = host.running
      ? (host.running_use_lan === true
        ? "板子开房 · 当前房间仍是本地局域网方式，需重开"
        : "板子开房 · 运行中")
      : (board.online ? `板子开房 · ${board.device} 已就绪`
        : `板子开房 · ${board.error || "未检测到开房板"}`);
  }
  let hostReady;
  if (host.running) {
    if (mismatch) hostReady = false;
    else if (lan) hostReady = !!host.lan_connected;
    else hostReady = host.running_use_lan !== true;
  } else if (lan) {
    hostReady = !!authOk && !lastNoBrowse && !lastHostError;
  } else {
    hostReady = !!board.online;
  }
  const hwOk = {
    cap: !!(cap.running && cap.signal && !cap.nosignal && capStale <= 3),
    pad: !!pad.connected,
    // 本地局域网：权限确认后“可启动”，真正收到 Switch 广播并接入后才绿色就绪；
    // 板子模式仍以开房板在线为准。
    host: hostReady,
  };
  const setHw = (id, state, hint) => {
    const el = $("#" + id);
    chipEl(el, state, hint);
    if (!el) return;
    const em = el.querySelector("em");
    if (em) em.textContent = hint;
    const key = id === "chipCap" ? "cap" : (id === "chipPad" ? "pad" : "host");
    el.classList.toggle("ok-hw", hwOk[key]);
    el.classList.toggle("bad-hw", !hwOk[key]);
    const act = el.querySelector(".schipact");
    if (act) act.disabled = !!e.running && key === "host";
  };
  setHw("chipCap", !cap.running ? "" : ((cap.nosignal || capStale > 3) ? "warn" : (cap.signal ? "ok" : "on")),
    capHint);
  setHw("chipPad", !pad.connected ? "" : (e.running ? "ok" : "on"), padHint);
  let hostChipState = "";
  if (host.running) {
    if (mismatch) hostChipState = "warn";
    else if (lan) hostChipState = host.lan_connected ? "ok" : (host.lan_broadcast_seen ? "on" : "warn");
    else hostChipState = "ok";
  } else if (lan) {
    if (lastNoBrowse || lastHostError) hostChipState = "warn";
    else if (auth.state === "need_admin" || auth.state === "error") hostChipState = "warn";
    else hostChipState = "on";
  } else {
    hostChipState = board.online ? "on" : "";
  }
  setHw("chipHost", hostChipState, hostHint);
  const hostAct = $("#chipHost .schipact");
  if (hostAct) hostAct.title = lan ? "检查局域网权限、UDP 监听和 Switch 连接" : "检查板子开房环境";

  // 0.4.15-v2：硬件状态默认收起（不再占页面一行），点状态按钮在按钮下方挂一个下拉层；
  // 有异常时靠按钮本身的“无法开始 1/3”提示，不再自动展开。点下拉层里的某一项看详情。
  const hwBad = !(hwOk.cap && hwOk.pad && hwOk.host);
  const manualOpen = !!S.statusManualOpen;
  const bar = $("#sbar");
  const st = $("#chipState");
  const open = manualOpen;
  if (bar) {
    bar.classList.toggle("open", open);
    bar.classList.remove("only-bad");
    if (open) positionSbar();
  }
  if (st) {
    st.setAttribute("aria-expanded", open ? "true" : "false");
    st.title = "点击选择开房方式、查看权限与连接状态"
      + (hwBad ? "（有设备或权限未就绪）" : "");
  }
  if ($("#statusFoldText")) {
    const n = [hwOk.cap, hwOk.pad, hwOk.host].filter(Boolean).length;
    $("#statusFoldText").textContent = `${n}/3`;
  }

  const authChecking = !!(lan && !authOk && (auth.state === "" || auth.state === "checking"));
  const lanWaiting = !!(lan && host.running && host.running_use_lan === true
    && !host.lan_connected && !e.running);
  const lanBroadcastSeen = !!(lan && host.running && host.running_use_lan === true
    && host.lan_broadcast_seen && !host.lan_connected);
  if (st) {
  if (S.observing) {
    st.className = "schip state ok statusfold"; st.querySelector("b").textContent = "观察中";
  } else if (e.running) {
    const calm = e.finish_requested || e.paused;
    st.className = "schip state " + (calm ? "info" : "ok") + " statusfold";
    st.querySelector("b").textContent = e.finish_requested ? "结束停止中" : (e.paused ? "保护暂歇" : "运行中");
  } else if (authChecking) {
    st.className = "schip state info statusfold"; st.querySelector("b").textContent = "正在检查权限";
  } else if (blocked) {
    // “无法开始”用蓝色信息态，不再用可能被看成报错的橙红色。
    st.className = "schip state info statusfold"; st.querySelector("b").textContent = "无法开始";
  } else if (mismatch) {
    st.className = "schip state warn statusfold"; st.querySelector("b").textContent = "方式不一致·需重开";
  } else if (lanBroadcastSeen) {
    st.className = "schip state info statusfold"; st.querySelector("b").textContent = "正在连接 Switch";
  } else if (lanWaiting) {
    st.className = "schip state warn statusfold"; st.querySelector("b").textContent = "等待 Switch 联机";
  } else if (lastNoBrowse) {
    st.className = "schip state warn statusfold"; st.querySelector("b").textContent = "上次没收到 Switch 广播";
  } else if (lastHostError) {
    st.className = "schip state warn statusfold"; st.querySelector("b").textContent = "上次开房失败";
  } else if (hwBad) {
    st.className = "schip state warn statusfold"; st.querySelector("b").textContent = "有异常·可开始";
  } else {
    st.className = "schip state ok statusfold"; st.querySelector("b").textContent = "可以开始";
  }
  }

  // 设置页顶部四路状态带
  const sb = (id, ok, text) => {
    const v = $("#" + id);
    if (!v) return;
    v.textContent = text;
    const box = v.closest(".sb");
    if (box) { box.classList.toggle("ok", !!ok); box.classList.toggle("warn", !ok); }
  };
  sb("bCap", !!cap.signal, `${cap.fps || 0} fps · ${cap.signal ? "有画面" : (cap.nosignal ? "无信号" : "黑帧")}`);
  sb("bPad", !!pad.connected, pad.connected ? (pad.link === "bluetooth" ? "蓝牙已连接" : "已连接") : "未连接");
  const hostBandOk = lan
    ? (host.running ? (mismatch ? false : !!host.lan_connected)
      : (!!authOk && !lastNoBrowse && !lastHostError))
    : (host.running ? (host.running_use_lan === true ? false : true) : !!board.online);
  let hostBandText;
  if (lan) {
    if (host.running) {
      hostBandText = mismatch ? "旧房间是板子方式" : link.text;
    } else if (lastNoBrowse) {
      hostBandText = "上次没收到 Switch 广播";
    } else if (lastHostError) {
      hostBandText = "上次开房失败";
    } else {
      hostBandText = auth.state === "ok" ? "权限已放行，待启动"
        : (auth.state === "need_admin" ? "需要管理员授权"
          : (auth.state === "error" ? "权限检查失败" : "正在检查权限"));
    }
  } else {
    hostBandText = host.running
      ? (host.running_use_lan === true ? "旧房间是本地局域网" : "板子开房运行中")
      : (board.online ? `板子开房 · ${board.device}` : "板子开房未就绪");
  }
  sb("bHost", hostBandOk, hostBandText);
  sb("bKeys", lan ? true : !!board.keys_ok, lan ? "本地局域网不需要" : (board.keys_ok ? "已找到" : "缺失"));
  paintHostMode();

  const mon = shownProfile(s);
  if ($("#monAv")) $("#monAv").textContent = mon ? mon.name[0] : "?";
  if ($("#monAv")) paintHue($("#monAv"), mon ? mon.name : "");
  if ($("#monName")) $("#monName").textContent = mon ? mon.name : "未选方案";
  const seedTxt = mon && String(mon.seed || "").trim();
  if ($("#monMeta")) $("#monMeta").textContent = mon
    ? `#${mon.species} · ${seedTxt ? "seed " + String(mon.seed).slice(0, 10) + (String(mon.seed).length > 10 ? "…" : "") : "seed 随机"}`
    : "去宝可梦页选一只";

  document.body.dataset.state = (e.running && !e.paused) ? "run" : "idle";
  const stage = document.querySelector(".stage");
  if (stage) stage.classList.toggle("nosig", !((s.capture || {}).signal));
  renderBanner(s, blocked);
}

function renderBanner(s, blocked) {
  const e = s.engine || {};
  const bar = $("#banner");
  const fix = $("#bannerFix");
  const host = s.host || {};
  const lan = currentHostLan();
  const lanWaiting = !!(lan && host.running && host.running_use_lan === true
    && !host.lan_broadcast_seen && !host.lan_connected);
  const lanNoBrowse = !!(lan && !host.running && host.lan_stage === "no_browse");
  const lanResetErr = !!(lan && e.error && String(e.error).includes("本地模式会被重置"));
  let key = "", text = "", showFix = false;
  if (e.error) {
    key = "engine:" + e.error;
    text = e.error;
    showFix = lanResetErr;
  } else if (lanWaiting) {
    key = "lan-wait:" + String(host.pid || "");
    text = "还没收到 Switch 局域网广播：请在 Switch 游戏内「设置」界面按 L + R + 按下左摇杆，再回到「极巨大冒险」联机界面重新搜索。";
    showFix = true;
  } else if (lanNoBrowse) {
    key = "lan-no-browse";
    text = "上次开房没收到 Switch 局域网广播（已退出）：请到 Switch 游戏内「设置」界面按 L + R + 按下左摇杆，再重新开始刷。";
    showFix = true;
  } else if (!blocked && !e.running && !(s.capture || {}).signal) {
    key = "";
  }
  if (!key) {
    S.bannerKey = "";
    S.bannerClosedKey = "";
    bar.hidden = true;
    bar.classList.remove("lanhint");
    if (fix) fix.hidden = true;
    return;
  }
  if (key !== S.bannerKey) {
    S.bannerKey = key;
    S.bannerClosedKey = "";
  }
  bar.hidden = S.bannerClosedKey === key;
  bar.classList.toggle("lanhint", showFix);
  $("#bannerText").textContent = text;
  if (fix) {
    fix.hidden = !showFix;
    fix.textContent = "发送 L+R+左摇杆";
    fix.disabled = showFix && (!!e.running || !(s.pad && s.pad.connected));
    fix.title = !showFix ? "" : (e.running ? "请先停止任务/观察"
      : ((s.pad && s.pad.connected) ? "仅用于 Switch 游戏内「设置」界面" : "手柄未连接"));
  }
}
$("#bannerClose").addEventListener("click", () => {
  S.bannerClosedKey = S.bannerKey;
  $("#banner").hidden = true;
});
if ($("#bannerFix")) {
  $("#bannerFix").addEventListener("click", () => { lanComboAction(); });
}

function showRunErrorNotice(e) {
  if (!e || e.running) return;
  const err = String(e.error || "").trim();
  if (!err) return;
  const count = Number(e.error_count || 0);
  const key = count > 0 ? String(count) : err;
  if (S.errorNoticeKey === key) return;
  S.errorNoticeKey = key;
  const box = $("#runErrorModal");
  if (!box) return;
  const title = $("#runErrorTitle");
  const text = $("#runErrorText");
  const boss = !!e.boss_shiny_hit;
  if (title) title.textContent = boss
    ? "已发现神兽闪光"
    : (count > 0 ? `运行出错（第 ${count} 次）` : "运行出错");
  if (text) text.textContent = boss
    ? "已自动标记这只神兽为已闪。\n\n" + err
    : err + "\n\n程序已停止；点击「我知道了」后不再显示这条错误。";
  box.hidden = false;
  requestAnimationFrame(() => box.classList.add("show"));
}

async function ackRunError() {
  const engine = (S.state && S.state.engine) || {};
  const expected = String(engine.error || "").trim();
  const btn = $("#runErrorOk");
  if (btn && btn.dataset.busy === "1") return;
  if (btn) { btn.dataset.busy = "1"; btn.disabled = true; }
  try {
    await apiOk("engine_ack_error", [expected]);
    const box = $("#runErrorModal");
    if (box) { box.classList.remove("show"); box.hidden = true; }
    if (S.state && S.state.engine) S.state.engine.error = "";
    await refreshState();
  } catch (err) {
    toast("确认失败：" + err.message, true);
  } finally {
    if (btn) { delete btn.dataset.busy; btn.disabled = false; }
  }
}

{
  const ok = $("#runErrorOk");
  if (ok) ok.addEventListener("click", ackRunError);
}

/* 点四个状态框：明细弹层 */
const POP = { kind: "", anchor: null };
function openPop(kind, anchor) {
  POP.kind = kind; POP.anchor = anchor;
  const pop = $("#pop");
  pop.classList.add("show");
  renderPop();
  const r = anchor.getBoundingClientRect();
  const w = pop.offsetWidth || 306;
  const h = pop.offsetHeight || 240;
  // 左边贴着胶囊，右边放不下就回收；下面放不下就翻到上面
  pop.style.left = Math.max(10, Math.min(r.left, innerWidth - w - 12)) + "px";
  const below = r.bottom + 8;
  pop.style.top = (below + h > innerHeight - 12 ? Math.max(10, r.top - h - 8) : below) + "px";
}
function closePop() { POP.kind = ""; $("#pop").classList.remove("show"); }

function renderPop() {
  renderPopBody();
  if (POP.kind && POP.kind !== "tools" && $("#pop").classList.contains("show")) {
    const t = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    // 手柄面板的按钮直接重启手柄设备；其它面板保留“刷新”
    const pad = POP.kind === "pad";
    $("#pop").insertAdjacentHTML("beforeend",
      `<div class="popfoot"><span>更新于 ${t}</span><span style="display:flex;gap:6px">
        <button class="btn tiny ghost ${pad ? "padrestart" : ""}" ${pad ? 'data-pop-restart-pad="1"' : 'data-pop-refresh="1"'}>${pad ? "重启手柄设备" : "刷新"}</button></span></div>`);
  }
}

/* 重启手柄设备：停服务 → 起服务 → 等服务就绪 → 发起连接。任务运行中不允许 */
async function restartPadDevice(btn) {
  if (btn && btn.dataset.busy === "1") return;
  if (((S.state || {}).engine || {}).running) { toast("任务运行中，先停止再重启手柄设备", true); return; }
  btn.dataset.busy = "1";
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "重启中…";
  showPopHint("正在停止手柄服务…");
  try {
    try { await api("pad_service_stop"); } catch (e) { /* 服务本来就没开 */ }
    await new Promise((r) => setTimeout(r, 600));
    showPopHint("正在启动手柄服务…");
    await api("pad_service_start");
    await new Promise((r) => setTimeout(r, 2200));
    showPopHint("正在连接板子…");
    try { await apiOk("pad_connect"); } catch (e) { /* 下面按 state 结果提示 */ }
    const s = await api("state");
    try {
      const r = await api("pad_status");
      s.pad = { ...(s.pad || {}), ...r };
    } catch (err) { /* 服务没起来就按 state 显示 */ }
    S.state = s;
    renderChrome(s);
    renderPop();
    const ok = !!(s.pad && s.pad.connected);
    showPopHint(ok ? "手柄设备已重启并连接" : "已重启，仍未连接：检查板子是否插好、是否通电");
    toast(ok ? "手柄设备已重启并连接" : "已重启，手柄仍未连接", !ok);
  } catch (err) {
    showPopHint("重启失败：" + err.message);
    toast("重启手柄设备失败：" + err.message, true);
  } finally {
    btn.disabled = false; btn.textContent = old; delete btn.dataset.busy;
  }
}

async function refreshStatus() {
  const s0 = S.state || {};
  try {
    // 「刷新」不只是重新读一遍：按面板做对应的动作
    //   已连接 → 重新问一次状态；没连接 → 尝试连上
    if (POP.kind === "cap") {
      const cap = s0.capture || {};
      if (!cap.running) await api("capture_start");
      else if (!cap.signal || cap.nosignal) await api("capture_restart");
    } else if (POP.kind === "pad") {
      const pad = s0.pad || {};
      if (pad.connected) await api("pad_status");
      else showPopHint("正在连板子…");
      if (!pad.connected) {
        try { await apiOk("pad_connect"); } catch (e) { toast("连接失败：" + e.message, true); }
      }
    } else if (POP.kind === "host") {
      const host = s0.host || {};
      if (!host.running) await api("host_check");
    }
    let s = await api("state");
    if (POP.kind === "pad") {
      try {
        const r = await api("pad_status");
        s = { ...s, pad: { ...(s.pad || {}), ...r } };
      } catch (err) { /* 服务没开就按 state 的结果显示 */ }
    }
    S.state = s;
    renderChrome(s);
    renderPop();
    const padOk = !!(s.pad && s.pad.connected);
    if (POP.kind === "pad") {
      toast(padOk ? "已刷新：手柄已连接" : "已刷新：手柄仍未连接（看下方提示）", !padOk);
    } else {
      toast("已刷新");
    }
  } catch (err) { toast("刷新失败：" + err.message, true); }
}

function showPopHint(text) {
  const foot = document.querySelector("#pop .popfoot span");
  if (foot) foot.textContent = String(text || "").slice(0, 70);
}

/* 一键重启蓝牙：先看有没有别的蓝牙设备，提示会断开，再提权关/开适配器 */
async function restartBluetooth(btn) {
  if (btn && btn.dataset.busy === "1") return;
  const old = btn ? btn.textContent : "";
  if (btn) { btn.dataset.busy = "1"; btn.disabled = true; btn.textContent = "检查中…"; }
  try {
    let info = { devices: [] };
    try { info = await apiOk("bluetooth_info"); } catch (e) { /* 拿不到设备列表也继续 */ }
    const others = (info.devices || []).map((d) => d.name).filter((n) => !/xbox|手柄|pad|controller/i.test(n));
    if (others.length) {
    const ok = await askConfirm("重启蓝牙服务", "会短暂断开以下设备：\n· " + others.join("\n· ") + "\n\n继续吗？", "重启", "取消");
      if (!ok) return;
    }
    if (btn) btn.textContent = "重启中（关 3 秒）…";
    const r = await apiOk("bluetooth_restart");
    if (r && r.ok === false) throw new Error(r.error || "重启失败");
    if (btn) btn.textContent = "等待手柄重连…";
    for (let i = 0; i < 15; i++) {
      await new Promise((res) => setTimeout(res, 1000));
      try {
        const st = await api("state");
        S.state = st;
        if ((st.pad || {}).connected) { toast("蓝牙服务已重启，手柄已连上"); return; }
      } catch (e) { /* 忽略 */ }
    }
    toast("蓝牙服务已重启，但手柄还没连上：点「连接向导」再试一次", true);
  } catch (e) {
    toast("重启蓝牙服务失败：" + e.message, true);
  } finally {
    if (btn) { delete btn.dataset.busy; btn.disabled = false; btn.textContent = old; }
  }
}

/* ---------------- 手柄连接向导 ---------------- */
const WIZ_STEPS = ["检查手柄服务", "等待板子连接", "软重启板子后再等", "给出处理建议"];
const sleepMs = (ms) => new Promise((r) => setTimeout(r, ms));

function showWizard() {
  const box = document.getElementById("wiz");
  const list = document.getElementById("wizList");
  if (!box || !list) return;
  list.innerHTML = WIZ_STEPS.map((t, i) =>
    `<div class="wstep" id="wz${i}"><span class="wi">${i + 1}</span>` +
    `<div class="wt"><b>${esc(t)}</b><small></small></div></div>`).join("");
  const foot = document.getElementById("wizFoot");
  if (foot) foot.innerHTML = "";
  const x = document.getElementById("wizClose");
  if (x) x.onclick = () => { box.hidden = true; };
  box.hidden = false;
}

function wizStep(i, cls, text) {
  const el = document.getElementById("wz" + i);
  if (!el) return;
  el.className = "wstep" + (cls ? " " + cls : "");
  const ic = el.querySelector(".wi");
  if (ic) ic.textContent = cls === "ok" ? "✓" : cls === "bad" ? "✗" : String(i + 1);
  const sm = el.querySelector("small");
  if (sm && text !== undefined) sm.textContent = text;
}

function wizFinish(ok, text) {
  const foot = document.getElementById("wizFoot");
  if (!foot) return;
  foot.innerHTML = `<div class="note">${esc(text || "已就绪，可以开始刷了。")}</div>` +
    `<div class="acts">
       <button id="wizAgain" class="ghost" type="button">再试一次</button>
       <button id="wizLogs" class="ghost" type="button">打开日志目录</button>
       <button id="wizDone" class="solid" type="button">关闭</button>
     </div>`;
  const again = document.getElementById("wizAgain");
  if (again) again.onclick = () => runPadWizard();
  const logs = document.getElementById("wizLogs");
  if (logs) logs.onclick = () => api("folder", ["logs"]).catch((e) => toast(e.message, true));
  const done = document.getElementById("wizDone");
  if (done) done.onclick = () => { const w = document.getElementById("wiz"); if (w) w.hidden = true; };
}

async function padNow() {
  try { const s = await api("state"); S.state = s; return (s.pad || {}); }
  catch (e) { return {}; }
}

async function waitPad(sec) {
  const end = Date.now() + sec * 1000;
  let p = await padNow();
  while (Date.now() < end && !p.connected) { await sleepMs(1200); p = await padNow(); }
  return p;
}

async function runPadWizard() {
  showWizard();
  // ① 服务
  wizStep(0, "run", "正在检查 47800 端口…");
  let svcOk = false, note = "";
  try { await api("pad_status"); svcOk = true; note = "服务在线"; }
  catch (e) { note = "服务没响应：" + e.message; }
  if (!svcOk) {
    wizStep(0, "run", "服务没响应 → 正在启动…");
    try {
      await apiOk("pad_service_start");
      await sleepMs(2500);
      await api("pad_status");
      svcOk = true;
      note = "已启动并在线";
    } catch (e) { note = "启动失败：" + e.message; }
  }
  wizStep(0, svcOk ? "ok" : "bad", note);
  if (!svcOk) {
    wizFinish(false, "手柄服务起不来：看「打开日志目录」里的 padservice.log，把最后 20 行发我。");
    return;
  }
  // ② 等板子
  wizStep(1, "run", "等待板子上线（最多 8 秒）…");
  let p = await waitPad(8);
  if (p.connected) { wizStep(1, "ok", `已连接（链路 ${p.link || "?"}）`); wizFinish(true); return; }
  wizStep(1, "bad", "板子还没连上");
  // ③ 软重启板子
  wizStep(2, "run", "软重启板子（断开蓝牙 4 秒）…");
  try { await api("board_soft_reset"); } catch (e) { /* 忽略 */ }
  await sleepMs(3000);
  p = await waitPad(10);
  if (p.connected) { wizStep(2, "ok", "重启后已连上"); wizFinish(true); return; }
  wizStep(2, "bad", "重启后仍未连上");
  // ④ 建议
  wizStep(3, "bad", "需要人工处理（见下方建议）");
  wizFinish(false, "按顺序试：① 拔插板子并等 5 秒 ② 确认板子 5V 供电、USB 插 NS 底座 ③ 电脑蓝牙里删掉板子重新配对 ④ 仍不行：刷带 USB 补丁的固件。");
}

function renderPopBody() {
  if (POP.kind === "tools") {
    $("#pop").innerHTML = `<h4>工具</h4>
      <div class="toolrow"><button class="btn ghost sm" data-tool="cap">重连采集卡</button><span>DSHOW 黑帧会自动改走 MSMF，约 20 秒</span></div>
      <div class="toolrow"><button class="btn ghost sm" data-tool="pad">重启手柄服务</button><span>断开重连板子，几秒</span></div>
      <div class="toolrow"><button class="btn ghost sm" data-tool="logs">打开日志目录</button><span>capworker.log 里能看到用了哪个后端/格式</span></div>
      <div class="toolrow"><button class="btn ghost sm" data-tool="reload">刷新界面</button><span>改了前端文件时用，不影响正在跑的任务</span></div>
      <div class="toolrow"><button class="btn ghost sm" data-tool="board">重启板子（软）</button><span>断开蓝牙 4 秒让固件重启 USB，再自动重连</span></div>
      <div class="toolrow"><button class="btn ghost sm" data-tool="quit">退出程序</button><span>停掉采集/手柄/开房，并关闭后台</span></div>`;
    return;
  }
  const s = S.state || {};
  const cap = s.capture || {}, pad = s.pad || {}, host = s.host || {}, board = s.board || {}, e = s.engine || {};
  let title = "", rows = [];
  if (POP.kind === "cap") {
    title = "采集卡";
    rows = [
      ["设备", cap.source === "window"
        ? `窗口「${cap.window || "OBS"}」· ${(cap.size || []).join("×")}`
        : `${cap.index ?? 0} · ${cap.backend || "自动"} · ${(cap.size || []).join("×")}`],
      ["帧率", `${cap.fps || 0} fps · 已收 ${cap.frames || 0} 帧`],
      ["画面更新", Number(cap.stale || 0) > 3 ? `${Number(cap.stale).toFixed(0)} 秒没有新帧（卡住了）` : "正常", Number(cap.stale || 0) > 3 ? "bad" : "ok"],
      ["画面", cap.nosignal ? "OBS 无信号：请开启虚拟摄像机并连接 NS 投屏"
        : (cap.signal ? "有画面" : (cap.running ? `黑帧 · 亮度 ${cap.luma ?? 0}` : "未启动")),
        cap.nosignal ? "bad" : (cap.signal ? "ok" : (cap.running ? "warn" : "bad"))],
      ["错误", cap.error || "无"],
    ];
  } else if (POP.kind === "pad") {
    title = "控制（手柄）";
    rows = [
      ["服务", `${pad.host || "127.0.0.1"}:${pad.port || 47800}`],
      ["链路", pad.link === "bluetooth" ? "蓝牙（板子插 NS）" : String(pad.link || "—")],
      ["状态", pad.connected ? "已连接" : "未连接", pad.connected ? "ok" : "bad"],
      ["固件", pad.version ? String(pad.version) : "—"],
      ["错误", pad.error || "无"],
    ];
  } else if (POP.kind === "host") {
    title = "开房方式";
    const lan = currentHostLan();
    const auth = S.hostAuth || {};
    const link = lanLinkInfo(host, lan);
    rows = [
      ["当前方式", lan ? "本地局域网开房" : "板子开房"],
      [lan ? "管理员权限" : "板子串口", lan ? lanAuthLabel(auth.state || "")
        : (board.online ? `${board.device}${board.native_s3 ? " · S3 原生" : ""}` : (board.error || "未检测到")),
        lan ? lanAuthTone(auth.state || "") : (board.online ? "ok" : "bad")],
      [lan ? "Switch 连接" : "串口设置", lan ? link.text : (board.radio || "自动（esp32:auto）"),
        lan ? link.tone : ""],
      ...(lan ? [["Switch 本地功能", "游戏「设置」界面同时按 L + R + 按下左摇杆", ""]] : []),
      ["Switch 密钥", lan ? "本地局域网开房不需要" : (board.keys_ok ? "已找到" : "缺失"),
        lan ? "" : (board.keys_ok ? "ok" : "bad")],
      ["进程", host.running ? `运行中 · pid ${host.pid || "—"}` : "未运行"],
      ["神兽编号", host.species || "—"],
    ];
  } else {
    title = "当前状态";
    const ready = readiness(s);
    const lan = currentHostLan();
    const auth = S.hostAuth || {};
    const link = lanLinkInfo(host, lan);
    rows = [
      ["采集卡", ready.cap ? "就绪" : ((s.capture || {}).running ? "黑帧（设备开着，没信号）" : "没启动"),
        ready.cap ? "ok" : ((s.capture || {}).running ? "warn" : "bad")],
      ["手柄", ready.pad ? "就绪" : "没连上", ready.pad ? "ok" : "bad"],
      ["方案", activeProfile() ? activeProfile().name : "没选", activeProfile() ? "ok" : "bad"],
      [lan ? "管理员权限" : "开房进程", lan ? lanAuthLabel(auth.state || "")
        : (host.running ? "运行中" : "未运行"),
        lan ? lanAuthTone(auth.state || "") : (host.running ? "ok" : "")],
      ...(lan ? [["Switch 连接", link.text, link.tone]] : []),
  ["引擎", e.running ? (e.finish_requested ? "结束停止中" : (e.paused ? "保护暂歇" : "运行中")) : "空闲"],
    ];
  }
  $("#pop").innerHTML = `<h4>${esc(title)}</h4>` + rows.map(([k, v, cls]) =>
    `<div class="prow"><span>${esc(k)}</span><b class="${cls || ""}">${esc(v)}</b></div>`).join("")
    + (POP.kind === "pad" && !pad.connected
      ? `<div class="why" style="margin-top:10px">检查板子是否插好、是否通电；如果仍未连接，推荐重启电脑蓝牙后再点「重启手柄设备」。</div>`
      : "");
}

function openSettings(tab) {
  const modal = $("#page-settings");
  if (!modal) return;
  modal.classList.remove("closing");
  modal.hidden = false;
  document.body.classList.add("settings-open");
  renderRunBubble(S.state || {});
  fillSettings().catch(() => {});
  $$("#page-settings .setgroup").forEach((g) => { g.open = true; });
  showSettingsTab(tab || localStorage.getItem("dsh.settingsTab") || "device");
}

function closeSettings(immediate = false) {
  const modal = $("#page-settings");
  if (!modal || modal.hidden) return;
  document.body.classList.remove("settings-open");
  if (immediate) {
    modal.hidden = true;
    modal.classList.remove("closing");
    renderRunBubble(S.state || {});
    return;
  }
  modal.classList.add("closing");
  setTimeout(() => {
    modal.hidden = true;
    modal.classList.remove("closing");
    renderRunBubble(S.state || {});
  }, 190);
}

const SETTINGS_INTRO = {
  device: "采集卡 / OBS、手柄和开房方式。先把上面四个状态变绿，再开始刷。",
  flow: "进洞节奏、闪光检查、失败与过载保护；改完下一趟生效。",
  notify: "出闪时发 QQ 邮箱通知，不用一直守着。",
  update: "在线更新与宝可梦图片下载；图片只在点按钮后联网。",
  interface: "主题、界面大小等本机显示设置。",
  debug: "识别调试、手动按键、对话采集、画面预览、日志和退出程序。",
};

function showSettingsTab(name) {
  const allowed = ["device", "flow", "notify", "update", "interface", "debug"];
  if (!allowed.includes(name)) name = "device";
  $$("#settingsTabs .stab").forEach((b) => b.classList.toggle("on", b.dataset.stab === name));
  $$("#page-settings .setgroup").forEach((g) => { g.hidden = g.dataset.stab !== name; g.open = true; });
  const bands = document.getElementById("settingsBands");
  if (bands) bands.hidden = name !== "device";
  const intro = document.getElementById("settingsIntro");
  if (intro) {
    const txt = SETTINGS_INTRO[name] || "";
    intro.innerHTML = txt ? `<b>${name === "device" ? "设备连接" : ""}</b>${esc(txt)}` : "";
  }
  localStorage.setItem("dsh.settingsTab", name);
}

if ($("#chipState")) {
  $("#chipState").addEventListener("click", (ev) => {
    ev.stopPropagation();
    S.statusManualOpen = !S.statusManualOpen;
    if (S.state) renderChrome(S.state);
  });
}
/* 硬件状态下拉层：贴在状态按钮正下方、右边缘对齐；窗口变化时跟着重算 */
function positionSbar() {
  const bar = $("#sbar"), st = $("#chipState");
  if (!bar || !st || !bar.classList.contains("open")) return;
  const top = document.querySelector("header.top");
  const hr = top ? top.getBoundingClientRect() : { left: 0, top: 0 };
  const r = st.getBoundingClientRect();
  // 用 CSS 变量传位置：旧样式里有一条 inset:auto!important 会压掉内联的 top/left
  bar.style.setProperty("--sy", (r.bottom - hr.top + 8) + "px");
  bar.style.setProperty("--sx", Math.max(8, r.right - hr.left - (bar.offsetWidth || 440)) + "px");
}
document.addEventListener("click", (ev) => {
  if (!S.statusManualOpen) return;
  if (ev.target.closest("#sbar") || ev.target.closest("#chipState")) return;
  S.statusManualOpen = false;
  if (S.state) renderChrome(S.state);
});
// 硬件状态展开后的操作：采集重连 / 手柄重连 / 开房板检测
document.querySelectorAll(".schipact").forEach((btn) => {
  btn.addEventListener("click", async (ev) => {
    ev.stopPropagation();
    if (btn.dataset.busy === "1") return;
    const hw = btn.dataset.hw;
    const engineRunning = !!((S.state && S.state.engine) || {}).running;
    // 0.4.15-v2 手柄：状态条上的按钮直接走「重启手柄设备」（停服务 → 起服务 → 连接），
    // 它自己管理 busy / 文案 / 结果提示，这里不再重复处理。
    if (hw === "pad") { await restartPadDevice(btn); refreshState(); return; }
    btn.dataset.busy = "1";
    const old = btn.textContent;
    btn.textContent = "…";
    try {
      if (hw === "cap") { await apiOk("capture_restart"); toast("正在重连采集卡，可能要约 20 秒"); }
      else if (hw === "host") {
        if (engineRunning) { toast("运行中不能操作开房，结束后再试", true); }
        else if (currentHostLan()) {
          await runLanDiagnostics();
        } else {
          const r = await api("host_probe");
          toast(r.hint || "板子开房诊断完成");
        }
      }
    } catch (e) { toast(e.message || String(e), true); }
    btn.dataset.busy = "";
    btn.textContent = old;
    refreshState();
  });
});
if ($("#selUiScale")) {
  $("#selUiScale").addEventListener("change", (ev) => applyUiScale(ev.target.value));
}

$("#btnSettings").addEventListener("click", (ev) => {
  if (ev.currentTarget.classList.contains("has-update")) { openSettings("update"); return; }
  ev.stopPropagation();
  openSettings();
});
$("#btnSettingsClose").addEventListener("click", closeSettings);
$("#settingsTabs").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-stab]");
  if (b) showSettingsTab(b.dataset.stab);
});
$("#page-settings").addEventListener("click", (ev) => {
  if (ev.target.id === "page-settings") closeSettings();
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && !$("#page-settings").hidden) closeSettings();
});

$("#pop").addEventListener("click", async (ev) => {
  const bt = ev.target.closest("[data-pop-bt]");
  if (bt) { restartBluetooth(bt); return; }
  const wz = ev.target.closest("[data-pop-wizard]");
  if (wz) { closePop(); runPadWizard(); return; }
  const dg = ev.target.closest("[data-pop-diag]");
  if (dg) {
    if (dg.dataset.busy === "1") return;
    dg.dataset.busy = "1";
    const oldTxt = dg.textContent;
    dg.textContent = "自检中…";
    dg.disabled = true;
    showPopHint("自检中（最多 15 秒）…");
    try {
      const r = await apiOk("pad_diagnose");
      const hint = (r.hints && r.hints[0]) || (r.connected ? "手柄链路正常" : "自检完成：手柄未连接");
      showPopHint(hint);
      toast(hint, !r.connected);
    } catch (err) {
      showPopHint("自检失败：" + err.message);
      toast("自检失败：" + err.message, true);
    }
    dg.disabled = false;
    dg.textContent = oldTxt;
    delete dg.dataset.busy;
    return;
  }
  const rp = ev.target.closest("[data-pop-restart-pad]");
  if (rp) { restartPadDevice(rp); return; }
  const rf = ev.target.closest("[data-pop-refresh]");
  if (rf) {
    if (rf.dataset.busy === "1") return;
    rf.dataset.busy = "1";
    const oldTxt = rf.textContent;
    rf.textContent = "刷新中…";
    rf.disabled = true;
    try { await refreshStatus(); }
    catch (err) { toast("刷新失败：" + err.message, true); }
    finally { rf.disabled = false; rf.textContent = oldTxt; delete rf.dataset.busy; }
    return;
  }
  const b = ev.target.closest("[data-tool]");
  if (!b) return;
  const tool = b.dataset.tool;
  closePop();
  try {
    if (tool === "cap") { await api("capture_restart"); toast("正在重连采集卡，可能要约 20 秒"); }
    else if (tool === "pad") { await api("pad_service_stop"); await api("pad_service_start"); toast("手柄服务重启中，几秒后看「控制」灯"); }
    else if (tool === "logs") { await api("folder", ["logs"]); }
    else if (tool === "reload") { location.reload(); }
    else if (tool === "board") {
      toast("正在软复位板子（约 5 秒）…");
      const r = await api("board_soft_reset");
      toast(r.ok ? "板子已重置并重连" : (r.error || "重置失败"), !r.ok);
    }
    else if (tool === "quit") {
      const e = (S.state || {}).engine || {};
      if (!await askConfirm("退出程序", e.running ? "任务还在运行，确定退出并停止所有后台？" : "确定退出程序？", "退出", "取消")) return;
      await api("quit");
      setTimeout(() => { try { window.close(); } catch (err) {} }, 500);
    }
  } catch (err) { toast(err.message, true); }
});

// 0.4.15-v2.3：#chipState 只负责开关下拉层，不再同时弹“当前状态”面板（那是之前两个监听叠加的 bug）
["cap", "pad", "host"].forEach((kind) => {
  const el = $("#chip" + kind[0].toUpperCase() + kind.slice(1));
  if (!el) return;
  el.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (POP.kind === kind && $("#pop").classList.contains("show")) { closePop(); return; }
    // 0.4.15-v2.1：从下拉层里点某项看详情时，先把下拉层收起，只留详情面板；
    // 面板改挂在顶栏状态按钮下方（下拉层收起后原胶囊不在布局里，没法当锚点）
    const fromBar = !!ev.target.closest("#sbar");
    if (fromBar && S.statusManualOpen) {
      S.statusManualOpen = false;
      if (S.state) renderChrome(S.state);
    }
    openPop(kind, fromBar ? ($("#chipState") || el) : el);
  });
});
document.addEventListener("click", (ev) => {
  if (!ev.target.closest("#pop") && !ev.target.closest(".chip")) closePop();
});

/* ---------------- 运行页 ---------------- */
function renderTimingProgress(e) {
  try {
    const pctEl = document.getElementById("runPct");
    const bar = document.getElementById("runBar");
    const note = document.getElementById("runPctNote");
    if (!pctEl && !bar && !note) return;
    const ts = String((e && e.timing_state) || "");
    let pct = 0;
    let label = "—";
    let text = "未开始";
    if (ts === "preparing") {
      label = "等待开始";
      text = "等待游戏内选择「现在就出发」";
      const total = Number(e.timing_total || 0);
      if (total > 0) text += ` · 预计用时 ${fmtDur(total)}`;
    } else if (e && e.timing_done) {
      pct = 100;
      label = "100%";
      text = "已完成";
    } else if (e && e.running) {
      pct = Math.max(0, Math.min(99, Number(e.progress || 0)));
      label = (Math.round(pct * 10) / 10) + "%";
      if (e.finish_requested) text = "收尾中…";
      else if (e.paused) text = "已暂停";
      else if (ts === "learned") {
        const total = Number(e.timing_total || 0);
        const samples = Number(e.timing_samples || 0);
        text = `参考 ${samples} 趟历史` + (total > 0 ? ` · 预计 ${fmtDur(total)}` : "");
        if (total > 0) {
          const remain = Math.max(0, Math.round(total * (1 - pct / 100)));
          if (remain > 5) text += ` · 剩余约 ${fmtDur(remain)}`;
        }
      }
      else if (ts === "mismatch") text = "路线不同 · 进度为估算";
      else text = "无该路线历史 · 进度为估算";
    } else if (e && e.error) {
      text = "已停止";
    }
    if (pctEl) pctEl.textContent = label;
    if (bar) bar.style.width = pct + "%";
    if (note) note.textContent = text;
    if (note) note.classList.toggle("done", !!(e && e.timing_done));
  } catch (_) {
    // 进度只是展示，异常不能影响运行页其它内容。
  }
}

function renderRun(s) {
  const e = s.engine || {};
  const st = s.stats || {};
  const mon = shownProfile(s);
  const ready = readiness(s);
  renderTimingProgress(e);

  if (S.observing) {
    const o = S.obsData || {};
    $("#hudState").textContent = o.label || "观察中";
    $("#hudJudge").textContent = o.why ? "依据：" + o.why : "仅识别画面，不会自动按键";
    $("#nowText").textContent = o.label || "观察中";
    $("#nowWhy").textContent = o.why ? "依据：" + o.why : "仅识别画面，不会自动按键";
    $("#nextText").textContent = o.next || "等你操作";
    $("#nextWhy").textContent = o.cached ? "画面没变 · 沿用上次判断" : (o.ms ? `识别耗时 ${o.ms}ms` : "");
  } else {
    // 0.4.15-v3：面向普通用户——状态用大白话说，技术判据只放在悬停提示里
    $("#hudState").textContent = e.running
      ? (e.finish_requested ? "收尾中…" : (e.paused ? "已暂停" : (e.state && e.state !== "空闲" ? e.state : "运行中")))
      : (e.error ? "已停止" : "未开始");
    const top = Object.entries(e.scores || {})[0];
    const judge = $("#hudJudge");
    let tip = "";
    if (e.running) tip = e.phase ? `阶段：${friendlyPhase(e.phase)}` : (top ? `画面判断：${top[0]}` : "");
    else if (!mon) tip = "未选择目标";
    else if (!ready.cap) tip = "采集卡无画面";
    else if (!ready.pad) tip = "手柄未连接";
    else tip = "就绪";
    if (judge) {
      judge.textContent = tip;
      judge.title = top ? `技术判据：${top[0]} ${Math.round(top[1])} 分` : (e.last_action ? `上一步：${e.last_action}` : "");
    }
    // 没在跑的时候，"下一步"要说出卡在哪，而不是只说"去选神兽"
    const blockedBy = !mon ? "在「宝可梦」页选择目标"
      : (!ready.cap ? "采集卡无画面：到「设置」启动采集"
        : (!ready.pad ? "手柄未连接：到「设置」启用手柄服务"
          : "就绪：点击「开始刷」"));
    const nowTxt = $("#nowText"), nowWhy = $("#nowWhy");
    // 大标题给「正在做什么」，阶段放到副行，避免同一句话在标题和说明里重复两遍
    if (nowTxt) swapText(nowTxt, e.running ? (e.detail || friendlyPhase(e.phase) || "运行中")
      : (e.error ? "已停止" : (mon ? (ready.cap && ready.pad ? "就绪" : "未就绪") : "未选择目标")));
    if (nowWhy) {
      swapText(nowWhy, e.running
        ? (e.phase ? `阶段：${friendlyPhase(e.phase)}` : "运行中")
        : (e.error ? "原因：" + e.error
          : (mon ? (ready.cap && ready.pad ? "点击「开始刷」启动" : "设备未就绪，见下方提示")
                 : "在「宝可梦」页选择目标")));
      nowWhy.title = e.running && e.last_action ? `刚做：${e.last_action}` : "";
    }
    const extra = $("#nowExtra");
    if (extra) {
      const bits = [];
      if (e.running && e.stage_elapsed) bits.push(`阶段已用 ${fmtDur(e.stage_elapsed)}`);
      if (e.running) bits.push(`第 ${(e.trips || 0) + 1} 趟`);
      const stt = (S.state && S.state.stats) || S.stats || {};
      if (stt.avg) bits.push(`平均 ${stt.avg} 趟/闪`);
      if (stt.boss_shinies) bits.push(`神兽闪 ${stt.boss_shinies} 次`);
      extra.textContent = bits.join(" · ");
    }
    swapText($("#nextText"), e.running ? (e.next_hint || "运行中") : blockedBy);
    swapText($("#nextWhy"), e.running
      ? (e.last_action ? `上一步：${e.last_action}` : "")
      : (ready.cap && ready.pad ? "快捷键：空格" : ""));
  }
  // 画面无效时盖一层"无信号"，别让人盯着 OBS 的占位图
  const ns = $("#stageNoSignal");
  if (ns) {
    const c = s.capture || {};
    const boot = booting();
    ns.dataset.show = (boot || c.nosignal || (c.running && !c.signal)) ? "1" : "0";
    const b = ns.querySelector("b"), sp = ns.querySelector("span");
    if (b) b.textContent = boot ? "正在连接…" : "无信号";
    if (sp) sp.textContent = boot ? "正在连接采集卡 / 手柄，请稍候"
      : "OBS 请开启「虚拟摄像机」并连接 NS 投屏；采集卡请检查 HDMI / NS 亮屏";
  }
  // 实时对话（来自底部对话框采集）
  const dlg = s.dialog || {};
  const cap = document.getElementById("dlgCap");
  if (cap) {
    const txt = String(dlg.text || "").replace(/\n/g, "  /  ").trim();
    cap.hidden = !txt;
    if (txt) {
      document.getElementById("dlgText").textContent = txt.slice(0, 70);
      document.getElementById("dlgMeta").textContent =
        `${dlg.t || ""} · ${dlg.style === "dark" ? "黑底" : "白底"}${dlg.dt ? " · +" + dlg.dt + "s" : ""}`;
    }
  }
  const lastSee = [...(S.logs || [])].reverse().find((r) => /see/i.test(r.level));
  if (e.running && lastSee) {
    $("#hudJudge").textContent = "识别：" + String(lastSee.message).slice(0, 36);
  }
  const ocrPeek = document.getElementById("ocrPeek");
  if (ocrPeek) {
    const txt = typeof e.ocr_text === "string" ? e.ocr_text
      : typeof e.last_see === "string" ? e.last_see
      : (lastSee && lastSee.message ? String(lastSee.message) : "");
    const clean = txt.replace(/\s+/g, " ").trim();
    ocrPeek.textContent = clean.slice(0, 90) || "—";
    // 0.4.15-v2.1：没识别到内容时整条折叠，有内容才展开
    const box = ocrPeek.closest(".ocrpeek");
    if (box) box.classList.toggle("empty", !clean);
  }
  $("#hudTime").textContent = fmtDur(e.elapsed || 0);
  const stageTime = document.getElementById("stageTime");
  if (stageTime) stageTime.textContent = fmtDur(e.stage_elapsed || 0);
  const heroState = document.getElementById("heroState");
  if (heroState) heroState.textContent = S.observing ? "观察中" : (e.running
    ? (e.finish_requested ? "结束停止中" : (e.paused ? "保护暂歇中" : (e.state || "运行中"))) : "空闲");
  const heroChips = document.querySelector("#page-run .rh-chips");
  if (heroChips) heroChips.classList.toggle("idle", !e.running && !S.observing);
  const rhLive = document.getElementById("rhLive");
  if (rhLive) {
    const live = !!e.running || !!S.observing;
    rhLive.hidden = !live;
    rhLive.classList.toggle("paused", !!(e.running && e.paused));
    const lt = document.getElementById("rhLiveText");
    const ls = document.getElementById("rhLiveSub");
    if (lt) lt.textContent = S.observing ? "观察中" : (e.finish_requested ? "结束停止中" : (e.paused ? "保护暂歇中" : "运行中"));
    if (ls) ls.textContent = `${e.phase || e.state || ""}${e.running ? " · 第 " + ((e.trips || 0) + 1) + " 趟" : ""}`;
    const hero = document.querySelector(".runhero");
    if (hero) hero.classList.toggle("running", !!e.running && !e.paused);
  }
  const heroJudge = document.getElementById("heroJudge");
  if (heroJudge) {
    const top = Object.entries(e.scores || {})[0];
    heroJudge.textContent = top ? `判据：${top[0]} ${Math.round(top[1])} 分`
      : (e.last_action ? `上一步：${e.last_action}` : "—");
  }
  renderMini(s, e);
  renderMiniPage(s, e);
  $("#liveText").textContent = S.observing ? "观察中"
    : (booting() ? "连接中…"
      : (e.running ? (e.finish_requested ? "结束停止中" : (e.paused ? "保护暂歇" : "运行中"))
        : ((s.capture || {}).signal ? "待机" : ((s.capture || {}).running ? "黑帧" : "无画面"))));

  renderSteps(document.getElementById("prog"), e.stage_step);

  // 0.4.15-v2：整数统计用滚动数字；本趟用时是秒表，保持直接刷新
  tweenNum($("#statRuns"), st.runs ?? 0, String);
  tweenNum($("#statShiny"), st.shinies ?? 0, String);
  const statBoss = document.getElementById("statBoss");
  if (statBoss) tweenNum(statBoss, st.boss_shinies ?? 0, String);
  $("#statAvg").textContent = st.avg ? String(st.avg) : "—";
  const statSub = document.getElementById("statSub");
  if (statSub) {
    statSub.textContent = `本次已经跑了 ${st.session ?? 0} 趟 · 之前 ${st.before ?? 0} 趟`
      + (st.boss_shinies ? ` · 神兽已闪 ${st.boss_shinies} 次` : "");
  }
  const extra = document.getElementById("statExtra");
  if (extra) {
    const en = (S.state && S.state.engine) || {};
    extra.textContent = `本次成功 ${en.session_wins ?? 0} · 失败 ${en.session_fails ?? 0} · 重开 ${en.session_recoveries ?? 0}`;
  }
  const en = (S.state && S.state.engine) || {};
  const outWins = document.getElementById("outWins");
  const outFails = document.getElementById("outFails");
  const outRecoveries = document.getElementById("outRecoveries");
  if (outWins) tweenNum(outWins, en.session_wins ?? 0, String);
  if (outFails) tweenNum(outFails, en.session_fails ?? 0, String);
  if (outRecoveries) tweenNum(outRecoveries, en.session_recoveries ?? 0, String);

  const btn = $("#btnPrimary"), second = $("#btnSecondary");
  btn.disabled = false;
  btn.title = "";
  btn.classList.toggle("is-finishing", !!e.running && !e.finish_requested && !S.observing);
  btn.classList.remove("is-pause", "is-resume");
  const runLamp = $("#runLamp");
  if (runLamp) runLamp.hidden = !(e.running && !e.paused);
  const runHint = $("#runActionsHint");
  if (runHint) {
    runHint.textContent = e.running
      ? (e.finish_requested ? "结束停止中 · 本趟收尾后不再开下一趟"
        : (e.paused ? "负载保护暂歇 · 可点结束停止安排收尾" : "结束停止 = 本趟结算回洞口后再停"))
      : (ready.cap && ready.pad && ready.plan && ready.lanAuth ? "就绪"
        : (!ready.lanAuth ? "本地局域网开房权限未放行" : "未就绪"));
    runHint.hidden = !runHint.textContent;
  }
  if (S.observing) {
    btn.textContent = "观察中";
    btn.disabled = true;
    btn.title = "观察模式下不发按键，点「停止观察」退出";
    second.textContent = "停止观察";
    second.hidden = false;
  } else if (e.running) {
    const finishing = !!e.finish_requested;
    btn.textContent = finishing ? "结束停止中…" : "结束停止";
    btn.disabled = finishing;
    btn.title = finishing
      ? "正在完成当前这趟：检查闪光、结算并回到洞口后停止"
      : "结束停止：完成当前这趟（检查闪光、结算并回到洞口）后停止，不再开始下一趟；要立刻停请点「立即停止」";
    second.textContent = "立即停止";
    second.hidden = false;
  } else {
    btn.textContent = "开始刷";
    const missing = [
      !ready.cap && "采集卡没画面",
      !ready.pad && "手柄没连",
      !ready.plan && "还没选方案",
      !ready.lanAuth && "本地局域网开房权限未放行",
    ].filter(Boolean);
    btn.disabled = missing.length > 0;
    btn.title = missing.length ? "还需要：" + missing.join("、") : "开始（空格键也可以）";
    second.textContent = "仅观察";
    second.hidden = false;
  }
  $("#btnNextStep").disabled = !(e.running && e.single_step);

  // V2 运行页：这一趟摘要 + 当前宝可梦卡
  const ts = document.getElementById("tripSummary");
  if (ts) {
    if (e.running) {
      ts.textContent = `${e.phase || "推进中"}`
        + (e.stage_step != null ? ` · 第 ${Number(e.stage_step) + 1}/5 段` : "");
    } else if (st.runs) {
      ts.textContent = `已跑 ${st.runs} 趟 · 中途停下可点「继续刷」接上`;
    } else {
      ts.textContent = mon ? `${mon.name} 已就绪，点「开始刷」` : "选好宝可梦后开始";
    }
  }
  const cma = document.getElementById("curMonAv");
  const cmn = document.getElementById("curMonName");
  const cmm = document.getElementById("curMonMeta");
  if (cma) {
    const t = TYPES[(mon || {}).species] || [];
    cma.style.cssText = tileStyle(t);
    cma.innerHTML = mon ? spriteImg(mon.species, mon.name[0]) : "?";
  }
  if (cmn) cmn.textContent = mon ? mon.name : "未选宝可梦";
  if (cmm) cmm.textContent = mon
    ? `#${mon.species}${String(mon.seed || "").trim() ? " · 已配 seed" : " · 未配 seed"}`
    : "点这里去挑一只";
  const art = document.getElementById("curMonArt");
  if (art) {
    if (mon) {
      art.src = `/api/sprite/${mon.species}.png${S.spriteVersion ? "?v=" + S.spriteVersion : ""}`;
      art.alt = mon.name || "";
      art.style.display = "";
      art.classList.toggle("px", S.spriteStyle === "pixel");
    } else {
      art.removeAttribute("src");
      art.alt = "";
      art.style.display = "none";
    }
  }

  const runCard = document.querySelector(".progcard");
  if (runCard) runCard.classList.toggle("live", !!e.running && !e.paused);
  // 必须放在主开始按钮 disabled 状态更新之后，悬浮窗“开始”才能与主界面同步就绪。
  renderFloat(s, e);
  renderTimeline(e);
  const sumTime = document.getElementById("sumTime");
  if (sumTime) sumTime.textContent = fmtDur(e.stage_elapsed || 0);
}

function renderTimeline(e) {
  const box = document.getElementById("runTimeline");
  if (!box) return;
  const recent = (S.logs || []).slice(-8);
  const sig = recent.map((r) => `${r.id}:${r.level}:${r.message}`).join("|") + "|" + (e && (e.detail || e.phase || "")) + "|" + (e && e.running ? 1 : 0);
  if (S._timelineSig === sig) return;
  S._timelineSig = sig;
  const rows = recent.length
    ? recent.map((r, i) => ({
        cls: i === recent.length - 1 ? "current" : "done",
        title: friendlyLog(r.message) || r.message,
        meta: r.time || "",
        tag: i === recent.length - 1 ? "当前" : "完成",
      }))
    : [
        { cls: "done", title: "未开始", meta: "—", tag: "待机" },
        { cls: "wait", title: "开始后这里会显示已完成操作", meta: "—", tag: "等待" },
      ];
  const current = e && (e.detail || e.phase);
  if (current && rows.length && rows[rows.length - 1].title !== current) {
    rows[rows.length - 1] = { cls: e.running ? "current" : "wait", title: current, meta: e.last_action || "进行中", tag: e.running ? "当前" : "等待" };
  }
  box.innerHTML = `<div class="rt-head"><span>本段动作</span><span>${e && e.running ? "自动推进" : "待机"}</span></div>` +
    rows.map((r) => `<div class="rt-row ${r.cls}"><i></i><div><b>${esc(r.title)}</b><span>${esc(r.meta)}</span></div><em>${esc(r.tag)}</em></div>`).join("");
}

function renderFeed() {
  const rows = S.logs.slice(-24);
  const ul = $("#feed");
  // 用户正在往上翻看时不要强行拉到底；只有本来就在底部才跟随最新
  const nearBottom = ul.scrollTop + ul.clientHeight >= ul.scrollHeight - 24;
  $("#feedCount").textContent = `最近 ${S.logs.length} 条`;
  ul.innerHTML = rows.map((r) => {
    const lv = /error/i.test(r.level) ? "bad" : (/warn/i.test(r.level) ? "warn" : (/ok/i.test(r.level) ? "ok" : ""));
    const cls = lv === "bad" ? "error" : lv;
    const msg = friendlyLog(r.message);
    if (!msg) return "";
    return `<li><i class="${lv === "ok" ? "ok" : ""}"></i><span class="${cls}">${esc(msg)}</span><em>${esc(r.time)}</em></li>`;
  }).join("");
  if (nearBottom) ul.scrollTop = ul.scrollHeight;
}

/* 主按钮：开始 / 结束停止（当前这一趟查闪、结算、回洞口后停止） */
/* 继续刷：用户选大概进度，程序自动识别当前画面后接上 */
const btnResume = document.getElementById("btnResume");
if (btnResume) {
  btnResume.addEventListener("click", async () => {
        const e = (S.state && S.state.engine) || {};
        if (e.running) { toast("任务在跑，先停止再继续", true); return; }
        if (!activeProfile()) { toast("先去「宝可梦」页选一只", true); go("plan"); return; }
        if (!readiness(S.state || {}).lanAuth) {
          toast("本地局域网开房权限未放行：先到设置里点「申请授权」", true);
          return;
        }
        const w = (($("#resumeWave") || {}).value) || "";
    if (!w) { toast("先在左边选一下大概进度（第几波）", true); return; }
    if (btnResume.dataset.busy === "1") return;
    const old = btnResume.textContent;
    btnResume.dataset.busy = "1"; btnResume.disabled = true; btnResume.textContent = "接上中…";
    try {
      await apiOk("engine_start", [S.currentId, false, S.singleStep, w]);
      const cn = { "1": "一", "2": "二", "3": "三" }[String(w)] || String(w);
      toast(`已从「${w === "final" ? "阶段四（结算前）" : "阶段" + cn}」继续：先识别当前画面…`);
    } catch (err) { toast("继续失败：" + err.message, true); }
    finally { delete btnResume.dataset.busy; btnResume.disabled = false; btnResume.textContent = old; }
    refreshState().catch(() => {});
  });
}

$("#btnPrimary").addEventListener("click", async () => {
  const e = (S.state && S.state.engine) || {};
  if (S.observing) return;
  if (e.running && e.finish_requested) return;
  const btn = $("#btnPrimary");
  if (btn.dataset.busy === "1") return;
  const old = btn.textContent;
  btn.dataset.busy = "1";
  btn.disabled = true;
  btn.textContent = e.running ? "正在安排结束…" : "启动中…";
  try {
    if (e.running) {
      await apiOk("engine_finish");
      toast("已设为结束停止：跑完当前这趟、检查闪光并结算回洞口后停止，不再开始下一趟");
    } else {
      if (!activeProfile()) { toast("先去「宝可梦」页选一只", true); go("plan"); return; }
      await apiOk("engine_start", [S.currentId, false, S.singleStep, ""]);
      toast("已开始，正在进洞…");
    }
  } catch (err) { toast("操作失败：" + err.message, true); }
  finally { delete btn.dataset.busy; btn.disabled = false; btn.textContent = old; }
  refreshState();
});

$("#btnSecondary").addEventListener("click", async () => {
  if (S.observing) { setObserve(false); return; }
  const e = (S.state && S.state.engine) || {};
  if (e.running) {
    const btn = $("#btnSecondary");
    if (btn.dataset.busy === "1") return;
    const old = btn.textContent;
    btn.dataset.busy = "1";
    btn.disabled = true;
    btn.textContent = "立即停止中…";
    try { await apiOk("engine_stop"); toast("已立即停止"); }
    catch (err) { toast("立即停止失败：" + err.message, true); }
    finally { delete btn.dataset.busy; btn.disabled = false; btn.textContent = old; }
    refreshState();
    return;
  }
  setObserve(true);
});

function setObserve(on) {
  if (on) {
    const e = (S.state && S.state.engine) || {};
    if (e.running) { toast("状态机在跑，先停止再观察", true); return; }
    S.observing = true;
    S.obsData = { label: "观察中", why: "", next: "等待判页…" };
    renderRun(S.state || {});
    toast("观察模式：不发任何按键，你手动玩");
    pollObserve();
  } else {
    S.observing = false;
    S.obsData = null;
    renderRun(S.state || {});
  }
}

function renderObserve(o) {
  $("#hudState").textContent = o.label || "观察中";
  $("#hudJudge").textContent = o.why ? "依据：" + o.why : "仅识别画面，不会自动按键";
  $("#nextText").textContent = o.next || "—";
  $("#nextWhy").textContent = o.cached ? "画面没变 · 沿用上次判断" : (o.ms ? `识别耗时 ${o.ms}ms` : "");
}

/* ---------------- 公开路线库（只读下载） ---------------- */
S.routeItems = [];
S.routeSel = new Set();
S.routeCurrent = "";
S.routeSpecies = "";
S.routeCache = {};

let _routeCloseTimer = 0;
async function openRouteLib() {
  const modal = document.getElementById("routeLib");
  if (!modal) return;
  clearTimeout(_routeCloseTimer);
  modal.classList.remove("closing");
  modal.hidden = false;
  requestAnimationFrame(() => modal.classList.add("show"));
  await loadProfiles();
  await refreshRouteLib();
}

function closeRouteLib() {
  const modal = document.getElementById("routeLib");
  if (!modal || modal.hidden) return;
  modal.classList.remove("show");
  modal.classList.add("closing");
  _routeCloseTimer = setTimeout(() => {
    modal.hidden = true;
    modal.classList.remove("closing");
  }, 180);
}

async function refreshRouteLib() {
  const status = document.getElementById("routeStatus");
  const list = document.getElementById("routeList");
  if (status) status.textContent = "正在读取路线库…";
  if (list) list.innerHTML = "";
  S.routeItems = [];
  S.routeSel.clear();
  S.routeCache = {};
  S.routeCurrent = "";
  renderRouteDetail(null);
  try {
    const r = await api("routes_index");
    S.routeItems = r.routes || [];
    if (status) status.textContent = r.routes && r.routes.length
      ? `共 ${r.routes.length} 条路线` : "路线库暂时为空";
    const allBtn = document.getElementById("btnRouteAll");
    if (allBtn) allBtn.disabled = !(r.routes && r.routes.length);
  } catch (e) {
    if (status) status.textContent = "读取失败：" + e.message;
  }
  renderRouteList();
  renderRouteSpeciesPanel();
  renderRouteSel();
}

function routeItemHTML(x) {
  const imported = (S.profiles || []).some((p) => p.route_id && p.route_id === x.id);
  return `<div class="route-item${S.routeCurrent === x.id ? " on" : ""}${imported ? " imported" : ""}" data-rid="${esc(x.id)}">
      <input type="checkbox" data-rid="${esc(x.id)}" ${S.routeSel.has(x.id) ? "checked" : ""}>
      <div class="ri-main">
        <b>${esc(x.boss || x.name)}${imported ? '<i class="ri-done">已导入</i>' : ""}</b>
        <span>${esc(x.name)}${x.author ? " · " + esc(x.author) : ""}</span>
        <div class="ri-seed">seed ${esc(x.seed || "—")}</div>
      </div>
    </div>`;
}

function renderRouteList() {
  const list = document.getElementById("routeList");
  if (!list) return;
  const by = new Map();
  for (const x of S.routeItems || []) {
    const sp = Number(x.species) || 0;
    if (!by.has(sp)) by.set(sp, []);
    by.get(sp).push(x);
  }
  const species = new Map();
  for (const p of S.profiles || []) {
    const sp = Number(p.species) || 0;
    if (!sp) continue;
    if (!species.has(sp)) species.set(sp, { name: p.name || ("#" + sp), mark: false });
    if (String(p.shiny_mark || "").trim()) species.get(sp).mark = true;
  }
  for (const sp of by.keys()) {
    if (sp && !species.has(sp)) species.set(sp, { name: (by.get(sp)[0].boss || ("#" + sp)), mark: false });
  }
  if (!S.routeSpecies || !species.has(Number(S.routeSpecies))) {
    const firstWith = [...species.keys()].find((sp) => (by.get(sp) || []).length);
    S.routeSpecies = String(firstWith || [...species.keys()][0] || "");
  }
  if (!species.size) {
    list.innerHTML = `<div class="route-empty">路线库暂时为空。<br>没有可显示的宝可梦。</div>`;
    return;
  }
  const rows = [...species.entries()].sort((a, b) => a[0] - b[0]);
  list.innerHTML = rows.map(([sp, info]) => {
    const routes = by.get(sp) || [];
    const open = String(sp) === String(S.routeSpecies);
    return `<button type="button" class="route-mon route-tile${open ? " on" : ""}${info.mark ? " is-shiny" : ""}" data-rsp="${sp}">
        <span class="rm-av">${spriteImg(sp, String(info.name || sp).slice(0, 1))}</span>
        <b class="rm-name">${esc(info.name)}</b>
        <i class="rm-count">${routes.length} 条路线</i>
        ${info.mark ? '<span class="rm-star">★</span>' : ""}
      </button>`;
  }).join("");
}

function renderRouteSpeciesPanel() {
  const box = document.getElementById("routeDetail");
  if (!box) return;
  const sp = Number(S.routeSpecies) || 0;
  const rows = (S.routeItems || []).filter((x) => Number(x.species) === sp);
  const name = (rows[0] && (rows[0].boss || rows[0].name)) ||
    ((S.profiles || []).find((p) => Number(p.species) === sp) || {}).name || ("#" + sp);
  box.innerHTML = `<div class="route-species-panel">
      <div class="route-pick-head">
        <div><b>${esc(name)}</b><span>#${sp} · 选择一条查看详情</span></div>
        <i>${rows.length} 条</i>
      </div>
      ${rows.length ? `<div class="route-pick-list">${rows.map(routeItemHTML).join("")}</div>`
        : `<div class="route-empty">这只宝可梦暂无路线。<br><small>后续上传后会出现在这里。</small></div>`}
      <div id="routeDetailBody" class="route-detail-body"></div>
    </div>`;
  renderRouteDetail(null);
}

function renderRouteSel() {
  const el = document.getElementById("routeSel");
  const btn = document.getElementById("btnRouteImport");
  if (el) el.textContent = `${S.routeSel.size} 条已选`;
  if (btn) btn.disabled = !S.routeSel.size;
}

function renderRouteDetail(data) {
  const box = document.getElementById("routeDetailBody") || document.getElementById("routeDetail");
  if (!box) return;
  if (!data) {
    box.innerHTML = `<div class="route-empty">点上面的路线查看详细配置<br><small>下载只合并路线，不覆盖你的 profiles.json</small></div>`;
    return;
  }
  const raw = Array.isArray(data.routes) ? data.routes : [data];
  const route = raw[0] || {};
  const running = !!((S.state || {}).engine || {}).running;
  const nodes = Array.isArray(route.nodes) ? route.nodes : [];
  const nodeHtml = nodes.map((n, i) => `
    <div class="route-node"><b>阶段${i + 1}</b>
      选路 ${Number(n.route) || 1} · 招式 ${Number(n.move) || 1} · ${n.dynamax ? "极巨" : "不极巨"} · ${n.capture === "ball" ? "捕捉" : "不抓"}
    </div>`).join("") || `<div class="route-node">没有阶段数据</div>`;
  box.innerHTML = `
    <div class="route-top">
      <h3>${esc(route.name || "路线")}</h3>
    <div class="route-actions">
      <button class="cta sm" type="button" data-route-do="use"${running ? " disabled" : ""}>下载并设为目标</button>
      <button class="sub sm" type="button" data-route-do="get">仅下载</button>
    </div>
    </div>
    <div class="route-kv">
      <span>宝可梦</span><b>#${esc(route.species || "—")} ${esc(route.name || "")}</b>
      <span>seed</span><b>${esc(route.seed || "随 机")}</b>
      <span>初始租借</span><b>第 ${Number(route.rental) || 1} 只</b>
      <span>作者</span><b>${esc(route.author || "—")}</b>
    </div>
    <h4>三阶段路线</h4>
    <div class="route-nodes">${nodeHtml}</div>
    ${route.notes ? `<h4>备注</h4><div class="route-node">${esc(route.notes)}</div>` : ""}
    <h4>导入说明</h4>
    <div class="route-node">导入后会作为新的预设加入，不会覆盖现有 seed/路线和统计；导入前会自动备份 profiles.json。「下载并设为目标」会直接把它选为下一次开始刷的方案，不需要再手动调试。任务运行中不能切换目标，只能「仅下载」，停止后再到预设里选用。</div>`;
}

// 单条路线一键下载：useCurrent=true 时导入后直接设为当前目标
async function importRoutesByIds(ids, useCurrent) {
  const items = (S.routeItems || []).filter((x) => ids.includes(x.id));
  if (!items.length) return;
  if (useCurrent && ((S.state || {}).engine || {}).running) {
    toast("任务正在运行，不能切换目标；请先停止，或使用「仅下载」", true);
    return;
  }
  const before = new Set((S.profiles || []).map((p) => p.id));
  const btns = $$(".route-actions button");
  btns.forEach((b) => { b.disabled = true; });
  const all = [];
  for (const item of items) {
    try {
      let data = S.routeCache[item.file];
      if (!data) {
        const r = await api("routes_fetch", [item.file]);
        data = r.route;
        S.routeCache[item.file] = data;
      }
      all.push(...(Array.isArray(data.routes) ? data.routes : [data]));
    } catch (e) {
      toast(`读取 ${item.name} 失败：${e.message}`, true);
    }
  }
  if (!all.length) { btns.forEach((b) => { b.disabled = false; }); return; }
  try {
    const r = await api("routes_import", [all]);
    await loadProfiles(true);
    const fresh = (S.profiles || []).filter((p) => !before.has(p.id));
    const added = Number(r.added ?? 0);
    if (useCurrent && fresh.length) {
      closeRouteLib();
      const picked = pickProfile(fresh[0].id);
      if (picked === false) {
        toast(`已下载并导入 ${added} 条路线，但当前在运行，未切换目标；停止后可在预设里选用`, true);
      } else {
        toast(`已下载 ${added} 条路线并设为目标：${fresh[0].name}`);
      }
    } else {
      toast(`已导入 ${added} 条路线，可在预设里查看`);
      closeRouteLib();
    }
  } catch (e) {
    toast("导入路线失败：" + e.message, true);
  } finally {
    btns.forEach((b) => { b.disabled = false; });
  }
}

async function previewRoute(item) {
  if (!item) return;
  S.routeCurrent = item.id;
  renderRouteList();
  renderRouteSpeciesPanel();
  const box = document.getElementById("routeDetailBody");
  if (box) box.innerHTML = `<div class="route-empty">正在读取路线详情…</div>`;
  try {
    let data = S.routeCache[item.file];
    if (!data) {
      const r = await api("routes_fetch", [item.file]);
      data = r.route;
      S.routeCache[item.file] = data;
    }
    renderRouteDetail(data);
  } catch (e) {
    if (box) box.innerHTML = `<div class="route-empty">读取失败：${esc(e.message)}</div>`;
  }
}

async function importSelectedRoutes() {
  const items = S.routeItems.filter((x) => S.routeSel.has(x.id));
  if (!items.length) return;
  if (!await askConfirm("导入路线", `将导入 ${items.length} 条路线作为新预设。\n不会覆盖现有 seed/路线，导入前会备份 profiles.json。继续吗？`, "导入", "取消")) return;
  const all = [];
  for (const item of items) {
    try {
      let data = S.routeCache[item.file];
      if (!data) {
        const r = await api("routes_fetch", [item.file]);
        data = r.route;
        S.routeCache[item.file] = data;
      }
      all.push(...(Array.isArray(data.routes) ? data.routes : [data]));
    } catch (e) {
      toast(`读取 ${item.name} 失败：${e.message}`, true);
    }
  }
  if (!all.length) return;
  try {
    const r = await api("routes_import", [all]);
    toast(`已导入 ${r.added ?? all.length} 条路线，可在预设里查看`);
    closeRouteLib();
    await loadProfiles(true);
  } catch (e) {
    toast("导入路线失败：" + e.message, true);
  }
}

async function downloadAllRoutes() {
  const n = (S.routeItems || []).length;
  if (!n) { toast("路线库为空", true); return; }
  if (!await askConfirm("下载全部路线", `下载全部 ${n} 条路线，并作为新预设导入？\n会先备份 profiles.json，不覆盖现有方案。`, "下载并导入", "取消")) return;
  const btn = document.getElementById("btnRouteAll");
  const old = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.dataset.busy = "1"; btn.textContent = "下载中…"; }
  try {
    const r = await api("routes_download_all");
    if (!r || r.ok === false) throw new Error((r && r.error) || "下载失败");
    toast(`已下载 ${r.downloaded ?? n} 条，导入 ${r.added ?? 0} 条路线`);
    if (r.warnings && r.warnings.length) toast("部分路线失败：" + r.warnings[0], true);
    closeRouteLib();
    await loadProfiles(true);
  } catch (e) {
    toast("一键下载失败：" + e.message, true);
  } finally {
    if (btn) { delete btn.dataset.busy; btn.disabled = false; btn.textContent = old; }
  }
}

function bindRouteLib() {
  const btn = document.getElementById("btnRouteLib");
  if (btn) btn.addEventListener("click", () => openRouteLib().catch((e) => toast(e.message, true)));
  const close = document.getElementById("btnRouteClose");
  if (close) close.addEventListener("click", closeRouteLib);
  const refresh = document.getElementById("btnRouteRefresh");
  if (refresh) refresh.addEventListener("click", () => refreshRouteLib().catch((e) => toast(e.message, true)));
  const modal = document.getElementById("routeLib");
  if (modal) modal.addEventListener("click", (ev) => { if (ev.target === modal) closeRouteLib(); });
  const list = document.getElementById("routeList");
  if (list) list.addEventListener("click", (ev) => {
    const mon = ev.target.closest(".route-mon");
    if (mon) {
      S.routeSpecies = String(mon.dataset.rsp || "");
      S.routeCurrent = "";
      renderRouteList();
      renderRouteSpeciesPanel();
      return;
    }
    const check = ev.target.closest("input[type=checkbox]");
    if (check) {
      const id = check.dataset.rid;
      if (check.checked) S.routeSel.add(id); else S.routeSel.delete(id);
      renderRouteSel();
      return;
    }
    const item = ev.target.closest(".route-item");
    if (item) previewRoute(S.routeItems.find((x) => x.id === item.dataset.rid)).catch(() => {});
  });
  const detail = document.getElementById("routeDetail");
  if (detail) detail.addEventListener("click", (ev) => {
    const act = ev.target.closest("[data-route-do]");
    if (act) {
      importRoutesByIds([S.routeCurrent], act.dataset.routeDo === "use").catch((e) => toast(e.message, true));
      return;
    }
    const check = ev.target.closest("input[type=checkbox]");
    if (check) {
      const id = check.dataset.rid;
      if (check.checked) S.routeSel.add(id); else S.routeSel.delete(id);
      renderRouteSel();
      return;
    }
    const item = ev.target.closest(".route-item");
    if (item) previewRoute(S.routeItems.find((x) => x.id === item.dataset.rid)).catch(() => {});
  });
  const imp = document.getElementById("btnRouteImport");
  if (imp) imp.addEventListener("click", () => importSelectedRoutes().catch((e) => toast(e.message, true)));
  const all = document.getElementById("btnRouteAll");
  if (all) all.addEventListener("click", () => downloadAllRoutes().catch((e) => toast(e.message, true)));
}

/* ---------------- 宝可梦页 ---------------- */
let _profilesSig = "";
async function loadProfiles(force) {
  try {
    const r = await api("profiles");
    const sig = (r.profiles || []).map((p) => `${p.id}:${p.updated}`).join("|");
    S.species = r.species || S.species;
    if (!force && sig === _profilesSig) return;
    _profilesSig = sig;
    S.profiles = r.profiles || [];
    if (!activeProfile() && S.profiles.length) {
      S.currentId = S.profiles[0].id;
      localStorage.setItem("gd_active", S.currentId);
    }
    renderMons();
    renderHome();
    // 运行中每完成一趟都会更新该预设的 stats；编辑副本只同步统计，不能覆盖未保存的配置。
    if (S.current) {
      const live = S.profiles.find((p) => p.id === S.current.id);
      if (live) {
        for (const k of ["stats", "preset_stats", "updated"]) {
          if (live[k] !== undefined) S.current[k] = JSON.parse(JSON.stringify(live[k]));
        }
      }
    }
    renderPresets();
    if (!S.dirty) renderPlan();
  } catch (err) { /* ignore */ }
}

function loadProfilesIfNeeded() {
  if (!S.profiles.length) loadProfiles(true);
}

/* ---------------- 主页（只读统计，不改后端） ---------------- */
function homeSpeciesProfiles() {
  const map = new Map();
  (S.profiles || []).forEach((p) => {
    if (!p || p.species == null) return;
    const k = String(p.species);
    const old = map.get(k);
    if (!old || p.id === S.currentId) map.set(k, p);
  });
  return [...map.values()].sort((a, b) => {
    const am = String(a.shiny_mark || "").trim() ? 1 : 0;
    const bm = String(b.shiny_mark || "").trim() ? 1 : 0;
    if (am !== bm) return am - bm;
    return (Number((b.stats || {}).runs) || 0) - (Number((a.stats || {}).runs) || 0);
  });
}

function homeSummary() {
  const ps = S.profiles || [];
  const seen = new Map();
  ps.forEach((p) => {
    const k = String(p.species);
    if (seen.has(k)) return;
    const st = p.stats || {};
    seen.set(k, {
      runs: Number(st.runs) || 0,
      shinies: Number(st.shinies) || 0,
      boss: Number(st.boss_shinies) || 0,
      wins: Number(st.wins) || 0,
      fails: Number(st.fails) || 0,
      recoveries: Number(st.recoveries) || 0,
      marked: !!String(p.shiny_mark || "").trim(),
    });
  });
  let runs = 0, normal = 0, boss = 0, marked = 0, wins = 0, fails = 0, recoveries = 0;
  seen.forEach((v) => {
    runs += Number(v.runs) || 0;
    normal += Number(v.shinies) || 0;
    boss += Number(v.boss) || 0;
    wins += Number(v.wins) || 0;
    fails += Number(v.fails) || 0;
    recoveries += Number(v.recoveries) || 0;
    if (v.marked) marked++;
  });
  const species = seen.size || 47;
  return { runs, normal, boss, marked, species, wins, fails, recoveries, total: normal + boss };
}

/* 0.4.15-v2 数字滚动：只在数值真的变化时做 0.7 秒缓动，避免每次刷新都闪一遍。 */
function tweenNum(el, to, fmt) {
  if (!el) return;
  to = Number(to) || 0;
  const f = fmt || ((n) => String(n));
  const from = Number(el.dataset.v || 0);
  el.dataset.v = to;
  if (from === to || !el.animate) { el.textContent = f(to); return; }
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) { el.textContent = f(to); return; }
  const t0 = performance.now(), dur = 720;
  cancelAnimationFrame(el._tw);
  const tick = (t) => {
    const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
    el.textContent = f(Math.round(from + (to - from) * e));
    if (p < 1) el._tw = requestAnimationFrame(tick);
  };
  el._tw = requestAnimationFrame(tick);
}

/* 历史记录里没有逐趟用时：优先用后端给的 run_ledger.json 实测速率（S.state.trip_seconds_est），
   拿不到时退回旧的 601 秒中位数估值；页面始终标注“估算”。 */
const TRIP_SECONDS_EST = 601;

/* 0.4.15-v3：把引擎里的阶段名翻成普通用户能看懂的话（只改显示，不改任何判断逻辑） */
function friendlyPhase(p) {
  if (!p) return "";
  const s = String(p).replace(/\s+/g, "");
  const map = { "前置准备": "进洞准备", "最终段": "结算", "阶段1": "阶段一", "阶段2": "阶段二", "阶段3": "阶段三" };
  const cn = { "1": "一", "2": "二", "3": "三", "4": "四" };
  return map[s] || s.replace(/阶段(\d+)/g, (m, d) => "阶段" + (cn[String(d)] || String(d)));
}

/* 文字变化时做一次很轻的“上浮淡入”，不变化就不动（运行页每秒都在刷新） */
function swapText(el, text) {
  if (!el) return;
  text = String(text ?? "");
  if (el.textContent === text) return;
  el.textContent = text;
  if (!el.animate || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  el.animate([{ opacity: 0, transform: "translateY(4px)" }, { opacity: 1, transform: "none" }],
    { duration: 240, easing: "cubic-bezier(.22,1,.36,1)" });
}

function renderHome() {
  const page = document.getElementById("page-home");
  if (!page || !page.classList.contains("on")) return;
  const sum = homeSummary();
  const mon = activeProfile();
  const e = (S.state && S.state.engine) || {};
  const st = (S.state && S.state.stats) || {};
  const set = (id, value) => {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  };
  const nf = (n) => n.toLocaleString("zh-CN");
  tweenNum(document.getElementById("homeRuns"), sum.runs, nf);
  tweenNum(document.getElementById("homeTotal"), sum.total, nf);
  tweenNum(document.getElementById("homeBoss"), sum.boss, nf);
  tweenNum(document.getElementById("homeWins"), sum.wins, nf);
  tweenNum(document.getElementById("homeFails"), sum.fails, nf);
  tweenNum(document.getElementById("homeMarked"), sum.marked, String);
  set("homeNormal", sum.normal);
  set("homeSpecies", `/${sum.species}`);
  set("homeProgress", `${sum.marked} / ${sum.species}`);
  // 闪光：总数 + 拆分；神兽闪光下面标“平均多少趟出一次”
  set("homeTotalNote", `普通 ${sum.normal} · 神兽 ${sum.boss}`);
  set("homeAvg", sum.boss ? `平均 ${(sum.runs / sum.boss).toFixed(1)} 趟一次` : "还没出过神兽闪");
  // 成功 / 失败 / 重开
  const decided = sum.wins + sum.fails;
  set("homeWinRate", decided ? `成功率 ${Math.round(sum.wins / decided * 100)}%` : "还没有结算记录");
  set("homeRecover", `重开 ${sum.recoveries}`);
  // 总用时：按每趟平均用时估算（优先后端账本速率），标注“估算”
  const tripSec = Number(S.state && S.state.trip_seconds_est) || TRIP_SECONDS_EST;
  const hours = sum.runs * tripSec / 3600;
  const ht = document.getElementById("homeTime");
  if (ht) {
    ht.textContent = hours >= 100 ? Math.round(hours).toLocaleString("zh-CN") : hours.toFixed(1);
    const hn = document.getElementById("homeTimeNote");
    if (hn) hn.textContent = `小时 · 按每趟约 ${Math.round(tripSec / 60)} 分钟估算`;
  }
  const ring = document.getElementById("homeRing");
  if (ring) {
    const deg = sum.species ? Math.max(0, Math.min(360, sum.marked / sum.species * 360)) : 0;
    ring.style.background = `conic-gradient(var(--pink) ${deg}deg, var(--card3) 0)`;
  }

  const recent = document.getElementById("homeRecent");
  if (recent) {
    const shots = (S.shots || []).filter((x) => x && (x.url || x.mon || x.name)).slice(0, 6);
    const fallback = homeSpeciesProfiles().filter((p) => String(p.shiny_mark || "").trim()).slice(0, 6);
    const recentSig = `${S.spriteVersion}|` + (shots.length
      ? shots.map((x) => `${x.url}:${x.mon}:${x.time}`).join("|")
      : fallback.map((p) => `${p.id}:${p.shiny_mark}`).join("|"));
    if (S._homeRecentSig !== recentSig) {
      S._homeRecentSig = recentSig;
    if (shots.length) {
      recent.innerHTML = shots.map((x) => {
        const title = x.mon || x.name || "闪光";
        const media = x.url
          ? `<img src="${encodeURI(x.url)}" alt="" loading="lazy">`
          : `<span class="fallback">${esc(title.slice(0, 1))}</span>`;
        return `<button class="home-shot" type="button" data-url="${x.url ? esc(x.url) : ""}" data-name="${esc(title)}" title="${esc(title)} · ${esc(x.time || "")}">
          <span class="home-shot-art">${media}</span><span class="home-shot-meta"><b>${esc(title)}</b><i>${esc(x.time || "")}</i></span>
        </button>`;
      }).join("");
    } else {
      recent.innerHTML = fallback.length
        ? fallback.map((p) => `<button class="home-shot" type="button" data-id="${esc(p.id)}" data-name="${esc(p.name)}" title="${esc(p.name)}">
            <span class="home-shot-art">${spriteImg(p.species, p.name[0])}</span>
            <span class="home-shot-meta"><b>${esc(p.name)}</b><i>${esc(String(p.shiny_mark || "").slice(0, 10))}</i></span>
          </button>`).join("")
        : `<div class="home-empty">还没有闪光记录，开刷后会显示在这里。</div>`;
    }
    }
  }

  const quick = document.getElementById("homeQuick");
  if (quick) {
    const rows = homeSpeciesProfiles();
    const quickSig = `${S.spriteVersion}|${S.currentId}|` + rows.map((p) => `${p.id}:${(p.stats || {}).runs}:${(p.stats || {}).boss_shinies}:${p.shiny_mark}`).join("|");
    if (S._homeQuickSig !== quickSig) {
      S._homeQuickSig = quickSig;
      quick.innerHTML = rows.length ? rows.map((p) => {
      const pst = p.stats || {};
      const marked = !!String(p.shiny_mark || "").trim();
      const cur = p.id === S.currentId;
      return `<button class="hqitem${marked ? " marked" : ""}${cur ? " cur" : ""}" type="button" data-id="${esc(p.id)}" title="${esc(p.name)}">
        <span class="hq-av">${spriteImg(p.species, p.name[0])}</span>
        <b>${esc(p.name)}</b><span>${Number(pst.runs) || 0} 趟 · 神兽 ${Number(pst.boss_shinies) || 0}</span>
      </button>`;
      }).join("") : `<div class="home-empty">还没有宝可梦配置</div>`;
    }
  }

  const av = document.getElementById("homeMonAv");
  if (av) {
    av.style.cssText = mon ? tileStyle(TYPES[mon.species] || []) : "";
    av.innerHTML = mon ? spriteImg(mon.species, mon.name[0]) : "?";
  }
  set("homeMonName", mon ? mon.name : "未选宝可梦");
  set("homeMonMeta", mon
    ? `#${mon.species}${String(mon.seed || "").trim() ? " · 已有 seed" : " · 未配 seed"}`
    : "先去宝可梦页挑一只");
  const start = document.getElementById("homeStart");
  if (start) {
    if (e.running) {
  start.textContent = e.finish_requested ? "回到运行 · 结束停止中" : (e.paused ? "回到运行 · 保护暂歇中" : "回到运行");
      start.disabled = false;
    } else {
      const ready = readiness(S.state || {});
      start.textContent = "开始刷";
      start.disabled = !mon || !ready.cap || !ready.pad || !ready.lanAuth;
    }
  }
  const note = document.getElementById("homeStartNote");
  if (note) {
    if (e.running) note.textContent = "任务正在运行，回到运行页查看细节";
    else if (!mon) note.textContent = "先去宝可梦页选一只";
    else {
      const ready = readiness(S.state || {});
      note.textContent = !ready.cap ? "采集卡还没画面"
        : (!ready.pad ? "手柄还没连接"
          : (!ready.lanAuth ? "本地局域网开房权限未放行，先到设置里申请授权"
            : "开始后会切到运行页"));
    }
  }
}

/* 主页交互只触发已有动作，不新增后台请求链 */
if ($("#homeQuick")) {
  $("#homeQuick").addEventListener("click", (ev) => {
    const b = ev.target.closest(".hqitem");
    if (!b) return;
    if ((S.state && S.state.engine || {}).running) {
      toast("任务在跑，先停止再切换宝可梦", true);
      return;
    }
    pickProfile(b.dataset.id);
    renderHome();
  });
}
if ($("#homeStart")) {
  $("#homeStart").addEventListener("click", () => {
    const e = (S.state && S.state.engine) || {};
    if (e.running) { go("run"); return; }
    go("run");
    setTimeout(() => { const b = $("#btnPrimary"); if (b) b.click(); }, 80);
  });
}
if ($("#homeAllShots")) $("#homeAllShots").addEventListener("click", () => openShots(""));

// 统一的大图查看：带说明文字和入场动画；Esc / 点击遮罩关闭
function openLightbox(url, caption) {
  const lb = $("#lightbox"), img = $("#lightImg"), cap = $("#lightCap");
  if (!lb || !img || !url) return;
  img.src = url;
  if (cap) cap.textContent = caption || "";
  lb.hidden = false;
}
function closeLightbox() {
  const lb = $("#lightbox");
  if (lb) lb.hidden = true;
}
if ($("#homeGoPlan")) $("#homeGoPlan").addEventListener("click", () => go("plan"));
if ($("#homeRecent")) {
  $("#homeRecent").addEventListener("click", (ev) => {
    const b = ev.target.closest(".home-shot");
    if (!b) return;
    if (b.dataset.url) { openLightbox(b.dataset.url, b.dataset.name || ""); return; }
    if (b.dataset.id) openCfgFor(b.dataset.id);
  });
}

/* 宝可梦页：图鉴墙（图标 + 名字铺满，点卡片进配置抽屉） */
S.monFilter = S.monFilter || "all";

function renderMons(animate = true) {
  const grid = $("#mgrid");
  if (!grid) return;
  grid.classList.toggle("no-anim", !animate);
  const q = ($("#monSearch").value || "").trim().toLowerCase();
  const f = S.monFilter || "all";
  S.profiles.forEach((p) => { if (!p.stats) p.stats = {}; });
  // 同一只宝可梦的多条 profile = 多套预设，图鉴墙只显示一只宝可梦。
  const bySpecies = new Map();
  S.profiles.forEach((p) => {
    const k = String(p.species);
    if (!bySpecies.has(k)) bySpecies.set(k, []);
    bySpecies.get(k).push(p);
  });
  const speciesCount = bySpecies.size;
  $("#monCount").textContent = `${speciesCount} 种 · ${S.profiles.length} 套`;

  const editingId = S.editingId || S.currentId;
  const hasRoute = (p) => !!String(p.route_id || "").trim() || !!String(p.seed || "").trim();
  let cards = [...bySpecies.values()].map((ps) => {
    const rep = ps.find((p) => p.id === editingId) || ps.find((p) => p.id === S.currentId) || ps[0];
    return { ps, rep };
  });
  cards = cards.filter(({ ps, rep }) => !q || String(rep.name).includes(q)
    || String(rep.species).includes(q) || String(rep.en || "").toLowerCase().includes(q));
  if (f === "shiny") cards = cards.filter(({ ps }) => ps.some((p) => !!String(p.shiny_mark || "").trim()));
  if (f === "unshiny") cards = cards.filter(({ ps }) => !ps.some((p) => !!String(p.shiny_mark || "").trim()));
  if (f === "route") cards = cards.filter(({ ps }) => ps.some(hasRoute));
  if (f === "noroute") cards = cards.filter(({ ps }) => !ps.some(hasRoute));

  grid.innerHTML = cards.length
    ? cards.map(({ ps, rep: p }) => {
        const t = TYPES[p.species] || [];
        const st = p.stats || {};
        const sh = Number(st.shinies) || 0;
        const runs = Number(st.runs) || 0;
        const presetN = ps.length;
        const marked = ps.some((x) => !!String(x.shiny_mark || "").trim());
        const isCur = ps.some((x) => x.id === S.currentId);
        const isEdit = ps.some((x) => x.id === editingId);
        const seedOn = ps.some(hasRoute);
        return `<button class="moncard${sh ? " has-shiny" : ""}${marked ? " is-shiny" : ""}${isEdit ? " is-editing" : ""}"
            data-id="${esc(p.id)}" type="button"
            title="${esc(p.name)} · ${runs} 趟 · ${sh} 闪${marked ? ` · 已标记出闪(${esc(p.shiny_mark)})` : ""}${presetN > 1 ? ` · ${presetN} 套预设` : ""}">
          ${marked ? `<span class="mc-mark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2l2.9 6.3 6.9.8-5.1 4.7 1.4 6.8L12 17.3 5.9 20.6l1.4-6.8L2.2 9.1l6.9-.8z"/></svg>已闪</span>` : ""}
          ${isCur ? `<span class="mc-cur">当前</span>` : ""}
          <span class="sprite" style="${tileStyle(t)}">${spriteImg(p.species, p.name[0])}</span>
          <span class="mc-name">${esc(p.name)}</span>
          <span class="mc-stats"><span><b>${runs}</b> 趟</span><span class="sh"><b>${sh}</b> 闪</span>${presetN > 1 ? `<span class="pc">${presetN} 套</span>` : ""}</span>
          <span class="mc-seed${seedOn ? " on" : ""}"></span>
          <span class="mc-acts">
            <span class="mc-pick" data-pick="1" role="button" title="设为当前上阵">${isCur ? "使用中" : "选用"}</span>
            <span class="mc-flag${marked ? " on" : ""}" data-flag="1" role="button" title="${marked ? "取消已闪标记" : "标记为已刷到闪"}">★</span>
          </span>
        </button>`;
      }).join("")
    : `<div class="empty-hint">没有匹配的宝可梦</div>`;
}

if ($("#monSearch")) $("#monSearch").addEventListener("input", renderMons);

if ($("#monFilter")) {
  $("#monFilter").addEventListener("click", (ev) => {
    const b = ev.target.closest("b[data-f]");
    if (!b) return;
    S.monFilter = b.dataset.f;
    $$("#monFilter b").forEach((x) => x.classList.toggle("on", x === b));
    renderMons();
  });
}

if ($("#mgrid")) {
  $("#mgrid").addEventListener("click", (ev) => {
    const card = ev.target.closest(".moncard");
    if (!card) return;
    const id = card.dataset.id;
    // 卡片上的两个小按钮各自独立：选用 = 换当前上阵；★ = 标记已闪
    if (ev.target.closest("[data-pick]")) { pickProfile(id); return; }
    if (ev.target.closest("[data-flag]")) { toggleShinyMark(id); return; }
    // 点卡片本体 = 只打开这一只的配置，不动当前上阵
    openCfgFor(id);
  });
}

/* 打开某只的配置抽屉（不改变当前上阵） */
async function openCfgFor(id) {
  if (S.editingId === id && $("#cfgDrawer") && !$("#cfgDrawer").hidden) {
    renderPlan();
    return;
  }
  if (S.dirty && !await askConfirm("切换宝可梦", "这只的改动还没保存，确定换一只？", "切换", "取消")) return;
  S.editingId = id;
  S.current = null;
  S.dirty = false;
  $$(".moncard").forEach((card) => card.classList.toggle("is-editing", card.dataset.id === id));
  renderPresets();
  renderPlan();
  openCfg();
}

/* 只用这一只上阵（不打开配置） */
function pickProfile(id) {
  const p = S.profiles.find((x) => x.id === id);
  if (!p) return false;
  if ((S.state && S.state.engine || {}).running) {
    toast("任务正在运行，不能切换当前上阵；可以先查看配置，停止后再点「选用」", true);
    return false;
  }
  if (S.currentId === id) { toast(`${p.name} 已经是当前上阵`); return true; }
  S.currentId = id;
  try { localStorage.setItem("gd_active", id); } catch (e) { /* 忽略 */ }
  renderMons(false);
  try { renderChrome(S.state || {}); } catch (e) { /* 忽略 */ }
  try { renderRun(S.state || {}); } catch (e) { /* 忽略 */ }
  try { renderHome(); } catch (e) { /* 忽略 */ }
  const el = document.querySelector(`.moncard[data-id="${id}"]`);
  if (el) { el.classList.add("just-picked"); setTimeout(() => el.classList.remove("just-picked"), 760); }
  toast(`已选用 ${p.name}`);
  return true;
}

/* 手动标记「已刷到闪」：按宝可梦保存 */
async function toggleShinyMark(id) {
  const p = S.profiles.find((x) => x.id === id);
  if (!p) return;
  const on = !String(p.shiny_mark || "").trim();
  const mark = on ? new Date().toISOString().slice(0, 16).replace("T", " ") : "";
  try {
    const r = await api("profile_mark", [id, mark]);
    if (r && r.ok === false) throw new Error(r.error || "标记失败");
    if (r && Array.isArray(r.profiles)) S.profiles = r.profiles;
    if (S.current && r && r.profile && S.current.id === id) S.current = JSON.parse(JSON.stringify(r.profile));
    renderMons(false);
    renderHome();
    toast(on ? `已标记 ${p.name} 出闪` : `已取消 ${p.name} 的标记`);
  } catch (e) {
    toast("标记没存上：" + e.message, true);
  }
}

/* 兼容旧调用点（预设条切换） */
function selectProfile(id) { openCfgFor(id); }

/* ---------- 配置抽屉 ---------- */
function openCfg() {
  const d = $("#cfgDrawer"), m = $("#cfgMask");
  if (!d) return;
  clearTimeout(S._cfgCloseTimer);
  d.classList.remove("closing");
  if (m) { m.hidden = false; m.classList.remove("closing"); }
  d.hidden = false;
  d.setAttribute("aria-hidden", "false");
  requestAnimationFrame(() => d.classList.add("open"));
  try { updatePasteButtons(); } catch (e) { /* 忽略 */ }
}

function closeCfg() {
  const d = $("#cfgDrawer"), m = $("#cfgMask");
  if (!d || d.hidden) return;
  d.classList.remove("open");
  d.classList.add("closing");
  if (m) m.classList.add("closing");
  d.setAttribute("aria-hidden", "true");
  S._cfgCloseTimer = setTimeout(() => {
    d.hidden = true;
    d.classList.remove("closing");
    if (m) { m.hidden = true; m.classList.remove("closing"); }
  }, 180);
}

if ($("#btnCfgClose")) $("#btnCfgClose").addEventListener("click", closeCfg);
if ($("#btnSetCur")) {
  $("#btnSetCur").addEventListener("click", () => {
    const p = S.current || editingProfile();
    if (p) pickProfile(p.id);
  });
}
if ($("#cfgMask")) $("#cfgMask").addEventListener("click", closeCfg);

/* 配置抽屉顶部小节导航：基本 / 阶段 / 最终段 / 备注 */
if ($("#dNav")) {
  $("#dNav").addEventListener("click", (ev) => {
    const b = ev.target.closest("b[data-go]");
    if (!b) return;
    $$("#dNav b").forEach((x) => x.classList.toggle("on", x === b));
    const box = document.querySelector(`#pBody [data-sec="${b.dataset.go}"]`);
    if (box) box.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

/* 预设条：同一只宝可梦的多条 profile */
function speciesProfiles() {
  const cur = S.current || editingProfile() || activeProfile();
  if (!cur) return [];
  return S.profiles.filter((p) => String(p.species) === String(cur.species));
}

/* 预设统计：旧记录只有总运行，tracked=0 时成败/重开不能伪装成真实的0。 */
function presetStatsView(p) {
  const raw = (p && p.preset_stats) || {};
  const num = (v) => {
    const n = Math.round(Number(v) || 0);
    return Number.isFinite(n) ? Math.max(0, n) : 0;
  };
  const runs = num(raw.runs);
  const wins = num(raw.wins);
  const fails = num(raw.fails);
  const recoveries = num(raw.recoveries);
  const decided = wins + fails;
  const tracked = Number(raw.tracked) > 0 || runs === 0;
  return { runs, wins, fails, recoveries, decided, tracked,
           legacy: Math.max(0, runs - decided),
           rate: decided > 0 ? wins * 100 / decided : null };
}

function presetRateText(v) {
  return v.rate === null ? "—" : `${Math.round(v.rate * 10) / 10}%`;
}

function presetStatsTitle(name, label, v) {
  const val = (x) => v.tracked ? x : "—";
  let text = `${name} · ${label}\n总运行 ${v.runs} 次 · 成功 ${val(v.wins)} · 失败 ${val(v.fails)} · 重开 ${val(v.recoveries)} · 成功率 ${presetRateText(v)}`;
  if (!v.tracked) text += "\n旧版只保存了总运行，成功/失败/重开无法回填；新完成趟次会开始分类累计。";
  else if (v.legacy > 0) text += `\n成功率按已分类的 ${v.decided} 次计算；另有 ${v.legacy} 次旧历史未分类。`;
  return text;
}

/* 当前展开／正在编辑的预设：宝可梦名称右侧显示四项原始次数。 */
function renderPresetStats(p) {
  const box = $("#pPresetStats");
  if (!box) return;
  if (!p) {
    box.innerHTML = "";
    box.removeAttribute("title");
    return;
  }
  const v = presetStatsView(p);
  const label = p.preset_name || "默认预设";
  const val = (x) => v.tracked ? x : "—";
  box.title = presetStatsTitle(p.name || "", label, v);
  box.innerHTML =
    `<div class="prun-item total"><b>${v.runs}</b><span>总运行次数</span></div>` +
    `<div class="prun-item ok"><b>${val(v.wins)}</b><span>成功次数</span></div>` +
    `<div class="prun-item bad"><b>${val(v.fails)}</b><span>失败次数</span></div>` +
    `<div class="prun-item retry"><b>${val(v.recoveries)}</b><span>重开次数</span></div>`;
}

function renderPresets() {
  const list = $("#presetList");
  if (!list) return;
  const cur = S.current || editingProfile() || activeProfile();
  if (!cur) {
    list.innerHTML = `<span class="small muted">先在图鉴墙点一只宝可梦</span>`;
    renderPresetStats(null);
    const hint = $("#presetHint");
    if (hint) hint.textContent = "点一只宝可梦后，这里会列出它的所有预设";
    return;
  }
  const editingId = S.editingId || S.currentId;
  const rows = speciesProfiles();
  list.innerHTML = rows.map((p, i) => {
    // 每条预设都显示这套配置自己的累计和成功率；右上角「已刷趟数」继续显示物种总账。
    const v = presetStatsView(p);
    const val = (x) => v.tracked ? x : "—";
    const label = p.preset_name || (rows.length > 1 ? `预设 ${i + 1}` : "默认预设");
    return `<button class="pb-chip${p.id === editingId ? " on" : ""}" data-id="${esc(p.id)}" type="button"
        title="${esc(presetStatsTitle(p.name || "", label, v))}">
      <span class="pb-top"><span class="pb-name">${esc(label)}</span>${p.id === S.currentId ? `<i class="pc-cur">当前</i>` : ""}</span>
      <span class="pb-brief"><span>总运行 <b>${v.runs}</b></span><span class="pb-win">成功 <b>${val(v.wins)}</b></span><span class="pb-fail">失败 <b>${val(v.fails)}</b></span><span>重开 <b>${val(v.recoveries)}</b></span><span class="pb-rate">成功率 <b>${presetRateText(v)}</b></span></span>
    </button>`;
  }).join("");
  renderPresetStats(cur);
  const hint = $("#presetHint");
  if (hint) {
    hint.textContent = rows.length > 1
      ? `${rows.length} 套预设 · 点一下切换，保存后下一趟生效`
      : "同一只宝可梦可以存多套，点「+ 新预设」开始";
  }
}

if ($("#presetList")) {
  $("#presetList").addEventListener("click", (ev) => {
    const b = ev.target.closest(".pb-chip[data-id]");
    if (!b || b.dataset.id === (S.editingId || S.currentId)) return;
    selectProfile(b.dataset.id);
  });
}

/* 新建预设：全新空白配置，只保留当前宝可梦 */
function newPresetId(species) {
  return `sp${species}-${Math.random().toString(16).slice(2, 8)}`;
}

async function presetNew() {
  const cur = S.current || activeProfile();
  if (!cur) { toast("先在图鉴墙点一只宝可梦", true); return; }
  try {
    const r = await api("profile_new", [cur.id]);
    if (r && r.ok === false) throw new Error(r.error || "新建失败");
    const item = { id: r.id };
    S.profiles = r.profiles || S.profiles;
    S.editingId = item.id;
    S.current = JSON.parse(JSON.stringify(S.profiles.find((x) => x.id === item.id) || {}));
    S.dirty = false;
    renderMons(false); renderPresets(); renderPlan();
    toast("已新建空白预设（改动后记得保存）");
  } catch (e) { toast("新建失败：" + e.message, true); }
}

if ($("#btnPresetNew")) $("#btnPresetNew").addEventListener("click", presetNew);

const CLIPBOARD_KEY = "maxlair.profile_clipboard.v1";

function readProfileClipboard() {
  try {
    const raw = sessionStorage.getItem(CLIPBOARD_KEY);
    const data = raw ? JSON.parse(raw) : null;
    return data && data.profile && typeof data.profile === "object" ? data : null;
  } catch (e) {
    return null;
  }
}

function updatePasteButtons() {
  const ready = !!readProfileClipboard();
  for (const id of ["btnPresetPaste"]) {
    const b = document.getElementById(id);
    if (!b) continue;
    b.disabled = !ready;
    b.title = ready ? "粘贴复制的配置" : "还没有复制配置";
  }
}

async function renameCurrentPreset() {
  const p = S.current || editingProfile() || activeProfile();
  if (!p) { toast("先选一只宝可梦", true); return; }
  const val = await askText("重命名预设", "输入预设名称；留空恢复默认名称。", p.preset_name || "", "保存", "取消");
  if (val === null) return;
  try {
    const r = await api("profile_rename", [p.id, String(val).trim()]);
    if (!r || r.ok === false) throw new Error((r && r.error) || "重命名失败");
    S.profiles = r.profiles || S.profiles;
    const saved = S.profiles.find((x) => x.id === p.id);
    if (saved && S.current && S.current.id === p.id) S.current.preset_name = saved.preset_name;
    renderPresets();
    toast("预设已重命名");
  } catch (e) {
    toast("重命名失败：" + e.message, true);
  }
}

async function copyCurrentConfig() {
  if (S.dirty) {
    toast("当前配置尚未保存，请先保存再复制", true);
    return false;
  }
  const p = S.current || editingProfile() || activeProfile();
  if (!p) { toast("先选一只宝可梦", true); return false; }
  try {
    sessionStorage.setItem(CLIPBOARD_KEY, JSON.stringify({
      profile: JSON.parse(JSON.stringify(p)),
      source_name: p.name || String(p.species || ""),
    }));
    updatePasteButtons();
    toast(`已复制自「${p.name || "当前宝可梦"}」的配置，前往其他宝可梦页面点「粘贴」即可粘贴`);
    return true;
  } catch (e) {
    toast("复制失败：" + e.message, true);
    return false;
  }
}

async function pasteCurrentConfig() {
  if (S.dirty) {
    toast("当前配置尚未保存，请先保存再粘贴", true);
    return false;
  }
  const clip = readProfileClipboard();
  if (!clip) { toast("还没有复制配置", true); return false; }
  const target = S.current || editingProfile() || activeProfile();
  if (!target) { toast("先选一只宝可梦", true); return false; }
  try {
    const r = await api("profile_paste", [clip.profile, target.id, clip.source_name || ""]);
    if (!r || r.ok === false) throw new Error((r && r.error) || "粘贴失败");
    S.profiles = r.profiles || S.profiles;
    const saved = S.profiles.find((x) => x.id === r.id) || target;
    S.editingId = saved.id;
    S.current = JSON.parse(JSON.stringify(saved));
    S.dirty = false;
    renderMons(false);
    renderPresets();
    renderPlan();
    renderHome();
    try { renderChrome(S.state || {}); } catch (e) { /* 忽略 */ }
    try { renderRun(S.state || {}); } catch (e) { /* 忽略 */ }
    openCfg();
    toast(r.overwritten ? "已粘贴并覆盖空白预设" : "已粘贴为「粘贴配置」预设");
    return true;
  } catch (e) {
    toast("粘贴失败：" + e.message, true);
    return false;
  }
}

if ($("#btnPresetDup")) {
  $("#btnPresetDup").addEventListener("click", copyCurrentConfig);
}
if ($("#btnPresetPaste")) {
  $("#btnPresetPaste").addEventListener("click", pasteCurrentConfig);
}
if ($("#btnPresetRename")) {
  $("#btnPresetRename").addEventListener("click", renameCurrentPreset);
}

if ($("#btnPresetDel")) {
  $("#btnPresetDel").addEventListener("click", async () => {
    const editId = S.editingId || S.currentId;
    if (!editId) return;
    if (editId === S.currentId && (S.state && S.state.engine || {}).running) {
      toast("任务正在运行，不能删除当前上阵的预设；请先停止任务", true);
      return;
    }
    const rows = speciesProfiles();
    if (rows.length <= 1) { toast("至少保留一套预设", true); return; }
    if (!await askConfirm("删除预设", "删除正在编辑的这套预设？这只宝可梦的其他预设不受影响。", "删除", "取消")) return;
    try {
      const wasCurrent = editId === S.currentId;
      const r = await api("profile_delete", [editId]);
      S.profiles = r.profiles || S.profiles;
      const rest = S.profiles.filter((p) => String(p.species) === String((S.current || {}).species));
      const nextId = (rest[0] || S.profiles[0] || {}).id || "";
      S.editingId = nextId;
      if (wasCurrent) {
        S.currentId = nextId;
        if (nextId) localStorage.setItem("gd_active", nextId);
      }
      S.current = null; S.dirty = false;
      renderMons(); renderPresets(); renderPlan();
      toast("预设已删除");
    } catch (e) { toast("删除失败：" + e.message, true); }
  });
}

/* 导入：支持单个 profile 或 {profiles:[...]}；一律生成新 id，不覆盖现有 */
if ($("#btnPresetImport")) {
  $("#btnPresetImport").addEventListener("click", () => {
    const f = $("#presetFile");
    if (f) f.click();
  });
}
if ($("#presetFile")) {
  $("#presetFile").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      const raw = JSON.parse(text);
      const arr = Array.isArray(raw) ? raw : (Array.isArray(raw.profiles) ? raw.profiles : [raw]);
      let okN = 0;
      for (const src of arr) {
        if (!src || !src.species) continue;
        const base = S.profiles.find((p) => String(p.species) === String(src.species))
          || { species: src.species, name: src.name || String(src.species) };
        const item = JSON.parse(JSON.stringify(src));
        item.id = newPresetId(base.species);
        if (!item.name) item.name = base.name;
        item.enabled = false;
        item.stats = item.stats || { runs: 0, shinies: 0, boss_shinies: 0, first_run: "" };
        const r = await api("profile_save", [item]);
        S.profiles = r.profiles || S.profiles;
        okN += 1;
      }
      renderMons(); renderPresets();
      toast(okN ? `已导入 ${okN} 套预设` : "文件里没有可导入的方案", !okN);
    } catch (e) { toast("导入失败：" + e.message, true); }
  });
}

/* 导出：弹出保存对话框，让用户选择位置 */
if ($("#btnPresetExport")) {
  $("#btnPresetExport").addEventListener("click", async () => {
    const cur = S.current || activeProfile();
    if (!cur) { toast("先选一只宝可梦", true); return; }
    const btn = $("#btnPresetExport");
    if (btn) btn.disabled = true;
    try {
      const r = await api("export_preset", [cur]);
      if (r && r.cancelled) return;
      if (!r || r.ok === false) throw new Error((r && r.error) || "导出失败");
      toast("已导出到：" + r.path);
    } catch (e) {
      toast("导出失败：" + e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}

/* ---------- 程序内闪光画廊 ---------- */
S.shots = [];
S.shotFilter = "";

async function refreshShots(silent = true) {
  try {
    const r = await api("shots");
    const items = r.items || [];
    const sig = items.map((x) => `${x.url}|${x.mtime}|${x.size}|${x.name}|${x.time}|${x.missing ? 1 : 0}`).join("\n");
    if (sig !== S.shotsSig) {
      S.shotsSig = sig;
      S.shots = items;
      renderShots();
      if (S.page === "home") renderHome();
    }
  } catch (e) {
    if (!silent) toast("读取截图失败：" + e.message, true);
  }
}

async function openShots(mon) {
  const box = $("#shots");
  if (!box) return;
  if (S._shotsCloseTimer) { clearTimeout(S._shotsCloseTimer); S._shotsCloseTimer = 0; }
  box.classList.remove("closing");
  box.hidden = false;
  requestAnimationFrame(() => box.classList.add("show"));
  S.shotFilter = mon || "";
  await refreshShots(false);
  if (!S.shotsTimer) {
    S.shotsTimer = setInterval(() => refreshShots(true), 2000);
  }
}

function shotsDirId() {
  if (!S.shotFilter) return "";
  const p = (S.profiles || []).find((x) => x.name === S.shotFilter);
  return p ? p.id : "";
}

function openShotsDir() {
  api("captures", [shotsDirId()]).catch((e) => toast(e.message, true));
}

function renderShots() {
  const grid = $("#shotGrid"), empty = $("#shotEmpty"), cnt = $("#shotCount"), filt = $("#shotFilter");
  if (!grid) return;
  const mons = [...new Set(S.shots.map((x) => x.mon).filter(Boolean))];
  if (filt) {
    filt.innerHTML = `<b data-m="" class="${!S.shotFilter ? "on" : ""}">全部</b>` +
      mons.map((m) => `<b data-m="${esc(m)}" class="${S.shotFilter === m ? "on" : ""}">${esc(m)}</b>`).join("");
  }
  const rows = S.shots.filter((x) => !S.shotFilter || x.mon === S.shotFilter);
  if (cnt) cnt.textContent = `${rows.length} 条`;
  grid.innerHTML = rows.map((x) => {
    const hasImg = !!x.url;
    const title = x.name || x.mon || "闪光";
    const media = hasImg
      ? `<img src="${encodeURI(x.url)}" alt="" loading="lazy">`
      : `<span class="shotmiss"><b>${esc(title)}</b><i>${esc(x.time || "")}</i></span>`;
    return `<button class="shotcard${hasImg ? "" : " noimg"}" data-url="${hasImg ? esc(x.url) : ""}" data-name="${esc(x.name)}" type="button" title="${esc(title)} · ${esc(x.time || "")}">
       ${media}
       <span class="cap"><b>${esc(title)}</b><span>${esc(x.time || "")}</span></span>
     </button>`;
  }).join("");
  if (empty) empty.hidden = rows.length > 0;
  grid.hidden = rows.length === 0;
}

function closeShots() {
  const box = $("#shots");
  if (box) {
    box.classList.remove("show");
    box.classList.add("closing");
    S._shotsCloseTimer = setTimeout(() => {
      box.hidden = true;
      box.classList.remove("closing");
      S._shotsCloseTimer = 0;
    }, 180);
  }
  if (S.shotsTimer) { clearInterval(S.shotsTimer); S.shotsTimer = 0; }
  const lb = $("#lightbox");
  if (lb) lb.hidden = true;
}

if ($("#shotClose")) $("#shotClose").addEventListener("click", closeShots);
if ($("#btnShotDir")) $("#btnShotDir").addEventListener("click", openShotsDir);
if ($("#btnShotOpenDir")) $("#btnShotOpenDir").addEventListener("click", openShotsDir);
if ($("#shotFilter")) {
  $("#shotFilter").addEventListener("click", (ev) => {
    const b = ev.target.closest("b[data-m]");
    if (!b) return;
    S.shotFilter = b.dataset.m || "";
    renderShots();
  });
}
if ($("#shotGrid")) {
  $("#shotGrid").addEventListener("click", (ev) => {
    const b = ev.target.closest(".shotcard");
    if (!b || !b.dataset.url) return;
    openLightbox(b.dataset.url, b.dataset.name || "");
  });
}
if ($("#lightClose")) $("#lightClose").addEventListener("click", closeLightbox);
if ($("#lightbox")) {
  $("#lightbox").addEventListener("click", (ev) => {
    if (ev.target.id === "lightbox") closeLightbox();
  });
}
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  const lb = $("#lightbox");
  if (lb && !lb.hidden) { closeLightbox(); return; }
  const shots = $("#shots");
  if (shots && !shots.hidden) closeShots();
});

if ($("#statShinyBox")) {
  $("#statShinyBox").addEventListener("click", () => {
    const mon = activeProfile();
    openShots(mon ? mon.name : "");
  });
}

function ensureCurrent() {
  const want = S.editingId || S.currentId;
  if (S.current && S.current.id === want) return S.current;
  const p = editingProfile() || activeProfile();
  if (!p) return null;
  S.current = JSON.parse(JSON.stringify(p));
  return S.current;
}

const NODE_ROWS = [
  { k: "选路", f: "route", opts: [[1, "第 1 条"], [2, "第 2 条"], [3, "第 3 条"]] },
  { k: "招式", f: "move", opts: [[1, "1"], [2, "2"], [3, "3"], [4, "4"]] },
  { k: "极巨", f: "dynamax", opts: [[true, "用"], [false, "不用"]] },
  { k: "打完", f: "capture", opts: [["skip", "不抓"], ["ball", "抓"]] },
  { k: "抓后", f: "swap_after", opts: [[false, "不带走"], [true, "带走"]] },
  { k: "战后研究员", f: "npc_researcher", opts: [["none", "无"], ["keep", "不换"], ["swap", "换"]] },
  { k: "战后背包客", f: "bag_mode", opts: [["none", "无"], ["skip", "空手"], ["pick", "清单"]], get: (n) => (n.npc_bag || {}).mode || "none" },
];

function segHTML(field, opts, value, extra, disabled = false) {
  const attrs = (extra ? ` ${extra}` : "") + (disabled ? ' data-disabled="1"' : "");
  return `<div class="seg sm" data-f="${field}"${attrs}>` +
    opts.map(([v, t]) => `<b data-v="${v}" class="${String(v) === String(value) ? "on" : ""}${disabled ? " disabled" : ""}">${esc(t)}</b>`).join("") +
    `</div>`;
}

function renderSeedPool(p) {
  const box = $("#seedPool");
  if (!box) return;
  if (!p || !String(p.seed || "").trim()) {
    box.innerHTML = `<div class="ench"><span>种子内可能遇到</span><i>SEED POOL</i></div>
      <em>填上 seed 后，这里会显示本趟的 3 只租借和路上可能遇到的宝可梦</em>`;
    return;
  }
  const tile = (id, tag) => `<span class="enct" draggable="true" data-enc="${id}"`
    + ` title="#${id}${tag ? " · " + tag : ""}（可拖到某一阶段）">` + spriteImg(id) + `</span>`;
  api("seed_pool", [p.seed]).then((r) => {
    if (!r || !r.ok) {
      box.innerHTML = `<div class="ench"><span>种子解析失败</span><i>SEED POOL</i></div><em>${esc((r && r.error) || "未知错误")}</em>`;
      return;
    }
    box.innerHTML =
      `<div class="ench"><span>租借（开局可选 3 只）</span><i>RENTALS</i></div>`
      + `<div class="encrow">${r.rentals.map((id, i) => tile(id, "第 " + (i + 1) + " 只")).join("")}</div>`
      + `<div class="ench"><span>种子内可能遇到</span><i>SEED POOL</i></div>`
      + `<div class="encrow">${r.encounters.map((id) => tile(id)).join("")}</div>`;
  }).catch((err) => {
    box.innerHTML = `<div class="ench"><span>种子解析失败</span><i>SEED POOL</i></div><em>${esc(err.message)}</em>`;
  });
}

const BALLS = [
  ["精灵球", "#E4515C", "#FFFFFF"], ["超级球", "#3F6FD1", "#E4515C"],
  ["高级球", "#F2C94C", "#20262F"], ["大师球", "#8E5BD0", "#F2C94C"],
  ["狩猎球", "#7FA65A", "#E8E3D2"], ["等级球", "#D9534F", "#F0D050"],
  ["月亮球", "#3A4E8C", "#F0D050"], ["诱饵球", "#3F8AD0", "#E4515C"],
  ["沉重球", "#6B7280", "#4B5563"], ["甜蜜球", "#E58BB0", "#FFFFFF"],
  ["友友球", "#4FA35B", "#F0D050"], ["梦境球", "#E58BB0", "#8E5BD0"],
  ["速度球", "#F2A93B", "#E4515C"], ["纪念球", "#B9C2CC", "#FFFFFF"],
  ["究极球", "#2E2E38", "#F2C94C"], ["豪华球", "#2E2E38", "#E4515C"],
  ["治愈球", "#7FD0C8", "#FFFFFF"], ["巢穴球", "#4FA35B", "#E8E3D2"],
  ["重复球", "#F2C94C", "#3F6FD1"], ["计时球", "#E4515C", "#B9C2CC"],
  ["先机球", "#2E2E38", "#F2A93B"], ["黑暗球", "#2E2E38", "#4FA35B"],
  ["潜水球", "#3F6FD1", "#7FD0C8"], ["捕网球", "#4FA35B", "#3F6FD1"],
  ["快速球", "#F2A93B", "#2E2E38"], ["竞赛球", "#F09030", "#D0C0F0"],
  ["贵重球", "#F04030", "#C03020"], ["公园球", "#F0D050", "#2060C0"],
];
function ballChip(value, disabled, scope, idx) {
  const name = String(value || "精灵球");
  const ball = BALLS.find((b) => b[0] === name) || BALLS[0];
  return `<button type="button" class="ballbtn${disabled ? " off" : ""}" data-ballbtn="${scope}:${idx}"`
    + (disabled ? " disabled" : "")
    + ` style="--c1:${ball[1]};--c2:${ball[2]}" title="${disabled ? "先选「丢球」才能选球" : "点击选球"}">`
    + `<i></i><span>${name}</span><b>▾</b></button>`;
}
let ballPopOpen = false;
function closeBallPop() {
  document.querySelectorAll(".ballpop").forEach((n) => n.remove());
  ballPopOpen = false;
}
function openBallPop(btn) {
  closeBallPop();
  const [scope, idx] = String(btn.dataset.ballbtn || "batch:0").split(":");
  const cur = ensureCurrent() || {};
  const target = scope === "final" ? (cur.final || {}) : ((cur.nodes || [])[Number(idx)] || {});
  const value = target.ball_name || "精灵球";
  const dir = String(target.ball_dir || "right").toLowerCase() === "left" ? "left" : "right";
  const box = document.createElement("div");
  box.className = "ballpop";
  box.innerHTML = `<div class="bphead"><b>选择精灵球</b><span>点一颗切换</span>
      <span class="bpdir"><button type="button" data-balldir="left" data-scope="${scope}" data-idx="${idx}" class="${dir === "left" ? "on" : ""}" title="向左翻球">← 左</button>
      <button type="button" data-balldir="right" data-scope="${scope}" data-idx="${idx}" class="${dir === "right" ? "on" : ""}" title="向右翻球">右 →</button></span></div><div class="ballpick">`
    + BALLS.map(([name, a, b]) =>
      `<button type="button" class="ballchip${name === value ? " on" : ""}" data-ball="${name}"`
      + ` data-scope="${scope}" data-idx="${idx}" style="--c1:${a};--c2:${b}"><i></i><span>${name}</span></button>`).join("")
    + `</div>`;
  document.body.appendChild(box);
  const r = btn.getBoundingClientRect();
  const w = Math.min(box.offsetWidth || 520, window.innerWidth - 24);
  const left = Math.max(12, Math.min(r.left, window.innerWidth - w - 12));
  let top = r.bottom + 8;
  if (top + box.offsetHeight > window.innerHeight - 12) top = Math.max(12, r.top - box.offsetHeight - 8);
  box.style.left = left + "px";
  box.style.top = top + "px";
  box.classList.add("show");
  ballPopOpen = true;
}

function renderPlan() {
  const p = ensureCurrent();
  $("#planDirty").textContent = S.dirty ? "有改动未保存" : "";
  $("#btnSavePlan").disabled = !p || !S.dirty;
  try { updatePasteButtons(); } catch (e) { /* 忽略 */ }
  $("#planSummary").hidden = true;
  if (!p) {
    $("#pBody").innerHTML = `<div class="empty" style="padding:30px;text-align:center;color:var(--ink3)">点一只宝可梦，这里会显示它的方案</div>`;
    $("#pName").textContent = "未选择";
    $("#pId").textContent = "从左面点一只神兽";
    $("#pAv").style.cssText = "";
    $("#pAv").textContent = "?";
    $("#pStats").innerHTML = "";
    renderPresetStats(null);
    const dt0 = $("#dTypes"); if (dt0) dt0.innerHTML = "";
    $("#planFoot").textContent = "—";
    return;
  }
  const t = TYPES[p.species] || [];
  $("#pAv").style.cssText = tileStyle(t);
  $("#pAv").innerHTML = spriteImg(p.species, p.name[0]);
  $("#pName").textContent = p.name;
  $("#pId").textContent = `#${p.species}${p.en ? " · " + p.en : ""} · 初始租借 ${p.rental}`;
  renderPresetStats(p);
  const sc = $("#btnSetCur");
  if (sc) {
    const isCur = p.id === S.currentId;
    sc.textContent = isCur ? "当前上阵" : "设为当前";
    sc.classList.toggle("on", isCur);
    sc.disabled = isCur;
  }
  const dt = $("#dTypes"); if (dt) dt.innerHTML = chips(t);
  const pst = p.stats || {};
  $("#pStats").innerHTML =
    `<div><b>${Number(pst.runs) || 0}</b><span>已刷趟数</span></div>` +
    `<div class="pink capstat" data-cap="${esc(p.id)}" title="点击打开这只宝可梦的闪光截图文件夹">` +
    `<b>${Number(pst.shinies) || 0}</b><span>闪光</span></div>`;
  $("#planFoot").textContent = `上次保存：${p.updated || "—"}`;
  setTimeout(syncSegs, 20);

  const nodeCard = (n, i) => `
    <div class="node" data-drop="${i}">
      <div class="nh"><span class="no">${i + 1}</span><b>阶段${i + 1}</b><i class="lat">STAGE ${i + 1}</i>
        ${n.encounter ? `<span class="pinned" data-pin="${i}" title="阶段${i + 1}遇到的宝可梦">
          <img class="px" src="/api/sprite/${n.encounter}.png" alt="" onerror="this.style.display='none'">
          <button class="pinx" type="button" data-unpin="${i}" title="移除">×</button></span>` : ""}
      </div>
      <div class="f"><span>选路</span><span class="ctl">${segHTML("route", [[1, "1"], [2, "2"], [3, "3"]], n.route, `data-batch="${i}"`)}</span></div>
      <div class="f"><span>招式</span><span class="ctl">${segHTML("move", [[1, "1"], [2, "2"], [3, "3"], [4, "4"]], n.move, `data-batch="${i}"`)}</span></div>
      <div class="f"><span>极巨化</span><span class="ctl">${segHTML("dynamax", [[false, "不用"], [true, "用"]], n.dynamax, `data-batch="${i}"`)}</span></div>
      <div class="f"><span>捕捉</span><span class="ctl">${segHTML("capture", [["skip", "跳过"], ["ball", "丢球"]], n.capture, `data-batch="${i}"`)}</span></div>
      <div class="ballrow"><span class="bl">用球</span>${ballChip(n.ball_name, n.capture !== "ball", "batch", i)}</div>
      <div class="f"><span>抓后带走</span><span class="ctl">${segHTML("swap_after", [[false, "不带走"], [true, "带走"]], n.swap_after, `data-batch="${i}"`, n.capture !== "ball")}</span></div>
      <div class="f"><span>战后研究员</span><span class="ctl">${segHTML("npc_researcher", [["none", "无"], ["keep", "不换"], ["swap", "换"]], n.npc_researcher, `data-batch="${i}"`)}</span></div>
      <div class="f"><span>战后背包客</span><span class="ctl">${segHTML("bag_mode", [["none", "无"], ["skip", "空手"], ["pick", "清单"]], (n.npc_bag || {}).mode || "none", `data-batch="${i}"`)}</span></div>
      <div class="nodehint">仅「捕捉=丢球」时可设置「抓后带走」。带走=捕获后自动按 A，不带走=按 B；未捕获时不按键，交给 NPC 自动结束。</div>
    </div>`;

  $("#pBody").innerHTML =
    `<div class="blk basic" data-sec="basic">
       <div class="bh"><b>基本</b><i class="lat">BASIC</i><em>保存后下一趟生效</em></div>
       <div class="basicrow"><div class="finline">
         <div class="f"><span>seed</span><span class="ctl"><input class="inp" id="pSeed" value="${esc(p.seed)}" placeholder="留空 = 每局随机"></span></div>
         <div class="f"><span>初始租借</span><span class="ctl">${segHTML("rental", [[1, "1"], [2, "2"], [3, "3"]], p.rental, 'data-scope="root"')}</span></div>
       </div>
       <div class="enc" id="seedPool"><div class="ench"><span>种子内可能遇到</span><i>SEED POOL</i></div>
         <em>填上 seed 后，这里会显示本趟的 3 只租借和路上可能遇到的宝可梦</em></div></div>
     </div>
     <div class="nodes" data-sec="nodes">${p.nodes.map(nodeCard).join("")}</div>
     <div class="blk" data-sec="final">
       <div class="bh"><b>最终段</b><i class="lat">FINAL</i><em>神兽那一段，之后检查闪光并结算</em></div>
       <div class="finline">
         <div class="f"><span>招式</span><span class="ctl">${segHTML("move", [[1, "1"], [2, "2"], [3, "3"], [4, "4"]], p.final.move, 'data-scope="final"')}</span></div>
         <div class="f"><span>极巨化</span><span class="ctl">${segHTML("dynamax", [[false, "不用"], [true, "用"]], p.final.dynamax, 'data-scope="final"')}</span></div>
         <div class="f"><span>捕捉</span><span class="ctl">${segHTML("capture", [["ball", "丢球"], ["skip", "跳过"]], p.final.capture, 'data-scope="final"')}</span></div>
         <div class="ballrow"><span class="bl">用球</span>${ballChip(p.final.ball_name, p.final.capture !== "ball", "final", 0)}</div>
         <div class="f"><span>闪光带走</span><span class="ctl">${segHTML("settle", [["shiny", "带走闪光"], ["none", "不做反应"]], p.settle.take, 'data-scope="settle"')}</span></div>
         <div class="f"><span>失败</span><span class="ctl">${segHTML("retry", [["1", "自动重开"], ["0", "停下"]], p.retry.on_fail === false ? "0" : "1", 'data-scope="retry"')}</span></div>
       </div>
     </div>
     <div class="blk grow" data-sec="notes">
       <div class="bh"><b>备注</b><i class="lat">NOTES</i><em>只给自己看，不进脚本</em></div>
       <textarea class="inp" id="pNotes" placeholder="例如：这只优先抓，出闪就停">${esc(p.notes || "")}</textarea>
     </div>`;
  renderSeedPool(p);
  [20, 150, 420].forEach((ms) => setTimeout(syncSegs, ms));
}

$("#pBody").addEventListener("input", (ev) => {
  const p = ensureCurrent();
  if (!p) return;
  if (ev.target.id === "pSeed") {
    p.seed = ev.target.value.trim();
    markDirty();
    clearTimeout(S.seedTimer);
    S.seedTimer = setTimeout(() => renderSeedPool(p), 700);
  }
  if (ev.target.id === "pNotes") { p.notes = ev.target.value; markDirty(); }
});

$("#pBody").addEventListener("click", (ev) => {
  const running = !!((S.state || {}).engine || {}).running;
  if (running && (ev.target.closest(".seg b") || ev.target.closest(".ballbtn"))) {
    toast("运行中不能改方案，先停止", true);
    ev.stopPropagation();
    return;
  }
  const head = ev.target.closest(".bh[data-sec]");
  if (head) {
    const sec = head.dataset.sec;
    const box = document.querySelector(`#pBody [data-sec="${sec}"]`);
    if (box) box.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  const more = ev.target.closest("[data-more]");
  if (more) {
    const i = Number(more.dataset.more);
    S.openB = S.openB || new Set();
    if (S.openB.has(i)) S.openB.delete(i); else S.openB.add(i);
    renderPlan();
    return;
  }
  const btn = ev.target.closest(".ballbtn");
  if (btn && !btn.disabled) {
    if (ballPopOpen) closeBallPop();
    else openBallPop(btn);
    ev.stopPropagation();
    return;
  }
  if (ballPopOpen && !ev.target.closest(".ballpop")) closeBallPop();
  const b = ev.target.closest(".seg b");
  if (!b) return;


  const p = ensureCurrent();
  if (!p) return;
  const seg = b.parentElement;
  if (seg.dataset.disabled === "1") return;
  const field = seg.dataset.f;
  const raw = b.dataset.v;
  const scope = seg.dataset.scope;
  const batch = seg.dataset.batch;
  seg.querySelectorAll("b").forEach((x) => x.classList.toggle("on", x === b));
  setTimeout(syncSegs, 20);

  const num = (v) => Number(v);
  if (scope === "root") p.rental = num(raw);
  else if (scope === "final") {
    if (field === "move" || field === "ball_right") p.final[field] = num(raw);
    else if (field === "dynamax") p.final.dynamax = raw === "true";
    else p.final[field] = raw;
  } else if (scope === "settle") p.settle.take = raw;
  else if (scope === "retry") p.retry.on_fail = raw === "1";
  else if (scope === "n0") {
    const n = p.nodes[0];
    if (field === "npc_researcher") n.npc_researcher = raw;
    else n.npc_bag = { ...(n.npc_bag || {}), mode: raw };
  } else if (batch !== undefined) {
    const n = p.nodes[Number(batch)];
    if (field === "route" || field === "move") n[field] = num(raw);
    else if (field === "dynamax" || field === "swap_after") n[field] = raw === "true";
    else if (field === "npc_researcher") n.npc_researcher = raw;
    else if (field === "bag_mode") n.npc_bag = { ...(n.npc_bag || {}), mode: raw };
    else n[field] = raw;
  }
  markDirty();
  // 只原地更新受影响的那颗球按钮（整页重绘会让画面“闪一下”）
  if (field === "capture") {
    if (scope === "final") updateBallBtn("final", 0);
    else if (batch !== undefined) {
      updateBallBtn("batch", Number(batch));
      updateSwapSeg(Number(batch));
    }
  }
  [0, 120].forEach((ms) => setTimeout(syncSegs, ms));
  refreshSummary();
});

function updateBallBtn(scope, idx) {
  const p = ensureCurrent();
  if (!p) return;
  const val = scope === "final" ? p.final : (p.nodes || [])[Number(idx)];
  if (!val) return;
  const btn = document.querySelector(`#pBody .ballbtn[data-ballbtn="${scope}:${idx}"]`);
  if (!btn) return;
  const disabled = String(val.capture) !== "ball";
  btn.disabled = disabled;
  btn.classList.toggle("off", disabled);
  btn.title = disabled ? "先选「丢球」才能选球" : "点击选球";
  const name = String(val.ball_name || "精灵球");
  const ball = BALLS.find((b) => b[0] === name) || BALLS[0];
  btn.style.setProperty("--c1", ball[1]);
  btn.style.setProperty("--c2", ball[2]);
  const label = btn.querySelector("span");
  if (label) label.textContent = name;
}

function updateSwapSeg(idx) {
  const p = ensureCurrent();
  if (!p) return;
  const node = (p.nodes || [])[Number(idx)] || {};
  const seg = document.querySelector(`#pBody .seg[data-f="swap_after"][data-batch="${idx}"]`);
  if (!seg) return;
  const disabled = String(node.capture) !== "ball";
  seg.dataset.disabled = disabled ? "1" : "0";
  seg.querySelectorAll("b").forEach((b) => b.classList.toggle("disabled", disabled));
  seg.title = disabled ? "先选「丢球」才能设置抓后带走" : "";
}

function markDirty() {
  S.dirty = true;
  $("#planDirty").textContent = "有改动未保存";
  $("#btnSavePlan").disabled = false;
}

function refreshSummary() {
  const p = S.current;
  if (!p) return;
  const sets = [];
  sets.push(["basic", () => `seed ${p.seed ? p.seed : "随机"} · 租借第 ${p.rental} 只`]);
  p.nodes.forEach((n, i) => sets.push(["b" + i, () => batchLine(n)]));
  sets.push(["final", () => `${p.final.dynamax ? "极巨" : "不极巨"} · 第 ${p.final.move} 招 · 球位 ${p.final.ball_right}`]);
  sets.push(["end", () => `${p.settle.take === "none" ? "不做反应" : "带走闪光"} · ${p.retry.on_fail === false ? "失败停下" : "失败自动重开"}`]);
  $$("#pBody .pstep").forEach((el) => {
    const head = el.querySelector("[data-sec]");
    const hit = sets.find(([id]) => id === head.dataset.sec);
    const sum = el.querySelector(".sum");
    if (hit && sum) sum.textContent = hit[1]();
  });
}

$("#btnSavePlan").addEventListener("click", async () => {
  const p = S.current;
  if (!p) return;
  try {
    const r = await api("profile_save", [p]);
    S.profiles = r.profiles || S.profiles;
    const saved = S.profiles.find((x) => x.id === p.id);
    S.current = saved ? JSON.parse(JSON.stringify(saved)) : p;
    S.dirty = false;
    $("#planDirty").textContent = "已保存";
    $("#planFoot").textContent = `上次保存：${(saved && saved.updated) || "刚刚"}`;
    $("#btnSavePlan").disabled = true;
    renderMons(false);
    renderPresets();
    toast("方案已保存（下一趟生效）");
  } catch (err) { toast(err.message, true); }
});

updatePasteButtons();

/* ---------------- 设置页 ---------------- */
function segValue(el, val) {
  el.querySelectorAll("b").forEach((b) => b.classList.toggle("on", b.dataset.v === val));
}

function syncBossExitUI(on) {
  ["#swBossExit", "#runBossExit", "#mpBossExit"].forEach((sel) => {
    const el = $(sel);
    if (el) el.checked = !!on;
  });
}

async function setBossExit(on) {
  try {
    await apiOk("save_settings", [{ flow: { boss_shiny_exit: !!on } }]);
    S.settingsLoaded = false;
    syncBossExitUI(!!on);
    toast(on ? "神兽闪 → 直接退出程序：开（最高优先）"
             : "神兽闪 → 只停止、不退出程序：已关闭退出");
  } catch (e) {
    syncBossExitUI(!on);
    toast("设置保存失败：" + e.message, true);
  }
}

["#swBossExit", "#runBossExit", "#mpBossExit"].forEach((sel) => {
  const el = $(sel);
  if (!el) return;
  el.addEventListener("change", () => setBossExit(!!el.checked));
});

function syncAutoRecoverUI(on) {
  ["#swAutoRecover", "#runAutoRecover", "#mpAutoRecover"].forEach((sel) => {
    const el = $(sel);
    if (el) el.checked = !!on;
  });
}

async function setAutoRecover(on) {
  try {
    await apiOk("save_settings", [{ flow: { auto_recover: !!on } }]);
    S.settingsLoaded = false;
    syncAutoRecoverUI(!!on);
    toast(on ? "出错自动重开：开（卡死时 HOME → 关闭游戏 → 重新打开）" : "出错自动重开：关");
  } catch (e) {
    syncAutoRecoverUI(!on);
    toast("设置保存失败：" + e.message, true);
  }
}

["#swAutoRecover", "#runAutoRecover", "#mpAutoRecover"].forEach((sel) => {
  const el = $(sel);
  if (!el) return;
  el.addEventListener("change", () => setAutoRecover(!!el.checked));
});

async function fillSettings() {
  if (S.settingsLoaded) return;
  if (S.hostModeSaving) { try { await S.hostModeSaving; } catch (e) { /* 保存失败由切换流程提示 */ } }
  const modeVersion = S.hostModeVersion || 0;
  const setV = (sel, v) => { const el = $(sel); if (el) el.value = v; };
  const setC = (sel, v) => { const el = $(sel); if (el) el.checked = !!v; };
  const setSeg = (sel, v) => { const el = $(sel); if (el) segValue(el, v); };
  try {
    const s = await api("get_settings");
    // 如果读取期间用户刚切了开房方式，别用旧的 get_settings 结果把界面切回去。
    if ((S.hostModeVersion || 0) !== modeVersion && S.settings && S.settings.host) {
      s.host = { ...(s.host || {}), use_lan: S.settings.host.use_lan };
    }
    S.settings = s;
    const cap = s.capture || {}, pad = s.pad || {}, host = s.host || {}, flow = s.flow || {};
    const nf = s.notify || {}, ne = nf.email || {};
    const dlg = s.dialog || {};
    const dlgLegacy = !!dlg.enabled;
    if ($("#swDialogShot")) {
      $("#swDialogShot").checked = dlg.screenshot !== undefined ? !!dlg.screenshot : dlgLegacy;
    }
    if ($("#swDialogLog")) {
      $("#swDialogLog").checked = dlg.log !== undefined ? !!dlg.log : dlgLegacy;
    }
    if ($("#swBossJudgeShot")) $("#swBossJudgeShot").checked = !!((s.debug || {}).boss_judge_shot);
    if ($("#swShinyCheck")) $("#swShinyCheck").checked = !(flow.shiny_check === false);
    setV("#setCapIndex", cap.index ?? 0);
    setV("#setCapSize", `${cap.width ?? 1920}x${cap.height ?? 1080}`);
    setV("#setCapFps", cap.fps ?? 12);
    setSeg("#capMode", cap.mode || "virtualcam");
    setSeg("#capBackend", cap.backend || "auto");
    setSeg("#capSource", cap.source || "device");
    setV("#setCapWindow", cap.window || "OBS");
    setV("#setCapDevice", cap.device_name || "HCL-UC300L");
    setV("#setPadHost", pad.host || "127.0.0.1");
    setV("#setPadPort", pad.port || 47800);
    setC("#padAutostart", pad.autostart !== false);
    setV("#setHostName", host.player_name || "");
    setV("#setMyName", (s.ocr || {}).my_name || "");
    setV("#setHostLeave", host.leave_seconds ?? 5);
    const radio = String(host.radio || "").replace(/^esp32:/i, "");
    setV("#setHostRadio", radio === "auto" ? "" : radio);
    setV("#setHostKeys", host.keys || "");
    setV("#setHostExtra", host.extra_args || "");
    setV("#setLairTimeout", flow.lair_timeout ?? 180);
    setSeg("#segSpeed", flow.speed || "normal");
    syncAutoRecoverUI(flow.auto_recover === true);
    syncBossExitUI(flow.boss_shiny_exit !== false);
    setC("#swGuard", flow.load_guard !== false);
    setSeg("#segGuard", flow.guard_level || "normal");
    setC("#swAutoRestart", flow.auto_restart === true);
    setV("#setAutoRestartHours", flow.auto_restart_hours ?? 4);
    setC("#swNotify", nf.enabled === true);
    setV("#notifyUser", ne.user || "");
    setV("#notifyAuth", ne.auth_code || "");
    setV("#notifyTo", ne.to || "");
    setV("#notifySmtp", ne.smtp || "smtp.qq.com");
    setV("#notifyPort", ne.port ?? 465);
    setC("#swNotifyBoss", nf.on_boss_shiny !== false);
    setC("#swNotifyNormal", nf.on_normal_shiny !== false);
    setC("#swNotifyIncomplete", nf.on_incomplete !== false);
    setC("#swNotifyStopped", nf.on_stopped_unrecovered !== false);
    setSeg("#hostMode", host.use_lan === false ? "radio" : "lan");
    setSeg("#hostModeTop", host.use_lan === false ? "radio" : "lan");
    setC("#hostAuto", host.auto_start !== false);
    setC("#optStep", S.singleStep);
    paintHostMode();
    setTimeout(syncSegs, 30);
    S.settingsLoaded = true;     // 全部填完才算加载成功
  } catch (err) {
    S.settingsLoaded = false;    // 失败就保持 false，下次进设置页会重试
  }
}

function collectSettings() {
  const size = String($("#setCapSize").value || "").toLowerCase().split("x");
  return {
    capture: {
      index: Number($("#setCapIndex").value) || 0,
      width: Number(size[0]) || 1920,
      height: Number(size[1]) || 1080,
      fps: Number($("#setCapFps").value) || 12,
      mode: (($("#capMode b.on") || {}).dataset || {}).v || "virtualcam",
      backend: (($("#capBackend b.on") || {}).dataset || {}).v || "auto",
      source: (($("#capSource b.on") || {}).dataset || {}).v || "device",
      window: ($("#setCapWindow").value || "OBS").trim(),
      device_name: ($("#setCapDevice").value || "HCL-UC300L").trim(),
    },
    pad: { host: $("#setPadHost").value.trim() || "127.0.0.1", port: Number($("#setPadPort").value) || 47800,
           autostart: $("#padAutostart").checked },
    host: {
      use_lan: ($("#hostMode b.on") || {}).dataset ? $("#hostMode b.on").dataset.v === "lan" : true,
      auto_start: $("#hostAuto").checked,
      radio: $("#setHostRadio").value.trim(),
      keys: $("#setHostKeys").value.trim(),
      player_name: $("#setHostName").value.trim(),
      leave_seconds: Number($("#setHostLeave").value) || 5,
      extra_args: $("#setHostExtra").value.trim(),
    },
    notify: {
      enabled: $("#swNotify") ? $("#swNotify").checked : false,
      type: "email",
      on_boss_shiny: $("#swNotifyBoss") ? $("#swNotifyBoss").checked : true,
      on_normal_shiny: $("#swNotifyNormal") ? $("#swNotifyNormal").checked : true,
      on_incomplete: $("#swNotifyIncomplete") ? $("#swNotifyIncomplete").checked : true,
      on_stopped_unrecovered: $("#swNotifyStopped") ? $("#swNotifyStopped").checked : true,
      email: {
        smtp: ($("#notifySmtp").value || "smtp.qq.com").trim(),
        port: Number($("#notifyPort").value) || 465,
        user: ($("#notifyUser").value || "").trim(),
        auth_code: ($("#notifyAuth").value || "").trim(),
        to: ($("#notifyTo").value || "").trim(),
      },
    },
    ocr: {
      my_name: (($("#setMyName") || {}).value || "").trim(),
    },
    debug: {
      boss_judge_shot: $("#swBossJudgeShot") ? $("#swBossJudgeShot").checked : false,
    },
    flow: {
      lair_timeout: Number($("#setLairTimeout").value) || (S.settings && S.settings.flow && S.settings.flow.lair_timeout) || 180,
      speed: (($("#segSpeed b.on") || {}).dataset || {}).v
        || (S.settings && S.settings.flow && S.settings.flow.speed) || "normal",
      load_guard: $("#swGuard") ? $("#swGuard").checked : true,
      boss_shiny_exit: $("#swBossExit") ? $("#swBossExit").checked : true,
      auto_restart: $("#swAutoRestart") ? $("#swAutoRestart").checked : false,
      auto_restart_hours: Number(($("#setAutoRestartHours") || {}).value) || 4,
      guard_level: (($("#segGuard b.on") || {}).dataset || {}).v
        || (S.settings && S.settings.flow && S.settings.flow.guard_level) || "normal",
    },
  };
}

function scheduleSave() {
  clearTimeout(S.autoTimer);
  S.autoTimer = setTimeout(async () => {
    try {
      if (!S.settingsLoaded) await fillSettings();
      if (!S.settingsLoaded) return;      // 设置没加载成功就别保存，免把默认值写回文件
      await api("save_settings", [collectSettings()]);
      toast("设置已保存");
      S.settingsLoaded = true;
    } catch (err) { toast(err.message, true); }
  }, 500);
}

$("#page-settings").addEventListener("change", (ev) => {
  if (ev.target.closest(".seg")) return;
  scheduleSave();
});
$("#page-settings").addEventListener("input", (ev) => {
  if (ev.target.tagName === "INPUT" && ev.target.type !== "checkbox") scheduleSave();
});
const dbgBtn = document.getElementById("btnDebugRecover");
if (dbgBtn) {
  dbgBtn.addEventListener("click", async () => {
    const eng = (S.state && S.state.engine) || {};
    if (eng.safety_stop || eng.boss_shiny_hit) {
      toast("已触发神兽安全停手，禁止恢复或重开游戏，请人工处理", true);
      return;
    }
    if (!await askConfirm("调试恢复", "会关闭当前游戏再重新打开，然后按 A 直到出现「要保存」提示。\n\n确定执行？", "执行", "取消")) return;
    if (dbgBtn.dataset.busy === "1") return;
    dbgBtn.dataset.busy = "1";
    const old = dbgBtn.textContent;
    dbgBtn.disabled = true;
    dbgBtn.textContent = "执行中…";
    try {
      const r = await apiOk("debug_recover");
      toast(r.note || "已开始执行，进度看日志");
    } catch (e) {
      toast("执行失败：" + e.message, true);
    } finally {
      setTimeout(() => {
        dbgBtn.dataset.busy = "";
        dbgBtn.disabled = false;
        dbgBtn.textContent = old;
      }, 3000);
    }
  });
}

const dbgLanBtn = document.getElementById("btnDebugLan");
if (dbgLanBtn) {
  dbgLanBtn.addEventListener("click", async () => {
    const eng = (S.state && S.state.engine) || {};
    const job = (S.state && S.state.debug_lan) || {};
    const live = !!job.running || !!S.debugLanLocalRunning;
    if (live) {
      // 调试过程中再次点击：不询问、不再启动，直接请求停止整个步骤。
      if (S.debugLanCancelling) return;
      S.debugLanCancelling = true;
      try {
        const r = await apiOk("debug_lan_cancel");
        toast(r.note || "已请求立即停止调试");
      } catch (e) {
        toast("停止调试失败：" + e.message, true);
      } finally {
        setTimeout(() => { S.debugLanCancelling = false; refreshState().catch(() => {}); }, 1000);
      }
      return;
    }
    if (S.debugLanStarting) return;
    if (eng.safety_stop || eng.boss_shiny_hit) {
      toast("已触发神兽安全停手，禁止重开或开启局域网，请人工处理", true);
      return;
    }
    if (eng.running) {
      toast("任务正在运行，请先停止任务再开始调试", true);
      return;
    }
    if (!await askConfirm(
      "调试：重开并开启局域网",
      "不依赖当前页面识别，直接执行：\n" +
      "按 Home 返回桌面（补按一次防漏接）→ X、A 关闭游戏 → A 重新打开 →\n" +
      "等待识别到21-1无对话框初始画面 →\n" +
      "按 X 打开主菜单 → 每一步识图把光标移到右下「设置」→ 按 A进入 OPTION →\n" +
      "按住 L+R 再按下左摇杆 → 等待白色大菜单显示“已切换为局域网模式” →\n" +
      "按 A、再按 B 回到21-1初始画面 → 自动推进对话到极巨大冒险匹配页。\n\n" +
      "到匹配页就停止，不会点击「大家一起挑战」，也不会改其他菜单项。\n" +
      "执行过程中再次点击这个按钮会立即停止整个流程。\n\n确定开始？",
      "开始调试", "取消"
    )) return;
    S.debugLanStarting = true;
    try {
      const r = await apiOk("debug_lan_start");
      S.debugLanLocalRunning = true;
      S.debugLanStartAt = Date.now();
      toast(r.note || "已开始调试，进度看日志");
    } catch (e) {
      toast("启动调试失败：" + e.message, true);
    } finally {
      S.debugLanStarting = false;
      refreshState().catch(() => {});
    }
  });
}

const segGuard = document.getElementById("segGuard");
if (segGuard) {
  segGuard.addEventListener("click", (ev) => {
    const b = ev.target.closest("b");
    if (!b) return;
    segValue(segGuard, b.dataset.v);
    scheduleSave();
  const label = b.dataset.v === "strict" ? "严格（更早保护暂歇）" : (b.dataset.v === "loose" ? "宽松（尽量不停）" : "标准");
    toast("保护档位：" + label);
  });
}

$("#segSpeed").addEventListener("click", (ev) => {
  const b = ev.target.closest("b");
  if (!b) return;
  segValue($("#segSpeed"), b.dataset.v);
  scheduleSave();
  const label = b.dataset.v === "ns1" ? "NS1（按键后等久一点）" : (b.dataset.v === "ns2" ? "NS2（按得快一点）" : "通用");
  toast("加载速度：" + label + "（下一趟生效）");
});
$("#capMode").addEventListener("click", async (ev) => {
  const b = ev.target.closest("b");
  if (!b) return;
  segValue($("#capMode"), b.dataset.v);
  scheduleSave();
  try {
    await api("capture_restart");
    toast(b.dataset.v === "card" ? "已切到采集卡，正在重连…" : "已切到 OBS 虚拟摄像头，正在重连…");
  } catch (e) { toast(e.message, true); }
});
$("#capSource").addEventListener("click", (ev) => {
  const b = ev.target.closest("b");
  if (!b) return;
  segValue($("#capSource"), b.dataset.v);
  scheduleSave();
});
$("#capBackend").addEventListener("click", (ev) => {
  const b = ev.target.closest("b");
  if (!b) return;
  segValue($("#capBackend"), b.dataset.v);
  scheduleSave();
});
["#hostMode", "#hostModeTop"].forEach((sel) => {
  const el = $(sel);
  if (!el) return;
  el.addEventListener("click", (ev) => {
    const b = ev.target.closest("b");
    if (!b) return;
    ev.preventDefault();
    ev.stopPropagation();
    // 切换本身不弹二次确认；先立即给出“已切换至…”反馈，再异步保存。
    // 只有切到本地局域网且保存成功后才会检查防火墙、按需申请一次管理员授权。
    switchHostMode(b.dataset.v === "lan");
  });
});
if ($("#btnLanPerm")) {
  $("#btnLanPerm").addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    lanPermAction();
  });
}
if ($("#btnLanDiag")) {
  $("#btnLanDiag").addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    runLanDiagnostics();
  });
}
if ($("#btnLanCombo")) {
  $("#btnLanCombo").addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    lanComboAction();
  });
}
$("#optStep").addEventListener("change", (ev) => {
  S.singleStep = ev.target.checked;
  localStorage.setItem("gd_step", S.singleStep ? "1" : "0");
});

function renderSettingsStatus(s) {
  if (booting()) {
    const map = { "#capDev": "连接中…", "#capFps": "连接中…", "#capSignal": "连接中…",
                  "#padConn": "连接中…", "#padLink": "连接中…", "#hostBoard": "连接中…" };
    Object.entries(map).forEach(([k, v]) => { const el = $(k); if (el && (el.textContent === "—" || el.textContent === "未连接")) el.textContent = v; });
  }
  const cap = s.capture || {}, pad = s.pad || {}, host = s.host || {}, board = s.board || {};
  const capOk = !!(cap.running && cap.signal);
  $("#capState").className = "st " + (capOk ? "ok" : (cap.running ? "on" : ""));
  $("#capState").querySelector("i").className = "";
  $("#capState").innerHTML = `<i></i>${capOk ? "有画面" : (cap.running ? "黑帧" : "未启动")}`;
  $("#capDev").textContent = cap.running ? `${cap.index ?? 0} · ${cap.backend || "自动"} · ${(cap.size || []).join("×")}` : (cap.error || "未启动");
  $("#capFps").textContent = cap.running ? `${cap.fps || 0} fps · 已收 ${cap.frames || 0} 帧` : "—";
  $("#capSignal").textContent = cap.signal ? "有画面" : (cap.running ? `黑帧 · 亮度 ${cap.luma ?? 0}` : "—");

  $("#padState").className = "st " + (!pad.connected ? "" : ((s.engine || {}).running ? "ok" : "on"));
  $("#padState").innerHTML = `<i></i>${pad.connected ? "已连接" : "未连接"}`;
  $("#padSvc").textContent = `${pad.host || "127.0.0.1"}:${pad.port || 47800}`;
  $("#padLink").textContent = pad.connected ? (pad.link === "bluetooth" ? "蓝牙（板子插 NS）" : String(pad.link || "—")) : "—";
  $("#padConn").textContent = pad.connected ? "已连接" : (pad.error ? String(pad.error).slice(0, 34) : "未连接");
  const svc = s.pad_service || {};
  $("#padSvcState").textContent = svc.running ? `运行中 · pid ${svc.pid || "—"}`
    : (svc.port_open ? "已有外部服务在跑（pokeldn 桌面端）" : (svc.last_error || "未运行"));
  const startBtn = $("#btnPadSvcStart"), stopBtn = $("#btnPadSvcStop");
  if (startBtn) startBtn.disabled = !!svc.port_open;
  if (stopBtn) stopBtn.disabled = !svc.running || !svc.owned;

  const lan = currentHostLan();
  const auth = S.hostAuth || {};
  const mismatch = hostModeMismatch(host);
  const linkInfo = lanLinkInfo(host, lan);
  const lastNoBrowse = !!(lan && !host.running && host.lan_stage === "no_browse");
  const hostErrorText = String(host.error || "").trim();
  const lastHostError = !!(lan && !host.running && hostErrorText && !lastNoBrowse);
  let hostStateText = "";
  let hostStateClass = "";
  if (host.running) {
    if (mismatch) {
      hostStateText = "当前房间仍是旧方式，需重开";
      hostStateClass = "warn";
    } else if (lan) {
      hostStateText = `本地局域网开房 · ${linkInfo.text}`;
      hostStateClass = linkInfo.tone === "ok" ? "ok" : (linkInfo.tone === "info" ? "on" : "warn");
    } else {
      hostStateText = "板子开房运行中";
      hostStateClass = "ok";
    }
  } else if (lan) {
    if (lastNoBrowse) {
      hostStateText = "上次没收到 Switch 广播";
      hostStateClass = "warn";
    } else if (lastHostError) {
      hostStateText = "上次开房失败";
      hostStateClass = "warn";
    } else if (auth.state === "ok") {
      hostStateText = "本地局域网开房可启动";
      hostStateClass = "ok";
    } else if (auth.state === "need_admin") {
      hostStateText = "本地局域网开房需管理员授权";
      hostStateClass = "warn";
    } else if (auth.state === "error") {
      hostStateText = "本地局域网权限检查失败";
      hostStateClass = "warn";
    } else {
      hostStateText = "正在检查本地局域网权限";
      hostStateClass = "on";
    }
  } else {
    hostStateText = board.online ? "板子开房已就绪" : "板子开房未就绪";
    hostStateClass = board.online ? "on" : "";
  }
  $("#hostState").className = "st " + hostStateClass;
  $("#hostState").innerHTML = `<i></i>${esc(hostStateText)}`;
  $("#hostBoard").textContent = lan ? "本地局域网开房不需要板子"
    : (board.online ? `${board.device}${board.native_s3 ? " · S3 原生" : ""}${board.radio ? " · 串口 " + board.radio : ""}` : (board.error || "未检测到"));
  $("#hostKeys").textContent = lan ? "本地局域网开房不需要"
    : (board.keys_ok ? "已找到" : (board.keys_path ? "缺失：" + board.keys_path : "缺失"));
  const fl = s.flash || {};
  const fEl = $("#flashState");
  if (fEl) {
    fEl.textContent = fl.running ? `烧录中… ${fl.progress || ""}`
      : (fl.done ? (fl.ok ? "上次烧录成功" : "上次失败：" + (fl.error || "")) : "未烧录");
    fEl.className = fl.running ? "warn" : (fl.done ? (fl.ok ? "ok" : "bad") : "");
  }
  const fb = $("#btnFlashPad");
  if (fb) fb.disabled = !!fl.running;
  $("#btnNextStep").disabled = !((s.engine || {}).running && (s.engine || {}).single_step);
  $$("#keys button").forEach((b) => { b.disabled = !pad.connected; });
}

/* 设置页按钮 */
const bind = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };

bind("#swTheme", (ev) => {
  const dark = document.documentElement.dataset.theme === "dark";
  applyTheme(dark ? "light" : "dark");
});
bind("#btnQuit", async () => {
  const e = (S.state || {}).engine || {};
  if (!await askConfirm("退出程序", e.running ? "任务还在运行，确定退出并停止所有后台？" : "确定退出程序？", "退出", "取消")) return;
  try { await api("quit"); } catch (err) { toast(err.message, true); }
  setTimeout(() => { try { window.close(); } catch (err) {} }, 500);
});
bind("#btnRefreshUi", () => location.reload());
bind("#btnAllLogs2", () => openDrawer("logs"));
bind("#btnPad", () => openDrawer("keys"));
bind("#btnKeysDir2", () => api("folder", ["keys"]));

bind("#btnCapStart", () => actBtn("#btnCapStart", "启动中…", async () => {
  try { await apiOk("capture_start"); toast("采集已启动，正在出画面…"); }
  catch (e) { toast("采集启动失败：" + e.message, true); }
  refreshState();
}));
bind("#btnCapRestart", () => actBtn("#btnCapRestart", "重连中…", async () => {
  try { await apiOk("capture_restart"); toast("正在重连采集卡，约 20 秒"); }
  catch (e) { toast("重连失败：" + e.message, true); }
  refreshState();
}));
bind("#btnCapSave", async () => {
  try { const r = await api("capture_save"); toast(r.path ? "已保存：" + r.path : "没有画面", !r.path); }
  catch (e) { toast(e.message, true); }
});
async function loadWindowList() {
  const sel = $("#capWindowList");
  if (!sel) return;
  try {
    const r = await api("list_windows");
    const cur = ($("#setCapWindow").value || "").trim();
    const items = r.items || [];
    sel.innerHTML = `<option value="">（手动输入标题）</option>` +
      items.map((it) => `<option value="${esc(it.title)}">${esc(it.title)} · ${it.w}×${it.h}</option>`).join("");
    sel.value = items.some((it) => it.title === cur) ? cur : "";
  } catch (err) { /* 拿不到就保持手动输入 */ }
}

bind("#btnWinList", () => actBtn("#btnWinList", "刷新中…", async () => {
  try { await loadWindowList(); toast("窗口列表已刷新"); }
  catch (e) { toast("刷新失败：" + e.message, true); }
}));
$("#capWindowList").addEventListener("change", (ev) => {
  if (!ev.target.value) return;
  $("#setCapWindow").value = ev.target.value;
  scheduleSave();
});
setTimeout(loadWindowList, 1500);

// 心跳：窗口关掉后后台 12 秒内自动退出（不会再有残留进程）
setInterval(() => { api("ping").catch(() => {}); }, 2500);
api("ping").catch(() => {});

// 还在跑任务时关窗口，先确认
window.addEventListener("beforeunload", (ev) => {
  const e = (S.state || {}).engine || {};
  if (e.running) {
    ev.preventDefault();
    ev.returnValue = "任务还在运行，确定退出？";
  }
});

bind("#btnFlashPad", async () => {
  const img = ($("#setFlashImage").value || "").trim();
    if (!await askConfirm("烧录板子", "会先停手柄服务、板子会重启。确定现在烧？", "烧录", "取消")) return;
  try {
    const r = await api("board_flash", [img, ""]);
    toast(r.ok ? "开始烧录…" : (r.error || "烧录没起来"), !r.ok);
  } catch (e) { toast(e.message, true); }
});

bind("#btnKeysDir", async () => {
  try { await api("folder", ["keys"]); }
  catch (e) { toast(e.message, true); }
});

bind("#btnCapFind", async () => {
  try {
    toast("正在逐个试设备（含 OBS 虚拟摄像头），最多约 30 秒…");
    const r = await api("capture_autodetect");
    if (r && r.ok) toast(`已切到设备 ${r.index}（${r.backend}，亮度 ${r.mean}）`);
    else toast("没找到能出画面的设备：OBS 虚拟摄像机开了吗？", true);
  } catch (e) { toast(e.message, true); }
});

bind("#btnCapProbe", async () => {
  try {
    const r = await api("capture_probe");
    const good = (r.good || []).map((g) => `${g.index}/${g.backend}`).join("、");
    toast(good ? "可用：" + good : "0-3 号都没有画面", !good);
  } catch (e) { toast(e.message, true); }
});
bind("#btnPadConnect", () => actBtn("#btnPadConnect", "连接中…", async () => {
  try { await apiOk("pad_connect"); toast("已向手柄服务发起连接"); }
  catch (e) { toast("连接失败：" + e.message, true); }
  refreshState();
}));
bind("#btnPadTest", () => padTap("A"));
bind("#btnPadSvcStart", () => actBtn("#btnPadSvcStart", "启动中…", async () => {
  try {
    const r = await apiOk("pad_service_start");
    toast(r.note || "手柄服务已启动，正在等板子连接…");
    setTimeout(async () => {
      await refreshState();
      if (!padConnected()) toast("手柄板子还没连上：检查通电 / 蓝牙 / 串口", true);
    }, 4000);
  } catch (e) { toast("启动失败：" + e.message, true); }
}));
bind("#btnPadSvcStop", () => actBtn("#btnPadSvcStop", "停止中…", async () => {
  try { await apiOk("pad_service_stop"); toast("手柄服务已停止"); }
  catch (e) { toast("停止失败：" + e.message, true); }
  refreshState();
}));
bind("#btnHostCheck", async () => {
  try {
    const r = await api("host_check");
    const lan = currentHostLan();
    const ok = r.deps && r.script && (lan || r.keys);
    toast(ok ? (lan ? "本地局域网开房环境就绪" : "板子开房环境就绪")
      : (r.error || (lan ? "本地局域网开房环境有问题" : "板子开房环境有问题")), !ok);
  } catch (e) { toast(e.message, true); }
});
bind("#btnHostProbe", async () => {
  try { const r = await api("host_probe"); toast(r.hint || "诊断完成"); } catch (e) { toast(e.message, true); }
});
bind("#btnHostStart", () => {
  if (!S.currentId) { toast("先选一只神兽", true); return; }
  if (currentHostLan() && !lanAuthReady()) {
    toast("本地局域网开房权限还没放行，先点右侧「申请授权」", true);
    return;
  }
  return actBtn("#btnHostStart", "开房中…", async () => {
        try { await apiOk("host_start", [S.currentId]); toast(hostModeLabel() + "已启动"); }
    catch (e) { toast("开房失败：" + e.message, true); }
    refreshState();
  });
});
bind("#btnHostStop", () => actBtn("#btnHostStop", "关闭中…", async () => {
  try { await apiOk("host_stop"); toast("房间已关闭"); }
  catch (e) { toast("关闭失败：" + e.message, true); }
  refreshState();
}));
bind("#btnNextStep", () => actBtn("#btnNextStep", "走一步…", async () => {
  try { await apiOk("engine_step"); toast("已走一步"); }
  catch (e) { toast("单步失败：" + e.message, true); }
}));
bind("#btnLogDir", () => api("folder", ["logs"]).catch((e) => toast(e.message, true)));
bind("#btnLogDir2", () => api("folder", ["logs"]).catch((e) => toast(e.message, true)));
bind("#btnBossJudgeDir", () => api("folder", ["boss_judge"]).catch((e) => toast(e.message, true)));
bind("#btnClearLogs", async () => {
  try { await api("clear_logs"); S.logs = []; renderLogDrawer(); toast("本页日志已清空"); }
  catch (e) { toast(e.message, true); }
});
bind("#btnLogsManage", () => openDrawer("logs"));
bind("#btnDiagnosticsClean", () => openDrawer("logs"));
bind("#btnDiagnosticsClean2", cleanDiagnostics);
bind("#btnStoragePurge", purgeStorageByPolicy);
bind("#btnDiagToggleAll", toggleAllDiagScopes);
bind("#btnLogPeekClose", hideLogPeek);
{
  const filesEl = $("#logFiles");
  if (filesEl) filesEl.addEventListener("click", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest("[data-log-file]") : null;
    if (btn) viewLogFile(btn.getAttribute("data-log-file") || "");
  });
}
{
  const sumEl = $("#logStorageSummary");
  if (sumEl) sumEl.addEventListener("change", (ev) => {
    const box = ev.target && ev.target.closest ? ev.target.closest(".diag-check") : null;
    if (!box) return;
    const key = box.getAttribute("data-scope") || "";
    if (box.checked) _diagSelected.add(key); else _diagSelected.delete(key);
    syncDiagButtons();
  });
}

/* ---------------- 抽屉 ---------------- */
function openDrawer(kind) {
  const sm = $("#page-settings");
  if (sm && !sm.hidden) closeSettings(true);
  S.drawer = kind;
  $("#drawerTitle").textContent = kind === "vision" ? "识别调试" : (kind === "keys" ? "手动按键" : "全部日志");
  $("#drawerVision").hidden = kind !== "vision";
  $("#drawerKeys").hidden = kind !== "keys";
  $("#drawerLogs").hidden = kind !== "logs";
  $("#drawer").classList.add("show");
  $("#dmask").classList.add("show");
  $("#drawer").setAttribute("aria-hidden", "false");
  if (kind === "logs") { renderLogDrawer(); refreshLogInfo(); }
  if (kind === "vision") { setupCanvas(); pollProbe(); }
}
function closeDrawer() {
  S.drawer = "";
  hideLogPeek();
  $("#drawer").classList.remove("show");
  $("#dmask").classList.remove("show");
  $("#drawer").setAttribute("aria-hidden", "true");
  S.rect = null;
  drawSel();
}
$("#drawerClose").addEventListener("click", closeDrawer);
$("#dmask").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { closeDrawer(); closePop(); } });

/* 空格 = 主按钮（开始 / 运行中为结束停止）。输入框里打字、抽屉打开时不抢 */
document.addEventListener("keydown", (ev) => {
  if (ev.code !== "Space" || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const t = ev.target;
  if (t && t.closest && t.closest("input,textarea,select,button,a,[contenteditable]")) return;
  if (S.drawer) return;
  ev.preventDefault();
  const b = $("#btnPrimary");
  if (b && !b.disabled) b.click();
});

bindSpriteButtons();
bindUpdateButtons();

// 启动后后台静默检查更新：有新版本只在设置图标上打标记，不弹窗、不提示失败
function setUpdateBadge(ver) {
  const b = document.getElementById("btnSettings");
  if (!b) return;
  b.classList.add("has-update");
  b.title = `设置 · 发现新版本 v${ver}`;
  if (!b.querySelector(".updot")) {
    const dot = document.createElement("i");
    dot.className = "updot";
    b.appendChild(dot);
    const pill = document.createElement("span");
    pill.className = "uppill";
    pill.textContent = "新版本";
    b.appendChild(pill);
  }
}
async function silentUpdateCheck() {
  if (S._silentUpdDone) return;
  S._silentUpdDone = true;
  try {
    const r = await api("update_check", undefined, 45000);
    if (r && r.ok && r.has_update) setUpdateBadge(String(r.latest || ""));
  } catch (e) { /* 网络不好时保持安静，用户可在设置里手动检查 */ }
}
setTimeout(silentUpdateCheck, 12000);

// 设置页自适应：按窗口宽度整体缩放（和用户的手动界面缩放相乘后仍保持在窗口内）
function applySettingsScale() {
  const uz = parseFloat(getComputedStyle(document.body).zoom) || 1;
  const z = Math.max(0.78, Math.min(1.45, window.innerWidth / 1217)) / uz;
  document.documentElement.style.setProperty("--sz", z.toFixed(3));
}
window.addEventListener("resize", () => { applySettingsScale(); syncRunActionsDock(); positionSbar(); });
applySettingsScale();

/* 0.4.15-v1 极小窗口：窗口矮于 820 或窄于 760 时，把运行页“开始/观察/停止”按钮条
   挂到 body 下固定在窗口底部。卡片上有入场动画的 transform，position:fixed 在卡片
   内部会被卡片当成参照物，所以必须真的挪出来；回到大窗口再放回原位。 */
function syncRunActionsDock() {
  const page = document.getElementById("page-run");
  let pacts = document.querySelector("#page-run .pacts") || document.querySelector("body > .pacts.pacts-dock");
  if (!page || !pacts) return;
  const home = pacts._home || (pacts._home = document.querySelector("#page-run .runactions"));
  if (!home) return;
  const dock = document.documentElement.dataset.mini === "0"
    && page.classList.contains("on")
    && (window.innerWidth <= 760 || window.innerHeight <= 820);
  if (dock) {
    if (pacts.parentElement !== document.body) {
      pacts.classList.add("pacts-dock");
      document.body.appendChild(pacts);
    }
  } else if (pacts.parentElement === document.body) {
    pacts.classList.remove("pacts-dock");
    home.appendChild(pacts);
  }
  // 占位高度：固定条会盖住页面底部，给运行页留出空间
  page.classList.toggle("pacts-docked", pacts.parentElement === document.body);
}
syncRunActionsDock();
bindLocalUpdate();
refreshSpriteStatus().catch(() => {});
refreshUpdateStatus().catch(() => {});

bind("#btnNotifyTest", async () => {
  const nt = $("#btnNotifyTest");
  if (!nt || nt.dataset.busy === "1") return;
  const old = nt.textContent;
  nt.dataset.busy = "1"; nt.disabled = true; nt.textContent = "发送中…";
  try {
    if (!S.settingsLoaded) await fillSettings();
    await api("save_settings", [collectSettings()]);
    const r = await api("notify_test");
    if (r && r.ok === false) toast("测试发送失败：" + (r.error || "未知错误"), true);
    else toast("测试邮件已发送，去 QQ 邮箱看看");
  } catch (err) {
    toast("测试发送失败：" + err.message, true);
  } finally {
    delete nt.dataset.busy; nt.disabled = false; nt.textContent = old;
  }
});
bind("#btnVision", () => openDrawer("vision"));
bind("#btnKeys", () => openDrawer("keys"));
bind("#btnAllLogs", () => openDrawer("logs"));

function renderLogDrawer() {
  const rows = S.logs.slice(-300);
  const el = $("#logList");
  const prevTop = el.scrollTop;
  const nearBottom = prevTop + el.clientHeight >= el.scrollHeight - 24;
  el.innerHTML = rows.map((r) => {
    const lv = String(r.level || "").toLowerCase();
    const cls = /error/.test(lv) ? "error" : (/warn/.test(lv) ? "warn" : (/ok/.test(lv) ? "ok" : (/act/.test(lv) ? "act" : (/dry/.test(lv) ? "dry" : ""))));
    const msg = friendlyLog(r.message);
    if (!msg) return "";
    return `<div class="lg ${cls}"><time>${esc(r.time)}</time><span>${esc(msg)}</span></div>`;
  }).join("") || `<div class="empty">还没有日志</div>`;
  // 翻看历史时不跳走；在底部时才跟随最新
  el.scrollTop = nearBottom ? el.scrollHeight : prevTop;
}

function hideLogPeek() {
  const box = $("#logPeek");
  if (box) box.hidden = true;
  const text = $("#logPeekText");
  if (text) text.textContent = "";
}

let _diagSelected = new Set();

function syncDiagButtons() {
  const info = S.logInfo || {};
  const items = info.items || [];
  const valid = new Set(items.filter((x) => x.cleanable).map((x) => x.key));
  for (const k of [..._diagSelected]) if (!valid.has(k)) _diagSelected.delete(k);
  const btn = $("#btnDiagnosticsClean2");
  const toggle = $("#btnDiagToggleAll");
  const running = !!(info.running || _cleanRunning);
  if (btn) {
    btn.disabled = running || _diagSelected.size === 0;
    btn.textContent = _diagSelected.size ? `清理所选分类（${_diagSelected.size}）` : "清理所选分类";
  }
  if (toggle) {
    const allOn = valid.size > 0 && _diagSelected.size === valid.size;
    toggle.textContent = allOn ? "取消全选" : "全选可清理";
    toggle.disabled = running || valid.size === 0;
  }
}

function toggleAllDiagScopes() {
  const items = ((S.logInfo || {}).items || []).filter((x) => x.cleanable);
  const allOn = items.length > 0 && _diagSelected.size === items.length;
  _diagSelected = allOn ? new Set() : new Set(items.map((x) => x.key));
  renderLogInfo(S.logInfo || {});
}

function renderLogInfo(info) {
  const sum = $("#logStorageSummary");
  const filesEl = $("#logFiles");
  if (!sum || !filesEl) return;
  const items = (info && info.items) || [];
  const cleanItems = items.filter((x) => x.cleanable);
  for (const k of [..._diagSelected]) if (!cleanItems.some((x) => x.key === k)) _diagSelected.delete(k);
  const cleanBytes = cleanItems.reduce((a, x) => a + Number(x.bytes || 0), 0);
  const rows = items.map((x) => {
    const desc = x.desc ? `<small>${esc(x.desc)}</small>` : "";
    const usage = `<b>${fmtStorage(x.bytes)}</b><i>${Number(x.files || 0)} 个文件</i>`;
    if (x.cleanable) {
      return `<label class="logstat clean pick">` +
        `<input type="checkbox" class="diag-check" data-scope="${esc(x.key)}"${_diagSelected.has(x.key) ? " checked" : ""}>` +
        `<span class="diag-info"><strong>${esc(x.label)}</strong>${desc}</span>${usage}</label>`;
    }
    return `<div class="logstat keep"><span class="diag-info"><strong>${esc(x.label)}</strong>${desc}</span>${usage}</div>`;
  }).join("");
  const selectedBytes = cleanItems.filter((x) => _diagSelected.has(x.key))
    .reduce((a, x) => a + Number(x.bytes || 0), 0);
  sum.innerHTML = `<div class="logsum-h"><span>可勾选清理 <small>${_diagSelected.size ? `已选 ${fmtStorage(selectedBytes)}` : `合计 ${fmtStorage(cleanBytes)}`}</small></span>` +
    `<b>${info && info.running ? "自动化运行中" : "未勾选的不会删除"}</b></div>${rows}` +
    `<div class="vhint">${info && info.running ? "自动化正在运行：请先停止再清理（对话采集可单独关闭，判定截图可随时切换）。" : "只删除已勾选的分类；标注「保留」的项不会动。正在选用的更新包会保留，本页日志可用上方按钮单独清空。"}</div>`;
  const files = (info && info.files) || [];
  filesEl.innerHTML = files.length ? files.map((f) => {
    const view = f.viewable
      ? `<button class="sub xs" data-log-file="${esc(f.rel)}" type="button">查看</button>` : "";
    return `<div class="logfile"><span class="lname" title="${esc(f.rel)}">${esc(f.rel)}</span>` +
      `<span class="lsize">${fmtStorage(f.bytes)}</span>${view}</div>`;
  }).join("") : `<div class="empty">还没有磁盘日志</div>`;
  syncDiagButtons();
}

async function refreshLogInfo() {
  try {
    const info = await api("logs_info");
    S.logInfo = info;
    renderLogInfo(info);
    return info;
  } catch (err) {
    const el = $("#logStorageSummary");
    if (el) el.textContent = "统计日志占用失败：" + err.message;
    return null;
  }
}

/* 按保留策略清理旧数据：后端后台执行，这里只负责发起和提示 */
async function purgeStorageByPolicy() {
  const btn = $("#btnStoragePurge");
  if (btn) btn.disabled = true;
  try {
    const r = await api("storage_purge");
    if (r && r.ok) {
      const p = r.policy || {};
      toast(`已开始清理：对话留最近 ${p.dialog_days ?? 3} 天、判定图留 ${p.boss_judge_days ?? 7} 天、更新包留最近 ${p.updates_keep_zips ?? 2} 个`);
      setTimeout(() => { try { refreshLogInfo(); } catch (e) {} }, 15000);
    } else {
      toast((r && r.error) || "清理没执行", true);
    }
  } catch (e) {
    toast("清理失败：" + (e.message || e), true);
  } finally {
    if (btn) setTimeout(() => { btn.disabled = false; }, 3000);
  }
}

async function viewLogFile(rel) {
  try {
    const r = await api("log_tail", [rel, 65536]);
    if (!r || r.ok === false) {
      toast((r && r.error) || "读取日志失败", true);
      return;
    }
    const box = $("#logPeek");
    const name = $("#logPeekName");
    const text = $("#logPeekText");
    if (box) box.hidden = false;
    if (name) name.textContent = r.rel + (r.truncated ? " · 末尾 64 KB" : "");
    if (text) text.textContent = r.text || "(空)";
  } catch (err) {
    toast("读取日志失败：" + err.message, true);
  }
}

let _cleanRunning = false;

function showCleanProgress(label = "准备中…") {
  const box = $("#cleanProgress");
  if (!box) return;
  box.hidden = false;
  const status = $("#cleanStatus");
  if (status) status.textContent = label;
  const bar = $("#cleanBar");
  if (bar) bar.style.width = "0%";
  const num = $("#cleanNum");
  if (num) num.textContent = "";
}

function renderCleanProgress(st) {
  const total = Math.max(0, Number(st && st.total_bytes) || 0);
  const done = Math.min(total, Math.max(0, Number(st && st.done_bytes) || 0));
  const pct = total > 0 ? Math.min(100, Math.round(done / total * 100)) : (st && st.running ? 0 : 100);
  const bar = $("#cleanBar");
  if (bar) bar.style.width = pct + "%";
  const status = $("#cleanStatus");
  if (status) status.textContent = (st && st.label) || (st && st.running ? "正在清理…" : "清理完成");
  const num = $("#cleanNum");
  if (num) {
    num.textContent = total > 0
      ? `${pct}% · ${fmtStorage(done)} / ${fmtStorage(total)}`
      : (st && st.running ? "正在统计文件数量…" : "没有可清理的诊断文件");
  }
}

function hideCleanProgress() {
  const box = $("#cleanProgress");
  if (box) box.hidden = true;
}

async function cleanDiagnostics() {
  if (_cleanRunning) return;
  const eng = (S.state && S.state.engine) || {};
  if (eng.running) {
    toast("自动化正在运行，先停止后再清理诊断文件", true);
    return;
  }
  const info = S.logInfo;
  const cleanItems = ((info && info.items) || []).filter((x) => x.cleanable);
  const selected = cleanItems.filter((x) => _diagSelected.has(x.key));
  if (!selected.length) {
    toast("请先勾选要清理的分类（例如只勾「神兽判定截图」）");
    return;
  }
  const selectedBytes = selected.reduce((a, x) => a + Number(x.bytes || 0), 0);
  const ok = await askConfirm(
    "清理所选分类",
    `只清理以下已勾选的分类：\n${selected.map((x) => `· ${x.label}`).join("\n")}` +
    (selectedBytes > 0 ? `\n共约 ${fmtStorage(selectedBytes)}` : "") + "。\n\n" +
    "不会删除未勾选的分类，也不会动真实闪光截图、宝可梦图片、方案、统计、备份和设置。\n\n确定清理？",
    "清理所选", "取消",
  );
  if (!ok) return;
  _cleanRunning = true;
  showCleanProgress("准备清理…");
  syncDiagButtons();
  try {
    const scopeKeys = selected.map((x) => x.key);
    await apiOk("start_clear_diagnostics", [scopeKeys]);
    let st = null;
    const started = Date.now();
    while (Date.now() - started < 600000) {
      await sleepMs(350);
      st = await api("diagnostics_clean_status");
      renderCleanProgress(st);
      if (!st.running) break;
    }
    if (!st) throw new Error("没有收到清理状态");
    if (st.running) throw new Error("清理仍在后台进行，请稍后重新打开日志查看结果");
    if (st.error) throw new Error(st.error);
    const r = st.result || {};
    if (scopeKeys.includes("logs")) { S.logs = []; hideLogPeek(); }
    _diagSelected.clear();
    renderLogDrawer();
    await refreshLogInfo();
    let msg = `已清理 ${Number(r.removed || 0)} 个文件，释放 ${fmtStorage(r.bytes)}`;
    if (r.truncated) msg += `；${r.truncated} 个正在使用的日志已清空`;
    if (r.failed) msg += `；${r.failed} 个文件正在使用，停止后重试`;
    if (r.kept) msg += "；已保留正在选择的更新包";
    toast(msg);
  } catch (err) {
    toast("清理失败：" + err.message, true);
  } finally {
    _cleanRunning = false;
    hideCleanProgress();
    syncDiagButtons();
  }
}

/* ---------------- 识别调试 ---------------- */
function setupCanvas() {
  const img = $("#vPrev"), cv = $("#vCanvas");
  const fit = () => {
    cv.width = img.clientWidth || 1;
    cv.height = img.clientHeight || 1;
    drawSel();
  };
  img.onload = fit;
  window.addEventListener("resize", fit);
  fit();
}

let _drag = null;
function canvasPoint(ev) {
  const cv = $("#vCanvas"), r = cv.getBoundingClientRect();
  return { x: ev.clientX - r.left, y: ev.clientY - r.top, w: r.width, h: r.height };
}

$("#vCanvas").addEventListener("mousedown", (ev) => {
  ev.preventDefault();
  const p = canvasPoint(ev);
  _drag = { x0: p.x, y0: p.y, x: p.x, y: p.y };
  drawSel(_drag);
});
window.addEventListener("mousemove", (ev) => {
  if (!_drag) return;
  const p = canvasPoint(ev);
  _drag.x = Math.max(0, Math.min(p.w, p.x));
  _drag.y = Math.max(0, Math.min(p.h, p.y));
  drawSel(_drag);
});
window.addEventListener("mouseup", () => {
  if (!_drag) return;
  const d = _drag;
  _drag = null;
  const cv = $("#vCanvas");
  const x = Math.min(d.x0, d.x), y = Math.min(d.y0, d.y), w = Math.abs(d.x - d.x0), h = Math.abs(d.y - d.y0);
  if (w < 6 || h < 6) { S.rect = null; drawSel(); $("#btnSample").disabled = true; $("#vHint").textContent = "框太小了，再拖一次"; return; }
  const kx = 1920 / cv.width, ky = 1080 / cv.height;
  S.rect = [Math.round(x * kx), Math.round(y * ky), Math.round(w * kx), Math.round(h * ky)];
  $("#btnSample").disabled = false;
  $("#vHint").textContent = `已选 ${S.rect[2]}×${S.rect[3]}（原图坐标 ${S.rect[0]},${S.rect[1]}）→ 填名字后采样`;
  drawSel(d);
});

function drawSel(d) {
  const cv = $("#vCanvas");
  if (!cv) return;
  const ctx = cv.getContext("2d");
  ctx.clearRect(0, 0, cv.width, cv.height);
  if (!d) return;
  const x = Math.min(d.x0, d.x), y = Math.min(d.y0, d.y), w = Math.abs(d.x - d.x0), h = Math.abs(d.y - d.y0);
  const cs = getComputedStyle(document.documentElement);
  ctx.fillStyle = (cs.getPropertyValue("--brand-dim") || "").trim() || "rgba(124,108,255,.18)";
  ctx.fillRect(x, y, w, h);
  ctx.strokeStyle = (cs.getPropertyValue("--brand") || "").trim() || "#7C6CFF";
  ctx.lineWidth = 2;
  ctx.strokeRect(x + 1, y + 1, w - 2, h - 2);
}

$("#btnSample").addEventListener("click", async () => {
  if (!S.rect) return;
  const name = $("#vName").value.trim();
  if (!name) { toast("先填标签名", true); $("#vName").focus(); return; }
  try {
    await api("label_sample", [name, S.rect[0], S.rect[1], S.rect[2], S.rect[3], Number($("#vTh").value) || 94]);
    toast("已采样：" + name);
    S.rect = null;
    drawSel();
    $("#btnSample").disabled = true;
    $("#vHint").textContent = "采样成功，可以接着框下一个";
    $("#vName").value = "";
    pollProbe();
  } catch (err) { toast(err.message, true); }
});

$("#btnReloadLabels").addEventListener("click", async () => {
  try { const r = await api("labels_reload"); toast(`已重载 ${ (r.labels || []).length } 个标签`); pollProbe(); }
  catch (err) { toast(err.message, true); }
});

function renderScores(scores) {
  const rows = Object.entries(scores).sort((a, b) => b[1].score - a[1].score).slice(0, 12);
  $("#vCount").textContent = `${Object.keys(scores).length} 个标签`;
  $("#vScores").innerHTML = rows.map(([k, v]) => {
    const hit = v.score >= (v.threshold ?? 94);
    const pct = Math.max(2, Math.min(100, Math.round(v.score)));
    return `<div class="scorerow ${hit ? "hit" : ""}"><span>${esc(k)}</span>
      <div class="track"><i style="width:${pct}%"></i></div><em>${Math.round(v.score)}</em></div>`;
  }).join("") || `<div class="empty">没有得分（先确认采集有画面）</div>`;
}

/* 手动按键 */
$("#keys").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button[data-k]");
  if (!b || b.disabled) return;
  b.classList.add("hot");
  setTimeout(() => b.classList.remove("hot"), 160);
  await padTap(b.dataset.k, true);
});

/* ---------------- 启动 ---------------- */
(function main() {
  const h = (location.hash || "").replace("#", "");
  if (h === "mons") S.page = "plan";
  else if (h === "settings" || h.startsWith("settings/")) S.page = "settings";
    else if (["home", "run", "plan"].includes(h)) S.page = h;
  go(S.page);
  if (S.page === "settings" && h.startsWith("settings/")) {
    const tab = h.split("/")[1];
    setTimeout(() => { try { showSettingsTab(tab); } catch (e) {} }, 40);
  }
  loadProfiles(true);
  refreshState();
  startPreview();
  pollLogs();
})();

























/* ---------------- 摇杆 ---------------- */
function bindStick(id) {
  const box = document.getElementById(id);
  if (!box) return;
  const knob = box.querySelector(".knob");
  let active = false, seq = 0, last = 0;
  const R = () => box.clientWidth / 2 - 12;
  const send = (x, y) => {
    const now = Date.now();
    if (now - last < 55) return;
    last = now;
    api("pad_axis", [box.dataset.side, Number(x.toFixed(2)), Number(y.toFixed(2))]).catch(() => {});
  };
  const move = (ev) => {
    if (!active) return;
    const r = box.getBoundingClientRect();
    let dx = ev.clientX - (r.left + r.width / 2);
    let dy = ev.clientY - (r.top + r.height / 2);
    const max = R(), d = Math.hypot(dx, dy);
    if (d > max) { dx = dx / d * max; dy = dy / d * max; }
    knob.style.transform = `translate(${dx}px, ${dy}px)`;
    send(dx / max, -dy / max);   // 上为正
    ev.preventDefault();
  };
  const up = () => {
    if (!active) return;
    active = false;
    knob.style.transform = "translate(0,0)";
    api("pad_axis", [box.dataset.side, 0, 0]).catch(() => {});
  };
  box.addEventListener("pointerdown", (ev) => {
    active = true; box.setPointerCapture(ev.pointerId); move(ev);
  });
  box.addEventListener("pointermove", move);
  box.addEventListener("pointerup", up);
  box.addEventListener("pointercancel", up);
  box.addEventListener("lostpointercapture", up);
}
bindStick("stickL");
bindStick("stickR");

/* ---------------- 运行中：锁设置 / 页面气泡 ---------------- */
const RUNLOCK = ["#capMode", "#capSource", "#capBackend", "#setCapDevice", "#setCapWindow",
  "#setCapIndex", "#setCapSize", "#setCapFps", "#btnCapStart", "#btnCapRestart", "#btnCapFind",
  "#btnPadSvcStart", "#btnPadSvcStop", "#btnFlashPad", "#padAutostart",
  "#hostMode", "#btnHostStart", "#btnHostStop", "#setHostName", "#setHostLeave",
  "#setHostRadio", "#setHostKeys", "#setHostExtra", "#hostAuto", "#setLairTimeout"];
RUNLOCK.forEach((sel) => { const el = $(sel); if (el) el.setAttribute("data-runlock", "1"); });

document.addEventListener("click", (ev) => {
  const t = ev.target.closest("[data-runlock]");
  if (!t) return;
  const e = (S.state || {}).engine || {};
  if (!e.running) return;
  ev.preventDefault();
  ev.stopPropagation();
  toast("正在运行，不允许调试", true);
}, true);

function applyRunLock(s) {
  const running = !!((s.engine || {}).running);
  const page = document.getElementById("page-settings");
  if (page) page.classList.toggle("locked", running);
  const safetyLocked = !!(s.engine && (s.engine.safety_stop || s.engine.boss_shiny_hit));
  const debugBtn = document.getElementById("btnDebugRecover");
  if (debugBtn) {
    debugBtn.disabled = running || safetyLocked || debugBtn.dataset.busy === "1"
      || !!S.debugLanLocalRunning || !!(s.debug_lan && s.debug_lan.running);
    debugBtn.title = safetyLocked ? "已触发神兽安全停手，禁止恢复或重开游戏" : "";
  }
  const lanDbgBtn = document.getElementById("btnDebugLan");
  if (lanDbgBtn) {
    const job = s.debug_lan || {};
    if (job.running) S.debugLanLocalRunning = true;
    else if (S.debugLanLocalRunning && !S.debugLanStarting && !S.debugLanCancelling
      && Date.now() - Number(S.debugLanStartAt || 0) > 2500) {
      S.debugLanLocalRunning = false;
    }
    const viewRunning = !!job.running || !!S.debugLanLocalRunning;
    const stopping = !!S.debugLanCancelling;
    lanDbgBtn.dataset.running = viewRunning ? "1" : "";
    lanDbgBtn.classList.toggle("danger", viewRunning);
    lanDbgBtn.textContent = viewRunning
      ? (stopping ? "正在停止调试…" : "停止调试（重开+局域网）")
      : "调试：重开并开启局域网";
    lanDbgBtn.disabled = !!S.debugLanStarting || stopping
      || (!viewRunning && (running || safetyLocked));
    lanDbgBtn.title = safetyLocked
      ? "已触发神兽安全停手，禁止重开或开启局域网"
      : (viewRunning
        ? (job.message || "调试进行中；再次点击立即停止整个流程")
        : "Home→关闭重开→识别21-1→自动开启局域网→回21-1→进匹配页（不点大家一起挑战）");
  }
  document.querySelectorAll("[data-runlock]").forEach((el) => {
    if (el.matches("input,button,select,textarea")) el.disabled = running;
    el.classList.toggle("locked", running);
  });
}

function renderRunBubble(s) {
  const bub = document.getElementById("runBubble");
  if (!bub) return;
  const e = (s.engine || {}).engine || (s.engine || {});
  const eng = s.engine || {};
  const settingsOpen = !!document.getElementById("page-settings") && !document.getElementById("page-settings").hidden;
  const show = !!eng.running && (S.page !== "run" || settingsOpen);
  bub.hidden = !show;
  if (!show) return;
  const bits = [eng.finish_requested ? "结束停止中" : (eng.paused ? "保护暂歇" : "运行中"), eng.state || "…"];
  bub.textContent = bits.join(" · ");
}

const runBubbleEl = document.getElementById("runBubble");
if (runBubbleEl) {
  runBubbleEl.title = "回到运行界面";
  runBubbleEl.addEventListener("click", () => {
    closeSettings();
    go("run");
  });
}


/* ---------------- 种子池拖到批次 ---------------- */
document.addEventListener("dragstart", (ev) => {
  const t = ev.target.closest(".enct[data-enc]");
  if (!t) return;
  ev.dataTransfer.setData("text/plain", t.dataset.enc);
  ev.dataTransfer.effectAllowed = "copy";
  t.classList.add("dragging");
});
document.addEventListener("dragend", (ev) => {
  const t = ev.target.closest(".enct");
  if (t) t.classList.remove("dragging");
  document.querySelectorAll(".node.drop").forEach((n) => n.classList.remove("drop"));
});
document.addEventListener("dragover", (ev) => {
  const n = ev.target.closest(".node[data-drop]");
  if (!n) return;
  ev.preventDefault();
  ev.dataTransfer.dropEffect = "copy";
  n.classList.add("drop");
});
document.addEventListener("dragleave", (ev) => {
  const n = ev.target.closest(".node[data-drop]");
  if (n && !n.contains(ev.relatedTarget)) n.classList.remove("drop");
});
document.addEventListener("drop", (ev) => {
  const n = ev.target.closest(".node[data-drop]");
  if (!n) return;
  ev.preventDefault();
  n.classList.remove("drop");
  const id = Number(ev.dataTransfer.getData("text/plain") || 0);
  const p = ensureCurrent();
  if (!p || !id) return;
  p.nodes[Number(n.dataset.drop)].encounter = id;
  markDirty();
  renderPlan();
});


/* 固定图标：点一下露出删除，点 × 移除 */
document.addEventListener("click", (ev) => {
  const un = ev.target.closest("[data-unpin]");
  if (un) {
    const cur = ensureCurrent();
    if (cur) {
      cur.nodes[Number(un.dataset.unpin)].encounter = 0;
      markDirty();
      renderPlan();
    }
    ev.stopPropagation();
    ev.preventDefault();
    return;
  }
  const pin = ev.target.closest(".pinned");
  if (pin) {
    pin.classList.toggle("open");
    ev.stopPropagation();
  }
}, true);


/* 精灵球浮层：左/右翻球方向；点空白关闭 */
document.addEventListener("click", (ev) => {
  const d = ev.target.closest(".ballpop [data-balldir]");
  if (!d) return;
  const cur = ensureCurrent();
  if (!cur) return;
  const scope = d.dataset.scope, idx = Number(d.dataset.idx || 0);
  const val = d.dataset.balldir === "left" ? "left" : "right";
  if (scope === "final") cur.final.ball_dir = val;
  else cur.nodes[idx].ball_dir = val;
  markDirty();
  d.parentElement.querySelectorAll("[data-balldir]").forEach((x) => x.classList.toggle("on", x === d));
  ev.stopPropagation();
}, true);

document.addEventListener("click", (ev) => {
  if (!ballPopOpen) return;
  if (ev.target.closest(".ballpop") || ev.target.closest(".ballbtn")) return;
  closeBallPop();
}, true);
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && ballPopOpen) closeBallPop();
});

/* 点球切换 */
document.addEventListener("click", (ev) => {
  const chip = ev.target.closest(".ballpop .ballchip");
  if (!chip) return;
  const cur = ensureCurrent();
  if (!cur) return;
  const scope = chip.dataset.scope, idx = Number(chip.dataset.idx || 0);
  const name = chip.dataset.ball;
  if (scope === "final") cur.final.ball_name = name;
  else cur.nodes[idx].ball_name = name;
  markDirty();
  closeBallPop();
  updateBallBtn(scope, idx);
  ev.stopPropagation();
}, true);
window.addEventListener("resize", () => { if (ballPopOpen) closeBallPop(); });


/* 任何滚动都收起选球浮层 */
document.addEventListener("scroll", () => { if (ballPopOpen) closeBallPop(); }, true);


/* 窄窗口的迷你条：复用主按钮逻辑，只做显示 */
function renderMini(s, e) {
  const st = document.getElementById("mState");
  if (!st) return;
  st.textContent = e.running ? (e.finish_requested ? "结束停止中" : (e.paused ? "保护暂歇" : "运行中")) : "空闲";
  const sub = document.getElementById("mSub");
  if (sub) sub.textContent = ($("#nextText") || {}).textContent || "未开始";
  const runs = document.getElementById("mRuns"), shiny = document.getElementById("mShiny");
  if (runs) runs.textContent = String((S.stats || {}).runs ?? 0);
  if (shiny) shiny.textContent = String((S.stats || {}).shinies ?? 0);
  const run = document.getElementById("mBtnRun");
  if (run) {
    run.textContent = e.running ? (e.finish_requested ? "收尾中" : "结束停止") : "开始";
    if (e.running) run.disabled = false;
    else {
      const rdy = readiness(s || {});
      run.disabled = !(rdy.cap && rdy.pad && rdy.plan && rdy.lanAuth);
    }
  }
  const log = document.getElementById("mLog");
  if (log) {
    const last = (S.logs || []).slice(-3).reverse();
    log.innerHTML = last.map((r) => `<li><i>${fmtClock(r.time)}</i>${esc(String(r.message).slice(0, 60))}</li>`).join("");
  }
}
function fmtClock(t) {
  if (typeof t === "string" && t) return t.length >= 16 ? t.slice(11, 16) : t;
  if (typeof t === "number" && t) {
    const d = new Date(t < 1e12 ? t * 1000 : t);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}
// 旧版 .mini 小窗已移除，小窗按钮统一走 mpRun / mpStop（见 bindMini）
if ($("#mBtnRun")) $("#mBtnRun").addEventListener("click", () => $("#btnPrimary").click());
if ($("#mBtnStop")) $("#mBtnStop").addEventListener("click", () => $("#btnSecondary").click());


/* ===== 小窗口挂机模式 ===== */
/* ===== 极简悬浮窗：两行状态 + 悬停操作 ===== */
function floatStageName(n) {
  return `阶段${Math.max(1, Number(n) || 1)}`;
}

function floatActionText(action) {
  const a = String(action || "").trim();
  if (!a || a === "准备中") return "准备中";
  if (a === "进洞") return "准备进洞";
  if (a === "匹配界面") return "等待匹配";
  if (a === "选租借" || a === "等队友选宝可梦") return "选宝可梦";
  if (a === "选招") return "选招 · 按方案出招";
  if (a === "捕捉") return "捕捉 · 按方案投球";
  if (a === "对战") return "战斗";
  return a.replace(/·/g, " · ");
}

function floatFlowText(e) {
  const s = String((e || {}).state || "").trim();
  if (!s || s === "已暂停" || s === "已停止" || s === "空闲") return "";
  const m = s.match(/^(阶段\s*\d+|最终段)(?:·(.+))?$/);
  if (m) {
    const prefix = m[1].replace(/\s+/g, "");
    if (e && e.finish_requested) return `${prefix} · 正在结束停止…`;
    return `${prefix} · ${floatActionText(m[2])}`;
  }
  // 兼容旧状态文本（正常轮询已全部使用阶段N/最终段）。
  const legacy = s.match(/^第\s*(\d+)\s*批(?:·(.+))?$/);
  if (legacy) return `${floatStageName(legacy[1])} · ${floatActionText(legacy[2])}`;
  switch (s) {
    case "进洞": return "阶段1 · 准备进洞";
    case "匹配界面": return "阶段1 · 等待匹配";
    case "选租借":
    case "等队友选宝可梦": return "阶段1 · 选宝可梦";
    case "最终战": return "最终段 · 准备中";
    case "结算·等提示":
    case "结算": return "最终段 · 结算 · 检查闪光";
    case "结算·等你操作": return "最终段 · 结算 · 等待手动";
    case "闪光·已停": return "最终段 · 结算 · 闪光已停";
    case "闪光·已停（神兽）": return "最终段 · 神兽闪光 · 已停手";
    case "收尾·回洞口":
    case "等待下一轮": return "最终段 · 收尾 · 回洞口";
    case "恢复·重启游戏": return "阶段1 · 恢复 · 重启游戏";
    case "继续·等画面": return "阶段1 · 继续等待画面";
    default:
      if (s.startsWith("单步等待")) return `阶段1 · ${s.replace(/·/g, " · ").replace(/\s+/g, " ").trim()}`;
      return `阶段1 · ${s.replace(/·/g, " · ").replace(/\s+/g, " ").trim()}`;
  }
}

function floatFlowFallback(e) {
  const phase = String((e || {}).phase || "").trim();
  const map = {
    "准备": "准备中", "洞口准备": "准备进洞", "匹配中": "等待匹配", "选租借": "选宝可梦",
    "分岔选路": "选路", "战斗中": "战斗", "处理宝可梦": "捕捉", "事件": "事件",
    "结算": "结算 · 检查闪光", "收尾": "收尾 · 回洞口",
  };
  return `阶段1 · ${map[phase] || "准备中"}`;
}

function floatPercent(e) {
  if (!e || !e.running) return 0;
  let pct = e.timing_done ? 100 : Math.max(0, Math.min(99, Number(e.progress || 0)));
  return Math.round(pct);
}

function rememberFloatState(e) {
  e = e || {};
  const err = String(e.error || "").trim();
  // 异常停止亮红灯后保持告警，直到任务真正恢复运行（不靠清掉错误文字或暂停清除）。
  if (!e.running && !!err && !e.boss_shiny_hit) S.floatAlert = true;
  if (e.running && !err) S.floatAlert = false;
  if (e.running && !e.paused) {
    const flow = floatFlowText(e);
    // 进度、趟数、秒数是实时数据，即使流程文字临时为空也必须继续更新缓存；
    // 否则界面会一直复用启动时那份 0% / 00:00:00。
    S.floatCache = {
      flow: flow || ((S.floatCache || {}).flow) || floatFlowFallback(e),
      pct: floatPercent(e),
      tripNo: Math.max(1, Number(e.trips || 0) + 1),
      elapsed: Math.max(0, Number(e.elapsed || 0)),
    };
  }
}

function _floatFxEnabled() {
  try { return !window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (e) { return true; }
}

// 状态/流程/数字统一用同一节点做“淡出 → 换字 → 淡入”。时长、回位幅度和最低亮度
// 可按字段微调；时间只做低振幅柔光呼吸，不闪空。每个元素带 token，快速连续刷新时
// 旧动画的异步回调不会覆盖或闪现过期内容。
function setFloatText(el, text, duration = 240, opts = {}) {
  if (!el) return;
  text = String(text == null ? "" : text);
  const prev = el.dataset.value == null ? "" : el.dataset.value;
  if (prev === text) return;
  el.dataset.value = text;
  const token = (el._floatAnimToken || 0) + 1;
  el._floatAnimToken = token;
  if (el._floatAnims) {
    for (const a of el._floatAnims) { try { a.cancel(); } catch (e) { /* 忽略 */ } }
    el._floatAnims = null;
  }
  if (!prev || !_floatFxEnabled() || typeof el.animate !== "function") {
    el.textContent = text;
    return;
  }
  let out;
  const dip = Number.isFinite(opts.dip) ? Math.max(0, Math.min(1, opts.dip)) : 0;
  const move = Number.isFinite(opts.move) ? Math.max(0, opts.move) : 1;
  const outDuration = opts.outDuration || Math.max(110, Math.round(duration * 0.45));
  try {
    out = el.animate([
      { opacity: 1, transform: "translate3d(0,0,0)" },
      { opacity: dip, transform: `translate3d(0,${-move}px,0)` },
    ], { duration: outDuration, easing: "cubic-bezier(.45,.05,.55,.95)", fill: "forwards" });
  } catch (e) {
    el.textContent = text;
    return;
  }
  el._floatAnims = [out];
  out.finished.catch(() => {}).then(() => {
    if (token !== el._floatAnimToken) return;
    // 旧内容透明后才替换成新内容，再缓入；不在可见状态交叉叠字。
    el.textContent = text;
    let inn;
    try {
      inn = el.animate([
        { opacity: dip, transform: `translate3d(0,${move}px,0)` },
        { opacity: 1, transform: "translate3d(0,0,0)" },
      ], { duration: Math.max(160, duration), easing: "cubic-bezier(.22,.61,.36,1)", fill: "both" });
    } catch (e) {
      return;
    }
    el._floatAnims = [out, inn];
    inn.finished.catch(() => {}).then(() => {
      if (token !== el._floatAnimToken) return;
      try { out.cancel(); inn.cancel(); } catch (e) { /* 忽略 */ }
      el._floatAnims = null;
    });
  });
}

// 固定槽位里的数字按字符拆成独立单元；只有字符真的变化时才对该单元做轻柔的
// 明暗淡出／淡入，没有变化的数字位连动画都不会启动，整组字段不闪动、不位移。
function _setFloatCellText(span, text, opts) {
  if (span.textContent === text) return false;
  if (!_floatFxEnabled() || typeof span.animate !== "function") {
    span.textContent = text;
    span.hidden = !text;
    return true;
  }
  const token = (span._floatAnimToken || 0) + 1;
  span._floatAnimToken = token;
  if (span._floatAnims) {
    for (const a of span._floatAnims) { try { a.cancel(); } catch (e) { /* 忽略 */ } }
    span._floatAnims = null;
  }
  const dip = Number.isFinite(opts.dip) ? opts.dip : 0.28;
  const outDuration = opts.outDuration || 96;
  const inDuration = opts.duration || 260;
  let out;
  try {
    out = span.animate([
      { opacity: 1 },
      { opacity: dip },
    ], { duration: outDuration, easing: "cubic-bezier(.45,.05,.55,.95)", fill: "forwards" });
  } catch (e) {
    span.textContent = text;
    return true;
  }
  span._floatAnims = [out];
  out.finished.catch(() => {}).then(() => {
    if (token !== span._floatAnimToken) return;
    span.textContent = text;
    if (!text) {
      // 退位到高位空白：先让旧数字淡出，完全退场后再收起占位，避免突然消失。
      span.hidden = true;
      try { out.cancel(); } catch (e) { /* 忽略 */ }
      span._floatAnims = null;
      return;
    }
    let inn;
    try {
      inn = span.animate([
        { opacity: dip },
        { opacity: 1 },
      ], { duration: inDuration, easing: "cubic-bezier(.22,.61,.36,1)", fill: "both" });
    } catch (e) {
      return;
    }
    span._floatAnims = [out, inn];
    inn.finished.catch(() => {}).then(() => {
      if (token !== span._floatAnimToken) return;
      try { out.cancel(); inn.cancel(); } catch (e) { /* 忽略 */ }
      span._floatAnims = null;
    });
  });
  return true;
}

function setFloatCells(el, cells, opts = {}) {
  if (!el) return 0;
  const previous = el._floatCells;
  if (!previous || previous.length !== cells.length) {
    el.replaceChildren();
    el._floatCells = cells.map((spec) => {
      const span = document.createElement("span");
      span.className = "float-cell" + (spec.digit ? " digit" : "");
      span.textContent = spec.text;
      span.hidden = !spec.text;
      el.appendChild(span);
      return span;
    });
    el.dataset.value = opts.value == null ? cells.map((x) => x.text).join("") : opts.value;
    return 0;
  }
  let changed = 0;
  cells.forEach((spec, i) => {
    // 高位从空白变成数字时先恢复占位，再让新数字淡入；已有低位仍保持同一格。
    if (previous[i].hidden && spec.text) previous[i].hidden = false;
    if (_setFloatCellText(previous[i], spec.text, opts)) changed += 1;
  });
  el.dataset.value = opts.value == null ? cells.map((x) => x.text).join("") : opts.value;
  return changed;
}

function setFloatPercentText(el, pct) {
  const value = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
  const digits = String(value).padStart(3, " ").split("");
  const cells = digits.map((ch) => ({ text: ch === " " ? "" : ch, digit: true }));
  cells.push({ text: "%" });
  return setFloatCells(el, cells, { dip: 0.28, outDuration: 96, duration: 260, value: `${value}%` });
}

function setFloatTripsText(el, tripNo) {
  const n = Math.max(1, Number(tripNo) || 1);
  const cells = [{ text: "第\u00a0" }];
  String(n).padStart(3, " ").split("").forEach((ch) => cells.push({ text: ch === " " ? "" : ch, digit: true }));
  cells.push({ text: "\u00a0趟" });
  return setFloatCells(el, cells, { dip: 0.26, outDuration: 94, duration: 250, value: `第 ${n} 趟` });
}

function setFloatTimeText(el, text) {
  // 固定 HH:MM:SS 八格；冒号和未变化的数字不动，只给变化的数字格做柔和淡出淡入。
  text = String(text == null ? "" : text);
  const cells = Array.from(text).map((ch) => ({ text: ch, digit: /[0-9]/.test(ch) }));
  return setFloatCells(el, cells, { dip: 0.34, outDuration: 96, duration: 260, value: text });
}

function fmtFloatDuration(sec) {
  const total = Math.max(0, Math.round(Number(sec) || 0));
  // 一趟不会超过一小时：只显示分钟:秒，固定五格，不再浪费前两位小时占位。
  const minutes = Math.floor(total / 60);
  return `${String(minutes).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function floatProfileName() {
  try {
    const p = shownProfile();
    return String((p && p.name) || "").replace(/\s+/g, " ").trim();
  } catch (e) {
    return "";
  }
}

function floatDisplayName(name) {
  // CSS 的剩余宽度还会做省略号；这里额外限制异常的长名称，避免占位或刷新开销。
  const chars = Array.from(String(name || ""));
  return chars.length > 12 ? `${chars.slice(0, 11).join("")}…` : chars.join("");
}

function queueFloatNative(name, body, timeoutMs) {
  const run = () => api(name, body, timeoutMs);
  const p = (S._floatQueue || Promise.resolve()).catch(() => {}).then(run);
  S._floatQueue = p.catch(() => {});
  return p;
}

function syncFloatLayout(on) {
  document.documentElement.dataset.float = on ? "1" : "0";
  if (on) document.documentElement.dataset.floatAlpha = "0";
  else delete document.documentElement.dataset.floatAlpha;
  const page = document.getElementById("floatPage");
  if (page) page.hidden = !on;
}

function nextModePaint() {
  return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}

async function modeVeilIn() {
  const veil = document.getElementById("modeVeil");
  if (!veil) return;
  clearTimeout(S._modeVeilTimer);
  S._modeVeilTimer = 0;
  veil.hidden = false;
  void veil.offsetWidth;              // 先落一帧透明态，再触发柔焦幕布淡入
  veil.classList.add("show");
  if (!_floatFxEnabled()) return;
  await new Promise((resolve) => setTimeout(resolve, 215));
}

async function modeVeilOut() {
  const veil = document.getElementById("modeVeil");
  if (!veil) return;
  veil.classList.remove("show");
  if (_floatFxEnabled()) await new Promise((resolve) => setTimeout(resolve, 390));
  if (!veil.classList.contains("show")) veil.hidden = true;
}

function paintFloatControls(e) {
  const pin = document.getElementById("floatPin");
  const run = document.getElementById("floatRun");
  const stop = document.getElementById("floatStop");
  const exit = document.getElementById("floatExit");
  if (pin) {
    pin.classList.toggle("on", !!S.floatPinned);
    pin.setAttribute("aria-pressed", S.floatPinned ? "true" : "false");
    pin.setAttribute("aria-label", S.floatPinned ? "置顶：开（点击取消）" : "置顶：关（点击开启）");
  }
  const running = !!e.running;
  const paused = !!e.paused;
  const finishing = !!e.finish_requested;
  if (run) {
    const alert = !running && !!S.floatAlert;
    const primary = document.getElementById("btnPrimary");
    const canStart = !!primary && !primary.disabled && primary.dataset.busy !== "1" && !S.observing;
    const want = running ? (finishing ? "收尾中" : "结束停止") : "开始";
    const playLike = !running;
    run.disabled = running ? finishing : (alert || !canStart);
    if (run.dataset.mode !== want) {
      run.dataset.mode = want;
      const label = run.querySelector("span");
      const svg = run.querySelector("svg");
      if (label) label.textContent = want;
      if (svg) svg.innerHTML = playLike
        ? '<path d="M5.2 3.3 12.2 8l-7 4.7z" fill="currentColor" stroke="none"/>'
        : '<path d="M5 3.5h9M5 8h9M5 12.5h9"/>';
    }
    run.setAttribute("aria-label", running
      ? (finishing ? "正在结束停止：本趟收尾后不再开始下一趟" : "结束停止：完成当前这一趟并结算回洞口后停止")
      : (alert ? "开始（当前为异常停止状态）" : (canStart ? "开始运行" : "开始（当前条件未就绪）")));
  }
  if (stop) {
    stop.disabled = !running;
    stop.setAttribute("aria-label", running ? "立即停止（不等待本趟结束）" : "停止（当前没有运行中的任务）");
  }
  if (exit) exit.disabled = false;
}

function renderFloat(s, e) {
  e = e || {};
  rememberFloatState(e);
  if (!S.floatMode) return;
  const page = document.getElementById("floatPage");
  if (!page) return;
  const err = String(e.error || "").trim();
  const alert = !e.running && !!S.floatAlert;
  const idle = !e.running && !alert;
  const state = alert ? "alert" : idle ? "idle" : (e.paused ? "pause" : "run");
  page.dataset.state = state;
  const c = S.floatCache || {};
  let flow, pct, tripNo, elapsed;
  if (idle) {
    flow = "空闲，等待开始";
    pct = 0; tripNo = 1; elapsed = 0;
  } else if (alert) {
    flow = c.flow || "运行中断";
    pct = c.pct == null ? 0 : c.pct;
    tripNo = c.tripNo || 1;
    elapsed = c.elapsed || 0;
  } else {
    flow = floatFlowText(e) || c.flow || floatFlowFallback(e);
    pct = c.pct == null ? floatPercent(e) : c.pct;
    tripNo = c.tripNo || Math.max(1, Number(e.trips || 0) + 1);
    elapsed = c.elapsed == null ? Math.max(0, Number(e.elapsed || 0)) : c.elapsed;
  }
  setFloatText(document.getElementById("floatFlow"), flow, 300, { move: 1 });
  setFloatPercentText(document.getElementById("floatPct"), pct);
  setFloatTripsText(document.getElementById("floatTrips"), tripNo);
  setFloatTimeText(document.getElementById("floatTime"), fmtFloatDuration(elapsed || 0));
  const monName = floatProfileName();
  const monEl = document.getElementById("floatMon");
  const monSep = document.getElementById("floatMonSep");
  if (monEl) {
    monEl.hidden = !monName;
    monEl.title = monName;
    setFloatText(monEl, floatDisplayName(monName), 260, { move: 0.6 });
  }
  if (monSep) monSep.hidden = !monName;
  paintFloatControls(e);
}

function clearFloatHoverTimers() {
  clearTimeout(S._floatShowTimer); S._floatShowTimer = 0;
  clearTimeout(S._floatHideTimer); S._floatHideTimer = 0;
}

// 悬停效果只是在同一个固定大小的胶囊内部淡入雾层，完全不改原生窗口尺寸、位置或圆角。
// 不做缩放、位移或逐帧重绘，因此不会变形，也不会出现展开/收起闪屏。
function setFloatExpanded(on) {
  if (!S.floatMode) return;
  on = !!on;
  if (S.floatExpanded === on) return;
  S.floatExpanded = on;
  const page = document.getElementById("floatPage");
  if (page) {
    page.classList.toggle("expanded", on);
    // 雾层刚出现时按钮还不能命中悬停，保证初始只看到四个图标；
    // 用户真正移动鼠标后才激活按钮，避免原指针恰好压在某按钮上而立刻冒出文字。
    if (!on) page.classList.remove("armed");
  }
}

function armFloatOverlay(ev) {
  if (!S.floatMode || !S.floatExpanded) return;
  const page = document.getElementById("floatPage");
  if (page && !page.classList.contains("armed")) page.classList.add("armed");
}

function floatHoverEnter() {
  if (!S.floatMode || S.floatDragging) return;
  clearTimeout(S._floatHideTimer); S._floatHideTimer = 0;
  if (S.floatExpanded) return;
  clearTimeout(S._floatShowTimer);
  S._floatShowTimer = setTimeout(() => {
    S._floatShowTimer = 0;
    if (S.floatMode && !S.floatDragging) setFloatExpanded(true);
  }, 100);
}

function floatHoverLeave() {
  if (!S.floatMode) return;
  clearTimeout(S._floatShowTimer); S._floatShowTimer = 0;
  if (S.floatDragging) return;
  clearTimeout(S._floatHideTimer);
  S._floatHideTimer = setTimeout(() => {
    S._floatHideTimer = 0;
    if (S.floatMode && !S.floatDragging) setFloatExpanded(false);
  }, 260);
}

const FLOAT_LONG_PRESS_MS = 300;
const FLOAT_LONG_PRESS_SLOP = 14;

// 取消尚未成立的“长按准备”。release=true 时归还 pointer capture。
function cancelFloatLongPress(release) {
  clearTimeout(S._floatPressTimer); S._floatPressTimer = 0;
  const pointerId = S._floatPressPointer;
  S._floatPressPointer = null;
  S._floatPressX = 0;
  S._floatPressY = 0;
  if (release && pointerId != null) {
    const page = document.getElementById("floatPage");
    try {
      if (page && page.hasPointerCapture && page.hasPointerCapture(pointerId)) page.releasePointerCapture(pointerId);
    } catch (e) { /* 忽略 */ }
  }
}

// 不设独立拖拽按钮：只在非按钮的空白区域按下并保持约 300ms 才开始拖动。
// 功能按钮自己处理点击，pointerdown 立即返回，不与长按冲突。
function floatPointerDown(ev) {
  if (!S.floatMode || S.floatDragging || ev.button !== 0 || ev.isPrimary === false) return;
  if (ev.target && ev.target.closest && ev.target.closest("button")) return;
  ev.preventDefault();
  const page = ev.currentTarget;
  const pointerId = ev.pointerId;
  cancelFloatLongPress(true);
  S._floatPressPointer = pointerId;
  S._floatPressX = ev.clientX;
  S._floatPressY = ev.clientY;
  try { page.setPointerCapture(pointerId); } catch (e) { /* 忽略 */ }
  S._floatPressTimer = setTimeout(() => {
    S._floatPressTimer = 0;
    if (S.floatMode && !S.floatDragging && S._floatPressPointer === pointerId) startFloatDrag(pointerId);
  }, FLOAT_LONG_PRESS_MS);
}

function floatPointerMove(ev) {
  if (S.floatDragging) {
    if (ev.pointerId === S._floatDragPointer) S._floatDragDirty = true;
    return;
  }
  if (S._floatPressPointer === ev.pointerId) {
    const moved = Math.hypot(ev.clientX - S._floatPressX, ev.clientY - S._floatPressY);
    if (moved > FLOAT_LONG_PRESS_SLOP) cancelFloatLongPress(true);
  }
  armFloatOverlay(ev);
}

function floatPointerUp(ev) {
  if (S._floatPressPointer === ev.pointerId) cancelFloatLongPress(true);
  if (S.floatDragging && ev.pointerId === S._floatDragPointer) endFloatDrag(ev);
}

function floatPointerCancel(ev) {
  if (S._floatPressPointer === ev.pointerId) cancelFloatLongPress(true);
  if (S.floatDragging && ev.pointerId === S._floatDragPointer) endFloatDrag(ev);
}

function floatLostPointerCapture(ev) {
  if (S._floatPressPointer === ev.pointerId) cancelFloatLongPress(false);
  if (S.floatDragging && ev.pointerId === S._floatDragPointer) endFloatDrag(ev);
}

async function startFloatDrag(pointerId) {
  clearTimeout(S._floatPressTimer); S._floatPressTimer = 0;
  if (!S.floatMode || S.floatDragging || S._floatPressPointer !== pointerId) return;
  S._floatPressPointer = null;
  S._floatPressX = 0;
  S._floatPressY = 0;
  clearFloatHoverTimers();
  S.floatDragging = true;
  S._floatDragPointer = pointerId;
  S._floatDragDirty = false;
  const page = document.getElementById("floatPage");
  if (page) page.classList.add("dragging");
  try {
    const begin = await queueFloatNative("float_drag_begin");
    if (begin && begin.ok === false) throw new Error(begin.error || "开始拖动失败");
    // 页面实时跟随鼠标：每次原生指针移动后，最多按显示帧率更新一次窗口位置。
    while (S.floatDragging && S.floatMode) {
      if (S._floatDragDirty) {
        S._floatDragDirty = false;
        await queueFloatNative("float_drag_move");
      }
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
  } catch (err) {
    /* 拖动失败保持原位，抬起后正常收尾；不弹错窗、不打断自动化。 */
  } finally {
    S.floatDragging = false;
    S._floatDragDirty = false;
    if (S._floatDragPointer === pointerId) S._floatDragPointer = null;
    if (page) page.classList.remove("dragging");
    try {
      if (page && page.hasPointerCapture(pointerId)) page.releasePointerCapture(pointerId);
    } catch (e) { /* 忽略 */ }
    try { await queueFloatNative("float_drag_end"); } catch (e) { /* 忽略 */ }
    if (S.floatMode) floatHoverEnter();
  }
}

function endFloatDrag(ev) {
  if (!S.floatDragging || ev.pointerId !== S._floatDragPointer) return;
  S.floatDragging = false;
  S._floatDragDirty = false;
  const page = document.getElementById("floatPage");
  if (page) page.classList.remove("dragging");
}

async function enterFloatMode() {
  if (S.floatMode || S._modeSwitching) return;
  S._modeSwitching = "to-float";
  hideMiniMenu();
  cancelFloatLongPress(true);
  clearFloatHoverTimers();
  try { closeDrawer(); } catch (e) { /* 未初始化 */ }
  try { closePop(); } catch (e) { /* 未初始化 */ }
  try { closeBallPop(); } catch (e) { /* 未初始化 */ }
  try { closeCfg(); } catch (e) { /* 未初始化 */ }
  const page = document.getElementById("floatPage");
  try {
    // 先在完整窗口上缓缓暗下来，遮住原生改尺寸/圆角的那一瞬间，再让胶囊轻轻显现。
    await modeVeilIn();
    S.floatMode = true;
    S.floatExpanded = false;
    S.floatPinned = true;
    S.floatDragging = false;
    S._floatDragPointer = null;
    S._floatDragDirty = false;
    if (page) page.classList.remove("expanded", "armed", "dragging");
    syncFloatLayout(true);
    renderFloat(S.state || {}, ((S.state || {}).engine) || {});
    const r = await queueFloatNative("float_enter");
    if (r && r.ok === false) throw new Error(r.error || "进入悬浮窗失败");
    document.documentElement.dataset.floatAlpha = r && r.alpha ? "1" : "0";
    await nextModePaint();
    await modeVeilOut();
  } catch (err) {
    S.floatMode = false;
    syncFloatLayout(false);
    S._floatQueue = Promise.resolve();
    try { await api("float_restore"); } catch (e) { /* 忽略 */ }
    await modeVeilOut();
    toast("进入悬浮窗失败：" + (err.message || err), true);
  } finally {
    S._modeSwitching = null;
  }
}

async function leaveFloatMode() {
  if (!S.floatMode) return Promise.resolve();
  if (S._modeSwitching) return;
  S._modeSwitching = "to-full";
  clearFloatHoverTimers();
  cancelFloatLongPress(true);
  S.floatExpanded = false;
  S.floatDragging = false;
  S._floatDragPointer = null;
  S._floatDragDirty = false;
  S.floatMode = false;
  const page = document.getElementById("floatPage");
  if (page) page.classList.remove("expanded", "armed", "dragging");
  try {
    // 胶囊下的界面先收暗，恢复完整窗口的动作完全藏在幕布后面；
    // 等新尺寸完成首帧绘制后再慢慢揭开，避免先闪一下半成品布局。
    await modeVeilIn();
    syncFloatLayout(false);
    await queueFloatNative("float_restore").catch(() => {});
    await nextModePaint();
    await modeVeilOut();
  } finally {
    S._modeSwitching = null;
  }
}

function bindFloat() {
  const page = document.getElementById("floatPage");
  if (!page) return;
  page.addEventListener("mouseenter", floatHoverEnter);
  page.addEventListener("mouseleave", floatHoverLeave);
  page.addEventListener("pointerdown", floatPointerDown);
  page.addEventListener("pointermove", floatPointerMove);
  page.addEventListener("pointerup", floatPointerUp);
  page.addEventListener("pointercancel", floatPointerCancel);
  page.addEventListener("lostpointercapture", floatLostPointerCapture);
  const pin = document.getElementById("floatPin");
  if (pin) pin.addEventListener("click", async () => {
    const next = !S.floatPinned;
    S.floatPinned = next;
    paintFloatControls(((S.state || {}).engine) || {});
    try {
      const r = await queueFloatNative("float_topmost", [next]);
      if (r && r.ok === false) throw new Error(r.error || "切换置顶失败");
    } catch (err) {
      S.floatPinned = !next;
      paintFloatControls(((S.state || {}).engine) || {});
    }
  });
  const run = document.getElementById("floatRun");
  if (run) run.addEventListener("click", () => {
    const e = ((S.state || {}).engine) || {};
    if (!e.running && S.floatAlert) return;
    const b = document.getElementById("btnPrimary");
    if (b && !b.disabled && b.dataset.busy !== "1") b.click();
  });
  const stop = document.getElementById("floatStop");
  if (stop) stop.addEventListener("click", () => {
    const e = ((S.state || {}).engine) || {};
    if (!e.running) return;
    const b = document.getElementById("btnSecondary");
    if (b && !b.disabled) b.click();
  });
  const exit = document.getElementById("floatExit");
  if (exit) exit.addEventListener("click", () => { leaveFloatMode(); });
}

/* ===== 挂机按钮悬停菜单：直接点按钮仍是原有常规小窗，悬停可选悬浮窗 ===== */
function hideMiniMenu() {
  clearTimeout(S._miniMenuTimer); S._miniMenuTimer = 0;
  clearTimeout(S._miniMenuShowTimer); S._miniMenuShowTimer = 0;
  const menu = document.getElementById("miniMenu");
  const btn = document.getElementById("btnMini");
  if (menu) menu.hidden = true;
  if (btn) btn.setAttribute("aria-expanded", "false");
}

function openMiniMenu() {
  if (S.mini || S.floatMode) return;
  const btn = document.getElementById("btnMini");
  const menu = document.getElementById("miniMenu");
  if (!btn || !menu) return;
  clearTimeout(S._miniMenuTimer); S._miniMenuTimer = 0;
  const r = btn.getBoundingClientRect();
  const width = Math.min(260, Math.max(220, window.innerWidth - 16));
  const left = Math.max(8, Math.min(window.innerWidth - width - 8, r.right - width + 4));
  const top = Math.min(window.innerHeight - 120, r.bottom + 8);
  menu.style.left = `${Math.round(left)}px`;
  menu.style.top = `${Math.round(top)}px`;
  menu.hidden = false;
  btn.setAttribute("aria-expanded", "true");
}

function scheduleMiniMenuHide() {
  clearTimeout(S._miniMenuTimer);
  S._miniMenuTimer = setTimeout(hideMiniMenu, 220);
}

function bindMiniMenu() {
  const btn = document.getElementById("btnMini");
  const menu = document.getElementById("miniMenu");
  if (!btn || !menu) return;
  btn.setAttribute("aria-haspopup", "menu");
  btn.setAttribute("aria-expanded", "false");
  btn.addEventListener("mouseenter", () => {
    clearTimeout(S._miniMenuShowTimer); clearTimeout(S._miniMenuTimer);
    S._miniMenuShowTimer = setTimeout(openMiniMenu, 90);
  });
  btn.addEventListener("mouseleave", scheduleMiniMenuHide);
  btn.addEventListener("focus", openMiniMenu);
  menu.addEventListener("mouseenter", () => { clearTimeout(S._miniMenuTimer); S._miniMenuTimer = 0; });
  menu.addEventListener("mouseleave", scheduleMiniMenuHide);
  const classic = document.getElementById("miniMenuClassic");
  if (classic) classic.addEventListener("click", () => { hideMiniMenu(); setMini(true); });
  const fl = document.getElementById("miniMenuFloat");
  if (fl) fl.addEventListener("click", () => { hideMiniMenu(); enterFloatMode(); });
  document.addEventListener("pointerdown", (ev) => {
    if (menu.hidden) return;
    if (ev.target === btn || btn.contains(ev.target) || menu.contains(ev.target)) return;
    hideMiniMenu();
  });
  window.addEventListener("resize", hideMiniMenu);
  window.addEventListener("blur", hideMiniMenu);
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") hideMiniMenu(); });
}

function syncMiniLayout(force) {
  // 只有「用户显式开启」才进小窗；不再因为窗口窄就自动锁在小窗里，
  // 否则点退出时系统窗口还没恢复宽度，会被窄窗口判断又拉回小窗 —— 这就是之前退不出去的原因。
  const on = (force === undefined) ? !!S.mini : !!force;
  document.documentElement.dataset.mini = on ? "1" : "0";
  const mp = document.getElementById("miniPage");
  if (mp) mp.hidden = !on;
  syncRunActionsDock();
  // dock 的白色滑块要重新量：dock 隐藏时 rect 是 0，回到大窗后必须重算，
  // 否则选中块宽度 0，深色文字压在黑底上就看不清了。
  [0, 120, 400].forEach((ms) => setTimeout(() => {
    try { moveDockGlow(); } catch (e) { /* 忽略 */ }
  }, ms));
  return on;
}
S.pinTop = localStorage.getItem("dsh.pinTop") === "1";   // 默认不置顶

function applyPinTop() {
  const b = document.getElementById("mpPin");
  if (b) b.classList.toggle("on", !!S.pinTop);
  if (S.mini) {
    try { api("mini_window", [true, !!S.pinTop]); } catch (e) { /* 忽略 */ }
  }
}

function setMini(on) {
  S.mini = !!on;
  // 先本地切换布局，再让后端改窗口尺寸；退出时不会被 resize 的窄判断拽回小窗
  syncMiniLayout(!!on);
  if (on) {
    try { closeDrawer(); } catch (e) { /* 未初始化 */ }
    try { closePop(); } catch (e) { /* 未初始化 */ }
    try { closeBallPop(); } catch (e) { /* 未初始化 */ }
    try { closeCfg(); } catch (e) { /* 未初始化 */ }
  } else {
    const mp = document.getElementById("miniPage");
    if (mp) mp.hidden = true;
  }
  try { api("mini_window", [!!on, !!S.pinTop]); } catch (e) { /* 忽略 */ }
  if (on) renderMiniPage(S.state || {}, ((S.state || {}).engine) || {});
  [0, 160, 420].forEach((ms) => setTimeout(() => {
    try { moveDockGlow(); } catch (e) { /* 忽略 */ }
  }, ms));
}
function friendlyLog(msg) {
  let t = String(msg || "").trim();
  // 过滤纯技术日志（ESP32/串口/会话密钥之类，只留在后台 engine.log）
  if (/host \[|\[esp32\]|usbwatch|healthy|stalled|SessionKeys|comm id|scene \d|verbose/i.test(t)) return "";
  t = t.replace(/^\[[^\]]+\]\s*/, "");          // 去掉 [padservice] / [cap] 前缀
  const map = [
    [/开房程序没在跑.*重新拉起/, "开房程序已启动"],
    [/已拉起.*pad\.service/i, "手柄服务已启动"],
    [/让服务连板子失败|board did not answer/i, "手柄板子没响应，正在重试…"],
    [/没找到.*POKELDN PAD|no POKELDN PAD found/i, "没找到手柄板子：检查通电和蓝牙"],
    [/让服务连板子失败: no POKELDN PAD found/i, "没找到手柄板子：检查通电和蓝牙"],
    [/采集卡已启动/, "采集卡已启动"],
    [/listening on 127\.0\.0\.1/, "手柄服务已就绪"],
    [/窗口已关闭/, "窗口已关闭"],
    [/没认出|认不出/, "画面没认出来，已停下"],
    [/已停止/, "已停止"],
  ];
  for (const [re, to] of map) { if (re.test(t)) return to; }
  return t.slice(0, 90);
}

const PHASE_DESC = {
  "洞口准备": "存档 / 选宝可梦 → 按下「大家一起挑战」之前",
  "匹配中": "按下「大家一起挑战」→ 切到选租借页之前",
  "选租借": "选租借页 → 大家一起出发",
  "分岔选路": "选路页出现 → 按下投票（有 NPC 事件先处理）",
    "事件": "选路后 / 阶段3战斗后，路上的研究员、背包客、树果",
  "战斗中": "事件或选路结束 → 出现「是否捕捉」之前",
  "处理宝可梦": "捕捉提示 → 替换界面消失",
  "结算": "结算列表 → 闪光检查 / 带走 / 离开",
  "收尾": "离开后推进到洞口，准备下一趟",
};

function renderMiniPage(s, e) {
  const st = document.getElementById("mpState");
  if (!st) return;
  const on = !!e.running, paused = !!e.paused;
  const cap = s.capture || {}, pad = s.pad || {};
  const okCap = !!(cap.running && cap.signal);
  const okPad = !!pad.connected;
  const okPlan = !!activeProfile();
  const missing = [];
  if (!okCap) missing.push("采集没画面");
  if (!okPad) missing.push("手柄没连");
  if (!okPlan) missing.push("未选方案");
  const readyOK = missing.length === 0;
  st.textContent = on ? (e.finish_requested ? "结束停止中" : (paused ? "保护暂歇" : "运行中")) : (e.error ? "已停止" : "空闲");
  // 顶部状态胶囊：不可开始 / 可开始 / 运行中 / 处理运行错误
  const pill = document.getElementById("mpPill");
  if (pill) {
    let text = "不可开始", cls = "no";
    if (on) { text = e.finish_requested ? "结束停止中" : (paused ? "保护暂歇" : "运行中"); cls = "run"; }
    else if (e.error) { text = "处理运行错误"; cls = "err"; }
    else if (readyOK) { text = "可开始"; cls = "ok"; }
    pill.textContent = text;
    pill.className = "mp-pill " + cls;
  }
  // 就绪条（未开始时显示）
  const rdy = document.getElementById("mpReady");
  const rt = document.getElementById("mpReadyText");
  if (rdy && rt) {
    rdy.className = "mp-ready " + (readyOK ? "ok" : "bad");
    rt.textContent = on ? (e.finish_requested ? "结束停止中" : (paused ? "保护暂歇" : "运行中")) : (readyOK ? "可以开始" : "还不能开始：" + missing.join(" · "));
  }
  const dot = document.getElementById("mpDot");
  if (dot) { dot.className = "mp-dot" + (on ? (paused ? " paused" : " run") : ""); }
  const card = document.querySelector(".minipage");
  if (card) card.classList.toggle("live", on && !paused);
  const see = [...(S.logs || [])].reverse().find((r) => /see/i.test(r.level));
  // 趟数 / seed
  const trip = document.getElementById("mpTrip"), seedEl = document.getElementById("mpSeed");
  const mon = shownProfile(s);
  const mpMonWrap = document.getElementById("mpMonWrap");
  const mpMon = document.getElementById("mpMon");
  const mpMonName = document.getElementById("mpMonName");
  const mpVideo = document.getElementById("mpVideo");
  const mpFrame = document.getElementById("mpFrame");
  const mpCur = document.getElementById("mpCur");
  const mpCurImg = document.getElementById("mpCurImg");
  const mpCurName = document.getElementById("mpCurName");
  const mpHeroMon = document.getElementById("mpHeroMon");
  const mpHeroMonImg = document.getElementById("mpHeroMonImg");
  const mpHeroMonName = document.getElementById("mpHeroMonName");
  if (mpVideo) mpVideo.classList.toggle("has-frame", !!(mpFrame && !mpFrame.hidden && mpFrame.getAttribute("src")));
  if (mpMonWrap && mpMon) {
    if (mon) {
      mpMon.src = `/api/sprite/${mon.species}.png${S.spriteVersion ? "?v=" + S.spriteVersion : ""}`;
      mpMon.alt = mon.name || "";
      mpMon.classList.toggle("px", S.spriteStyle === "pixel");
      if (mpMonName) mpMonName.textContent = mon.name || "";
      mpMonWrap.hidden = false;
    } else {
      mpMonWrap.hidden = true;
      if (mpMonName) mpMonName.textContent = "";
    }
  }
  if (mpCur && mpCurImg) {
    if (mon) {
      mpCurImg.src = `/api/sprite/${mon.species}.png${S.spriteVersion ? "?v=" + S.spriteVersion : ""}`;
      mpCurImg.alt = mon.name || "";
      if (mpCurName) mpCurName.textContent = mon.name || "";
      mpCur.hidden = false;
    } else {
      mpCur.hidden = true;
      if (mpCurName) mpCurName.textContent = "";
    }
  }
  if (mpHeroMon && mpHeroMonImg) {
    if (mon) {
      mpHeroMonImg.src = `/api/sprite/${mon.species}.png${S.spriteVersion ? "?v=" + S.spriteVersion : ""}`;
      mpHeroMonImg.alt = mon.name || "";
      mpHeroMonImg.classList.toggle("px", S.spriteStyle === "pixel");
      if (mpHeroMonName) mpHeroMonName.textContent = mon.name || "";
      mpHeroMon.hidden = false;
    } else {
      mpHeroMon.hidden = true;
      if (mpHeroMonName) mpHeroMonName.textContent = "";
    }
  }
  if (trip) trip.textContent = `这一趟：${on ? "第 " + ((e.trips || 0) + 1) + " 趟" : (e.trips ? "已跑 " + e.trips + " 趟" : "未开始")}`;
  if (seedEl) {
    const sd = mon && String(mon.seed || "").trim();
    seedEl.textContent = sd ? "seed " + sd.slice(0, 12) + (sd.length > 12 ? "…" : "") : "";
  }
  // 阶段（只显示当前阶段，不带“刚做”）
  const live = document.getElementById("mpLive");
  if (live) live.innerHTML = `阶段：<b>${esc(e.phase || "空闲")}</b>`;
  // 错误说明（只在有错误时显示）
  const why = document.getElementById("mpWhy");
  if (why) {
    const errTxt = String(e.error || "").trim();
    if (errTxt) { why.hidden = false; why.textContent = "⚠ " + errTxt.slice(0, 80); }
    else { why.hidden = true; why.textContent = ""; }
  }
  // 进度条
  renderSteps(document.getElementById("mpProg"), e.stage_step);
  const page = document.querySelector(".minipage");
  if (page) { page.classList.toggle("mini-idle", !on); page.classList.toggle("mini-run", on); }

  const rec = document.getElementById("mpRecog");
  if (rec) {
    const dlg = (e.dialog && e.dialog.text) ? String(e.dialog.text) : "";
    rec.textContent = dlg ? "对话：" + dlg.slice(0, 46)
      : (see ? "识别：" + String(see.message).replace(/^[^·]*·\s*/, "").slice(0, 46) : "识别：—");
  }
  // 当前操作（大字）
  const next = document.getElementById("mpNext");
  if (next) next.textContent = on ? (e.detail || "推进中…") : "点「开始」开始刷闪";
  // 下一步预期
  const wait = document.getElementById("mpWait");
  if (wait) {
    wait.textContent = on
      ? "下一步：" + (e.next_hint || "等待画面变化…")
      : "下一步：进洞 → 选路 → 战斗 → 结算";
  }
  const runs = document.getElementById("mpRuns"), shiny = document.getElementById("mpShiny");
  const stat = (s && s.stats) || (S.state && S.state.stats) || {};
  if (runs) runs.textContent = String(stat.runs ?? (S.stats || {}).runs ?? 0);
  if (shiny) shiny.textContent = String(stat.shinies ?? (S.stats || {}).shinies ?? 0);
  const tm = document.getElementById("mpTimeTop");
  if (tm) tm.textContent = fmtDur(e.elapsed || 0);
  const mt = document.getElementById("mpTotalTop");
  if (mt) mt.textContent = fmtDur(e.session_elapsed || 0);
  const w = document.getElementById("mpWins");
  if (w) w.textContent = String(e.session_wins ?? 0);
  const f = document.getElementById("mpFails");
  if (f) f.textContent = String(e.session_fails ?? 0);
  const mc = document.getElementById("mpCounts");
  if (mc) mc.textContent = `重开 ${e.session_recoveries ?? 0}`;

  const run = document.getElementById("mpRun");
  if (run) {
    const finishing = !!e.finish_requested;
    const rdy = readiness(s || {});
    run.textContent = on ? (finishing ? "结束停止中…" : "结束停止") : "开始";
    run.disabled = on ? finishing : !(rdy.cap && rdy.pad && rdy.plan && rdy.lanAuth);
    run.classList.toggle("pause", on && !finishing);
  }
  const stopB = document.getElementById("mpStop");
  if (stopB) {
    stopB.disabled = !on;
    stopB.classList.toggle("stop", on);
  }
  const log = document.getElementById("mpLog");
  if (log) {
    log.innerHTML = (S.logs || []).slice(-9).reverse()
      .map((r) => ({ t: friendlyLog(r.message), time: r.time }))
      .filter((x) => x.t)
      .slice(0, 4)
      .map((x) => `<li><i>${fmtClock(x.time)}</i>${esc(x.t)}</li>`).join("");
  }

  // ===== 总进度环 + 预计剩余：小窗核心就是「一眼知道跑到哪了」 =====
  let pct = 0;
  if (on) {
    // 以后端单调进度为准：从启动即开始增长，准备阶段也显示真实估算，不再显示假的 0 / 96%。
    pct = e.timing_done ? 100 : Math.max(0, Math.min(99, Number(e.progress || 0)));
  } else if ((e.trips || 0) > 0 && !e.error) {
    pct = 100;
  }
  const ring = document.getElementById("mpRing");
  if (ring) ring.style.strokeDashoffset = String(326.73 * (1 - pct / 100));
  const pctEl = document.getElementById("mpPct");
  if (pctEl) pctEl.textContent = (!on && !((e.trips || 0) > 0 && !e.error)) ? "等待开始" : Math.round(pct) + "%";
  const eta = document.getElementById("mpEta");
  if (eta) {
    if (!on) {
      eta.textContent = e.error ? "已停止 · 看日志" : ((e.trips || 0) > 0 ? "本趟已结束" : "未开始");
    } else if (e.finish_requested) {
      eta.textContent = "结束停止中 · 本趟收尾后不再开下一趟";
    } else if (paused) {
      eta.textContent = "保护暂歇中";
    } else if (e.timing_done) {
      eta.textContent = "本趟已结束";
    } else if (pct < 14) {
      eta.textContent = "刚起步，正在进洞";
    } else {
      const el = Number(e.elapsed || 0);
      const remain = Math.round(el / (pct / 100) - el);
      eta.textContent = remain > 5 ? `预计还剩 ${fmtDur(remain)}` : "收尾中，马上下一趟";
    }
  }
  // 状态变化闪一下；趟数/闪光变化弹一下
  if (st) {
    const now = st.textContent;
    if (S._mpState && S._mpState !== now) {
      st.classList.remove("flash");
      void st.offsetWidth;
      st.classList.add("flash");
    }
    S._mpState = now;
  }
  const bump = (id, val) => {
    const el = document.getElementById(id);
    if (!el) return;
    S._mpBump = S._mpBump || {};
    if (S._mpBump[id] !== undefined && S._mpBump[id] !== val) {
      el.classList.remove("bump");
      void el.offsetWidth;
      el.classList.add("bump");
    }
    S._mpBump[id] = val;
  };
  bump("mpRuns", String(stat.runs ?? 0));
  bump("mpShiny", String(stat.shinies ?? 0));
}
function renderUpdateNotes(text) {
  const el = document.getElementById("updNotes");
  if (!el) return;
  const raw = String(text || "").replace(/^\uFEFF/, "").trim();
  if (!raw) { el.hidden = true; el.textContent = ""; return; }
  el.hidden = false;
  el.innerHTML = `<b>本次更新内容</b>` + esc(raw);
}

function setUpdatePanel(kind, title, meta, pct, hint, cls = "") {
  const panel = document.querySelector(".updpanel");
  const t = document.getElementById("updTitle");
  const m = document.getElementById("updMeta");
  const p = document.getElementById("updPct");
  const bar = document.getElementById("updBar");
  const h = document.getElementById("updateHint");
  const check = document.getElementById("btnUpdateCheck");
  const ins = document.getElementById("btnUpdateInstall");
  const pause = document.getElementById("btnUpdatePause");
  const stop = document.getElementById("btnUpdateStop");
  if (panel) panel.className = "updpanel " + cls;
  if (t) t.textContent = title;
  if (m) m.textContent = meta || "";
  const showProgress = ["downloading", "paused", "cancelling", "installing"].includes(kind);
  if (p) {
    p.hidden = !showProgress;
    p.textContent = showProgress && pct !== null && pct !== undefined ? `${Math.max(0, Math.min(100, Math.round(pct)))}%` : "";
  }
  const barBox = bar ? bar.closest(".updbar") : null;
  if (barBox) barBox.hidden = !showProgress;
  if (bar) bar.style.width = `${Math.max(0, Math.min(100, Number(pct) || 0))}%`;
  if (h) h.textContent = hint || "";
  if (check) {
    check.disabled = ["checking", "downloading", "paused", "cancelling", "installing"].includes(kind);
    check.textContent = kind === "checking" ? "检查中…" : "检查更新";
  }
  if (ins) {
    ins.disabled = kind !== "available";
    ins.textContent = kind === "downloading" ? "正在下载…"
      : kind === "paused" ? "下载已暂停"
      : kind === "cancelling" ? "正在停止…"
      : kind === "installing" ? "正在安装…" : "下载并安装";
    ins.hidden = ["downloading", "paused", "cancelling", "installing"].includes(kind);
  }
  if (pause) {
    pause.hidden = !["downloading", "paused"].includes(kind);
    pause.disabled = kind === "cancelling";
    pause.textContent = kind === "paused" ? "继续下载" : "暂停下载";
  }
  if (stop) {
    stop.hidden = !["downloading", "paused", "cancelling"].includes(kind);
    stop.disabled = kind === "cancelling";
  }
}

async function refreshUpdateStatus() {
  const hint = document.getElementById("updateHint");
  if (!hint) return;
  if (S._updPoll) { clearTimeout(S._updPoll); S._updPoll = 0; }
  try {
    const r = await api("update_status");
    renderUpdateNotes(r.notes);
    const mb = r.size ? (r.size / 1048576).toFixed(1) + " MB" : "";
    const kind = r.mode === "incremental" ? "增量" : "完整";
    if (!r.installed) {
      setUpdatePanel("unavailable", "在线更新不可用", "便携版", null,
        "便携版不支持在线更新，请手动下载新版压缩包。", "");
      return;
    }
    if (r.status === "available") {
      setUpdatePanel("available", `发现新版本 v${r.latest}`,
        `当前 v${r.current} · ${kind}更新${mb ? " · " + mb : ""}`,
        null, `点击「下载并安装」开始${kind}更新。`, "");
      return;
    }
    if (r.status === "downloading") {
      const pct = Number(r.progress || 0);
      const attempt = Number(r.attempt || 0);
      const maxAttempts = Number(r.max_attempts || 5);
      const retryWait = Math.max(0, Math.ceil(Number(r.retry_wait || 0)));
      let downloadingHint = "请保持程序打开；下载完成后会自动退出、安装并重启。";
      if (r.error) {
        downloadingHint = `下载中断：${r.error}。约 ${retryWait || 1} 秒后自动重试（第 ${Math.min(attempt + 1, maxAttempts)}/${maxAttempts} 次），已下载部分会保留。`;
      } else if (attempt > 1) {
        downloadingHint = `正在自动重试（第 ${attempt}/${maxAttempts} 次），已保留进度。下载完成后会自动退出、安装并重启。`;
      } else if (Number(r.resumed_from || 0) > 0) {
        downloadingHint = `正在从已下载的 ${pct}% 继续下载，完成后会自动退出、安装并重启。`;
      }
      setUpdatePanel("downloading", `正在下载${kind}更新`,
        `v${r.current} → v${r.latest}${mb ? " · " + mb : ""}`,
        pct, downloadingHint, "");
      S._updPoll = setTimeout(refreshUpdateStatus, 1000);
      return;
    }
    if (r.status === "paused") {
      const pct = Number(r.progress || 0);
      setUpdatePanel("paused", "下载已暂停",
        `v${r.current} → v${r.latest}${mb ? " · " + mb : ""}`,
        pct, "已下载部分会保留；可以继续下载，或停止下载后保留当前版本。", "");
      return;
    }
    if (r.status === "cancelling") {
      setUpdatePanel("cancelling", "正在停止下载",
        `v${r.current} → v${r.latest}`, null,
        "正在关闭下载连接…", "");
      S._updPoll = setTimeout(refreshUpdateStatus, 800);
      return;
    }
    if (r.status === "installing") {
      setUpdatePanel("installing", "正在安装更新", `目标 v${r.latest}`,
        100, "程序即将关闭并自动重启，请不要手动打开。", "ok");
      S._updPoll = setTimeout(refreshUpdateStatus, 1200);
      return;
    }
    if (r.status === "up_to_date") {
      setUpdatePanel("up_to_date", `已是最新版本 v${r.current}`,
        `当前 v${r.current}`, 100, "无需更新。", "ok");
      return;
    }
    if (r.status === "error") {
      setUpdatePanel("error", "更新失败", `当前 v${r.current}`,
        0, "失败原因：" + (r.error || "未知错误") + "。已下载部分会保留，可重新检查更新后继续下载；也可以先在「选择本地更新包」使用本地更新包或安装包升级。", "bad");
      return;
    }
    setUpdatePanel("idle", "尚未检查更新", `当前 v${r.current}`, null,
      "点击「检查更新」从 GitHub 获取最新版本和更新内容。", "");
  } catch (err) {
    setUpdatePanel("error", "读取更新状态失败", "", 0, String(err.message || err), "bad");
  }
}

function bindLocalUpdate() {
  const btn = document.getElementById("btnLocalUpdate");
  const input = document.getElementById("localUpdateFile");
  const hint = document.getElementById("localUpdateHint");
  if (!btn || !input) return;
  btn.addEventListener("click", () => input.click());
  input.addEventListener("change", async () => {
    const file = input.files && input.files[0];
    input.value = "";
    if (!file) return;
    if (hint) hint.textContent = `正在上传并校验：${file.name}`;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const resp = await fetch("/api/update_manual", { method: "POST", body: fd });
      const r = await resp.json();
      if (!r || !r.ok) {
        if (hint) hint.textContent = "校验失败：" + ((r && r.error) || "未知错误");
        toast((r && r.error) || "更新包校验失败", true);
        return;
      }
      if (hint) hint.textContent = `${r.message} 版本：${r.version || "未识别"}，大小：${Math.round((r.size || 0) / 1048576)} MB`;
      const cur = String((S.state && S.state.version) || "").trim();
      if (r.version && cur && String(r.version).trim() === cur) {
        if (hint) hint.textContent = `当前已经是 v${cur}，不需要再安装这个包。`;
        toast(`当前已是 v${cur}，不会重复安装`, true);
        return;
      }
      const yes = await askConfirm("安装本地更新包",
        `将退出程序并安装所选更新包，用户数据会保留。\n\n版本：${r.version || "未识别"}\n文件：${r.name || ""}`,
        "退出并安装", "取消");
      if (!yes) { if (hint) hint.textContent = "已取消安装，当前程序继续运行。"; return; }
      if (hint) hint.textContent = "正在安装，程序即将退出并重启…";
      await fetch("/api/update_manual_install", { method: "POST" });
    } catch (err) {
      if (hint) hint.textContent = "本地更新失败：" + err.message;
      toast("本地更新失败：" + err.message, true);
    }
  });
}

function bindUpdateButtons() {
  const check = document.getElementById("btnUpdateCheck");
  if (check) check.addEventListener("click", async () => {
    setUpdatePanel("checking", "正在检查更新", "连接 GitHub…", 0, "正在读取最新版本信息…", "");
    try {
      // 后端读 GitHub 最多等 30 秒；前端多留余量，避免先被 15 秒通用超时中止。
      const r = await api("update_check", undefined, 45000);
      if (r && r.ok === false) {
        setUpdatePanel("error", "检查更新失败", "", 0, r.error || "未知错误", "bad");
        toast(r.error || "检查失败", true);
        return;
      }
      if (r.has_update) toast(`发现新版本 v${r.latest}，可选择下载并安装`);
      else toast("当前已是最新版本");
      await refreshUpdateStatus();
    } catch (err) {
      setUpdatePanel("error", "检查更新失败", "", 0, String(err.message || err), "bad");
      toast("检查失败：" + err.message, true);
    }
  });
  const ins = document.getElementById("btnUpdateInstall");
  if (ins) ins.addEventListener("click", async () => {
    const yes = await askConfirm("安装在线更新",
      "将下载并安装更新。网络中断时会自动重试，并从已下载的部分继续；也可以暂停或停止下载。\n下载完成后程序会自动关闭、安装并重启，用户数据会保留。",
      "下载并安装", "取消");
    if (!yes) return;
    setUpdatePanel("downloading", "准备下载更新", "", 0, "正在连接下载服务器…", "");
    try {
      const r = await api("update_install");
      if (r && r.ok === false) {
        setUpdatePanel("error", "开始下载失败", "", 0, r.error || "未知错误", "bad");
        toast(r.error || "安装失败", true);
        return;
      }
      await refreshUpdateStatus();
    } catch (err) {
      setUpdatePanel("error", "开始下载失败", "", 0, String(err.message || err), "bad");
      toast("安装失败：" + err.message, true);
    }
  });
  const pause = document.getElementById("btnUpdatePause");
  if (pause) pause.addEventListener("click", async () => {
    const resuming = pause.textContent.includes("继续");
    try {
      const r = await api(resuming ? "update_resume" : "update_pause");
      if (r && r.ok === false) throw new Error(r.error || "操作失败");
      await refreshUpdateStatus();
    } catch (err) {
      toast((resuming ? "继续下载失败：" : "暂停下载失败：") + err.message, true);
    }
  });
  const stop = document.getElementById("btnUpdateStop");
  if (stop) stop.addEventListener("click", async () => {
    const yes = await askConfirm("停止下载更新", "停止本次更新下载？当前程序会继续运行，不会安装。", "停止下载", "继续下载");
    if (!yes) return;
    try {
      const r = await api("update_cancel");
      if (r && r.ok === false) throw new Error(r.error || "操作失败");
      setUpdatePanel("cancelling", "正在停止下载", "", null, "正在关闭下载连接…", "");
      await refreshUpdateStatus();
      S._updPoll = setTimeout(refreshUpdateStatus, 800);
    } catch (err) {
      toast("停止下载失败：" + err.message, true);
    }
  });
}

async function refreshSpriteStatus() {
  const el = document.getElementById("spriteStat");
  if (!el) return;
  try {
    const r = await api("sprite_status");
    const total = Number(r.total ?? 0);
    const present = Number(r.present ?? 0);
    el.textContent = `${present} / ${total}`;
    const styleSel = document.getElementById("spriteStyle");
    if (styleSel && r.style) styleSel.value = r.style;
    if (r.style) {
      const changed = S.spriteStyle !== r.style;
      S.spriteStyle = r.style;
      if (changed) {
        S.spriteVersion = Date.now();
        try { renderMons(false); } catch (e) {}
        try { renderHome(); } catch (e) {}
        try { renderRun(S.state || {}); } catch (e) {}
        try { renderMiniPage(S.state || {}, (S.state || {}).engine || {}); } catch (e) {}
      }
    }
    const bar = document.getElementById("spriteBar");
    const prog = document.getElementById("spriteProgress");
    const running = !!r.running;
    const wasRunning = !!S._spriteWasRunning;
    S._spriteWasRunning = running;
    const done = running ? Number(r.done ?? 0) : present;
    const ptotal = running ? Number(r.progress_total || total) : total;
    if (bar) bar.style.width = `${ptotal ? Math.min(100, done / ptotal * 100) : 0}%`;
    if (prog) {
      if (running) prog.textContent = `正在下载 ${done}/${ptotal}${r.current ? " · 当前 #" + r.current : ""}`;
      else {
        const names = { pixel: "像素", official: "原画", home: "HOME" };
        const counts = Object.entries(r.styles || {}).map(([k, v]) => `${names[k] || k} ${v.present}/${v.total}`).join(" · ");
        prog.textContent = `${r.style_name || ""}：传说 ${r.legendary_present ?? 0}/${r.legendary_total ?? 0} · 普通 ${r.normal_present ?? 0}/${r.normal_total ?? 0}${counts ? "　|　" + counts : ""}`;
      }
    }
    for (const id of ["btnSpriteAll", "btnSpriteLegend", "btnSpriteNormal", "btnSpriteClear", "btnSpriteClearAll", "spriteStyle"]) {
      const b = document.getElementById(id);
      if (b) b.disabled = running;
    }
    if (running) setTimeout(refreshSpriteStatus, 1200);
    else if (wasRunning) {
      S.spriteVersion = Date.now();
      try { renderMons(false); } catch (e) {}
      try { renderHome(); } catch (e) {}
      try { renderRun(S.state || {}); } catch (e) {}
      try { renderMiniPage(S.state || {}, (S.state || {}).engine || {}); } catch (e) {}
    }
  } catch (err) {
    el.textContent = "读取失败";
  }
}

function bindSpriteButtons() {
  const go = async (kind) => {
    try {
      const style = (document.getElementById("spriteStyle") || {}).value || "";
      const r = await api("sprite_download", [kind, style]);
      if (r && r.ok === false) toast(r.error || "启动下载失败", true);
      else toast(kind === "legendary" ? "开始下载传说宝可梦图片…" : kind === "normal" ? "开始下载普通宝可梦图片…" : "开始下载全部宝可梦图片…");
      refreshSpriteStatus();
    } catch (err) { toast("下载失败：" + err.message, true); }
  };
  const all = document.getElementById("btnSpriteAll");
  if (all) all.addEventListener("click", () => go("all"));
  const leg = document.getElementById("btnSpriteLegend");
  if (leg) leg.addEventListener("click", () => go("legendary"));
  const nor = document.getElementById("btnSpriteNormal");
  if (nor) nor.addEventListener("click", () => go("normal"));
  const cl = document.getElementById("btnSpriteClear");
  if (cl) cl.addEventListener("click", async () => {
    try {
      const style = (document.getElementById("spriteStyle") || {}).value || "";
      const r = await api("sprite_clear", [style]);
      toast(`已清空 ${r.removed ?? 0} 张当前风格图片`);
      S.spriteVersion = Date.now();
      try { renderMons(false); } catch (e) {}
      try { renderHome(); } catch (e) {}
      try { renderRun(S.state || {}); } catch (e) {}
      try { renderMiniPage(S.state || {}, (S.state || {}).engine || {}); } catch (e) {}
      refreshSpriteStatus();
    } catch (err) { toast("清空失败：" + err.message, true); }
  });
  const clAll = document.getElementById("btnSpriteClearAll");
  if (clAll) clAll.addEventListener("click", async () => {
    try {
      const r = await api("sprite_clear", [""]);
      toast(`已清空 ${r.removed ?? 0} 张图片`);
      S.spriteVersion = Date.now();
      try { renderMons(false); } catch (e) {}
      try { renderHome(); } catch (e) {}
      try { renderRun(S.state || {}); } catch (e) {}
      try { renderMiniPage(S.state || {}, (S.state || {}).engine || {}); } catch (e) {}
      refreshSpriteStatus();
    } catch (err) { toast("清空失败：" + err.message, true); }
  });
  const styleSel = document.getElementById("spriteStyle");
  if (styleSel) styleSel.addEventListener("change", async () => {
    try {
      const r = await api("sprite_style", [styleSel.value]);
      if (r && r.ok === false) throw new Error(r.error || "切换失败");
      S.spriteStyle = r.style || styleSel.value;
      S.spriteVersion = Date.now();
      try { renderMons(false); } catch (e) {}
      try { renderHome(); } catch (e) {}
      try { renderRun(S.state || {}); } catch (e) {}
      try { renderMiniPage(S.state || {}, (S.state || {}).engine || {}); } catch (e) {}
      toast(`图片风格：${r.style_name || styleSel.options[styleSel.selectedIndex].text}`);
      refreshSpriteStatus();
    } catch (err) { toast("切换风格失败：" + err.message, true); }
  });
}

function isPadSheetOpen() {
  const sh = document.getElementById("mpSheet");
  return !!(sh && sh.classList.contains("open"));
}

function openPadSheet(on) {
  const sh = document.getElementById("mpSheet");
  const mask = document.getElementById("mpMask");
  const btn = document.getElementById("mpKeys");
  if (!sh) return;
  if (on) {
    sh.hidden = false;
    if (mask) { mask.hidden = false; requestAnimationFrame(() => mask.classList.add("open")); }
    requestAnimationFrame(() => sh.classList.add("open"));
    if (btn) btn.classList.add("hot");
  } else {
    sh.classList.remove("open");
    if (mask) {
      mask.classList.remove("open");
      setTimeout(() => { if (!mask.classList.contains("open")) mask.hidden = true; }, 200);
    }
    setTimeout(() => { if (!sh.classList.contains("open")) sh.hidden = true; }, 260);
    if (btn) btn.classList.remove("hot");
  }
}

function bindMini() {
  applyPinTop();
  const on = (id, fn) => { const el = document.getElementById(id); if (el) el.addEventListener("click", fn); };
  on("btnMini", () => {
    hideMiniMenu();
    setMini(!S.mini);
  });
  on("mpExit", () => setMini(false));
  on("mpRun", () => {
    const b = $("#btnPrimary");
    if (b && b.disabled) {
      toast(b.title || "还不能开始：检查采集卡、手柄和方案", true);
      return;
    }
    b.click();
  });
  on("mpStop", () => $("#btnSecondary").click());
  on("mpKeys", () => openPadSheet(!isPadSheetOpen()));
  on("mpRfCap", async () => {
    const b = document.getElementById("mpRfCap");
    if (!b || b.classList.contains("busy")) return;
    b.classList.add("busy");
    try { await apiOk("capture_restart"); toast("已重连采集卡"); }
    catch (e) { toast("重连采集失败：" + e.message, true); }
    finally { setTimeout(() => b.classList.remove("busy"), 2500); }
    setTimeout(() => refreshState().catch(() => {}), 1500);
  });
  on("mpRfPad", async () => {
    const b = document.getElementById("mpRfPad");
    if (!b || b.classList.contains("busy")) return;
    b.classList.add("busy");
    try {
      const st = (S.state && S.state.pad_service) || {};
      if (!st.running) await apiOk("pad_service_start");
      else await apiOk("pad_connect");
      toast("已让手柄服务去连板子");
    } catch (e) { toast("重连手柄失败：" + e.message, true); }
    finally { setTimeout(() => b.classList.remove("busy"), 2500); }
    setTimeout(() => refreshState().catch(() => {}), 2500);
  });
  on("mpMore", () => {
    const page = document.querySelector(".minipage");
    if (!page) return;
    page.classList.toggle("expanded");
    const b = document.getElementById("mpMore");
    if (b) b.classList.toggle("on", page.classList.contains("expanded"));
  });
  on("mpBt", () => restartBluetooth(document.getElementById("mpBt")));
  on("mpPin", () => {
    S.pinTop = !S.pinTop;
    try { localStorage.setItem("dsh.pinTop", S.pinTop ? "1" : "0"); } catch (e) { /* 忽略 */ }
    applyPinTop();
    toast(S.pinTop ? "小窗已置顶（Alt+Tab 切到别的窗口时它还会在上面）" : "已取消置顶（可以正常 Alt+Tab 切换）");
  });
  on("mpSheetX", () => openPadSheet(false));
  on("mpMask", () => openPadSheet(false));
  const sheet = document.getElementById("mpSheet");
  if (sheet) {
    sheet.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-tap]");
      if (!b) return;
      b.classList.add("hot");
      setTimeout(() => b.classList.remove("hot"), 160);
      padTap(b.dataset.tap, true);
    });
  }
}
bindMini();
bindFloat();
bindMiniMenu();
setTimeout(() => { fillSettings().catch(() => {}); }, 400);
window.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && S.mini) setMini(false);
});


/* ===== 小窗画面：可收起/展开 ===== */
S.mv = localStorage.getItem("dsh.miniVideo") === "1";   // 默认不显示画面
function setMiniVideo(on) {
  S.mv = !!on;
  try { localStorage.setItem("dsh.miniVideo", on ? "1" : "0"); } catch (e) { /* 忽略 */ }
  // 小窗点「画面」时，如果大窗预览是关的，顺手把预览链打开；
  // 否则按钮亮了却一直没有帧，看起来像坏了。
  if (on && !S.previewOn) {
    S.previewOn = true;
    try { localStorage.setItem("dsh.preview", "1"); } catch (e) { /* 忽略 */ }
    applyPreviewOff();
    startPreview();
    const sw = document.getElementById("swPreview");
    if (sw) sw.checked = true;
  }
  const page = document.querySelector(".minipage");
  const btn = document.getElementById("mpVtoggle");
  if (page) page.classList.toggle("novid", !on);
  if (btn) btn.classList.toggle("on", on);
  const vn = document.getElementById("mpVnone"), mf = document.getElementById("mpFrame");
  if (vn && mf && on) vn.hidden = !!mf.src;
}
(function () {
  const btn = document.getElementById("mpVtoggle");
  if (btn) btn.addEventListener("click", () => setMiniVideo(!S.mv));
  setMiniVideo(S.mv);
})();


/* 窄窗口自动进小窗布局，拉大自动回大窗口 */
syncMiniLayout();
let miniTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(miniTimer);
  miniTimer = setTimeout(() => syncMiniLayout(), 120);
});


bind("#btnDialogDir", async () => {
  try { await api("folder", ["dialog"]); } catch (e) { toast(e.message, true); }
});


/* 对话采集拆成两个独立开关：截图（jpg）与日志（dialog.jsonl）。 */
(function () {
  const shot = document.getElementById("swDialogShot");
  const log = document.getElementById("swDialogLog");
  if (!shot || !log) return;
  let busy = false;
  async function applyChange() {
    if (busy) return;
    const shotOn = !!shot.checked;
    const logOn = !!log.checked;
    busy = true;
    shot.disabled = true;
    log.disabled = true;
    try {
      await api("dialog_capture", [shotOn, logOn]);
      toast(`对话采集：截图${shotOn ? "开启" : "关闭"}，日志${logOn ? "开启" : "关闭"}`);
    } catch (e) {
      shot.checked = !shotOn;
      log.checked = !logOn;
      toast("对话采集开关保存失败：" + e.message, true);
    } finally {
      busy = false;
      shot.disabled = false;
      log.disabled = false;
    }
  }
  shot.addEventListener("change", applyChange);
  log.addEventListener("change", applyChange);
})();


/* 结算前闪光检查开关 */
(function () {
  const el = document.getElementById("swShinyCheck");
  if (!el) return;
  el.addEventListener("change", async () => {
    const on = !!el.checked;
    try {
      await api("save_settings", [{ flow: { shiny_check: on } }]);
      S.settingsLoaded = false;
      toast(on ? "结算前闪光检查：开" : "结算前闪光检查：关");
    } catch (e) {
      el.checked = !on;
      toast(e.message, true);
    }
  });
})();


/* 界面预览开关 */
(function () {
  const el = document.getElementById("swPreview");
  applyPreviewOff();
  if (!el) return;
  el.addEventListener("change", () => {
    S.previewOn = !!el.checked;
    localStorage.setItem("dsh.preview", S.previewOn ? "1" : "0");
    applyPreviewOff();
    if (S.previewOn) startPreview();
    toast(S.previewOn ? "界面预览：开" : "界面预览：关（识别照常，用 OBS 看画面）");
  });
})();


/* 配置抽屉：点「闪光」数字 → 程序内闪光画廊（不再弹资源管理器） */
(function () {
  const box = document.getElementById("pStats");
  if (!box) return;
  box.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-cap]");
    if (!el) return;
    const mon = S.current || activeProfile();
    openShots(mon ? mon.name : "");
  });
})();

/* 运行页：当前宝可梦卡 → 打开它的配置抽屉 */
(function () {
  const card = document.getElementById("curMonCard");
  if (!card) return;
  card.addEventListener("click", () => {
    const p = shownProfile();
    if (!p) { go("plan"); return; }
    selectProfile(p.id);
  });
})();

/* 运行页右下角：查看当前配置 → 宝可梦页并展开对应配置 */
(function () {
  const link = document.getElementById("btnRunCfg");
  if (!link) return;
  link.addEventListener("click", () => {
    const p = shownProfile();
    if (!p) { go("plan"); return; }
    go("plan");
    setTimeout(() => openCfgFor(p.id), 20);
  });
})();

/* 把旧“界面与工具”里的调试卡移入设置中心的调试 Tab */
(function () {
  const card = document.getElementById("cardDebug");
  const host = document.getElementById("debugCards");
  if (card && host && card.parentElement !== host) host.appendChild(card);
})();

/* 新增的调试/目录按钮 */
bind("#btnToolCap", () => api("capture_restart").then(() => toast("正在重连采集卡，可能要约 20 秒")).catch((e) => toast(e.message, true)));
bind("#btnToolPad", async () => {
  try { await api("pad_service_stop"); await api("pad_service_start"); toast("手柄服务重启中，几秒后看「控制」灯"); }
  catch (e) { toast(e.message, true); }
});
bind("#btnToolBoard", async () => {
  if (!await askConfirm("软复位板子", "会断开蓝牙约 4 秒并自动重连，确定？", "复位", "取消")) return;
  try {
    const r = await api("board_soft_reset");
    toast(r.ok ? "板子已重置并重连" : (r.error || "重置失败"), !r.ok);
  } catch (e) { toast(e.message, true); }
});
bind("#btnAppDir", () => api("folder", ["app"]).catch((e) => toast(e.message, true)));
bind("#btnDataDir", () => api("folder", ["data"]).catch((e) => toast(e.message, true)));
bind("#btnShotDir", () => api("folder", ["captures"]).catch((e) => toast(e.message, true)));
bind("#btnCopyDiag", async () => {
  try {
    const s = S.state || {};
    const txt = JSON.stringify({
      version: s.version,
      engine: s.engine,
      capture: s.capture,
      pad: s.pad,
      host: s.host,
      board: s.board,
      userAgent: navigator.userAgent,
    }, null, 2);
    await navigator.clipboard.writeText(txt);
    toast("诊断信息已复制");
  } catch (e) { toast("复制失败：" + e.message, true); }
});

/* 顶部白框：等字体/布局稳定后再量一次，避免宽度只算出一截 */
[0, 80, 220, 500].forEach((ms) => setTimeout(() => {
  try { moveDockGlow(); } catch (e) {}
}, ms));
window.addEventListener("load", () => setTimeout(() => { try { moveDockGlow(); } catch (e) {} }, 30));

bindRouteLib();

/* 启动唯一的轮询链 */
startPolling();
