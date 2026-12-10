// 画面の制御。データの読み込み、入力欄の構築、結果の表示を行う。

import { locate, quantile, cellKey, pickDataset, sumCounts, shares, pct } from "./stats.js";
import { renderChart } from "./chart.js";

const TOTAL = { region: "全国", sex: "男女計", age: "全年齢" };
const DIMS = ["region", "sex", "age", "status"];
// 就業の形態の既定値の優先順
const STATUS_PREF = [/^雇用者/, /^正規/, /有業者/];
// 推計人数がこれより少ないときは注意を出す
const SMALL_POPULATION = 100000;

const $ = (id) => document.getElementById(id);
const state = {
  manifest: null,
  cache: new Map(), // データセットID → 内容
  yearDatasets: [], // 選択中の年のデータセット
  options: {}, // 次元 → 選択肢
};

function eraName(year) {
  if (year >= 2019) return `令和${year - 2018 === 1 ? "元" : year - 2018}年`;
  if (year >= 1989) return `平成${year - 1988 === 1 ? "元" : year - 1988}年`;
  return `昭和${year - 1925}年`;
}

function fmtMan(v) {
  return `${Math.round(v).toLocaleString()}万円`;
}

function fmtPeople(n) {
  if (n >= 10000) return `約${(n / 10000).toLocaleString(undefined, { maximumFractionDigits: n >= 1e6 ? 0 : 1 })}万人`;
  return `約${Math.round(n).toLocaleString()}人`;
}

