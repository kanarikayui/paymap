"""変換スクリプトのテスト。架空データ（tests/fixtures）を使う。"""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import convert as cv  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def quiet(*_a, **_k):
    pass


def run(name, **kw):
    kw.setdefault("dataset_id", "t")
    return cv.convert(FIX / name, log=quiet, **kw)


class ParseIncomeTest(unittest.TestCase):
    def test_labels(self):
        cases = {
            "50万円未満": (0, 50, False),
            "50～99万円": (50, 100, False),
            "1,000～1,249万円": (1000, 1250, False),
            "１５００万円以上": (1500, None, False),
            "100万円以下": (0, 100, True),
            "100万円超200万円以下": (100, 200, True),
            "2,500万円超": (2500, None, True),
            "01_200～299万円": (200, 300, False),
            "500千円未満": (0, 50, False),
        }
        for label, want in cases.items():
            with self.subTest(label=label):
                self.assertEqual(cv.parse_income(label), want)

    def test_non_brackets(self):
        for label in ("総数", "収入なし", "不詳", "うち300万円未満", "計"):
            with self.subTest(label=label):
                self.assertIsNone(cv.parse_income(label))

    def test_choose_atoms_drops_subtotals(self):
        iv = {"a": (0, 100, False), "b": (100, 200, False), "c": (200, None, False), "sub": (100, None, False)}
        self.assertEqual(cv.choose_atoms(iv), ["a", "b", "c"])

    def test_overlap_is_error(self):
        with self.assertRaises(cv.ConvertError):
            cv.choose_atoms({"a": (0, 150, False), "b": (100, 200, False)})


class HelperTest(unittest.TestCase):
    def test_values(self):
        self.assertEqual(cv.parse_value("1,234"), 1234)
        self.assertEqual(cv.parse_value("-"), 0)
        self.assertIsNone(cv.parse_value("X"))
        self.assertIsNone(cv.parse_value("…"))
        self.assertIsNone(cv.parse_value(""))

    def test_region(self):
        self.assertEqual(cv.region_ok("00000", "全国"), "全国")
        self.assertEqual(cv.region_ok("13000", "13東京都"), "東京都")
        self.assertIsNone(cv.region_ok("13100", "特別区部"))
        self.assertEqual(cv.region_ok(None, "01 北海道"), "北海道")

    def test_labels_keep_leading_numbers(self):
        self.assertEqual(cv.strip_code_prefix("15～24歳"), "15～24歳")
        self.assertEqual(cv.strip_code_prefix("01_男"), "男")
        self.assertTrue(cv.is_total("00_総数"))

    def test_time(self):
        self.assertEqual(cv.time_info("2022000000", "2022年"), (2022, True))
        self.assertEqual(cv.time_info("2023000103", "2023年1～3月期"), (2023, False))
        self.assertEqual(cv.time_info(None, "令和4年"), (2022, True))
        self.assertEqual(cv.time_info(None, "令和5年分"), (2023, True))
        self.assertEqual(cv.time_info(None, "2023年平均"), (2023, True))
        self.assertEqual(cv.time_info(None, "2023年10～12月期"), (2023, False))


class ShugyoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run("synthetic_shugyo.csv", source="shugyo", dataset_id="pref")
        cls.ds = cls.out[0]

    def test_basic(self):
        self.assertEqual(len(self.out), 1)
        ds = self.ds
        self.assertEqual(ds["id"], "shugyo-pref-2022")
        self.assertEqual(ds["year"], 2022)
        self.assertEqual(len(ds["brackets"]), 16)
        self.assertIsNone(ds["brackets"][-1]["hi"])
        self.assertNotIn("closed", ds["brackets"][0])
        self.assertTrue(ds["synthetic"])

    def test_dims(self):
        dims = {d["key"]: d for d in self.ds["dims"]}
        self.assertEqual([d["key"] for d in self.ds["dims"]], ["region", "sex", "age", "status"])
        self.assertNotIn("特別区部", dims["region"]["values"])
        self.assertEqual(dims["region"]["values"][0], "全国")
        self.assertEqual(dims["sex"]["values"][0], "男女計")
        self.assertEqual(dims["age"]["values"][0], "全年齢")
        self.assertIn("15～34歳", dims["age"]["values"])
        self.assertIn("正規の職員・従業員", dims["status"]["values"])

    def test_cells(self):
        c = self.ds["cells"]
        self.assertEqual(c["全国|男|15～24歳|雇用者"][0], 2946)
        okinawa = c["沖縄県|女|65歳以上|雇用者"]
        self.assertIsNone(okinawa[-1])
        self.assertEqual(okinawa[-2], 0)
        for arr in c.values():
            self.assertEqual(len(arr), 16)

    def test_table_item_with_ratio_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ratio.csv"
            rows = list(csv.reader((FIX / "synthetic_shugyo.csv").read_text(encoding="cp932").splitlines()))
            for r in rows[4:]:
                r[1] = "割合"
            with src.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(rows)
            with self.assertRaises(cv.ConvertError):
                cv.convert(src, dataset_id="t", log=quiet)

    def test_cross_table_format_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "cross.csv"
            src.write_text("地域,総数,50万円未満\n全国,100,10\n", encoding="utf-8")
            with self.assertRaises(cv.ConvertError):
                cv.convert(src, dataset_id="t", log=quiet)


