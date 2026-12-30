@echo off
chcp 65001 >nul

REM Save script directory path IMMEDIATELY
set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

setlocal enabledelayedexpansion

REM ============================================
REM 1. Argument Parsing
REM ============================================

:parse_args
if "%~1"=="" goto end_parse_args
if /i "%~1"=="--python-exe" (
    set PYTHON_EXE=%~2
    shift
    shift
    goto parse_args
)
if /i "%~1"=="-p" (
    set PYTHON_EXE=%~2
    shift
    shift
    goto parse_args
)
if /i "%~1"=="--sevenz-exe" (
    set SEVENZ_EXE=%~2
    shift
    shift
    goto parse_args
)
if /i "%~1"=="-s" (
    set SEVENZ_EXE=%~2
    shift
    shift
    goto parse_args
)
if /i "%~1"=="--skip-engine" (
    set SKIP_ENGINE=1
    shift
    goto parse_args
)
if /i "%~1"=="--skip-frontend" (
    set SKIP_FRONTEND=1
    shift
    goto parse_args
)
if /i "%~1"=="--help" goto show_help
if /i "%~1"=="-h" goto show_help
echo Unknown parameter: %~1
goto show_help

:show_help
echo.
echo Usage: build.bat [options]
echo.
echo Options:
echo   --python-exe, -p ^<path^>   Specify Python executable path
echo   --sevenz-exe, -s ^<path^>   Specify 7-Zip executable path
echo   --skip-engine              Skip engine (Python) build
echo   --skip-frontend            Skip frontend build
echo   --help, -h                 Display this help message
echo.
echo Examples:
echo   build.bat --python-exe "C:\Python313\python.exe"
echo   build.bat -p "C:\Python313\python.exe" -s "C:\7-Zip\7z.exe"
echo   build.bat --skip-frontend
echo   build.bat --skip-engine
echo.
exit /b 1

:end_parse_args

REM ============================================
REM 2. Configuration
REM ============================================

if "%PYTHON_EXE%"=="" set PYTHON_EXE=C:\Program Files\Python313\python.exe
if "%SEVENZ_EXE%"=="" set SEVENZ_EXE=C:\Program Files\7-Zip\7z.exe
set ENGINE_DIR=engine
set BUILD_DIR=build
set PYTHON_CORE_DIR=%BUILD_DIR%\python_core
set DIST_DIR=%BUILD_DIR%\dist
set WHEEL_REQUIREMENTS=%BUILD_DIR%\requirements.txt
set ARCHIVE_DIST_DIR=resources

REM ============================================
REM 3. Environment Check
REM ============================================

REM Check if both engine and frontend are skipped
if "%SKIP_ENGINE%"=="1" if "%SKIP_FRONTEND%"=="1" (
    echo Error: Cannot skip both engine and frontend builds
    exit /b 1
)

REM Skip engine environment checks if engine build is disabled
if "%SKIP_ENGINE%"=="1" goto skip_engine_checks

if not exist "%PYTHON_EXE%" (
    echo Local Python environment not found: %PYTHON_EXE%
    echo Please set PYTHON_EXE by one of the following methods:
    echo   1. Use parameter: build.bat --python-exe "path"
    echo   2. Set environment variable: $env:PYTHON_EXE = "C:\Program Files\Python313\python.exe"
    echo   3. Modify default value in build.bat
    exit /b 1
)

if not exist "%SEVENZ_EXE%" (
    echo 7z.exe not found: %SEVENZ_EXE%
    echo Please set SEVENZ_EXE by one of the following methods:
    echo   1. Use parameter: build.bat --sevenz-exe "path"
    echo   2. Set environment variable: $env:SEVENZ_EXE = "C:\Program Files\7-Zip\7z.exe"
    echo   3. Modify default value in build.bat
    exit /b 1
)

uv --version >nul 2>&1
if errorlevel 1 (
    echo uv not found, please install uv first, https://docs.astral.sh/uv/, and ensure uv command is in environment variables
    exit /b 1
)

:skip_engine_checks

REM ============================================
REM 4. Engine Build
REM ============================================

if "%SKIP_ENGINE%"=="1" (
    echo.
    echo ============================================
    echo Engine Build Skipped
    echo ============================================
    goto skip_engine_build
)

echo.
echo ============================================
echo Starting Engine Build
echo ============================================

REM ============================================
REM 4.1. Environment Setup
REM ============================================

