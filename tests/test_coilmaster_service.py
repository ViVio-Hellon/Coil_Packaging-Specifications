"""coilmaster 業務ロジックのテスト（VBA の UserForm と同じ結果になるか）。"""
import unittest

from tests.helpers import (AccessReadError, FakeReader, FakeSettings, capture_logger, engine, null_logger,
                           sample_reader)

from app.services.coilmaster_service import (DETAIL_ROWS, INIT_ERROR_TITLE, LB1_MISSING_TEXT, URL_LBL,
                                             CoilMasterForm, VbaError)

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
    form = CoilMasterForm(FakeSettings(filter_nos, mode), reader, engine(), log or null_logger())
    form.initialize()
    return form


class ScreenshotBaseline(unittest.TestCase):
    """スクリーンショットの内容をサンプルデータで再現できるか。"""

    def setUp(self):
        self.form = CoilMasterForm(FakeSettings(), sample_reader(), engine(), null_logger())
        self.form.initialize()

    def test_no_messages(self):
        self.assertEqual(self.form.messages, [])

    def test_lb1_order_matches_screenshot(self):
        got = [tuple(r.columns) for r in self.form.lb1[:len(SCREENSHOT_LB1)]]
        self.assertEqual(got, SCREENSHOT_LB1)

    def test_lb2_matches_screenshot(self):
        got = [tuple(r.columns) for r in self.form.lb2[:len(SCREENSHOT_LB2)]]
        self.assertEqual(got, SCREENSHOT_LB2)

    def test_detail_7c0103_matches_screenshot(self):
        self.assertTrue(self.form.on_list_change("2", 3))
        self.assertEqual(self.form.captions, SCREENSHOT_7C0103)

    def test_last_change_wins_between_lists(self):
        f = self.form
        f.on_list_change("1", 10)                # ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ
        f.on_list_change("2", 3)                 # 7C0103
        self.assertEqual(f.captions[URL_LBL], "7C0103")
        # 同じ行の再クリックでは Change が起きない → 表示は LB2 のまま
        self.assertFalse(f.on_list_change("1", 10))
        self.assertEqual(f.captions[URL_LBL], "7C0103")


class LoadAndSort(unittest.TestCase):
    def test_sort_is_stable_and_text_compare(self):
        rows = [rec("kaga", no="1"), rec("ABC", no="2"), rec("KAGA", no="3"), rec(None, no="4"), rec("ｶｶﾞ", no="5")]
        f = make_form(rows)
        self.assertEqual([r.columns[0] for r in f.lb1], ["", "ABC", "kaga", "KAGA", "ｶｶﾞ"])
        self.assertEqual([f.data[r.data_row][3] for r in f.lb1], ["4", "2", "1", "3", "5"])

    def test_without_nyu_field_no_sort_and_lb1_missing_message(self):
        fields = ["用途名", "外装形態区分名", "包装仕様書№"]
        f = make_form([["b", "x", "1"], ["a", "y", "2"]], fields=fields)
        self.assertEqual([m.text for m in f.messages], [LB1_MISSING_TEXT])
        self.assertEqual((f.messages[0].kind, f.messages[0].title), ("exclamation", "Microsoft Excel"))
        self.assertEqual(f.lb1, [])
        self.assertIsNone(f.lb2)                     # Exit Sub で LB2 は作られない
        self.assertIsNotNone(f.captions)             # BuildDetailLabels は実行される
        self.assertEqual(f.data, [["b", "x", "1"], ["a", "y", "2"]])   # 並べ替えなし

    def test_filter_after_lb1_missing_uses_column0(self):
        """VBA: FilterLB1 の mFieldMap(LB_F1) は自動追加（Empty→0）され、納入先名列に列 0 が入る。"""
        fields = ["用途名", "外装形態区分名", "包装仕様書№"]
        f = make_form([["b", "x", "1"], ["a", "y", "2"]], fields=fields)
        f.filter_lb1("")
        # 用途名=列0、外装形態区分名=列1 はそのまま
        self.assertEqual([r.columns for r in f.lb1], [["b", "b", "x"], ["a", "a", "y"]])


