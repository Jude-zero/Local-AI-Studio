Option Explicit

Dim fso, shell, baseDir, appPath, pythonExe, command
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
appPath = fso.BuildPath(baseDir, "LocalAIStudio.py")
pythonExe = fso.BuildPath(shell.ExpandEnvironmentStrings("%LOCALAPPDATA%"), _
    "Programs\Python\Python312\python.exe")

If Not fso.FileExists(appPath) Then
    MsgBox "Main program not found:" & vbCrLf & appPath & vbCrLf & vbCrLf & _
        "Please extract the complete ZIP package.", vbCritical, "Local AI Studio"
    WScript.Quit 1
End If

If Not fso.FileExists(pythonExe) Then
    MsgBox "Python 3.12 was not found:" & vbCrLf & pythonExe & vbCrLf & vbCrLf & _
        "Please verify the Python installation.", vbCritical, "Local AI Studio"
    WScript.Quit 1
End If

shell.CurrentDirectory = baseDir
command = Chr(34) & pythonExe & Chr(34) & " -B " & Chr(34) & appPath & Chr(34)

On Error Resume Next
shell.Run command, 0, False
If Err.Number <> 0 Then
    MsgBox "Launch failed: " & Err.Description & vbCrLf & vbCrLf & _
        "Command:" & vbCrLf & command, vbCritical, "Local AI Studio"
    WScript.Quit 1
End If
On Error GoTo 0
