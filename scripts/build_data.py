#!/usr/bin/env python3
"""アプリで使う統計データをまとめて準備する。

e-Stat の「ファイル」から Excel をダウンロードして data/<統計名>/<年>/ に保存し（既にあれば使う）、
excel_to_csv.py で簡易形式の CSV にし、convert.py で docs/data/ に変換する。

使い方:
  python scripts/build_data.py              # 全部
  python scripts/build_data.py --only minkan  # 統計の種類を指定
  python scripts/build_data.py --no-download  # ダウンロードせず、data/ にあるファイルだけを使う

.xlsx の読み込みに openpyxl、.xls の読み込みに xlrd が必要（pip install openpyxl xlrd）。
ダウンロード元は e-Stat の公開ファイル（https://www.e-stat.go.jp/stat-search/file-download?statInfId=...）。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import convert  # noqa: E402
import excel_to_csv  # noqa: E402

DATA = ROOT / "data"
OUT = ROOT / "docs" / "data"
DOWNLOAD = "https://www.e-stat.go.jp/stat-search/file-download?statInfId={}&fileKind=0"
PAGE = "https://www.e-stat.go.jp/stat-search/files?stat_infid={}"


def wareki(y: int) -> str:
    if y >= 2019:
        return f"令和{'元' if y == 2019 else y - 2018}年"
    return f"平成{'元' if y == 1989 else y - 1988}年"


# ---------------------------------------------------------------- 統計ごとの設定
# statInfId は e-Stat のファイルの番号。表のページは https://www.e-stat.go.jp/stat-search/files?stat_infid=<番号>

SHUGYO_TITLE = ("男女、配偶関係、従業上の地位・雇用形態・起業の有無、所得（主な仕事からの年間収入・収益）、"
                "年齢別人口（有業者）－全国、都道府県")
# 就業構造基本調査 第23表。2017年以前の表は、非正規の職員・従業員の所得階級が「500万円以上」までしかないため、
# 非正規の職員・従業員（とその内訳）を別の表（id: pref-hiseiki）に分ける。画面では同じ年の表として切り替えて使う。
SHUGYO = {
    # 年: (statInfId のリスト, 表の形, 非正規を分けるか)。2012年は全国・都道府県ごとのファイル（全国が先頭）
    2022: (["000040077603"], "estat-db", False),
    2017: (["000031729715"], "estat-db", True),
    2012: (["000021407523", "000021407617", "000021407689", "000021407766", "000021407934", "000021408116",
            "000021408197", "000021408267", "000021409726", "000021409818", "000021410077", "000021410160",
            "000021410263", "000021410349", "000021410426", "000021410557", "000021410764", "000021410846",
            "000021410930", "000021411946", "000021422858", "000021422944", "000021423208", "000021423290",
            "000021426493", "000021426579", "000021426665", "000021426750", "000021426992", "000021427078",
            "000021427153", "000021427431", "000021427513", "000021427599", "000021427677", "000021427754",
            "000021427843", "000021427940", "000021428199", "000021428269", "000021428356", "000021428445",
            "000021428734", "000021428810", "000021428900", "000021428996", "000021429066", "000021429315"],
           "shugyo-table", True),
}
HISEIKI = re.compile(r"非正規|パート|アルバイト|派遣|契約社員")

# 民間給与実態統計調査 全国計表 第9表。2014年分以降は「新たな復元推計手法により計算」した結果表、
# 2013年分以前は従来の結果表（推計方法が異なるため、続けて比べるときは注意）。
# 2006年分以前は業種の分類が異なり、男女別の表が無い（総括表から読む）。
MINKAN_OLD = {
    # 年: (statInfId, 表の形)
    1999: ("000001130899", "minkan-summary"), 2000: ("000001130874", "minkan-summary"),
    2001: ("000001130849", "minkan-summary"), 2002: ("000001130824", "minkan-summary"),
    2003: ("000001130799", "minkan-summary"), 2004: ("000001130774", "minkan-summary"),
    2005: ("000001130749", "minkan-summary"), 2006: ("000001130534", "minkan-summary"),
    2007: ("000009448913", "minkan"), 2008: ("000009448886", "minkan"), 2009: ("000009448096", "minkan"),
    2010: ("000012661349", "minkan"), 2011: ("000014903925", "minkan"), 2012: ("000023611334", "minkan"),
    2013: ("000027248395", "minkan"),
}
MINKAN = {
    2014: "000040097809", 2015: "000040097768", 2016: "000040097712", 2017: "000040097235",
    2018: "000040097188", 2019: "000040097128", 2020: "000040097008", 2021: "000040096909",
    2022: "000040096565", 2023: "000040207897", 2024: "000040317325", 2025: "000040505074",
}

# 労働力調査年報 詳細集計 全国・時系列表「仕事からの収入（年間），雇用形態別雇用者数」
# 年報の年: (statInfId, 表番号, この年報から使う年)。各年は、その年を含む最も新しい年報から取る。
# 2011年は東日本大震災の影響で補完推計による参考値しかないため使わない。
ROUDOU = {
    2025: ("000040440964", "II-A-2", "2023-2025"),
    2022: ("000040058528", "II-A-2", "2020-2022"),
    2019: ("000031952654", "II-A-2", "2017-2019"),
    2016: ("000031582278", "II-A-3", "2014-2016"),
    2013: ("000025258889", "II-A-3", "2013"),
    2012: ("000021078424", "II-A-第4表", "2009-2010,2012"),
    2009: ("000007648808", "II-A-第4表", "2005-2008"),
    2008: ("000002947641", "第4表", "2004"),
}


# ---------------------------------------------------------------- 共通処理

def download(stat_id: str, folder: Path, offline: bool) -> Path:
    """フォルダに Excel が無ければダウンロードする。ファイル名はサーバーが示す名前。"""
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / f".statInfId-{stat_id}"
    if marker.exists():
        name = marker.read_text(encoding="utf-8").strip()
        if (folder / name).exists():
            return folder / name
    if offline:
        raise SystemExit(f"エラー: {folder} に statInfId={stat_id} のファイルがありません")
    req = urllib.request.Request(DOWNLOAD.format(stat_id), headers={"User-Agent": "paymap-data-builder"})
    with urllib.request.urlopen(req, timeout=120) as res:
        disp = res.headers.get("Content-Disposition", "")
        m = re.search(r"filename\*=UTF-8''([^;\s]+)", disp) or re.search(r'filename="?([^";]+)', disp)
        name = urllib.request.unquote(m.group(1)) if m else f"{stat_id}.xlsx"
        body = res.read()
    # 同じフォルダに同じ名前の別のファイルがある場合（例: 都道府県ごとに分かれた表）は、番号を付けて区別する
    others = {p.read_text(encoding="utf-8").strip() for p in folder.glob(".statInfId-*") if p != marker}
    if name in others:
        name = f"{stat_id}_{name}"
    (folder / name).write_bytes(body)
    marker.write_text(name, encoding="utf-8")
    print(f"ダウンロード: {folder / name}（{len(body):,} バイト）")
    time.sleep(1)  # 相手のサーバーに負担をかけないよう、間隔を空ける
    return folder / name


def run(args: list[str], tool) -> None:
    rc = tool.main([str(a) for a in args])
    if rc:
        raise SystemExit(f"エラー: {' '.join(str(a) for a in args)}")


def split_csv(path: Path, column: str, pattern: re.Pattern) -> tuple[Path, Path]:
    """CSV を、列の値が正規表現に一致しない行（1つ目）と一致する行（2つ目）に分ける。"""
    import csv
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    k = rows[0].index(column)
    outs = (path.with_name(path.stem + "-main.csv"), path.with_name(path.stem + "-hiseiki.csv"))
    for out, hit in zip(outs, (False, True)):
        with out.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([rows[0]] + [r for r in rows[1:] if bool(pattern.search(r[k])) == hit])
    return outs


def build_shugyo(offline: bool) -> None:
    for year, (stat_ids, layout, split) in SHUGYO.items():
        folder = DATA / "就業構造基本調査（総務省）" / f"{year}年（{wareki(year)}）"
        files = [download(i, folder, offline) for i in stat_ids]
        csv = folder / f"shugyo-{year}.csv"
        if layout == "estat-db":
            run(["estat-db", files[0], csv, "--match", r"地域区分=^\d{2}_", "--match", "配偶関係=総数"], excel_to_csv)
            fix = ["--fix", "配偶関係=0_総数"]
        else:
            run(["shugyo-table", *files, csv], excel_to_csv)
            fix = []
        parts = [("pref", csv)]
        if split:
            main_csv, hiseiki_csv = split_csv(csv, "就業の形態", HISEIKI)
            parts = [("pref", main_csv), ("pref-hiseiki", hiseiki_csv)]
        for dataset_id, part in parts:
            run([part, "--source", "shugyo", "--id", dataset_id, "--format", "simple", "--year", year, *fix,
                 "--table-no", "第23表", "--title", SHUGYO_TITLE, "--url", PAGE.format(stat_ids[0])], convert)


def build_minkan(offline: bool) -> None:
    years = {y: (i, "minkan", "（新たな復元推計手法による結果表）") for y, i in MINKAN.items()}
    years.update({y: (i, layout, "（結果表）") for y, (i, layout) in MINKAN_OLD.items()})
    for year, (stat_id, layout, series) in sorted(years.items(), reverse=True):
        folder = DATA / "民間給与実態統計調査（国税庁）" / f"{year}年分（{wareki(year)}分）"
        xlsx = download(stat_id, folder, offline)
        csv = folder / f"minkan-{year}.csv"
        run([layout, xlsx, csv], excel_to_csv)
        run([csv, "--source", "minkan", "--id", "industry", "--format", "simple", "--year", year,
             "--unit", "人", "--dim", "業種", "--population", "1年を通じて勤務した給与所得者",
             "--table-no", f"全国計表 第9表{series}",
             "--title", "業種別及び給与階級別の給与所得者数・給与額（1年を通じて勤務した給与所得者）",
             "--url", PAGE.format(stat_id)], convert)


def build_roudou(offline: bool) -> None:
    for edition, (stat_id, table_no, years) in ROUDOU.items():
        folder = DATA / "労働力調査 詳細集計（総務省）" / f"{edition}年（{wareki(edition)}）"
        xlsx = download(stat_id, folder, offline)
        csv = folder / f"roudou-{edition}.csv"
        run(["roudou", xlsx, csv, "--years", years], excel_to_csv)
        run([csv, "--source", "roudou", "--id", "koyou", "--format", "simple",
             "--table-no", f"詳細集計 全国・時系列表 {table_no}",
             "--title", "仕事からの収入（年間），雇用形態別雇用者数",
             "--url", PAGE.format(stat_id)], convert)


BUILDERS = {"shugyo": build_shugyo, "minkan": build_minkan, "roudou": build_roudou}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="統計データをダウンロードしてアプリ用に変換する")
    p.add_argument("--only", choices=list(BUILDERS), action="append", help="統計の種類（複数指定可）")
    p.add_argument("--no-download", action="store_true", help="ダウンロードしない")
    a = p.parse_args(argv)
    for key in a.only or list(BUILDERS):
        print(f"=== {key}")
        BUILDERS[key](a.no_download)
    return 0


if __name__ == "__main__":
    sys.exit(main())
