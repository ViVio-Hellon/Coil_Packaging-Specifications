"""VBA の実行結果（基準データ）と Python 実装を照合する。

Web 版は VBA の良い点を残しつつ改善しているため、照合では「VBA 互換モード」
（検索は納入先名のみ・行対応そのまま・重複削除は 1～88 列・StrConv 経由の半角化）で
核となるロジック（並び順・右一覧・詳細・削除条件・日付整形・文字列比較）が VBA と一致するかを確かめる。

  python tools/verify_against_vba.py <基準データのフォルダー> [--report ファイル] [--show 20]

基準データは tools/vba/modMigrationVerify.bas の ExportGoldenAll（または
ExportGoldenFromActiveSheet）で作成する。ラインPC（Windows・Access あり）で実行すること。

照合する内容
  文字列関数 : StrComp / InStr（vbTextCompare）/ Dictionary(TextCompare) / StrConv(vbNarrow) / Trim
  整備マクロ : SuperCleanColumn93 の変換結果、DeleteRowsWithMultipleConditions の結果シート
  画面       : LB1 の並び順、LB2、全行の詳細表示、検索（FilterLB1）、検索後の行選択
終了コード: 0=すべて一致 1=不一致あり 2=実行できない
"""
import sys

sys.dont_write_bytecode = True

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app_core.bootstrap import setup_pycache  # noqa: E402

setup_pycache(ROOT)

import argparse  # noqa: E402
import logging  # noqa: E402
import time  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from typing import Callable, Dict, List, Optional, Sequence, Tuple  # noqa: E402

from app.services.coilmaster_service import CoilMasterForm  # noqa: E402
from app.services.sheet_cleaning_service import (Worksheet, clean_revision_text,  # noqa: E402
                                                 delete_rows_with_multiple_conditions, super_clean_column93)
from app.services.vba_compat import (DICT_MODES, INSTR_MODES, STRCONV_MODES, TextEngine, VbaDictionary,  # noqa: E402
                                     create_engine)

Row = List[Optional[str]]


# ---------------------------------------------------------------------------- 読込
def unescape(token: str) -> Optional[str]:
    if token == "\\N":
        return None
    if token == "\\#ERR":
        return "#ERR"
    if "\\" not in token:
        return token
    out = []
    i = 0
    while i < len(token):
        ch = token[i]
        if ch == "\\" and i + 1 < len(token):
            out.append({"\\": "\\", "t": "\t", "r": "\r", "n": "\n", "0": "\x00"}.get(token[i + 1], "\\" + token[i + 1]))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def read_golden(path: Path) -> Optional[List[Row]]:
    if not path.is_file():
        return None
    raw = path.read_bytes()
    text = raw.decode("utf-16", "surrogatepass") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    rows = []
    for line in text.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]
        if line == "":
            continue
        rows.append([unescape(t) for t in line.split("\t")])
    return rows


def s(v: Optional[str]) -> str:
    return "" if v is None else v


def show(v: Optional[str]) -> str:
    if v is None:
        return "Null"
    text = repr(v)
    return text if len(text) <= 60 else text[:57] + "…'"


# ---------------------------------------------------------------------------- 結果
@dataclass
class Check:
    name: str
    total: int = 0
    ok: int = 0
    samples: List[str] = field(default_factory=list)
    info: bool = False      # 不一致でも失敗扱いにしない（情報）
    skipped: str = ""

    def add(self, good: bool, detail: Callable[[], str], limit: int) -> None:
        self.total += 1
        if good:
            self.ok += 1
        elif len(self.samples) < limit:
            self.samples.append(detail())

    @property
    def passed(self) -> bool:
        return self.skipped != "" or self.info or self.ok == self.total