class InitErrors(unittest.TestCase):
    def test_access_error_shows_init_error(self):
        err = AccessReadError("CONNECT", -2147467259, "ファイル '\\\\server\\x.accdb' が見つかりません。")
        f = make_form(error=err)
        self.assertEqual(len(f.messages), 1)
        m = f.messages[0]
        self.assertEqual((m.kind, m.title), ("critical", INIT_ERROR_TITLE))
        self.assertEqual(m.text, "Err=-2147467259 / ファイル '\\\\server\\x.accdb' が見つかりません。")
        st = f.state()
        self.assertEqual(st["built"], {"search": False, "lb1": False, "lb2": False, "details": False})

    def test_zero_rows_type_mismatch(self):
        f = make_form([])
        self.assertEqual([m.text for m in f.messages], ["Err=13 / 型が一致しません。"])
        self.assertEqual(f.state()["built"], {"search": True, "lb1": True, "lb2": False, "details": False})
        with self.assertRaises(VbaError) as cm:
            f.filter_lb1("a")
        self.assertEqual(cm.exception.number, 13)

    def test_empty_filter_nos_subscript_error(self):
        f = make_form([rec("A", no="1")], filter_nos="")
        self.assertEqual([m.text for m in f.messages], ["Err=9 / インデックスが有効範囲にありません。"])
        self.assertEqual(len(f.lb1), 1)                 # LB1 は作成済み
        self.assertIsNone(f.captions)                   # 詳細ラベルは未作成
        with self.assertRaises(VbaError):
            f.on_list_change("1", 0)                    # Me.Controls("lbl_v_0") が無い


class RuntimeErrorText(unittest.TestCase):
    def test_vba_format(self):
        from app.routes.coilmaster_routes import runtime_error_text
        self.assertEqual(runtime_error_text(13, "型が一致しません。"), "実行時エラー '13':\n\n型が一致しません。")
        self.assertEqual(runtime_error_text(-2147024809, "指定されたオブジェクトが見つかりませんでした。"),
                         "実行時エラー '-2147024809 (80070057)':\n\n指定されたオブジェクトが見つかりませんでした。")


class Lb2Rules(unittest.TestCase):
    def test_order_skip_trim_case_width_first_match(self):
        rows = [rec("B社", no="7C0103"), rec("A社", no=" 7c0103 "), rec("C社", no="２Ｃ０００１"),
                rec("D社", no="9X9999")]
        f = make_form(rows, filter_nos=" 2c0001 ,,8c0102,7C0103,2c0001")
        # 指定順・見つからない№は飛ばす・重複指定はそのまま重複・各№は並べ替え後の最初の行
        self.assertEqual([r.columns for r in f.lb2],
                         [["C社", "２Ｃ０００１"], ["A社", "7c0103"], ["C社", "２Ｃ０００１"]])
        self.assertEqual(f.lb2_map, [2, 0, 2])

    def test_missing_no_field_uses_column0(self):
        fields = ["ID", "納入先名", "用途名", "外装形態区分名"]
        rows = [["2c0106", "X社", "", ""], ["999", "Y社", "", ""]]
        f = make_form(rows, fields=fields, filter_nos="2c0106")
        self.assertEqual([r.columns for r in f.lb2], [["X社", "2c0106"]])
        f.on_list_change("2", 0)
        self.assertEqual(f.captions[URL_LBL], "2c0106")   # 自動追加キー → 列 0 を表示


