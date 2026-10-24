'================================================================
' Start.vbs  … 通常起動（利用者はこのファイルを実行します）
'
'   1) 起動待機画面をすぐに表示する
'   2) Python を探し、start_app.py をコンソール非表示で起動する
'   起動しない場合は start.bat（診断起動）で原因を確認してください。
'   ※ このファイルは日本語を含むため ANSI（Shift_JIS）で保存しています。
'================================================================
Option Explicit

Dim sh, fso, appRoot, appId, localBase, runtimeDir, logsDir, pyCmd, cmd, seq
Dim toolId, logOutDir, pcName, logDir, pendingLog
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
seq = 1
logDir = ""
pendingLog = ""

appRoot = fso.GetParentFolderName(WScript.ScriptFullName)
appId = ReadAppId(appRoot & "\config\app_config.json")
If appId = "" Then
    MsgBox "設定ファイルを読めません。" & vbCrLf & appRoot & "\config\app_config.json", vbCritical, "起動エラー"
    WScript.Quit 1
End If

localBase = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\" & appId
runtimeDir = localBase & "\runtime"
logsDir = localBase & "\logs"
EnsureFolder localBase
EnsureFolder runtimeDir
EnsureFolder logsDir

' ログの置き場所・名前（日報複合ツールと同じ決まり）
'   <ログの出力パス>\<ツールID>\<ツールID>_起動入口_<PC名>_<日付>.log
'   出力パスが未設定・届かないときは logs\<ツールID>\ に同じ名前で書く
toolId = ReadJsonString(appRoot & "\config\app_config.json", "tool_id")
If toolId = "" Then toolId = "coilspec"
logOutDir = ReadJsonString(appRoot & "\config\app_config.json", "output_dir")
pcName = SafeName(sh.ExpandEnvironmentStrings("%COMPUTERNAME%"))
If pcName = "" Or InStr(pcName, "%") > 0 Then pcName = "UNKNOWN-PC"

WriteLog "=== Start.vbs 開始 appRoot=" & appRoot

' 待機画面: file:// ではクエリ文字列を渡せないため runtime へコピーし、
'           同じフォルダーの launch_status.js を読ませる
On Error Resume Next
fso.CopyFile appRoot & "\loading.html", runtimeDir & "\loading.html", True
If Err.Number <> 0 Then
    WriteLog "loading.html のコピーに失敗: " & Err.Description
    Err.Clear
End If
On Error GoTo 0
WriteStatus "env", "running", "", "Python を確認しています"
sh.Run """" & runtimeDir & "\loading.html""", 1, False

' 共有フォルダーの確認は待つことがあるため、待機画面を出してから行う
logDir = ResolveLogDir()
WriteLog ""
WriteStatus "env", "running", "", "Python を確認しています"

pyCmd = FindPython(appRoot)
If pyCmd = "" Then
    WriteStatus "env", "error", "Python が見つかりません。config\launcher.ini の python= に pythonw.exe の場所を指定してください（launcher.ini.sample 参照）。", ""
    WriteLog "Python が見つかりません"
    WScript.Quit 1
End If

cmd = pyCmd & " """ & appRoot & "\start_app.py"" --from-vbs"
WriteLog "実行: " & cmd
WriteStatus "env", "running", "", "Python を起動しています"
sh.Run cmd, 0, False
WScript.Quit 0

'----------------------------------------------------------------
Function ReadAppId(path)
    Dim ts, text, re, m
    ReadAppId = ""
    If Not fso.FileExists(path) Then Exit Function
    Set ts = fso.OpenTextFile(path, 1, False, 0)
    text = ts.ReadAll
    ts.Close
    Set re = New RegExp
    re.Pattern = """app_id""\s*:\s*""([A-Za-z0-9_.\-]+)"""
    Set m = re.Execute(text)
    If m.Count > 0 Then ReadAppId = m(0).SubMatches(0)
End Function

Function ReadIniValue(path, key)
    Dim ts, line, p
    ReadIniValue = ""
    If Not fso.FileExists(path) Then Exit Function
    Set ts = fso.OpenTextFile(path, 1, False, 0)
    Do While Not ts.AtEndOfStream
        line = Trim(ts.ReadLine)
        If line <> "" And Left(line, 1) <> ";" And Left(line, 1) <> "#" Then
            p = InStr(line, "=")
            If p > 0 Then
                If LCase(Trim(Left(line, p - 1))) = LCase(key) Then
                    ReadIniValue = Trim(Mid(line, p + 1))
                End If
            End If
        End If
    Loop
    ts.Close
End Function

