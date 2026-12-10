"""テスト用の架空データ（e-Stat の列指向 CSV や手で整えた CSV を模したもの）を生成する。

ここで作る数値は乱数と対数正規分布による架空の値であり、実際の統計ではない。
e-Stat の CSV で起こり得る次の要素を意図的に含めている。
  - 先頭のメタ情報行、コード列とラベル列の組、単位列、注釈列
  - 年齢・所得の小計（入れ子）の行、「うち」付きの行
  - 都道府県以外の地域（大都市など）の行
  - 「-」（該当なし）と「X」（秘匿）の値
"""

from __future__ import annotations

import csv
import math
import random
import sys
from pathlib import Path

PREFS = ["北海道", "東京都", "大阪府", "沖縄県"]
PREF_CODES = {"北海道": "01000", "東京都": "13000", "大阪府": "27000", "沖縄県": "47000"}
PREF_LEVEL = {"北海道": 0.92, "東京都": 1.18, "大阪府": 1.03, "沖縄県": 0.85}

INCOME = [  # ラベル, 下限, 上限（万円）
    ("50万円未満", 0, 50), ("50～99万円", 50, 100), ("100～149万円", 100, 150),
    ("150～199万円", 150, 200), ("200～249万円", 200, 250), ("250～299万円", 250, 300),
    ("300～399万円", 300, 400), ("400～499万円", 400, 500), ("500～599万円", 500, 600),
    ("600～699万円", 600, 700), ("700～799万円", 700, 800), ("800～899万円", 800, 900),
    ("900～999万円", 900, 1000), ("1000～1249万円", 1000, 1250), ("1250～1499万円", 1250, 1500),
    ("1500万円以上", 1500, 100000),
]
AGES = [("15～24歳", 15, 25, 0.45), ("25～34歳", 25, 35, 0.85), ("35～44歳", 35, 45, 1.05),
        ("45～54歳", 45, 55, 1.15), ("55～64歳", 55, 65, 1.0), ("65歳以上", 65, 99, 0.55)]
STATUS = [("1", "雇用者", 1.0), ("2", "正規の職員・従業員", 1.35), ("3", "非正規の職員・従業員", 0.45)]
SEX = [("1", "男", 1.2), ("2", "女", 0.75)]


def lognorm_cdf(x: float, mu: float, sigma: float) -> float:
    if x <= 0:
        return 0.0
    return 0.5 * (1 + math.erf((math.log(x) - mu) / (sigma * math.sqrt(2))))


def dist(level: float, n: float) -> list[float]:
    mu = math.log(330 * level)
    out = []
    for _, lo, hi in INCOME:
        p = lognorm_cdf(hi, mu, 0.75) - lognorm_cdf(lo, mu, 0.75)
        out.append(n * p)
    return out


