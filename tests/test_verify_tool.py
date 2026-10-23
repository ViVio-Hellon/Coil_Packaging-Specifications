"""照合ツール（tools/verify_against_vba.py）自体のテスト。

VBA の基準データと同じ形式のファイルを Python で作り、
「一致すれば OK」「1 か所でも違えば NG を報告」することを確認する。
"""
import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT, FakeSettings, engine, null_logger, sample_reader

from app.services.coilmaster_service import DETAIL_ROWS, CoilMasterForm
from app.services.sheet_cleaning_service import Worksheet, clean_revision_text, delete_rows_with_multiple_conditions
from app.services.vba_compat import VbaDictionary
from app.settings import MaintenanceSettings, VbaCompatSettings


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify = load_module(ROOT / "tools" / "verify_against_vba.py", "verify_against_vba")
build = load_module(ROOT / "tools" / "vba" / "build_verify_module.py", "build_verify_module")


def esc(v):
    if v is None:
        return "\\N"
    return v.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")


def write(path: Path, rows):
    text = "".join("\t".join(str(x) if isinstance(x, int) else esc(x) for x in r) + "\n" for r in rows)
    path.write_bytes(text.encode("utf-16"))


def utf16_cmp(a, b):
    ua, ub = a.encode("utf-16-be", "surrogatepass"), b.encode("utf-16-be", "surrogatepass")
    return (ua > ub) - (ua < ub)


def make_golden(d: Path):
    e = engine()
    strings = build.TEST_STRINGS
    rows = []
    for a in strings:
        for b in strings:
            dic = VbaDictionary(e)
            dic.set(a, 1)
            rows.append([a, b, e.compare(a, b), e.instr(a, b), utf16_cmp(a, b), "1" if dic.exists(b) else "0"])
    write(d / "compare.tsv", rows)
    write(d / "strconv_trim.tsv", [[a, e.strconv_narrow(a), a.strip(" \u3000")] for a in strings])
    write(d / "clean93.tsv", [[a, clean_revision_text(a, e, "vba")] for a in build.REVISION_STRINGS])
    sheet = [[row.get(c, "") for c in range(1, 96)] for row in build.DELETE_ROWS]
    write(d / "deleterows_in.tsv", [[str(i + 1)] + r for i, r in enumerate(sheet)])
    ws = Worksheet(sheet)
    delete_rows_with_multiple_conditions(ws, e, "ignore_case", "excel_range")
    write(d / "deleterows_out.tsv", [[str(i + 1)] + [ws.cell(i + 1, c) for c in range(1, 96)]
                                     for i in range(ws.max_row)])
    fs = FakeSettings(lb1_index_mode="vba_raw_index")
    fs.search_fields = ["納入先名"]
    form = CoilMasterForm(fs, sample_reader(), e, null_logger())
    form.initialize()
    write(d / "lb1_initial.tsv", [[str(i)] + r.columns[:3] for i, r in enumerate(form.lb1)])
    write(d / "lb2.tsv", [[str(i)] + r.columns for i, r in enumerate(form.lb2)])
    det = [["0", "-1"] + [""] * 14]
    det += [["1", str(i)] + [v for _, _, v in form.detail_values(r.data_row)] for i, r in enumerate(form.lb1)]
    det += [["2", str(i)] + [v for _, _, v in form.detail_values(form.lb2_map[i])] for i in range(len(form.lb2))]
    write(d / "details.tsv", det)
    filt, sel = [], []
    for k, kw in enumerate(build.FIXED_KEYWORDS):
        form.filter_lb1(kw)
        filt.append([str(k), kw, str(len(form.lb1)), ",".join(str(r.data_row) for r in form.lb1)])
        if form.lb1:
            form.on_list_change("1", 0)
            sel.append([str(k), kw] + [form.captions[label] for _, label in DETAIL_ROWS])
    write(d / "filter.tsv", filt)
    write(d / "filter_select.tsv", sel)
    write(d / "meta.tsv", [["exported_at", "2026/10/23 10:00:00"], ["excel_version", "16.0"], ["os", "test"]])


class VerifyToolTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        make_golden(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_verify(self):
        compat = VbaCompatSettings(text_engine="fallback")
        return verify.run(self.dir, 5, settings=FakeSettings(), compat=compat, maint=MaintenanceSettings(),
                          reader=sample_reader())

    def test_all_match(self):
        rep = self.run_verify()
        text = rep.render()
        self.assertTrue(rep.passed, text)
        self.assertIn("[OK] LB1 並び順", text)
        self.assertIn("[OK] 詳細表示", text)
        self.assertIn("[OK] DeleteRowsWithMultipleConditions", text)

    def test_detects_mismatch(self):
        rows = verify.read_golden(self.dir / "details.tsv")
        rows[5][4] = "VBA だけ違う値"
        write(self.dir / "details.tsv", rows)
        rows = verify.read_golden(self.dir / "clean93.tsv")
        rows[0][1] = "x"
        write(self.dir / "clean93.tsv", rows)
        rep = self.run_verify()
        self.assertFalse(rep.passed)
        text = rep.render()
        self.assertIn("[NG] 詳細表示", text)
        self.assertIn("VBA だけ違う値", text)
        self.assertIn("[NG] SuperCleanColumn93", text)

    def test_vba_module_is_valid_cp932(self):
        data = (ROOT / "tools" / "vba" / "modMigrationVerify.bas").read_bytes()
        text = data.decode("cp932")
        self.assertTrue(text.startswith('Attribute VB_Name = "modMigrationVerify"'))
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        for name in ("ExportGoldenAll", "ExportGoldenFromActiveSheet", "DeleteRowsWithMultipleConditions",
                     "SuperCleanColumn93", "coilmaster.Controls(\"lbCoil\")"):
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