class ListChangeAndDetails(unittest.TestCase):
    def test_shidosho_join_rules(self):
        rows = [rec("A", s1="あ", s2="い"), rec("B", s1="あ"), rec("C", s2="い"), rec("D"), rec("E", s1="", s2="い")]
        f = make_form(rows)
        got = []
        for i in range(5):
            f.on_list_change("1", i)
            got.append(f.captions["lbl_v_0"])
        self.assertEqual(got, ["あ い", "あ", "い", "", "い"])

    def test_null_and_missing_fields_are_blank(self):
        fields = ["納入先名", "用途名", "外装形態区分名", "包装仕様書№", "外装形態1"]
        f = make_form([["A", None, None, None, None]], fields=fields)
        f.on_list_change("1", 0)
        self.assertEqual(set(f.captions.values()), {""})
        self.assertEqual(len(f.captions), len(DETAIL_ROWS))

    def test_fullwidth_field_name_matches(self):
        fields = list(FIELDS)
        fields[4] = "指導書メッセージ1"                 # 全角表記でも TextCompare で一致
        f = make_form([rec("A", s1="全角名の項目")], fields=fields)
        f.on_list_change("1", 0)
        self.assertEqual(f.captions["lbl_v_0"], "全角名の項目")

    def test_minus_one_keeps_details(self):
        f = make_form([rec("A", no="1"), rec("B", no="2")])
        f.on_list_change("1", 1)
        self.assertFalse(f.on_list_change("1", -1))
        self.assertEqual(f.captions[URL_LBL], "2")

    def test_out_of_range(self):
        f = make_form([rec("A")])
        with self.assertRaises(VbaError):
            f.on_list_change("1", 5)

    def test_url_click(self):
        f = make_form([rec("A", no=" 7C0103 ")])
        self.assertEqual(f.on_url_click(), ("", FakeSettings().target_url))   # 未選択でも空文字をコピー
        f.on_list_change("1", 0)
        self.assertEqual(f.on_url_click()[0], " 7C0103 ")                       # Trim しない（Caption のまま）


class FilterLb1(unittest.TestCase):
    def setUp(self):
        rows = [rec("KAGA ELECTRIC", no="1"), rec("ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ", no="2"), rec("RUSSIA", no="3"),
                rec(None, no="4"), rec("ﾁﾕｳｺﾞｸ", no="5")]
        self.log, self.cap = capture_logger("filter")
        self.f = make_form(rows, log=self.log)

    def test_empty_keyword_lists_all(self):
        self.f.filter_lb1("")
        self.assertEqual(len(self.f.lb1), 5)

    def test_text_compare_match(self):
        self.f.filter_lb1("kaga")
        self.assertEqual([r.columns[0] for r in self.f.lb1], ["KAGA ELECTRIC"])
        self.f.filter_lb1("ちゆう")
        self.assertEqual([r.columns[0] for r in self.f.lb1], ["ﾁﾕｳｺﾞｸ"])
        self.assertIn("[FilterLB1] kw=ちゆう 件数=1", self.cap.lines)

    def test_filter_clears_selection_but_keeps_details(self):
        f = self.f
        f.on_list_change("1", 4)
        before = dict(f.captions)
        f.filter_lb1("R")
        self.assertEqual(f.lb1_index, -1)
        self.assertEqual(f.captions, before)

    def test_selected_row_mode_after_filter(self):
        f = self.f
        f.filter_lb1("RUSSIA")
        f.on_list_change("1", 0)
        self.assertEqual(f.captions[URL_LBL], "3")

    def test_vba_raw_index_mode_reproduces_vba(self):
        """VBA は絞込後も ListIndex をそのまま mData の行番号に使う（不明点 No.1）。"""
        rows = [rec("KAGA ELECTRIC", no="1"), rec("RUSSIA", no="3")]
        f = make_form(rows, mode="vba_raw_index")
        f.filter_lb1("RUSSIA")
        f.on_list_change("1", 0)
        self.assertEqual(f.captions[URL_LBL], "1")           # RUSSIA ではなく先頭行（KAGA）の内容


if __name__ == "__main__":
    unittest.main()
