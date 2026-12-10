"""変換スクリプトのテスト。架空データ（tests/fixtures）を使う。"""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import convert_estat as ce  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "synthetic_estat.csv"


def quiet(*_a, **_k):
    pass


class ParseIncomeTest(unittest.TestCase):
    def test_labels(self):
        cases = {
            "50万円未満": (0, 50),
            "50～99万円": (50, 100),
            "1,000～1,249万円": (1000, 1250),
            "１５００万円以上": (1500, None),
            "100万円以下": (0, 100),
            "100万円超200万円以下": (100, 200),
            "01_200～299万円": (200, 300),
            "500千円未満": (0, 50),
        }
        for label, want in cases.items():
            with self.subTest(label=label):
                self.assertEqual(ce.parse_income(label), want)

    def test_non_brackets(self):
        for label in ("総数", "収入なし", "不詳", "うち300万円未満"):
            with self.subTest(label=label):
                self.assertIsNone(ce.parse_income(label))

    def test_choose_atoms_drops_subtotals(self):
        iv = {"a": (0, 100), "b": (100, 200), "c": (200, None), "sub": (100, None)}
        self.assertEqual(ce.choose_atoms(iv), ["a", "b", "c"])

    def test_overlap_is_error(self):
        with self.assertRaises(ce.ConvertError):
            ce.choose_atoms({"a": (0, 150), "b": (100, 200)})


class ValueTest(unittest.TestCase):
    def test_values(self):
        self.assertEqual(ce.parse_value("1,234"), 1234)
        self.assertEqual(ce.parse_value("-"), 0)
        self.assertIsNone(ce.parse_value("X"))
        self.assertIsNone(ce.parse_value("…"))
        self.assertIsNone(ce.parse_value(""))

    def test_region(self):
        self.assertEqual(ce.region_ok("00000", "全国"), "全国")
        self.assertEqual(ce.region_ok("13000", "13東京都"), "東京都")
        self.assertIsNone(ce.region_ok("13100", "特別区部"))
        self.assertEqual(ce.region_ok(None, "01 北海道"), "北海道")

    def test_labels_keep_leading_numbers(self):
        self.assertEqual(ce.strip_code_prefix("15～24歳"), "15～24歳")
        self.assertEqual(ce.strip_code_prefix("01_男"), "男")
        self.assertTrue(ce.is_total("00_総数"))

    def test_year(self):
        self.assertEqual(ce.year_from("2022000000", "2022年"), 2022)
        self.assertEqual(ce.year_from(None, "令和4年"), 2022)
        self.assertEqual(ce.year_from(None, "平成29年"), 2017)


class ConvertFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ds = ce.convert(FIXTURE, dataset_id="t", population="有業者", fixes={}, log=quiet)

    def test_basic(self):
        ds = self.ds
        self.assertEqual(ds["year"], 2022)
        self.assertEqual(len(ds["brackets"]), 16)
        self.assertIsNone(ds["brackets"][-1]["hi"])
        self.assertEqual(ds["brackets"][1]["label"], "50～99万円")
        self.assertIn("架空", ds["survey"])

    def test_dims(self):
        d = self.ds["dims"]
        self.assertNotIn("特別区部", d["region"])
        self.assertEqual(d["region"][0], "全国")
        self.assertIn("男女計", d["sex"])
        self.assertIn("全年齢", d["age"])
        self.assertIn("15～34歳", d["age"])
        self.assertIn("正規の職員・従業員", d["status"])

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
            rows = list(csv.reader(FIXTURE.read_text(encoding="cp932").splitlines()))
            for r in rows[4:]:
                r[1] = "割合"
            with src.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(rows)
            with self.assertRaises(ce.ConvertError):
                ce.convert(src, dataset_id="t", population="有業者", fixes={}, log=quiet)

    def test_cross_table_format_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "cross.csv"
            src.write_text("地域,総数,50万円未満\n全国,100,10\n", encoding="utf-8")
            with self.assertRaises(ce.ConvertError):
                ce.convert(src, dataset_id="t", population="有業者", fixes={}, log=quiet)

    def test_cli_writes_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = ce.main([str(FIXTURE), "--id", "demo", "--out", tmp, "--url", "https://example.invalid/"])
            self.assertEqual(rc, 0)
            m = json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m["datasets"][0]["file"], "demo.json")
            self.assertTrue((Path(tmp) / "demo.json").exists())


if __name__ == "__main__":
    unittest.main()
