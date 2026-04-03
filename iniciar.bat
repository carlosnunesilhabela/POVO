@echo off
chcp 65001 >nul
title P.O.V.O. — Painel de Observacao e Visibilidade Oficial

:: Detecta ambiente
if exist "venv\Scripts\activate.bat" (
    call venv\Scripts\activate.bat
) else (
    where conda >nul 2>&1
    if %errorlevel% equ 0 (
        call conda activate povo 2>nul
    )
)

:: Verifica se Flask está disponível
python -c "import flask" 2>nul
if %errorlevel% neq 0 (
    echo.
    echo [ERRO] Dependencias nao encontradas.
    echo Rode instalar.bat primeiro.
    echo.
    pause
    exit /b 1
)

echo.
echo   Iniciando P.O.V.O...
echo   Acesse: http://localhost:5000
echo   Para parar: feche esta janela ou Ctrl+C
echo.

python povo.py
pause
