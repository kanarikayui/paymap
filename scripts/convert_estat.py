#!/usr/bin/env python3
"""e-Stat からダウンロードした CSV（列指向形式）を、アプリ用の JSON に変換する。

想定する入力:
  e-Stat の「データベース」画面からダウンロードした CSV。
  ダウンロード設定は「CSV形式（列指向）」「コードを出力する」「注釈記号を出力する」を推奨。

使い方の例:
  python scripts/convert_estat.py raw/shugyo2022_pref.csv \
      --id shugyo2022-pref --population 有業者 \
      --url "https://www.e-stat.go.jp/dbview?sid=..."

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

# 正規化後の合計ラベル。アプリ側の既定値と一致させる。
TOTAL_REGION = "全国"
TOTAL_SEX = "男女計"
TOTAL_AGE = "全年齢"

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

TOTAL_WORDS = ("総数", "合計", "総計", "計")


class ConvertError(Exception):
    """利用者に見せるためのエラー。"""


def norm(text: str) -> str:
    """全角英数字などを半角にそろえ、前後の空白を除く。"""
    return unicodedata.normalize("NFKC", text or "").strip()


def is_total(label: str) -> bool:
    s = strip_code_prefix(label)
    return s in TOTAL_WORDS or s.endswith("総数")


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


# ---------------------------------------------------------------- CSV 読み込み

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


VALUE_HEADERS = {"value", "値", "数値", "データ"}


def find_header(rows: list[list[str]]) -> int:
    for i, row in enumerate(rows):
        cells = {norm(c).lower() for c in row}
        if cells & VALUE_HEADERS:
            return i
    raise ConvertError(
        "値の列（value）が見つかりません。e-Stat でダウンロードするときに"
        "「CSV形式（列指向）」を選んでください。クロス集計表形式（横持ち）には対応していません。"
    )


def read_meta(rows: list[list[str]], header_idx: int) -> dict[str, str]:
    """ヘッダー行より前のメタ情報（統計名、表題など）を拾う。"""
    meta: dict[str, str] = {}
    for row in rows[:header_idx]:
        cells = [c.strip() for c in row if c.strip()]
        if not cells:
            continue
        first = norm(cells[0])
        m = re.match(r"^(統計名|表題|調査年月|表番号|提供統計名|提供分類\d?)[:：]?(.*)$", first)
        if m:
            key = m.group(1)
            val = m.group(2).strip() or (cells[1] if len(cells) > 1 else "")
            meta[key] = val
    return meta


# ---------------------------------------------------------------- 列の分類

def classify(name: str) -> str:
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
    if "従業上の地位" in n or "雇用形態" in n or "就業状態" in n or "就業形態" in n:
        return "status"
    return "other"


def is_code_col(name: str) -> bool:
    n = norm(name).lower()
    return n.endswith("コード") or n.endswith("_code") or n.endswith(" code") or n == "code"


def build_columns(header: list[str]) -> tuple[list[dict], int, int | None, int | None]:
    """ヘッダーから次元列（コード列とラベル列の組）、値列、単位列、注釈列を取り出す。"""
    value_idx = unit_idx = note_idx = None
    dims: list[dict] = []
    used: set[int] = set()
    names = [norm(h) for h in header]
    for i, n in enumerate(names):
        low = n.lower()
        if low in VALUE_HEADERS and value_idx is None:
            value_idx = i
            used.add(i)
        elif low in {"unit", "単位", "/単位"}:
            unit_idx = i
            used.add(i)
        elif low in {"annotation", "注釈", "注釈記号"}:
            note_idx = i
            used.add(i)
    for i, n in enumerate(names):
        if i in used or not n:
            continue
        if is_code_col(n):
            # コード列の次の列をラベル列とみなす（e-Stat の出力順）
            label_idx = i + 1 if i + 1 < len(names) and i + 1 not in used and not is_code_col(names[i + 1]) else None
            label_name = names[label_idx] if label_idx is not None else re.sub(r"(\s|_)?(コード|code)$", "", n, flags=re.I)
            dims.append({"name": label_name, "code": i, "label": label_idx if label_idx is not None else i})
            used.add(i)
            if label_idx is not None:
                used.add(label_idx)
    for i, n in enumerate(names):
        if i in used or not n:
            continue
        dims.append({"name": n, "code": None, "label": i})
        used.add(i)
    if value_idx is None:
        raise ConvertError("値の列が見つかりません")
    for d in dims:
        d["kind"] = classify(d["name"])
    return dims, value_idx, unit_idx, note_idx


# ---------------------------------------------------------------- 値・ラベルの解析

def parse_value(text: str, note: str = "") -> float | None:
    s = norm(text).replace(",", "").replace(" ", "")
    if s in ZERO_MARKS:
        return 0.0
    if s == "" or s in MISSING_MARKS:
        n = norm(note)
        if s == "" and n in ZERO_MARKS:
            return 0.0
        return None
    try:
        return float(s)
    except ValueError:
        return None


_NUM = r"(\d+(?:\.\d+)?)"


def parse_income(label: str) -> tuple[float, float | None] | None:
    """所得階級ラベルを [下限, 上限) の万円単位の区間に変換する。上限 None は開放階級。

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
        return (0.0, float(m.group(1)) * scale)
    m = re.fullmatch(_NUM + r"万?以下", s)
    if m:
        return (0.0, float(m.group(1)) * scale)
    m = re.fullmatch(_NUM + r"万?(以上|超)", s)
    if m:
        return (float(m.group(1)) * scale, None)
    m = re.fullmatch(_NUM + r"万?超" + _NUM + r"万?以下", s)
    if m:
        return (float(m.group(1)) * scale, float(m.group(2)) * scale)
    m = re.fullmatch(_NUM + r"万?～" + _NUM + r"万?(未満)?", s)
    if m:
        lo = float(m.group(1)) * scale
        hi_raw = float(m.group(2))
        if m.group(3):  # 「a～b万円未満」
            hi = hi_raw * scale
        else:
            # 「50～99万円」は 100 万円未満を意味する
            hi = (hi_raw + 1) * scale if (hi_raw + 1) % 10 == 0 else hi_raw * scale
        return (lo, hi)
    return None


