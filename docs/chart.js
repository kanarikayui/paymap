// 年収分布のヒストグラム（SVG）。
// 階級の幅が不揃いなので、横軸を金額、棒の幅を階級の幅、
// 高さを「100万円あたりの割合（%）」にして面積が人数割合に比例するように描く。
// 上限の無い最上位の階級はグラフに描かず、別に表示する。

import { shares, pct } from "./stats.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const M = { top: 28, right: 16, bottom: 46, left: 52 };

function el(name, attrs = {}, parent) {
  const e = document.createElementNS(SVG_NS, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

function niceStep(max, count) {
  const raw = max / count;
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 2.5, 5, 10]) if (raw <= m * p) return m * p;
  return 10 * p;
}

/** 上側の角だけ丸めた棒のパス（下端は基準線に接する） */
function barPath(x, y, w, h, r) {
  const rr = Math.max(0, Math.min(r, w / 2, h));
  return `M${x},${y + h}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + h}Z`;
}

/**
 * @param {HTMLElement} root 描画先
 * @param {object} o
 *   brackets, counts: 表示する分布
 *   compare: {counts, label} 比較用の分布（任意。同じ階級であること）
 *   income: 入力された年収（万円）
 *   userIndex: 年収が属する階級の番号
 *   label: 表示する分布の名前
 *   multiplier: 値を人数に換算する倍率
 */
