@echo off
chcp 65001 >nul
setlocal

for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        "%%P" "%~dp0patch_gui.py"
        exit /b %errorlevel%
    )
)

where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0patch_gui.py"
    exit /b %errorlevel%
)

echo [错误] 未检测到可用的 Python，请安装 Python 3.10+ 或直接运行 Releases 中的 .exe 版本。
pause
exit /b 1