def choose_atoms(intervals: dict[str, tuple[float, float | None]]) -> list[str]:
    """入れ子の小計を除き、重ならない最も細かい階級だけを選ぶ。"""
    def end(iv):
        return float("inf") if iv[1] is None else iv[1]

    def contains(a, b):
        return a[0] <= b[0] and end(b) <= end(a) and a != b

    atoms = [k for k, iv in intervals.items()
             if not any(contains(iv, other) for o, other in intervals.items() if o != k)]
    atoms.sort(key=lambda k: (intervals[k][0], end(intervals[k])))
    for a, b in zip(atoms, atoms[1:]):
        if end(intervals[a]) > intervals[b][0]:
            raise ConvertError(f"所得階級が重なっています: 「{a}」と「{b}」")
    return atoms


def fmt(n: float) -> float | int:
    return int(n) if float(n).is_integer() else round(n, 3)


# ---------------------------------------------------------------- 変換本体

def region_ok(code: str | None, label: str) -> str | None:
    """全国または都道府県なら正規化した名前を、それ以外は None を返す。"""
    c = norm(code or "")
    name = strip_code_prefix(label)
    if c:
        if re.fullmatch(r"0+", c):
            return TOTAL_REGION
        m = re.fullmatch(r"(\d{2})000", c)
        if m and 1 <= int(m.group(1)) <= 47:
            return PREFECTURES[int(m.group(1)) - 1]
        return None
    if name in ("全国", "全国計") or is_total(name):
        return TOTAL_REGION
    return name if name in PREFECTURES else None


def year_from(code: str | None, label: str) -> int | None:
    for s in (norm(code or ""), norm(label)):
        m = re.match(r"^((19|20)\d{2})", s)
        if m:
            return int(m.group(1))
    s = norm(label)
    era = {"令和": 2018, "平成": 1988, "昭和": 1925}
    m = re.match(r"^(令和|平成|昭和)(元|\d+)年", s)
    if m:
        n = 1 if m.group(2) == "元" else int(m.group(2))
        return era[m.group(1)] + n
    return None


