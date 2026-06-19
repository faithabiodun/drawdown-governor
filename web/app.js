/* Drawdown Governor dashboard — dependency-free.
 * Live mode: fetch <API>/api/state (set via ?api=… or the ⚙︎ API button).
 * Demo mode: synthesize a believable contest week so the site always renders. */
"use strict";

const POLL_MS = 15000;
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const fmt = (n, d = 2) => (n == null || isNaN(n)) ? "—" : Number(n).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d });
const pct = (n, d = 2) => (n == null || isNaN(n)) ? "—" : (n * 100).toFixed(d) + "%";
const short = (h) => !h ? "" : (h.length > 12 ? h.slice(0, 6) + "…" + h.slice(-4) : h);

function apiBase() {
  const q = new URLSearchParams(location.search).get("api");
  if (q !== null) { localStorage.setItem("dg_api", q); }
  return (localStorage.getItem("dg_api") || "").replace(/\/$/, "");
}

async function load() {
  const base = apiBase();
  if (base) {
    try {
      const r = await fetch(base + "/api/state", { cache: "no-store" });
      if (!r.ok) throw new Error(r.status);
      return { state: await r.json(), live: true };
    } catch (e) {
      console.warn("live fetch failed, showing demo:", e);
    }
  }
  return { state: demoState(), live: false };
}

