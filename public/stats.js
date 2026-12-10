// 所得階級データから位置（パーセンタイル）や分位点を推定する計算。
// 階級内では人が一様に分布していると仮定して線形補間する。
// 階級は [lo, hi) の半開区間（万円）。hi が null の階級は上限の無い開放階級。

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
    if (income >= b.lo && (b.hi === null || income < b.hi)) return i;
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

/** データセットの組み合わせキー */
export function cellKey(sel) {
  return [sel.region, sel.sex, sel.age, sel.status].join("|");
}

/**
 * 指定の組み合わせを含むデータセットのうち、階級が最も細かいものを選ぶ。
 * 同数なら先に並んでいるものを優先する。
 */
export function pickDataset(datasets, key) {
  let best = null;
  for (const ds of datasets) {
    if (!ds.cells[key]) continue;
    if (!best || ds.brackets.length > best.brackets.length) best = ds;
  }
  return best;
}

/** 0.123 → "12.3" */
export function pct(x, digits = 1) {
  return (x * 100).toFixed(digits);
}
