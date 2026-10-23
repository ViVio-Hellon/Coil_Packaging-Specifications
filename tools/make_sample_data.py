"""開発・テスト用サンプル（data/sample/coil_master_sample.tsv）を作る。

内容は「VBA 画面のスクリーンショットに写っている行」を再構成したものと、
検証用に追加した架空の行。実データではない（本番は Access から読む）。
形式は read_access_table.vbs の出力と同じ（ただし UTF-8）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "sample" / "coil_master_sample.tsv"

FIELDS = ["ID", "納入先名", "用途名", "外装形態区分名", "包装仕様書№", "指導書ﾒｯｾｰｼﾞ1", "指導書ﾒｯｾｰｼﾞ2",
          "外装形態1", "外装形態2", "外装形態3", "外装形態4", "内装形態1", "内装形態2", "内装形態3", "内装形態4",
          "内装単位1", "修正履歴", "作成日付", "更新日付"]
# ADO 型: 3=adInteger 202=adVarWChar 203=adLongVarWChar 7=adDate
TYPES = [3] + [202] * 15 + [203, 7, 7]
N = None


def row(i, nyu, yoto, kubun, no, s1=N, s2=N, g=(N, N, N, N), n=(N, N, N, N), unit=N, rireki=N,
        created="2021/04/01 9:00:00", updated=N):
    return [str(i), nyu, yoto, kubun, no, s1, s2, *g, *n, unit, rireki, created, updated or created]


# DB 上の並び（わざと納入先名順ではない。KAGA ELECTRIC の 2 行は DB 順を保つことの確認用）
ROWS = [
    row(19, "ﾁﾕｳｺﾞｸ", "ｹﾞﾝｻﾞｲ", "輸出", "7C0103", "日軽上海向け輸出梱包", N,
        ("中国向け熱処理梱包", "EXPSﾊﾟﾚｯﾄ:", "側面ﾊｰﾄﾞﾎﾞｰﾄﾞ巻き付け", "外装紙+ﾎﾟﾘｼｰﾄ"),
        ("結束材:PETﾊﾞﾝﾄﾞ", N, N, N), "一括", "2022/6/16担当 新規登録",
        "2022/06/16 16:38:21", "2022/06/16 16:38:21"),
    row(10, "RUSSIA", "ｼﾞｸｳｹｳﾗ", "簡易輸出", "7C1167", "ロシア向け", "防錆紙使用",
        ("木枠", "ﾊﾟﾚｯﾄ", N, N), ("ｽﾘｰﾌﾞ", N, N, N), "1ｺｲﾙ"),
    row(4, "KAGA ELECTRIC", "ﾃﾞﾝﾁｶﾞｲﾁｭｳ", "簡易輸出", "7C1210", N, "電池外注品",
        ("ｽｷｯﾄﾞ", N, N, N), ("PEｼｰﾄ", "乾燥剤", N, N), "1ｺｲﾙ"),
    row(1, "EVERWIN", "ｺｳｷｮｳﾄﾞｷｮｳﾀｲ", "ｽｷｯﾄﾞ", "2C1225", "台湾向け", N, ("ｽｷｯﾄﾞ", N, N, N)),
    row(16, "ﾆｯﾃﾂﾌﾞｯｻﾝﾒﾀﾙｽﾞ(ｶ", "ﾌｨﾝ", N, "2C0106", "国内標準", N, ("ﾊﾟﾚｯﾄ", N, N, N),
        ("ｽﾘｰﾌﾞ", N, N, N), "一括", "20211118 新規\n2022.1.5 改訂"),
    row(5, "KAGA ELECTRIC", "ｶｶﾞｲﾝﾌﾚｰﾀｰ", "簡易輸出", "7C1211"),
    row(2, "FOXCONN", "ｺｳｷｮｳﾄﾞｷｮｳﾀｲ", "ｽｷｯﾄﾞ", "2C1301"),
    row(17, "ﾁﾕｳｺﾞｸ", "ﾊｸ", "輸出", "8C0103", "日軽上海向け", "箔用", ("木箱", N, N, N), (N, N, N, N), "1ｺｲﾙ"),
    row(3, "IRAN", "ﾌﾞﾚｲｽﾞﾁｭｰﾌﾞ", "簡易輸出", "7C1201"),
    row(6, "KDL DALIAN", N, "簡易輸出", "7C1220"),
    row(7, "KOREA", N, "簡易輸出", "7C1230"),
    row(8, "MALAYSIA", "ﾌﾞﾚｲｽﾞﾁｭｰﾌﾞ", "簡易輸出", "7C1240"),
    row(9, "PENA", "ﾃﾞﾝﾁPENA", "簡易輸出", "7C1250"),
    row(11, "ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ", "ｻｲﾃﾞｨﾝｸﾞ", N, "2C1310"),
    row(12, "ｱｻﾀﾞｷﾝｿﾞｸｺｳｷﾞｮｳ(ｶ", "ﾃﾞﾝﾁｱｻﾀﾞ", N, "2C1320"),
    row(13, "ｱﾍﾞﾃﾞﾝｷﾌﾞﾋﾝｺｳｷﾞｮｳ(ｶ", "ｺﾝﾃﾞﾝｻｰｷｬｯﾌﾟ", N, "2C1330"),
    row(14, "ｱﾒﾘｶｶﾞｯｼｭｳｺｸ", "ﾎﾘｿﾞﾝﾀﾙﾎｰﾄ", "簡易輸出", "7C1340"),
    row(15, "ｱﾗｷｺｳｷﾞｮｳ(ｶ", "ｱﾗｷﾔｸｮｳｷｬｯﾌﾟ", N, "2C1350"),
    row(18, "ｶ)ｻﾝｷｮｳ", "ｻｯｼ", N, "2C0102"),
    row(20, "ﾀｲﾜﾝ ｾｷｸﾞﾁ", "ﾌｨﾝ", "輸出", "7C1124"),
    row(21, "ｲｼｶﾜｶﾞｽｹｯﾄ(ｶ", "ｶﾞｽｹｯﾄ", N, "2C1227"),
    row(22, "ｶ)ｴﾇﾃｲｰｼｰ", "ﾌｨﾝ", N, "2C1157"),
    row(23, "ｻﾝﾃﾞﾝ(ｶ", "ﾌｨﾝ", N, "2C1116"),
    row(24, "ﾀﾆｸﾞﾁｷﾝｿﾞｸｺｳｷﾞｮｳ(ｶ", "ﾌｨﾝ", N, "1C1276"),
    row(25, "ﾄｳｵｳｱﾙﾐ ﾔｵｾｲｿﾞｳｼｮ", "ﾌｨﾝ", N, "1C1244"),
    row(26, "ｶ)ﾄｳｼﾊﾞ ﾐｴｺｳｼﾞｮｳ", "ﾌｨﾝ", N, "2C1205"),
    row(27, "ﾄｳｷｮｳﾁｴｰﾀｰｾｲｿﾞｳ(ｶ", "ﾌｨﾝ", N, "2C1216"),
    row(28, "ﾆｯｻﾝｼﾞﾄﾞｳｼｬ(ｶ ﾖｺﾊﾏｺｳｼﾞ", "ﾌｨﾝ", N, "2C1217"),
    # --- 以下は検証用の架空データ ---
    row(29, "ﾆｯﾃﾂﾌﾞｯｻﾝﾒﾀﾙｽﾞ(ｶ", "ﾌｨﾝ(2)", N, "2C0106", N, N, ("同一№の2件目", N, N, N)),
    row(30, "ﾔﾏﾄｺｳｷﾞｮｳ(ｶ", "ﾌｨﾝ", N, " 2C1169 ", "前後に空白のある№", N),
    row(31, "ﾜｶﾊﾞｾｲｻｸｼｮ", "ﾌｨﾝ", N, "2c0001", "小文字の№", N),
    row(32, "ﾐﾄﾞﾘｺｳｷﾞｮｳ(ｶ", "ﾌｨﾝ", N, "２Ｃ１００５", "全角の№", N),
    row(33, "ｷﾀｶﾞﾜｺｳｷﾞｮｳ(ｶ", "ｺｲﾙ", "国内", N, N, N),
]


def esc(v):
    if v is None:
        return "\\N"
    return (v.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n"))


def main() -> int:
    lines = ["#COILMASTER-DUMP\t1",
             "#NOTE\t開発・テスト用サンプル（スクリーンショットからの再構成＋架空データ。実データではない）",
             "#FIELDS\t" + "\t".join(FIELDS),
             "#TYPES\t" + "\t".join(str(t) for t in TYPES),
             "#COUNT\t%d" % len(ROWS)]
    for r in ROWS:
        assert len(r) == len(FIELDS), r
        lines.append("R\t" + "\t".join(esc(v) for v in r))
    lines.append("#END")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", OUT, len(ROWS), "rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
