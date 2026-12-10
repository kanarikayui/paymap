"""テスト用の架空データ（e-Stat の列指向 CSV を模したもの）を生成する。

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


def main(out: Path) -> None:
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


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "fixtures" / "synthetic_estat.csv")