echo Cleaning dist directory...
if exist "%DIST_DIR%" (
    rmdir /s /q "%DIST_DIR%"
    if errorlevel 1 (
        echo Failed to clean dist directory
        exit /b 1
    )
)

echo Cleaning requirements.txt...
if exist "%WHEEL_REQUIREMENTS%" (
    del /q "%WHEEL_REQUIREMENTS%"
    if errorlevel 1 (
        echo Failed to delete requirements.txt
        exit /b 1
    )
)

if exist %ENGINE_DIR%\pyproject.toml.backup (
    move /y %ENGINE_DIR%\pyproject.toml.backup %ENGINE_DIR%\pyproject.toml >nul
)

echo Creating build directory structure...
if not exist %BUILD_DIR% mkdir %BUILD_DIR%
if not exist %DIST_DIR% mkdir %DIST_DIR%
if not exist %PYTHON_CORE_DIR% mkdir %PYTHON_CORE_DIR%
if not exist %ARCHIVE_DIST_DIR% mkdir %ARCHIVE_DIST_DIR%
for /f "delims=" %%F in ("%PYTHON_EXE%") do set "PYTHON_SOURCE_DIR=%%~dpF"
if not exist "%PYTHON_CORE_DIR%\python.exe" (
    echo Copying Python environment...
    if exist "%PYTHON_SOURCE_DIR%" (
        xcopy /E /I /Y "%PYTHON_SOURCE_DIR%*" "%PYTHON_CORE_DIR%\"
        if errorlevel 1 (
            echo Python directory copy failed
            exit /b 1
        )
        echo Python environment copied successfully
    ) else (
        echo %PYTHON_SOURCE_DIR% directory not found
        exit /b 1
    )
) else (
    echo Python environment already exists, skipping copy...
)

REM ============================================
REM 4.2. Build Packages
REM ============================================

echo Backing up original and adding workspace
copy %ENGINE_DIR%\pyproject.toml %ENGINE_DIR%\pyproject.toml.backup >nul

REM Dynamically build workspace members list
echo Building workspace members list...
set "WORKSPACE_MEMBERS="

