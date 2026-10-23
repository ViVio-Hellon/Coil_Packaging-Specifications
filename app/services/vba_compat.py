"""VBA 互換関数。

VBA の文字列処理は Windows の各国語対応 API（NLS）に依存しており、
Python 標準の比較とは結果が異なる。業務結果を VBA と一致させるため、
Windows 上では VBA と同じ API を ctypes で呼び出す。

| VBA                                   | 本モジュール                       | Windows API                  |
|---------------------------------------|------------------------------------|------------------------------|
| StrComp(a, b, vbTextCompare)          | TextEngine.compare                 | CompareStringEx              |
| InStr(1, s, kw, vbTextCompare)        | TextEngine.instr                   | CompareStringEx / FindNLSStringEx |
| Scripting.Dictionary(CompareMode=1)   | VbaDictionary（dict_mode で比較方式を選択） | CompareStringEx       |
| StrConv(s, vbNarrow)                  | TextEngine.strconv_narrow          | LCMapStringA/Ex(LCMAP_HALFWIDTH) |
| Trim(s)                               | TextEngine.trim                    | －                           |
| Split / Nz / CStr                     | vb_split / nz / cstr_nz            | －                           |

vbTextCompare のフラグ: NORM_IGNORECASE | NORM_IGNOREKANATYPE | NORM_IGNOREWIDTH
（日本語環境で 大文字/小文字・ひらがな/カタカナ・全角/半角 を区別しない）。

Windows 以外（開発・CI）では FallbackEngine による近似動作となる。
近似は本番の判定には使わない。VBA との一致は tools/verify_against_vba.py で
実機（ラインPC）上の VBA 出力と突き合わせて確認する。
"""
from __future__ import annotations

import os
import unicodedata
from functools import cmp_to_key
from typing import Any, Dict, List, Optional, Sequence

NORM_IGNORECASE = 0x00000001
NORM_IGNOREKANATYPE = 0x00010000
NORM_IGNOREWIDTH = 0x00020000
VB_TEXT_COMPARE_FLAGS = NORM_IGNORECASE | NORM_IGNOREKANATYPE | NORM_IGNOREWIDTH
LCMAP_HALFWIDTH = 0x00400000
FIND_FROMSTART = 0x00400000
LOCALE_USER_DEFAULT = 0x0400
CP_ACP = 0
CSTR_EQUAL = 2

INSTR_MODES = ("window", "nls_find")
STRCONV_MODES = ("ansi_roundtrip", "unicode")
DICT_MODES = ("text_compare", "ignore_case")
DEFAULT_TRIM_CHARS = " \u3000"


# ---------------------------------------------------------------------------
# VBA の小さな関数
# ---------------------------------------------------------------------------
def nz(value: Any, default: Any = "") -> Any:
    """Nz(v, D): Null / Empty のとき D。"""
    return default if value is None else value


def cstr_nz(value: Optional[str]) -> str:
    """CStr(Nz(v, ""))。値は読込時点で VBScript の CStr 済み文字列。"""
    return "" if value is None else value


def vb_split(text: str, delimiter: str) -> List[str]:
    """VBA の Split。空文字列は要素 0 個（UBound=-1）。"""
    if text == "":
        return []
    return text.split(delimiter)


def col_index(value: Optional[int]) -> int:
    """mData(r, Empty) の Empty は 0 として扱われる。"""
    return 0 if value is None else value


