// 所得階級データから位置（パーセンタイル）や分位点を推定する計算。
// 階級内では人が一様に分布していると仮定して線形補間する。
// 階級は通常 [lo, hi) の半開区間（万円）。closed が "right" の階級は (lo, hi]（例: 100万円超200万円以下）。
// hi が null の階級は上限の無い開放階級。

/** 欠損（null）を 0 とみなした合計 */
export function sumCounts(counts) {
  return counts.reduce((a, v) => a + (v ?? 0), 0);
}

/** 各階級の割合（0～1）。合計が 0 のときは null */
export function shares(counts) {
  const total = sumCounts(counts);
  if (total <= 0) return null;
  return counts.map((v) => (v ?? 0) / total);
}

/** 年収が属する階級の番号 */
export function bracketIndex(brackets, income) {
  for (let i = 0; i < brackets.length; i++) {
    const b = brackets[i];
    if (b.closed === "right") {
      const aboveLo = i === 0 ? income >= b.lo : income > b.lo;
      if (aboveLo && (b.hi === null || income <= b.hi)) return i;
    } else if (income >= b.lo && (b.hi === null || income < b.hi)) {
      return i;
    }
  }
  // 最下位の下限より小さい（負の値など）場合は最初の階級
  return income < brackets[0].lo ? 0 : brackets.length - 1;
}

/**
 * 年収の位置を推定する。
 * @returns {{total:number, index:number, below:number, fromBottom:number, fromTop:number,
 *            open:boolean, hasMissing:boolean}}
 *   fromBottom: 自分より年収が低い人の割合（0～1）
 *   fromTop:    自分以上の人の割合（0～1）。open が true のときは「この割合以内」を意味する。
 */
export function locate(brackets, counts, income) {
  const total = sumCounts(counts);
  const hasMissing = counts.some((v) => v === null || v === undefined);
  if (total <= 0) return null;
  const index = bracketIndex(brackets, income);
  let below = 0;
  for (let i = 0; i < index; i++) below += counts[i] ?? 0;
  const b = brackets[index];
  const c = counts[index] ?? 0;
  const open = b.hi === null;
  if (!open) {
    const t = Math.min(1, Math.max(0, (income - b.lo) / (b.hi - b.lo)));
    below += c * t;
  }
  const fromBottom = below / total;
  return { total, index, below, fromBottom, fromTop: 1 - fromBottom, open, hasMissing };
}

/**
 * 分位点（例: p=0.5 で中央値）を推定する。
 * 開放階級に入る場合は {value: 下限, atLeast: true} を返す。
 */
export function quantile(brackets, counts, p) {
  const total = sumCounts(counts);
  if (total <= 0) return null;
  const target = total * p;
  let acc = 0;
  for (let i = 0; i < brackets.length; i++) {
    const c = counts[i] ?? 0;
    const b = brackets[i];
    if (acc + c >= target && c > 0) {
      if (b.hi === null) return { value: b.lo, atLeast: true };
      return { value: b.lo + ((target - acc) / c) * (b.hi - b.lo), atLeast: false };
    }
    acc += c;
  }
  const last = brackets[brackets.length - 1];
  return { value: last.lo, atLeast: last.hi === null };
}

// ---------------------------------------------------------------- データセット

const LEGACY_DIMS = ["region", "sex", "age", "status"];
const LEGACY_TOTALS = { region: "全国", sex: "男女計", age: "全年齢" };

/**
 * 旧形式（次元が region/sex/age/status の4つ固定）のデータセットを新形式にそろえる。
 * 新形式: dims = [{key, name, total, values}]、cells のキーは dims の順に値を "|" でつないだもの。
 */
export function normalizeDataset(ds) {
  if (Array.isArray(ds.dims)) return { source: "shugyo", synthetic: false, ...ds };
  const dims = LEGACY_DIMS.map((key) => ({
    key,
    name: key,
    total: LEGACY_TOTALS[key] ?? ds.population,
    values: ds.dims?.[key] ?? [],
  }));
  return {
    ...ds,
    source: ds.source || "shugyo",
    synthetic: ds.synthetic ?? /架空|テスト/.test(`${ds.survey}${ds.title}`),
    dims,
  };
}

