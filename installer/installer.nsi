; SSH Proxy Bridge Windows x64 NSIS Installer
; Default install location: D:\Program Files\SSH Proxy Bridge (falls back to $PROGRAMFILES64 if D:\ does not exist)
; Preserves user data in %APPDATA%\SSHProxyBridge on upgrade and uninstall.

Unicode True
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!ifndef APP_VERSION
  !define APP_VERSION "1.0.0"
!endif
!ifndef STAGE_DIR
  !define STAGE_DIR "..\build\installer-stage\SSH Proxy Bridge"
!endif
!ifndef ROOT_DIR
  !define ROOT_DIR ".."
!endif
!ifndef OUT_FILE
  !define OUT_FILE "..\release-dist\SSHProxyBridge-Setup-${APP_VERSION}-x64.exe"
!endif

!define APP_NAME "SSH Proxy Bridge"
!define APP_EXE "SSH Proxy Bridge.exe"
!define APP_PUBLISHER "JQBuilds"
!define APP_URL "https://github.com/JQBuilds/SSHProxyBridge"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSHProxyBridge"

Name "${APP_NAME} ${APP_VERSION}"
OutFile "${OUT_FILE}"
InstallDir "D:\Program Files\SSH Proxy Bridge"
InstallDirRegKey HKLM "${UNINSTALL_KEY}" "InstallLocation"
RequestExecutionLevel admin
ShowInstDetails show
ShowUnInstDetails show

VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey "FileDescription" "${APP_NAME} Windows x64 Installer"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "LegalCopyright" "Copyright (c) 2026 ${APP_PUBLISHER} (MIT License)"

!define MUI_ABORTWARNING
!define MUI_ICON "${ROOT_DIR}\assets\bridge.ico"
!define MUI_UNICON "${ROOT_DIR}\assets\bridge.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Launch ${APP_NAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${ROOT_DIR}\LICENSE"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetRegView 64
  ReadRegStr $0 HKLM "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 != ""
    ${If} $INSTDIR == "D:\Program Files\SSH Proxy Bridge"
      StrCpy $INSTDIR $0
    ${EndIf}
  ${Else}
    ; If D:\ does not exist on the target machine, fall back to standard 64-bit Program Files.
    ${If} $INSTDIR == "D:\Program Files\SSH Proxy Bridge"
      IfFileExists "D:\*.*" +2 0
        StrCpy $INSTDIR "$PROGRAMFILES64\SSH Proxy Bridge"
    ${EndIf}
  ${EndIf}
FunctionEnd

Section "Install"
  SetRegView 64
  SetShellVarContext all
  SetOutPath "$INSTDIR"

  ; Ensure any running SSH Proxy Bridge instance is stopped before replacing files on upgrade.
  ExecWait 'cmd.exe /C taskkill /F /IM "${APP_EXE}" >NUL 2>&1'
  Sleep 500

  ; Remove previous _internal runtime directory to avoid stale files on upgrade.
  RMDir /r "$INSTDIR\_internal"

  File /r "${STAGE_DIR}\*.*"
  File "${ROOT_DIR}\LICENSE"
  File "${ROOT_DIR}\CHANGELOG.md"
  File "${ROOT_DIR}\README.md"

  WriteUninstaller "$INSTDIR\Uninstall ${APP_NAME}.exe"

  ; Start Menu and Desktop shortcuts
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\Uninstall ${APP_NAME}.lnk" "$INSTDIR\Uninstall ${APP_NAME}.exe"
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0

  ; Add/Remove Programs registration
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "URLInfoAbout" "${APP_URL}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE},0"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall ${APP_NAME}.exe"'
  WriteRegStr HKLM "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall ${APP_NAME}.exe" /S'
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoRepair" 1
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext all

  ExecWait 'cmd.exe /C taskkill /F /IM "${APP_EXE}" >NUL 2>&1'
  Sleep 500

  ; Strictly remove only installed application files and shortcuts.
  ; NEVER delete %APPDATA%\SSHProxyBridge (user profiles, known_hosts, backups, release archives).
  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Uninstall ${APP_NAME}.lnk"
  RMDir "$SMPROGRAMS\${APP_NAME}"

  Delete "$INSTDIR\${APP_EXE}"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\CHANGELOG.md"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\Uninstall ${APP_NAME}.exe"
  RMDir /r "$INSTDIR\_internal"
  RMDir "$INSTDIR"

  DeleteRegKey HKLM "${UNINSTALL_KEY}"
SectionEnd