# ---------------------------------------------------------------------------
# 比較エンジン
# ---------------------------------------------------------------------------
class TextEngine:
    name = "base"

    def __init__(self, instr_mode: str = "window", strconv_mode: str = "ansi_roundtrip",
                 trim_chars: str = DEFAULT_TRIM_CHARS, dict_mode: str = "text_compare"):
        if instr_mode not in INSTR_MODES:
            raise ValueError("instr_mode は %s のいずれか" % (INSTR_MODES,))
        if strconv_mode not in STRCONV_MODES:
            raise ValueError("strconv_mode は %s のいずれか" % (STRCONV_MODES,))
        if dict_mode not in DICT_MODES:
            raise ValueError("dict_mode は %s のいずれか" % (DICT_MODES,))
        self.instr_mode = instr_mode
        self.strconv_mode = strconv_mode
        self.trim_chars = trim_chars
        self.dict_mode = dict_mode

    # StrComp(a, b, vbTextCompare) → -1 / 0 / 1
    def compare(self, a: str, b: str) -> int:
        raise NotImplementedError

    # InStr(1, hay, needle, vbTextCompare) → 1 始まりの位置、無ければ 0
    def instr(self, hay: str, needle: str) -> int:
        # VBA の InStr: string1 が空 → 0、string2 が空 → start（この順で判定）
        if hay == "":
            return 0
        if needle == "":
            return 1
        if self.instr_mode == "window":
            return self._instr_window(hay, needle)
        return self._instr_find(hay, needle)

    def _instr_window(self, hay: str, needle: str) -> int:
        raise NotImplementedError

    def _instr_find(self, hay: str, needle: str) -> int:
        raise NotImplementedError

    # StrConv(s, vbNarrow)
    def strconv_narrow(self, text: str) -> str:
        raise NotImplementedError

    # Trim(s)
    def trim(self, text: str) -> str:
        return text.strip(self.trim_chars)

    def equals(self, a: str, b: str) -> bool:
        return self.compare(a, b) == 0

    # Scripting.Dictionary（CompareMode = vbTextCompare）のキー比較
    def dict_equals(self, a: str, b: str) -> bool:
        if self.dict_mode == "text_compare":
            return self.compare(a, b) == 0
        return self._ignore_case_equals(a, b)

    def _ignore_case_equals(self, a: str, b: str) -> bool:
        return a.lower() == b.lower()

    def describe(self) -> Dict[str, Any]:
        return {
            "engine": self.name,
            "instr_mode": self.instr_mode,
            "strconv_mode": self.strconv_mode,
            "dict_mode": self.dict_mode,
            "trim_chars": [("U+%04X" % ord(c)) for c in self.trim_chars],
        }