async function fetchJson(path) {
  const res = await fetch(path, { cache: "no-cache" });
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

async function loadDataset(entry) {
  if (!state.cache.has(entry.id)) state.cache.set(entry.id, await fetchJson(`data/${entry.file}`));
  return state.cache.get(entry.id);
}

// ---------------------------------------------------------------- 選択肢

function orderedValues(dim, values) {
  const list = [...values];
  if (dim === "sex") {
    const order = [TOTAL.sex, "男", "女"];
    list.sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
  } else if (TOTAL[dim]) {
    const i = list.indexOf(TOTAL[dim]);
    if (i > 0) list.unshift(...list.splice(i, 1));
  }
  return list;
}

function buildOptions() {
  for (const dim of DIMS) {
    const set = new Set();
    for (const ds of state.yearDatasets) for (const v of ds.dims[dim] || []) set.add(v);
    state.options[dim] = orderedValues(dim, set);
  }
}

function hasKey(sel) {
  const key = cellKey(sel);
  return state.yearDatasets.some((ds) => ds.cells[key]);
}

function defaultValue(dim) {
  const opts = state.options[dim];
  if (dim === "status") {
    for (const re of STATUS_PREF) {
      const hit = opts.find((v) => re.test(v));
      if (hit) return hit;
    }
    return opts[0];
  }
  return opts.includes(TOTAL[dim]) ? TOTAL[dim] : opts[0];
}

function currentSelection() {
  return Object.fromEntries(DIMS.map((d) => [d, $(d).value]));
}

/** 選択肢を描き直し、データの無い組み合わせを選べないようにする */
function refreshSelects(prev) {
  const sel = {};
  for (const dim of DIMS) {
    const opts = state.options[dim];
    sel[dim] = prev && opts.includes(prev[dim]) ? prev[dim] : defaultValue(dim);
  }
  // 現在の組み合わせが無ければ、細かい条件から順に既定値へ戻す
  if (!hasKey(sel)) {
    for (const dim of ["age", "region", "sex", "status"]) {
      sel[dim] = defaultValue(dim);
      if (hasKey(sel)) break;
    }
  }
  if (!hasKey(sel)) {
    // それでも無ければ、存在するキーのどれかを使う
    const first = Object.keys(state.yearDatasets[0].cells)[0].split("|");
    DIMS.forEach((d, i) => (sel[d] = first[i]));
  }
  for (const dim of DIMS) {
    const select = $(dim);
    select.replaceChildren();
    for (const v of state.options[dim]) {
      const o = document.createElement("option");
      o.value = v;
      const ok = hasKey({ ...sel, [dim]: v });
      o.textContent = ok ? v : `${v}（データなし）`;
      o.disabled = !ok;
      select.appendChild(o);
    }
    select.value = sel[dim];
    select.disabled = state.options[dim].length <= 1;
  }
}

// ---------------------------------------------------------------- 表示

function setText(id, text) {
  $(id).textContent = text;
}

function describe(sel) {
  const parts = [];
  parts.push(sel.region);
  if (sel.sex !== TOTAL.sex) parts.push(sel.sex);
  if (sel.age !== TOTAL.age) parts.push(sel.age);
  parts.push(sel.status);
  return parts.join("・");
}

function renderLegend(hasCompare, compareLabel, label) {
  const lg = $("legend");
  lg.replaceChildren();
  const item = (cls, text) => {
    const s = document.createElement("span");
    const i = document.createElement("i");
    i.className = cls;
    s.append(i, document.createTextNode(text));
    lg.appendChild(s);
  };
  item("sw-bar", label);
  item("sw-user", "あなたの階級");
  if (hasCompare) item("sw-line", compareLabel);
  item("sw-marker", "あなたの年収");
}

function renderTable(ds, counts, compare, userIndex) {
  const s = shares(counts);
  const cs = compare ? shares(compare.counts) : null;
  const table = $("table");
  table.replaceChildren();
  const thead = table.createTHead().insertRow();
  const heads = ["所得階級", "割合", "累積（下から）", "推計人数"];
  if (cs) heads.push(`比較: ${compare.label}`);
  for (const h of heads) {
    const th = document.createElement("th");
    th.textContent = h;
    thead.appendChild(th);
  }
  const tbody = table.createTBody();
  let acc = 0;
  ds.brackets.forEach((b, i) => {
    acc += s[i];
    const tr = tbody.insertRow();
    if (i === userIndex) tr.className = "is-user";
    const cells = [
      b.label + (i === userIndex ? "（あなた）" : ""),
      `${pct(s[i])}%`,
      `${pct(acc)}%`,
      counts[i] === null ? "秘匿" : Math.round(counts[i] * ds.multiplier).toLocaleString(),
    ];
    if (cs) cells.push(`${pct(cs[i])}%`);
    for (const c of cells) tr.insertCell().textContent = c;
  });
}

function renderSource(datasets) {
  const box = $("source");
  box.replaceChildren();
  for (const ds of datasets) {
    const p = document.createElement("p");
    p.className = "small";
    const name = [ds.survey, ds.tableNo, ds.title].filter(Boolean).join(" ");
    p.append(document.createTextNode(`使用データ: ${name}（${ds.year}年調査、単位: ${ds.unit}）`));
    if (ds.url && /^https:\/\//.test(ds.url)) {
      p.append(document.createTextNode(" "));
      const a = document.createElement("a");
      a.href = ds.url;
      a.rel = "noopener";
      a.target = "_blank";
      a.textContent = "表のページ";
      p.appendChild(a);
    }
    box.appendChild(p);
  }
}

function update() {
  const sel = currentSelection();
  const key = cellKey(sel);
  const ds = pickDataset(state.yearDatasets, key);
  const result = $("result");
  if (!ds) {
    result.hidden = true;
    return;
  }
  result.hidden = false;
  const counts = ds.cells[key];
  const incomeRaw = $("income").value;
  const income = incomeRaw === "" ? NaN : Number(incomeRaw);
  const valid = Number.isFinite(income) && income >= 0 && income <= 100000;

  // 比較対象: 同じ表の「全国・男女計・全年齢」（同じ就業の形態）
  const compareSel = { region: TOTAL.region, sex: TOTAL.sex, age: TOTAL.age, status: sel.status };
  const compareKey = cellKey(compareSel);
  const compare = compareKey !== key && ds.cells[compareKey]
    ? { counts: ds.cells[compareKey], label: describe(compareSel) }
    : null;

  const loc = valid ? locate(ds.brackets, counts, income) : null;
  const label = describe(sel);
  const med = quantile(ds.brackets, counts, 0.5);
  const total = sumCounts(counts) * ds.multiplier;

  // 見出しの数値
  if (loc) {
    setText("hero-label", `${label}の中で`);
    const topText = loc.fromTop < 0.001 ? "0.1%未満" : `${pct(loc.fromTop)}%`;
    if (loc.open && counts[loc.index] === null) {
      setText("hero-value", "最上位の階級");
    } else {
      setText("hero-value", loc.open ? `上位 ${topText} 以内` : `上位 約${topText}`);
    }
    setText("hero-sub", loc.open
      ? `最上位の階級（${ds.brackets[loc.index].label}）に入っています`
      : `あなたより年収が低い人は約${pct(loc.fromBottom)}%`);
  } else {
    setText("hero-label", "あなたの位置");
    setText("hero-value", "－");
    setText("hero-sub", "年収を0～100000万円の範囲で入力してください");
  }
  setText("median", med ? (med.atLeast ? `${fmtMan(med.value)}以上` : `約${fmtMan(med.value)}`) : "－");
  setText("your-bracket", loc ? `${ds.brackets[loc.index].label}（${counts[loc.index] === null ? "秘匿" : `${pct(shares(counts)[loc.index])}%`}）` : "－");
  setText("population", fmtPeople(total));

  setText("chart-title", `${label}の年収分布（${ds.year}年調査）`);
  renderLegend(!!compare, compare?.label, label);
  const out = renderChart($("chart"), {
    brackets: ds.brackets,
    counts,
    compare,
    income: valid ? income : NaN,
    userIndex: loc ? loc.index : -1,
    label,
    multiplier: ds.multiplier,
  });
  const openNote = (out?.openBrackets || [])
    .map((b) => `${b.label}（グラフ外）: ${pct(b.share)}%` + (b.compare !== null ? `（比較: ${pct(b.compare)}%）` : "")
      + (loc && loc.index === b.i ? "（あなたの階級）" : ""))
    .join("、");
  setText("open-note", openNote);

  // 注意
  const warnings = [];
  if (/架空|テスト/.test(ds.survey + ds.title)) warnings.push("表示中のデータは動作確認用の架空データです。実際の統計ではありません。");
  if (counts.some((v) => v === null)) warnings.push("一部の階級の値が秘匿または不明のため、0として計算しています。");
  if (total < SMALL_POPULATION) warnings.push(`推計人数が${fmtPeople(total)}と少ないため、標本誤差が大きい可能性があります。条件を広げると安定します。`);
  const ul = $("warnings");
  ul.replaceChildren(...warnings.map((w) => {
    const li = document.createElement("li");
    li.textContent = w;
    return li;
  }));

  renderTable(ds, counts, compare, loc ? loc.index : -1);
  renderSource([ds]);
  const others = state.yearDatasets.length > 1 ? `この年は${state.yearDatasets.length}表あり、条件に合う最も細かい表を使用しています。` : "";
  const target = state.options.status.length <= 1 ? `対象: ${ds.population}。` : "";
  setText("year-note", `${ds.survey || "統計"}（${ds.year}年・${eraName(ds.year)}調査）を使用しています。${target}${others}`);
}

async function selectYear(year, prev) {
  const entries = state.manifest.datasets.filter((d) => d.year === year);
  state.yearDatasets = await Promise.all(entries.map(loadDataset));
  buildOptions();
  refreshSelects(prev);
  update();
}

async function init() {
  try {
    state.manifest = await fetchJson("data/manifest.json");
  } catch (e) {
    $("nodata").hidden = false;
    setText("nodata-detail", `data/manifest.json を読み込めませんでした（${e.message}）。`);
    return;
  }
  const years = [...new Set(state.manifest.datasets.map((d) => d.year))].sort((a, b) => b - a);
  if (!years.length) {
    $("nodata").hidden = false;
    return;
  }
  const yearSel = $("year");
  for (const y of years) {
    const o = document.createElement("option");
    o.value = String(y);
    o.textContent = `${y}年（${eraName(y)}）調査`;
    yearSel.appendChild(o);
  }
  $("form").hidden = false;
  await selectYear(years[0]);

  yearSel.addEventListener("change", () => selectYear(Number(yearSel.value), currentSelection()));
  for (const dim of DIMS) {
    $(dim).addEventListener("change", () => {
      refreshSelects(currentSelection());
      update();
    });
  }
  $("income").addEventListener("input", update);
  $("form").addEventListener("submit", (e) => e.preventDefault());
  // 画面幅が変わったらグラフを描き直す
  let lastWidth = $("chart").clientWidth;
  window.addEventListener("resize", () => {
    const w = $("chart").clientWidth;
    if (w !== lastWidth) {
      lastWidth = w;
      update();
    }
  });
}

init();
