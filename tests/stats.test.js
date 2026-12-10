// 位置推定の計算のテスト（node --test で実行）
import { test } from "node:test";
import assert from "node:assert/strict";
import { locate, quantile, bracketIndex, pickDataset, cellKey } from "../public/stats.js";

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

test("階級が細かいデータセットを優先する", () => {
  const key = cellKey({ region: "全国", sex: "男女計", age: "全年齢", status: "雇用者" });
  const a = { id: "a", brackets: [1, 2], cells: { [key]: [1, 2] } };
  const b = { id: "b", brackets: [1, 2, 3], cells: { [key]: [1, 2, 3] } };
  const c = { id: "c", brackets: [1, 2, 3, 4], cells: {} };
  assert.equal(pickDataset([a, b, c], key).id, "b");
  assert.equal(pickDataset([c], key), null);
});
