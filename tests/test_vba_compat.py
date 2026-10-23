"""VBA 互換関数のテスト。

文字列比較・StrConv の細部は Windows の NLS に依存するため、ここでは
「VBA の仕様として確定している性質」（大小・全半角・かなカナの同一視、安定ソート等）を確認する。
Windows NLS との完全一致は tools/verify_against_vba.py で VBA 実機出力と照合する。
"""
import random
import unittest

from tests.helpers import engine

from app.services.vba_compat import (VbaDictionary, col_index, cstr_nz, nz, stable_sort_rows,
                                     vb_split, vba_insertion_sort)


class SmallFunctions(unittest.TestCase):
    def test_nz_cstr(self):
        self.assertEqual(nz(None, ""), "")
        self.assertEqual(nz("a", ""), "a")
        self.assertEqual(cstr_nz(None), "")
        self.assertEqual(cstr_nz(""), "")
        self.assertEqual(cstr_nz("x"), "x")

    def test_split_like_vba(self):
        self.assertEqual(vb_split("", ","), [])            # Split("", ",") は要素 0 個
        self.assertEqual(vb_split("a", ","), ["a"])
        self.assertEqual(vb_split("a,,b,", ","), ["a", "", "b", ""])

    def test_col_index_empty_is_zero(self):
        self.assertEqual(col_index(None), 0)              # mData(r, Empty) は列 0
        self.assertEqual(col_index(5), 5)


class TextCompare(unittest.TestCase):
    def setUp(self):
        self.e = engine()

    def test_case_width_kana_insensitive(self):
        e = self.e
        for a, b in [("abc", "ABC"), ("ＡＢＣ", "abc"), ("ｱｲｳ", "アイウ"), ("アイウ", "あいう"),
                     ("ｶﾞｲﾄﾞ", "ガイド"), ("７Ｃ０１０３", "7c0103"), ("ﾁﾕｳｺﾞｸ", "チユウゴク")]:
            with self.subTest(a=a, b=b):
                self.assertEqual(e.compare(a, b), 0)

    def test_order_basics(self):
        e = self.e
        self.assertLess(e.compare("EVERWIN", "FOXCONN"), 0)
        self.assertLess(e.compare("KAGA ELECTRIC", "KDL DALIAN"), 0)
        self.assertLess(e.compare("RUSSIA", "ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ"), 0)     # 英字 → カナ
        self.assertLess(e.compare("ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ", "ｱｻﾀﾞｷﾝｿﾞｸｺｳｷﾞｮｳ(ｶ"), 0)
        self.assertLess(e.compare("ｱﾍﾞﾃﾞﾝｷﾌﾞﾋﾝ", "ｱﾒﾘｶｶﾞｯｼｭｳｺｸ"), 0)
        self.assertLess(e.compare("", "A"), 0)
        self.assertGreater(e.compare("b", "A"), 0)

    def test_instr(self):
        e = self.e
        self.assertEqual(e.instr("KAGA ELECTRIC", ""), 1)          # InStr(1, s, "") = 1
        self.assertEqual(e.instr("", ""), 0)                       # InStr(1, "", "") = 0
        self.assertEqual(e.instr("", "a"), 0)
        self.assertEqual(e.instr("KAGA ELECTRIC", "elec"), 6)
        self.assertEqual(e.instr("ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ", "ｺｳｷﾞｮｳ"), 6)
        self.assertGreater(e.instr("ﾁﾕｳｺﾞｸ", "ﾁﾕｳ"), 0)
        self.assertGreater(e.instr("ﾁﾕｳｺﾞｸ", "チユウ"), 0)         # 全角カナでも一致
        self.assertGreater(e.instr("ﾁﾕｳｺﾞｸ", "ちゆう"), 0)         # ひらがなでも一致
        self.assertEqual(e.instr("ABC", "ABCD"), 0)

    def test_instr_modes_differ_only_on_length_changing_matches(self):
        """半角濁点（2文字）と全角濁音（1文字）の部分一致は方式で差が出る。

        window 方式（VBA の推定実装）: 同じ文字数の区間で比較 → 見つからない
        nls_find 方式               : 見つかる
        どちらが VBA と同じかは verify_against_vba.py の結果で確定する（不明点 No.3）。
        """
        win = engine(instr_mode="window")
        find = engine(instr_mode="nls_find")
        self.assertEqual(win.instr("ｱｲｼﾞｰｺｳｷﾞｮｳ", "コウギョウ"), 0)
        self.assertGreater(find.instr("ｱｲｼﾞｰｺｳｷﾞｮｳ", "コウギョウ"), 0)
        # 長さが変わらない一致はどちらも同じ
        self.assertEqual(win.instr("ｱｲｼﾞｰｺｳｷﾞｮｳ", "ｺｳｷﾞｮｳ") > 0, find.instr("ｱｲｼﾞｰｺｳｷﾞｮｳ", "ｺｳｷﾞｮｳ") > 0)


