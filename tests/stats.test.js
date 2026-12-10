// 位置推定の計算のテスト（node --test で実行）
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  locate, quantile, bracketIndex, pickDataset, datasetKey, normalizeDataset, unionDims,
  decodeCells, neededParts, mayHaveData,
} from "../docs/stats.js";

const B = [
  { label: "100万円未満", lo: 0, hi: 100 },
  { label: "100～199万円", lo: 100, hi: 200 },
  { label: "200～399万円", lo: 200, hi: 400 },
  { label: "400万円以上", lo: 400, hi: null },
];
const C = [10, 30, 40, 20];

test("階級の境界は下限を含み上限を含まない", () => {
  assert.equal(bracketIndex(B, 99.9), 0);
  assert.equal(bracketIndex(B, 100), 1);
  assert.equal(bracketIndex(B, 400), 3);
  assert.equal(bracketIndex(B, 0), 0);
});

test("階級内は線形補間する", () => {
  const r = locate(B, C, 150);
  assert.equal(r.index, 1);
  assert.ok(Math.abs(r.fromBottom - 0.25) < 1e-9); // 10 + 30*0.5 = 25
  assert.ok(Math.abs(r.fromTop - 0.75) < 1e-9);
  assert.equal(r.open, false);
});

test("開放階級では上位の割合を『以内』として返す", () => {
  const r = locate(B, C, 1000);
  assert.equal(r.open, true);
  assert.ok(Math.abs(r.fromTop - 0.2) < 1e-9);
});

test("欠損は0とみなし、フラグを立てる", () => {
  const r = locate(B, [10, null, 40, 20], 150);
  assert.equal(r.hasMissing, true);
  assert.equal(r.total, 70);
});

test("中央値", () => {
  const q = quantile(B, C, 0.5);
  assert.equal(q.atLeast, false);
  assert.ok(Math.abs(q.value - 250) < 1e-9); // 40人目までで 40、残り10/40 → 200+50
  const top = quantile(B, [1, 1, 1, 10], 0.5);
  assert.deepEqual(top, { value: 400, atLeast: true });
});

test("上限を含む階級（以下・超）の境界", () => {
  const R = [
    { label: "100万円以下", lo: 0, hi: 100, closed: "right" },
    { label: "100万円超200万円以下", lo: 100, hi: 200, closed: "right" },
    { label: "200万円超", lo: 200, hi: null, closed: "right" },
  ];
  assert.equal(bracketIndex(R, 0), 0);
  assert.equal(bracketIndex(R, 100), 0);
  assert.equal(bracketIndex(R, 100.5), 1);
  assert.equal(bracketIndex(R, 200), 1);
  assert.equal(bracketIndex(R, 201), 2);
});

const T = { region: "全国", sex: "男女計", status: "雇用者" };

function ds(id, dims, cells, n = 2) {
  return { id, dims, cells, brackets: Array.from({ length: n }, (_, i) => ({ lo: i, hi: i + 1 })) };
}

test("階級が細かいデータセットを優先する", () => {
  const dims = [{ key: "sex", total: "男女計", values: ["男女計", "男"] }];
  const a = ds("a", dims, { 男: [1, 2] }, 2);
  const b = ds("b", dims, { 男: [1, 2, 3] }, 3);
  const c = ds("c", dims, {}, 4);
  assert.equal(pickDataset([a, b, c], { sex: "男" }, T).ds.id, "b");
  assert.equal(pickDataset([c], { sex: "男" }, T), null);
});

test("データセットに無い次元は合計のときだけ対応する", () => {
  const pref = ds("pref", [{ key: "region", total: "全国" }, { key: "sex", total: "男女計" }],
    { "全国|男": [1, 1], "東京都|男": [1, 1] });
  const nat = ds("nat", [{ key: "sex", total: "男女計" }, { key: "status", total: "雇用者" }],
    { "男|正規": [1, 1, 1], "男|雇用者": [1, 1, 1] }, 3);
  assert.equal(datasetKey(pref, { region: "東京都", sex: "男", status: "雇用者" }, T), "東京都|男");
  assert.equal(datasetKey(pref, { region: "東京都", sex: "男", status: "正規" }, T), null);
  // 全国・雇用者なら階級の細かい nat を使う
  assert.equal(pickDataset([pref, nat], { region: "全国", sex: "男", status: "雇用者" }, T).ds.id, "nat");
  assert.equal(pickDataset([pref, nat], { region: "東京都", sex: "男", status: "雇用者" }, T).ds.id, "pref");
  assert.equal(pickDataset([pref, nat], { region: "東京都", sex: "男", status: "正規" }, T), null);
});

