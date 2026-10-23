"""Access 読込（VBScript 出力の解析・VBScript 本体）のテスト。"""
import re
import unittest

from tests.helpers import ROOT, SAMPLE, null_logger

from app.repositories.access_repository import (VBS_PATH, AccessReadError, AccessTableReader, DumpFileReader,
                                                parse_dump)
from app_core.winapi import IS_WINDOWS


def dump(*lines):
    return "\n".join(("#COILMASTER-DUMP\t1",) + lines) + "\n"


class ParseDump(unittest.TestCase):
    def test_values_and_escapes(self):
        t = parse_dump(dump("#FIELDS\tA\tB\\tC", "#TYPES\t202\t202", "#COUNT\t3",
                            "R\ta\\tb\tc\\nd\\\\e", "R\t\\N\t", "R\t\\E\t\\\\N", "#END"), "src")
        self.assertEqual(t.field_names, ["A", "B\tC"])
        self.assertEqual(t.rows, [["a\tb", "c\nd\\e"], [None, ""], [None, "\\N"]])
        self.assertEqual(t.warnings, [])

    def test_single_field_empty_value(self):
        t = parse_dump(dump("#FIELDS\tA", "#COUNT\t2", "R\t", "R\tx", "#END"), "src")
        self.assertEqual(t.rows, [[""], ["x"]])

    def test_unconvertible_value_and_count_warning(self):
        t = parse_dump(dump("#FIELDS\tA\tB", "#COUNT\t5", "R\t\\XByte()\tx", "#END"), "src")
        self.assertEqual(t.rows, [["", "x"]])
        self.assertEqual(len(t.warnings), 2)

    def test_unsupported_type_keeps_reading(self):
        t = parse_dump(dump("#FIELDS\tA\tB", "#COUNT\t1", "R\t\\XUnsupported(20)\tx", "#END"), "src")
        self.assertEqual(t.rows, [["", "x"]])
        self.assertIn("Unsupported(20)", t.warnings[0])

    def test_vbs_handles_unsupported_and_bytes(self):
        src = VBS_PATH.read_bytes().decode("cp932")
        self.assertIn("If Err.Number = 458 Then", src)
        self.assertIn('If TypeName(v) = "Byte()" Then', src)

    def test_error_line(self):
        with self.assertRaises(AccessReadError) as cm:
            parse_dump(dump("#ERROR\tCONNECT\t-2147467259\tファイル 'x' が見つかりません。\tMicrosoft Access Database Engine"), "s")
        e = cm.exception
        self.assertEqual((e.stage, e.number), ("CONNECT", -2147467259))
        self.assertEqual(e.description, "ファイル 'x' が見つかりません。")

    def test_truncated_output(self):
        with self.assertRaises(AccessReadError) as cm:
            parse_dump(dump("#FIELDS\tA", "R\tx"), "s")
        self.assertEqual(cm.exception.stage, "READ")

    def test_bad_magic_and_column_mismatch(self):
        with self.assertRaises(AccessReadError):
            parse_dump("garbage", "s")
        with self.assertRaises(AccessReadError):
            parse_dump(dump("#FIELDS\tA\tB", "R\tonly-one", "#END"), "s")

    def test_utf16_bom_text(self):
        raw = dump("#FIELDS\tA", "R\tあ", "#END").encode("utf-16")
        t = parse_dump(raw.decode("utf-16"), "s")
        self.assertEqual(t.rows, [["あ"]])


class Readers(unittest.TestCase):
    def test_sample_file(self):
        t = DumpFileReader(SAMPLE, null_logger()).read_table("x", "y")
        self.assertEqual(len(t.field_names), 19)
        self.assertEqual(len(t.rows), 33)

    def test_missing_dump_file(self):
        with self.assertRaises(AccessReadError) as cm:
            DumpFileReader(ROOT / "nope.tsv", null_logger()).read_table("x", "y")
        self.assertEqual(cm.exception.number, -2147467259)

    @unittest.skipIf(IS_WINDOWS, "Windows では実際に cscript が動くため対象外")
    def test_access_reader_requires_windows(self):
        r = AccessTableReader(ROOT, ["cscript.exe"], 10, "Microsoft.ACE.OLEDB.12.0", null_logger())
        with self.assertRaises(AccessReadError) as cm:
            r.read_table("x.accdb", "t")
        self.assertEqual(cm.exception.stage, "CSCRIPT")


class CachedReaderTest(unittest.TestCase):
    def setUp(self):
        from app.repositories.access_repository import CachedReader

        class Counting:
            calls = 0

            def read_table(self, db_path, table):
                Counting.calls += 1
                return DumpFileReader(SAMPLE, null_logger()).read_table(db_path, table)

        self.inner = Counting()
        self.now = [100.0]
        self.r = CachedReader(self.inner, 600, null_logger(), clock=lambda: self.now[0])

    def test_reuse_within_ttl_and_force(self):
        a = self.r.read_table("p", "t")
        b = self.r.read_table("p", "t")
        self.assertIs(a, b)
        self.assertEqual(self.inner.calls, 1)
        self.assertTrue(a.loaded_at)
        self.r.read_table("p", "t", force=True)              # ［最新に更新］
        self.assertEqual(self.inner.calls, 2)
        self.now[0] += 601                                   # 期限切れ
        self.r.read_table("p", "t")
        self.assertEqual(self.inner.calls, 3)
        self.r.read_table("other", "t")                      # 場所が変われば読み直す
        self.assertEqual(self.inner.calls, 4)

    def test_zero_ttl_always_reads(self):
        from app.repositories.access_repository import CachedReader
        r = CachedReader(self.inner, 0, null_logger())
        r.read_table("p", "t")
        r.read_table("p", "t")
        self.assertEqual(self.inner.calls, 2)


class VbscriptSource(unittest.TestCase):
    """VBScript が VBA の LoadFromAccdb と同じ接続・SQL・カーソルを使っていること。"""

    def setUp(self):
        self.src = VBS_PATH.read_bytes().decode("cp932")
        self.vba = (ROOT / "docs" / "vba_source" / "coilmaster.frm").read_text(encoding="utf-8")

    def test_same_sql_and_cursor(self):
        self.assertIn('rs.Open "SELECT * FROM [" & TBL_NAME & "]", cn, 3, 1', self.vba)
        self.assertIn('rs.Open "SELECT * FROM [" & tblName & "]", cn, 3, 1', self.src)
        self.assertIn('"Provider=Microsoft.ACE.OLEDB.12.0;Data Source=" & dbPath & ";"', self.vba)
        self.assertIn('cn.Open "Provider=" & provider & ";Data Source=" & dbPath & ";"', self.src)

    def test_crlf_and_cstr(self):
        raw = VBS_PATH.read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertTrue(re.search(r"t = CStr\(v\)", self.src))
        self.assertIn("CreateTextFile(outPath, True, True)", self.src)   # UTF-16 で出力


if __name__ == "__main__":
    unittest.main()
