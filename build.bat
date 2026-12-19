@echo off
rem ============================================================================
rem  Laravel Log Analyzer: сборка LaravelLogAnalyzer.exe
rem
rem  Запуск: двойной клик или из консоли:
rem     build.bat              полная сборка (зависимости, тесты, exe, самопроверка)
rem     build.bat --no-tests   без прогона тестов
rem     build.bat --no-install не обновлять зависимости
rem  Результат: dist\LaravelLogAnalyzer.exe
rem ============================================================================
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "RUN_TESTS=1"
set "DO_INSTALL=1"
:parse_args
if "%~1"=="" goto args_done
if /i "%~1"=="--no-tests"   set "RUN_TESTS=0"
if /i "%~1"=="--no-install" set "DO_INSTALL=0"
shift
goto parse_args
:args_done

set "VENV=%~dp0.venv"
set "PY=%VENV%\Scripts\python.exe"
set "APP=LaravelLogAnalyzer"

echo.
echo === [1/5] Окружение Python ===
if exist "%PY%" goto venv_ready
echo .venv не найдено, создаю...
where py >nul 2>nul
if not errorlevel 1 (
    py -3.12 -m venv "%VENV%" 2>nul
    if not exist "%PY%" py -3 -m venv "%VENV%"
) else (
    python -m venv "%VENV%"
)
if not exist "%PY%" (
    echo [ОШИБКА] Не удалось создать .venv. Установите Python 3.12 с https://www.python.org/downloads/
    echo          и отметьте "Add python.exe to PATH".
    goto fail
)
set "DO_INSTALL=1"
:venv_ready
"%PY%" --version

echo.
echo === [2/5] Зависимости ===
if "%DO_INSTALL%"=="1" (
    "%PY%" -m pip install --upgrade pip --disable-pip-version-check -q
    "%PY%" -m pip install -r requirements-dev.txt --disable-pip-version-check -q
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось установить зависимости из requirements-dev.txt
        goto fail
    )
    echo Зависимости установлены.
) else (
    echo Пропущено ^(--no-install^).
)

echo.
echo === [3/5] Тесты ===
if "%RUN_TESTS%"=="1" (
    set "QT_QPA_PLATFORM=offscreen"
    set "PYTHONPATH=%~dp0src"
    "%PY%" -m pytest -q tests
    if errorlevel 1 (
        echo [ОШИБКА] Тесты не прошли, сборка остановлена. Пропустить: build.bat --no-tests
        goto fail
    )
    set "QT_QPA_PLATFORM="
) else (
    echo Пропущено ^(--no-tests^).
)

echo.
echo === [4/5] Сборка exe ^(PyInstaller^) ===
if exist "build" rmdir /s /q "build"
if exist "dist\%APP%.exe" del /q "dist\%APP%.exe"
echo Сборка занимает 1-3 минуты. Полный лог: build.log
"%PY%" -m PyInstaller --noconfirm --clean --distpath dist --workpath build "%APP%.spec" > "build.log" 2>&1
if errorlevel 1 (
    echo.
    echo [ОШИБКА] PyInstaller завершился с ошибкой. Последние строки build.log:
    echo ------------------------------------------------------------
    powershell -NoProfile -Command "Get-Content -Encoding UTF8 -Tail 40 'build.log'"
    echo ------------------------------------------------------------
    goto fail
)
if not exist "dist\%APP%.exe" (
    echo [ОШИБКА] dist\%APP%.exe не создан.
    goto fail
)

echo.
echo === [5/5] Самопроверка собранного exe ===
start "" /wait "dist\%APP%.exe" --self-test "build\self_test.log"
set "ST=%errorlevel%"
if exist "build\self_test.log" type "build\self_test.log"
if not "%ST%"=="0" (
    echo [ОШИБКА] exe собран, но не запускается корректно ^(код %ST%^). Подробности выше.
    goto fail
)

for %%F in ("dist\%APP%.exe") do set "SIZE=%%~zF"
set /a SIZE_MB=SIZE/1048576
set /a SIZE_TENTHS=(SIZE %% 1048576)*10/1048576
echo.
echo ============================================================
echo  Готово: dist\%APP%.exe  ^(!SIZE_MB!.!SIZE_TENTHS! МБ^)
echo ============================================================
if not defined CI pause
exit /b 0

:fail
echo.
echo Сборка не выполнена.
if not defined CI pause
exit /b 1
