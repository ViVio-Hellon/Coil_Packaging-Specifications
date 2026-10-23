'================================================================
' read_access_table.vbs
'   Access テーブルを読み取り、UTF-16 テキストへ書き出す。
'   coilmaster.LoadFromAccdb と同じ接続文字列・SQL・カーソル種別を使う。
'
' 使い方:
'   cscript //nologo //B read_access_table.vbs <DBパス> <テーブル名> <出力ファイル> [<Provider>]
'
' 出力形式（UTF-16LE / 1行1レコード / タブ区切り）:
'   #COILMASTER-DUMP <TAB> 1
'   #FIELDS <TAB> フィールド名...
'   #TYPES  <TAB> ADO型番号...
'   #COUNT  <TAB> RecordCount
'   R <TAB> 値 <TAB> 値 ...   ← 値は CStr() 済み。Null は \N
'   #END
'   失敗時: #ERROR <TAB> 段階 <TAB> Err.Number <TAB> Err.Description <TAB> Err.Source
'
' エスケープ: \ → \\ / TAB → \t / CR → \r / LF → \n / Chr(0) → \0
' 終了コード: 0=成功 2=失敗 9=引数不足
'================================================================
Option Explicit

Dim gOut, gFso

Function Esc(ByVal s)
    s = Replace(s, "\", "\\")
    s = Replace(s, vbTab, "\t")
    s = Replace(s, vbCr, "\r")
    s = Replace(s, vbLf, "\n")
    s = Replace(s, Chr(0), "\0")
    Esc = s
End Function

' VBA の CStr(Nz(値,"")) と同じ変換を、同じ OLE オートメーション層で行う
Function ValueToText(ByVal v)
    Dim t
    On Error Resume Next
    If IsNull(v) Then
        ValueToText = "\N"
        Exit Function
    End If
    If IsEmpty(v) Then
        ValueToText = "\E"
        Exit Function
    End If
    Err.Clear
    If TypeName(v) = "Byte()" Then
        ' VBA の CStr(バイト配列) と同じく、バイト列を UTF-16 の文字列として読む
        t = BytesToText(v)
    Else
        t = CStr(v)
    End If
    If Err.Number <> 0 Then
        Err.Clear
        ValueToText = "\X" & Esc(TypeName(v))
        Exit Function
    End If
    ValueToText = Esc(t)
End Function

Function BytesToText(ByVal b)
    Dim st
    Set st = CreateObject("ADODB.Stream")
    st.Type = 1
    st.Open
    st.Write b
    st.Position = 0
    st.Type = 2
    st.Charset = "unicode"
    BytesToText = st.ReadText
    st.Close
End Function

Sub Fail(ByVal stage, ByVal num, ByVal desc, ByVal src)
    On Error Resume Next
    gOut.Write "#ERROR" & vbTab & stage & vbTab & CStr(num) & vbTab & Esc(CStr(desc)) & vbTab & Esc(CStr(src)) & vbLf
    gOut.Close
    WScript.Quit 2
End Sub

Dim args, dbPath, tblName, outPath, provider
Set args = WScript.Arguments
If args.Count < 3 Then WScript.Quit 9
dbPath = args(0)
tblName = args(1)
outPath = args(2)
provider = "Microsoft.ACE.OLEDB.12.0"
If args.Count >= 4 Then
    If args(3) <> "" Then provider = args(3)
End If

Set gFso = CreateObject("Scripting.FileSystemObject")
Set gOut = gFso.CreateTextFile(outPath, True, True)
gOut.Write "#COILMASTER-DUMP" & vbTab & "1" & vbLf

Dim cn, rs, nf, i, line, v
On Error Resume Next

Set cn = CreateObject("ADODB.Connection")
If Err.Number <> 0 Then Fail "CONNECT", Err.Number, Err.Description, Err.Source
cn.Open "Provider=" & provider & ";Data Source=" & dbPath & ";"
If Err.Number <> 0 Then Fail "CONNECT", Err.Number, Err.Description, Err.Source

Set rs = CreateObject("ADODB.Recordset")
rs.Open "SELECT * FROM [" & tblName & "]", cn, 3, 1
If Err.Number <> 0 Then Fail "OPEN", Err.Number, Err.Description, Err.Source

nf = rs.Fields.Count
line = "#FIELDS"
For i = 0 To nf - 1
    line = line & vbTab & Esc(rs.Fields(i).Name)
Next
gOut.Write line & vbLf
line = "#TYPES"
For i = 0 To nf - 1
    line = line & vbTab & CStr(rs.Fields(i).Type)
Next
gOut.Write line & vbLf
gOut.Write "#COUNT" & vbTab & CStr(rs.RecordCount) & vbLf
If Err.Number <> 0 Then Fail "OPEN", Err.Number, Err.Description, Err.Source

Do While Not rs.EOF
    line = "R"
    For i = 0 To nf - 1
        v = rs.Fields(i).Value
        If Err.Number = 458 Then
            ' VBScript で扱えない型（大きな数値 VT_I8 など）。読込は続け、空欄＋警告にする
            Err.Clear
            line = line & vbTab & "\XUnsupported(" & rs.Fields(i).Type & ")"
        ElseIf Err.Number <> 0 Then
            Fail "READ", Err.Number, Err.Description, Err.Source
        Else
            line = line & vbTab & ValueToText(v)
        End If
    Next
    gOut.Write line & vbLf
    rs.MoveNext
    If Err.Number <> 0 Then Fail "READ", Err.Number, Err.Description, Err.Source
Loop

rs.Close
cn.Close
gOut.Write "#END" & vbLf
gOut.Close
WScript.Quit 0