def convert(path: Path, *, dataset_id: str, population: str, fixes: dict[str, str],
            year: int | None = None, survey: str | None = None, title: str | None = None,
            table_no: str | None = None, url: str | None = None,
            log=print) -> dict:
    rows = read_rows(path)
    h = find_header(rows)
    meta = read_meta(rows, h)
    dims, value_idx, unit_idx, note_idx = build_columns(rows[h])
    body = [r for r in rows[h + 1:] if any(c.strip() for c in r)]
    if not body:
        raise ConvertError("データ行がありません")

    by_kind: dict[str, list[dict]] = {}
    for d in dims:
        by_kind.setdefault(d["kind"], []).append(d)
    if "income" not in by_kind:
        raise ConvertError(
            "所得（年間収入）の列が見つかりません。列名: " + ", ".join(d["name"] for d in dims))
    for k in ("region", "sex", "age", "time", "income", "tab"):
        if len(by_kind.get(k, [])) > 1:
            raise ConvertError(f"同じ種類の列が複数あります: {[d['name'] for d in by_kind[k]]}")

    def cell(row, idx):
        return row[idx] if idx is not None and idx < len(row) else ""

    def label_of(row, d):
        return norm(cell(row, d["label"]))

    # 値が1種類でない「その他」「表章項目」の列は --fix で固定する必要がある
    filters: list[tuple[dict, str]] = []
    for d in by_kind.get("other", []) + by_kind.get("tab", []):
        values = list(dict.fromkeys(label_of(r, d) for r in body))
        if d["name"] in fixes:
            want = norm(fixes[d["name"]])
            if want not in values:
                raise ConvertError(f"列「{d['name']}」に値「{want}」がありません。候補: {values}")
            filters.append((d, want))
            continue
        if len(values) > 1:
            raise ConvertError(
                f"列「{d['name']}」に複数の値があります。--fix \"{d['name']}=値\" で1つ選んでください。候補: {values}")
        if d["kind"] == "tab" and re.search(r"割合|比率|誤差|%|構成比|平均", values[0]):
            raise ConvertError(f"表章項目が人数ではありません: {values[0]}")
    for name in fixes:
        if not any(d["name"] == name for d in dims):
            raise ConvertError(f"--fix で指定した列「{name}」がありません。列名: {[d['name'] for d in dims]}")
    body = [r for r in body if all(label_of(r, d) == v for d, v in filters)]

    inc = by_kind["income"][0]
    region_d = (by_kind.get("region") or [None])[0]
    sex_d = (by_kind.get("sex") or [None])[0]
    age_d = (by_kind.get("age") or [None])[0]
    time_d = (by_kind.get("time") or [None])[0]
    status_ds = by_kind.get("status", [])

    # 所得階級の区間を決める
    income_labels = list(dict.fromkeys(label_of(r, inc) for r in body))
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
    total_income_labels = [lab for lab in skipped_income if is_total(lab)]
    log(f"所得階級（{len(atoms)}区分）: " + ", ".join(strip_code_prefix(a) for a in atoms))
    if skipped_income:
        log("分布から除外したラベル: " + ", ".join(skipped_income))
    nested = [lab for lab in intervals if lab not in atoms]
    if nested:
        log("小計として除外したラベル: " + ", ".join(nested))
    atom_pos = {lab: i for i, lab in enumerate(atoms)}

    # 単位
    units = list(dict.fromkeys(norm(cell(r, unit_idx)) for r in body)) if unit_idx is not None else []
    units = [u for u in units if u]
    if len(units) > 1:
        raise ConvertError(f"単位が複数あります: {units}")
    unit = units[0] if units else "人"
    multiplier = {"人": 1, "千人": 1000, "万人": 10000, "百人": 100}.get(unit, 1)

    cells: dict[str, list[float | None]] = {}
    totals: dict[str, float | None] = {}
    seen: set[tuple] = set()
    years: set[int] = set()
    dropped_regions: set[str] = set()
    dim_order: dict[str, dict[str, None]] = {"region": {}, "sex": {}, "age": {}, "status": {}}

    for r in body:
        if region_d is not None:
            region = region_ok(cell(r, region_d["code"]) if region_d["code"] is not None else None,
                               label_of(r, region_d))
            if region is None:
                dropped_regions.add(label_of(r, region_d))
                continue
        else:
            region = TOTAL_REGION
        sex = TOTAL_SEX if sex_d is None or is_total(label_of(r, sex_d)) else strip_code_prefix(label_of(r, sex_d))
        age = TOTAL_AGE if age_d is None or is_total(label_of(r, age_d)) else strip_code_prefix(label_of(r, age_d))
        parts = [strip_code_prefix(label_of(r, d)) for d in status_ds if not is_total(label_of(r, d))]
        status = "・".join(parts) if parts else population
        y = None
        if time_d is not None:
            y = year_from(cell(r, time_d["code"]) if time_d["code"] is not None else None, label_of(r, time_d))
            if y is None:
                raise ConvertError(f"時間軸から年を読み取れません: {label_of(r, time_d)}")
            years.add(y)
        inc_label = label_of(r, inc)
        key_tuple = (region, sex, age, status, inc_label, y)
        if key_tuple in seen:
            raise ConvertError(
                "同じ組み合わせの行が重複しています（固定していない列がある可能性があります）: "
                + " / ".join(str(x) for x in key_tuple if x is not None))
        seen.add(key_tuple)

        value = parse_value(cell(r, value_idx), cell(r, note_idx))
        key = "|".join((region, sex, age, status))
        for k, v in (("region", region), ("sex", sex), ("age", age), ("status", status)):
            dim_order[k].setdefault(v, None)
        if inc_label in atom_pos:
            arr = cells.setdefault(key, [None] * len(atoms))
            arr[atom_pos[inc_label]] = value
        elif inc_label in total_income_labels:
            totals[key] = value

    if len(years) > 1:
        raise ConvertError(f"複数の年が含まれています: {sorted(years)}。1つの年だけでダウンロードしてください。")
    if years:
        found_year = years.pop()
        if year is not None and year != found_year:
            raise ConvertError(f"--year {year} とファイル内の年 {found_year} が一致しません")
        year = found_year
    if year is None:
        raise ConvertError("調査年が分かりません。--year で指定してください。")
    if dropped_regions:
        log("全国・都道府県以外として除外した地域: " + ", ".join(sorted(dropped_regions)))

    # 総数との検算（階級の合計 ≦ 総数。差は収入なし・不詳など）
    mismatch = 0
    for key, arr in cells.items():
        t = totals.get(key)
        if t is None or any(v is None for v in arr):
            continue
        s = sum(arr)
        if s > t * 1.01 + 1:
            mismatch += 1
    if mismatch:
        log(f"警告: {mismatch} 個の組み合わせで階級の合計が総数を超えています。小計行が混ざっていないか確認してください。")

    # 全階級が欠損の組み合わせは捨てる
    cells = {k: [fmt(v) if v is not None else None for v in arr]
             for k, arr in cells.items() if any(v is not None for v in arr)}

    brackets = []
    for lab in atoms:
        lo, hi = intervals[lab]
        brackets.append({"label": strip_code_prefix(lab), "lo": fmt(lo), "hi": fmt(hi) if hi is not None else None})

    return {
        "id": dataset_id,
        "survey": survey or meta.get("統計名") or meta.get("提供統計名") or "",
        "title": title or meta.get("表題") or "",
        "tableNo": table_no or meta.get("表番号") or "",
        "year": year,
        "population": population,
        "unit": unit,
        "multiplier": multiplier,
        "url": url or "",
        "sourceFile": path.name,
        "converted": date.today().isoformat(),
        "dims": {k: list(v) for k, v in dim_order.items()},
        "brackets": brackets,
        "cells": cells,
    }