class RoudouTest(unittest.TestCase):
    def test_multi_year_and_quarter_excluded(self):
        out = run("synthetic_roudou.csv", source="roudou", dataset_id="koyou")
        self.assertEqual([d["year"] for d in out], [2022, 2023])
        self.assertEqual(out[1]["id"], "roudou-koyou-2023")
        ds = out[1]
        self.assertEqual(ds["unit"], "万人")
        self.assertEqual(ds["multiplier"], 10000)
        self.assertEqual(ds["population"], "役員を除く雇用者")
        self.assertEqual([d["key"] for d in ds["dims"]], ["sex", "status"])
        self.assertIn("男女計|役員を除く雇用者", ds["cells"])
        self.assertIn("女|パート・アルバイト", ds["cells"])
        self.assertEqual(len(ds["brackets"]), 9)

    def test_year_option_selects_one(self):
        out = run("synthetic_roudou.csv", source="roudou", year=2022)
        self.assertEqual([d["year"] for d in out], [2022])


class MinkanTest(unittest.TestCase):
    def test_wide(self):
        (ds,) = run("synthetic_minkan_wide.csv", source="minkan", fmt_name="wide", wide_dim="性別",
                    year=2023, unit="千人", synthetic=True)
        self.assertEqual(ds["id"], "minkan-t-2023")
        self.assertEqual(ds["multiplier"], 1000)
        self.assertEqual(ds["brackets"][0], {"label": "100万円以下", "lo": 0, "hi": 100, "closed": "right"})
        self.assertIsNone(ds["brackets"][-1]["hi"])
        self.assertEqual(ds["dims"][0]["values"], ["男女計", "男", "女"])
        self.assertEqual(ds["cells"]["男"][0], 3823)
        self.assertTrue(ds["synthetic"])
        self.assertEqual(ds["survey"], "民間給与実態統計調査")

    def test_wide_requires_unit(self):
        with self.assertRaises(cv.ConvertError):
            run("synthetic_minkan_wide.csv", source="minkan", fmt_name="wide", wide_dim="性別", year=2023)

    def test_simple_with_extra_dim(self):
        out = run("synthetic_minkan_long.csv", source="minkan", fmt_name="simple", unit="千人")
        self.assertEqual([d["year"] for d in out], [2023, 2024])
        dims = out[0]["dims"]
        self.assertEqual([d["key"] for d in dims], ["sex", "x:業種"])
        self.assertEqual(dims[1]["values"][0], "総数")
        self.assertIn("男|製造業", out[0]["cells"])
        self.assertIn("女|総数", out[0]["cells"])


