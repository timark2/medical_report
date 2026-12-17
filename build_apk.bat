@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem APK build script. Requires tools installed at F:\android-tools

if not exist "F:\android-tools\gradle-8.9\bin\gradle.bat" (
    echo ERROR: Gradle not found at F:\android-tools\gradle-8.9
    pause
    exit /b 1
)

set "JAVA_HOME=F:\android-tools\jdk-17.0.21+9"
call F:\android-tools\gradle-8.9\bin\gradle.bat assembleDebug --no-daemon
if errorlevel 1 (
    echo BUILD FAILED
    pause
    exit /b 1
)

copy /y "android\app\build\outputs\apk\debug\app-debug.apk" "MedReport.apk" >nul
echo.
echo OK: %~dp0MedReport.apk
pause