def make_shugyo(out: Path) -> None:
    """就業構造基本調査を模した e-Stat 形式（都道府県・性別・年齢・就業の形態）。"""
    rng = random.Random(20221001)
    header = ["表章項目 コード", "表章項目", "男女 コード", "男女",
              "従業上の地位・雇用形態 コード", "従業上の地位・雇用形態", "年齢 コード", "年齢",
              "所得（主な仕事からの年間収入・収益） コード", "所得（主な仕事からの年間収入・収益）",
              "地域 コード", "地域", "時間軸（年次） コード", "時間軸（年次）", "/単位", "value", "注釈"]
    rows: list[list[str]] = []

    def emit(sex, status, age, region, values):
        # 階級の行
        for (lab, _, _), v in zip(INCOME, values):
            rows.append([sex, status, age, region, lab, v])
        total = sum(v for v in values if isinstance(v, (int, float)))
        rows.append([sex, status, age, region, "総数", total + round(total * 0.01)])
        rows.append([sex, status, age, region, "不詳", round(total * 0.01)])
        # 小計（入れ子）の行
        rows.append([sex, status, age, region, "1000万円以上",
                     sum(v for v in values[13:] if isinstance(v, (int, float)))])

    # 細かい年齢 × 性別 × 地位 × 地域
    cube: dict[tuple, list] = {}
    for region in ["全国"] + PREFS:
        rlevel = 1.0 if region == "全国" else PREF_LEVEL[region]
        rsize = 60000 if region == "全国" else 2500
        for sc, sl, slev in SEX:
            for stc, stl, stlev in STATUS:
                for al, _, _, alev in AGES:
                    vals = [round(v * rng.uniform(0.9, 1.1)) for v in dist(rlevel * slev * stlev * alev, rsize)]
                    if region == "沖縄県" and sl == "女" and al == "65歳以上":
                        vals[-1] = "X"
                        vals[-2] = "-"
                    cube[(region, sl, stl, al)] = vals

    def add(*vs):
        acc = [0] * len(INCOME)
        for v in vs:
            acc = [a + (b if isinstance(b, (int, float)) else 0) for a, b in zip(acc, v)]
        return acc

    for region in ["全国"] + PREFS:
        for stc, stl, _ in STATUS:
            for sl in ["男", "女", "総数"]:
                sexes = ["男", "女"] if sl == "総数" else [sl]
                for al in [a[0] for a in AGES] + ["総数", "15～34歳", "うち65～69歳"]:
                    if al == "総数":
                        ages = [a[0] for a in AGES]
                    elif al == "15～34歳":
                        ages = ["15～24歳", "25～34歳"]
                    elif al == "うち65～69歳":
                        ages = ["65歳以上"]
                    else:
                        ages = [al]
                    if len(sexes) == 1 and len(ages) == 1:
                        vals = cube[(region, sexes[0], stl, ages[0])]
                        if al == "うち65～69歳":
                            vals = [round(v * 0.4) if isinstance(v, int) else v for v in vals]
                    else:
                        vals = add(*[cube[(region, s, stl, a)] for s in sexes for a in ages])
                    emit(sl, stl, al, region, vals)
    # 都道府県以外の地域（除外されるべき行）
    emit("総数", "雇用者", "総数", "特別区部", dist(1.2, 900))

    code = {}
    def c(name, label):
        return code.setdefault((name, label), str(len([k for k in code if k[0] == name]) + 1).zfill(3))

    lines = []
    for sex, status, age, region, inc, v in rows:
        rcode = "00000" if region == "全国" else PREF_CODES.get(region, "13100")
        if isinstance(v, float):
            v = round(v)
        lines.append(["001", "有業者数", c("sex", sex), sex,
                      dict((s[1], s[0]) for s in STATUS)[status], status,
                      c("age", age), age, c("inc", inc), inc, rcode, region,
                      "2022000000", "2022年", "人", f"{v:,}" if isinstance(v, int) else v, ""])

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="cp932", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow(["統計名：", "テスト用架空データ（実際の統計ではありません）"])
        w.writerow(["表題：", "男女，従業上の地位・雇用形態，年齢，所得別有業者数（架空）"])
        w.writerow([])
        w.writerow(header)
        w.writerows(lines)


ROUDOU_INCOME = [("100万円未満", 0, 100), ("100～199万円", 100, 200), ("200～299万円", 200, 300),
                 ("300～399万円", 300, 400), ("400～499万円", 400, 500), ("500～699万円", 500, 700),
                 ("700～999万円", 700, 1000), ("1000～1499万円", 1000, 1500), ("1500万円以上", 1500, 100000)]


def lognorm_share(lo, hi, median, sigma=0.7):
    mu = math.log(median)
    return lognorm_cdf(hi, mu, sigma) - lognorm_cdf(lo, mu, sigma)


