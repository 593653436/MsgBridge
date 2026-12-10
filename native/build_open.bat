@echo off
setlocal
set "HERE=%~dp0"
set "ROOT=%HERE%.."
set "OUT=%~1"
if "%OUT%"=="" set "OUT=%HERE%MsgBridgeOpen.exe"
set "ICO=%~2"
if "%ICO%"=="" set "ICO=%ROOT%\app.ico"

set "VCVARS="
for %%P in (
  "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
  "C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
  "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"
  "C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat"
) do (
  if exist %%P set "VCVARS=%%~P"
)
if "%VCVARS%"=="" (
  echo ERROR: Visual Studio 2022 vcvars64.bat not found
  exit /b 1
)

call "%VCVARS%" >nul
if errorlevel 1 exit /b 1

rc /nologo /DICON_FILE="\"%ICO:\=\\%\"" /fo "%HERE%msgbridge_open.res" "%HERE%msgbridge_open.rc"
if errorlevel 1 exit /b 1

cl /nologo /O2 /Os /W4 /GS- /DUNICODE /D_UNICODE /Fo"%HERE%msgbridge_open.obj" /c "%HERE%msgbridge_open.c"
if errorlevel 1 exit /b 1

link /nologo /NODEFAULTLIB /ENTRY:WinMainEntry /SUBSYSTEM:WINDOWS /OPT:REF /OPT:ICF /MERGE:.rdata=.text /OUT:"%OUT%" "%HERE%msgbridge_open.obj" "%HERE%msgbridge_open.res" kernel32.lib user32.lib shell32.lib
if errorlevel 1 exit /b 1

echo BUILT: %OUT%
