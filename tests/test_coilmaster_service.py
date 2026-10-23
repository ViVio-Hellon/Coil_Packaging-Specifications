"""包装仕様表示の業務ロジックのテスト（VBA の良い点は同じ結果、改善点は改善後の動き）。"""
import unittest

from tests.helpers import (AccessReadError, FakeReader, FakeSettings, capture_logger, engine, null_logger,
                           sample_reader)

from app.services.coilmaster_service import DETAIL_ROWS, URL_LBL, CoilMasterForm, VbaError

# VBA 画面のスクリーンショットに写っている内容（基準）
SCREENSHOT_LB1 = [
    ("EVERWIN", "ｺｳｷｮｳﾄﾞｷｮｳﾀｲ", "ｽｷｯﾄﾞ"),
    ("FOXCONN", "ｺｳｷｮｳﾄﾞｷｮｳﾀｲ", "ｽｷｯﾄﾞ"),
    ("IRAN", "ﾌﾞﾚｲｽﾞﾁｭｰﾌﾞ", "簡易輸出"),
    ("KAGA ELECTRIC", "ﾃﾞﾝﾁｶﾞｲﾁｭｳ", "簡易輸出"),
    ("KAGA ELECTRIC", "ｶｶﾞｲﾝﾌﾚｰﾀｰ", "簡易輸出"),
    ("KDL DALIAN", "", "簡易輸出"),
    ("KOREA", "", "簡易輸出"),
    ("MALAYSIA", "ﾌﾞﾚｲｽﾞﾁｭｰﾌﾞ", "簡易輸出"),
    ("PENA", "ﾃﾞﾝﾁPENA", "簡易輸出"),
    ("RUSSIA", "ｼﾞｸｳｹｳﾗ", "簡易輸出"),
    ("ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ", "ｻｲﾃﾞｨﾝｸﾞ", ""),
    ("ｱｻﾀﾞｷﾝｿﾞｸｺｳｷﾞｮｳ(ｶ", "ﾃﾞﾝﾁｱｻﾀﾞ", ""),
    ("ｱﾍﾞﾃﾞﾝｷﾌﾞﾋﾝｺｳｷﾞｮｳ(ｶ", "ｺﾝﾃﾞﾝｻｰｷｬｯﾌﾟ", ""),
    ("ｱﾒﾘｶｶﾞｯｼｭｳｺｸ", "ﾎﾘｿﾞﾝﾀﾙﾎｰﾄ", "簡易輸出"),
    ("ｱﾗｷｺｳｷﾞｮｳ(ｶ", "ｱﾗｷﾔｸｮｳｷｬｯﾌﾟ", ""),
]
SCREENSHOT_LB2 = [
    ("ﾆｯﾃﾂﾌﾞｯｻﾝﾒﾀﾙｽﾞ(ｶ", "2C0106"), ("ﾁﾕｳｺﾞｸ", "8C0103"), ("ｶ)ｻﾝｷｮｳ", "2C0102"), ("ﾁﾕｳｺﾞｸ", "7C0103"),
    ("RUSSIA", "7C1167"), ("ﾀｲﾜﾝ ｾｷｸﾞﾁ", "7C1124"), ("ｲｼｶﾜｶﾞｽｹｯﾄ(ｶ", "2C1227"), ("ｶ)ｴﾇﾃｲｰｼｰ", "2C1157"),
    ("EVERWIN", "2C1225"), ("ｻﾝﾃﾞﾝ(ｶ", "2C1116"), ("ﾀﾆｸﾞﾁｷﾝｿﾞｸｺｳｷﾞｮｳ(ｶ", "1C1276"),
    ("ﾄｳｵｳｱﾙﾐ ﾔｵｾｲｿﾞｳｼｮ", "1C1244"), ("ｶ)ﾄｳｼﾊﾞ ﾐｴｺｳｼﾞｮｳ", "2C1205"), ("ﾄｳｷｮｳﾁｴｰﾀｰｾｲｿﾞｳ(ｶ", "2C1216"),
    ("ﾆｯｻﾝｼﾞﾄﾞｳｼｬ(ｶ ﾖｺﾊﾏｺｳｼﾞ", "2C1217"),
]
SCREENSHOT_7C0103 = {
    "lbl_v_0": "日軽上海向け輸出梱包", "lbl_v_1": "中国向け熱処理梱包", "lbl_v_2": "EXPSﾊﾟﾚｯﾄ:",
    "lbl_v_3": "側面ﾊｰﾄﾞﾎﾞｰﾄﾞ巻き付け", "lbl_v_4": "外装紙+ﾎﾟﾘｼｰﾄ", "lbl_v_5": "結束材:PETﾊﾞﾝﾄﾞ",
    "lbl_v_6": "", "lbl_v_7": "", "lbl_v_8": "", "lbl_v_9": "一括", "lbl_v_url": "7C0103",
    "lbl_v_11": "2022/6/16担当 新規登録", "lbl_v_12": "2022/06/16 16:38:21", "lbl_v_13": "2022/06/16 16:38:21",
}

