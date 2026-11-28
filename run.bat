@echo off
cd /d "%~dp0"
rem VTracer crash (access violation) di Python 3.14 -> pakai 3.12/3.13 kalau ada
set PYCMD=python
py -3.12 -c "import sys" >nul 2>&1 && set PYCMD=py -3.12
if "%PYCMD%"=="python" py -3.13 -c "import sys" >nul 2>&1 && set PYCMD=py -3.13
echo Python yang dipakai: %PYCMD%
%PYCMD% -c "import vtracer, PIL" >nul 2>&1 || %PYCMD% -m pip install -r requirements.txt
if exist gemini_key.txt goto haskey
echo.
echo Metadata otomatis butuh API key Gemini gratis: https://aistudio.google.com/apikey
set /p GKEY=Tempel API key di sini (Enter = lewati metadata): 
if defined GKEY >gemini_key.txt echo %GKEY%
:haskey
set GMODEL=gemini-2.5-flash
if not exist gemini_key.txt goto run
if exist gemini_model.txt set /p GMODEL=<gemini_model.txt
echo.
set GIN=
set /p GIN=Nama model Gemini [%GMODEL%] (Enter = pakai ini): 
if defined GIN set GMODEL=%GIN%
>gemini_model.txt echo %GMODEL%
:run
%PYCMD% trace2eps.py -i --clean --gemini-model "%GMODEL%"
pause
