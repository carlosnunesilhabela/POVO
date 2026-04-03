@echo off
chcp 65001 >nul
echo.
echo ============================================================
echo   P.O.V.O. — Instalador
echo   Painel de Observacao e Visibilidade Oficial
echo ============================================================
echo.

:: ---- Detectar ambiente Python ----
set "USE_CONDA=0"
set "PYTHON_CMD=python"

where conda >nul 2>&1
if %errorlevel% equ 0 (
    echo [*] Conda detectado. Usando ambiente conda.
    set "USE_CONDA=1"
) else (
    where python >nul 2>&1
    if %errorlevel% equ 0 (
        echo [*] Python detectado. Usando venv.
    ) else (
        where python3 >nul 2>&1
        if %errorlevel% equ 0 (
            set "PYTHON_CMD=python3"
            echo [*] Python3 detectado. Usando venv.
        ) else (
            echo [ERRO] Nem Conda nem Python foram encontrados.
            echo.
            echo Instale o Python 3.12 ou superior:
            echo   https://www.python.org/downloads/
            echo.
            echo IMPORTANTE: marque "Add Python to PATH" durante a instalacao.
            echo.
            pause
            exit /b 1
        )
    )
)

:: Verificar versao do Python
%PYTHON_CMD% -c "import sys; exit(0 if sys.version_info >= (3, 12) else 1)" 2>nul
if %errorlevel% neq 0 (
    echo [AVISO] Python 3.12 ou superior recomendado.
    %PYTHON_CMD% --version
    echo.
)

:: ---- Instalar dependencias ----
if "%USE_CONDA%"=="1" (
    echo [1/5] Criando/atualizando ambiente conda 'povo'...
    conda env create -f environment.yml 2>nul
    if %errorlevel% neq 0 (
        echo   Ambiente ja existe. Atualizando...
        conda env update -f environment.yml --prune
    )
    echo.
    echo [2/5] Ativando ambiente conda...
    call conda activate povo
    if %errorlevel% neq 0 (
        echo [AVISO] Nao foi possivel ativar o ambiente conda.
        echo Tente rodar este script pelo Anaconda Prompt.
    )
    echo   Instalando dependencias extras do requirements.txt...
    pip install pytesseract Pillow --quiet 2>nul
) else (
    echo [1/5] Criando ambiente virtual Python...
    if not exist "venv" (
        %PYTHON_CMD% -m venv venv
        if %errorlevel% neq 0 (
            echo [ERRO] Falha ao criar ambiente virtual.
            echo Verifique sua instalacao do Python.
            pause
            exit /b 1
        )
        echo   Ambiente virtual criado em venv\
    ) else (
        echo   Ambiente virtual ja existe.
    )
    echo.
    echo [2/5] Ativando ambiente e instalando dependencias...
    call venv\Scripts\activate.bat
    pip install -r requirements.txt --quiet
    if %errorlevel% neq 0 (
        echo [AVISO] Algumas dependencias podem ter falhado.
        echo Tente novamente ou veja os erros acima.
    )
)

echo.
echo [3/5] Instalando Playwright (navegador para Camara)...
playwright install chromium 2>nul
if %errorlevel% neq 0 (
    echo [AVISO] Falha ao instalar Playwright.
    echo O painel funciona normalmente sem ele.
    echo Playwright so e necessario para buscar atas da Camara.
)

echo.
echo [4/5] Verificando Tesseract OCR...
where tesseract >nul 2>&1
if %errorlevel% neq 0 (
    echo [AVISO] Tesseract OCR nao encontrado.
    echo Sem ele, PDFs escaneados usam Claude Vision (custo de API).
    echo Para instalar: https://github.com/UB-Mannheim/tesseract/wiki
    echo Marque "Add to PATH" durante a instalacao.
) else (
    echo   Tesseract encontrado.
    tesseract --version 2>&1 | findstr /C:"tesseract"
)

echo.
echo [5/5] Configuracao final...

:: Criar pastas de dados
if not exist "data\pdfs\camara" mkdir "data\pdfs\camara"
if not exist "data\pdfs\conselhos" mkdir "data\pdfs\conselhos"
if not exist "data\pdfs\base_legal" mkdir "data\pdfs\base_legal"
if not exist "data\reports" mkdir "data\reports"

:: Criar .env se nao existe
if not exist ".env" (
    if exist ".env.example" (
        copy .env.example .env >nul
        echo   Arquivo .env criado a partir do .env.example
    ) else (
        echo ANTHROPIC_API_KEY=sua-chave-aqui> .env
        echo   Arquivo .env criado.
    )
    echo.
    echo ============================================================
    echo   IMPORTANTE: adicione sua chave da API Anthropic no .env
    echo   Abra o arquivo .env e substitua:
    echo   ANTHROPIC_API_KEY=sua-chave-aqui
    echo   pela sua chave em: https://console.anthropic.com
    echo ============================================================
) else (
    echo   Arquivo .env ja existe.
)

:: Verificar dependencias
echo.
echo [*] Verificando instalacao...
%PYTHON_CMD% -c "import flask, anthropic, requests, pdfplumber; print('  Dependencias principais OK')" 2>nul
if %errorlevel% neq 0 (
    echo [AVISO] Algumas dependencias podem estar faltando.
    echo Rode: pip install -r requirements.txt
)

echo.
echo ============================================================
echo   Instalacao concluida!
echo.
if "%USE_CONDA%"=="1" (
    echo   Para rodar o P.O.V.O.:
    echo     1. Abra o Anaconda Prompt
    echo     2. cd %cd%
    echo     3. conda activate povo
    echo     4. python povo.py
    echo     5. Acesse http://localhost:5000
) else (
    echo   Para rodar o P.O.V.O.:
    echo     1. Abra o Prompt de Comando (cmd)
    echo     2. cd %cd%
    echo     3. venv\Scripts\activate
    echo     4. python povo.py
    echo     5. Acesse http://localhost:5000
)
echo.
echo   API Key (opcional para licitacoes via regex):
echo     Edite o .env e adicione sua ANTHROPIC_API_KEY
echo     Obtenha em: https://console.anthropic.com
echo ============================================================
echo.
pause
