"""Excel を簡易形式の CSV に変換するスクリプトのテスト。

表の形の読み取りは、openpyxl で作った小さな架空の Excel で確かめる（openpyxl が無ければ省略する）。
"""

import csv
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import convert as cv  # noqa: E402
import excel_to_csv as ex  # noqa: E402

HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


def quiet(*_a, **_k):
    pass


class LabelTest(unittest.TestCase):
    def test_minkan_brackets(self):
        labels = ["100万円以下 ", "200 　〃　　", "1,000 　〃　　", "1,500　 〃　　", "2,500万円超 　"]
        got = ex.minkan_brackets(labels)
        self.assertEqual(got, ["100万円以下", "100万円超200万円以下", "200万円超1000万円以下",
                               "1000万円超1500万円以下", "1500万円超"])
        # 書き換えた表記は convert.py で重ならない階級として読める
        intervals = {g: cv.parse_income(g) for g in got}
        self.assertEqual(cv.choose_atoms(intervals), got)
        self.assertEqual(intervals["100万円超200万円以下"], (100, 200, True))

    def test_minkan_flat_labels(self):
        self.assertEqual(ex.minkan_brackets(["100万円以下", "200万円以下", "2,500万円超"]),
                         ["100万円以下", "100万円超200万円以下", "200万円超"])

    def test_minkan_bad_label(self):
        with self.assertRaises(ex.ExcelError):
            ex.minkan_brackets(["100～199万円"])

    def test_strip_uchi(self):
        self.assertEqual(ex.strip_uchi("2_うち雇用者"), "2_雇用者")
        self.assertEqual(ex.strip_uchi("11_うち起業者（うち自営業主）"), "11_起業者（自営業主）")

    def test_squeeze(self):
        self.assertEqual(ex.squeeze("2 0 1 4\n\n年\n\n平\n\n均"), "2014年平均")
        self.assertEqual(ex.squeeze("実　　　　　数"), "実数")

    def test_average_year(self):
        self.assertEqual(ex.average_year("2 0 2 3\n年\n平\n均"), "2023")
        self.assertEqual(ex.average_year("平\n\n成\n\n21\n\n年\n\n平\n\n均"), "2009")
        self.assertEqual(ex.average_year("*平成23年平均"), "2011")
        self.assertEqual(ex.average_year("平成元年平均"), "1989")
        self.assertIsNone(ex.average_year("男女計"))

    def test_parse_years(self):
        self.assertEqual(ex.parse_years("2009-2010,2012"), {"2009", "2010", "2012"})
        self.assertEqual(ex.parse_years("2013"), {"2013"})


def write_xlsx(path, sheets):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


