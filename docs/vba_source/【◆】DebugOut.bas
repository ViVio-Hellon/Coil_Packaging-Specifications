Attribute VB_Name = "【◆】DebugOut"
'========================================================
' [標準モジュール] DebugLog
'
' ログはメモリバッファに蓄積し CloseDebugLog で一括書き出し
' イミディエイト出力は Debug.Print を使用
'========================================================
Option Explicit

Private g_logFilePath As String
Private g_logBuffer   As String
' ========================================
' ユーザー向けログ（TextBox出力）
' DebugLogも連動して呼ぶ
' ========================================
Private g_userLogBox As MSForms.TextBox

' ---- ログ出力（バッファに追記するだけ） ----
Public Sub DebugLog(ByVal message As String, _
                    Optional ByVal useWorkbookPath As Boolean = False)
    If g_logFilePath = "" Then Call InitializeDebugLog(useWorkbookPath)
    g_logBuffer = g_logBuffer _
                & Format(Now, "yyyy/mm/dd hh:mm:ss") & " | " & message & vbCrLf
    Debug.Print message
End Sub

' ---- ログ初期化（ヘッダをバッファに書く） ----
Public Sub InitializeDebugLog(Optional ByVal useWorkbookPath As Boolean = False)
    On Error GoTo ErrorHandler
    If g_logFilePath <> "" Then Exit Sub

    Dim targetLineName As String
    Dim basePath       As String
    Dim logFolderPath  As String
    Dim fso            As Object: Set fso = CreateObject("Scripting.FileSystemObject")

    If useWorkbookPath Then
        basePath = ThisWorkbook.path & "\DebugPrint"
    End If

    logFolderPath = basePath & "\" & targetLineName
    If Not fso.FolderExists(basePath) Then fso.CreateFolder basePath
    If Not fso.FolderExists(logFolderPath) Then fso.CreateFolder logFolderPath
    Set fso = Nothing

    g_logFilePath = logFolderPath & "\DebugLog_" _
                  & Format(Now, "yyyymmdd_hhmmss") & ".txt"

    g_logBuffer = "=========================================" & vbCrLf _
                & "デバッグログ開始" & vbCrLf _
                & "実行日時: " & Format(Now, "yyyy/mm/dd hh:mm:ss") & vbCrLf
    If useWorkbookPath Then
        g_logBuffer = g_logBuffer _
                    & "ログパス: ThisWorkbook.Path" & vbCrLf _
                    & "対象: MaterialMasterForm" & vbCrLf
    Else
        g_logBuffer = g_logBuffer & "ライン名: " & targetLineName & vbCrLf
    End If
    g_logBuffer = g_logBuffer _
                & "ログファイル: " & g_logFilePath & vbCrLf _
                & "=========================================" & vbCrLf & vbCrLf
    Exit Sub

ErrorHandler:
    Debug.Print "ログファイル初期化エラー: " & Err.Description
    g_logFilePath = ""
End Sub

' ---- バッファをまとめてファイルに書き出して終了 ----
Public Sub CloseDebugLog()
    On Error Resume Next
    If g_logFilePath = "" Then Exit Sub

    g_logBuffer = g_logBuffer _
                & vbCrLf _
                & "=========================================" & vbCrLf _
                & "デバッグログ終了" & vbCrLf _
                & "終了日時: " & Format(Now, "yyyy/mm/dd hh:mm:ss") & vbCrLf _
                & "=========================================" & vbCrLf

    Dim fso     As Object: Set fso = CreateObject("Scripting.FileSystemObject")
    Dim logFile As Object
    Set logFile = fso.CreateTextFile(g_logFilePath, True)
    logFile.Write g_logBuffer
    logFile.Close
    Set logFile = Nothing: Set fso = Nothing

    g_logFilePath = ""
    g_logBuffer = ""
    On Error GoTo 0
End Sub

' ---- リセット ----
Public Sub ResetDebugLog()
    g_logFilePath = ""
    g_logBuffer = ""
End Sub


'ユーザー用
Public Sub SetUserLogBox(ByVal tb As MSForms.TextBox)
    Set g_userLogBox = tb
End Sub

Public Sub UserLog(ByVal message As String, _
                   Optional ByVal separator As Boolean = False)
    ' DebugLog連動
    Call DebugLog(message, True)

    ' TextBox出力
    If g_userLogBox Is Nothing Then Exit Sub

    Dim line As String
    If separator Then
        line = "──── " & message & " ────" & vbCrLf
    Else
        line = message & vbCrLf
    End If

    g_userLogBox.Text = g_userLogBox.Text & line
    ' 最下部へスクロール
    g_userLogBox.SelStart = Len(g_userLogBox.Text)
End Sub

Public Sub ClearUserLog()
    If Not g_userLogBox Is Nothing Then
        g_userLogBox.Text = ""
    End If
End Sub
