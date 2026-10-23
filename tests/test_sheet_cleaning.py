"""マスタ整備（DeleteRowsWithMultipleConditions / SuperCleanColumn93）のテスト。"""
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import engine

from app.repositories import csv_repository
from app.services.sheet_cleaning_service import (MSG_CLEAN_DONE, MSG_DELETE_DONE, Worksheet, clean_revision_text,
                                                 column_letter, delete_rows_with_multiple_conditions,
                                                 super_clean_column93)


def make_row(c6="x", c12="コイル", c88="", c89="", c93="", c1=""):
    r = [""] * 93
    r[0] = c1
    r[5] = c6
    r[11] = c12
    r[87] = c88
    r[88] = c89
    r[92] = c93
    while r and r[-1] == "":
        r.pop()
    return r


HEADER = ["H%d" % i for i in range(1, 94)]


def keys(ws):
    return [ws.cell(r, 88) for r in range(2, ws.max_row + 1)]


class WorksheetBasics(unittest.TestCase):
    def test_last_row(self):
        ws = Worksheet([HEADER, make_row(c88="A"), make_row(c88=""), make_row(c88="B"), make_row(c1="only1")])
        self.assertEqual(ws.last_row_in_column(88), 4)
        self.assertEqual(ws.last_row_in_column(50), 1)        # 空列は 1
        self.assertEqual(Worksheet([]).last_row_in_column(1), 1)

    def test_column_letter(self):
        self.assertEqual([column_letter(c) for c in (1, 26, 27, 88, 93)], ["A", "Z", "AA", "CJ", "CO"])


class DeleteRows(unittest.TestCase):
    def setUp(self):
        self.e = engine()

    def test_conditions(self):
        ws = Worksheet([
            HEADER,
            make_row(c88="K1", c1="keep"),
            make_row(c88="", c1="88空白"),
            make_row(c88=" **** ", c1="88星"),
            make_row(c88="K2", c6=" ", c1="6空白"),
            make_row(c88="K3", c12="ｺｲﾙ", c1="12半角"),
            make_row(c88="K4", c12="コイル ", c1="12後空白は Trim で一致"),
            make_row(c88="K5", c12="板", c1="12板"),
            make_row(c88="K6", c6="\u3000", c1="6全角空白"),
            make_row(c88="K7", c1="keep2"),
        ])
        res = delete_rows_with_multiple_conditions(ws, self.e)
        self.assertEqual(res.message, MSG_DELETE_DONE)
        self.assertEqual([ws.cell(r, 1) for r in range(2, ws.max_row + 1)], ["keep", "12後空白は Trim で一致", "keep2"])
        reasons = {d["row"]: d["reasons"] for d in res.details["deleted"]}
        self.assertEqual(reasons[3], ["88列目が空白"])
        self.assertEqual(reasons[4], ["88列目が****"])
        self.assertEqual(reasons[6], ["12列目がコイル以外"])

    def test_rows_below_last_key_row_are_not_checked(self):
        """88 列目の最終行より下の行は（条件に当てはまっても）削除されない。"""
        ws = Worksheet([HEADER, make_row(c88="K1", c1="a"), make_row(c88="", c12="板", c1="下の行")])
        delete_rows_with_multiple_conditions(ws, self.e)
        self.assertEqual(ws.cell(3, 1), "下の行")

    def test_early_exit_without_message(self):
        ws = Worksheet([HEADER, make_row(c88="", c1="x")])
        res = delete_rows_with_multiple_conditions(ws, self.e)
        self.assertIsNone(res.message)
        self.assertTrue(res.exited_early)
        self.assertEqual(ws.cell(2, 1), "x")

    def test_all_deleted_still_shows_message(self):
        ws = Worksheet([HEADER, make_row(c88="****")])
        res = delete_rows_with_multiple_conditions(ws, self.e)
        self.assertEqual(res.message, MSG_DELETE_DONE)
        self.assertEqual(ws.max_row, 1)

    def test_duplicates_case_insensitive_keep_first(self):
        ws = Worksheet([HEADER, make_row(c88="7C0103", c1="1"), make_row(c88="7c0103", c1="2"),
                        make_row(c88="2C0001", c1="3"), make_row(c88="7C0103 ", c1="4")])
        res = delete_rows_with_multiple_conditions(ws, self.e)
        self.assertEqual(res.details["duplicates"], [3])
        self.assertEqual([ws.cell(r, 1) for r in range(2, 5)], ["1", "3", "4"])
        self.assertEqual(ws.max_row, 4)

    def test_duplicate_rows_removed_whole_by_default(self):
        """既定（改善）: 重複行は行ごと削除し、89 列目以降も一緒に消える（ずれない）。"""
        ws = Worksheet([HEADER,
                        make_row(c88="A", c89="a89", c93="a93", c1="A1"),
                        make_row(c88="a", c89="dup89", c93="dup93", c1="DUP"),
                        make_row(c88="B", c89="b89", c93="b93", c1="B1")])
        res = delete_rows_with_multiple_conditions(ws, self.e)
        self.assertEqual(res.details["duplicates"], [3])
        self.assertEqual(ws.max_row, 3)
        self.assertEqual([(ws.cell(r, 1), ws.cell(r, 89), ws.cell(r, 93)) for r in (2, 3)],
                         [("A1", "a89", "a93"), ("B1", "b89", "b93")])

    def test_duplicate_removal_excel_range_mode(self):
        """VBA 互換モード: Excel の RemoveDuplicates は範囲（1～88列）外のセルを動かさない。"""
        ws = Worksheet([HEADER,
                        make_row(c88="A", c89="a89", c93="a93", c1="A1"),
                        make_row(c88="A", c89="dup89", c93="dup93", c1="DUP"),
                        make_row(c88="B", c89="b89", c93="b93", c1="B1")])
        delete_rows_with_multiple_conditions(ws, self.e, "ignore_case", "excel_range")
        self.assertEqual([ws.cell(r, 1) for r in (2, 3, 4)], ["A1", "B1", ""])
        self.assertEqual([ws.cell(r, 88) for r in (2, 3, 4)], ["A", "B", ""])
        self.assertEqual([ws.cell(r, 89) for r in (2, 3, 4)], ["a89", "dup89", "b89"])   # ずれたまま
        self.assertEqual([ws.cell(r, 93) for r in (2, 3, 4)], ["a93", "dup93", "b93"])


