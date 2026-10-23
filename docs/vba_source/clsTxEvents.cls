VERSION 1.0 CLASS
BEGIN
  MultiUse = -1  'True
END
Attribute VB_Name = "clsTxEvents"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Attribute VB_PredeclaredId = False
Attribute VB_Exposed = False
Option Explicit
'coilmasterで使用
Public WithEvents Tx    As MSForms.TextBox
Attribute Tx.VB_VarHelpID = -1
Public Owner As coilmaster

Private Sub Tx_Change()
    If Not Owner Is Nothing Then
        Owner.FilterLB1 Tx.Text
    End If
End Sub