def update_manifest(out_dir: Path, ds: dict) -> None:
    mpath = out_dir / "manifest.json"
    manifest = {"datasets": []}
    if mpath.exists():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    entry = {k: ds[k] for k in ("id", "survey", "title", "tableNo", "year", "population", "unit", "url")}
    entry["file"] = f"{ds['id']}.json"
    manifest["datasets"] = [d for d in manifest["datasets"] if d["id"] != ds["id"]] + [entry]
    manifest["datasets"].sort(key=lambda d: (-d["year"], d["id"]))
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="e-Stat の CSV（列指向）を年収分布アプリ用 JSON に変換する")
    p.add_argument("csv", type=Path, help="e-Stat からダウンロードした CSV ファイル")
    p.add_argument("--id", required=True, help="データセットID（英数字とハイフン。例: shugyo2022-pref）")
    p.add_argument("--population", default="有業者",
                   help="対象者の名前。従業上の地位の列が無い・総数のときに使う（例: 有業者, 雇用者）")
    p.add_argument("--fix", action="append", default=[], metavar="列名=値",
                   help="複数の値を持つ列を1つの値に固定する（複数指定可）")
    p.add_argument("--year", type=int, help="調査年（ファイルに時間軸が無い場合のみ必要）")
    p.add_argument("--survey", help="統計名（省略時はファイルのメタ情報から取得）")
    p.add_argument("--title", help="表題（省略時はファイルのメタ情報から取得）")
    p.add_argument("--table-no", help="表番号")
    p.add_argument("--url", help="出典URL（e-Stat の表のページ）")
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "public" / "data",
                   help="出力先ディレクトリ（既定: public/data）")
    a = p.parse_args(argv)

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", a.id):
        p.error("--id は英数字・ハイフン・アンダースコアで指定してください")
    fixes = {}
    for f in a.fix:
        if "=" not in f:
            p.error(f"--fix の形式が不正です: {f}")
        k, v = f.split("=", 1)
        fixes[norm(k)] = v
    try:
        ds = convert(a.csv, dataset_id=a.id, population=a.population, fixes=fixes, year=a.year,
                     survey=a.survey, title=a.title, table_no=a.table_no, url=a.url)
    except ConvertError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"{ds['id']}.json").write_text(
        json.dumps(ds, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    update_manifest(a.out, ds)
    print(f"{a.out / (ds['id'] + '.json')} を出力しました（{ds['year']}年, 組み合わせ {len(ds['cells'])} 件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
