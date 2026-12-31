"""照合ツールの見本: 基準データ(架空)と、一致・不一致のときのレポート"""
import re, shutil, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools/golden")]
import tests.helpers as H
H.SAMPLE = ROOT / "core/tests/golden/sample.tsv"
import capture as C
import tests.test_verify_tool as T
from app.settings import MaintenanceSettings, VbaCompatSettings
class FS(H.FakeSettings):
    def __init__(self, filter_nos=C.FILTER, lb1_index_mode="selected_row"): super().__init__(filter_nos, lb1_index_mode)
T.FakeSettings = FS
out = ROOT / "core/tests/golden/verify"; shutil.rmtree(out, ignore_errors=True); out.mkdir()
T.make_golden(out)
def report(d):
    r = T.verify.run(d, 5, settings=FS(), compat=VbaCompatSettings(text_engine="fallback"), maint=MaintenanceSettings(), reader=H.sample_reader())
    t = r.render().replace(str(d), "<DIR>"); return re.sub(r"照合日時  : .*", "照合日時  : <t>", t) + "\n合否=%s\n" % r.passed
(ROOT / "core/tests/golden/verify_ok.txt").write_text(report(out), encoding="utf-8")
d = Path(tempfile.mkdtemp()); shutil.copytree(out, d, dirs_exist_ok=True)
def edit(name, f):
    rows = T.verify.read_golden(d / name); f(rows); T.write(d / name, rows)
def m1(r): r[5][4] = "違う"; r[7][6] = None
def m2(r): r[0][1] = "x"; r[3][1] = ""
def m3(r):
    for k in range(0, 900, 37): r[k][2] = "9"; r[k][3] = "9"; r[k][5] = "1"
def m4(r): r[3][5] = "ｱ\n\t"; r.pop()
def m5(r): r[4][2] = "1"; r[4][3] = "0"
def m6(r): r[2][3] = "zz"
def m7(r): r.pop(); r[1][1] = "違う"
def m8(r):
    for x in r: x[1] = x[0]; x[2] = x[0].strip(" ")
for n, f in (("details.tsv", m1), ("clean93.tsv", m2), ("compare.tsv", m3), ("deleterows_out.tsv", m4), ("filter.tsv", m5), ("filter_select.tsv", m6), ("lb1_initial.tsv", m7), ("lb2.tsv", m7), ("strconv_trim.tsv", m8)): edit(n, f)
T.write(d / "errors.tsv", [["Export", "13", "型が違う"], ["X", "5"]])
shutil.copy(d / "deleterows_in.tsv", d / "sheet_in.tsv"); shutil.copy(d / "deleterows_out.tsv", d / "sheet_after_delete.tsv"); shutil.copy(d / "deleterows_out.tsv", d / "sheet_out.tsv")
(ROOT / "core/tests/golden/verify_ng.txt").write_text(report(d), encoding="utf-8")
ng = ROOT / "core/tests/golden/verify_ng"; shutil.rmtree(ng, ignore_errors=True); ng.mkdir()
for f in d.iterdir():
    if not (out / f.name).exists() or (out / f.name).read_bytes() != f.read_bytes(): shutil.copy(f, ng)
e = Path(tempfile.mkdtemp()); (ROOT / "core/tests/golden/verify_empty.txt").write_text(report(e), encoding="utf-8")