@dataclass
class Report:
    golden: Path
    checks: List[Check] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    recommend: List[str] = field(default_factory=list)

    def new(self, name: str, info: bool = False) -> Check:
        c = Check(name, info=info)
        self.checks.append(c)
        return c

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def render(self) -> str:
        lines = ["=" * 72, "移植検証レポート（VBA の実行結果 ⇔ Python）", "=" * 72,
                 "基準データ: %s" % self.golden, "照合日時  : %s" % time.strftime("%Y/%m/%d %H:%M:%S")]
        lines += ["  " + n for n in self.notes]
        lines.append("")
        for c in self.checks:
            if c.skipped:
                mark = "[--]"
                summary = "対象外: " + c.skipped
            else:
                mark = "[OK]" if c.ok == c.total else ("[情報]" if c.info else "[NG]")
                summary = "%d / %d 一致" % (c.ok, c.total)
            lines.append("%s %-34s %s" % (mark, c.name, summary))
            for smp in c.samples:
                lines.append("       - " + smp)
        lines.append("")
        if self.recommend:
            lines.append("推奨設定（config/vba_compat.json などをこの値にすると VBA との一致が増えます）")
            lines += ["  " + r for r in self.recommend]
            lines.append("")
        lines.append("総合判定: %s" % ("すべて一致" if self.passed else "不一致あり（上の NG を確認してください）"))
        return "\n".join(lines)


def utf16_cmp(a: str, b: str) -> int:
    ua = a.encode("utf-16-be", "surrogatepass")
    ub = b.encode("utf-16-be", "surrogatepass")
    return (ua > ub) - (ua < ub)


# ---------------------------------------------------------------------------- 文字列関数
def check_functions(gdir: Path, rep: Report, make_engine: Callable[..., TextEngine], current: Dict[str, str],
                    limit: int) -> None:
    rows = read_golden(gdir / "compare.tsv")
    if rows is None:
        rep.new("StrComp/InStr/Dictionary").skipped = "compare.tsv がありません"
        return
    base = make_engine()
    c_cmp = rep.new("StrComp(vbTextCompare)")
    c_bin = rep.new("StrComp(vbBinaryCompare)")
    dict_checks = {m: rep.new("Dictionary(TextCompare).Exists [%s]" % m, info=(m != current["dict_mode"]))
                   for m in DICT_MODES}
    dict_engines = {m: make_engine(dict_mode=m) for m in DICT_MODES}
    instr_checks = {m: rep.new("InStr(vbTextCompare) [%s]" % m, info=(m != current["instr_mode"])) for m in INSTR_MODES}
    engines = {m: make_engine(instr_mode=m) for m in INSTR_MODES}
    for r in rows:
        a, b = s(r[0]), s(r[1])
        want_cmp, want_instr, want_bin, want_dict = int(r[2]), int(r[3]), int(r[4]), r[5] == "1"
        got = base.compare(a, b)
        c_cmp.add(got == want_cmp, lambda: "%s vs %s: VBA=%d Python=%d" % (show(a), show(b), want_cmp, got), limit)
        gb = utf16_cmp(a, b)
        c_bin.add(gb == want_bin, lambda: "%s vs %s: VBA=%d Python=%d" % (show(a), show(b), want_bin, gb), limit)
        for m, de in dict_engines.items():
            d = VbaDictionary(de)
            d.set(a, 1)
            gd = d.exists(b)
            dict_checks[m].add(gd == want_dict,
                               lambda: "%s / %s: VBA=%s Python=%s" % (show(a), show(b), want_dict, gd), limit)
        for m, e in engines.items():
            gi = e.instr(a, b)
            instr_checks[m].add(gi == want_instr,
                                lambda: "InStr(%s, %s): VBA=%d Python=%d" % (show(a), show(b), want_instr, gi), limit)
    best = max(INSTR_MODES, key=lambda m: instr_checks[m].ok)
    if instr_checks[best].ok > instr_checks[current["instr_mode"]].ok:
        rep.recommend.append('vba_compat.json: "instr_mode": "%s"' % best)
    best = max(DICT_MODES, key=lambda m: dict_checks[m].ok)
    if dict_checks[best].ok > dict_checks[current["dict_mode"]].ok:
        rep.recommend.append('vba_compat.json: "dict_mode": "%s"（項目名の照合）' % best)

    rows = read_golden(gdir / "strconv_trim.tsv")
    if rows is None:
        return
    conv = {m: rep.new("StrConv(vbNarrow) [%s]" % m, info=(m != current["strconv_mode"])) for m in STRCONV_MODES}
    conv_engines = {m: make_engine(strconv_mode=m) for m in STRCONV_MODES}
    trims = {" ": "半角空白のみ", " \u3000": "半角＋全角空白"}
    trim_checks = {k: rep.new("Trim [%s]" % v, info=(k != current["trim_chars"])) for k, v in trims.items()}
    for r in rows:
        a, want_conv, want_trim = s(r[0]), s(r[1]), s(r[2])
        for m, e in conv_engines.items():
            got = e.strconv_narrow(a)
            conv[m].add(got == want_conv, lambda: "%s: VBA=%s Python=%s" % (show(a), show(want_conv), show(got)), limit)
        for chars, chk in trim_checks.items():
            got = a.strip(chars)
            chk.add(got == want_trim, lambda: "%s: VBA=%s Python=%s" % (show(a), show(want_trim), show(got)), limit)
    best = max(STRCONV_MODES, key=lambda m: conv[m].ok)
    if conv[best].ok > conv[current["strconv_mode"]].ok:
        rep.recommend.append('vba_compat.json: "strconv_mode": "%s"' % best)
    best_t = max(trims, key=lambda k: trim_checks[k].ok)
    if trim_checks[best_t].ok > trim_checks[current["trim_chars"]].ok:
        rep.recommend.append('vba_compat.json: "trim_chars": "%s"' % best_t.replace("\u3000", "\\u3000"))


