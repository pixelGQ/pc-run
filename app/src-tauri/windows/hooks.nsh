; What the program adds to Tauri's installer. $UpdateMode is 1 when the installer runs with /UPDATE.

Var FreshInstall
Var HadDesktopIcon

!macro NSIS_HOOK_PREINSTALL
  StrCpy $FreshInstall 0
  ReadRegStr $0 HKCU "${UNINSTKEY}" "UninstallString"
  ${If} $0 == ""
    StrCpy $FreshInstall 1
  ${EndIf}
  StrCpy $HadDesktopIcon 0
  ${If} ${FileExists} "$DESKTOP\${PRODUCTNAME}.lnk"
    StrCpy $HadDesktopIcon 1
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ; Starts with Windows from the first installation on; later the switch in the program decides.
  ${If} $FreshInstall = 1
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${PRODUCTNAME}" '"$INSTDIR\${MAINBINARYNAME}.exe" --quiet'
  ${EndIf}
  ; A program that lives in the tray needs no icon on the desktop. Tauri's silent installation makes one each time.
  ${If} $HadDesktopIcon = 0
    Delete "$DESKTOP\${PRODUCTNAME}.lnk"
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREFINISHPAGE
  !undef MUI_FINISHPAGE_SHOWREADME
  !undef MUI_FINISHPAGE_SHOWREADME_TEXT
  !undef MUI_FINISHPAGE_SHOWREADME_FUNCTION
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  ; Without the program nobody could end a pause any more, so it gives the PC back first.
  ${If} $UpdateMode <> 1
    ExecWait '"$INSTDIR\${MAINBINARYNAME}.exe" --clean-up'
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; Windows' own note about the autostart entry, there once somebody switched it in the Task Manager.
  ${If} $UpdateMode <> 1
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run" "${PRODUCTNAME}"
  ${EndIf}
!macroend
