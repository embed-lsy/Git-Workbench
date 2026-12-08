@echo off
setlocal
pushd "%~dp0" || (
    echo Cannot open the Git Workbench folder.
    pause
    exit /b 1
)

echo Starting Git Workbench...
python.exe -B -u -m git_workbench
set "GIT_WORKBENCH_EXIT=%ERRORLEVEL%"
popd

if not "%GIT_WORKBENCH_EXIT%"=="0" (
    echo(
    echo Git Workbench exited with error %GIT_WORKBENCH_EXIT%.
    echo Check the error above. See README.md for Python and PySide6 setup.
    pause
)
exit /b %GIT_WORKBENCH_EXIT%
