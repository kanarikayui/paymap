#!/usr/bin/env python3
"""統計の Excel ファイルを、convert.py の簡易形式（--format simple）の CSV に変換する。

対応する表の形（--layout）:
  estat-db : e-Stat の「ファイル」で「EXCEL」「DB」の印が付いている表（就業構造基本調査など）。
             上部の「事項名」「項目名」「表章単位」の行が列方向の項目（例: 年齢）を表し、
             「階層レベル」で始まる見出し行のあとに、行方向の項目が「階層レベル, 値」の組で並ぶ。
  minkan   : 民間給与実態統計調査 全国計表 第9表「業種別及び給与階級別の給与所得者数・給与額」。
             業種ごとにシートが分かれた形（2024年分まで）と、1枚のシートに縦に並んだ形（2025年分）の両方に対応する。
  roudou   : 労働力調査年報 詳細集計 全国・時系列表「仕事からの収入（年間），雇用形態別雇用者数」。
             実数（万人）の部分だけを使う。

使い方の例:
  python scripts/excel_to_csv.py estat-db data/b023.xlsx data/shugyo2022.csv \
      --match "地域区分=^\\d{2}_" --match "配偶関係=総数"
  python scripts/excel_to_csv.py minkan data/r06_09.xlsx data/minkan2024.csv
  python scripts/excel_to_csv.py roudou data/a00200d.xlsx data/roudou2025.csv

出力する CSV の列名は、convert.py が決まった項目として扱う名前（年・地域・性別・年齢・就業の形態・所得階級）に
そろえる。それ以外の項目（例: 業種、配偶関係）は元の名前のまま出力する（convert.py の --fix または --dim で扱う）。
.xlsx の読み込みには openpyxl、.xls の読み込みには xlrd が必要（pip install openpyxl xlrd）。
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path


class ExcelError(Exception):
    """利用者に見せるためのエラー。"""


def norm(text) -> str:
    """全角英数字などを半角にそろえ、前後の空白を除く。数値は整数なら小数点を付けない。"""
    if isinstance(text, float) and text.is_integer():
        text = int(text)
    return unicodedata.normalize("NFKC", "" if text is None else str(text)).strip()


def squeeze(text) -> str:
    """空白・改行をすべて除く（見出しの「実　　数」「2 0 1 4\\n年\\n平\\n均」などを整える）。"""
    return re.sub(r"\s+", "", norm(text))


def read_sheets(path: Path) -> list[tuple[str, list[list]]]:
    """Excel ファイルの全シートを (シート名, 行のリスト) で返す。"""
    if path.suffix.lower() == ".xls":
        try:
            import xlrd
        except ImportError:
            raise ExcelError(".xls の読み込みには xlrd が必要です（pip install xlrd）")
        try:
            book = xlrd.open_workbook(str(path))
        except xlrd.formula.FormulaError:
            # 古いファイルには xlrd が解釈できない「名前の定義」があるため、名前の定義を読まずに開く（値には影響しない）
            original = xlrd.book.Book.names_epilogue
            xlrd.book.Book.names_epilogue = lambda self: None
            try:
                book = xlrd.open_workbook(str(path))
            finally:
                xlrd.book.Book.names_epilogue = original
        return [(s.name, [s.row_values(i) for i in range(s.nrows)]) for s in book.sheets()]
    try:
        import openpyxl
    except ImportError:
        raise ExcelError(".xlsx の読み込みには openpyxl が必要です（pip install openpyxl）")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    finally:
        wb.close()  # 読み取り専用モードではファイルを開いたままにするため、明示的に閉じる


def cell(row: list, i: int):
    return row[i] if i < len(row) else None


# ---------------------------------------------------------------- e-Stat の DB 形式

# 元の項目名（部分一致）と、簡易形式の列名の対応
RENAME = [
    (r"地域", "地域"),
    (r"男女|性別", "性別"),
    (r"年齢", "年齢"),
    (r"従業上の地位|雇用形態|就業の形態", "就業の形態"),
    (r"所得|収入|給与階級", "所得階級"),
    (r"時間軸|調査年", "年"),
]


def rename(name: str) -> str:
    for pat, new in RENAME:
        if re.search(pat, name):
            return new
    return name


def strip_uchi(label: str) -> str:
    """就業の形態のラベルから「うち」を除く。

    「2_うち雇用者」→「2_雇用者」、「11_うち起業者（うち自営業主）」→「11_起業者（自営業主）」。
    画面の既定値（docs/sources.js の statusDefault）と一致させるため。
    所得階級の「うち」は小計を表すため、この処理は就業の形態の列にだけ使う。
    """
    return label.replace("うち", "")


def _estat_db_layout(rows: list[list]):
    """e-Stat の DB 形式の表の構造を読む。

    戻り値: (行方向の項目 [(列番号, 名前)], {列番号: 列方向の項目の値}, {列番号: 単位}, 列方向の項目名,
             表章項目の集合, データ行の開始位置, データ行かどうかを判定する関数)

    2つの形に対応する。
      - 2022年調査など: 「階層レベル, 項目名」の組が並ぶ見出し行の上に、「事項名」「項目名」「表章単位」の行がある。
      - 2017年調査など（日英併記）: 4列目に行の種類（J=日本語、E=英語、D=データ）があり、
        見出し行に日本語の項目名と英語の項目名が並ぶ。列方向の項目は、見出し行の直前の J の4行
        （表章項目、事項名、項目名、表章単位の順）に書かれている。
    """
    for h, row in enumerate(rows):
        cells = [norm(c) for c in row]
        if cells and cells[0] == "階層レベル":
            top: dict[str, list[str]] = {}
            start = None
            for r in rows[:h]:
                rc = [norm(c) for c in r]
                for i, c in enumerate(rc):
                    if c in ("表章項目", "事項名", "項目名", "表章単位"):
                        top[c] = rc[i + 1:]
                        start = i + 1
                        break
            if "項目名" not in top or start is None:
                break
            row_dims = [(i + 1, cells[i + 1]) for i in range(0, start, 2)
                        if i + 1 < len(cells) and cells[i] == "階層レベル" and cells[i + 1]]
            labels = {start + j: v for j, v in enumerate(top["項目名"]) if v}
            units = {start + j: v for j, v in enumerate(top.get("表章単位", []))}
            names = {v for j, v in enumerate(top.get("事項名", [])) if start + j in labels and v}
            tabs = {v for j, v in enumerate(top.get("表章項目", [])) if start + j in labels and v}
            return row_dims, labels, units, names, tabs, h + 1, lambda r: True
        if "地域区分" in cells and any(c == "J" for c in cells[:5]) is False:
            # 日英併記の形: 見出し行の日本語の項目名は、英字を含まない連続した列
            first = cells.index("地域区分")
            j = first
            while j < len(cells) and cells[j] and not re.search(r"[A-Za-z]", cells[j]):
                j += 1
            row_dims = [(i, cells[i]) for i in range(first, j)]
            flag_col = next((i for i in range(first) if any(norm(cell(r, i)) in ("J", "E", "D") for r in rows[:h])), None)
            if flag_col is None:
                break
            jrows = [[norm(c) for c in r] for r in rows[:h] if norm(cell(r, flag_col)) == "J"]
            jrows = [r for r in jrows if any(r[j:])][-4:]
            if len(jrows) < 4:
                break
            tab_r, name_r, label_r, unit_r = jrows
            labels = {i: v for i, v in enumerate(label_r) if i >= j and v}
            units = {i: cell(unit_r, i) for i in labels}
            names = {cell(name_r, i) for i in labels} - {None, ""}
            tabs = {cell(tab_r, i) for i in labels} - {None, ""}
            return row_dims, labels, units, names, tabs, h + 1, lambda r: norm(cell(r, flag_col)) == "D"
    raise ExcelError("e-Stat の DB 形式の Excel ではありません（見出しの行が見つかりません）")


def estat_db(sheets, matches: dict[str, re.Pattern]) -> list[list[str]]:
    _, rows = sheets[0]
    row_dims, col_labels, units, col_names, tabs, data_start, is_data = _estat_db_layout(rows)
    if len(col_names) > 1:
        raise ExcelError(f"列方向の項目が複数あります: {sorted(col_names)}")
    if len(tabs) > 1:
        raise ExcelError(f"表章項目が複数あります: {sorted(tabs)}")
    col_dim = col_names.pop() if col_names else "項目"

    names = [n for _, n in row_dims]
    for k in matches:
        if k not in names:
            raise ExcelError(f"項目「{k}」がありません。行方向の項目: {names}")
    out_names = [rename(n) for n in names] + [rename(col_dim), "単位", "人数"]
    if len(set(out_names)) != len(out_names):
        raise ExcelError(f"出力の列名が重複します: {out_names}")
    status_idx = {k for k, n in enumerate(names) if rename(n) == "就業の形態"}

    out = [out_names]
    for row in rows[data_start:]:
        if not row or all(c is None or c == "" for c in row) or not is_data(row):
            continue
        labels = [norm(cell(row, i)) for i, _ in row_dims]
        if any(not matches[n].search(labels[k]) for k, n in enumerate(names) if n in matches):
            continue
        labels = [strip_uchi(v) if k in status_idx else v for k, v in enumerate(labels)]
        for j, lab in col_labels.items():
            out.append(labels + [lab, units.get(j) or "", norm(cell(row, j))])
    return out


# ---------------------------------------------------------------- 民間給与実態統計調査 第9表

def minkan_upper(label: str) -> float | None:
    """給与階級の表記から上限（万円）を読む。「2,500万円超」のような開放階級は None。

    「100万円以下」「200 〃」「1,500　〃」のように、上限だけが書かれている（〃 は「万円以下」の繰り返し）。
    """
    s = squeeze(label).replace(",", "")
    if re.fullmatch(r"\d+(\.\d+)?万円超", s):
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(万円以下|〃|\")", s)
    if not m:
        raise ExcelError(f"給与階級を読み取れません: {label}")
    return float(m.group(1))


def minkan_brackets(labels: list[str]) -> list[str]:
    """上限だけの給与階級を、convert.py が読める「a万円超b万円以下」の形に書き換える。

    国税庁の表は「100万円以下」「200万円以下」…と書くが、意味は「100万円超200万円以下」。
    """
    out = []
    lo = None
    for lab in labels:
        hi = minkan_upper(lab)
        f = lambda v: f"{v:g}"
        if hi is None:
            out.append(f"{f(lo)}万円超")
        elif lo is None:
            out.append(f"{f(hi)}万円以下")
        else:
            out.append(f"{f(lo)}万円超{f(hi)}万円以下")
        lo = hi
    return out


def is_total_label(label: str) -> bool:
    return squeeze(label) in ("計", "合計", "総数")


def minkan(sheets) -> list[list[str]]:
    records = []  # (業種, 性別, 給与階級の元の表記, 人数)
    for name, rows in sheets:
        title = "".join(squeeze(c) for r in rows[:4] for c in r)
        if "総括表" in title or "1年未満" in title:
            continue  # 総括表（業種別シートと同じ内容）と、1年未満勤続の者の表は使わない
        # 給与所得者数の列: 見出しが「給与所得者数」の列（業種別のシートでは「給与所得」と「者数」の2行に分かれる）
        num_col = None
        for r in rows[:10]:
            for j, c in enumerate(r):
                if squeeze(c) in ("給与所得者数", "給与所得"):
                    num_col = j
                    break
            if num_col is not None:
                break
        if num_col is None:
            raise ExcelError(f"シート「{name}」に給与所得者数の列が見つかりません")
        flat = any(squeeze(c) == "業種" for r in rows[:10] for c in r)
        if flat:
            # 1枚のシートに縦に並んだ形: 業種, 給与階級, 給与所得者区分, 性別, …
            head = next(r for r in rows[:10] if any(squeeze(c) == "業種" for c in r))
            col = {squeeze(c): j for j, c in enumerate(head) if squeeze(c)}
            for r in rows:
                ind = norm(cell(r, col["業種"]))
                kubun = squeeze(cell(r, col["給与所得者区分"]))
                if not ind or ind == "業種" or "1年を通じて勤務" not in kubun:
                    continue
                records.append((ind, norm(cell(r, col["性別"])), norm(cell(r, col["給与階級"])),
                                norm(cell(r, num_col))))
        else:
            # 業種ごとにシートが分かれた形: 「その１　業種　建設業」、性別は列1、給与階級は列2。
            # 性別ごとのまとまりは「計」の行で終わる。性別の名前はまとまりの先頭（2014年分以降）か
            # 中ほど（2013年分以前）に書かれているため、まとまりの中で探す。
            ind = None
            sex = None
            block: list[tuple[str, str]] = []
            for r in rows:
                for c in r:
                    m = re.match(r"その\d+業種(.+)$", squeeze(c))
                    if m:
                        ind = m.group(1)
                if ind is None:
                    continue
                s = squeeze(cell(r, 1))
                if s in ("男", "女", "計"):
                    sex = s
                lab = norm(cell(r, 2))
                if lab and (is_total_label(lab) or "万円" in lab or "〃" in lab):
                    block.append((lab, norm(cell(r, num_col))))
                    if is_total_label(lab):
                        if sex is None:
                            raise ExcelError(f"シート「{name}」: 性別が書かれていないまとまりがあります")
                        records.extend((ind, sex, x, v) for x, v in block)
                        block, sex = [], None
            if block:
                raise ExcelError(f"シート「{name}」: 「計」の行で終わらないまとまりがあります")
            if ind is None:
                raise ExcelError(f"シート「{name}」に業種名が見つかりません")
    if not records:
        raise ExcelError("データが見つかりません")

    # 給与階級の書き換え（業種・性別ごとに並び順で上限を読む）
    groups: dict[tuple, list] = {}
    for ind, sex, lab, v in records:
        groups.setdefault((ind, sex), []).append((lab, v))
    out = [["業種", "性別", "所得階級", "人数"]]
    for (ind, sex), items in groups.items():
        brackets = [lab for lab, _ in items if not is_total_label(lab)]
        renamed = dict(zip(brackets, minkan_brackets(brackets)))
        if len(renamed) != len(brackets):
            raise ExcelError(f"{ind}・{sex}: 給与階級が重複しています")
        for lab, v in items:
            out.append([ind, sex, "総数" if is_total_label(lab) else renamed[lab], v])
    return out


def minkan_summary(sheets) -> list[list[str]]:
    """2006年分以前の第9表を、「その１ 総括表」のシート（業種が列、給与階級が行に並ぶ形）から読む。

    見出しの行で「業種」と書かれたセルの右に業種が並ぶ。最初の業種の列の1つ左に給与階級、2つ左に性別がある。
    左右に2つの表が並ぶこともある。単位の行（「人」「百万円」）から「計」の行までが1つのまとまりで、
    「人」のまとまりだけを使う（「百万円」は給与総額）。性別の名前が無いまとまりは男女計とする。
    """
    name, rows = next(((n, r) for n, r in sheets
                       if "総括表" in "".join(squeeze(c) for x in r[:4] for c in x)), (None, None))
    if rows is None:
        raise ExcelError("「総括表」のシートが見つかりません")
    # 見出しの行: 「業種」のセルがあり、業種の名前が並ぶ行（表題の行は除く）
    h = next((i for i, r in enumerate(rows[:10])
              if any("業種" in squeeze(c) for c in r) and sum(1 for c in r if squeeze(c)) >= 3), None)
    if h is None:
        raise ExcelError(f"シート「{name}」に業種の見出しが見つかりません")
    head = [squeeze(c) for c in rows[h]]
    labels = [j for j, c in enumerate(head) if "業種" in c]
    panels = []  # (性別の列, 給与階級の列, {列: 業種})
    for k, j in enumerate(labels):
        end = labels[k + 1] if k + 1 < len(labels) else len(head)
        inds = {c: head[c] for c in range(j + 1, end) if head[c]}
        if inds and min(inds) >= 2:
            panels.append((min(inds) - 2, min(inds) - 1, inds))
    if not panels:
        raise ExcelError(f"シート「{name}」に業種の列が見つかりません")

    out = [["業種", "性別", "所得階級", "人数"]]
    for sex_col, inc_col, inds in panels:
        first = min(inds)
        unit = sex = None
        block: list[tuple[str, list]] = []
        for r in rows[h + 1:]:
            u = squeeze(cell(r, first))
            if u in ("人", "百万円"):
                unit, sex, block = u, None, []
                continue
            if unit is None:
                continue
            sx = squeeze(cell(r, sex_col))
            if sx in ("男", "女"):
                sex = sx
            lab = norm(cell(r, inc_col))
            if not lab or not (is_total_label(lab) or "万円" in lab or "〃" in lab):
                continue
            block.append((lab, r))
            if not is_total_label(lab):
                continue
            if unit == "人":
                brackets = [x for x, _ in block if not is_total_label(x)]
                renamed = dict(zip(brackets, minkan_brackets(brackets)))
                for x, row in block:
                    for c, ind in inds.items():
                        out.append([ind, sex or "計", "総数" if is_total_label(x) else renamed[x], norm(cell(row, c))])
            unit, sex, block = None, None, []
    if len(out) == 1:
        raise ExcelError(f"シート「{name}」に給与所得者数のデータが見つかりません")
    return out


# ---------------------------------------------------------------- 労働力調査 年報 時系列表

def average_year(text) -> str | None:
    """「2023年平均」「平成21年平均」（縦書きの改行を含んでもよい）から西暦の年を返す。"""
    t = squeeze(text)
    m = re.search(r"(\d{4})年平均", t)
    if m:
        return m.group(1)
    m = re.search(r"平成(\d+|元)年平均", t)
    if m:
        return str(1988 + (1 if m.group(1) == "元" else int(m.group(1))))
    return None


def parse_years(text: str) -> set[str]:
    """「2009-2010,2012」のような年の指定を、年の集合にする。"""
    years = set()
    for part in text.split(","):
        a, _, b = part.strip().partition("-")
        years.update(str(y) for y in range(int(a), int(b or a) + 1))
    return years


def roudou(sheets, years: set[str] | None = None) -> list[list[str]]:
    """years を指定すると、その年だけを出力する（同じ年が参考値として重ねて載っている表から一方を選ぶため）。

    左右に並んだ表（例: 左に2023・2024年、右に2025年）にも対応する。

    1つの表は「区分（実数・対前年増減）, 年, 性別, 所得階級, 値…」の列で構成され、
    見出しの「実数（万人）」が値の最初の列にある。
    """
    _, rows = sheets[0]
    h = next((i for i, r in enumerate(rows[:20]) if any(squeeze(c).startswith("実数(万人)") for c in r)), None)
    if h is None:
        raise ExcelError("「実数（万人）」の見出しが見つかりません")
    starts = [j for j, c in enumerate(rows[h]) if squeeze(c).startswith("実数(万人)")]
    out = [["年", "性別", "就業の形態", "所得階級", "単位", "人数"]]
    seen = set()
    for first in starts:
        o = first - 4  # 区分・年・性別・所得階級の4列
        if o < 0:
            raise ExcelError("表の左側の列（区分・年・性別・所得階級）が見つかりません")
        last = next((j for j, c in enumerate(rows[h]) if j > first and squeeze(c)), len(rows[h]))
        data_start = next((i for i in range(h + 1, len(rows))
                           if average_year(cell(rows[i], o + 1))), None)
        if data_start is None:
            raise ExcelError("「○年平均」の行が見つかりません")
        # 雇用形態の名前: 見出しの行のうち、各列でいちばん下に書かれた名前
        names = {}
        for j in range(first, last):
            labs = [squeeze(cell(rows[i], j)) for i in range(h + 1, data_start)]
            labs = [x for x in labs if x and "仕事からの収入" not in x]
            if labs:
                names[j] = labs[-1]
        # 「雇用者」（役員を含む）は使わない。「役員を除く雇用者」を合計（総数）とする。
        cols = {}
        for j, n in names.items():
            n = n.replace("うち", "")
            if n == "雇用者":
                continue
            cols[j] = "総数" if n == "役員を除く雇用者" else n
        if "総数" not in cols.values():
            raise ExcelError(f"「役員を除く雇用者」の列が見つかりません: {names}")

        block = year = sex = None
        for r in rows[data_start:]:
            b = squeeze(cell(r, o))
            if b:
                block = b
            y = average_year(cell(r, o + 1))
            if y:
                year = y
            s = squeeze(cell(r, o + 2))
            if s:
                sex = s
            inc = squeeze(cell(r, o + 3))
            if block != "実数" or not (year and sex and inc) or "仕事からの収入" in inc:
                continue
            if years is not None and year not in years:
                continue
            if (year, sex, inc) in seen:
                raise ExcelError(f"同じ年・性別・所得階級の行が重複しています: {year} {sex} {inc}")
            seen.add((year, sex, inc))
            for j, st in cols.items():
                out.append([year, sex, st, inc, "万人", norm(cell(r, j))])
    if len(out) == 1:
        raise ExcelError("実数のデータが見つかりません")
    return out


# ---------------------------------------------------------------- 就業構造基本調査 平成24年 第23表（都道府県別のファイル）

PREFS = {"全国", "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県",
         "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県",
         "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県",
         "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県",
         "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"}


def _with_unit(label: str, unit: str) -> str:
    """「100～149」のように単位が省かれた見出しに単位を補う。"""
    lab = squeeze(label)
    return lab + unit if re.search(r"\d$", lab) else lab


def shugyo_table(sheets) -> list[list[str]]:
    """平成24年調査の第23表など、公表用の体裁の表を読む。

    1シートが「地域×男女」、行が「就業の形態×所得」、列が「配偶関係×年齢」の表。
    使うのは配偶関係が「総数」の列（「うち未婚」より左）だけ。地域は全国と都道府県だけを出力する。
    データの行は1列目に表番号（023）がある行。8列目の見出しは字下げで階層を表しており、
    所得以外の見出し（総数、うち○○）が就業の形態になる。「うち起業者」は自営業主と雇用者の両方の下にあるため、
    親の項目を付けて「起業者(自営業主)」「起業者(雇用者)」とする（2017年以降の表の名前に合わせる）。
    """
    out = [["地域", "性別", "年齢", "就業の形態", "所得階級", "単位", "人数"]]
    for name, rows in sheets:
        area = sex = None
        ages: list[tuple[int, str]] = []
        status = parent = None
        for r, row in enumerate(rows):
            cells = [norm(c) for c in row]
            if norm(cell(row, 0)) == "023":
                if not ages or sex is None or area is None:
                    raise ExcelError(f"シート「{name}」の見出し（年齢・男女・地域）が読み取れません")
                text = str(cell(row, 7) or "")
                label = re.sub(r"\d+\)$", "", squeeze(norm(text)))
                if label == "総数" or label.startswith("うち"):
                    label = label.removeprefix("うち")
                    depth = len(text) - len(text.lstrip("\u3000 "))
                    if depth == 1:
                        parent = label
                    status = f"{label}({parent})" if label == "起業者" else label
                    income = "総数"
                else:
                    income = _with_unit(norm(text), "万円")
                if area in PREFS:
                    for j, age in ages:
                        out.append([area, sex, age, status, income, "人", norm(cell(row, j))])
                continue
            words = [squeeze(c) for c in cells if c]
            if not words:
                continue
            if sex is None and words[0] in ("総数", "男", "女"):
                sex = words[0]
            elif not ages and words[0] == "総数" and any("歳" in w for w in words):
                # 年齢の見出し行。上の行の「うち未婚」より左の列だけを使う
                above = [squeeze(norm(c)) for c in rows[r - 1]]
                stop = next((j for j, c in enumerate(above) if c.startswith("うち")), len(cells))
                ages = [(j, _with_unit(c, "歳")) for j, c in enumerate(cells) if c and j < stop]
            elif ages and area is None and len(words) <= 2 and not words[0].isdigit():
                area = words[0]  # 地域の行（例: 「全　国」「Japan」）
        if not ages:
            raise ExcelError(f"シート「{name}」に年齢の見出しがありません")
    return out


# ---------------------------------------------------------------- 入口

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="統計の Excel を convert.py の簡易形式の CSV に変換する")
    p.add_argument("layout", choices=["estat-db", "minkan", "minkan-summary", "roudou", "shugyo-table"],
                   help="表の形")
    p.add_argument("excel", type=Path, nargs="+",
                   help="入力の Excel ファイル（.xlsx / .xls）。shugyo-table では複数指定でき、結果を1つにまとめる")
    p.add_argument("out", type=Path, help="出力の CSV ファイル")
    p.add_argument("--match", action="append", default=[], metavar="項目名=正規表現",
                   help="estat-db: その項目の値が正規表現に一致する行だけを出力する（元の項目名で指定。複数指定可）")
    p.add_argument("--years", metavar="年の範囲",
                   help="roudou: 出力する年（例: 2013-2025、2009-2010,2012）")
    a = p.parse_args(argv)

    matches = {}
    for m in a.match:
        if "=" not in m:
            p.error(f"--match の形式が不正です: {m}")
        k, v = m.split("=", 1)
        matches[norm(k)] = re.compile(v)
    try:
        if a.layout != "shugyo-table" and len(a.excel) != 1:
            p.error("入力の Excel ファイルは1つだけ指定してください")
        if a.layout == "shugyo-table":
            out = []
            for x in a.excel:
                rows = shugyo_table(read_sheets(x))
                out = rows if not out else out + rows[1:]
        elif (sheets := read_sheets(a.excel[0])) and a.layout == "estat-db":
            out = estat_db(sheets, matches)
        elif a.layout == "minkan":
            out = minkan(sheets)
        elif a.layout == "minkan-summary":
            out = minkan_summary(sheets)
        else:
            out = roudou(sheets, parse_years(a.years) if a.years else None)
    except ExcelError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(out)
    print(f"{a.out} を出力しました（{len(out) - 1} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