# ---------------------------------------------------------------------------- 整備マクロ
def sheet_from_dump(rows: List[Row]) -> Worksheet:
    return Worksheet([[s(v) for v in r[1:]] for r in rows])


def normalized(ws: Worksheet) -> List[List[str]]:
    return ws.trimmed_rows()


def compare_sheets(chk: Check, got: Worksheet, want: Worksheet, limit: int) -> None:
    g, w = normalized(got), normalized(want)
    n = max(len(g), len(w))
    for r in range(n):
        gr = g[r] if r < len(g) else []
        wr = w[r] if r < len(w) else []
        width = max(len(gr), len(wr))
        gr = gr + [""] * (width - len(gr))
        wr = wr + [""] * (width - len(wr))
        diffs = [(c + 1, wr[c], gr[c]) for c in range(width) if gr[c] != wr[c]]
        chk.add(not diffs, lambda: "%d 行目: " % (r + 1) + "; ".join(
            "%d列 VBA=%s Python=%s" % (c, show(x), show(y)) for c, x, y in diffs[:3]), limit)


def check_cleaning(gdir: Path, rep: Report, engine: TextEngine, dup_mode: str, limit: int) -> None:
    """整備マクロの核となる判定を VBA 互換モードで照合する（本番の既定は改善版）。"""
    rows = read_golden(gdir / "clean93.tsv")
    chk = rep.new("SuperCleanColumn93（1セル変換）")
    if rows is None:
        chk.skipped = "clean93.tsv がありません"
    else:
        for r in rows:
            src, want = s(r[0]), s(r[1])
            got = clean_revision_text(src, engine, "vba") if src != "" else ""
            chk.add(got == want, lambda: "%s: VBA=%s Python=%s" % (show(src), show(want), show(got)), limit)

    rin, rout = read_golden(gdir / "deleterows_in.tsv"), read_golden(gdir / "deleterows_out.tsv")
    chk = rep.new("DeleteRowsWithMultipleConditions")
    if rin is None or rout is None:
        chk.skipped = "deleterows_in/out.tsv がありません"
    else:
        ws = sheet_from_dump(rin)
        delete_rows_with_multiple_conditions(ws, engine, dup_mode, "excel_range")
        compare_sheets(chk, ws, sheet_from_dump(rout), limit)

    sin = read_golden(gdir / "sheet_in.tsv")
    if sin is not None:
        after, out = read_golden(gdir / "sheet_after_delete.tsv"), read_golden(gdir / "sheet_out.tsv")
        ws = sheet_from_dump(sin)
        delete_rows_with_multiple_conditions(ws, engine, dup_mode, "excel_range")
        compare_sheets(rep.new("実データ: 条件削除・重複削除"), ws, sheet_from_dump(after or []), limit)
        super_clean_column93(ws, engine, "vba")
        chk = rep.new("実データ: 93列目の整形")
        compare_sheets(chk, ws, sheet_from_dump(out or []), limit)
        rep.notes.append("実データの 93 列目は Excel が日付に自動変換して書き戻すため、"
                         "「2021/1/5」と「2021/01/05」のような表記差は Excel 側の型変換です（改善点と確認事項 D）")


