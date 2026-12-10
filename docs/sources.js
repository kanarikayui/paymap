// 統計ごとの説明と表示設定。
// 変換スクリプトの --source に対応する。データに無い統計は画面に出ない。

// 出典表記の部品。画面には「出典: {機関}「{統計名}」（{入手先}、{URL}）を加工して作成。」と表示する。
const ESTAT = "政府統計の総合窓口（e-Stat）";

export const SOURCES = {
  shugyo: {
    name: "就業構造基本調査",
    org: "総務省統計局",
    cycle: "5年ごと",
    yearSuffix: "調査",
    target: "15歳以上で、ふだん収入を得る仕事をしている人（有業者）。自営業者・役員・非正規の人も含む。",
    income: "主な仕事からの年間収入・収益（税込み）。調査日の前1年間。副業・年金・資産収入は含まない。自営業者は売上ではなく収益。",
    notes: [
      "都道府県・性別・年齢・就業の形態で絞り込める唯一の統計です。",
      "2017年以前の非正規の職員・従業員（パート・アルバイトなど）は、所得階級が「500万円以上」までにまとめられています。",
    ],
    credit: { org: "総務省", via: ESTAT },
    dimNames: { region: "都道府県", sex: "性別", age: "年齢", status: "就業の形態" },
    statusDefault: [/^雇用者/, /^正規/],
    smallPopulation: 100000,
  },
  minkan: {
    name: "民間給与実態統計調査",
    org: "国税庁",
    cycle: "毎年",
    yearSuffix: "分",
    target: "民間の事業所に勤める給与所得者。公務員や自営業者は含まない。",
    income: "1年間に支払われた給与・手当・賞与の合計（税込み、給与所得控除前）。",
    notes: [
      "所得階級は「100万円超200万円以下」のように上限を含む区切りです。",
      "表によって、1年を通じて勤務した人だけを対象にしている場合があります。使用データの表題を確認してください。",
      "2014年分以降は新たな復元推計手法による結果表、2013年分以前は従来の結果表です。推計方法が異なるため、年をまたいで比べるときは注意してください。",
      "2006年分以前は業種の分類が異なり、男女別の値はありません。",
    ],
    credit: { org: "国税庁", via: "国税庁ホームページ" },
    dimNames: { sex: "性別", age: "年齢", status: "雇用形態" },
    statusDefault: [/^給与所得者/, /^正規/],
    smallPopulation: 100000,
  },
  roudou: {
    name: "労働力調査（詳細集計）",
    org: "総務省統計局",
    cycle: "毎年（年平均）",
    yearSuffix: "平均",
    target: "役員を除く雇用者。",
    income: "仕事からの年間収入（税込み、過去1年間）。",
    notes: [
      "人数は万人単位で公表されているため、人数の少ない階級は丸めによる誤差が大きくなります。",
      "2011年は東日本大震災の影響で補完推計による参考値しかないため、収録していません。",
      "2012年以前は「契約社員・嘱託」が1つの区分です。",
    ],
    credit: { org: "総務省", via: ESTAT },
    dimNames: { sex: "性別", age: "年齢", status: "雇用形態" },
    statusDefault: [/^役員を除く雇用者/, /^雇用者/],
    smallPopulation: 1000000,
  },
  other: {
    name: "その他の統計",
    org: "",
    cycle: "",
    yearSuffix: "",
    target: "",
    income: "",
    notes: [],
    credit: { org: "", via: "" },
    dimNames: {},
    statusDefault: [],
    smallPopulation: 100000,
  },
};

export function sourceInfo(key) {
  return SOURCES[key] || { ...SOURCES.other, name: key };
}
