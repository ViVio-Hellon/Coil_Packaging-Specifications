"""VBA 検証モジュール（modMigrationVerify.bas）を生成する。

テスト用の文字列は、ソースの文字コードに左右されないよう U("FF71 FF9E") の形（コードポイント）で埋め込む。
出力: tools/vba/modMigrationVerify.bas（Shift_JIS / CRLF。VBE でそのままインポートできる）
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "modMigrationVerify.bas"

# 文字列比較・InStr・Dictionary・StrConv・Trim の照合用
TEST_STRINGS = [
    "", " ", "\u3000", "\t", "a", "A", "ａ", "Ａ", "abc", "ABC", "ab", "b", "B", "1", "１", "10", "2",
    "KAGA ELECTRIC", "kaga", "KDL DALIAN", "EVERWIN", "RUSSIA", "-", "co-op", "coop", "(", ")", "（",
    "ｱ", "ア", "あ", "ｶ", "ｶﾞ", "ガ", "が", "カ", "ﾊﾟ", "パ",
    "ｳﾞ", "ヴ", "ｰ", "ー", "ﾞ", "゛", "・", "･",
    "ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ",    # ｱｲｼﾞｰｺｳｷﾞｮｳ(ｶ
    "ｱｻﾀﾞ", "ｱﾍﾞ", "ｱﾒ", "ｱﾗ",
    "ｺｳｷﾞｮｳ", "コウギョウ", "こうぎょう",
    "ﾁﾕｳｺﾞｸ", "チユウ", "ｶ)ｻﾝｷｮｳ",
    "7C0103", "7c0103", "７Ｃ０１０３", " 7C0103 ", "\u30007C0103\u3000",
    "2C1169", "全角", "漢字", "髙", "①", "㈱", "〜", "～", "−", "－",
    "é", "ü", "¥", "￥", "\\", "＼", "’", "”", "\u00a0", "\U0001F600", "\U00020BB7",
    "．", "、", "。", "「", "【■】",
]

# SuperCleanColumn93 の照合用（93 列目の修正履歴の書き方を想定）
REVISION_STRINGS = [
    "20211118 新規", "2021.11.18 改訂", "2021 11 18", "2021,8,3abc", "2021. 8. 3 サイズ4.5",
    "2021 8/13 担当", "2021/ 8/13", "2021/8/13 / 担当", "２０２１．１１．１８\u3000改訂",
    "２０２１、１１、１８", "202111181234", "新規 ２０２１",
    "ポリシート交換", "2022/6/16担当 新規登録", "21/11/18",
    "2021／11／18", "2021-11-18", "2021年11月18日", "  2021.1.1", "2021..1..1", "2021 .1. 1x",
    "2021/1/1\n2022/2/2 改訂", "é 2021", "\U0001F600 2021.1.1", "2021.1.1 〜サイズ",
    "abc", "ＡＢＣ １２３", "2021\u30001\u30001",
]

# FilterLB1 の照合用（実データの先頭文字なども VBA 側で追加する）
FIXED_KEYWORDS = [
    "", "K", "k", "Ｋ", "ｋ", "KAGA", "kaga", "ｶ", "カ", "か", "ｶﾞ", "ガ",
    "ｺｳｷﾞｮｳ", "コウギョウ", "こうぎょう",
    "ｷﾞ", "ギ", "ｷ", "(ｶ", "ｶ)", "（", "ﾁﾕｳｺﾞｸ",
    "チユウゴク", "ちゆうごく", "ｰ", "ー", " ", "\u3000",
    "zzzz", "ｱｲｼﾞｰ", "アイジー", "ﾞ", "ﾊﾟ", "パ",
    "RUSSIA", "russia", "ＲＵＳＳＩＡ", "ELEC", "C ",
]

# DeleteRowsWithMultipleConditions の照合用シート（列番号: 値）
# 1 列目に行の目印、6/12/88 列目が判定対象、89/93 列目は RemoveDuplicates で動かないことの確認用
DELETE_ROWS = [
    {1: "header", 6: "F", 12: "L", 88: "KEY", 89: "C89", 93: "C93"},
    {1: "keep1", 6: "x", 12: "コイル", 88: "7C0103", 89: "a89", 93: "a93"},
    {1: "blank88", 6: "x", 12: "コイル", 88: "", 89: "b89"},
    {1: "stars", 6: "x", 12: "コイル", 88: " **** "},
    {1: "blank6", 6: " ", 12: "コイル", 88: "K2"},
    {1: "fw6", 6: "\u3000", 12: "コイル", 88: "K3"},
    {1: "half12", 6: "x", 12: "ｺｲﾙ", 88: "K4"},
    {1: "space12", 6: "x", 12: "コイル ", 88: "K5"},
    {1: "fwspace12", 6: "x", 12: "コイル\u3000", 88: "K5b"},
    {1: "ita", 6: "x", 12: "板", 88: "K6"},
    {1: "dup_lower", 6: "x", 12: "コイル", 88: "7c0103", 89: "dup89", 93: "dup93"},
    {1: "dup_fw", 6: "x", 12: "コイル", 88: "７Ｃ０１０３", 89: "fw89"},
    {1: "dup_space", 6: "x", 12: "コイル", 88: "7C0103 ", 89: "sp89"},
    {1: "keep2", 6: "x", 12: "コイル", 88: "2C0001", 89: "k2_89", 93: "k2_93"},
    {1: "keep2dup", 6: "x", 12: "コイル", 88: "2C0001", 89: "k2d_89"},
    {1: "keep3", 6: "x", 12: "コイル", 88: "1C1244", 93: "k3_93"},
    {1: "below", 6: "", 12: "板", 88: "", 89: "below89"},
]


def vba_str(s: str) -> str:
    """VBA の式として文字列を表す（ASCII 以外は U() で埋め込む）。"""
    if s == "":
        return '""'
    if all(32 <= ord(c) < 127 for c in s):
        return '"' + s.replace('"', '""') + '"'
    return 'U("%s")' % " ".join("%X" % ord(c) for c in s)


def collection_func(name: str, values) -> str:
    lines = ["Private Function %s() As Collection" % name, "    Dim c As New Collection"]
    for v in values:
        lines.append("    c.Add %s" % vba_str(v))
    lines += ["    Set %s = c" % name, "End Function", ""]
    return "\n".join(lines)


def delete_sheet_sub() -> str:
    lines = ["Private Sub BuildDeleteSheet(ws As Object)"]
    for r, row in enumerate(DELETE_ROWS, start=1):
        pairs = ", ".join("%d, %s" % (c, vba_str(v)) for c, v in sorted(row.items()))
        lines.append("    PutCells ws, %d, Array(%s)" % (r, pairs))
    lines += ["End Sub", ""]
    return "\n".join(lines)


TEMPLATE = r'''Attribute VB_Name = "modMigrationVerify"
'================================================================
' modMigrationVerify … Python（Web 版）移植の検証用
'   VBA を実際に動かした結果（基準データ）をテキストに書き出します。
'
' 使い方
'   1) coilmaster フォームがあるブックに、このファイルをインポート
'      （VBE → ファイル → ファイルのインポート）
'   2) coilmaster フォームを閉じてから、マクロ ExportGoldenAll を実行
'      ・開いたままだと検索中の状態などを拾うため、マクロ側でも閉じてから開き直します
'      ・途中で整備マクロの完了メッセージが 2 回出ます。OK を押してください
'      ・元のブックと Access には書き込みません
'        （整備マクロは新しい一時ブックで実行し、保存せずに閉じます）
'   3) ブックと同じフォルダーに golden_yyyymmdd_hhmmss フォルダーができます
'   4) Python 側で照合:  python tools\verify_against_vba.py "<そのフォルダー>"
'
'   取込前の実データでも確認したい場合は、そのシートを選んだ状態で
'   ExportGoldenFromActiveSheet を実行してください（シートは一時ブックへコピーして処理）。
'
' このファイルは tools\vba\build_verify_module.py で生成しています。
'================================================================
Option Explicit

Private gDir As String
Private gFso As Object

Public Sub ExportGoldenAll()
    Dim t As Double
    t = Timer
    StartDir "golden_"
    WriteMeta
    Status "文字列関数"
    ExportFunctionGolden
    Status "整備マクロ"
    ExportCleaningGolden
    Status "coilmaster 画面"
    ExportFormGolden
    Application.StatusBar = False
    MsgBox "基準データを書き出しました（" & Format(Timer - t, "0") & " 秒）" & vbCrLf & gDir, vbInformation, "移植検証"
End Sub

Public Sub ExportGoldenFromActiveSheet()
    Dim ws As Object, wb As Object, maxCol As Long
    On Error GoTo EH
    StartDir "golden_sheet_"
    WriteMeta
    ActiveSheet.Copy
    Set ws = ActiveSheet
    Set wb = ws.Parent
    maxCol = ws.UsedRange.Column + ws.UsedRange.Columns.Count - 1
    If maxCol < 95 Then maxCol = 95
    DumpSheet ws, "sheet_in.tsv", maxCol
    ws.Activate
    DeleteRowsWithMultipleConditions
    DumpSheet ws, "sheet_after_delete.tsv", maxCol
    ws.Activate
    SuperCleanColumn93
    DumpSheet ws, "sheet_out.tsv", maxCol
    wb.Close SaveChanges:=False
    MsgBox "シートの基準データを書き出しました" & vbCrLf & gDir, vbInformation, "移植検証"
    Exit Sub
EH:
    WriteError "ExportGoldenFromActiveSheet", Err.Number, Err.Description
    MsgBox "エラー: " & Err.Description, vbExclamation, "移植検証"
End Sub

'---------------------------------------------------------------- 共通
Private Sub StartDir(ByVal prefix As String)
    Set gFso = CreateObject("Scripting.FileSystemObject")
    gDir = ThisWorkbook.Path & "\" & prefix & Format(Now, "yyyymmdd_hhmmss")
    gFso.CreateFolder gDir
End Sub

Private Sub Status(ByVal s As String)
    Application.StatusBar = "移植検証: " & s & " を出力中…"
    DoEvents
End Sub

Private Function OpenOut(ByVal name As String) As Object
    Set OpenOut = gFso.CreateTextFile(gDir & "\" & name, True, True)
End Function

Private Sub WriteError(ByVal where As String, ByVal num As Long, ByVal desc As String)
    Dim ts As Object
    On Error Resume Next
    Set ts = gFso.OpenTextFile(gDir & "\errors.tsv", 8, True, -1)
    ts.Write where & vbTab & num & vbTab & Esc(desc) & vbLf
    ts.Close
End Sub

Private Function U(ByVal hexList As String) As String
    Dim parts() As String, i As Long, cp As Double, s As String
    If Len(hexList) = 0 Then Exit Function
    parts = Split(hexList, " ")
    For i = 0 To UBound(parts)
        cp = Val("&H" & parts(i) & "&")
        If cp > 65535 Then
            cp = cp - 65536
            s = s & ChrW(55296 + Int(cp / 1024)) & ChrW(56320 + (cp - Int(cp / 1024) * 1024))
        Else
            s = s & ChrW(CLng(cp))
        End If
    Next
    U = s
End Function

Private Function Esc(ByVal s As String) As String
    s = Replace(s, "\", "\\")
    s = Replace(s, vbTab, "\t")
    s = Replace(s, vbCr, "\r")
    s = Replace(s, vbLf, "\n")
    Esc = s
End Function

Private Function EscV(ByVal v As Variant) As String
    If IsNull(v) Then
        EscV = "\N"
    ElseIf IsEmpty(v) Then
        EscV = ""
    ElseIf IsError(v) Then
        EscV = "\#ERR"
    Else
        EscV = Esc(CStr(v))
    End If
End Function

Private Sub WriteMeta()
    Dim ts As Object
    Set ts = OpenOut("meta.tsv")
    ts.Write "exported_at" & vbTab & Format(Now, "yyyy/mm/dd hh:nn:ss") & vbLf
    ts.Write "excel_version" & vbTab & Application.Version & vbLf
    ts.Write "os" & vbTab & Esc(Application.OperatingSystem) & vbLf
    ts.Write "workbook" & vbTab & Esc(ThisWorkbook.FullName) & vbLf
    ts.Write "ui_language" & vbTab & Application.LanguageSettings.LanguageID(2) & vbLf
    ts.Write "module_version" & vbTab & "1" & vbLf
    ts.Close
End Sub

'---------------------------------------------------------------- 文字列関数
Private Function DictExists(ByVal k1 As String, ByVal k2 As String) As String
    Dim d As Object
    Set d = CreateObject("Scripting.Dictionary")
    d.CompareMode = 1
    d(k1) = 1
    If d.Exists(k2) Then DictExists = "1" Else DictExists = "0"
End Function

Private Sub ExportFunctionGolden()
    Dim c As Collection, a As Variant, b As Variant, ts As Object
    On Error GoTo EH
    Set c = TestStrings()
    Set ts = OpenOut("compare.tsv")
    For Each a In c
        For Each b In c
            ts.Write Esc(CStr(a)) & vbTab & Esc(CStr(b)) & vbTab & StrComp(a, b, vbTextCompare) & vbTab & _
                     InStr(1, a, b, vbTextCompare) & vbTab & StrComp(a, b, vbBinaryCompare) & vbTab & _
                     DictExists(CStr(a), CStr(b)) & vbLf
        Next
    Next
    ts.Close
    Set ts = OpenOut("strconv_trim.tsv")
    For Each a In c
        ts.Write Esc(CStr(a)) & vbTab & Esc(StrConv(a, vbNarrow)) & vbTab & Esc(Trim(a)) & vbLf
    Next
    ts.Close
    Exit Sub
EH:
    WriteError "ExportFunctionGolden", Err.Number, Err.Description
End Sub

'---------------------------------------------------------------- 整備マクロ
Private Sub PutCells(ws As Object, ByVal r As Long, ByVal pairs As Variant)
    Dim i As Long
    For i = LBound(pairs) To UBound(pairs) Step 2
        ws.Cells(r, pairs(i)).Value = pairs(i + 1)
    Next
End Sub

Private Sub DumpSheet(ws As Object, ByVal fileName As String, ByVal maxCol As Long)
    Dim lastR As Long, data As Variant, r As Long, c As Long, ts As Object, line As String
    lastR = ws.UsedRange.Row + ws.UsedRange.Rows.Count - 1
    If lastR < 1 Then lastR = 1
    data = ws.Range(ws.Cells(1, 1), ws.Cells(lastR, maxCol)).Value
    Set ts = OpenOut(fileName)
    For r = 1 To lastR
        line = CStr(r)
        For c = 1 To maxCol
            line = line & vbTab & EscV(data(r, c))
        Next
        ts.Write line & vbLf
    Next
    ts.Close
End Sub

Private Sub ExportCleaningGolden()
    Dim wb As Object, ws As Object, c As Collection, v As Variant, r As Long, ts As Object
    On Error GoTo EH
    ' --- SuperCleanColumn93（文字列のまま比較するため 93 列目は文字列書式） ---
    Set wb = Workbooks.Add(-4167)
    Set ws = wb.Worksheets(1)
    ws.Columns(93).NumberFormat = "@"
    ws.Cells(1, 93).Value = "C93"
    Set c = RevisionStrings()
    r = 1
    For Each v In c
        r = r + 1
        ws.Cells(r, 93).Value = v
    Next
    ws.Activate
    SuperCleanColumn93
    Set ts = OpenOut("clean93.tsv")
    r = 1
    For Each v In c
        r = r + 1
        ts.Write Esc(CStr(v)) & vbTab & EscV(ws.Cells(r, 93).Value) & vbLf
    Next
    ts.Close
    wb.Close SaveChanges:=False

    ' --- DeleteRowsWithMultipleConditions ---
    Set wb = Workbooks.Add(-4167)
    Set ws = wb.Worksheets(1)
    ws.Range(ws.Cells(1, 1), ws.Cells(100, 95)).NumberFormat = "@"
    BuildDeleteSheet ws
    DumpSheet ws, "deleterows_in.tsv", 95
    ws.Activate
    DeleteRowsWithMultipleConditions
    DumpSheet ws, "deleterows_out.tsv", 95
    wb.Close SaveChanges:=False
    Exit Sub
EH:
    WriteError "ExportCleaningGolden", Err.Number, Err.Description
    On Error Resume Next
    If Not wb Is Nothing Then wb.Close SaveChanges:=False
End Sub

'---------------------------------------------------------------- coilmaster 画面
Private Function RowKey(lb As Object, ByVal i As Long, ByVal cols As Long) As String
    Dim c As Long, s As String
    For c = 0 To cols - 1
        If c > 0 Then s = s & vbTab
        s = s & EscV(lb.List(i, c))
    Next
    RowKey = s
End Function

Private Function CaptionsLine() As String
    Dim names As Variant, k As Long, s As String
    names = Array("lbl_v_0", "lbl_v_1", "lbl_v_2", "lbl_v_3", "lbl_v_4", "lbl_v_5", "lbl_v_6", "lbl_v_7", _
                  "lbl_v_8", "lbl_v_9", "lbl_v_url", "lbl_v_11", "lbl_v_12", "lbl_v_13")
    For k = 0 To UBound(names)
        If k > 0 Then s = s & vbTab
        s = s & Esc(coilmaster.Controls(names(k)).Caption)
    Next
    CaptionsLine = s
End Function

Private Function MapToInitial(lb As Object, initial() As String, ByVal n As Long) As String
    Dim i As Long, p As Long, key As String, s As String
    p = 0
    For i = 0 To lb.ListCount - 1
        key = RowKey(lb, i, 3)
        Do While p < n
            If initial(p) = key Then Exit Do
            p = p + 1
        Loop
        If i > 0 Then s = s & ","
        If p >= n Then
            s = s & "?"
        Else
            s = s & p
            p = p + 1
        End If
    Next
    MapToInitial = s
End Function

Private Sub AddKw(c As Collection, seen As Object, ByVal s As String)
    If Not seen.Exists(s) Then
        seen.Add s, 1
        c.Add s
    End If
End Sub

Private Function Keywords(lb1 As Object) As Collection
    Dim c As New Collection, seen As Object, i As Long, s As String, v As Variant
    Set seen = CreateObject("Scripting.Dictionary")
    For Each v In FixedKeywords()
        AddKw c, seen, CStr(v)
    Next
    For i = 0 To lb1.ListCount - 1
        If c.Count >= 300 Then Exit For
        s = CStr(lb1.List(i, 0) & "")
        If Len(s) >= 1 Then AddKw c, seen, Left$(s, 1)
        If Len(s) >= 4 Then AddKw c, seen, Mid$(s, 2, 3)
    Next
    Set Keywords = c
End Function

Private Sub CloseOpenCoilmaster()
    Dim i As Long
    For i = UserForms.Count - 1 To 0 Step -1
        If UserForms(i).Name = "coilmaster" Then Unload UserForms(i)
    Next
End Sub

Private Sub ExportFormGolden()
    Dim lb1 As Object, lb2 As Object, tx As Object, ts As Object, ts2 As Object
    Dim i As Long, n As Long, k As Long, kws As Collection, kw As Variant, initial() As String
    On Error GoTo EH
    CloseOpenCoilmaster
    Load coilmaster
    coilmaster.Show vbModeless
    Set lb1 = coilmaster.Controls("lbCoil")
    Set tx = coilmaster.Controls("txSearch")
    On Error Resume Next
    Set lb2 = coilmaster.Controls("lbCoilFilter")
    On Error GoTo EH

    n = lb1.ListCount
    If n > 0 Then
        ReDim initial(0 To n - 1)
    Else
        ReDim initial(0 To 0)
    End If
    Set ts = OpenOut("lb1_initial.tsv")
    For i = 0 To n - 1
        initial(i) = RowKey(lb1, i, 3)
        ts.Write i & vbTab & initial(i) & vbLf
    Next
    ts.Close

    Set ts = OpenOut("lb2.tsv")
    If Not lb2 Is Nothing Then
        For i = 0 To lb2.ListCount - 1
            ts.Write i & vbTab & RowKey(lb2, i, 2) & vbLf
        Next
    End If
    ts.Close

    Set ts = OpenOut("details.tsv")
    ts.Write "0" & vbTab & "-1" & vbTab & CaptionsLine() & vbLf
    lb1.ListIndex = -1
    For i = 0 To n - 1
        lb1.ListIndex = i
        ts.Write "1" & vbTab & i & vbTab & CaptionsLine() & vbLf
        If i Mod 50 = 0 Then
            ResetDebugLog
            Status "詳細(LB1) " & i & "/" & n
        End If
    Next
    If Not lb2 Is Nothing Then
        lb2.ListIndex = -1
        For i = 0 To lb2.ListCount - 1
            lb2.ListIndex = i
            ts.Write "2" & vbTab & i & vbTab & CaptionsLine() & vbLf
        Next
    End If
    ts.Close

    Set kws = Keywords(lb1)
    Set ts = OpenOut("filter.tsv")
    Set ts2 = OpenOut("filter_select.tsv")
    k = 0
    For Each kw In kws
        ' 前のキーワードで選んだ行を外しておく（同じ検索文字のときも先頭行の選択で必ず Change が起きるように）
        lb1.ListIndex = -1
        tx.Text = kw
        ts.Write k & vbTab & Esc(CStr(kw)) & vbTab & lb1.ListCount & vbTab & MapToInitial(lb1, initial, n) & vbLf
        If lb1.ListCount > 0 Then
            lb1.ListIndex = 0
            ts2.Write k & vbTab & Esc(CStr(kw)) & vbTab & CaptionsLine() & vbLf
        End If
        k = k + 1
        If k Mod 20 = 0 Then
            ResetDebugLog
            Status "検索 " & k & "/" & kws.Count
        End If
    Next
    ts.Close
    ts2.Close
    tx.Text = ""
    ResetDebugLog
    Unload coilmaster
    Exit Sub
EH:
    WriteError "ExportFormGolden", Err.Number, Err.Description
    On Error Resume Next
    Unload coilmaster
End Sub

'---------------------------------------------------------------- 照合用データ（自動生成）
'''


def main() -> int:
    body = TEMPLATE
    body += collection_func("TestStrings", TEST_STRINGS)
    body += collection_func("RevisionStrings", REVISION_STRINGS)
    body += collection_func("FixedKeywords", FIXED_KEYWORDS)
    body += delete_sheet_sub()
    data = body.replace("\r\n", "\n").replace("\n", "\r\n").encode("cp932")
    OUT.write_bytes(data)
    print("wrote", OUT, len(data), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
