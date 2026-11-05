"""Windows API ヘルパー（ctypes / 標準ライブラリのみ）。

Windows 以外では、テスト・開発用の代替動作を行う。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

IS_WINDOWS = os.name == "nt"

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

ERROR_ALREADY_EXISTS = 183
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259

if IS_WINDOWS:  # pragma: no cover - Windows 専用
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _kernel32.GetProcessTimes.restype = wintypes.BOOL
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL


class NamedLock:
    """同じアプリの同時起動を判定するロック。

    Windows: 名前付きミューテックス（プロセス終了で自動解放）。
    その他 : runtime フォルダーのロックファイル（fcntl）。
    """

    def __init__(self, name: str, lock_dir: Path):
        self.name = name
        self.lock_dir = lock_dir
        self._handle = None
        self._fp = None

    def acquire(self) -> bool:
        if IS_WINDOWS:  # pragma: no cover
            handle = _kernel32.CreateMutexW(None, False, "Local\\" + self.name)
            err = ctypes.get_last_error()
            if not handle:
                raise OSError(err, "CreateMutexW に失敗しました")
            if err == ERROR_ALREADY_EXISTS:
                _kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            return True
        import fcntl

        self.lock_dir.mkdir(parents=True, exist_ok=True)
        fp = open(self.lock_dir / (self.name + ".lock"), "a+")
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fp.close()
            return False
        self._fp = fp
        return True

    def release(self) -> None:
        if self._handle is not None:  # pragma: no cover
            _kernel32.CloseHandle(self._handle)
            self._handle = None
        if self._fp is not None:
            import fcntl

            try:
                fcntl.flock(self._fp.fileno(), fcntl.LOCK_UN)
            finally:
                self._fp.close()
                self._fp = None

    def __enter__(self) -> "NamedLock":
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if IS_WINDOWS:  # pragma: no cover
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            _kernel32.CloseHandle(handle)
    # 自分の子プロセスなら回収する（終了済みの子はゾンビとして残り kill(0) が成功するため）
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open("/proc/%d/stat" % pid, "rb") as fp:
            state = fp.read().rsplit(b")", 1)[-1].split()[0]
        if state in (b"Z", b"X"):
            return False
    except (OSError, IndexError):
        pass
    return True


def process_start_time(pid: int) -> Optional[float]:
    """プロセスが起動した時刻（UNIX 秒）。分からなければ None。

    PID は使い回されるため、「記録した PID のプロセスが本人か」を起動時刻で確かめる。
    Windows は GetProcessTimes（PowerShell・wmic を使わないので速く、ポリシーにも左右されない）。"""
    if pid <= 0:
        return None
    if IS_WINDOWS:  # pragma: no cover
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not _kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                             ctypes.byref(kernel), ctypes.byref(user)):
                return None
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime   # 1601-01-01 からの 100ns
            return ticks / 1e7 - 11644473600.0
        finally:
            _kernel32.CloseHandle(handle)
    try:
        with open("/proc/%d/stat" % pid, "rb") as fp:
            fields = fp.read().rsplit(b")", 1)[-1].split()
        start_ticks = int(fields[19])        # 22 番目の項目 starttime（起動からの clock tick）
        with open("/proc/stat", "rb") as fp:
            btime = next(int(line.split()[1]) for line in fp if line.startswith(b"btime"))
        return btime + start_ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def process_command_line(pid: int) -> Optional[str]:
    """プロセスのコマンドラインを取得する（停止前の本人確認用）。"""
    if IS_WINDOWS:  # pragma: no cover
        ps = [
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "(Get-CimInstance Win32_Process -Filter 'ProcessId=%d').CommandLine" % int(pid),
        ]
        for cmd in (ps, ["wmic", "process", "where", "processid=%d" % int(pid), "get", "commandline", "/value"]):
            try:
                out = subprocess.run(
                    cmd, capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW
                )
            except (OSError, subprocess.SubprocessError):
                continue
            text = _decode_console(out.stdout).strip()
            if text.lower().startswith("commandline="):
                text = text.split("=", 1)[1].strip()
            if text:
                return text
        return None
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as fp:
            return fp.read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    except OSError:
        return None


def _decode_console(data: bytes) -> str:
    for enc in ("utf-8", "cp932", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return ""


def set_clipboard_text(text: str) -> bool:
    """クリップボードへ文字列を設定（ブラウザー側で失敗した場合の最終手段）。"""
    if not IS_WINDOWS:
        return False
    # pragma: no cover - Windows 専用
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    data = (text + "\0").encode("utf-16-le")
    for _ in range(10):
        if _user32.OpenClipboard(None):
            break
        import time

        time.sleep(0.05)
    else:
        return False
    try:
        if not _user32.EmptyClipboard():
            return False
        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            return False
        ctypes.memmove(ptr, data, len(data))
        _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(CF_UNICODETEXT, hmem):
            _kernel32.GlobalFree(hmem)
            return False
        return True
    finally:
        _user32.CloseClipboard()


def shell_open(target: str) -> bool:
    """既定のアプリ（ブラウザー・エクスプローラー）で開く。VBA の WScript.Shell.Run 相当。"""
    if IS_WINDOWS:  # pragma: no cover
        os.startfile(target)  # type: ignore[attr-defined]
        return True
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    try:
        subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def hidden_creationflags() -> int:
    return CREATE_NO_WINDOW if IS_WINDOWS else 0