export function renderChart(root, o) {
  root.replaceChildren();
  // 表示幅に合わせて座標系を決める（狭い画面で文字が小さくなりすぎないように）
  const W = Math.round(Math.min(760, Math.max(320, root.clientWidth || 760)));
  const H = W < 520 ? 300 : 340;
  const { brackets, counts } = o;
  const s = shares(counts);
  if (!s) return;
  const cs = o.compare ? shares(o.compare.counts) : null;
  const closed = brackets.map((b, i) => ({ ...b, i })).filter((b) => b.hi !== null);
  const openBr = brackets.map((b, i) => ({ ...b, i })).filter((b) => b.hi === null);
  const xMax = Math.max(...closed.map((b) => b.hi));
  const density = (arr, b) => (arr[b.i] * 100) / ((b.hi - b.lo) / 100); // %/100万円
  const yMaxRaw = Math.max(...closed.map((b) => density(s, b)), ...(cs ? closed.map((b) => density(cs, b)) : [0]));
  const yStep = niceStep(yMaxRaw, 4);
  const yMax = Math.ceil(yMaxRaw / yStep) * yStep || 1;
  const pw = W - M.left - M.right;
  const ph = H - M.top - M.bottom;
  const x = (v) => M.left + (v / xMax) * pw;
  const y = (v) => M.top + ph - (v / yMax) * ph;

  const svg = el("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": `${o.label}の年収分布。横軸は年収（万円）、縦軸は100万円あたりの人数割合。`,
    class: "chart-svg",
  });

  // 目盛りと格子線
  const grid = el("g", { class: "grid" }, svg);
  for (let v = 0; v <= yMax + 1e-9; v += yStep) {
    el("line", { x1: M.left, x2: W - M.right, y1: y(v), y2: y(v) }, grid);
    const t = el("text", { x: M.left - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }, grid);
    t.textContent = `${+v.toFixed(2)}%`;
  }
  const xStep = (W < 520 ? 2 : 1) * (xMax > 1200 ? 250 : xMax > 600 ? 100 : 50);
  for (let v = 0; v <= xMax + 1e-9; v += xStep) {
    const t = el("text", { x: x(v), y: H - M.bottom + 18, "text-anchor": "middle", class: "tick" }, svg);
    t.textContent = `${v}`;
  }
  const xl = el("text", { x: M.left + pw / 2, y: H - 8, "text-anchor": "middle", class: "axis-label" }, svg);
  xl.textContent = "年収（万円）";
  const yl = el("text", { x: M.left - 44, y: M.top - 12, class: "axis-label" }, svg);
  yl.textContent = "100万円あたりの割合";

  // 棒
  const bars = el("g", {}, svg);
  const hits = [];
  for (const b of closed) {
    const x0 = x(b.lo) + 1;
    const w = Math.max(1, x(b.hi) - x(b.lo) - 2); // 棒の間に 2px の隙間
    const v = density(s, b);
    const isUser = b.i === o.userIndex;
    el("path", { d: barPath(x0, y(v), w, y(0) - y(v), 4), class: isUser ? "bar bar-user" : "bar" }, bars);
    hits.push({ b, x0: x(b.lo), x1: x(b.hi) });
  }
  // 基準線
  el("line", { x1: M.left, x2: W - M.right, y1: y(0), y2: y(0), class: "baseline" }, svg);

  // 比較用の分布（階段状の線）
  if (cs) {
    let d = "";
    for (const b of closed) {
      const v = y(density(cs, b));
      d += d ? `V${v}H${x(b.hi)}` : `M${x(b.lo)},${y(0)}V${v}H${x(b.hi)}`;
    }
    d += `V${y(0)}`;
    el("path", { d, class: "compare-line" }, svg);
  }

  // 自分の位置
  if (Number.isFinite(o.income)) {
    const inside = o.income < xMax;
    const mx = inside ? x(Math.max(0, o.income)) : W - M.right;
    el("line", { x1: mx, x2: mx, y1: M.top - 6, y2: y(0), class: "marker" }, svg);
    const anchor = mx > W - 170 ? "end" : "start";
    const t = el("text", { x: mx + (anchor === "end" ? -6 : 6), y: M.top + 4, "text-anchor": anchor, class: "marker-label" }, svg);
    t.textContent = inside ? `あなた ${o.income.toLocaleString()}万円` : `あなた ${o.income.toLocaleString()}万円（グラフ外）`;
  }

  // ホバー用の当たり判定（棒より広い列全体）とツールチップ
  const tip = document.createElement("div");
  tip.className = "tooltip";
  tip.hidden = true;
  const hitLayer = el("g", {}, svg);
  hits.forEach(({ b, x0, x1 }) => {
    const r = el("rect", { x: x0, y: M.top, width: x1 - x0, height: ph, class: "hit", tabindex: 0 }, hitLayer);
    r.setAttribute("aria-label", `${b.label}: ${pct(s[b.i])}%`);
    const show = () => {
      tip.replaceChildren();
      const head = document.createElement("div");
      head.className = "tip-head";
      head.textContent = b.label;
      tip.appendChild(head);
      const row = (key, val, cls) => {
        const d = document.createElement("div");
        d.className = "tip-row";
        const k = document.createElement("span");
        k.className = `tip-key ${cls}`;
        const strong = document.createElement("strong");
        strong.textContent = val;
        const lab = document.createElement("span");
        lab.textContent = key;
        d.append(k, strong, lab);
        tip.appendChild(d);
      };
      const n = Math.round((counts[b.i] ?? 0) * (o.multiplier || 1));
      row(`${o.label}（約${n.toLocaleString()}人）`, `${pct(s[b.i])}%`, "key-main");
      if (cs) row(o.compare.label, `${pct(cs[b.i])}%`, "key-compare");
      if (counts[b.i] === null) row("値は秘匿（0として計算）", "", "");
      tip.hidden = false;
      const box = root.getBoundingClientRect();
      const sx = box.width / W;
      const left = ((x0 + x1) / 2) * sx;
      tip.style.left = `${Math.min(Math.max(left, 90), box.width - 90)}px`;
      tip.style.top = `${(M.top + 34) * sx}px`;
      r.classList.add("active");
    };
    const hide = () => {
      tip.hidden = true;
      r.classList.remove("active");
    };
    r.addEventListener("pointerenter", show);
    r.addEventListener("pointerleave", hide);
    r.addEventListener("focus", show);
    r.addEventListener("blur", hide);
  });

  root.append(svg, tip);
  return { openBrackets: openBr.map((b) => ({ label: b.label, share: s[b.i], compare: cs ? cs[b.i] : null, i: b.i })) };
}
