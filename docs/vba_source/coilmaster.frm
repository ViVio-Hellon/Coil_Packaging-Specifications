VERSION 5.00
Begin {C62A69F0-16DC-11CE-9E98-00AA00574A4F} coilmaster 
   Caption         =   "CoilMaster"
   ClientHeight    =   3015
   ClientLeft      =   120
   ClientTop       =   465
   ClientWidth     =   4560
   OleObjectBlob   =   "coilmaster.frx":0000
   StartUpPosition =   1  'オーナー フォームの中央
End
Attribute VB_Name = "coilmaster"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = True
Attribute VB_Exposed = False
'================================================================
' 【coilmaster フォームコードウィンドウ - 全体差し替え】
'================================================================
Option Explicit
' モジュールの最上部（宣言部）に追記
#If VBA7 Then
    Private Declare PtrSafe Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _
        (ByVal hwnd As LongPtr, ByVal lpOperation As String, ByVal lpFile As String, _
         ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As LongPtr
#Else
    Private Declare Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _
        (ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _
         ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long
#End If

Private Const DB_FILE    As String = "梱包資材マスタ.accdb"
Private Const TBL_NAME   As String = "コイル包装仕様マスタ"
Private Const TARGET_URL As String = "http://nlmfangysysv:9084/NgyPkgWeb/#!/home?mode=hosoShiyoshoEtsuran"
'http://nlmfangysysv:9084/NgyPkgWeb/#!/home?mode=hosoShiyoshoEtsuran
'http://nlmfangysysv:9084/NgyPkgWeb/#!/hosoShiyoshoEtsuran
Private Const URL_FIELD   As String = "包装仕様書№"
Private Const PATH_AIM_参照 As String = "\\nlmsrvngy03\各課共有\0130_日軽稲沢\梱包課\AIM\【■】_参照用ファイル\"

' ── リストボックス表示フィールド ──────────────────────────────
Private Const LB_F1 As String = "納入先名"
Private Const LB_F2 As String = "用途名"
Private Const LB_F3 As String = "外装形態区分名"

' ── コントロール名 ────────────────────────────────────────────
Private Const LB_NAME  As String = "lbCoil"
Private Const LBL_PFX  As String = "lbl_v_"
Private Const LBLH_PFX As String = "lbl_h_"
Private Const URL_LBL  As String = "lbl_v_url"

' ── レイアウト定数 ────────────────────────────────────────────
Private Const MARGIN     As Long = 12   ' 外マージン
Private Const COL_W      As Long = 220  ' リスト列幅
Private Const LB_H       As Long = 190  ' リストボックス高さ
Private Const HDR_H      As Long = 18   ' ヘッダ行高さ
Private Const ROW_H      As Long = 20   ' ラベル行高さ
Private Const ROW_GAP    As Long = 3    ' 行間
Private Const SECTION_GAP As Long = 10  ' セクション間余白
Private Const LBL_KEY_W  As Long = 150  ' 詳細ヘッダ幅
Private Const LB1_W  As Long = 400  ' 既存リスト幅（3列 約133ずつ）
Private Const LB2_W  As Long = 240  ' 絞込リスト幅（2列 120ずつ）
Private Const LB_GAP As Long = 8   ' 2リスト間の隙間
Private Const SEARCH_H As Long = 22  ' 検索ボックス行の高さ
' ── 絞込対象 包装仕様書№ リスト ─────────────────────────────
Private Const FILTER_NOS As String = _
    "2c0106,8c0102,8c0103,2c0003,2c0102,7c0103,7c1167,7c1124," & _
    "2c1227,2c1157,2c1101,2f1002,1c1258,2c1230,2c1225,2c1116," & _
    "1c1276,2c0113,1c1157,1c1244,2c1211,2c1205,2c1216,1c1125," & _
    "2c1217,2c1169,2c0001,2c1005,5c1134,2c1232,2c1233,1c0125," & _
    "2c1106,2c1006,2c1228,2c1149,2c1192,2c1209"
' ── データ／イベント ──────────────────────────────────────────
Private mData      As Variant
Private mFieldMap  As Object
Private mLb        As MSForms.listBox
Private mLbEv      As clsLbEvents   ' リストイベント受信
Private mLbEv2     As clsLbEvents
Private mTxEv      As clsTxEvents
Private mLb2       As MSForms.listBox
Private mLb2Map()  As Long            ' LB2行→mData行 対応表
Private mLblClick  As clsLblClick   ' URLラベルクリック
Private mLblHover  As clsLblHover
Private LBL_FIELDS   As Variant
Private LBL_CAPTIONS As Variant

'================================================================
' URLラベルクリックコールバック（clsLblClick から呼ばれる）
'================================================================
Public Sub OnLabel88Click()
    Dim txt As String
    txt = Me.Controls(URL_LBL).caption
    Call DebugLog("[OnLabel88Click] コピー値=" & txt, True)

    CopyToClipboard txt

    CreateObject("WScript.Shell").Run """" & TARGET_URL & """"
End Sub

' 3つのフォールバックチェーン 環境依存させない
Public Sub CopyToClipboard(ByVal txt As String)
    On Error Resume Next
    With CreateObject("htmlfile")
        .ParentWindow.ClipboardData.SetData "text", txt
    End With
    If Err.Number = 0 Then GoTo Done
    Err.Clear

    Dim obj As MSForms.DataObject
    Set obj = New MSForms.DataObject
    obj.SetText txt
    obj.PutInClipboard
    If Err.Number = 0 Then GoTo Done
    Err.Clear

    Application.ScreenUpdating = False
    ThisWorkbook.Sheets(1).Cells(1, 1).value = txt
    ThisWorkbook.Sheets(1).Cells(1, 1).Copy
    ThisWorkbook.Sheets(1).Cells(1, 1).ClearContents
    Application.ScreenUpdating = True

Done:
    On Error GoTo 0
End Sub

'================================================================
' Initialize
'================================================================
Private Sub UserForm_Initialize()
    On Error GoTo ErrHandler
    Call DebugLog("[coilmaster] Initialize 開始", True)

    LBL_FIELDS = Array( _
        "__指導書", _
        "外装形態1", "外装形態2", "外装形態3", "外装形態4", _
        "内装形態1", "内装形態2", "内装形態3", "内装形態4", _
        "内装単位1", _
        "包装仕様書№", _
        "修正履歴", "作成日付", "更新日付")
    
    LBL_CAPTIONS = Array( _
        "指導書ﾒｯｾｰｼﾞ", _
        "外装形態1", "外装形態2", "外装形態3", "外装形態4", _
        "内装形態1", "内装形態2", "内装形態3", "内装形態4", _
        "内装単位1", _
        "包装仕様書№", _
        "修正履歴", "作成日付", "更新日付")

    ' フォームサイズ（ラベル行数から自動計算）
    Dim lblCount  As Long: lblCount = UBound(LBL_FIELDS) + 1
    Dim detailH   As Long: detailH = lblCount * (ROW_H + ROW_GAP)
    Dim formH     As Long
    formH = MARGIN + HDR_H + LB_H + SECTION_GAP + 20 + detailH + MARGIN + 30

    With Me
        .caption = "コイル包装仕様マスタ"
        .width = MARGIN * 2 + COL_W * 3 + 20
        .Height = formH
    End With

    Call LoadFromAccdb
    Call BuildListBox
    Call BuildDetailLabels

    Call DebugLog("[coilmaster] Initialize 完了", True)
    Call CloseDebugLog
    Exit Sub

ErrHandler:
    Dim msg As String
    msg = "Err=" & Err.Number & " / " & Err.Description
    Call DebugLog("[coilmaster] エラー " & msg, True)
    Call CloseDebugLog
    MsgBox msg, vbCritical, "coilmaster 初期化エラー"
End Sub


'================================================================
' DB読み込み
'================================================================
Private Sub LoadFromAccdb()
    On Error GoTo ErrHandler
    Dim dbPath As String: dbPath = PATH_AIM_参照 & DB_FILE
    Call DebugLog("[LoadFromAccdb] パス=" & dbPath, True)

    Dim cn As Object: Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=Microsoft.ACE.OLEDB.12.0;Data Source=" & dbPath & ";"
    Dim rs As Object: Set rs = CreateObject("ADODB.Recordset")
    rs.Open "SELECT * FROM [" & TBL_NAME & "]", cn, 3, 1

    Set mFieldMap = CreateObject("Scripting.Dictionary")
    mFieldMap.CompareMode = 1
    Dim fi As Long
    For fi = 0 To rs.Fields.count - 1
        mFieldMap(rs.Fields(fi).name) = fi
    Next

    Dim rowCount As Long: rowCount = rs.RecordCount
    Call DebugLog("[LoadFromAccdb] 行数=" & rowCount & " フィールド数=" & rs.Fields.count, True)
    If rowCount = 0 Then rs.Close: cn.Close: Exit Sub

    ReDim mData(0 To rowCount - 1, 0 To rs.Fields.count - 1)
    Dim ri As Long: ri = 0
    Do While Not rs.EOF
        For fi = 0 To rs.Fields.count - 1
            mData(ri, fi) = rs.Fields(fi).value
        Next
        ri = ri + 1: rs.MoveNext
    Loop
    
    ' ── 納入先名でソート（あいうえお順） ────────────────────────
    ' 納入先名 あいうえお順ソート（挿入ソート）
    ' VBA の And は短絡評価しないため Do While 内で mData(-1,...)
    ' を参照しないよう If で分岐する
    ' -----------------------------------------------------------
    If mFieldMap.Exists("納入先名") Then
        Dim sortCol As Long: sortCol = mFieldMap("納入先名")
        Dim nRows   As Long: nRows = UBound(mData, 1)
        Dim nCols   As Long: nCols = UBound(mData, 2)
        Dim si As Long, sj As Long, sk As Long
        Dim tmpV   As Variant
        Dim keyVal As String

        For si = 1 To nRows
            keyVal = CStr(Nz(mData(si, sortCol), ""))
            sj = si - 1
            Do While sj >= 0
                ' And を使わず If で分岐（短絡評価されないため）
                If StrComp(CStr(Nz(mData(sj, sortCol), "")), _
                           keyVal, vbTextCompare) <= 0 Then Exit Do
                For sk = 0 To nCols
                    tmpV = mData(sj, sk)
                    mData(sj, sk) = mData(sj + 1, sk)
                    mData(sj + 1, sk) = tmpV
                Next sk
                sj = sj - 1
            Loop
        Next si
        Call DebugLog("[LoadFromAccdb] 納入先名ソート完了", True)
    End If

    rs.Close: cn.Close  ' 既存行（位置確認用）

    
    Call DebugLog("[LoadFromAccdb] 完了", True)
    Exit Sub
ErrHandler:
    Call DebugLog("[LoadFromAccdb] エラー Err=" & Err.Number & " / " & Err.Description, True)
    Err.Raise Err.Number, Err.Source, Err.Description
End Sub

'コントロール配置
Private Sub BuildListBox()
On Error GoTo ErrHandler

    ' --- 設定定数（もし定義されていなければ） ---
    Const FONT_NAME As String = "Meiryo UI"
    Const FONT_SIZE As Integer = 10
    Const V_OFFSET As Integer = 3 ' ヘッダー文字を下にずらす調整値

    ' --- 縦位置の基準を一元管理 --------------------------
    Dim searchTop As Long: searchTop = MARGIN
    Dim hdrTop    As Long: hdrTop = searchTop + SEARCH_H + 2
    Dim lbTop     As Long: lbTop = hdrTop + HDR_H + 2

    ' --- LB1 列幅 ---
    Dim cw1 As Long: cw1 = LB1_W \ 3

    ' --- 検索ボックス ---
    Dim txSearch As MSForms.TextBox
    Set txSearch = Me.Controls.Add("Forms.TextBox.1", "txSearch")
    With txSearch
        .Left = MARGIN
        .Top = searchTop
        .width = LB1_W - 62
        .Height = SEARCH_H
        .Font.name = FONT_NAME ' フォント変更
        .Font.Size = FONT_SIZE ' サイズ変更
    End With

    Dim lSearch As MSForms.Label
    Set lSearch = Me.Controls.Add("Forms.Label.1", "lbl_search")
    With lSearch
        .Left = MARGIN + LB1_W - 58
        .Top = searchTop + 2
        .width = 56: .Height = SEARCH_H
        .caption = "納入先 検索"
        .Font.name = FONT_NAME ' フォント変更
        .Font.Size = 8         ' ここはあえて少し小さくないとはみ出す可能性があります
        .ForeColor = RGB(90, 90, 90)
        .BackStyle = fmBackStyleTransparent
    End With

    ' clsTxEvents 接続
    Set mTxEv = New clsTxEvents
    Set mTxEv.Tx = txSearch
    Set mTxEv.Owner = Me

    ' --- LB1 ヘッダ ---
    Dim hdrTexts(2) As String
    hdrTexts(0) = LB_F1: hdrTexts(1) = LB_F2: hdrTexts(2) = LB_F3
    Dim ci As Long
    For ci = 0 To 2
        Dim lh As MSForms.Label
        Set lh = Me.Controls.Add("Forms.Label.1", "lbl_lbhdr_" & ci)
        With lh
            .Left = MARGIN + ci * cw1 + 2
            .Top = hdrTop + V_OFFSET ' V_OFFSETで垂直位置を調整
            .width = cw1 - 4: .Height = HDR_H - V_OFFSET
            .caption = hdrTexts(ci)
            .Font.name = FONT_NAME ' フォント変更
            .Font.Size = FONT_SIZE ' サイズ変更
            .Font.Bold = True
            .BackColor = RGB(68, 114, 196): .ForeColor = RGB(255, 255, 255)
            .BackStyle = fmBackStyleOpaque: .TextAlign = fmTextAlignCenter
        End With
    Next

    ' --- LB1 本体 ---
    Dim lb1 As MSForms.listBox
    Set lb1 = Me.Controls.Add("Forms.ListBox.1", LB_NAME)
    With lb1
        .Left = MARGIN: .Top = lbTop
        .width = LB1_W: .Height = LB_H
        .ColumnCount = 3
        .ColumnWidths = cw1 & ";" & cw1 & ";" & cw1
        .MultiSelect = fmMultiSelectSingle
        .Font.name = FONT_NAME ' フォント変更
        .Font.Size = FONT_SIZE ' サイズ変更
    End With
    Set mLb = lb1
    Set mLbEv = New clsLbEvents
    Set mLbEv.Lb = lb1: Set mLbEv.Owner = Me: mLbEv.LbId = "1"

    ' LB1 データ流し込み
    If Not FieldExists(LB_F1) Or Not FieldExists(LB_F2) Or Not FieldExists(LB_F3) Then
        MsgBox "LB1フィールドが見つかりません: " & LB_F1 & "/" & LB_F2 & "/" & LB_F3, vbExclamation
        Exit Sub
    End If
    Dim c1 As Long: c1 = mFieldMap(LB_F1)
    Dim c2 As Long: c2 = mFieldMap(LB_F2)
    Dim c3 As Long: c3 = mFieldMap(LB_F3)
    Dim r  As Long
    For r = 0 To UBound(mData, 1)
        With lb1
            .AddItem CStr(Nz(mData(r, c1), ""))
            .List(.ListCount - 1, 1) = Nz(mData(r, c2), "")
            .List(.ListCount - 1, 2) = Nz(mData(r, c3), "")
        End With
    Next

    ' --- LB2 左端・列幅 ---
    Dim lb2Left As Long: lb2Left = MARGIN + LB1_W + LB_GAP
    Dim cw2     As Long: cw2 = LB2_W \ 2

    ' --- LB2 ヘッダ ---
    Dim hdr2(1) As String
    hdr2(0) = "納入先名": hdr2(1) = "包装仕様書№"
    For ci = 0 To 1
        Dim lh2 As MSForms.Label
        Set lh2 = Me.Controls.Add("Forms.Label.1", "lbl_lb2hdr_" & ci)
        With lh2
            .Left = lb2Left + ci * cw2 + 2
            .Top = hdrTop + V_OFFSET ' V_OFFSETで垂直位置を調整
            .width = cw2 - 4: .Height = HDR_H - V_OFFSET
            .caption = hdr2(ci)
            .Font.name = FONT_NAME ' フォント変更
            .Font.Size = FONT_SIZE ' サイズ変更
            .Font.Bold = True
            .BackColor = RGB(31, 117, 93): .ForeColor = RGB(255, 255, 255)
            .BackStyle = fmBackStyleOpaque: .TextAlign = fmTextAlignCenter
        End With
    Next

    ' --- LB2 本体 ---
    Dim lb2 As MSForms.listBox
    Set lb2 = Me.Controls.Add("Forms.ListBox.1", "lbCoilFilter")
    With lb2
        .Left = lb2Left: .Top = lbTop
        .width = LB2_W: .Height = LB_H
        .ColumnCount = 2
        .ColumnWidths = cw2 & ";" & cw2
        .MultiSelect = fmMultiSelectSingle
        .Font.name = FONT_NAME ' フォント変更
        .Font.Size = FONT_SIZE ' サイズ変更
    End With
    Set mLb2 = lb2
    Set mLbEv2 = New clsLbEvents
    Set mLbEv2.Lb = lb2: Set mLbEv2.Owner = Me: mLbEv2.LbId = "2"
    
    ' --- LB2 データ流し込み（指定順・重複あり） ---
    Dim cNyu As Long: cNyu = mFieldMap("納入先名")
    Dim cNo  As Long: cNo = mFieldMap("包装仕様書№")
    Dim nos()    As String: nos = Split(FILTER_NOS, ",")
    Dim ni       As Long
    Dim mapCount As Long: mapCount = 0
    ReDim mLb2Map(UBound(nos))

    For ni = 0 To UBound(nos)
        Dim targetNo As String: targetNo = Trim(nos(ni))
        If targetNo = "" Then GoTo NextNo
        For r = 0 To UBound(mData, 1)
            Dim noVal As String: noVal = Trim(CStr(Nz(mData(r, cNo), "")))
            If StrComp(noVal, targetNo, vbTextCompare) = 0 Then
                With mLb2
                    .AddItem CStr(Nz(mData(r, cNyu), ""))
                    .List(.ListCount - 1, 1) = noVal
                End With
                mLb2Map(mapCount) = r
                mapCount = mapCount + 1
                Exit For
            End If
        Next r
NextNo:
    Next ni
    ReDim Preserve mLb2Map(IIf(mapCount = 0, 0, mapCount - 1))

    Me.width = MARGIN * 2 + LB1_W + LB_GAP + LB2_W + 20

    Call DebugLog("[BuildListBox] LB1=" & lb1.ListCount & " LB2=" & lb2.ListCount, True)
    Exit Sub
ErrHandler:
    Call DebugLog("[BuildListBox] エラー Err=" & Err.Number & " / " & Err.Description, True)
    Err.Raise Err.Number, Err.Source, Err.Description
End Sub

'================================================================
' 認知心理的レイアウト改善：BuildDetailLabels (メイリオUI & 位置補正版)
'================================================================
Private Sub BuildDetailLabels()
On Error GoTo ErrHandler

    ' --- フォント・位置調整用設定 ---
    Const F_NAME As String = "Meiryo UI"
    Const F_SIZE As Integer = 10
    
    Dim searchTop As Long: searchTop = MARGIN
    Dim hdrTop    As Long: hdrTop = searchTop + SEARCH_H + 2
    Dim lbTop     As Long: lbTop = hdrTop + HDR_H + 2
    
    ' リストボックスの下端 ＋ セクションの隙間 ＋ 見切れ防止の余裕(5)
    Dim detailTop As Long: detailTop = lbTop + LB_H + SECTION_GAP + 5
    
    Dim totalW As Long: totalW = COL_W * 3
    Dim halfW  As Long: halfW = totalW \ 2
    Dim kw     As Long: kw = 86
    Dim vW     As Long: vW = halfW - kw - MARGIN - 4

    Dim y As Long: y = detailTop

    ' ===== 指導書（全幅1行） =====================================
    y = AddSectionHeader("指導書", MARGIN, y, totalW)
    y = AddRow("__指導書", "指導書ﾒｯｾｰｼﾞ", LBL_PFX & "0", MARGIN, y, kw, totalW - kw - 4, False)
    ' ===== 外装（左列） / 内装（右列） ===========================
    Dim yLeft  As Long: yLeft = y
    Dim yRight As Long: yRight = y
    Dim lx     As Long: lx = MARGIN
    Dim rx     As Long: rx = MARGIN + halfW + 4

    yLeft = AddSectionHeader("外装", lx, yLeft, halfW)
    yRight = AddSectionHeader("内装", rx, yRight, halfW - 4)

    yLeft = AddRow("外装形態1", "形態1", LBL_PFX & "1", lx, yLeft, kw, vW, False)
    yRight = AddRow("内装形態1", "形態1", LBL_PFX & "5", rx, yRight, kw, vW, False)
    yLeft = AddRow("外装形態2", "形態2", LBL_PFX & "2", lx, yLeft, kw, vW, False)
    yRight = AddRow("内装形態2", "形態2", LBL_PFX & "6", rx, yRight, kw, vW, False)
    yLeft = AddRow("外装形態3", "形態3", LBL_PFX & "3", lx, yLeft, kw, vW, False)
    yRight = AddRow("内装形態3", "形態3", LBL_PFX & "7", rx, yRight, kw, vW, False)
    yLeft = AddRow("外装形態4", "形態4", LBL_PFX & "4", lx, yLeft, kw, vW, False)
    yRight = AddRow("内装形態4", "形態4", LBL_PFX & "8", rx, yRight, kw, vW, False)
    yRight = AddRow("内装単位1", "単位1", LBL_PFX & "9", rx, yRight, kw, vW, False)

    y = IIf(yLeft > yRight, yLeft, yRight) + SECTION_GAP

    ' ===== 管理情報（全幅） ======================================
    y = AddSectionHeader("管理情報", MARGIN, y, totalW)
    y = AddRow("包装仕様書№", "包装仕様書№", URL_LBL, MARGIN, y, kw * 2, totalW - kw * 2 - 4, True)
    y = AddRow("修正履歴", "修正履歴", LBL_PFX & "11", MARGIN, y, kw * 2, totalW - kw * 2 - 4, False)
    y = AddRow("作成日付", "作成日付", LBL_PFX & "12", MARGIN, y, kw * 2, totalW - kw * 2 - 4, False)
    y = AddRow("更新日付", "更新日付", LBL_PFX & "13", MARGIN, y, kw * 2, totalW - kw * 2 - 4, False)

    ' フォーム高さを内容に合わせて自動調整
    Me.Height = y + MARGIN + 30

    ' ホバーヒントラベル（ここもメイリオ化）
    Dim lHint As MSForms.Label
    Set lHint = Me.Controls.Add("Forms.Label.1", "lbl_url_hint")
    With lHint
        .caption = "クリックでコピー＆URL開く"
        .Font.name = F_NAME
        .Font.Size = 9
        .ForeColor = RGB(255, 255, 255)
        .BackColor = RGB(50, 50, 50)
        .BackStyle = fmBackStyleOpaque
        .width = 180: .Height = 18
        .Visible = False
    End With

    Call DebugLog("[BuildDetailLabels] 完了", True)
    Exit Sub
ErrHandler:
    Call DebugLog("[BuildDetailLabels] エラー Err=" & Err.Number & " / " & Err.Description, True)
    Err.Raise Err.Number, Err.Source, Err.Description
End Sub

' ── セクションヘッダ生成ヘルパ ──────────────────────────────
' 文字が上に寄るのを防ぐため、高さを広げて余白を調整しました
Private Function AddSectionHeader(ByVal caption As String, _
                                     ByVal x As Long, ByVal y As Long, _
                                     ByVal w As Long) As Long
    Static n As Long
    Dim l As MSForms.Label
    Set l = Me.Controls.Add("Forms.Label.1", "lbl_sec_" & n)
    n = n + 1
    
    With l
        .Left = x: .Top = y: .width = w
        .Height = 22  ' 高さを16→22に拡大（メイリオ10pt対応）
        ' 先頭にスペースを入れて左側の余白を確保
        .caption = "  " & caption
        .Font.name = "Meiryo UI" ' 統一
        .Font.Size = 10         ' 統一
        .Font.Bold = True
        .ForeColor = RGB(255, 255, 255)
        .BackColor = RGB(68, 114, 196)
        .BackStyle = fmBackStyleOpaque
        .TextAlign = fmTextAlignLeft
    End With
    
    ' 次のコントロールの開始位置を返す（高さに合わせて間隔を調整）
    AddSectionHeader = y + l.Height + 5
End Function

' ── キー＋値ラベル1行生成ヘルパ（見切れ対策版） ─────────────────────────────
Private Function AddRow(ByVal fldName As String, _
                          ByVal keyText As String, _
                          ByVal lblName As String, _
                          ByVal x As Long, _
                          ByVal y As Long, _
                          ByVal kw As Long, _
                          ByVal vW As Long, _
                          ByVal isUrl As Boolean) As Long
    
    ' 修正2：高さを 20 に固定（メイリオ10ptの最低必要高さ）
    Dim h As Long: h = 20

    ' キーラベル
    Dim lk As MSForms.Label
    Set lk = Me.Controls.Add("Forms.Label.1", "lblh_" & lblName)
    With lk
        .Left = x
        .Top = y + 3   ' 修正3：文字の上が切れないよう少し下げる
        .width = kw: .Height = h
        .caption = keyText & "："
        .Font.name = "Meiryo UI": .Font.Size = 10
        .ForeColor = RGB(90, 90, 90)
        .BackStyle = fmBackStyleTransparent
        .TextAlign = fmTextAlignRight
    End With

    ' 値ラベル
    Dim lv As MSForms.Label
    Set lv = Me.Controls.Add("Forms.Label.1", lblName)
    With lv
        .Left = x + kw + 2: .Top = y + 3 ' キーラベルと合わせる
        .width = vW: .Height = h
        .Font.name = "Meiryo UI": .Font.Size = 10
        .BackStyle = fmBackStyleTransparent
        ' (URL処理はそのまま)
        If isUrl Then
            .ForeColor = RGB(0, 102, 204): .Font.Underline = True
            Set mLblClick = New clsLblClick: Set mLblClick.Lbl = lv: Set mLblClick.Owner = Me
            Set mLblHover = New clsLblHover: Set mLblHover.Lbl = lv: Set mLblHover.Owner = Me
        End If
    End With

    ' 次の行への送り幅（高さ20 + 隙間2）
    AddRow = y + h + 4
End Function

'================================================================
' ④ OnListChange を差し替え（LbId で振り分け）
'================================================================
Public Sub OnListChange(ByVal LbId As String)
    Dim dataRow As Long

    If LbId = "1" Then
        Dim idx1 As Long: idx1 = mLb.ListIndex
        Call DebugLog("[OnListChange] LB1 ListIndex=" & idx1, True)
        If idx1 < 0 Then Exit Sub
        dataRow = idx1   ' LB1はmDataと1:1（ソート済み）
    ElseIf LbId = "2" Then
        Dim idx2 As Long: idx2 = mLb2.ListIndex
        Call DebugLog("[OnListChange] LB2 ListIndex=" & idx2, True)
        If idx2 < 0 Then Exit Sub
        dataRow = mLb2Map(idx2)  ' LB2はマップ経由
    Else
        Exit Sub
    End If

    If Not IsArrayAllocated() Then Exit Sub

    Dim rows(13, 1) As String
    rows(0, 0) = "__指導書": rows(0, 1) = LBL_PFX & "0"
    rows(1, 0) = "外装形態1": rows(1, 1) = LBL_PFX & "1"
    rows(2, 0) = "外装形態2": rows(2, 1) = LBL_PFX & "2"
    rows(3, 0) = "外装形態3": rows(3, 1) = LBL_PFX & "3"
    rows(4, 0) = "外装形態4": rows(4, 1) = LBL_PFX & "4"
    rows(5, 0) = "内装形態1": rows(5, 1) = LBL_PFX & "5"
    rows(6, 0) = "内装形態2": rows(6, 1) = LBL_PFX & "6"
    rows(7, 0) = "内装形態3": rows(7, 1) = LBL_PFX & "7"
    rows(8, 0) = "内装形態4": rows(8, 1) = LBL_PFX & "8"
    rows(9, 0) = "内装単位1": rows(9, 1) = LBL_PFX & "9"
    rows(10, 0) = "包装仕様書№": rows(10, 1) = URL_LBL
    rows(11, 0) = "修正履歴": rows(11, 1) = LBL_PFX & "11"
    rows(12, 0) = "作成日付": rows(12, 1) = LBL_PFX & "12"
    rows(13, 0) = "更新日付": rows(13, 1) = LBL_PFX & "13"

    Dim i As Long
    For i = 0 To 13
        Dim fld As String: fld = rows(i, 0)
        Dim val As String: val = ""
        If fld = "__指導書" Then
            Dim v1 As String: v1 = ""
            Dim v2 As String: v2 = ""
            If FieldExists("指導書ﾒｯｾｰｼﾞ1") Then v1 = CStr(Nz(mData(dataRow, mFieldMap("指導書ﾒｯｾｰｼﾞ1")), ""))
            If FieldExists("指導書ﾒｯｾｰｼﾞ2") Then v2 = CStr(Nz(mData(dataRow, mFieldMap("指導書ﾒｯｾｰｼﾞ2")), ""))
            val = IIf(v1 <> "" And v2 <> "", v1 & " " & v2, v1 & v2)
        ElseIf FieldExists(fld) Then
            val = CStr(Nz(mData(dataRow, mFieldMap(fld)), ""))
        End If
        Me.Controls(rows(i, 1)).caption = val
        Call DebugLog("  [" & fld & "]=" & val, True)
    Next
End Sub

'================================================================
' ユーティリティ
'================================================================
Private Function FieldExists(ByVal name As String) As Boolean
    If mFieldMap Is Nothing Then: FieldExists = False: Exit Function
    FieldExists = mFieldMap.Exists(name)
End Function

Private Function IsArrayAllocated() As Boolean
    On Error Resume Next
    IsArrayAllocated = (UBound(mData, 1) >= 0)
    On Error GoTo 0
End Function

Private Function Nz(ByVal v As Variant, ByVal D As Variant) As Variant
    If IsNull(v) Or IsEmpty(v) Then Nz = D Else Nz = v
End Function

' ホバー時にヒントラベルをURLラベルの直上に表示
Public Sub ShowUrlHint(ByVal show As Boolean)
    Dim hint As MSForms.Label
    Set hint = Me.Controls("lbl_url_hint")
    If show Then
        Dim urlLbl As MSForms.Label
        Set urlLbl = Me.Controls(URL_LBL)
        hint.Left = urlLbl.Left
        hint.Top = urlLbl.Top - hint.Height - 1
        hint.Visible = True
    Else
        hint.Visible = False
    End If
End Sub

' フォーム上でマウスが動いたらヒント非表示（ラベル外に出たとき）
Private Sub UserForm_MouseMove(ByVal Button As Integer, _
                                  ByVal Shift As Integer, _
                                  ByVal x As Single, _
                                  ByVal y As Single)
    ShowUrlHint False
End Sub
Public Sub FilterLB1(ByVal Keyword As String)
    Dim c1 As Long: c1 = mFieldMap(LB_F1)
    Dim c2 As Long: c2 = mFieldMap(LB_F2)
    Dim c3 As Long: c3 = mFieldMap(LB_F3)
    Dim kw As String: kw = Keyword

    mLb.Clear
    Dim r As Long
    For r = 0 To UBound(mData, 1)
        Dim nyuVal As String: nyuVal = CStr(Nz(mData(r, c1), ""))
        If kw = "" Or InStr(1, nyuVal, kw, vbTextCompare) > 0 Then
            With mLb
                .AddItem nyuVal
                .List(.ListCount - 1, 1) = CStr(Nz(mData(r, c2), ""))
                .List(.ListCount - 1, 2) = CStr(Nz(mData(r, c3), ""))
            End With
        End If
    Next r
    Call DebugLog("[FilterLB1] kw=" & kw & " 件数=" & mLb.ListCount, True)
End Sub