' python.exe が指定されていても、同じ場所に pythonw.exe があればそれを使う（コンソール非表示）
Function PreferW(p)
    Dim w
    PreferW = p
    If LCase(fso.GetFileName(p)) = "python.exe" Then
        w = fso.BuildPath(fso.GetParentFolderName(p), "pythonw.exe")
        If fso.FileExists(w) Then PreferW = w
    End If
End Function

Function NewestPython(base)
    Dim folder, sf, name, num, bestNum, bestPath, p
    NewestPython = ""
    If Not fso.FolderExists(base) Then Exit Function
    Set folder = fso.GetFolder(base)
    bestNum = -1
    For Each sf In folder.SubFolders
        name = LCase(sf.Name)
        If Left(name, 7) = "python3" Then
            num = Mid(name, 7)
            If InStr(num, "-") > 0 Then num = Left(num, InStr(num, "-") - 1)
            If IsNumeric(num) Then
                p = fso.BuildPath(sf.Path, "pythonw.exe")
                If fso.FileExists(p) And CLng(num) > bestNum Then
                    bestNum = CLng(num)
                    bestPath = p
                End If
            End If
        End If
    Next
    If bestNum >= 0 Then NewestPython = bestPath
End Function

Function WhereExe(exeName)
    Dim tmp, ts, line
    WhereExe = ""
    tmp = fso.BuildPath(sh.ExpandEnvironmentStrings("%TEMP%"), "where_" & exeName & ".txt")
    sh.Run "cmd /c where " & exeName & " > """ & tmp & """ 2>nul", 0, True
    If fso.FileExists(tmp) Then
        Set ts = fso.OpenTextFile(tmp, 1, False, 0)
        Do While Not ts.AtEndOfStream
            line = Trim(ts.ReadLine)
            ' Microsoft Store の仮の python（WindowsApps）は使わない
            If line <> "" And InStr(LCase(line), "\windowsapps\") = 0 And WhereExe = "" Then WhereExe = line
        Loop
        ts.Close
        fso.DeleteFile tmp, True
    End If
End Function

Function FindPython(root)
    Dim p, base
    FindPython = ""
    ' 1) config\launcher.ini の python=（最優先）
    p = ReadIniValue(root & "\config\launcher.ini", "python")
    If p <> "" Then
        p = sh.ExpandEnvironmentStrings(p)
        If fso.FileExists(p) Then
            FindPython = """" & PreferW(p) & """"
            WriteLog "Python（launcher.ini）=" & p
            Exit Function
        End If
        WriteLog "launcher.ini の python が見つかりません: " & p
    End If
    ' 2) 標準的なインストール先（新しい版を優先）
    For Each base In Array(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python", _
                           sh.ExpandEnvironmentStrings("%ProgramFiles%"), _
                           sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%"), "C:\")
        p = NewestPython(base)
        If p <> "" Then
            FindPython = """" & p & """"
            WriteLog "Python（インストール先）=" & p
            Exit Function
        End If
    Next
    ' 3) Python ランチャー
    p = sh.ExpandEnvironmentStrings("%SystemRoot%") & "\pyw.exe"
    If Not fso.FileExists(p) Then p = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Launcher\pyw.exe"
    If fso.FileExists(p) Then
        FindPython = """" & p & """ -3"
        WriteLog "Python（ランチャー）=" & p
        Exit Function
    End If
    ' 4) PATH 上の pythonw.exe
    p = WhereExe("pythonw.exe")
    If p <> "" Then
        FindPython = """" & p & """"
        WriteLog "Python（PATH）=" & p
    End If
End Function

Sub EnsureFolder(path)
    If Not fso.FolderExists(path) Then
        If Not fso.FolderExists(fso.GetParentFolderName(path)) Then EnsureFolder fso.GetParentFolderName(path)
        fso.CreateFolder path
    End If
End Sub

