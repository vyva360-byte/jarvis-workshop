' Launches start-jarvis.ps1 with no console window. The Desktop shortcut passes no argument (always opens the page);
' the Windows Startup shortcut passes "startup" (opens the page only if Settings > Server > open on startup is on).
Set sh = CreateObject("WScript.Shell")
dir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
flag = "-Open"
If WScript.Arguments.Count > 0 Then
  If LCase(WScript.Arguments(0)) = "startup" Then flag = "-Startup"
End If
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & dir & "\start-jarvis.ps1"" " & flag, 0, False
