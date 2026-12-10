@echo off
setlocal

echo ============================================
echo  Building Desktop Guide.exe
echo ============================================
echo.
echo If this fails with "pyinstaller is not recognized",
echo run:  pip install pyinstaller
echo.

REM Start clean, so an old build never hides a new problem.
rmdir /s /q build 2>nul
rmdir /s /q dist 2>nul
del /q DesktopGuide.spec 2>nul

pyinstaller ^
    --onefile ^
    --windowed ^
    --name DesktopGuide ^
    --collect-all customtkinter ^
    --hidden-import PIL._tkinter_finder ^
    --hidden-import groq ^
    --hidden-import google.genai ^
    --hidden-import google.genai.types ^
    --hidden-import ollama ^
    main.py

if errorlevel 1 (
    echo.
    echo Build failed - scroll up for the error from PyInstaller.
    exit /b 1
)

REM Give the dist folder a starter .env.example. This is only the
REM placeholder file - your real .env and keys are never copied in.
if exist .env.example (
    copy /y .env.example dist\.env.example >nul
    echo Copied .env.example into dist\
) else (
    echo Note: no .env.example found here, so none was copied.
    echo Create one next to main.py so new copies of the app come with it.
)

echo.
echo Done. Your app is at: dist\DesktopGuide.exe
echo Next: in dist\, copy .env.example to .env and add your real key.
endlocal