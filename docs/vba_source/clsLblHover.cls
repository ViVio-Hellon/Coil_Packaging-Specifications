VERSION 1.0 CLASS
BEGIN
  MultiUse = -1  'True
END
Attribute VB_Name = "clsLblHover"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = False
Attribute VB_Exposed = False
'================================================================coilmasterで使用
' 【新規クラスモジュール「clsLblHover」
'================================================================
Option Explicit

Public WithEvents Lbl   As MSForms.Label
Attribute Lbl.VB_VarHelpID = -1
Public Owner As coilmaster

Private Sub Lbl_MouseMove(ByVal Button As Integer, _
                            ByVal Shift As Integer, _
                            ByVal x As Single, _
                            ByVal y As Single)
    If Not Owner Is Nothing Then Owner.ShowUrlHint True
End Sub