FIELDS = ["納入先名", "用途名", "外装形態区分名", "包装仕様書№", "指導書ﾒｯｾｰｼﾞ1", "指導書ﾒｯｾｰｼﾞ2",
          "外装形態1", "外装形態2", "外装形態3", "外装形態4", "内装形態1", "内装形態2", "内装形態3", "内装形態4",
          "内装単位1", "修正履歴", "作成日付", "更新日付"]


def rec(nyu, yoto="", kubun="", no="", s1=None, s2=None, **kw):
    r = [nyu, yoto, kubun, no, s1, s2] + [None] * 12
    for k, v in kw.items():
        r[FIELDS.index(k)] = v
    return r


def make_form(rows=None, fields=FIELDS, filter_nos="7c0103,2c0001", mode="selected_row", error=None, log=None):
    reader = FakeReader(fields, rows if rows is not None else [], error)
    fs = FakeSettings(filter_nos, mode)
    fs.search_fields = ["納入先名", "用途名", "包装仕様書№"]
    form = CoilMasterForm(fs, reader, engine(instr_mode="nls_find"), log or null_logger())
    form.initialize()
    return form


class ScreenshotBaseline(unittest.TestCase):
    """VBA 画面のスクリーンショットと同じ並び・同じ内容になるか（残した良い点）。"""

    def setUp(self):
        self.form = CoilMasterForm(FakeSettings(), sample_reader(), engine(), null_logger())
        self.form.initialize()

    def test_no_messages(self):
        self.assertEqual(self.form.messages, [])

    def test_lb1_order_matches_screenshot(self):
        got = [tuple(r.columns[:3]) for r in self.form.lb1[:len(SCREENSHOT_LB1)]]
        self.assertEqual(got, SCREENSHOT_LB1)

    def test_lb1_shows_no(self):
        self.assertEqual(self.form.lb1[0].columns, ["EVERWIN", "ｺｳｷｮｳﾄﾞｷｮｳﾀｲ", "ｽｷｯﾄﾞ", "2C1225"])

    def test_lb2_matches_screenshot(self):
        got = [tuple(r.columns) for r in self.form.lb2[:len(SCREENSHOT_LB2)]]
        self.assertEqual(got, SCREENSHOT_LB2)

    def test_detail_7c0103_matches_screenshot(self):
        self.assertTrue(self.form.on_list_change("2", 3))
        self.assertEqual(self.form.captions, SCREENSHOT_7C0103)
        self.assertEqual(self.form.summary, {"nyu": "ﾁﾕｳｺﾞｸ", "yoto": "ｹﾞﾝｻﾞｲ", "kubun": "輸出", "no": "7C0103"})

    def test_last_change_wins_between_lists(self):
        f = self.form
        f.on_list_change("1", 10)
        f.on_list_change("2", 3)
        self.assertEqual(f.captions[URL_LBL], "7C0103")
        self.assertFalse(f.on_list_change("1", 10))          # 同じ行の再選択では何もしない
        self.assertEqual(f.captions[URL_LBL], "7C0103")