test("旧形式のデータセットを新形式にそろえる", () => {
  const old = {
    survey: "テスト用架空データ", title: "", population: "有業者",
    dims: { region: ["全国"], sex: ["男女計"], age: ["全年齢"], status: ["雇用者"] },
    cells: { "全国|男女計|全年齢|雇用者": [1] }, brackets: [],
  };
  const n = normalizeDataset(old);
  assert.equal(n.source, "shugyo");
  assert.equal(n.synthetic, true);
  assert.deepEqual(n.dims.map((d) => d.key), ["region", "sex", "age", "status"]);
  assert.equal(n.dims[3].total, "有業者");
  assert.equal(datasetKey(n, { region: "全国", sex: "男女計", age: "全年齢", status: "雇用者" }, {}), "全国|男女計|全年齢|雇用者");
});

test("次元をまとめ、合計を先頭にする", () => {
  const u = unionDims([
    { dims: [{ key: "sex", name: "男女", total: "男女計", values: ["男", "男女計"] }] },
    { dims: [{ key: "sex", name: "男女", total: "男女計", values: ["女"] }, { key: "x:業種", name: "業種", total: "総数", values: ["総数", "製造業"] }] },
  ]);
  assert.deepEqual(u.map((d) => d.key), ["sex", "x:業種"]);
  assert.deepEqual(u[0].values, ["男女計", "男", "女"]);
});

test("1次元の配列を cells に戻す（scale を掛け、データなしの組み合わせは除く）", () => {
  const dims = [
    { key: "sex", total: "男女計", values: ["男女計", "男"] },
    { key: "status", total: "雇用者", values: ["雇用者", "正規", "非正規"] },
  ];
  const data = [1, 2, 3, 4, null, null, 5, null, null, null, 7, 8];
  const cells = decodeCells(dims, 2, data, 100);
  assert.deepEqual(cells, {
    "男女計|雇用者": [100, 200],
    "男女計|正規": [300, 400],
    "男|雇用者": [500, null],
    "男|非正規": [700, 800],
  });
  // 分割ファイル: 先頭の次元の値をキーの先頭に付ける
  const part = decodeCells(dims.slice(1), 1, [1, null, 2], 1, ["東京都"]);
  assert.deepEqual(part, { "東京都|雇用者": [1], "東京都|非正規": [2] });
  assert.throws(() => decodeCells(dims, 2, [1, 2], 1));
});

test("分割されたデータセットは、読み込む前はファイルがあればデータありとみなす", () => {
  const dims = [{ key: "region", total: "全国", values: ["全国", "北海道", "青森県"] }, { key: "sex", total: "男女計", values: ["男女計"] }];
  const d = { ...ds("p", dims, { "全国|男女計": [1, 1] }), parts: [true, true, false], loadedParts: new Set([0]) };
  const totals = { region: "全国", sex: "男女計" };
  assert.deepEqual(neededParts(d, [{ region: "北海道", sex: "男女計" }, { region: "全国", sex: "男女計" }]), [1, 0]);
  assert.deepEqual(neededParts(d, [{ region: "青森県" }]), []);
  assert.equal(mayHaveData([d], { region: "全国", sex: "男女計" }, totals), true);
  assert.equal(mayHaveData([d], { region: "北海道", sex: "男女計" }, totals), true);
  assert.equal(mayHaveData([d], { region: "青森県", sex: "男女計" }, totals), false);
  d.loadedParts.add(1); // 読み込んだのにデータが無ければ、データなし
  assert.equal(mayHaveData([d], { region: "北海道", sex: "男女計" }, totals), false);
  assert.deepEqual(neededParts(ds("q", dims, {}), [{ region: "全国" }]), []);
});