@unittest.skipUnless(HAS_OPENPYXL, "openpyxl が無いため省略")
class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_layout(self, layout, sheets, *args):
        src = self.dir / "in.xlsx"
        out = self.dir / "out.csv"
        write_xlsx(src, sheets)
        self.assertEqual(ex.main([layout, str(src), str(out), *args]), 0)
        return out, read_csv(out)

    def test_estat_db(self):
        n = None
        # 行方向の項目（「階層レベル, 値」の組）が6列あり、7列目から年齢別の値が並ぶ
        rows = [
            ["架空の統計"],
            [n, n, n, n, n, "表章項目", "人口", "人口"],
            [n, n, n, n, n, "事項名", "年齢", "年齢"],
            [n, n, n, n, n, "項目名", "00_総数", "01_15～29歳"],
            [n, n, n, n, n, "表章単位", "人", "人"],
            ["階層レベル", "地域区分", "階層レベル", "従業上の地位", "階層レベル", "所得"],
        ]
        for region in ("00_全国", "011_札幌市"):
            for st in ("0_総数", "2_うち雇用者"):
                for inc, v in (("00_総数", 300), ("01_100万円未満", 100), ("02_100～199万円", 200)):
                    rows.append([1, region, 1, st, 1, inc, v, v // 2])
        out, got = self.run_layout("estat-db", [("s", rows)], "--match", r"地域区分=^\d{2}_")
        self.assertEqual(got[0], ["地域", "就業の形態", "所得階級", "年齢", "単位", "人数"])
        self.assertEqual(len(got) - 1, 1 * 2 * 3 * 2)  # 札幌市は除く
        self.assertIn(["00_全国", "2_雇用者", "01_100万円未満", "01_15~29歳", "人", "50"], got)

    def test_estat_db_bilingual(self):
        n = None
        # 2017年調査の形: 4列目に行の種類（J=日本語、E=英語、D=データ）があり、日本語と英語の項目名が並ぶ
        rows = [
            [n, n, 1, "J", n, "架空の表題"],
            [n, n, 2, "E", n, n, n, "Title"],
            [n, n, 3, "E", n, n, n, n, n, "Population", "Population"],
            [n, n, 4, "J", n, n, n, n, n, "人口", "人口"],
            [n, n, 5, "J", n, n, n, n, n, "年齢", "年齢"],
            [n, n, 6, "J", n, n, n, n, n, "00_総数", "01_15～19歳"],
            [n, n, 7, "J", n, n, n, n, n, "人", "人"],
            [n, n, 8, n, n, "地域区分", "所得（主な仕事からの年間収入・収益）", "Area classification", "Income", " "],
        ]
        for region in ("00_全国", "01_北海道"):
            for inc, v in (("00_総数", 30), ("01_50万円未満", 10)):
                rows.append([n, n, 9, "D", n, region, inc, "x", "y", v, v + 1])
        _, got = self.run_layout("estat-db", [("s", rows)])
        self.assertEqual(got[0], ["地域", "所得階級", "年齢", "単位", "人数"])
        self.assertEqual(len(got) - 1, 2 * 2 * 2)
        self.assertIn(["01_北海道", "01_50万円未満", "01_15~19歳", "人", "11"], got)

    def test_shugyo_table(self):
        n = None
        pad = [n] * 7

        def sheet(area, sex):
            rows = [pad + ["第 23 表", n, "男女，従業上の地位・雇用形態，起業の有無，所得，配偶関係，年齢別有業者数"],
                    pad + [sex, "Both sexes"],
                    pad + ["配偶関係\n年齢", n, "総　　数", n, "う　ち　未　婚"],
                    pad + [n, n, "総数", "15～19歳", "総数"],
                    pad + ["従業上の地位・雇用形態\n起業の有無\n所得", n, "Total", "years old", "Total"],
                    pad + [n, n, "1", "2", "3"],
                    pad + [area, "Japan"]]
            labels = ["総数 1)", "　　　　  50 万 円 未 満", "　　　　1500 万 円 以 上",
                      "　うち自営業主", "　　　　  50 ～　 99　万円", "　　うち起業者", "　　　　 100 ～　149",
                      "　うち雇用者 2)", "　　　うち起業者", "　　　　 500 万 円 以 上"]
            for i, lab in enumerate(labels, 1):
                rows.append(["023", "00000", "01", n, n, i, n, lab, str(i), i * 100, i, 99])
            return (area + sex, rows)

        _, got = self.run_layout("shugyo-table", [sheet("全　国", "総数"), sheet("全国市部", "総数"),
                                                  sheet("全　国", "女")])
        self.assertEqual(got[0], ["地域", "性別", "年齢", "就業の形態", "所得階級", "単位", "人数"])
        self.assertEqual({r[0] for r in got[1:]}, {"全国"})  # 全国市部は除く
        self.assertEqual({r[2] for r in got[1:]}, {"総数", "15~19歳"})  # 未婚の列は使わない
        self.assertEqual([r[3] for r in got[1:] if r[1] == "総数" and r[2] == "総数" and r[4] == "総数"],
                         ["総数", "自営業主", "起業者(自営業主)", "雇用者", "起業者(雇用者)"])
        self.assertIn(["全国", "女", "15~19歳", "起業者(自営業主)", "100~149万円", "人", "7"], got)
        self.assertIn(["全国", "総数", "総数", "総数", "1500万円以上", "人", "300"], got)

    def test_minkan_sex_in_middle(self):
        n = None
        # 2013年分以前の形: 性別の名前がまとまりの中ほどにある。総括表と1年未満勤続のシートは使わない
        summary = ("その１", [[n, "第９表"], [n, "その１　総括表"], [n, "業種", n, "建設業"], [n, n, n, "人"]])
        rows = [[n, "第９表　業種別及び給与階級別の給与所得者数・給与額"], [],
                [n, "その２　業　　種　建設業"], [n, "区分", n, "平均年齢", "平均勤続", " 給与所得"],
                [n, n, n, n, "年　　数", "者　　数"], [n, n, n, "歳", "年", "人"]]
        for sex, base in (("男", 10), ("女", 1)):
            rows += [[n, n, "100万円以下", 40, 10, base], [n, sex, "200 　〃　　", 40, 10, base * 2],
                     [n, n, "2,500万円超 ", 40, 10, base * 3], [n, n, "計", 40, 10, base * 6]]
        short = ("その３", [[n, "その３　１年未満勤続の給与所得者数"], [n, "業種", "建設業"], [n, n, "人"]])
        _, got = self.run_layout("minkan", [summary, ("その２", rows), short])
        self.assertEqual(got[1:5], [["建設業", "男", "100万円以下", "10"], ["建設業", "男", "100万円超200万円以下", "20"],
                                    ["建設業", "男", "200万円超", "30"], ["建設業", "男", "総数", "60"]])
        self.assertIn(["建設業", "女", "総数", "6"], got)

    def test_minkan_summary(self):
        n = None
        # 2006年分以前の総括表: 業種が列に並び、男女別の表は無い。「百万円」のまとまり（給与総額）は使わない
        rows = [[n, "第９表    業種別及び給与階級別の給与所得者数・給与額"], [],
                [n, "その１　総  括  表"],
                [n, n, "業　　種", "建設業", "金属機械\n工     業", "合　計"],
                [n, "給与階級"],
                [n, n, n, "人", "人", "人"],
                [n, n, "100万円以下", 1, 2, 3],
                [n, "給", "200 　〃　　", 4, 5, 9],
                [n, n, "2,500万円 超 ", 1, 1, 2],
                [n, n, "計", 6, 8, 14],
                [n, n, n, "百万円", "百万円", "百万円"],
                [n, n, "100万円以下", 99, 99, 99],
                [n, n, "計", 99, 99, 99]]
        out, got = self.run_layout("minkan-summary", [("その１", rows), ("その２", [[n, "その２　業種　建設業"]])])
        self.assertEqual(got[0], ["業種", "性別", "所得階級", "人数"])
        self.assertEqual(len(got) - 1, 3 * 4)
        self.assertIn(["金属機械工業", "計", "100万円超200万円以下", "5"], got)
        self.assertIn(["合計", "計", "総数", "14"], got)
        ds = cv.convert(out, dataset_id="t", source="minkan", fmt_name="simple", year=2005, unit="人",
                        keep_dims=["業種"], log=quiet)[0]
        self.assertEqual(ds["cells"]["男女計|総数"], [3, 9, 2])

    def test_minkan_per_sheet(self):
        n = None

        def sheet(no, ind):
            rows = [[n, "第９表　業種別及び給与階級別の給与所得者数・給与額"], [],
                    [n, f"その{no}　業種　{ind}", n, n, n, n, "（１年を通じて勤務した給与所得者）"],
                    [n, "区分", n, "平均年齢", "平均勤続", " 給与所得"],
                    [n, n, n, n, "年　　数", "者　　数"],
                    [n, n, n, "歳", "年", "人"]]
            for sex in ("男", "女", "計"):
                vals = [10, 20, 5]
                labels = ["100万円以下 ", "200 　〃　　", "2,500万円超 　"]
                for i, (lab, v) in enumerate(zip(labels, vals)):
                    rows.append([n, sex if i == 0 else n, lab, 40, 10, v])
                rows.append([n, n, "計", 40, 10, sum(vals)])
            return (f"その{no}", rows)

        out, got = self.run_layout("minkan", [sheet("１", "建設業"), sheet("２", "合計")])
        self.assertEqual(got[0], ["業種", "性別", "所得階級", "人数"])
        self.assertIn(["建設業", "女", "100万円超200万円以下", "20"], got)
        self.assertIn(["合計", "計", "総数", "35"], got)
        ds = cv.convert(out, dataset_id="t", source="minkan", fmt_name="simple", year=2024, unit="人",
                        keep_dims=["業種"], log=quiet)[0]
        self.assertEqual([b["label"] for b in ds["brackets"]],
                         ["100万円以下", "100万円超200万円以下", "200万円超"])
        self.assertEqual(ds["cells"]["男女計|総数"], [10, 20, 5])

    def test_minkan_flat(self):
        rows = [["令和７年分民間給与実態統計　全国計表"], ["第９表　業種別及び給与階級別の給与所得者数・給与額"],
                [None, None, None, None, "平均年齢", "平均勤続年数", "給与所得者数"],
                ["業種", "給与階級", "給与所得者区分", "性別", "(歳)", "(年)", "(人)"]]
        for lab, v in (("100万円以下", 3), ("200万円以下", 4), ("2,500万円超", 1), ("計", 8)):
            rows.append(["建設業", lab, "１年を通じて勤務した給与所得者", "男", 40, 10, v])
            rows.append(["建設業", lab, "１年未満勤続の給与所得者", "男", 40, 1, 99])
        _, got = self.run_layout("minkan", [("09_01", rows)])
        self.assertEqual(got[1:], [["建設業", "男", "100万円以下", "3"], ["建設業", "男", "100万円超200万円以下", "4"],
                                   ["建設業", "男", "200万円超", "1"], ["建設業", "男", "総数", "8"]])

    def test_roudou_side_by_side(self):
        n = None
        e = [n] * 4
        head = [
            [n, n, n, "雇用形態", "実数（万人）", n, n, "割合（％）"],
            [n, n, n, n, "雇用者"],
            [n, n, n, n, n, "うち\n役員を\n除く\n雇用者"],
            [n, n, n, n, n, n, "正規の\n職員・\n従業員"],
            ["男女，仕事からの収入(年間)"],
        ]
        # 左に2023年、右に2025年（右の表は8列目から）
        rows = [r + [n] * (8 - len(r)) + r for r in head]
        left = [["実数", "2023年平均", "男女計", "総数", 60, 57, 36, "-"],
                [n, n, n, "　 100万円未満", 8, 8, 1, 1.8],
                [n, n, n, "　1500万円以上", 1, 1, 1, 1.0]]
        right = [["実数", "2025年平均", "男女計", "総数", 62, 58, 37, "-"],
                 [n, n, n, "　 100万円未満", 7, 7, 1, 1.6],
                 [n, n, n, "　1500万円以上", 2, 2, 2, 1.0]]
        rows += [a + b for a, b in zip(left, right)]
        rows.append(e + e + ["対前年増減", "2025年平均", "男女計", "総数", 2, 1, 1, "-"])
        _, got = self.run_layout("roudou", [("第２表", rows)])
        self.assertEqual(got[0], ["年", "性別", "就業の形態", "所得階級", "単位", "人数"])
        self.assertEqual({r[0] for r in got[1:]}, {"2023", "2025"})
        self.assertEqual({r[2] for r in got[1:]}, {"総数", "正規の職員・従業員"})  # 「雇用者」は使わない
        self.assertIn(["2025", "男女計", "総数", "1500万円以上", "万人", "2"], got)
        self.assertEqual(len(got) - 1, 2 * 3 * 2)  # 対前年増減は使わない


if __name__ == "__main__":
    unittest.main()
