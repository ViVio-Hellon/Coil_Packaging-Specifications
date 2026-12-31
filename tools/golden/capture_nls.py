"""Windows で動かして、前の版の文字の比較・検索・半角化の答えを取る → core/tests/golden/nls.json"""
import json, sys
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools/golden"), str(ROOT / "tools/vba")]
from app.services.vba_compat import WindowsNlsEngine as W
import build_verify_module as B
words = json.loads((ROOT / "core/tests/golden/engine.json").read_text(encoding="utf-8"))["words"]
words = list(dict.fromkeys(words + B.TEST_STRINGS + B.FIXED_KEYWORDS))
out = {"words": words}
for k, a in (("1", ("ja-JP", "window", "ansi_roundtrip")), ("2", ("ja-JP", "nls_find", "unicode"))):
    e = W(*a, dict_mode="text_compare" if k == "1" else "ignore_case")
    out[k] = {"compare": ["".join("<=>"[e.compare(x, y) + 1] for y in words) for x in words], "dict": ["".join("01"[e.dict_equals(x, y)] for y in words) for x in words],
              "instr": [[e.instr(x, y) for y in words] for x in words], "narrow": [e.strconv_narrow(x) for x in words]}
(ROOT / "core/tests/golden/nls.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(len(words))
