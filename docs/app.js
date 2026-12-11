// 画面の制御。データの読み込み、入力欄の構築、結果の表示を行う。

import {
  locate, quantile, pickDataset, datasetKey, normalizeDataset, unionDims, sumCounts, shares, pct,
  decodeCells, neededParts, mayHaveData,
} from "./stats.js";
import { renderChart } from "./chart.js";
import { SOURCES, sourceInfo } from "./sources.js";

const $ = (id) => document.getElementById(id);
const state = {
  manifest: [], // データセットの一覧（manifest.json.gz の datasets）
  cache: new Map(), // データセットID → 内容
  source: null,
  year: null,
  datasets: [], // 選択中の統計・年のデータセット
  dims: [], // 選択中の統計・年で使える次元
  totals: {}, // 次元キー → 合計の値
  selects: new Map(), // 次元キー → select 要素（絞り込み欄に出すもの）
  sel: {}, // 次元キー → 選択中の値
};

function eraName(year) {
  if (year >= 2019) return `令和${year - 2018 === 1 ? "元" : year - 2018}年`;
  if (year >= 1989) return `平成${year - 1988 === 1 ? "元" : year - 1988}年`;
  return `昭和${year - 1925}年`;
}

function yearLabel(source, year) {
  return `${year}年${sourceInfo(source).yearSuffix}（${eraName(year)}）`;
}

function fmtMan(v) {
  return `${Math.round(v).toLocaleString()}万円`;
}

function fmtPeople(n) {
  if (n >= 10000) return `約${(n / 10000).toLocaleString(undefined, { maximumFractionDigits: n >= 1e6 ? 0 : 1 })}万人`;
  return `約${Math.round(n).toLocaleString()}人`;
}

function setText(id, text) {
  $(id).textContent = text;
}

