Attribute VB_Name = "modCoilMaster"

' ─────────────────────────────────────────
' ■ 標準モジュール-フォーム呼び出し用
' ─────────────────────────────────────────
Sub OpenCoilMaster()
    coilmaster.show vbModeless
End Sub

Sub Open点検表() 'ShowPrintManagerじゃないとだめ
    UFPrintManager.show vbModeless
End Sub

Sub Open写真()
    UserFormSS.show vbModeless
End Sub
'指定の名前のワークシートを追加
Public Sub AddWS(ByRef wsName As String)
Application.DisplayAlerts = False
Dim ws As Worksheet 'ﾜｰｸｼｰﾄ
For Each ws In ThisWorkbook.Worksheets
  If ws.name = wsName Then
    Worksheets(wsName).Delete
    Exit For
  End If
Next ws
ThisWorkbook.Worksheets.Add(Before:=Worksheets(1)).name = wsName '右端に追加
Set ws = Nothing 'ｵﾌﾞｼﾞｪｸﾄの解放
Application.DisplayAlerts = True
End Sub


Sub DeleteRowsWithMultipleConditions()
    Dim ws As Worksheet
    Set ws = ActiveSheet
    
    Dim lastRow As Long
    Dim i As Long
    Dim val88 As String, val6 As String, val12 As String
    
    ' 画面更新を停止して処理を高速化
    Application.ScreenUpdating = False
    
    ' 88列目を基準に最終行を取得
    lastRow = ws.Cells(ws.rows.count, 88).End(xlUp).row
    If lastRow < 2 Then Exit Sub

    ' --- 1. 特定条件の行を「下から順に」削除 ---
    ' 下から上にループすることで、行削除によるズレを防ぎます
    For i = lastRow To 2 Step -1
        ' 各列の値を取得（エラー回避のため文字列として取得）
        val88 = Trim(CStr(ws.Cells(i, 88).value))
        val6 = Trim(CStr(ws.Cells(i, 6).value))
        val12 = Trim(CStr(ws.Cells(i, 12).value))
        
        ' 削除条件の判定
        ' ① 88列目が空白
        ' ② 88列目が「****」
        ' ③ 6列目が空白
        ' ④ 12列目が「コイル」ではない
        If val88 = "" Or val88 = "****" Or val6 = "" Or val12 <> "コイル" Then
            ws.rows(i).Delete
        End If
    Next i

    ' --- 2. 最後に88列目の「重複」を削除 ---
    ' 残ったデータに対して重複チェックをかけます
    lastRow = ws.Cells(ws.rows.count, 88).End(xlUp).row
    If lastRow >= 2 Then
        ' A列(1)から88列目(88)の範囲で、88列目の重複を削除
        ws.Range(ws.Cells(1, 1), ws.Cells(lastRow, 88)).RemoveDuplicates Columns:=88, Header:=xlYes
    End If

    Application.ScreenUpdating = True
    MsgBox "全ての条件（空白・****・コイル以外・重複）の処理が完了しました。"
End Sub

Sub SuperCleanColumn93()
    Dim ws As Worksheet
    Set ws = ActiveSheet
    Dim lastRow As Long
    lastRow = ws.Cells(ws.rows.count, 93).End(xlUp).row
    If lastRow < 2 Then Exit Sub

    Dim i As Long
    Dim txt As String
    Dim regEx As Object
    Set regEx = CreateObject("VBScript.RegExp")

    Application.ScreenUpdating = False

    For i = 2 To lastRow
        txt = ws.Cells(i, 93).value
        If txt <> "" Then
            ' 1. まず全角を半角にする（これで英数・スペース・記号が半角に統一される）
            txt = StrConv(txt, vbNarrow)
            
            ' 2. 表記ゆれを正規表現で修正
            With regEx
                .Global = True
                
                ' パターンA: 「20211118」のような8桁連続数字を「2021/11/18」へ
                .Pattern = "^(\d{4})(\d{2})(\d{2})"
                If .Test(txt) Then txt = .Replace(txt, "$1/$2/$3")
                
                ' パターンB: 先頭付近にある日付の区切り（ . , 、 空白）を / に置換
                ' 「4桁数字 ＋ 区切り ＋ 1~2桁数字 ＋ 区切り ＋ 1~2桁数字」の形を探す
                ' これにより、後半に出てくるサイズ「4.5」などのドットは守られる
                .Pattern = "^(\d{4})[ ．,.\/、]+(\d{1,2})[ ．,.\/、]+(\d{1,2})"
                If .Test(txt) Then
                    ' 一旦日付部分だけを抜き出してスラッシュ化
                    Dim matches As Object
                    Set matches = .Execute(txt)
                    Dim cleanDate As String
                    cleanDate = matches(0).SubMatches(0) & "/" & _
                                matches(0).SubMatches(1) & "/" & _
                                matches(0).SubMatches(2)
                    ' 元のテキストの日付部分を置換
                    txt = .Replace(txt, cleanDate)
                End If
                
                ' パターンC: 「2021 8/13」のように年と月の間にスペースがあるだけのパターンを修正
                .Pattern = "^(\d{4})\s+(\d{1,2}/)"
                txt = .Replace(txt, "$1/$2")
                
                ' パターンD: 念のため、年.月.日 の後の余計なスペースを整理
                txt = Replace(txt, " /", "/")
                txt = Replace(txt, "/ ", "/")
            End With
            
            ws.Cells(i, 93).value = txt
        End If
    Next i

    Application.ScreenUpdating = True
    MsgBox "93列目の複雑なパターンをすべて整理しました！"
End Sub