class LoadAndSort(unittest.TestCase):
    def test_sort_is_stable_and_text_compare(self):
        rows = [rec("kaga", no="1"), rec("ABC", no="2"), rec("KAGA", no="3"), rec(None, no="4"), rec("ｶｶﾞ", no="5")]
        f = make_form(rows)
        self.assertEqual([r.columns[0] for r in f.lb1], ["", "ABC", "kaga", "KAGA", "ｶｶﾞ"])
        self.assertEqual([r.columns[3] for r in f.lb1], ["4", "2", "1", "3", "5"])


class FriendlyErrors(unittest.TestCase):
    """VBA の実行時エラー（Err 13・9 など）の代わりに、分かりやすい案内を出す。"""

    def test_access_error(self):
        err = AccessReadError("CONNECT", -2147467259, "ファイル '\\\\server\\x.accdb' が見つかりません。")
        f = make_form(error=err)
        self.assertEqual(len(f.messages), 1)
        m = f.messages[0]
        self.assertEqual((m.kind, m.title), ("critical", "データを読み込めません"))
        self.assertIn("\\\\server\\share\\test.accdb", m.text)
        self.assertIn("Err=-2147467259", m.text)
        self.assertIn("マスタ整備画面", m.text)
        self.assertFalse(f.state()["load_ok"])
        self.assertEqual(f.lb1, [])

    def test_zero_rows(self):
        f = make_form([])
        self.assertEqual([(m.kind, m.title) for m in f.messages], [("information", "データが 0 件です")])
        f.filter_lb1("a")                                     # エラーにならない
        self.assertEqual(f.lb1, [])

    def test_missing_fields_show_blank(self):
        fields = ["用途名", "外装形態区分名"]
        f = make_form([["b", "x"], ["a", "y"]], fields=fields)
        self.assertEqual(f.messages[0].kind, "exclamation")
        self.assertIn("納入先名、包装仕様書№", f.messages[0].text)
        self.assertEqual([r.columns for r in f.lb1], [["", "b", "x", ""], ["", "a", "y", ""]])
        self.assertEqual(f.lb2, [])
        f.filter_lb1("b")                                     # 用途名で検索できる
        self.assertEqual(len(f.lb1), 1)
        self.assertTrue(f.on_list_change("1", 0))
        self.assertEqual(f.captions[URL_LBL], "")

    def test_empty_filter_nos(self):
        f = make_form([rec("A", no="1")], filter_nos="")
        self.assertEqual(f.messages, [])
        self.assertEqual(f.lb2, [])
        self.assertTrue(f.on_list_change("1", 0))

    def test_out_of_range(self):
        f = make_form([rec("A")])
        with self.assertRaises(VbaError):
            f.on_list_change("1", 5)


class Lb2Rules(unittest.TestCase):
    def test_order_skip_trim_case_width_first_match(self):
        rows = [rec("B社", no="7C0103"), rec("A社", no=" 7c0103 "), rec("C社", no="２Ｃ０００１"),
                rec("D社", no="9X9999")]
        f = make_form(rows, filter_nos=" 2c0001 ,,8c0102,7C0103,2c0001")
        self.assertEqual([r.columns for r in f.lb2],
                         [["C社", "２Ｃ０００１"], ["A社", "7c0103"], ["C社", "２Ｃ０００１"]])
        self.assertEqual(f.lb2_map, [2, 0, 2])
        self.assertEqual(f.lb2_missing, ["8c0102"])