# ---------------------------------------------------------------------------- 画面
def greedy_map(rows: Sequence[Tuple[str, ...]], initial: Sequence[Tuple[str, ...]]) -> List[str]:
    out = []
    p = 0
    for key in rows:
        while p < len(initial) and initial[p] != key:
            p += 1
        if p >= len(initial):
            out.append("?")
        else:
            out.append(str(p))
            p += 1
    return out


def check_form(gdir: Path, rep: Report, settings, reader, make_engine: Callable[..., TextEngine],
               current: Dict[str, str], limit: int) -> None:
    lb1_rows = read_golden(gdir / "lb1_initial.tsv")
    if lb1_rows is None:
        rep.new("coilmaster 画面").skipped = "lb1_initial.tsv がありません（ExportFormGolden が失敗した可能性。errors.tsv を確認）"
        return
    log = logging.getLogger("verify")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    # VBA と同じ条件で比較する（行対応はそのまま・検索は納入先名だけ）。本番画面は改善版の設定で動く
    settings.lb1_index_mode = "vba_raw_index"
    settings.search_fields = ["納入先名"]
    engine = make_engine()
    form = CoilMasterForm(settings, reader, engine, log)
    form.initialize()
    for m in form.messages:
        rep.notes.append("Python 側の初期化メッセージ: %s %s" % (m.title, m.text))
    if form.lb1 is None:
        rep.new("coilmaster 画面").skipped = "Python 側でデータを読み込めませんでした"
        return
    py_lb1 = [tuple(r.columns[:3]) for r in form.lb1]   # VBA の LB1 は 3 列（Web 版は№も表示）
    vba_lb1 = [tuple(s(v) for v in r[1:4]) for r in lb1_rows]
    if len(py_lb1) != len(vba_lb1):
        rep.notes.append("件数が違います（VBA=%d, Python=%d）。基準データ作成後に Access が更新された可能性があります"
                         % (len(vba_lb1), len(py_lb1)))

    chk = rep.new("LB1 並び順（納入先名ソート）")
    for i in range(max(len(py_lb1), len(vba_lb1))):
        g = py_lb1[i] if i < len(py_lb1) else None
        w = vba_lb1[i] if i < len(vba_lb1) else None
        chk.add(g == w, lambda: "%d 行目: VBA=%s Python=%s" % (i, w, g), limit)

    lb2_rows = read_golden(gdir / "lb2.tsv") or []
    chk = rep.new("LB2（指定 包装仕様書№）")
    py_lb2 = [tuple(r.columns) for r in (form.lb2 or [])]
    vba_lb2 = [tuple(s(v) for v in r[1:3]) for r in lb2_rows]
    for i in range(max(len(py_lb2), len(vba_lb2))):
        g = py_lb2[i] if i < len(py_lb2) else None
        w = vba_lb2[i] if i < len(vba_lb2) else None
        chk.add(g == w, lambda: "%d 行目: VBA=%s Python=%s" % (i, w, g), limit)

    det = read_golden(gdir / "details.tsv") or []
    chk = rep.new("詳細表示（14 項目 × 全行）")
    for r in det:
        lb, idx = s(r[0]), int(s(r[1]))
        want = [s(v) for v in r[2:]]
        if lb == "0":
            got = [""] * 14
        elif lb == "1" and idx < len(form.lb1):
            got = [v for _, _, v in form.detail_values(form.lb1[idx].data_row)]
        elif lb == "2" and form.lb2 is not None and idx < len(form.lb2):
            got = [v for _, _, v in form.detail_values(form.lb2_map[idx])]
        else:
            got = None
        chk.add(got == want, lambda: "LB%s %d 行目: %s" % (lb, idx, _diff_captions(want, got)), limit)

    filt = read_golden(gdir / "filter.tsv") or []
    sel = {s(r[0]): r for r in (read_golden(gdir / "filter_select.tsv") or [])}
    chk = rep.new("検索 FilterLB1（%s）" % current["instr_mode"], info=True)   # Web 版は表記ゆれに強い検索へ改善
    alt_mode = [m for m in INSTR_MODES if m != current["instr_mode"]][0]
    alt_engine = make_engine(instr_mode=alt_mode)
    alt = rep.new("検索 FilterLB1（%s）" % alt_mode, info=True)
    chk_sel = rep.new("検索後に先頭行を選択した時の詳細（VBA 再現モード）")
    bug = rep.new("参考: 検索後の選択で正しい行が出た数", info=True)   # 不一致 = VBA の不具合で別の行を表示
    for r in filt:
        k, kw, want_count = s(r[0]), s(r[1]), int(s(r[2]))
        want_idx = [x for x in s(r[3]).split(",") if x != ""]
        form.filter_lb1(kw)
        got_idx = greedy_map([tuple(x.columns[:3]) for x in form.lb1], py_lb1)
        chk.add(got_idx == want_idx and want_count == len(form.lb1),
                lambda: "kw=%s: VBA=%d件 Python=%d件" % (show(kw), want_count, len(form.lb1)), limit)
        alt_idx = [str(i) for i, row in enumerate(py_lb1) if kw == "" or alt_engine.instr(row[0], kw) > 0]
        alt.add(alt_idx == want_idx, lambda: "kw=%s: VBA=%d件 %s=%d件" % (show(kw), want_count, alt_mode, len(alt_idx)),
                limit)
        if k in sel and form.lb1:
            form.on_list_change("1", 0)
            want = [s(v) for v in sel[k][2:]]
            got = [form.captions[label] for _, label in _labels()]
            chk_sel.add(got == want, lambda: "kw=%s: %s" % (show(kw), _diff_captions(want, got)), limit)
            bug.add(form.lb1[0].data_row == 0,
                    lambda: "kw=%s: 選択した「%s」ではなく先頭行「%s」の内容を表示" % (
                        show(kw), form.lb1[0].columns[0], py_lb1[0][0] if py_lb1 else ""), limit)
    rep.notes.append("検索は Web 版で改善（用途名・№も対象、表記ゆれに強い一致）しているため、VBA との差は[情報]として表示します")


