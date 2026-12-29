!macro customInstall
    ; 尝试写入 HKCR (需要管理员权限，对所有用户生效)
    ClearErrors
    WriteRegStr HKCR "astronrpa" "" "URL:astronrpa Protocol"
    WriteRegStr HKCR "astronrpa" "URL Protocol" ""
    WriteRegStr HKCR "astronrpa" "FriendlyTypeName" "星辰RPA"
    WriteRegStr HKCR "astronrpa\Application" "ApplicationName" "星辰RPA"
    WriteRegStr HKCR "astronrpa\shell\open\command" "" '"$INSTDIR\${APP_EXECUTABLE_FILENAME}" -- "%1"'
    
    ; 如果 HKCR 写入失败（非管理员），则写入 HKCU (仅对当前用户生效)
    ${If} ${Errors}
        ClearErrors
        WriteRegStr HKCU "Software\Classes\astronrpa" "" "URL:astronrpa Protocol"
        WriteRegStr HKCU "Software\Classes\astronrpa" "URL Protocol" ""
        WriteRegStr HKCU "Software\Classes\astronrpa" "FriendlyTypeName" "星辰RPA"
        WriteRegStr HKCU "Software\Classes\astronrpa\Application" "ApplicationName" "星辰RPA"
        WriteRegStr HKCU "Software\Classes\astronrpa\shell\open\command" "" '"$INSTDIR\${APP_EXECUTABLE_FILENAME}" -- "%1"'
    ${EndIf}

    ; 检测 Visual C++ 2015-2022 x64 运行库，仅在缺失时静默安装并清理安装器残留（释放 ~24 MB）
    SetRegView 64
    ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Installed"
    ${If} $0 != 1
        IfFileExists "$INSTDIR\resources\VC_redist.x64.exe" 0 vc_done
        nsExec::Exec '"$INSTDIR\resources\VC_redist.x64.exe" /install /quiet /norestart'
        Pop $1
    ${EndIf}
    vc_done:
    IfFileExists "$INSTDIR\resources\VC_redist.x64.exe" 0 +2
        Delete "$INSTDIR\resources\VC_redist.x64.exe"
!macroend

!macro customUnInstall
    ; 卸载前强制关闭客户端主进程及星辰RPA后台宿主/引擎进程（不影响用户其他 Python 进程）
    nsExec::Exec 'taskkill /F /IM "${APP_EXECUTABLE_FILENAME}"'
    Pop $R0
    nsExec::Exec 'taskkill /F /IM "astron_flow_host.exe"'
    Pop $R0
    nsExec::Exec 'taskkill /F /IM "astron_pip_host.exe"'
    Pop $R0
    nsExec::Exec 'powershell.exe -NoProfile -NonInteractive -Command "Get-CimInstance Win32_Process | Where-Object { $$_.Name -ieq \"python.exe\" -and $$_.CommandLine -like \"*astronverse.scheduler*\" } | ForEach-Object { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }"'
    Pop $R0

    ; 尝试从 HKCR 删除
    ClearErrors
    DeleteRegKey HKCR "astronrpa"
    
    ; 同时从 HKCU 删除（如果存在）
    ClearErrors
    DeleteRegKey HKCU "Software\Classes\astronrpa"
!macroend
