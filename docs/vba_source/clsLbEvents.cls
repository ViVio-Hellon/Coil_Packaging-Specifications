VERSION 1.0 CLASS
BEGIN
  MultiUse = -1  'True
END
Attribute VB_Name = "clsLbEvents"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = False
Attribute VB_Exposed = False
'================================================================coilmasterで使用
' ⑤ clsLbEvents
'    LbId プロパティを追加して LB1/LB2 を区別
'================================================================
Option Explicit

Public WithEvents Lb    As MSForms.ListBox
Attribute Lb.VB_VarHelpID = -1
Public Owner As coilmaster
Public LbId             As String   ' "1" or "2"

Private Sub Lb_Change()
    Call DebugLog("[clsLbEvents] Lb_Change LbId=" & LbId, True)
    If Not Owner Is Nothing Then
        Owner.OnListChange LbId
    End If
End Sub