class WindowsNlsEngine(TextEngine):
    """Windows NLS API を使う本番用エンジン（VBA と同じ API）。"""

    name = "windows-nls"

    def __init__(self, locale_name: str = "", instr_mode: str = "window",
                 strconv_mode: str = "ansi_roundtrip", trim_chars: str = DEFAULT_TRIM_CHARS,
                 dict_mode: str = "text_compare"):
        super().__init__(instr_mode, strconv_mode, trim_chars, dict_mode)
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        vp = ctypes.c_void_p
        self._cmp = k32.CompareStringEx
        self._cmp.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, vp, ctypes.c_int, vp, ctypes.c_int, vp, vp, wintypes.LPARAM]
        self._cmp.restype = ctypes.c_int
        self._find = k32.FindNLSStringEx
        self._find.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, vp, ctypes.c_int, vp, ctypes.c_int,
                               ctypes.POINTER(ctypes.c_int), vp, vp, wintypes.LPARAM]
        self._find.restype = ctypes.c_int
        self._map = k32.LCMapStringEx
        self._map.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, vp, ctypes.c_int, vp, ctypes.c_int, vp, vp, wintypes.LPARAM]
        self._map.restype = ctypes.c_int
        self._mapa = k32.LCMapStringA
        self._mapa.argtypes = [wintypes.DWORD, wintypes.DWORD, vp, ctypes.c_int, vp, ctypes.c_int]
        self._mapa.restype = ctypes.c_int
        self._w2m = k32.WideCharToMultiByte
        self._w2m.argtypes = [wintypes.UINT, wintypes.DWORD, vp, ctypes.c_int, vp, ctypes.c_int, vp, vp]
        self._w2m.restype = ctypes.c_int
        self._m2w = k32.MultiByteToWideChar
        self._m2w.argtypes = [wintypes.UINT, wintypes.DWORD, vp, ctypes.c_int, vp, ctypes.c_int]
        self._m2w.restype = ctypes.c_int
        self._lcid_of = k32.LocaleNameToLCID
        self._lcid_of.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        self._lcid_of.restype = wintypes.DWORD
        self.locale_name = locale_name or None
        self.lcid = LOCALE_USER_DEFAULT
        if self.locale_name:
            lcid = self._lcid_of(self.locale_name, 0)
            if not lcid:
                raise OSError("ロケール名が正しくありません: %s" % self.locale_name)
            self.lcid = lcid
        # 動作確認（失敗時は OSError → 呼び出し側で判断）
        self.compare("a", "A")

    def _wbuf(self, text: str):
        data = text.encode("utf-16-le", "surrogatepass")
        n = len(data) // 2
        buf = self._ct.create_string_buffer(data + b"\x00\x00", len(data) + 2)
        return buf, n

    def _err(self, func: str) -> OSError:
        code = self._ct.get_last_error()
        return OSError(code, "%s が失敗しました（GetLastError=%d）" % (func, code))

    def compare(self, a: str, b: str) -> int:
        ba, na = self._wbuf(a)
        bb, nb = self._wbuf(b)
        addr = self._ct.addressof
        r = self._cmp(self.locale_name, VB_TEXT_COMPARE_FLAGS, addr(ba), na if na else -1,
                      addr(bb), nb if nb else -1, None, None, 0)
        if r == 0:
            raise self._err("CompareStringEx")
        return r - CSTR_EQUAL

    def _ignore_case_equals(self, a: str, b: str) -> bool:
        ba, na = self._wbuf(a)
        bb, nb = self._wbuf(b)
        addr = self._ct.addressof
        r = self._cmp(self.locale_name, NORM_IGNORECASE, addr(ba), na if na else -1,
                      addr(bb), nb if nb else -1, None, None, 0)
        if r == 0:
            raise self._err("CompareStringEx")
        return r == CSTR_EQUAL

    def _instr_window(self, hay: str, needle: str) -> int:
        hb, hn = self._wbuf(hay)
        nb, nn = self._wbuf(needle)
        if nn > hn:
            return 0
        base = self._ct.addressof(hb)
        naddr = self._ct.addressof(nb)
        for i in range(hn - nn + 1):
            r = self._cmp(self.locale_name, VB_TEXT_COMPARE_FLAGS, base + 2 * i, nn, naddr, nn, None, None, 0)
            if r == 0:
                raise self._err("CompareStringEx")
            if r == CSTR_EQUAL:
                return i + 1
        return 0

    def _instr_find(self, hay: str, needle: str) -> int:
        hb, hn = self._wbuf(hay)
        nb, nn = self._wbuf(needle)
        found = self._ct.c_int(0)
        self._ct.set_last_error(0)
        idx = self._find(self.locale_name, FIND_FROMSTART | VB_TEXT_COMPARE_FLAGS,
                         self._ct.addressof(hb), hn, self._ct.addressof(nb), nn,
                         self._ct.byref(found), None, None, 0)
        if idx < 0 and self._ct.get_last_error() != 0:   # 0 = 正常終了で見つからない
            raise self._err("FindNLSStringEx")
        return idx + 1 if idx >= 0 else 0

    def strconv_narrow(self, text: str) -> str:
        if text == "":
            return ""
        if self.strconv_mode == "unicode":
            return self._narrow_unicode(text)
        return self._narrow_ansi(text)

    def _narrow_unicode(self, text: str) -> str:
        src, n = self._wbuf(text)
        addr = self._ct.addressof
        size = self._map(self.locale_name, LCMAP_HALFWIDTH, addr(src), n, None, 0, None, None, 0)
        if size <= 0:
            raise self._err("LCMapStringEx")
        dst = self._ct.create_string_buffer(size * 2)
        size = self._map(self.locale_name, LCMAP_HALFWIDTH, addr(src), n, addr(dst), size, None, None, 0)
        if size <= 0:
            raise self._err("LCMapStringEx")
        return dst.raw[: size * 2].decode("utf-16-le", "surrogatepass")

    def _narrow_ansi(self, text: str) -> str:
        """Unicode → ANSI(既定コードページ) → LCMapStringA → Unicode。

        VBA の StrConv(vbNarrow) は ANSI 経由で変換されるため、
        Shift_JIS に無い文字は '?' などへ置き換わる（その挙動も再現する）。
        """
        ct = self._ct
        src, n = self._wbuf(text)
        mb_len = self._w2m(CP_ACP, 0, ct.addressof(src), n, None, 0, None, None)
        if mb_len <= 0:
            raise self._err("WideCharToMultiByte")
        mb = ct.create_string_buffer(mb_len)
        self._w2m(CP_ACP, 0, ct.addressof(src), n, ct.addressof(mb), mb_len, None, None)
        size = self._mapa(self.lcid, LCMAP_HALFWIDTH, ct.addressof(mb), mb_len, None, 0)
        if size <= 0:
            raise self._err("LCMapStringA")
        out = ct.create_string_buffer(size)
        size = self._mapa(self.lcid, LCMAP_HALFWIDTH, ct.addressof(mb), mb_len, ct.addressof(out), size)
        wlen = self._m2w(CP_ACP, 0, ct.addressof(out), size, None, 0)
        if wlen <= 0:
            raise self._err("MultiByteToWideChar")
        wbuf = ct.create_string_buffer(wlen * 2)
        self._m2w(CP_ACP, 0, ct.addressof(out), size, ct.addressof(wbuf), wlen)
        return wbuf.raw[: wlen * 2].decode("utf-16-le", "surrogatepass")

    def describe(self) -> Dict[str, Any]:
        d = super().describe()
        d["locale"] = self.locale_name or "(ユーザー既定)"
        return d