def _labels():
    from app.services.coilmaster_service import DETAIL_ROWS
    return DETAIL_ROWS


def _diff_captions(want, got) -> str:
    if got is None:
        return "Python 側に該当行なし"
    out = []
    for (fld, _), w, g in zip(_labels(), want, got):
        if w != g:
            out.append("%s VBA=%s Python=%s" % (fld, show(w), show(g)))
    return "; ".join(out[:3]) or "列数が違います"


# ---------------------------------------------------------------------------- 実行
def build_reader(settings, work_dir: Path):
    from app.repositories.access_repository import AccessTableReader, DumpFileReader
    log = logging.getLogger("verify.reader")
    log.addHandler(logging.NullHandler())
    if settings.data_source == "dump_file":
        return DumpFileReader(settings.dump_file, log)
    if settings.data_source == "sqlite":
        # VBA（Access を読む）と Python（SQLite を読む）の結果が同じなら、移行したデータも同じと確認できる
        from app.repositories.sqlite_repository import SqliteTableReader
        return SqliteTableReader(settings.sqlite_busy_timeout_sec, settings.sqlite_retries, log,
                                 settings.sqlite_retry_wait_sec)
    return AccessTableReader(work_dir, settings.cscript_paths, settings.cscript_timeout_sec, settings.provider, log)