REM Check shared/* directories
for /d %%d in ("%ENGINE_DIR%\shared\*") do (
    if exist "%%d\pyproject.toml" (
        set "MEMBER_PATH=%%~nxd"
        set "WORKSPACE_MEMBERS=!WORKSPACE_MEMBERS! "shared/!MEMBER_PATH!","
    )
)

REM Check servers/* directories
for /d %%d in ("%ENGINE_DIR%\servers\*") do (
    if exist "%%d\pyproject.toml" (
        set "MEMBER_PATH=%%~nxd"
        set "WORKSPACE_MEMBERS=!WORKSPACE_MEMBERS! "servers/!MEMBER_PATH!","
    )
)

REM Check components/* directories
for /d %%d in ("%ENGINE_DIR%\components\*") do (
    if exist "%%d\pyproject.toml" (
        set "MEMBER_PATH=%%~nxd"
        set "WORKSPACE_MEMBERS=!WORKSPACE_MEMBERS! "components/!MEMBER_PATH!","
    )
)

REM Remove trailing comma and build final members list
if defined WORKSPACE_MEMBERS (
    set "WORKSPACE_MEMBERS=!WORKSPACE_MEMBERS:~0,-1!"
) else (
    echo Warning: No valid workspace members found
    set "WORKSPACE_MEMBERS=\"\""
)

echo. >> %ENGINE_DIR%\pyproject.toml
echo [tool.uv.workspace] >> %ENGINE_DIR%\pyproject.toml
echo members = [!WORKSPACE_MEMBERS!] >> %ENGINE_DIR%\pyproject.toml

echo Starting batch build of all packages...
uv build --project %ENGINE_DIR% --all-packages --wheel --out-dir "%DIST_DIR%"
if errorlevel 1 (
    move %ENGINE_DIR%\pyproject.toml.backup %ENGINE_DIR%\pyproject.toml >nul
    exit /b 1
)
move %ENGINE_DIR%\pyproject.toml.backup %ENGINE_DIR%\pyproject.toml >nul
echo All packages built successfully

REM ============================================
REM 4.3. Install Packages
REM ============================================

echo Upgrading pip...
%PYTHON_CORE_DIR%\python.exe -m pip install --upgrade pip 2>nul

echo Generating requirements.txt from built packages...

REM Generate requirements.txt from wheel files using PowerShell
powershell -Command "$files = Get-ChildItem -LiteralPath '%DIST_DIR%' -Filter '*.whl' | ForEach-Object { ([System.Uri]$_.FullName).AbsoluteUri }; Set-Content -Path '%WHEEL_REQUIREMENTS%' -Value '# Generated requirements from local wheels'; Add-Content -Path '%WHEEL_REQUIREMENTS%' -Value $files"

echo Installing packages from requirements.txt...
uv pip install --link-mode=copy --python "%PYTHON_CORE_DIR%\python.exe" --find-links="%DIST_DIR%" -r "%WHEEL_REQUIREMENTS%" --upgrade --force-reinstall -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo Package installation failed
    exit /b 1
)
echo Batch installation successful

echo Pre-bundling lightweight commercial ecosystem packages (IM streams, PDF, cloud storage, Playwright, offline OCR/NLP, archive)...
uv pip install --link-mode=copy --python "%PYTHON_CORE_DIR%\python.exe" websockets dingtalk-stream lark-oapi pymupdf qiniu playwright jieba rarfile -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo Warning: Some core ecosystem packages failed from mirror, retrying default PyPI...
    uv pip install --link-mode=copy --python "%PYTHON_CORE_DIR%\python.exe" websockets dingtalk-stream lark-oapi pymupdf qiniu playwright jieba rarfile
)
uv pip install --link-mode=copy --python "%PYTHON_CORE_DIR%\python.exe" rapidocr-onnxruntime ddddocr photoshop-python-api -i https://pypi.tuna.tsinghua.edu.cn/simple 2>nul
if errorlevel 1 (
    echo Warning: Optional ecosystem packages [rapidocr-onnxruntime, ddddocr, photoshop-python-api] skipped for this Python ABI
)

@REM ===========================================
@REM Run build_meta.py to generate meta and tree
@REM ===========================================
echo Running build_meta.py to generate meta and tree...
%PYTHON_CORE_DIR%\python.exe %ENGINE_DIR%\scripts\build_meta.py
if errorlevel 1 (
    echo build_meta.py execution failed
    exit /b 1
)
if not exist "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\meta\zh_CN\meta.json" (
    echo ERROR: resources\meta\zh_CN\meta.json was not generated
    exit /b 1
)
if not exist "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\meta\en_US\meta.json" (
    echo ERROR: resources\meta\en_US\meta.json was not generated
    exit /b 1
)
echo build_meta.py executed successfully

@REM ===========================================
@REM Bundle pruned built-in AstronBrowser (standard open-source Chromium, no Chrome-for-Testing banner)
@REM ===========================================
echo Installing and pruning built-in AstronBrowser (standard Chromium)...
set "BUILTIN_BROWSER_DST=%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\builtin_browser"
set "CHROMIUM_ZIP_TMP=%SCRIPT_DIR%\%BUILD_DIR%\chromium_win64.zip"
set "CHROMIUM_EXTRACT_TMP=%SCRIPT_DIR%\%BUILD_DIR%\chromium_win64_extract"

powershell -NoProfile -Command "$ErrorActionPreference = 'Stop'; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $base = 'https://www.googleapis.com/download/storage/v1/b/chromium-browser-snapshots/o/Win_x64'; $rev = (Invoke-RestMethod -Uri ($base + '%2FLAST_CHANGE?alt=media') -TimeoutSec 30).ToString().Trim(); Write-Host ('Downloading standard Chromium Win_x64 rev ' + $rev + '...'); $zipUrl = $base + '%2F' + $rev + '%2Fchrome-win.zip?alt=media'; Invoke-WebRequest -Uri $zipUrl -OutFile '%CHROMIUM_ZIP_TMP%' -UseBasicParsing -TimeoutSec 300; if (Test-Path -LiteralPath '%CHROMIUM_EXTRACT_TMP%') { Remove-Item -LiteralPath '%CHROMIUM_EXTRACT_TMP%' -Recurse -Force }; Expand-Archive -LiteralPath '%CHROMIUM_ZIP_TMP%' -DestinationPath '%CHROMIUM_EXTRACT_TMP%' -Force; $chromeExe = Get-ChildItem -LiteralPath '%CHROMIUM_EXTRACT_TMP%' -Filter 'chrome.exe' -File -Recurse | Select-Object -First 1; if ($null -eq $chromeExe) { throw 'chrome.exe not found in chromium snapshot zip' }; $dst = '%BUILTIN_BROWSER_DST%'; if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }; Copy-Item -LiteralPath $chromeExe.DirectoryName -Destination $dst -Recurse -Force; Move-Item -LiteralPath (Join-Path $dst 'chrome.exe') -Destination (Join-Path $dst 'AstronBrowser.exe') -Force; $locales = Join-Path $dst 'locales'; if (Test-Path -LiteralPath $locales) { Get-ChildItem -LiteralPath $locales -Filter '*.pak' | Where-Object { $_.Name -notin @('zh-CN.pak', 'en-US.pak') } | Remove-Item -Force }; Remove-Item -LiteralPath '%CHROMIUM_ZIP_TMP%' -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath '%CHROMIUM_EXTRACT_TMP%' -Recurse -Force -ErrorAction SilentlyContinue; Write-Host ('Bundled standard Chromium as AstronBrowser.exe to ' + $dst)"
if not errorlevel 1 goto builtin_browser_ready

echo Warning: Standard Chromium snapshot download failed, falling back to Playwright Chromium...
set "PLAYWRIGHT_BROWSERS_PATH=%SCRIPT_DIR%\%BUILD_DIR%\pw_browsers"
%PYTHON_CORE_DIR%\python.exe -m playwright install chromium
if errorlevel 1 (
    echo Failed to install Playwright Chromium
    exit /b 1
)
powershell -NoProfile -Command "$srcRoot = '%SCRIPT_DIR%\%BUILD_DIR%\pw_browsers'; $dst = '%BUILTIN_BROWSER_DST%'; $chromeExe = Get-ChildItem -LiteralPath $srcRoot -Filter 'chrome.exe' -File -Recurse | Where-Object { $_.FullName -notmatch 'headless_shell' } | Select-Object -First 1; if ($null -eq $chromeExe) { Write-Error 'chrome.exe not found in Playwright cache'; exit 1 }; if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }; Copy-Item -LiteralPath $chromeExe.DirectoryName -Destination $dst -Recurse -Force; Move-Item -LiteralPath (Join-Path $dst 'chrome.exe') -Destination (Join-Path $dst 'AstronBrowser.exe') -Force; $locales = Join-Path $dst 'locales'; if (Test-Path -LiteralPath $locales) { Get-ChildItem -LiteralPath $locales -Filter '*.pak' | Where-Object { $_.Name -notin @('zh-CN.pak', 'en-US.pak') } | Remove-Item -Force }; Write-Host ('Bundled fallback Playwright Chromium as AstronBrowser.exe to ' + $dst)"
if errorlevel 1 (
    echo Failed to bundle built-in Chromium browser
    exit /b 1
)

:builtin_browser_ready

@REM ===========================================
@REM Build native prebuilt flow host EXE (astron_flow_host.exe) & PiP host (astron_pip_host.exe)
@REM ===========================================
set "HOST_SRC=%ENGINE_DIR%\servers\astronverse-runner\host\astron_flow_host.cpp"
if exist "%HOST_SRC%" (
    where cl >nul 2>&1
    if not errorlevel 1 (
        echo Compiling native prebuilt flow host astron_flow_host.exe...
        cl /nologo /std:c++17 /O2 /MT /EHsc /GS /guard:cf /sdl /utf-8 /DUNICODE /D_UNICODE "%HOST_SRC%" /Fo"%BUILD_DIR%\astron_flow_host.obj" /Fe:"%ARCHIVE_DIST_DIR%\astron_flow_host.exe" /link /SUBSYSTEM:WINDOWS /ENTRY:wmainCRTStartup /DYNAMICBASE /HIGHENTROPYVA /NXCOMPAT /CETCOMPAT user32.lib shell32.lib advapi32.lib
        if errorlevel 1 (
            echo Failed to compile astron_flow_host.exe
            exit /b 1
        )
        copy /Y "%ARCHIVE_DIST_DIR%\astron_flow_host.exe" "%PYTHON_CORE_DIR%\astron_flow_host.exe" >nul
        echo Prebuilt flow host compiled successfully
    ) else (
        echo Warning: MSVC cl.exe not found in PATH, skipping astron_flow_host.exe compilation
    )
)

set "PIP_SRC=%ENGINE_DIR%\native\win-virtual-desktop\src\child_session_host.cpp"
if exist "%PIP_SRC%" (
    where cl >nul 2>&1
    if not errorlevel 1 (
        echo Compiling Windows Child Session PiP host astron_pip_host.exe...
        cl /nologo /std:c++17 /O2 /MT /EHsc /GS /guard:cf /sdl /utf-8 /DUNICODE /D_UNICODE /DWIN32_LEAN_AND_MEAN "%PIP_SRC%" /Fo"%BUILD_DIR%\astron_pip_host.obj" /Fe:"%ARCHIVE_DIST_DIR%\astron_pip_host.exe" /link /SUBSYSTEM:WINDOWS /DYNAMICBASE /HIGHENTROPYVA /NXCOMPAT /CETCOMPAT wtsapi32.lib userenv.lib ole32.lib oleaut32.lib advapi32.lib user32.lib gdi32.lib shell32.lib
        if errorlevel 1 (
            echo Warning: Failed to compile astron_pip_host.exe, continuing without PiP binary
        ) else (
            copy /Y "%ARCHIVE_DIST_DIR%\astron_pip_host.exe" "%PYTHON_CORE_DIR%\astron_pip_host.exe" >nul
            echo PiP host compiled successfully
        )
    )
)

REM ============================================
REM 4.4. Prune Bloat, Package and Release
REM ============================================

echo Pruning non-runtime bloat from python_core (Doc, tests, __pycache__, installers, dev symbols)...
"%PYTHON_CORE_DIR%\python.exe" "%SCRIPT_DIR%\%ENGINE_DIR%\scripts\prune_python_core.py" "%SCRIPT_DIR%\%PYTHON_CORE_DIR%"
if errorlevel 1 (
    echo python_core pruning failed
    exit /b 1
)

echo Compressing python_core directory...
if exist "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z" del /f /q "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z"
cd /d "%PYTHON_CORE_DIR%"
"%SEVENZ_EXE%" a -t7z "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z" "*" >nul
cd /d "%SCRIPT_DIR%"
if errorlevel 1 (
    echo python_core directory compression failed
    exit /b 1
)
echo Python_core directory compressed successfully, file saved to: %SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z

REM ---- 生成 SHA-256 校验文件（与 7z 同级） ----
set "HASH_FILE=%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z.sha256.txt"

if not exist "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z" (
    echo Archive file not found: %SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z
    exit /b 1
)

if exist "%HASH_FILE%" del /f /q "%HASH_FILE%"
set "HASH_VALUE="
for /f "skip=1 tokens=*" %%H in ('certutil -hashfile "%SCRIPT_DIR%\%ARCHIVE_DIST_DIR%\python_core.7z" SHA256 2^>nul') do if not defined HASH_VALUE set "HASH_VALUE=%%H"

if not defined HASH_VALUE (
    echo SHA-256 generation failed
    exit /b 1
)
> "%HASH_FILE%" echo %HASH_VALUE%
echo Hash file generated: %HASH_FILE%

echo.
echo ============================================
echo Engine Build Complete!
echo ============================================

:skip_engine_build

REM ============================================
REM 5. Frontend Build
REM ============================================

if "%SKIP_FRONTEND%"=="1" (
    echo.
    echo ============================================
    echo Frontend Build Skipped
    echo ============================================
    goto skip_frontend_build
)

echo.
echo ============================================
echo Starting Frontend Build
echo ============================================

echo Checking pnpm installation...
call pnpm --version >nul 2>&1
if !errorlevel! neq 0 (
    echo.
    echo ERROR: pnpm not found, please install pnpm first: npm install -g pnpm
    exit /b 1
)
echo pnpm check passed

echo Navigating to frontend directory: %SCRIPT_DIR%\frontend
cd /d "%SCRIPT_DIR%\frontend"
if errorlevel 1 (
    echo Frontend directory not found: %SCRIPT_DIR%\frontend
    exit /b 1
)
echo Successfully entered frontend directory
echo Current directory: %CD%

echo Checking for package.json...
if not exist "package.json" (
    echo ERROR: package.json not found in frontend directory
    cd /d "%SCRIPT_DIR%"
    exit /b 1
)

echo Installing dependencies...
call pnpm install
if !errorlevel! neq 0 (
    echo pnpm install failed
    cd /d "%SCRIPT_DIR%"
    exit /b 1
)

echo Building desktop application...
call pnpm build:desktop
if !errorlevel! neq 0 (
    echo Desktop application build failed
    cd /d "%SCRIPT_DIR%"
    exit /b 1
)

echo Frontend build completed successfully

REM Return to script directory
cd /d "%SCRIPT_DIR%"

:skip_frontend_build

echo.
echo ============================================
echo Full Build Complete!
echo ============================================
echo.
echo Installation package location:
echo   Frontend installer: frontend\packages\electron-app\dist\
