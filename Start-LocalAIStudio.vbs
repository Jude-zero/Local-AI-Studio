Option Explicit

Dim fso, shell, baseDir, appPath, pythonLauncher, pythonExe, command
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
appPath = fso.BuildPath(baseDir, "LocalAIStudio.py")

If Not fso.FileExists(appPath) Then
    MsgBox "Main program not found:" & vbCrLf & appPath & vbCrLf & vbCrLf & _
        "Please extract the complete ZIP package.", vbCritical, "Local AI Studio"
    WScript.Quit 1
End If

' Prefer the official Python Launcher so the newest installed Python 3 can be selected.
pythonLauncher = FindOnPath("py.exe")
If pythonLauncher <> "" Then
    command = Chr(34) & pythonLauncher & Chr(34) & " -3 -B " & Chr(34) & appPath & Chr(34)
Else
    pythonExe = FindOnPath("python.exe")
    If pythonExe = "" Then
        pythonExe = FindCommonPython()
    End If
    If pythonExe = "" Then
        MsgBox "A supported Python installation was not found." & vbCrLf & vbCrLf & _
            "Install Python 3.10 or newer (including Tcl/Tk), then run this launcher again.", _
            vbCritical, "Local AI Studio"
        WScript.Quit 1
    End If
    command = Chr(34) & pythonExe & Chr(34) & " -B " & Chr(34) & appPath & Chr(34)
End If

shell.CurrentDirectory = baseDir
On Error Resume Next
shell.Run command, 0, False
If Err.Number <> 0 Then
    MsgBox "Launch failed: " & Err.Description & vbCrLf & vbCrLf & _
        "Command:" & vbCrLf & command, vbCritical, "Local AI Studio"
    WScript.Quit 1
End If
On Error GoTo 0

Function FindOnPath(fileName)
    Dim paths, item, candidate
    FindOnPath = ""
    paths = Split(shell.ExpandEnvironmentStrings("%PATH%"), ";")
    For Each item In paths
        item = Replace(item, Chr(34), "")
        If Len(Trim(item)) > 0 Then
            candidate = fso.BuildPath(Trim(item), fileName)
            If fso.FileExists(candidate) Then
                FindOnPath = candidate
                Exit Function
            End If
        End If
    Next
End Function

Function FindCommonPython()
    Dim root, folder, candidate, localPrograms
    FindCommonPython = ""
    localPrograms = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python"
    If fso.FolderExists(localPrograms) Then
        For Each folder In fso.GetFolder(localPrograms).SubFolders
            candidate = fso.BuildPath(folder.Path, "python.exe")
            If fso.FileExists(candidate) Then
                FindCommonPython = candidate
                Exit Function
            End If
        Next
    End If
    For Each root In Array("C:\Python313", "C:\Python312", "C:\Python311", _
                           "C:\Program Files\Python313", "C:\Program Files\Python312", _
                           "C:\Program Files\Python311")
        candidate = fso.BuildPath(CStr(root), "python.exe")
        If fso.FileExists(candidate) Then
            FindCommonPython = candidate
            Exit Function
        End If
    Next
End Function