def run(golden: Path, limit: int = 20, settings=None, compat=None, maint=None, reader=None, work_dir=None) -> Report:
    from app.settings import load_coilmaster_settings, load_maintenance_settings, load_vba_compat_settings
    settings = settings or load_coilmaster_settings()
    compat = compat or load_vba_compat_settings()
    maint = maint or load_maintenance_settings()
    current = {"instr_mode": compat.instr_mode, "strconv_mode": compat.strconv_mode, "trim_chars": compat.trim_chars,
               "dict_mode": compat.dict_mode}

    def make_engine(**kw) -> TextEngine:
        args = dict(current)
        args.update(kw)
        return create_engine(compat.locale, args["instr_mode"], args["strconv_mode"], args["trim_chars"],
                             compat.text_engine, args["dict_mode"])

    rep = Report(golden)
    meta = {s(r[0]): s(r[1]) for r in (read_golden(golden / "meta.tsv") or []) if len(r) >= 2}
    if meta:
        rep.notes.append("基準データ作成: %s / Excel %s / %s" % (meta.get("exported_at"), meta.get("excel_version"),
                                                             meta.get("os")))
    errors = read_golden(golden / "errors.tsv")
    for e in errors or []:
        rep.notes.append("VBA 側のエラー: %s Err=%s %s" % (s(e[0]), s(e[1]), s(e[2]) if len(e) > 2 else ""))
    eng = make_engine()
    rep.notes.append("Python 側の文字列処理: %s" % eng.describe())
    if eng.name != "windows-nls":
        rep.notes.append("※ Windows NLS API を使っていません。照合はラインPC（Windows）で実行してください")
    check_functions(golden, rep, make_engine, current, limit)
    check_cleaning(golden, rep, eng, maint.duplicate_compare, limit)
    if reader is None:
        reader = build_reader(settings, work_dir or (ROOT / "work"))
    check_form(golden, rep, settings, reader, make_engine, current, limit)
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="VBA の実行結果と Python 実装を照合する")
    ap.add_argument("golden", help="基準データのフォルダー（golden_yyyymmdd_hhmmss）")
    ap.add_argument("--report", help="レポートの保存先（省略時はローカル作業フォルダー）")
    ap.add_argument("--show", type=int, default=20, help="不一致の表示件数（各項目）")
    args = ap.parse_args(argv)
    golden = Path(args.golden)
    if not golden.is_dir():
        print("フォルダーが見つかりません: %s" % golden)
        return 2
    from app_core.config import load_app_config
    from app_core.paths import RuntimePaths
    paths = RuntimePaths(load_app_config().app_id).ensure()
    rep = run(golden, args.show, work_dir=paths.work)
    text = rep.render()
    out = Path(args.report) if args.report else paths.work / ("verify_report_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
    out.write_text(text, encoding="utf-8-sig")
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("cp932", "replace").decode("cp932"))
    print("\nレポート: %s" % out)
    return 0 if rep.passed else 1


if __name__ == "__main__":
    sys.exit(main())
