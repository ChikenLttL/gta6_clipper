@echo off
title ChikenClips - Fabrica Automatica
color 0A

:: Ir directamente a la carpeta del proyecto
cd /d "%~dp0"

echo ===================================================
echo    INICIANDO CHIKENCLIPS AUTO-FACTORY...
echo    (No cierres esta ventana negra mientras uses la app)
echo ===================================================
echo.

:: Lanzar Streamlit (abrira el navegador automaticamente)
py -m streamlit run app.py

pause