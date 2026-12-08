@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if not exist "demo.sqlite3" (
    echo Рядом со start_gradio.cmd не найдена учебная база demo.sqlite3. Распакуйте архив целиком.
    goto failed
)
if not exist ".venv-gradio\Scripts\python.exe" (
    echo Создаю окружение Python 3.12...
    py -3.12 -m venv ".venv-gradio"
    if errorlevel 1 goto failed
)
echo Проверяю библиотеки проекта...
".venv-gradio\Scripts\python.exe" -m pip --disable-pip-version-check install --no-index -q -r requirements-gradio.txt >nul 2>&1
if errorlevel 1 (
    echo Устанавливаю библиотеки. Для первой установки нужен интернет.
    ".venv-gradio\Scripts\python.exe" -m pip --disable-pip-version-check install -r requirements-gradio.txt
    if errorlevel 1 goto failed
)
echo Открываю http://127.0.0.1:7860/ . Оставьте это окно открытым, пока работаете.
".venv-gradio\Scripts\python.exe" gradio_app.py --open
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Запуск прерван. Причина указана выше.
pause
popd
exit /b 1
