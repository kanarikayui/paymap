#!/usr/bin/env python3
"""統計の CSV を、年収分布アプリ用の JSON に変換する。

対応する入力形式:
  estat  : e-Stat の「データベース」からダウンロードした CSV（列指向形式）。
           ダウンロード設定は「CSV形式（列指向）」「コードを出力する」「注釈記号を出力する」を推奨。
  simple : 手で整えた縦持ちの CSV。列「所得階級」「人数」が必須で、
           「年」「地域」「性別」「年齢」「就業の形態」は任意。それ以外の列は絞り込み項目になる。
  wide   : 手で整えた横持ちの CSV。1列目が所得階級、2列目以降の見出しが
           1つの絞り込み項目（--wide-dim で指定。例: 性別）の値。

使い方の例:
  python scripts/convert.py shugyo2022.csv --source shugyo --id pref \
      --url "https://www.e-stat.go.jp/dbview?sid=0004008500"
  python scripts/convert.py minkan2023.csv --source minkan --id sex \
      --format wide --wide-dim 性別 --year 2023 --unit 千人

出力は docs/data/<source>-<id>-<年>.json.gz（gzip で圧縮した JSON）。docs/data/manifest.json.gz に登録される。
組み合わせが多いデータセットは、docs/data/<source>-<id>-<年>/<番号>.json.gz に分けて出力する。
標準ライブラリのみで動作する。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

# 統計ごとの既定値（画面の説明文は docs/sources.js で管理する）
PRESETS = {
    "shugyo": {"survey": "就業構造基本調査", "population": "有業者"},
    "minkan": {"survey": "民間給与実態統計調査", "population": "給与所得者"},
    "roudou": {"survey": "労働力調査（詳細集計）", "population": "役員を除く雇用者"},
    "other": {"survey": "", "population": "総数"},
}

# 正規化後の合計ラベル。アプリ側の既定値と一致させる。
TOTALS = {"region": "全国", "sex": "男女計", "age": "全年齢"}
TOTAL_EXTRA = "総数"
CANONICAL_DIMS = ("region", "sex", "age", "status")

PREFECTURES = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県",
    "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県",
    "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県",
    "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県",
    "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県",
    "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県",
    "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
]

# 秘匿・不明を表す記号（欠損として扱う）
MISSING_MARKS = {"x", "X", "…", "...", "***", "**", "*", "χ", "－－", "--"}
# 該当なし（0 として扱う）
ZERO_MARKS = {"-", "－", "―", "‐", "−", "ー"}

TOTAL_WORDS = ("総数", "合計", "総計", "計", "全体")

UNIT_MULTIPLIER = {"人": 1, "百人": 100, "千人": 1000, "万人": 10000}

# 簡易形式の列名と次元の対応（完全一致）
SIMPLE_COLUMNS = {
    "所得階級": "income", "給与階級": "income", "年収階級": "income",
    "人数": "value", "値": "value",
    "年": "time",
    "地域": "region", "都道府県": "region",
    "性別": "sex", "男女": "sex",
    "年齢": "age",
    "就業の形態": "status", "雇用形態": "status", "従業上の地位": "status",
    "単位": "unit", "注釈": "note",
}


class ConvertError(Exception):
    """利用者に見せるためのエラー。"""


def norm(text: str) -> str:
    """全角英数字などを半角にそろえ、前後の空白を除く。"""
    return unicodedata.normalize("NFKC", text or "").strip()


def strip_code_prefix(label: str) -> str:
    """「01_北海道」「01 北海道」「01北海道」のようなラベル先頭の番号を除き、表示用に整える。

    「15～24歳」のように数字で始まる正当なラベルは変えない。
    """
    s = norm(label).replace("~", "～")
    m = re.match(r"^\d+[_\s]+(.+)$", s)
    if m:
        return m.group(1)
    m = re.match(r"^\d{1,2}(\D.*)$", s)
    if m and m.group(1) in PREFECTURES:
        return m.group(1)
    return s


def is_total(label: str) -> bool:
    s = strip_code_prefix(label)
    return s in TOTAL_WORDS or s.endswith("総数")


# ---------------------------------------------------------------- 値・ラベルの解析

def parse_value(text: str, note: str = "") -> float | None:
    s = norm(text).replace(",", "").replace(" ", "")
    if s in ZERO_MARKS:
        return 0.0
    if s == "" or s in MISSING_MARKS:
        if s == "" and norm(note) in ZERO_MARKS:
            return 0.0
        return None
    try:
        return float(s)
    except ValueError:
        return None


_NUM = r"(\d+(?:\.\d+)?)"


def parse_income(label: str) -> tuple[float, float | None, bool] | None:
    """所得階級ラベルを (下限, 上限, 右端を含むか) に変換する（単位: 万円）。上限 None は開放階級。

    「a～b万円」「a万円未満」「a万円以上」は [下限, 上限)、
    「a万円以下」「a万円超b万円以下」「a万円超」は (下限, 上限] として扱う。
    階級でないラベル（総数、収入なし、不詳など）は None を返す。
    """
    s = norm(label).replace(",", "").replace(" ", "")
    s = re.sub(r"^\d+[_]", "", s)  # 「01_」のような番号
    s = s.replace("〜", "～").replace("~", "～").replace("-", "～").replace("−", "～").replace("ー", "～")
    if "うち" in s:
        return None
    scale = 1.0
    if "千円" in s:
        scale = 0.1
        s = s.replace("千円", "万円")
    elif "億円" in s:
        scale = 10000.0
        s = s.replace("億円", "万円")
    s = s.replace("円", "")

    m = re.fullmatch(_NUM + r"万?未満", s)
    if m:
        return (0.0, float(m.group(1)) * scale, False)
    m = re.fullmatch(_NUM + r"万?以下", s)
    if m:
        return (0.0, float(m.group(1)) * scale, True)
    m = re.fullmatch(_NUM + r"万?以上", s)
    if m:
        return (float(m.group(1)) * scale, None, False)
    m = re.fullmatch(_NUM + r"万?超", s)
    if m:
        return (float(m.group(1)) * scale, None, True)
    m = re.fullmatch(_NUM + r"万?超" + _NUM + r"万?以下", s)
    if m:
        return (float(m.group(1)) * scale, float(m.group(2)) * scale, True)
    m = re.fullmatch(_NUM + r"万?～" + _NUM + r"万?(未満)?", s)
    if m:
        lo = float(m.group(1)) * scale
        hi_raw = float(m.group(2))
        if m.group(3):  # 「a～b万円未満」
            hi = hi_raw * scale
        else:
            # 「50～99万円」は 100 万円未満を意味する
            hi = (hi_raw + 1) * scale if (hi_raw + 1) % 10 == 0 else hi_raw * scale
        return (lo, hi, False)
    return None


def choose_atoms(intervals: dict[str, tuple]) -> list[str]:
    """入れ子の小計を除き、重ならない最も細かい階級だけを選ぶ。"""
    def end(iv):
        return float("inf") if iv[1] is None else iv[1]

    def contains(a, b):
        return a[0] <= b[0] and end(b) <= end(a) and (a[0], a[1]) != (b[0], b[1])

    atoms = [k for k, iv in intervals.items()
             if not any(contains(iv, other) for o, other in intervals.items() if o != k)]
    atoms.sort(key=lambda k: (intervals[k][0], end(intervals[k])))
    for a, b in zip(atoms, atoms[1:]):
        if end(intervals[a]) > intervals[b][0]:
            raise ConvertError(f"所得階級が重なっています: 「{a}」と「{b}」")
    return atoms


def fmt(n: float) -> float | int:
    return int(n) if float(n).is_integer() else round(n, 3)


def region_ok(code: str | None, label: str) -> str | None:
    """全国または都道府県なら正規化した名前を、それ以外は None を返す。"""
    c = norm(code or "")
    name = strip_code_prefix(label)
    if c:
        if re.fullmatch(r"0+", c):
            return TOTALS["region"]
        m = re.fullmatch(r"(\d{2})000", c)
        if m and 1 <= int(m.group(1)) <= 47:
            return PREFECTURES[int(m.group(1)) - 1]
        return None
    if name in ("全国", "全国計") or is_total(name):
        return TOTALS["region"]
    return name if name in PREFECTURES else None


_ERA = {"令和": 2018, "平成": 1988, "昭和": 1925}


def time_info(code: str | None, label: str) -> tuple[int | None, bool]:
    """時間軸のコード・ラベルから (年, 年単位の値か) を返す。

    年単位とみなすのは、e-Stat の時間コードが「YYYY000000」のもの、
    またはラベルが「2023年」「2023年平均」「令和5年分」「2023」などのもの。
    四半期・月・年度などは年単位ではないとして False を返す。
    """
    c = norm(code or "")
    s = norm(label).replace(" ", "")
    if re.fullmatch(r"\d{10}", c):
        return int(c[:4]), c[4:] == "000000"
    m = re.fullmatch(r"((?:19|20)\d{2})(年(平均|分)?)?", s)
    if m:
        return int(m.group(1)), True
    m = re.fullmatch(r"(令和|平成|昭和)(元|\d+)年(平均|分)?", s)
    if m:
        n = 1 if m.group(2) == "元" else int(m.group(2))
        return _ERA[m.group(1)] + n, True
    m = re.match(r"^((?:19|20)\d{2})", s) or re.match(r"^(令和|平成|昭和)(元|\d+)", s)
    if m:
        if m.group(1) in _ERA:
            return _ERA[m.group(1)] + (1 if m.group(2) == "元" else int(m.group(2))), False
        return int(m.group(1)), False
    return None, False


# ---------------------------------------------------------------- 入力の読み込み

def read_rows(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ConvertError(f"{path}: 文字コードを判定できません（UTF-8 または Shift_JIS で保存してください）")
    return list(csv.reader(io.StringIO(text)))


def classify(name: str) -> str:
    """e-Stat の列名から次元の種類を判定する。"""
    n = norm(name).lower()
    if "表章項目" in n or n.startswith("tab"):
        return "tab"
    if "地域" in n or "都道府県" in n or n.startswith("area"):
        return "region"
    if "時間軸" in n or "調査年" in n or n.startswith("time"):
        return "time"
    if "男女" in n or "性別" in n:
        return "sex"
    if "年齢" in n:
        return "age"
    if "所得" in n or "収入" in n or "給与階級" in n or "給与額階級" in n:
        return "income"
    if re.search(r"従業上の地位|雇用形態|就業状態|就業形態|就業の形態", n):
        return "status"
    return "other"


ESTAT_VALUE_HEADERS = {"value", "値", "数値", "データ"}


def is_code_col(name: str) -> bool:
    n = norm(name).lower()
    return n.endswith("コード") or n.endswith("_code") or n.endswith(" code") or n == "code"


class Table:
    """読み込んだ表。dims は次元の一覧、records は1行ずつの値。"""

    def __init__(self):
        self.dims: list[dict] = []  # {"name", "kind"}
        self.records: list[dict] = []  # {"labels": {name: label}, "codes": {name: code}, "value", "note", "unit"}
        self.meta: dict[str, str] = {}


def read_estat(rows: list[list[str]]) -> Table:
    h = None
    for i, row in enumerate(rows):
        if {norm(c).lower() for c in row} & ESTAT_VALUE_HEADERS:
            h = i
            break
    if h is None:
        raise ConvertError(
            "値の列（value）が見つかりません。e-Stat でダウンロードするときに"
            "「CSV形式（列指向）」を選んでください。クロス集計表形式（横持ち）には対応していません。"
            "手で整えた CSV の場合は --format simple または --format wide を指定してください。")
    t = Table()
    for row in rows[:h]:
        cells = [c.strip() for c in row if c.strip()]
        if not cells:
            continue
        m = re.match(r"^(統計名|表題|調査年月|表番号|提供統計名|提供分類\d?)[:：]?(.*)$", norm(cells[0]))
        if m:
            t.meta[m.group(1)] = m.group(2).strip() or (cells[1] if len(cells) > 1 else "")

    names = [norm(c) for c in rows[h]]
    value_idx = unit_idx = note_idx = None
    used: set[int] = set()
    for i, n in enumerate(names):
        low = n.lower()
        if low in ESTAT_VALUE_HEADERS and value_idx is None:
            value_idx = i
        elif low in {"unit", "単位", "/単位"}:
            unit_idx = i
        elif low in {"annotation", "注釈", "注釈記号"}:
            note_idx = i
        else:
            continue
        used.add(i)
    cols = []  # (name, code_idx, label_idx)
    for i, n in enumerate(names):
        if i in used or not n or not is_code_col(n):
            continue
        nxt = i + 1
        if nxt < len(names) and nxt not in used and names[nxt] and not is_code_col(names[nxt]):
            cols.append((names[nxt], i, nxt))
            used.update({i, nxt})
        else:
            cols.append((re.sub(r"(\s|_)?(コード|code)$", "", n, flags=re.I), i, i))
            used.add(i)
    for i, n in enumerate(names):
        if i not in used and n:
            cols.append((n, None, i))
            used.add(i)
    if len({c[0] for c in cols}) != len(cols):
        raise ConvertError(f"列名が重複しています: {[c[0] for c in cols]}")
    t.dims = [{"name": n, "kind": classify(n)} for n, _, _ in cols]

    def cell(row, idx):
        return row[idx] if idx is not None and idx < len(row) else ""

    for r in rows[h + 1:]:
        if not any(c.strip() for c in r):
            continue
        t.records.append({
            "labels": {n: norm(cell(r, li)) for n, _, li in cols},
            "codes": {n: norm(cell(r, ci)) for n, ci, _ in cols if ci is not None},
            "value": cell(r, value_idx),
            "note": cell(r, note_idx),
            "unit": norm(cell(r, unit_idx)),
        })
    return t


def _simple_kind(name: str) -> str:
    return SIMPLE_COLUMNS.get(norm(name), "extra")


def read_simple(rows: list[list[str]]) -> Table:
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise ConvertError("データ行がありません")
    names = [norm(c) for c in rows[0]]
    kinds = [_simple_kind(n) for n in names]
    if "income" not in kinds or "value" not in kinds:
        raise ConvertError(f"簡易形式には「所得階級」と「人数」の列が必要です。見出し: {names}")
    if len(set(names)) != len(names):
        raise ConvertError(f"列名が重複しています: {names}")
    t = Table()
    t.dims = [{"name": n, "kind": k} for n, k in zip(names, kinds) if k not in ("value", "unit", "note")]
    for r in rows[1:]:
        get = {n: (r[i] if i < len(r) else "") for i, n in enumerate(names)}
        rec = {"labels": {}, "codes": {}, "value": "", "note": "", "unit": ""}
        for n, k in zip(names, kinds):
            if k == "value":
                rec["value"] = get[n]
            elif k == "unit":
                rec["unit"] = norm(get[n])
            elif k == "note":
                rec["note"] = get[n]
            else:
                rec["labels"][n] = norm(get[n])
        t.records.append(rec)
    return t


def read_wide(rows: list[list[str]], wide_dim: str) -> Table:
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ConvertError("データ行がありません")
    head = [norm(c) for c in rows[0]]
    if not head or not head[0]:
        raise ConvertError("横持ち形式では、1列目の見出し（例: 所得階級）が必要です")
    values = head[1:]
    if not values or any(not v for v in values):
        raise ConvertError(f"2列目以降の見出しが空です: {head}")
    t = Table()
    kind = _simple_kind(wide_dim)
    if kind in ("income", "value", "unit", "note"):
        raise ConvertError(f"--wide-dim に「{wide_dim}」は指定できません")
    t.dims = [{"name": "所得階級", "kind": "income"}, {"name": norm(wide_dim), "kind": kind}]
    for r in rows[1:]:
        inc = norm(r[0]) if r else ""
        for j, v in enumerate(values, start=1):
            t.records.append({
                "labels": {"所得階級": inc, norm(wide_dim): v},
                "codes": {},
                "value": r[j] if j < len(r) else "",
                "note": "", "unit": "",
            })
    return t


# ---------------------------------------------------------------- 変換本体

def convert(path: Path, *, dataset_id: str, source: str = "shugyo", fmt_name: str = "estat",
            population: str | None = None, fixes: dict[str, str] | None = None,
            keep_dims: list[str] | None = None, wide_dim: str | None = None,
            year: int | None = None, unit: str | None = None, survey: str | None = None,
            title: str | None = None, table_no: str | None = None, url: str | None = None,
            synthetic: bool = False, log=print) -> list[dict]:
    """ファイルを読み、年ごとのデータセット（dict）のリストを返す。"""
    preset = PRESETS.get(source)
    if preset is None:
        raise ConvertError(f"--source は {list(PRESETS)} のいずれかです")
    population = population or preset["population"]
    fixes = {norm(k): norm(v) for k, v in (fixes or {}).items()}
    keep_dims = [norm(k) for k in (keep_dims or [])]

    rows = read_rows(path)
    if fmt_name == "estat":
        t = read_estat(rows)
    elif fmt_name == "simple":
        t = read_simple(rows)
    elif fmt_name == "wide":
        if not wide_dim:
            raise ConvertError("--format wide には --wide-dim（例: 性別）が必要です")
        t = read_wide(rows, wide_dim)
    else:
        raise ConvertError(f"不明な形式です: {fmt_name}")
    if not t.records:
        raise ConvertError("データ行がありません")

    names = [d["name"] for d in t.dims]
    for name in list(fixes) + keep_dims:
        if name not in names:
            raise ConvertError(f"列「{name}」がありません。列名: {names}")

    # 「その他」「表章項目」の列: --dim で絞り込み項目に、--fix で固定、値が1つなら無視
    filters: list[tuple[str, str]] = []
    for d in t.dims:
        n = d["name"]
        if n in fixes:
            values = list(dict.fromkeys(r["labels"][n] for r in t.records))
            if fixes[n] not in values:
                raise ConvertError(f"列「{n}」に値「{fixes[n]}」がありません。候補: {values}")
            filters.append((n, fixes[n]))
            d["kind"] = "fixed"
        elif n in keep_dims:
            if d["kind"] in ("income", "time", "tab"):
                raise ConvertError(f"列「{n}」は絞り込み項目にできません")
            if d["kind"] == "other":
                d["kind"] = "extra"
    t.records = [r for r in t.records if all(r["labels"][n] == v for n, v in filters)]
    for d in t.dims:
        if d["kind"] not in ("other", "tab"):
            continue
        values = list(dict.fromkeys(r["labels"][d["name"]] for r in t.records))
        if len(values) > 1:
            hint = (f"--fix \"{d['name']}=値\" で1つに固定するか、--dim \"{d['name']}\" で絞り込み項目にしてください"
                    if d["kind"] == "other" else f"--fix \"{d['name']}=値\" で1つに固定してください")
            raise ConvertError(f"列「{d['name']}」に複数の値があります。{hint}。候補: {values}")
        if d["kind"] == "tab" and values and re.search(r"割合|比率|誤差|%|構成比|平均", values[0]):
            raise ConvertError(f"表章項目が人数ではありません: {values[0]}")

    by_kind: dict[str, list[str]] = {}
    for d in t.dims:
        by_kind.setdefault(d["kind"], []).append(d["name"])
    for k in ("region", "sex", "age", "time", "income"):
        if len(by_kind.get(k, [])) > 1:
            raise ConvertError(f"同じ種類の列が複数あります: {by_kind[k]}。不要な列を --fix で固定してください")
    if "income" not in by_kind:
        raise ConvertError(f"所得（年間収入）の列が見つかりません。列名: {names}")
    inc_n = by_kind["income"][0]
    region_n = (by_kind.get("region") or [None])[0]
    sex_n = (by_kind.get("sex") or [None])[0]
    age_n = (by_kind.get("age") or [None])[0]
    time_n = (by_kind.get("time") or [None])[0]
    status_ns = by_kind.get("status", [])
    extra_ns = by_kind.get("extra", [])

    # 年（年単位の値だけを使う）
    skipped_time: set[str] = set()
    for r in t.records:
        if time_n is None:
            r["year"] = year
            continue
        y, annual = time_info(r["codes"].get(time_n), r["labels"][time_n])
        if y is None:
            raise ConvertError(f"時間軸から年を読み取れません: {r['labels'][time_n]}")
        r["year"] = y if annual else None
        if not annual:
            skipped_time.add(r["labels"][time_n])
    if skipped_time:
        log("年単位でないため除外した時点: " + ", ".join(sorted(skipped_time)))
    t.records = [r for r in t.records if r["year"] is not None]
    if not t.records:
        raise ConvertError("年が分かりません。時間軸の列が無い場合は --year で指定してください")
    years = sorted({r["year"] for r in t.records})
    if year is not None and time_n is not None and year not in years:
        raise ConvertError(f"--year {year} のデータがありません。ファイル内の年: {years}")
    if year is not None:
        years = [year]

    # 所得階級の区間
    income_labels = list(dict.fromkeys(r["labels"][inc_n] for r in t.records))
    intervals = {}
    skipped_income = []
    for lab in income_labels:
        iv = parse_income(lab)
        if iv is None:
            skipped_income.append(lab)
        else:
            intervals[lab] = iv
    if len(intervals) < 3:
        raise ConvertError(f"所得階級を解釈できません。ラベル: {income_labels}")
    atoms = choose_atoms(intervals)
    total_income = {lab for lab in skipped_income if is_total(lab)}
    log(f"所得階級（{len(atoms)}区分）: " + ", ".join(strip_code_prefix(a) for a in atoms))
    if skipped_income:
        log("分布から除外したラベル: " + ", ".join(skipped_income))
    nested = [lab for lab in intervals if lab not in atoms]
    if nested:
        log("小計として除外したラベル: " + ", ".join(nested))
    atom_pos = {lab: i for i, lab in enumerate(atoms)}
    right_closed = any(intervals[a][2] for a in atoms)
    if right_closed and any(not intervals[a][2] and intervals[a][1] is not None for a in atoms):
        log("注意: 「以下・超」と「～・未満・以上」の表記が混在しています")

    # 単位
    if unit is None:
        units = sorted({r["unit"] for r in t.records if r["unit"]})
        if len(units) > 1:
            raise ConvertError(f"単位が複数あります: {units}")
        if not units and fmt_name != "estat":
            raise ConvertError("簡易形式では --unit（人・千人・万人）を指定してください")
        unit = units[0] if units else "人"
    if unit not in UNIT_MULTIPLIER:
        log(f"注意: 単位「{unit}」の人数への換算方法が不明なため、1倍として扱います")
    multiplier = UNIT_MULTIPLIER.get(unit, 1)

    # 次元の定義（表示順: 地域・性別・年齢・就業の形態・その他）
    dim_defs = []
    if region_n:
        dim_defs.append({"key": "region", "name": region_n, "total": TOTALS["region"]})
    if sex_n:
        dim_defs.append({"key": "sex", "name": sex_n, "total": TOTALS["sex"]})
    if age_n:
        dim_defs.append({"key": "age", "name": age_n, "total": TOTALS["age"]})
    if status_ns:
        dim_defs.append({"key": "status", "name": "・".join(status_ns), "total": population})
    for n in extra_ns:
        dim_defs.append({"key": f"x:{n}", "name": n, "total": TOTAL_EXTRA})

    def labels_of(r) -> list[str] | None:
        out = []
        for d in dim_defs:
            k = d["key"]
            if k == "region":
                v = region_ok(r["codes"].get(region_n), r["labels"][region_n])
                if v is None:
                    return None
            elif k == "status":
                parts = [strip_code_prefix(r["labels"][n]) for n in status_ns if not is_total(r["labels"][n])]
                v = "・".join(parts) if parts else population
            else:
                lab = r["labels"][d["name"]]
                v = d["total"] if is_total(lab) else strip_code_prefix(lab)
            out.append(v)
        return out

    datasets = []
    dropped_regions: set[str] = set()
    for y in years:
        cells: dict[str, list] = {}
        totals: dict[str, float | None] = {}
        seen: set[tuple] = set()
        order: list[dict[str, None]] = [{} for _ in dim_defs]
        blanks = 0
        for r in (x for x in t.records if x["year"] == y):
            labs = labels_of(r)
            if labs is None:
                dropped_regions.add(r["labels"][region_n])
                continue
            inc_label = r["labels"][inc_n]
            kt = (*labs, inc_label)
            if kt in seen:
                raise ConvertError(
                    f"{y}年: 同じ組み合わせの行が重複しています（固定していない列がある可能性があります）: "
                    + " / ".join(kt))
            seen.add(kt)
            value = parse_value(r["value"], r["note"])
            if value is None and norm(r["value"]) == "":
                blanks += 1
            key = "|".join(labs)
            for i, v in enumerate(labs):
                order[i].setdefault(v, None)
            if inc_label in atom_pos:
                arr = cells.setdefault(key, [None] * len(atoms))
                arr[atom_pos[inc_label]] = value
            elif inc_label in total_income:
                totals[key] = value
        if blanks:
            log(f"{y}年: 空欄の値が {blanks} 件あります（欠損として扱います）")

        # 公表値は丸められている（例: 100人単位）ため、階級ごとの丸めの誤差の分は許容する
        rounding = _scale_of([v for arr in cells.values() for v in arr]) * len(atoms) / 2
        mismatch = sum(1 for key, arr in cells.items()
                       if totals.get(key) is not None and all(v is not None for v in arr)
                       and sum(arr) > totals[key] * 1.01 + rounding + 1)
        if mismatch:
            log(f"{y}年 警告: {mismatch} 個の組み合わせで階級の合計が総数を超えています。小計行が混ざっていないか確認してください。")

        cells = {k: [fmt(v) if v is not None else None for v in arr]
                 for k, arr in cells.items() if any(v is not None for v in arr)}
        if not cells:
            log(f"{y}年: 有効なデータが無いため出力しません")
            continue
        brackets = []
        for lab in atoms:
            lo, hi, rc = intervals[lab]
            b = {"label": strip_code_prefix(lab), "lo": fmt(lo), "hi": fmt(hi) if hi is not None else None}
            if rc:
                b["closed"] = "right"
            brackets.append(b)
        dims_out = []
        for d, o in zip(dim_defs, order):
            vals = list(o)
            if d["total"] in vals:  # 合計を先頭に
                vals.remove(d["total"])
                vals.insert(0, d["total"])
            dims_out.append({"key": d["key"], "name": d["name"], "total": d["total"], "values": vals})
        sv = survey or t.meta.get("統計名") or t.meta.get("提供統計名") or preset["survey"]
        tt = title or t.meta.get("表題") or ""
        datasets.append({
            "format": 2,
            "id": f"{source}-{dataset_id}-{y}",
            "source": source,
            "survey": sv,
            "title": tt,
            "tableNo": table_no or t.meta.get("表番号") or "",
            "year": y,
            "population": population,
            "unit": unit,
            "multiplier": multiplier,
            "url": url or "",
            "synthetic": bool(synthetic or re.search(r"架空", sv + tt)),
            "sourceFile": path.name,
            "converted": date.today().isoformat(),
            "dims": dims_out,
            "brackets": brackets,
            "cells": cells,
        })
    if dropped_regions:
        log("全国・都道府県以外として除外した地域: " + ", ".join(sorted(dropped_regions)))
    if not datasets:
        raise ConvertError("出力できるデータがありません")
    return datasets


MANIFEST_KEYS = ("id", "source", "survey", "title", "tableNo", "year", "population", "unit", "multiplier",
                 "url", "synthetic")

# 組み合わせの数がこれを超えるデータセットは、先頭の次元（例: 都道府県）の値ごとに別ファイルに分ける。
# 画面では選んだ値と合計（例: 全国）のファイルだけを読み込む。
SPLIT_THRESHOLD = 1000


def _gzip_json(obj) -> bytes:
    """JSON を gzip で圧縮する。同じ内容なら同じバイト列になるよう、時刻は 0 に固定する。"""
    import gzip
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0)


def _scale_of(values: list) -> int:
    """全ての値を割り切る最大の整数（例: 100人単位の統計なら 100）。整数でない値があれば 1。"""
    from math import gcd
    g = 0
    for v in values:
        if v is None:
            continue
        if not float(v).is_integer():
            return 1
        g = gcd(g, int(v))
    return g or 1


def _dense(dims: list[dict], cells: dict[str, list], n: int, scale: int, prefix: tuple = ()) -> list:
    """cells を、次元の値の全組み合わせ順（先頭の次元が外側）に並べた1次元の配列にする。

    1つの組み合わせにつき所得階級の数（n）だけ値が並ぶ。データの無い組み合わせはすべて null。
    """
    from itertools import product
    out: list = []
    for combo in product(*[d["values"] for d in dims]):
        arr = cells.get("|".join(prefix + combo))
        if arr is None:
            out.extend([None] * n)
        else:
            out.extend(None if v is None else fmt(v / scale) for v in arr)
    return out


def encode_dataset(ds: dict) -> tuple[dict, dict[int, dict]]:
    """画面に送る形（format 3）に変換する。戻り値は (本体, {分割番号: 分割ファイルの内容})。

    転送量を減らすため、次の工夫をしている。
      - 人数を「キーの文字列 → 配列」ではなく、組み合わせ順の1次元の配列で持つ（キーの文字列を送らない）。
      - 全ての値に共通する約数（scale）で割り、桁数を減らす（画面で scale を掛けて元に戻す）。
      - 出典などの説明は manifest.json.gz にだけ書き、本体には画面の計算に必要な項目だけを入れる。
      - 組み合わせが多いデータセットは、先頭の次元の値ごとに別ファイルにする。
    """
    dims = [{k: d[k] for k in ("key", "name", "total", "values")} for d in ds["dims"]]
    n = len(ds["brackets"])
    scale = _scale_of([v for arr in ds["cells"].values() for v in arr])
    body = {"format": 3, "dims": dims, "brackets": ds["brackets"], "scale": scale}
    combos = 1
    for d in dims:
        combos *= len(d["values"])
    if dims and len(dims[0]["values"]) > 1 and combos > SPLIT_THRESHOLD:
        parts = {}
        for i, v in enumerate(dims[0]["values"]):
            if any(k.split("|", 1)[0] == v for k in ds["cells"]):
                parts[i] = {"data": _dense(dims[1:], ds["cells"], n, scale, (v,))}
        body["parts"] = [i in parts for i in range(len(dims[0]["values"]))]
        return body, parts
    body["data"] = _dense(dims, ds["cells"], n, scale)
    return body, {}


def write_dataset(out_dir: Path, ds: dict) -> Path:
    """データセットを docs/data/<id>.json.gz（分割したときは <id>/<番号>.json.gz も）に書き出す。"""
    import shutil
    body, parts = encode_dataset(ds)
    main_path = out_dir / f"{ds['id']}.json.gz"
    part_dir = out_dir / ds["id"]
    # 以前の形式・以前の分割のファイルを消す
    (out_dir / f"{ds['id']}.json").unlink(missing_ok=True)
    if part_dir.is_dir():
        shutil.rmtree(part_dir)
    main_path.write_bytes(_gzip_json(body))
    if parts:
        part_dir.mkdir()
        for i, content in parts.items():
            (part_dir / f"{i}.json.gz").write_bytes(_gzip_json(content))
    return main_path


def read_manifest(out_dir: Path) -> dict:
    """manifest.json.gz（以前の形式の manifest.json）を読む。無ければ空の一覧。"""
    import gzip
    gz = out_dir / "manifest.json.gz"
    if gz.exists():
        return json.loads(gzip.decompress(gz.read_bytes()).decode("utf-8"))
    old = out_dir / "manifest.json"
    if old.exists():
        return json.loads(old.read_text(encoding="utf-8"))
    return {"datasets": []}


def update_manifest(out_dir: Path, datasets: list[dict]) -> None:
    """データセットの一覧（出典などの説明を含む）を docs/data/manifest.json.gz に書く。"""
    manifest = read_manifest(out_dir)
    ids = {ds["id"] for ds in datasets}
    entries = [d for d in manifest.get("datasets", []) if d["id"] not in ids]
    for ds in datasets:
        e = {k: ds[k] for k in MANIFEST_KEYS}
        e["file"] = f"{ds['id']}.json.gz"
        entries.append(e)
    entries.sort(key=lambda d: (d.get("source", "shugyo"), -d["year"], d["id"]))
    manifest["datasets"] = entries
    (out_dir / "manifest.json.gz").write_bytes(_gzip_json(manifest))
    (out_dir / "manifest.json").unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="統計の CSV を年収分布アプリ用 JSON に変換する")
    p.add_argument("csv", type=Path, help="変換する CSV ファイル")
    p.add_argument("--source", default="shugyo", choices=list(PRESETS),
                   help="統計の種類: shugyo=就業構造基本調査, minkan=民間給与実態統計調査, "
                        "roudou=労働力調査（詳細集計）, other=その他（既定: shugyo）")
    p.add_argument("--id", required=True,
                   help="表の名前（英数字とハイフン。例: pref）。出力は <source>-<id>-<年>.json.gz")
    p.add_argument("--format", dest="fmt", default="estat", choices=["estat", "simple", "wide"],
                   help="入力形式（既定: estat）")
    p.add_argument("--wide-dim", help="--format wide のとき、2列目以降の見出しが表す項目名（例: 性別）")
    p.add_argument("--population", help="対象者の名前。就業の形態の総数に付ける（既定は統計ごと）")
    p.add_argument("--fix", action="append", default=[], metavar="列名=値",
                   help="複数の値を持つ列を1つの値に固定する（複数指定可）")
    p.add_argument("--dim", action="append", default=[], metavar="列名",
                   help="その列を絞り込み項目にする（例: 業種、事業所規模）。複数指定可")
    p.add_argument("--year", type=int, help="年。時間軸の列が無い場合に必要。ある場合はその年だけを出力")
    p.add_argument("--unit", help="値の単位（人・千人・万人）。簡易形式では必須")
    p.add_argument("--survey", help="統計名（省略時はファイルのメタ情報、またはプリセット）")
    p.add_argument("--title", help="表題")
    p.add_argument("--table-no", help="表番号")
    p.add_argument("--url", help="出典URL（表のページ）")
    p.add_argument("--synthetic", action="store_true", help="架空データとして登録する（テスト用）")
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "docs" / "data",
                   help="出力先ディレクトリ（既定: docs/data）")
    a = p.parse_args(argv)

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", a.id):
        p.error("--id は英数字・ハイフン・アンダースコアで指定してください")
    fixes = {}
    for f in a.fix:
        if "=" not in f:
            p.error(f"--fix の形式が不正です: {f}")
        k, v = f.split("=", 1)
        fixes[k] = v
    try:
        datasets = convert(a.csv, dataset_id=a.id, source=a.source, fmt_name=a.fmt,
                           population=a.population, fixes=fixes, keep_dims=a.dim, wide_dim=a.wide_dim,
                           year=a.year, unit=a.unit, survey=a.survey, title=a.title,
                           table_no=a.table_no, url=a.url, synthetic=a.synthetic)
    except ConvertError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    a.out.mkdir(parents=True, exist_ok=True)
    for ds in datasets:
        path = write_dataset(a.out, ds)
        print(f"{path} を出力しました（{ds['year']}年, 組み合わせ {len(ds['cells'])} 件）")
    update_manifest(a.out, datasets)
    return 0


if __name__ == "__main__":
    sys.exit(main())
