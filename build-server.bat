@echo off
rem ============================================================
rem  Builds thor-mirror-server.jar, the small program that runs on
rem  the console for sound and control.
rem  The first time, downloads a portable Java (JDK 17) and Google's
rem  Android build tools into the "tools" folder (about 500 MB).
rem  Nothing is installed on Windows. Later builds take seconds.
rem ============================================================
title Build the console part of Thor Mirror
cd /d "%~dp0"
setlocal
set "NOPAUSE=%~1"
set "TOOLS=%~dp0tools"
set "JDK=%TOOLS%\jdk"
set "SDK=%TOOLS%\android-sdk"
set "BUILD_TOOLS=34.0.0"
set "PLATFORM=android-33"
set "ANDROID_JAR=%SDK%\platforms\%PLATFORM%\android.jar"
if not exist "%TOOLS%" mkdir "%TOOLS%"

rem ---------- 1. Portable Java ----------
if exist "%JDK%\bin\javac.exe" goto :have_jdk
echo [1/4] Downloading a portable Java, JDK 17 (about 190 MB)...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse' -OutFile 'tools\jdk.zip'; Expand-Archive 'tools\jdk.zip' -DestinationPath 'tools\jdk-tmp' -Force; $d = Get-ChildItem 'tools\jdk-tmp' | Select-Object -First 1; Move-Item $d.FullName 'tools\jdk'; Remove-Item 'tools\jdk-tmp' -Recurse -Force; Remove-Item 'tools\jdk.zip'"
if not exist "%JDK%\bin\javac.exe" goto :failed
:have_jdk
set "JAVA_HOME=%JDK%"
set "PATH=%JDK%\bin;%PATH%"

rem ---------- 2. Android command-line tools ----------
set "SDKMANAGER=%SDK%\cmdline-tools\latest\bin\sdkmanager.bat"
if exist "%SDKMANAGER%" goto :have_cmdline
echo [2/4] Downloading the Android command-line tools (about 150 MB)...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip' -OutFile 'tools\cmdline.zip'; Expand-Archive 'tools\cmdline.zip' -DestinationPath 'tools\cmdline-tmp' -Force; New-Item -ItemType Directory -Force 'tools\android-sdk\cmdline-tools' | Out-Null; Move-Item 'tools\cmdline-tmp\cmdline-tools' 'tools\android-sdk\cmdline-tools\latest'; Remove-Item 'tools\cmdline-tmp' -Recurse -Force; Remove-Item 'tools\cmdline.zip'"
if not exist "%SDKMANAGER%" goto :failed
:have_cmdline

rem ---------- 3. Android platform and build tools ----------
if exist "%ANDROID_JAR%" if exist "%SDK%\build-tools\%BUILD_TOOLS%\d8.bat" goto :have_sdk
rem Google's license must be accepted by you, once.
if exist "%SDK%\licenses\android-sdk-license" goto :have_license
if /i "%NOPAUSE%"=="nopause" goto :need_license
echo.
echo ================================================================
echo  Google asks you to accept the license of its Android SDK tools
echo  before downloading them. Read it below, then type y and Enter
echo  for each license. Type n to refuse: nothing will be downloaded.
echo ================================================================
echo.
call "%SDKMANAGER%" --sdk_root="%SDK%" --licenses
if not exist "%SDK%\licenses\android-sdk-license" goto :refused
:have_license
echo [3/4] Downloading the Android platform and build tools (about 150 MB)...
call "%SDKMANAGER%" --sdk_root="%SDK%" "platforms;%PLATFORM%" "build-tools;%BUILD_TOOLS%"
if not exist "%ANDROID_JAR%" goto :failed
if not exist "%SDK%\build-tools\%BUILD_TOOLS%\d8.bat" goto :failed
:have_sdk

rem ---------- 4. Build ----------
echo [4/4] Building thor-mirror-server.jar...
if exist build-server rmdir /s /q build-server
mkdir build-server\classes
mkdir build-server\dex
pushd server\src
"%JDK%\bin\javac.exe" -source 8 -target 8 -Xlint:-options -encoding UTF-8 -bootclasspath "%ANDROID_JAR%" -d "%~dp0build-server\classes" com\thormirror\*.java
set "RESULT=%ERRORLEVEL%"
popd
if not "%RESULT%"=="0" goto :failed
"%JDK%\bin\jar.exe" cf build-server\classes.jar -C build-server\classes .
if errorlevel 1 goto :failed
call "%SDK%\build-tools\%BUILD_TOOLS%\d8.bat" --min-api 30 --lib "%ANDROID_JAR%" --output build-server\dex build-server\classes.jar
if not exist build-server\dex\classes.dex goto :failed
if exist thor-mirror-server.jar del thor-mirror-server.jar
"%JDK%\bin\jar.exe" cf thor-mirror-server.jar -C build-server\dex classes.dex
if not exist thor-mirror-server.jar goto :failed

echo.
echo Done: thor-mirror-server.jar
if /i not "%NOPAUSE%"=="nopause" pause
exit /b 0

:need_license
echo LICENSE_NEEDED: double-click build-server.bat once to read and accept
echo Google's Android SDK license, then build again.
exit /b 2

:refused
echo.
echo The license was not accepted, so the Android tools were not downloaded.
if /i not "%NOPAUSE%"=="nopause" pause
exit /b 1

:failed
echo.
echo The build stopped. Read the messages above.
if /i not "%NOPAUSE%"=="nopause" pause
exit /b 1