/**
 * format 3 の1次元の配列（次元の値の全組み合わせ順、先頭の次元が外側）を cells（キー → 配列）に戻す。
 * 値には scale を掛けて元の単位に戻す。全ての値が null の組み合わせはデータなしとして入れない。
 * @param {object[]} dims 配列に含まれる次元（分割ファイルでは先頭の次元を除いたもの）
 * @param {number} n 所得階級の数
 * @param {(number|null)[]} data
 * @param {number} scale
 * @param {string[]} prefix キーの先頭に付ける値（分割ファイルの先頭の次元の値）
 * @param {object} cells 書き込み先
 */
export function decodeCells(dims, n, data, scale, prefix = [], cells = {}) {
  const sizes = dims.map((d) => d.values.length);
  const combos = sizes.reduce((a, b) => a * b, 1);
  if (data.length !== combos * n) throw new Error(`データの長さが合いません（${data.length} ≠ ${combos} × ${n}）`);
  const idx = sizes.map(() => 0);
  for (let c = 0; c < combos; c++) {
    const arr = data.slice(c * n, (c + 1) * n);
    if (arr.some((v) => v !== null)) {
      const key = [...prefix, ...dims.map((d, j) => d.values[idx[j]])].join("|");
      cells[key] = arr.map((v) => (v === null ? null : v * scale));
    }
    // 最後の次元から順に繰り上げる
    for (let j = sizes.length - 1; j >= 0; j--) {
      if (++idx[j] < sizes[j]) break;
      idx[j] = 0;
    }
  }
  return cells;
}

/**
 * 分割されたデータセットで、選択に必要な分割ファイルの番号（先頭の次元の値の位置）を返す。
 * 読み込み済みかどうかは問わない。分割されていなければ空の配列。
 */
export function neededParts(ds, sels) {
  if (!ds.parts) return [];
  const d0 = ds.dims[0];
  const out = new Set();
  for (const sel of sels) {
    const i = d0.values.indexOf(sel[d0.key] ?? d0.total);
    if (i >= 0 && ds.parts[i]) out.add(i);
  }
  return [...out];
}

/**
 * 選択に対応するデータがあるか。分割ファイルを読み込んでいない場合は、そのファイルがあればデータがあるとみなす。
 */
export function mayHaveData(datasets, sel, totals) {
  return datasets.some((ds) => {
    const key = datasetKey(ds, sel, totals);
    if (key === null) return false;
    if (ds.cells[key]) return true;
    const [i] = neededParts(ds, [sel]);
    return i !== undefined && !ds.loadedParts?.has(i);
  });
}

/**
 * 複数のデータセットの次元をまとめる。
 * @returns {{key, name, total, values}[]} 先に出てきた順
 */
export function unionDims(datasets) {
  const map = new Map();
  for (const ds of datasets) {
    for (const d of ds.dims) {
      if (!map.has(d.key)) map.set(d.key, { key: d.key, name: d.name, total: d.total, values: [] });
      const u = map.get(d.key);
      for (const v of d.values) if (!u.values.includes(v)) u.values.push(v);
    }
  }
  for (const u of map.values()) {
    const i = u.values.indexOf(u.total);
    if (i > 0) u.values.unshift(...u.values.splice(i, 1));
  }
  return [...map.values()];
}

/**
 * 選択（次元キー → 値）に対応する、そのデータセットのキー。
 * データセットに無い次元は合計（totals[次元]）が選ばれている場合だけ対応できる。
 */
export function datasetKey(ds, sel, totals) {
  for (const [k, v] of Object.entries(sel)) {
    if (!ds.dims.some((d) => d.key === k) && v !== totals[k]) return null;
  }
  return ds.dims.map((d) => sel[d.key] ?? d.total).join("|");
}

/**
 * 選択に対応するデータを持つデータセットのうち、階級が最も細かいものを選ぶ。
 * 同数なら先に並んでいるものを優先する。
 * @returns {{ds, key} | null}
 */
export function pickDataset(datasets, sel, totals) {
  let best = null;
  for (const ds of datasets) {
    const key = datasetKey(ds, sel, totals);
    if (key === null || !ds.cells[key]) continue;
    if (!best || ds.brackets.length > best.ds.brackets.length) best = { ds, key };
  }
  return best;
}

/** 0.123 → "12.3" */
export function pct(x, digits = 1) {
  return (x * 100).toFixed(digits);
}