async function fetchJson(path) {
  const res = await fetch(path, { cache: "no-cache" });
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

/**
 * データファイルを読む。gzip で圧縮されたファイル（.json.gz）はブラウザ内で伸長する。
 * サーバーが Content-Encoding: gzip で送った場合はブラウザが伸長済みなので、先頭のバイトで判断する。
 */
async function fetchData(path) {
  const res = await fetch(path, { cache: "no-cache" });
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  const buf = new Uint8Array(await res.arrayBuffer());
  if (buf[0] === 0x1f && buf[1] === 0x8b) {
    if (typeof DecompressionStream === "undefined") {
      throw new Error("このブラウザは圧縮データの伸長（DecompressionStream）に対応していません");
    }
    const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Response(stream).json();
  }
  return JSON.parse(new TextDecoder().decode(buf));
}

async function loadDataset(entry) {
  if (!state.cache.has(entry.id)) {
    state.cache.set(entry.id, (async () => {
      const body = await fetchData(`data/${entry.file}`);
      if (body.format !== 3) return normalizeDataset({ ...entry, ...body });
      // format 3: 説明は manifest、人数は1次元の配列。分割されていれば必要な分だけ後で読む。
      const ds = {
        ...entry,
        dims: body.dims,
        brackets: body.brackets,
        scale: body.scale,
        parts: body.parts || null,
        loadedParts: new Set(),
        partLoads: new Map(),
        cells: {},
      };
      if (body.data) decodeCells(ds.dims, ds.brackets.length, body.data, ds.scale, [], ds.cells);
      return ds;
    })());
  }
  return state.cache.get(entry.id);
}

/** 選択の表示と比較に必要な分割ファイルを読み込む */
async function loadParts(sels) {
  const jobs = [];
  for (const ds of state.datasets) {
    for (const i of neededParts(ds, sels)) {
      if (ds.loadedParts.has(i)) continue;
      if (!ds.partLoads.has(i)) {
        const path = `data/${ds.file.replace(/\.json(\.gz)?$/, "")}/${i}.json.gz`;
        ds.partLoads.set(i, fetchData(path).then((part) => {
          decodeCells(ds.dims.slice(1), ds.brackets.length, part.data, ds.scale, [ds.dims[0].values[i]], ds.cells);
          ds.loadedParts.add(i);
        }).finally(() => ds.partLoads.delete(i)));
      }
      jobs.push(ds.partLoads.get(i));
    }
  }
  await Promise.all(jobs);
}

function dimName(dim) {
  return sourceInfo(state.source).dimNames[dim.key] || dim.name;
}

// ---------------------------------------------------------------- 絞り込み

function hasData(sel) {
  return mayHaveData(state.datasets, sel, state.totals);
}

/** 比較対象: 同じ表で、就業の形態以外をすべて合計にしたもの */
function compareSelOf(sel) {
  return Object.fromEntries(state.dims.map((d) => [d.key, d.key === "status" ? sel.status : d.total]));
}

let selectionToken = 0;

/**
 * 選択を確定する。必要な分割ファイルを読み込み、データのある組み合わせにそろえてから表示する。
 * 読み込み中に別の選択がされた場合は、古い方の結果を捨てる。
 */
async function applySelection(prev) {
  const token = ++selectionToken;
  let sel = resolveSelection(prev);
  try {
    for (let k = 0; k < 3; k++) {
      await loadParts([sel, compareSelOf(sel)]);
      if (token !== selectionToken) return;
      const next = resolveSelection(sel);
      if (state.dims.every((d) => next[d.key] === sel[d.key])) break;
      sel = next;
    }
  } catch (e) {
    if (token !== selectionToken) return;
    showError(`データを読み込めませんでした（${e.message}）。`);
    return;
  }
  state.sel = sel;
  refreshFilters();
  update();
}

function showError(text) {
  $("result").hidden = true;
  $("nodata").hidden = false;
  setText("nodata-title", "統計データを読み込めませんでした");
  $("nodata-help").hidden = true;
  setText("nodata-detail", `${text}ページを再読み込みしてください。`);
}

function defaultValue(dim) {
  if (dim.key === "status") {
    for (const re of sourceInfo(state.source).statusDefault) {
      const hit = dim.values.find((v) => re.test(v));
      if (hit) return hit;
    }
  }
  return dim.values.includes(dim.total) ? dim.total : dim.values[0];
}

/** 前の選択をできるだけ引き継ぎ、データのある組み合わせにそろえる */
function resolveSelection(prev) {
  const sel = {};
  for (const d of state.dims) {
    sel[d.key] = prev && d.values.includes(prev[d.key]) ? prev[d.key] : defaultValue(d);
  }
  if (hasData(sel)) return sel;
  // 細かい条件から順に既定値へ戻す
  for (const d of [...state.dims].reverse()) {
    sel[d.key] = defaultValue(d);
    if (hasData(sel)) return sel;
  }
  // それでも無ければ、存在する組み合わせのどれかを使う
  const ds = state.datasets.find((x) => Object.keys(x.cells).length > 0);
  if (!ds) return sel;
  const first = Object.keys(ds.cells)[0].split("|");
  for (const d of state.dims) {
    const i = ds.dims.findIndex((x) => x.key === d.key);
    sel[d.key] = i >= 0 ? first[i] : d.total;
  }
  return sel;
}

/** 絞り込み欄を作る（選択肢が2つ以上ある次元だけ表示する） */
function buildFilters() {
  const box = $("filters");
  box.replaceChildren();
  state.selects.clear();
  for (const d of state.dims) {
    if (d.values.length <= 1) continue;
    const label = document.createElement("label");
    label.className = "field";
    const span = document.createElement("span");
    span.textContent = dimName(d);
    const select = document.createElement("select");
    select.dataset.dim = d.key;
    select.addEventListener("change", () => applySelection({ ...state.sel, [d.key]: select.value }));
    label.append(span, select);
    box.appendChild(label);
    state.selects.set(d.key, select);
  }
  $("filters-box").hidden = state.selects.size === 0;
}

/** 選択肢を描き直し、データの無い組み合わせを選べないようにする */
function refreshFilters() {
  for (const d of state.dims) {
    const select = state.selects.get(d.key);
    if (!select) continue;
    select.replaceChildren();
    for (const v of d.values) {
      const o = document.createElement("option");
      o.value = v;
      const ok = hasData({ ...state.sel, [d.key]: v });
      o.textContent = ok ? v : `${v}（データなし）`;
      o.disabled = !ok;
      select.appendChild(o);
    }
    select.value = state.sel[d.key];
  }
}

// ---------------------------------------------------------------- 表示

function describe(sel) {
  const parts = [];
  for (const d of state.dims) {
    const v = sel[d.key];
    if (d.key === "region" || d.key === "status" || v !== d.total) parts.push(v);
  }
  return parts.length ? parts.join("・") : `${state.datasets[0]?.population || ""}全体`;
}

/** 凡例。年収が未入力のときは「あなた」の項目を出さない。 */
function renderLegend(hasCompare, compareLabel, label, hasIncome) {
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
  if (hasIncome) item("sw-user", "あなたの階級");
  if (hasCompare) item("sw-line", compareLabel);
  if (hasIncome) item("sw-marker", "あなたの年収");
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

function renderSourceInfo() {
  const info = sourceInfo(state.source);
  $("source-info").hidden = false;
  setText("source-name", `${info.name}について`);
  const rows = [["source-org", info.org], ["source-cycle", info.cycle], ["source-target", info.target], ["source-income", info.income]];
  for (const [id, text] of rows) {
    $(id).textContent = text || "－";
  }
  const ul = $("source-notes");
  ul.replaceChildren(...info.notes.map((n) => {
    const li = document.createElement("li");
    li.textContent = n;
    return li;
  }));
}

function renderSource(ds) {
  const name = [ds.survey, ds.tableNo, ds.title].filter(Boolean).join(" ");
  const used = document.createElement("p");
  used.className = "small";
  used.textContent = `使用データ: ${name}（${yearLabel(ds.source, ds.year)}、単位: ${ds.unit}）`;
  $("used-data").replaceChildren(used);

  // 出典: {機関}「{統計名}」（{入手先}、{URL}）を加工して作成。
  // 利用規約（政府標準利用規約・e-Stat 利用規約）に従い、出典と加工したことを、ページ下部とグラフの直下の両方に書く。
  // グラフだけを切り取って使われても出典が分かるようにするため。
  const credit = $("credit");
  credit.replaceChildren(...creditNodes(ds));
  $("chart-credit").replaceChildren(...creditNodes(ds));
}

function creditNodes(ds) {
  if (ds.synthetic) return [document.createTextNode("出典: なし（動作確認用の架空データです）。")];
  const credit = document.createDocumentFragment();
  const info = sourceInfo(ds.source);
  const survey = SOURCES[ds.source] ? info.name : ds.survey;
  const head = `出典: ${info.credit.org}「${survey}」`;
  const url = ds.url && /^https:\/\//.test(ds.url) ? ds.url : "";
  // 入手先は URL のドメインから判断し、無ければ統計ごとの既定値を使う
  const host = url ? new URL(url).hostname : "";
  const via = host.endsWith("e-stat.go.jp") ? "政府統計の総合窓口（e-Stat）"
    : host.endsWith("nta.go.jp") ? "国税庁ホームページ"
      : info.credit.via;
  const inner = [];
  if (via) inner.push(document.createTextNode(via));
  if (url) {
    if (inner.length) inner.push(document.createTextNode("、"));
    const a = document.createElement("a");
    a.href = url;
    a.rel = "noopener";
    a.target = "_blank";
    a.textContent = url;
    inner.push(a);
  }
  credit.append(document.createTextNode(head));
  if (inner.length) credit.append(document.createTextNode("（"), ...inner, document.createTextNode("）"));
  credit.append(document.createTextNode("を加工して作成。"));
  return [credit];
}

/**
 * 比較用の分布を探す。同じ表を優先し、無ければ同じ統計・同じ年の、所得階級の区切りが同じ別の表から探す。
 */
function findCompare(ds, key, compareSel) {
  const sameBrackets = (a, b) => a.brackets.length === b.brackets.length
    && a.brackets.every((x, i) => x.lo === b.brackets[i].lo && x.hi === b.brackets[i].hi);
  const candidates = [ds, ...state.datasets.filter((d) => d !== ds && sameBrackets(d, ds))];
  for (const c of candidates) {
    const ck = datasetKey(c, compareSel, state.totals);
    if (ck === null || !c.cells[ck] || (c === ds && ck === key)) continue;
    return { counts: c.cells[ck], label: describe(compareSel) };
  }
  return null;
}

function update() {
  const sel = state.sel;
  const picked = pickDataset(state.datasets, sel, state.totals);
  const result = $("result");
  if (!picked) {
    result.hidden = true;
    return;
  }
  result.hidden = false;
  const { ds, key } = picked;
  const info = sourceInfo(ds.source);
  const counts = ds.cells[key];
  const incomeRaw = $("income").value;
  const income = incomeRaw === "" ? NaN : Number(incomeRaw);
  const valid = Number.isFinite(income) && income >= 0 && income <= 100000;

  const compare = findCompare(ds, key, compareSelOf(sel));

  const loc = valid ? locate(ds.brackets, counts, income) : null;
  const label = describe(sel);
  const med = quantile(ds.brackets, counts, 0.5);
  const total = sumCounts(counts) * ds.multiplier;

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
    // 数字として読めない文字が入っているときも value は空になるため、badInput で未入力と区別する
    const empty = incomeRaw === "" && !$("income").validity.badInput;
    setText("hero-sub", empty
      ? "年収を入力すると、上位何%にあたるかを表示します"
      : "年収を0～100000万円の範囲で入力してください");
  }
  setText("median", med ? (med.atLeast ? `${fmtMan(med.value)}以上` : `約${fmtMan(med.value)}`) : "－");
  setText("your-bracket", loc
    ? `${ds.brackets[loc.index].label}（${counts[loc.index] === null ? "秘匿" : `${pct(shares(counts)[loc.index])}%`}）`
    : "－");
  setText("population", fmtPeople(total));

  setText("chart-title", `${label}の年収分布（${info.name}、${yearLabel(ds.source, ds.year)}）`);
  renderLegend(!!compare, compare?.label, label, !!loc);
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

  const warnings = [];
  if (ds.synthetic) warnings.push("表示中のデータは動作確認用の架空データです。実際の統計ではありません。");
  if (counts.some((v) => v === null)) warnings.push("一部の階級の値が秘匿または不明のため、0として計算しています。");
  if (total < info.smallPopulation) {
    warnings.push(`推計人数が${fmtPeople(total)}と少ないため、標本誤差が大きい可能性があります。条件を広げると安定します。`);
  }
  if (ds.multiplier >= 10000 && counts.some((v) => v !== null && v > 0 && v <= 2)) {
    warnings.push(`人数が${ds.unit}単位で丸められているため、人数の少ない階級は誤差が大きくなります。`);
  }
  $("warnings").replaceChildren(...warnings.map((w) => {
    const li = document.createElement("li");
    li.textContent = w;
    return li;
  }));

  renderTable(ds, counts, compare, loc ? loc.index : -1);
  renderSource(ds);
  const others = state.datasets.length > 1 ? `この年は${state.datasets.length}表あり、条件に合う最も細かい表を使用しています。` : "";
  const target = state.selects.has("status") ? "" : `対象: ${ds.population}。`;
  setText("year-note", `${info.name}、${yearLabel(ds.source, ds.year)}のデータを使用しています。${target}${others}`);
}

// ---------------------------------------------------------------- 統計・年の切り替え

function yearsOf(source) {
  return [...new Set(state.manifest.filter((d) => d.source === source).map((d) => d.year))].sort((a, b) => b - a);
}

function fillYears() {
  const select = $("year");
  select.replaceChildren();
  for (const y of yearsOf(state.source)) {
    const o = document.createElement("option");
    o.value = String(y);
    o.textContent = yearLabel(state.source, y);
    select.appendChild(o);
  }
  select.value = String(state.year);
  select.disabled = select.options.length <= 1;
}

async function selectSourceYear(source, year) {
  const years = yearsOf(source);
  state.source = source;
  state.year = years.includes(year) ? year : years[0];
  const entries = state.manifest.filter((d) => d.source === source && d.year === state.year);
  const token = ++selectionToken;
  let datasets;
  try {
    datasets = await Promise.all(entries.map(loadDataset));
  } catch (e) {
    showError(`データを読み込めませんでした（${e.message}）。`);
    return;
  }
  if (token !== selectionToken) return;
  $("nodata").hidden = true;
  state.datasets = datasets;
  state.dims = unionDims(state.datasets);
  state.totals = Object.fromEntries(state.dims.map((d) => [d.key, d.total]));
  fillYears();
  buildFilters();
  renderSourceInfo();
  await applySelection(state.sel);
}

async function init() {
  try {
    const manifest = await fetchData("data/manifest.json.gz")
      .catch(() => fetchJson("data/manifest.json")); // 以前の形式（圧縮なし）
    state.manifest = (manifest.datasets || []).map((d) => ({ ...d, source: d.source || "shugyo" }));
  } catch (e) {
    $("nodata").hidden = false;
    setText("nodata-detail", `data/manifest.json.gz を読み込めませんでした（${e.message}）。`);
    return;
  }
  if (!state.manifest.length) {
    $("nodata").hidden = false;
    return;
  }
  // 統計の種類（SOURCES に書いた順、未知のものは後ろ）
  const known = Object.keys(SOURCES);
  const sources = [...new Set(state.manifest.map((d) => d.source))]
    .sort((a, b) => (known.indexOf(a) + 1 || 99) - (known.indexOf(b) + 1 || 99));
  const srcSel = $("source");
  for (const s of sources) {
    const o = document.createElement("option");
    o.value = s;
    o.textContent = sourceInfo(s).name;
    srcSel.appendChild(o);
  }
  srcSel.disabled = sources.length <= 1;
  $("form").hidden = false;
  await selectSourceYear(sources[0], null);

  srcSel.addEventListener("change", () => selectSourceYear(srcSel.value, state.year));
  $("year").addEventListener("change", () => selectSourceYear(state.source, Number($("year").value)));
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
