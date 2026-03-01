@echo off
setlocal
echo ============================================
echo   IndumOli POS - Versión Web
echo ============================================
echo.

if not exist .venv (
    echo [i] Creando entorno virtual...
    python -m venv .venv
)

call .venv\Scripts\activate
pip install -r requirements_web.txt -q

echo [✔] Iniciando servidor web...
echo [🌐] URL: http://localhost:5000
echo [👤] Login: admin / admin
echo ============================================
echo.
echo Presioná Ctrl+C para detener el servidor
echo.

python app.py

pause
endlocal