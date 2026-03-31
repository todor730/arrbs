@echo off
setlocal

cd /d "%~dp0"

set "REMOTE_URL=https://github.com/todor730/arrbs.git"
set "DEFAULT_BRANCH=main"
set "CURRENT_BRANCH="

echo ==========================================
echo GitHub update script
echo Repo: %REMOTE_URL%
echo Folder: %CD%
echo ==========================================
echo.

where git >nul 2>&1
if errorlevel 1 (
    echo ERROR: Git is not installed or not in PATH.
    pause
    exit /b 1
)

if not exist ".git" (
    echo Initializing git repository...
    git init
    if errorlevel 1 goto :error

    set "CURRENT_BRANCH=%DEFAULT_BRANCH%"
    git branch -M %CURRENT_BRANCH%
    if errorlevel 1 goto :error
) else (
    for /f "delims=" %%i in ('git branch --show-current 2^>nul') do set "CURRENT_BRANCH=%%i"
    if not defined CURRENT_BRANCH set "CURRENT_BRANCH=%DEFAULT_BRANCH%"
)

git remote get-url origin >nul 2>&1
if errorlevel 1 (
    echo Adding origin...
    git remote add origin "%REMOTE_URL%"
    if errorlevel 1 goto :error
) else (
    echo Updating origin...
    git remote set-url origin "%REMOTE_URL%"
    if errorlevel 1 goto :error
)

set /p COMMIT_MSG=Commit message [default: update]: 
if not defined COMMIT_MSG set "COMMIT_MSG=update"

echo.
echo Staging files...
git add -A
if errorlevel 1 goto :error

git diff --cached --quiet
if errorlevel 1 (
    echo Creating commit...
    git commit -m "%COMMIT_MSG%"
    if errorlevel 1 goto :error
) else (
    echo No new changes to commit.
)

echo.
echo Pushing branch "%CURRENT_BRANCH%" to origin...
git push -u origin "%CURRENT_BRANCH%"
if errorlevel 1 goto :error

echo.
echo Upload completed successfully.
pause
exit /b 0

:error
echo.
echo Upload failed. Check the git message above.
pause
exit /b 1