class TrimAndStrConv(unittest.TestCase):
    def test_trim_default_includes_fullwidth_space(self):
        e = engine()
        self.assertEqual(e.trim("  7C0103 "), "7C0103")
        self.assertEqual(e.trim("\u30007C0103\u3000"), "7C0103")
        self.assertEqual(e.trim("\t7C0103\t"), "\t7C0103\t")      # タブは除去しない
        self.assertEqual(e.trim(" a b "), "a b")

    def test_trim_halfwidth_only_option(self):
        e = engine(trim_chars=" ")
        self.assertEqual(e.trim("\u30007C0103 "), "\u30007C0103")

    def test_strconv_narrow(self):
        e = engine()
        cases = {
            "ＡＢＣ１２３": "ABC123",
            "アイウ": "ｱｲｳ",
            "ガイド": "ｶﾞｲﾄﾞ",
            "パレット": "ﾊﾟﾚｯﾄ",
            "ポリシート": "ﾎﾟﾘｼｰﾄ",
            "２０２１．１１．１８": "2021.11.18",
            "２０２１、１１、１８": "2021､11､18",   # 「、」は半角の「､」になる（区切り判定に使われない）
            "\u3000": " ",
            "ひらがな": "ひらがな",                 # ひらがなは変換されない
            "漢字": "漢字",
            "abc": "abc",
            "": "",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(e.strconv_narrow(src), want)

    def test_strconv_ansi_roundtrip_loses_non_sjis(self):
        ansi = engine(strconv_mode="ansi_roundtrip")
        uni = engine(strconv_mode="unicode")
        self.assertEqual(ansi.strconv_narrow("A\U0001F600B"), "A??B")
        self.assertEqual(uni.strconv_narrow("A\U0001F600B"), "A\U0001F600B")


class DictionaryCompat(unittest.TestCase):
    def test_text_compare_keys_and_autoadd(self):
        d = VbaDictionary(engine())
        d.set("納入先名", 1)
        d.set("指導書メッセージ1", 5)
        self.assertTrue(d.exists("納入先名"))
        self.assertTrue(d.exists("指導書ﾒｯｾｰｼﾞ1"))          # 全角/半角を区別しない
        self.assertEqual(d.item("指導書ﾒｯｾｰｼﾞ1"), 5)
        self.assertFalse(d.exists("包装仕様書№"))
        self.assertIsNone(d.item("包装仕様書№"))             # 読むと Empty で自動追加
        self.assertTrue(d.exists("包装仕様書№"))
        d.set("ID", 0)
        d.set("id", 9)                                        # 同じキー扱いで上書き
        self.assertEqual(d.item("Id"), 9)
        self.assertEqual(d.keys()[-1], "ID")


class DictionaryModes(unittest.TestCase):
    def test_ignore_case_mode_is_width_sensitive(self):
        from app.services.vba_compat import create_engine
        e = create_engine("", "window", "ansi_roundtrip", " \u3000", "fallback", "ignore_case")
        d = VbaDictionary(e)
        d.set("指導書メッセージ1", 1)
        d.set("ID", 2)
        self.assertFalse(d.exists("指導書ﾒｯｾｰｼﾞ1"))     # 全角/半角は区別
        self.assertTrue(d.exists("id"))                   # 大文字小文字は区別しない

    def test_bad_mode_rejected(self):
        from app.services.vba_compat import FallbackEngine
        with self.assertRaises(ValueError):
            FallbackEngine(dict_mode="x")


class SortEquivalence(unittest.TestCase):
    def test_python_sort_equals_vba_insertion_sort(self):
        e = engine()
        names = ["EVERWIN", "everwin", "ＥＶＥＲＷＩＮ", "KAGA", "kaga", "ｶｶﾞ", "カガ", "かが", "ｱｲ", "アイ",
                 "", None, "ｱｲｼﾞｰ", "ｱｲｼｰ", "ｱｻﾀﾞ", "Z", "ｚ", "1", "１", "(ｶ", "ｶ)"]
        rng = random.Random(20261023)
        for trial in range(30):
            rows = [[str(i), rng.choice(names), str(rng.random())] for i in range(rng.randint(0, 40))]
            with self.subTest(trial=trial):
                self.assertEqual(stable_sort_rows(rows, 1, e), vba_insertion_sort(rows, 1, e))

    def test_stable_for_equal_keys(self):
        e = engine()
        rows = [["1", "KAGA ELECTRIC", "ﾃﾞﾝﾁｶﾞｲﾁｭｳ"], ["2", "ABC", ""], ["3", "kaga electric", "ｶｶﾞｲﾝﾌﾚｰﾀｰ"]]
        out = stable_sort_rows(rows, 1, e)
        self.assertEqual([r[0] for r in out], ["2", "1", "3"])


if __name__ == "__main__":
    unittest.main()