class CleanColumn93(unittest.TestCase):
    def setUp(self):
        self.e = engine()

    def test_improved_defaults(self):
        """既定（改善）: 英数・記号・空白だけ半角。カタカナは全角のまま、「、」区切りの日付も整形できる。"""
        cases = [
            ("２０２１、１１、１８", "2021/11/18"),
            ("２０２１．１１．１８　改訂", "2021/11/18 改訂"),
            ("ポリシート交換", "ポリシート交換"),
            ("2021. 8. 3 サイズ4.5", "2021/8/3 サイズ4.5"),
            ("ＡＢＣ　２０２１", "ABC 2021"),
            ("20211118 新規", "2021/11/18 新規"),
        ]
        for src, want in cases:
            with self.subTest(src=src):
                self.assertEqual(clean_revision_text(src, self.e), want)

    def test_patterns_vba_mode(self):
        cases = [
            ("20211118 新規", "2021/11/18 新規"),                 # パターンA
            ("2021.11.18 改訂", "2021/11/18 改訂"),               # パターンB
            ("2021 11 18", "2021/11/18"),
            ("2021,8,3abc", "2021/8/3abc"),
            ("2021. 8. 3 サイズ4.5", "2021/8/3 ｻｲｽﾞ4.5"),         # 後半の 4.5 は変えない
            ("2021 8/13 担当", "2021/8/13 担当"),                 # パターンC
            ("2021/ 8/13", "2021/8/13"),
            ("2021/8/13 / 担当", "2021/8/13/担当"),               # パターンD（VBA どおり）
            ("２０２１．１１．１８\u3000改訂", "2021/11/18 改訂"),     # 全角→半角後に整形
            ("２０２１、１１、１８", "2021､11､18"),               # 「、」は半角「､」になり整形対象外
            ("202111181234", "2021/11/181234"),
            ("新規 ２０２１", "新規 2021"),
            ("ポリシート交換", "ﾎﾟﾘｼｰﾄ交換"),
            ("2022/6/16担当 新規登録", "2022/6/16担当 新規登録"),
            ("21/11/18", "21/11/18"),
        ]
        for src, want in cases:
            with self.subTest(src=src):
                self.assertEqual(clean_revision_text(src, self.e, "vba"), want)

    def test_sheet_run(self):
        ws = Worksheet([HEADER, make_row(c93="20211118"), make_row(c93=""), make_row(c93="2021.1.2"),
                        make_row(c1="x")])
        res = super_clean_column93(ws, self.e)
        self.assertEqual(res.message, MSG_CLEAN_DONE)
        self.assertEqual([ws.cell(r, 93) for r in (2, 3, 4, 5)], ["2021/11/18", "", "2021/1/2", ""])
        self.assertEqual(len(res.details["changes"]), 2)

    def test_early_exit(self):
        res = super_clean_column93(Worksheet([HEADER, make_row(c1="x")]), self.e)
        self.assertIsNone(res.message)
        self.assertTrue(res.exited_early)


class CsvRoundTrip(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_decode(self):
        self.assertEqual(csv_repository.decode_bytes("あ,い".encode("cp932")), ("あ,い", "cp932"))
        self.assertEqual(csv_repository.decode_bytes("\ufeffあ".encode("utf-8")), ("あ", "utf-8-sig"))
        self.assertEqual(csv_repository.decode_bytes("あ".encode("utf-8")), ("あ", "utf-8"))

    def test_parse_and_save(self):
        rows = csv_repository.parse_csv('a,"b,c","d\r\ne"\r\n1,2\r\n')
        self.assertEqual(rows, [["a", "b,c", "d\r\ne"], ["1", "2"]])
        path, enc, warns = csv_repository.save_csv([["コイル", "x,y"], ["1"]], self.dir, "元データ.csv", "cp932")
        self.assertEqual(enc, "cp932")
        self.assertEqual(warns, [])
        self.assertTrue(path.name.startswith("元データ_整備済_"))
        self.assertEqual(path.read_bytes().decode("cp932"), 'コイル,"x,y"\r\n1,\r\n')

    def test_save_fallback_to_utf8(self):
        path, enc, warns = csv_repository.save_csv([["\U0001F600"]], self.dir, "a.csv", "cp932")
        self.assertEqual(enc, "utf-8-sig")
        self.assertEqual(len(warns), 1)


if __name__ == "__main__":
    unittest.main()