class OptionsTest(unittest.TestCase):
    def test_other_column_needs_fix_or_dim(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "x.csv"
            src.write_text(
                "年,規模,所得階級,人数\n" + "".join(
                    f"2023,{s},{lab},{n}\n" for s in ("大", "小")
                    for lab, n in (("100万円未満", 1), ("100～199万円", 2), ("200万円以上", 3))),
                encoding="utf-8")
            # 簡易形式では見出しの決まっていない列は自動で絞り込み項目になる
            (ds,) = cv.convert(src, dataset_id="t", fmt_name="simple", unit="人", log=quiet)
            self.assertEqual(ds["dims"][0]["key"], "x:規模")
            (ds,) = cv.convert(src, dataset_id="t", fmt_name="simple", unit="人", fixes={"規模": "大"}, log=quiet)
            self.assertEqual(ds["dims"], [])
            self.assertEqual(ds["cells"][""], [1, 2, 3])

    def test_cli_writes_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = cv.main([str(FIX / "synthetic_roudou.csv"), "--source", "roudou", "--id", "koyou",
                          "--out", tmp, "--url", "https://example.invalid/"])
            self.assertEqual(rc, 0)
            rc = cv.main([str(FIX / "synthetic_shugyo.csv"), "--id", "pref", "--out", tmp])
            self.assertEqual(rc, 0)
            m = read_gz(Path(tmp) / "manifest.json.gz")
            ids = [d["id"] for d in m["datasets"]]
            self.assertEqual(ids, ["roudou-koyou-2023", "roudou-koyou-2022", "shugyo-pref-2022"])
            self.assertTrue(all(d["synthetic"] for d in m["datasets"]))
            # 同じものを再変換しても重複しない
            cv.main([str(FIX / "synthetic_shugyo.csv"), "--id", "pref", "--out", tmp])
            m = read_gz(Path(tmp) / "manifest.json.gz")
            self.assertEqual(len(m["datasets"]), 3)
            self.assertEqual(m["datasets"][0]["file"], "roudou-koyou-2023.json.gz")
            self.assertEqual(m["datasets"][0]["multiplier"], 10000)


def read_gz(path):
    import gzip
    return json.loads(gzip.decompress(Path(path).read_bytes()).decode("utf-8"))


class EncodeTest(unittest.TestCase):
    """画面に送る形（format 3）への変換。"""

    def test_dense_and_scale(self):
        ds = {"id": "x", "dims": [{"key": "sex", "name": "性別", "total": "男女計", "values": ["男女計", "男", "女"]}],
              "brackets": [{"label": "a", "lo": 0, "hi": 1}, {"label": "b", "lo": 1, "hi": None}],
              "cells": {"男女計": [300, 500], "女": [None, 200]}}
        body, parts = cv.encode_dataset(ds)
        self.assertEqual(parts, {})
        self.assertEqual(body["format"], 3)
        self.assertEqual(body["scale"], 100)
        # 男女計, 男（データなし）, 女 の順に、階級の数ずつ並ぶ
        self.assertEqual(body["data"], [3, 5, None, None, None, 2])
        self.assertNotIn("cells", body)
        self.assertNotIn("survey", body)  # 説明は manifest にだけ書く

    def test_non_integer_values_keep_scale_1(self):
        ds = {"id": "x", "dims": [], "brackets": [{"label": "a", "lo": 0, "hi": None}], "cells": {"": [1.5]}}
        body, _ = cv.encode_dataset(ds)
        self.assertEqual((body["scale"], body["data"]), (1, [1.5]))

    def test_split_large_dataset(self):
        (ds,) = run("synthetic_shugyo.csv", source="shugyo", dataset_id="pref")
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / f"{ds['id']}.json"
            old.write_text("{}", encoding="utf-8")
            saved = cv.SPLIT_THRESHOLD
            cv.SPLIT_THRESHOLD = 10
            try:
                main = cv.write_dataset(Path(tmp), ds)
            finally:
                cv.SPLIT_THRESHOLD = saved
            self.assertFalse(old.exists())  # 以前の形式のファイルは消す
            body = read_gz(main)
            self.assertNotIn("data", body)
            regions = body["dims"][0]["values"]
            self.assertEqual(len(body["parts"]), len(regions))
            i = regions.index("全国")
            part = read_gz(Path(tmp) / ds["id"] / f"{i}.json.gz")
            rest = body["dims"][1:]
            combos = 1
            for d in rest:
                combos *= len(d["values"])
            self.assertEqual(len(part["data"]), combos * len(body["brackets"]))
            # 「全国|男|15～24歳|雇用者」の最初の階級を探す
            idx = 0
            for d, v in zip(rest, ("男", "15～24歳", "雇用者")):
                idx = idx * len(d["values"]) + d["values"].index(v)
            self.assertEqual(part["data"][idx * len(body["brackets"])] * body["scale"], 2946)


if __name__ == "__main__":
    unittest.main()
