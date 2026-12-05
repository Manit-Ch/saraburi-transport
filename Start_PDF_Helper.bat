@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Transport Distance PDF Helper
python pdf_helper.py
pause