class Details(unittest.TestCase):
    def test_shidosho_join_rules(self):
        rows = [rec("A", s1="あ", s2="い"), rec("B", s1="あ"), rec("C", s2="い"), rec("D"), rec("E", s1="", s2="い")]
        f = make_form(rows)
        got = []
        for i in range(5):
            f.on_list_change("1", i)
            got.append(f.captions["lbl_v_0"])
        self.assertEqual(got, ["あ い", "あ", "い", "", "い"])

    def test_null_values_are_blank(self):
        f = make_form([rec("A")])
        f.on_list_change("1", 0)
        self.assertEqual(set(f.captions.values()), {""})
        self.assertEqual(len(f.captions), len(DETAIL_ROWS))

    def test_fullwidth_field_name_matches(self):
        fields = list(FIELDS)
        fields[4] = "指導書メッセージ1"
        f = make_form([rec("A", s1="全角名の項目")], fields=fields)
        f.on_list_change("1", 0)
        self.assertEqual(f.captions["lbl_v_0"], "全角名の項目")

    def test_minus_one_keeps_details(self):
        f = make_form([rec("A", no="1"), rec("B", no="2")])
        f.on_list_change("1", 1)
        self.assertFalse(f.on_list_change("1", -1))
        self.assertEqual(f.captions[URL_LBL], "2")

    def test_url_click_trims(self):
        f = make_form([rec("A", no=" 7C0103 ")])
        f.on_list_change("1", 0)
        self.assertEqual(f.on_url_click(), ("7C0103", FakeSettings().target_url))


class Search(unittest.TestCase):
    def setUp(self):
        rows = [rec("KAGA ELECTRIC", "ﾃﾞﾝﾁ", no="7C1210"), rec("ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ", no="2C1310"),
                rec("RUSSIA", "ｼﾞｸｳｹｳﾗ", no="7C1167"), rec(None, no="9"), rec("ﾁﾕｳｺﾞｸ", no="7C0103")]
        self.log, self.cap = capture_logger("filter")
        self.f = make_form(rows, log=self.log)

    def names(self):
        return [r.columns[0] for r in self.f.lb1]

    def test_empty_and_spaces_list_all(self):
        self.f.filter_lb1("")
        self.assertEqual(len(self.f.lb1), 5)
        self.f.filter_lb1("　 ")
        self.assertEqual(len(self.f.lb1), 5)

    def test_name_use_and_no(self):
        self.f.filter_lb1("kaga")
        self.assertEqual(self.names(), ["KAGA ELECTRIC"])
        self.f.filter_lb1("でんち")                             # 用途名もひらがなで
        self.assertEqual(self.names(), ["KAGA ELECTRIC"])
        self.f.filter_lb1("7c11")                               # 包装仕様書№
        self.assertEqual(self.names(), ["RUSSIA"])
        self.assertIn("[FilterLB1] kw=7c11 件数=1", self.cap.lines)

    def test_spelling_variants(self):
        self.f.filter_lb1("コウギョウ")                          # 半角濁点（ｷﾞ）と全角（ギ）の違いも吸収
        self.assertEqual(self.names(), ["ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ"])
        self.f.filter_lb1(" ちゆうごく ")
        self.assertEqual(self.names(), ["ﾁﾕｳｺﾞｸ"])

    def test_filter_clears_selection_keeps_details(self):
        f = self.f
        f.on_list_change("1", 4)
        before = dict(f.captions)
        f.filter_lb1("R")
        self.assertEqual(f.lb1_index, -1)
        self.assertEqual(f.captions, before)

    def test_selected_row_after_filter(self):
        """VBA の不具合（検索後に別の行が表示される）を修正済み。"""
        f = self.f
        f.filter_lb1("RUSSIA")
        f.on_list_change("1", 0)
        self.assertEqual(f.captions[URL_LBL], "7C1167")
        self.assertEqual(f.summary["nyu"], "RUSSIA")

    def test_vba_raw_index_mode_reproduces_vba(self):
        rows = [rec("KAGA ELECTRIC", no="1"), rec("RUSSIA", no="3")]
        f = make_form(rows, mode="vba_raw_index")
        f.filter_lb1("RUSSIA")
        f.on_list_change("1", 0)
        self.assertEqual(f.captions[URL_LBL], "1")


if __name__ == "__main__":
    unittest.main()
