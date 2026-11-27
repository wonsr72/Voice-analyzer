' Voice Pronunciation Analyzer - silent launcher (no console window)
' Double-click this file. Keep this file ASCII only.
Option Explicit
Dim sh, fso, dir, py
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
py = dir & "\.venv\Scripts\pythonw.exe"
sh.CurrentDirectory = dir
sh.Environment("PROCESS")("PYTHONUTF8") = "1"
If fso.FileExists(py) Then
  sh.Run """" & py & """ app_launcher.py --hidden", 0, False
Else
  ' First run: environment is not set up yet. Show the visible setup window once.
  sh.Run """" & dir & "\run_windows_debug.bat""", 1, False
End If