def make_roudou(out: Path) -> None:
    """労働力調査（詳細集計）を模した e-Stat 形式。複数年・四半期を含み、単位は万人。"""
    rng = random.Random(2023)
    header = ["男女 コード", "男女", "雇用形態 コード", "雇用形態",
              "仕事からの年間収入階級 コード", "仕事からの年間収入階級",
              "時間軸（年・四半期） コード", "時間軸（年・四半期）", "/単位", "value"]
    statuses = [("0", "役員を除く雇用者", 1.0, 5700), ("1", "正規の職員・従業員", 1.4, 3600),
                ("2", "非正規の職員・従業員", 0.45, 2100), ("3", "パート・アルバイト", 0.35, 1500)]
    sexes = [("0", "総数", 1.0, 1.0), ("1", "男", 1.25, 0.53), ("2", "女", 0.7, 0.47)]
    times = [("2022000000", "2022年"), ("2023000000", "2023年"), ("2023000103", "2023年1～3月期")]
    lines = []
    for tc, tl in times:
        drift = 1.0 if tc.startswith("2022") else 1.03
        for sc, sl, slev, sshare in sexes:
            for stc, stl, stlev, n in statuses:
                vals = [n * sshare * lognorm_share(lo, hi, 300 * slev * stlev * drift) for _, lo, hi in ROUDOU_INCOME]
                vals = [max(0, round(v * rng.uniform(0.95, 1.05))) for v in vals]
                lines.append([sc, sl, stc, stl, "000", "総数", tc, tl, "万人", str(sum(vals) + 40)])
                for i, ((lab, _, _), v) in enumerate(zip(ROUDOU_INCOME, vals), start=1):
                    lines.append([sc, sl, stc, stl, f"{i:03d}", lab, tc, tl, "万人", str(v)])
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow(["統計名：", "テスト用架空データ（労働力調査を模したもの。実際の統計ではありません）"])
        w.writerow(["表題：", "仕事からの年間収入階級，雇用形態別雇用者数（架空）"])
        w.writerow([])
        w.writerow(header)
        w.writerows(lines)


MINKAN_INCOME = [("100万円以下", 0, 100), ("100万円超200万円以下", 100, 200), ("200万円超300万円以下", 200, 300),
                 ("300万円超400万円以下", 300, 400), ("400万円超500万円以下", 400, 500),
                 ("500万円超600万円以下", 500, 600), ("600万円超700万円以下", 600, 700),
                 ("700万円超800万円以下", 700, 800), ("800万円超900万円以下", 800, 900),
                 ("900万円超1,000万円以下", 900, 1000), ("1,000万円超1,500万円以下", 1000, 1500),
                 ("1,500万円超2,000万円以下", 1500, 2000), ("2,000万円超2,500万円以下", 2000, 2500),
                 ("2,500万円超", 2500, 100000)]


def make_minkan_wide(out: Path) -> None:
    """民間給与実態統計調査を模した横持ちの簡易 CSV（行: 給与階級、列: 性別）。単位は千人。"""
    rng = random.Random(2023)
    cols = [("男", 2.3, 29000), ("女", 1.3, 22000)]
    rows = []
    data = {}
    for name, med, n in cols:
        data[name] = [round(n * lognorm_share(lo, hi, med * 100, 0.75) * rng.uniform(0.95, 1.05))
                      for _, lo, hi in MINKAN_INCOME]
    data["計"] = [a + b for a, b in zip(data["男"], data["女"])]
    for i, (lab, _, _) in enumerate(MINKAN_INCOME):
        rows.append([lab] + [f"{data[c][i]:,}" for c in ("男", "女", "計")])
    rows.append(["計"] + [f"{sum(data[c]):,}" for c in ("男", "女", "計")])
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["給与階級", "男", "女", "計"])
        w.writerows(rows)


def make_minkan_long(out: Path) -> None:
    """民間給与実態統計調査を模した縦持ちの簡易 CSV（年・性別・業種の列あり）。単位は千人。"""
    rng = random.Random(2024)
    inds = [("建設業", 1.15), ("製造業", 1.1), ("宿泊業，飲食サービス業", 0.6)]
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["年", "性別", "業種", "所得階級", "人数"])
        for year, drift in ((2023, 1.0), (2024, 1.02)):
            for sex, slev in (("男", 1.2), ("女", 0.7)):
                totals = [0] * len(MINKAN_INCOME)
                for ind, ilev in inds:
                    vals = [round(3000 * lognorm_share(lo, hi, 400 * slev * ilev * drift, 0.7) * rng.uniform(0.9, 1.1))
                            for _, lo, hi in MINKAN_INCOME]
                    totals = [a + b for a, b in zip(totals, vals)]
                    for (lab, _, _), v in zip(MINKAN_INCOME, vals):
                        w.writerow([f"{year}年分", sex, ind, lab, v])
                for (lab, _, _), v in zip(MINKAN_INCOME, totals):
                    w.writerow([f"{year}年分", sex, "計", lab, v])


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    make_shugyo(out_dir / "synthetic_shugyo.csv")
    make_roudou(out_dir / "synthetic_roudou.csv")
    make_minkan_wide(out_dir / "synthetic_minkan_wide.csv")
    make_minkan_long(out_dir / "synthetic_minkan_long.csv")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "fixtures")