' 書き先が決まるまでは貯めておき、決まったらまとめて書く。書けなくても起動は止めない
Sub WriteLog(msg)
    Dim ts, text, localDir
    If msg <> "" Then pendingLog = pendingLog & FormatDateTime(Now, 0) & " | " & msg & vbCrLf
    If logDir = "" Or pendingLog = "" Then Exit Sub
    text = pendingLog
    On Error Resume Next
    Set ts = fso.OpenTextFile(logDir & "\" & LogFileName(), 8, True, -1)
    If Err.Number = 0 Then
        ts.Write text
        ts.Close
    End If
    If Err.Number <> 0 Then
        ' 出力パスに書けない → この端末のローカルへ
        Err.Clear
        localDir = logsDir & "\" & toolId
        If LCase(logDir) <> LCase(localDir) Then
            logDir = localDir
            EnsureFolder logDir
            Set ts = fso.OpenTextFile(logDir & "\" & LogFileName(), 8, True, -1)
            ts.Write FormatDateTime(Now, 0) & " | 出力パスに書けないため、この端末のローカルに書きます" & vbCrLf & text
            ts.Close
        End If
    End If
    Err.Clear
    On Error GoTo 0
    pendingLog = ""
End Sub

Function LogFileName()
    LogFileName = toolId & "_起動入口_" & pcName & "_" & Year(Now) & Right("0" & Month(Now), 2) & Right("0" & Day(Now), 2) & ".log"
End Function

Function ResolveLogDir()
    Dim d
    ResolveLogDir = logsDir & "\" & toolId
    On Error Resume Next
    If logOutDir <> "" Then
        ' 出力パス自体は作らない。ある場合だけ、その下に <ツールID> フォルダーを作る
        If fso.FolderExists(logOutDir) Then
            d = fso.BuildPath(logOutDir, toolId)
            If Not fso.FolderExists(d) Then fso.CreateFolder d
            If Err.Number = 0 And fso.FolderExists(d) Then
                ResolveLogDir = d
                On Error GoTo 0
                Exit Function
            End If
            Err.Clear
        End If
        pendingLog = pendingLog & FormatDateTime(Now, 0) & " | ログの出力パスに届かないため、この端末のローカルに書きます: " & logOutDir & vbCrLf
    End If
    EnsureFolder ResolveLogDir
    On Error GoTo 0
End Function

Function SafeName(s)
    Dim re
    Set re = New RegExp
    re.Global = True
    re.Pattern = "[\\/:*?""<>|\s]+"
    SafeName = re.Replace(Trim(s), "-")
End Function

' app_config.json（UTF-8）から "key": "値" の文字列を読む（JSON の \\ \" \uXXXX を戻す）
Function ReadJsonString(path, key)
    Dim st, text, re, m, v, i, c, out
    ReadJsonString = ""
    On Error Resume Next
    Set st = CreateObject("ADODB.Stream")
    st.Type = 2
    st.Charset = "utf-8"
    st.Open
    st.LoadFromFile path
    text = st.ReadText
    st.Close
    If Err.Number <> 0 Then
        Err.Clear
        Exit Function
    End If
    On Error GoTo 0
    Set re = New RegExp
    re.Pattern = """" & key & """\s*:\s*""((?:[^""\\]|\\.)*)"""
    Set m = re.Execute(text)
    If m.Count = 0 Then Exit Function
    v = m(0).SubMatches(0)
    out = ""
    i = 1
    Do While i <= Len(v)
        c = Mid(v, i, 1)
        If c = "\" And i < Len(v) Then
            c = Mid(v, i + 1, 1)
            Select Case c
                Case "u"
                    out = out & ChrW(CLng("&H" & Mid(v, i + 2, 4)))
                    i = i + 4
                Case "n"
                    out = out & vbLf
                Case "t"
                    out = out & vbTab
                Case Else
                    out = out & c
            End Select
            i = i + 2
        Else
            out = out & c
            i = i + 1
        End If
    Loop
    ReadJsonString = Trim(out)
End Function

' 文字化けを避けるため、ASCII 以外は \uXXXX にして書き出す
Function JsStr(s)
    Dim i, c, code, out
    out = ""
    For i = 1 To Len(s)
        c = Mid(s, i, 1)
        code = AscW(c)
        If code < 0 Then code = code + 65536
        If code < 32 Or code > 126 Or c = """" Or c = "\" Then
            out = out & "\u" & Right("0000" & Hex(code), 4)
        Else
            out = out & c
        End If
    Next
    JsStr = """" & out & """"
End Function

Function LogDirForStatus()
    If logDir <> "" Then LogDirForStatus = logDir Else LogDirForStatus = logsDir & "\" & toolId
End Function

Sub WriteStatus(stage, state, message, detail)
    Dim ts, labels, text
    Set labels = CreateObject("Scripting.Dictionary")
    labels("env") = "実行環境を確認中"
    labels("prepare") = "アプリを準備中"
    labels("connect") = "接続を確認中"
    labels("ready") = "起動完了"
    seq = seq + 1
    text = "window.__launchStatus && window.__launchStatus({""seq"":" & seq & _
           ",""stage"":" & JsStr(stage) & ",""label"":" & JsStr(labels(stage)) & _
           ",""state"":" & JsStr(state) & ",""url"":"""",""message"":" & JsStr(message) & _
           ",""detail"":" & JsStr(detail) & ",""app_name"":"""",""log_dir"":" & JsStr(LogDirForStatus()) & _
           ",""writer"":""vbs""});"
    On Error Resume Next
    Set ts = fso.CreateTextFile(runtimeDir & "\launch_status.js", True, False)
    ts.WriteLine text
    ts.Close
    On Error GoTo 0
End Sub