/* ---------------- demo data ---------------- */
function mulberry32(a) { return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

function demoState() {
  const rnd = mulberry32(20260622);
  const N = 7 * 48;                 // 7 days, 30-min cycles
  const start = Date.parse("2026-06-22T00:00:00Z") / 1000;
  const D_SOFT = 0.22, D_HARD = 0.30, P = 1.5;
  let equity = 10000, hwm = 10000, tc = 0;
  const cycles = [];
  for (let i = 0; i < N; i++) {
    const day = i / 48;
    // gentle drift up, a stress dip around day 3.5–4.5, then recovery
    let drift = 0.0004;
    if (day > 3.4 && day < 4.1) drift = -0.0042;    // the drawdown event (~13% dip)
    if (day >= 4.1 && day < 5.3) drift = 0.0026;    // recovery
    equity *= 1 + drift + (rnd() - 0.5) * 0.004;
    hwm = Math.max(hwm, equity);
    const dd = Math.max(0, (hwm - equity) / hwm);
    const gov = Math.pow(Math.max(0, (D_SOFT - dd) / D_SOFT), P);
    if (rnd() < 0.06) tc++;
    cycles.push({ ts: start + i * 1800, equity, hwm, dd, governor_k: gov, trade_count: tc });
  }
  const last = cycles[cycles.length - 1];
  const mk = (sym, w, pnl) => ({ token: sym, qty: 0, price: 0, value: last.equity * w, weight: w, entry: 1, pnl_pct: pnl });
  const positions = [
    mk("CAKE", 0.18, 6.2), mk("ETH", 0.16, 3.1), mk("LINK", 0.14, -2.4),
    mk("ADA", 0.12, 1.8), mk("DOT", 0.10, -0.7),
    { token: "USDT", qty: last.equity * 0.30, price: 1, value: last.equity * 0.30, weight: 0.30, entry: null, pnl_pct: null },
  ];
  const trades = [];
  const syms = ["CAKE", "ETH", "LINK", "ADA", "DOT", "DOGE"];
  for (let i = 0; i < 14; i++) {
    const t = cycles[Math.floor(rnd() * N)];
    const side = ["buy", "sell", "buy", "stop"][Math.floor(rnd() * 4)];
    trades.push({ ts: t.ts, token: syms[Math.floor(rnd() * syms.length)], side,
      amount: 200 + rnd() * 900, price: rnd() * 40, tx_hash: null });
  }
  trades.sort((a, b) => b.ts - a.ts);
  return {
    meta: { caps: { d_soft: D_SOFT, d_hard: D_HARD }, governor_p: P, per_trade_stop: 0.08,
      interval_minutes: 30, stable: "USDT", chain: "bsc", universe_size: 149, min_trade_count: 20,
      registry_contract: "0x212c61b9b72c95d95bf29cf032f5e5635629aed5",
      window_start: "2026-06-22T00:00:00Z", window_end: "2026-06-28T23:59:59Z" },
    latest: last, hwm: last.hwm, trade_count: tc, min_trade_count: 20,
    cooldown_until: 0, fng: 56, last_cycle_age_seconds: 42, stale: false,
    cycles, trades, positions, entries: {}, server_time: last.ts + 42,
  };
}

/* ---------------- render ---------------- */
function statusOf(s) {
  if (s.stale) return ["STALE", "pill-bad"];
  if (s.cooldown_until && s.cooldown_until * 1000 > Date.now()) return ["COOLDOWN", "pill-warn"];
  const dd = s.latest ? s.latest.dd : 0, soft = s.meta.caps.d_soft;
  if (dd >= soft) return ["KILL SWITCH", "pill-bad"];
  if (dd >= soft * 0.6) return ["THROTTLING", "pill-warn"];
  return ["LIVE · HEALTHY", "pill-ok"];
}

function render(s, live) {
  const m = s.meta, l = s.latest || {};
  const soft = m.caps.d_soft, hard = m.caps.d_hard, dd = l.dd || 0;

  const modePill = document.getElementById("mode-pill");
  modePill.textContent = live ? "live" : "demo data";
  modePill.className = "pill " + (live ? "pill-live" : "pill-demo");
  const [stat, cls] = statusOf(s);
  const sp = document.getElementById("status-pill"); sp.textContent = stat; sp.className = "pill " + cls;
  document.getElementById("updated").textContent =
    (live ? "updated " : "demo · ") + new Date((s.server_time || Date.now() / 1000) * 1000).toLocaleTimeString();

  const ddCls = dd >= soft ? "pill-bad" : dd >= soft * 0.6 ? "pill-warn" : "pill-ok";
  const ret = l.equity && s.cycles.length ? l.equity / s.cycles[0].equity - 1 : 0;
  document.getElementById("kpis").innerHTML = `
    ${kpi("Equity", fmt(l.equity), `total return ${pct(ret)}`)}
    ${kpi("High-water mark", fmt(s.hwm))}
    ${kpiBar("Drawdown", `<span class="${ddCls}">${pct(dd)}</span>`, Math.min(100, dd / hard * 100),
      `soft ${pct(soft, 0)} · hard ${pct(hard, 0)}`)}
    ${kpi("Governor k", fmt(l.governor_k, 3), `risk multiplier · p=${m.governor_p}`)}
    ${kpiBar("Trades", `${s.trade_count}${m.min_trade_count ? " / " + m.min_trade_count : ""}`,
      m.min_trade_count ? Math.min(100, s.trade_count / m.min_trade_count * 100) : 0, "vs. contest minimum")}
    ${kpi("Fear &amp; Greed", s.fng == null ? "—" : Math.round(s.fng), fngLabel(s.fng))}
  `;

  document.getElementById("equity-sub").textContent =
    `${s.cycles.length} cycles · every ${m.interval_minutes}m`;
  drawEquity(s.cycles);
  drawDD(s.cycles, soft, hard);
  drawGov(soft, m.governor_p, dd);

  renderPositions(s.positions, l.equity);
  renderTrades(s.trades, live);

  document.getElementById("foot").innerHTML = `
    <span>chain: <strong>${m.chain}</strong></span>
    <span>universe: <strong>${m.universe_size}</strong> tokens</span>
    <span>stable: <strong>${m.stable}</strong></span>
    ${m.registry_contract ? `<span>agent wallet · <a href="https://bscscan.com/address/${m.registry_contract}" target="_blank" rel="noopener">${short(m.registry_contract)}</a></span>` : ""}
    <span>${m.window_start ? "window " + m.window_start.slice(0, 10) + " → " + m.window_end.slice(0, 10) : ""}</span>`;
}

const kpi = (label, value, sub = "") =>
  `<div class="kpi"><div class="label">${label}</div><div class="value">${value}</div>${sub ? `<div class="sub">${sub}</div>` : ""}</div>`;
const kpiBar = (label, value, pctWidth, sub = "") =>
  `<div class="kpi"><div class="label">${label}</div><div class="value">${value}</div>
   <div class="bar"><span style="width:${pctWidth}%"></span></div>${sub ? `<div class="sub">${sub}</div>` : ""}</div>`;
function fngLabel(v) { if (v == null) return ""; return v < 25 ? "extreme fear" : v < 45 ? "fear" : v <= 55 ? "neutral" : v <= 75 ? "greed" : "extreme greed"; }

function renderPositions(pos, equity) {
  const risk = (pos || []).filter(p => p.token !== "USDT");
  document.getElementById("pos-sub").textContent =
    `${risk.length} risk position${risk.length === 1 ? "" : "s"}`;
  document.querySelector("#positions tbody").innerHTML = (pos || []).map(p => {
    const pnlCls = p.pnl_pct == null ? "" : p.pnl_pct >= 0 ? "pos" : "neg";
    return `<tr>
      <td><strong>${p.token}</strong></td>
      <td class="num">${pct(p.weight)}</td>
      <td class="num">${fmt(p.value)}</td>
      <td class="num">${p.entry == null ? "—" : fmt(p.entry, 6)}</td>
      <td class="num">${p.price ? fmt(p.price, 6) : "—"}</td>
      <td class="num ${pnlCls}">${p.pnl_pct == null ? "—" : (p.pnl_pct >= 0 ? "+" : "") + p.pnl_pct.toFixed(2) + "%"}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="6" class="muted">no open positions</td></tr>`;
}

function renderTrades(trades, live) {
  document.querySelector("#trades tbody").innerHTML = (trades || []).map(t => {
    const tx = t.tx_hash && live && /^0x[0-9a-fA-F]{64}$/.test(t.tx_hash)
      ? `<a href="https://bscscan.com/tx/${t.tx_hash}" target="_blank" rel="noopener">${short(t.tx_hash)}</a>`
      : (t.tx_hash ? short(t.tx_hash) : "—");
    return `<tr>
      <td class="muted">${new Date(t.ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</td>
      <td><strong>${t.token}</strong></td>
      <td><span class="tag ${t.side}">${t.side}</span></td>
      <td class="num">${fmt(t.amount)}</td>
      <td class="num">${fmt(t.price, 6)}</td>
      <td>${tx}</td></tr>`;
  }).join("") || `<tr><td colspan="6" class="muted">no trades yet</td></tr>`;
}

/* ---------------- charts ---------------- */
function ctxOf(id) {
  const cv = document.getElementById(id);
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.height;
  cv.width = w * dpr; cv.height = h * dpr;
  const ctx = cv.getContext("2d"); ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}
const PAD = { l: 52, r: 12, t: 12, b: 22 };

function axes(ctx, w, h, ymin, ymax, yfmt, xlabels) {
  ctx.strokeStyle = css("--line"); ctx.fillStyle = css("--muted");
  ctx.font = "11px ui-sans-serif, system-ui"; ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = PAD.t + (h - PAD.t - PAD.b) * i / 4;
    const v = ymax - (ymax - ymin) * i / 4;
    ctx.beginPath(); ctx.moveTo(PAD.l, y); ctx.lineTo(w - PAD.r, y); ctx.stroke();
    ctx.textAlign = "right"; ctx.fillText(yfmt(v), PAD.l - 8, y + 3);
  }
  if (xlabels) { ctx.textAlign = "center";
    xlabels.forEach(([fx, lbl]) => ctx.fillText(lbl, PAD.l + (w - PAD.l - PAD.r) * fx, h - 6)); }
}
const X = (w, f) => PAD.l + (w - PAD.l - PAD.r) * f;
const Y = (h, v, lo, hi) => PAD.t + (h - PAD.t - PAD.b) * (1 - (v - lo) / (hi - lo || 1));

function dayLabels(cycles) {
  if (!cycles.length) return null;
  const t0 = cycles[0].ts, span = cycles[cycles.length - 1].ts - t0 || 1;
  const out = [];
  for (let i = 0; i < cycles.length; i += Math.ceil(cycles.length / 6)) {
    out.push([(cycles[i].ts - t0) / span, new Date(cycles[i].ts * 1000).toLocaleDateString([], { month: "short", day: "numeric" })]);
  }
  return out;
}

function drawEquity(cycles) {
  const { ctx, w, h } = ctxOf("equityChart");
  if (cycles.length < 2) return;
  const eq = cycles.map(c => c.equity).concat(cycles.map(c => c.hwm));
  let lo = Math.min(...eq), hi = Math.max(...eq); const pad = (hi - lo) * 0.08 || 1; lo -= pad; hi += pad;
  axes(ctx, w, h, lo, hi, v => fmt(v, 0), dayLabels(cycles));
  const n = cycles.length;
  // equity area + line
  const grad = ctx.createLinearGradient(0, PAD.t, 0, h - PAD.b);
  grad.addColorStop(0, "rgba(137,180,250,.25)"); grad.addColorStop(1, "rgba(137,180,250,0)");
  ctx.beginPath();
  cycles.forEach((c, i) => { const x = X(w, i / (n - 1)), y = Y(h, c.equity, lo, hi); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.lineTo(X(w, 1), h - PAD.b); ctx.lineTo(X(w, 0), h - PAD.b); ctx.closePath(); ctx.fillStyle = grad; ctx.fill();
  line(ctx, w, h, cycles, c => c.equity, lo, hi, css("--accent"), 2);
  line(ctx, w, h, cycles, c => c.hwm, lo, hi, css("--muted"), 1, [5, 4]);
  legend(ctx, w, [["equity", css("--accent")], ["high-water mark", css("--muted")]]);
}

function line(ctx, w, h, cycles, acc, lo, hi, color, lw, dash) {
  const n = cycles.length; ctx.strokeStyle = color; ctx.lineWidth = lw; ctx.setLineDash(dash || []);
  ctx.beginPath();
  cycles.forEach((c, i) => { const x = X(w, i / (n - 1)), y = Y(h, acc(c), lo, hi); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.stroke(); ctx.setLineDash([]);
}
function legend(ctx, w, items) {
  ctx.font = "11px ui-sans-serif"; ctx.textAlign = "left"; let x = PAD.l + 4;
  items.forEach(([lbl, col]) => { ctx.fillStyle = col; ctx.fillRect(x, PAD.t + 2, 10, 3);
    ctx.fillStyle = css("--muted"); ctx.fillText(lbl, x + 14, PAD.t + 6); x += ctx.measureText(lbl).width + 40; });
}

function drawDD(cycles, soft, hard) {
  const { ctx, w, h } = ctxOf("ddChart");
  if (cycles.length < 2) return;
  const hi = Math.max(hard * 1.05, ...cycles.map(c => c.dd)) || hard;
  axes(ctx, w, h, 0, hi, v => (v * 100).toFixed(0) + "%", dayLabels(cycles));
  // danger band beyond soft cap
  ctx.fillStyle = "rgba(243,139,168,.10)";
  ctx.fillRect(PAD.l, PAD.t, w - PAD.l - PAD.r, Y(h, soft, 0, hi) - PAD.t);
  capLine(ctx, w, h, soft, hi, css("--yellow"), "soft");
  capLine(ctx, w, h, hard, hi, css("--red"), "hard");
  // dd area
  const n = cycles.length;
  ctx.beginPath();
  cycles.forEach((c, i) => { const x = X(w, i / (n - 1)), y = Y(h, c.dd, 0, hi); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.lineTo(X(w, 1), Y(h, 0, 0, hi)); ctx.lineTo(X(w, 0), Y(h, 0, 0, hi)); ctx.closePath();
  ctx.fillStyle = "rgba(249,226,175,.18)"; ctx.fill();
  line(ctx, w, h, cycles, c => c.dd, 0, hi, css("--yellow"), 2);
}
function capLine(ctx, w, h, v, hi, color, lbl) {
  const y = Y(h, v, 0, hi); ctx.strokeStyle = color; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(PAD.l, y); ctx.lineTo(w - PAD.r, y); ctx.stroke(); ctx.setLineDash([]);
  ctx.fillStyle = color; ctx.font = "10px ui-sans-serif"; ctx.textAlign = "left";
  ctx.fillText(lbl + " " + (v * 100).toFixed(0) + "%", PAD.l + 4, y - 4);
}

function drawGov(soft, p, curDD) {
  const { ctx, w, h } = ctxOf("govChart");
  axes(ctx, w, h, 0, 1, v => v.toFixed(1), [[0, "0%"], [0.5, (soft * 50).toFixed(0) + "%"], [1, (soft * 100).toFixed(0) + "%"]]);
  // curve k(dd) = ((soft-dd)/soft)^p for dd in [0, soft]
  ctx.strokeStyle = css("--green"); ctx.lineWidth = 2; ctx.beginPath();
  for (let i = 0; i <= 100; i++) {
    const dd = soft * i / 100, k = Math.pow(Math.max(0, (soft - dd) / soft), p);
    const x = X(w, i / 100), y = Y(h, k, 0, 1); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  }
  ctx.stroke();
  // current point
  const fx = Math.min(1, (curDD || 0) / soft);
  const k = Math.pow(Math.max(0, (soft - (curDD || 0)) / soft), p);
  const px = X(w, fx), py = Y(h, k, 0, 1);
  ctx.strokeStyle = css("--line"); ctx.setLineDash([3, 3]); ctx.beginPath();
  ctx.moveTo(px, h - PAD.b); ctx.lineTo(px, py); ctx.stroke(); ctx.setLineDash([]);
  ctx.fillStyle = css("--accent"); ctx.beginPath(); ctx.arc(px, py, 4, 0, 7); ctx.fill();
  ctx.fillStyle = css("--muted"); ctx.font = "11px ui-sans-serif"; ctx.textAlign = "left";
  ctx.fillText(`now · k=${k.toFixed(2)}`, Math.min(px + 8, w - 90), Math.max(py - 8, PAD.t + 12));
  ctx.fillText("x-axis: drawdown →", PAD.l + 4, h - PAD.b - 6);
}

/* ---------------- boot ---------------- */
let timer = null;
async function tick() {
  const { state, live } = await load();
  render(state, live);
  clearTimeout(timer);
  if (live) timer = setTimeout(tick, POLL_MS);   // demo is static; live polls
}
window.addEventListener("resize", () => load().then(({ state, live }) => render(state, live)));

const dlg = document.getElementById("api-dialog");
document.getElementById("api-btn").onclick = () => {
  document.getElementById("api-input").value = localStorage.getItem("dg_api") || "";
  dlg.showModal();
};
dlg.addEventListener("close", () => {
  if (dlg.returnValue === "save") localStorage.setItem("dg_api", document.getElementById("api-input").value.trim().replace(/\/$/, ""));
  else if (dlg.returnValue === "clear") localStorage.removeItem("dg_api");
  if (dlg.returnValue) tick();
});

tick();