# ---------------------------------------------------------------------------
# 非 Windows 用の近似エンジン（開発・テスト用）
# ---------------------------------------------------------------------------
def _build_halfwidth_tables():
    to_half: Dict[str, str] = {}
    to_full: Dict[str, str] = {}
    for cp in range(0xFF61, 0xFFA0):
        h = chr(cp)
        f = unicodedata.normalize("NFKC", h)
        if len(f) == 1 and f not in to_half:
            to_half[f] = h
        to_full[h] = f
    for base_cp in range(0xFF61, 0xFF9E):
        base = chr(base_cp)
        for mark in ("ﾞ", "ﾟ"):
            composed = unicodedata.normalize("NFKC", base + mark)
            if len(composed) == 1:
                to_half.setdefault(composed, base + mark)
    to_half["゛"] = "ﾞ"  # ゛
    to_half["゜"] = "ﾟ"  # ゜
    to_half["\u3099"] = "ﾞ"
    to_half["\u309a"] = "ﾟ"
    for cp in range(0xFF01, 0xFF5F):
        to_half[chr(cp)] = chr(cp - 0xFEE0)
    to_half["\u3000"] = " "
    for full, half in (("￠", "¢"), ("￡", "£"), ("￢", "¬"),
                       ("￣", "¯"), ("￤", "¦"), ("￥", "¥"),
                       ("￦", "₩"), ("’", "'"), ("”", '"'), ("‘", "`")):
        to_half[full] = half
    return to_half, to_full


_TO_HALF, _HALF_TO_FULL = _build_halfwidth_tables()

# Windows の cp932 ベストフィット変換のうち、よく現れるものだけを近似
_CP932_BESTFIT = {
    "〜": "～", "−": "－", "‖": "∥", "¢": "￠",
    "£": "￡", "¬": "￢", "¥": "\\", "—": "―", "\u00a0": " ",
}


def _fold_width(text: str) -> str:
    """全角英数→半角、半角カナ→全角カナ（濁点結合）。比較用の正規化。"""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        cp = ord(ch)
        if 0xFF01 <= cp <= 0xFF5E:
            out.append(chr(cp - 0xFEE0))
        elif ch == "\u3000":
            out.append(" ")
        elif 0xFF61 <= cp <= 0xFF9F:
            if i + 1 < n and text[i + 1] in ("ﾞ", "ﾟ"):
                composed = unicodedata.normalize("NFKC", ch + text[i + 1])
                if len(composed) == 1:
                    out.append(composed)
                    i += 2
                    continue
            out.append(_HALF_TO_FULL.get(ch, ch))
        elif 0xFFE0 <= cp <= 0xFFE6:
            out.append(unicodedata.normalize("NFKC", ch))
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _fold_kana(text: str) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        if 0x3041 <= cp <= 0x3096 or cp in (0x309D, 0x309E):
            out.append(chr(cp + 0x60))
        else:
            out.append(ch)
    return "".join(out)


def _strip_voicing(text: str) -> str:
    d = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in d if c not in ("\u3099", "\u309a")))


class FallbackEngine(TextEngine):
    """Windows 以外で使う近似（並び順・StrConv の細部は Windows と一致しない場合あり）。"""

    name = "fallback"

    def _norm(self, text: str) -> str:
        return _fold_kana(_fold_width(text)).lower()

    def _key(self, text: str):
        n = self._norm(text)
        return (_strip_voicing(n), n)

    def compare(self, a: str, b: str) -> int:
        ka, kb = self._key(a), self._key(b)
        return (ka > kb) - (ka < kb)

    def _instr_window(self, hay: str, needle: str) -> int:
        nn = len(needle)
        target = self._norm(needle)
        for i in range(len(hay) - nn + 1):
            if self._norm(hay[i:i + nn]) == target:
                return i + 1
        return 0

    def _instr_find(self, hay: str, needle: str) -> int:
        # 近似: 正規化した文字列どうしで探す（位置は目安。一致の有無だけが使われる）
        idx = self._norm(hay).find(self._norm(needle))
        return idx + 1 if idx >= 0 else 0

    def strconv_narrow(self, text: str) -> str:
        if self.strconv_mode == "ansi_roundtrip":
            chars = []
            for ch in text:
                ch = _CP932_BESTFIT.get(ch, ch)
                try:
                    ch.encode("cp932")
                    chars.append(ch)
                except UnicodeEncodeError:
                    chars.append("?" * (2 if ord(ch) > 0xFFFF else 1))
            text = "".join(chars)
        return "".join(_TO_HALF.get(ch, ch) for ch in text)


def narrow_alnum(text: str) -> str:
    """全角の英数字・記号・空白だけを半角にする（カタカナや「、」はそのまま）。"""
    out = []
    for ch in text:
        cp = ord(ch)
        if 0xFF01 <= cp <= 0xFF5E:
            out.append(chr(cp - 0xFEE0))
        elif ch == "\u3000":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def create_engine(locale_name: str = "", instr_mode: str = "window", strconv_mode: str = "ansi_roundtrip",
                  trim_chars: str = DEFAULT_TRIM_CHARS, prefer: str = "auto",
                  dict_mode: str = "text_compare") -> TextEngine:
    """本番（Windows）は WindowsNlsEngine、それ以外は FallbackEngine。"""
    if prefer == "fallback" or os.name != "nt":
        return FallbackEngine(instr_mode, strconv_mode, trim_chars, dict_mode)
    try:
        return WindowsNlsEngine(locale_name, instr_mode, strconv_mode, trim_chars, dict_mode)
    except (OSError, AttributeError):
        if prefer == "windows":
            raise
        return FallbackEngine(instr_mode, strconv_mode, trim_chars, dict_mode)


# ---------------------------------------------------------------------------
# Scripting.Dictionary（CompareMode = vbTextCompare）互換
# ---------------------------------------------------------------------------
class VbaDictionary:
    """mFieldMap 相当。

    * キー比較は vbTextCompare（全角半角・大小・かなカナを区別しない）。
    * ``item()`` は存在しないキーを読むと Empty 値でキーを自動追加する
      （Scripting.Dictionary の仕様）。戻り値 None は Empty を表す。
    """

    def __init__(self, engine: TextEngine):
        self._engine = engine
        self._keys: List[str] = []
        self._values: List[Optional[int]] = []

    def _find(self, key: str) -> int:
        for i, k in enumerate(self._keys):
            if self._engine.dict_equals(k, key):
                return i
        return -1

    def set(self, key: str, value: Optional[int]) -> None:
        i = self._find(key)
        if i < 0:
            self._keys.append(key)
            self._values.append(value)
        else:
            self._values[i] = value

    def exists(self, key: str) -> bool:
        return self._find(key) >= 0

    def item(self, key: str) -> Optional[int]:
        i = self._find(key)
        if i < 0:
            self._keys.append(key)
            self._values.append(None)
            return None
        return self._values[i]

    def keys(self) -> List[str]:
        return list(self._keys)


# ---------------------------------------------------------------------------
# 並べ替え
# ---------------------------------------------------------------------------
def stable_sort_rows(rows: Sequence[List[Optional[str]]], col: int, engine: TextEngine) -> List[List[Optional[str]]]:
    """LoadFromAccdb の挿入ソートと同じ結果（安定ソート・StrComp vbTextCompare）。"""
    def cmp(a: List[Optional[str]], b: List[Optional[str]]) -> int:
        return engine.compare(cstr_nz(a[col]), cstr_nz(b[col]))
    return sorted(rows, key=cmp_to_key(cmp))


def vba_insertion_sort(rows: Sequence[List[Optional[str]]], col: int, engine: TextEngine) -> List[List[Optional[str]]]:
    """VBA の挿入ソートを 1 行ずつ移植したもの（検証用。件数が多いと遅い）。"""
    data = [list(r) for r in rows]
    for si in range(1, len(data)):
        key_val = cstr_nz(data[si][col])
        sj = si - 1
        while sj >= 0:
            if engine.compare(cstr_nz(data[sj][col]), key_val) <= 0:
                break
            data[sj], data[sj + 1] = data[sj + 1], data[sj]
            sj -= 1
    return data
