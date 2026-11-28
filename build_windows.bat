@echo off
chcp 65001 >nul
REM === MoaView Windows 빌드 ===
REM  준비물: Python 3.11 이상 (python.org), 설치 파일까지 만들려면 Inno Setup 6
python -m venv .venv || goto :err
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller || goto :err
pyinstaller moaview.spec --noconfirm --clean || goto :err
echo.
echo [완료] dist\MoaView\MoaView.exe
where iscc >nul 2>nul && (
  iscc installer\windows.iss && echo [완료] 설치 파일: dist\MoaView-Setup.exe
) || (
  if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" installer\windows.iss && echo [완료] 설치 파일: dist\MoaView-Setup.exe
  ) else (
    echo Inno Setup 이 없어 설치 파일은 건너뜀. dist\MoaView 폴더를 그대로 써도 됩니다.
  )
)
pause
exit /b 0
:err
echo 빌드 실패
pause
exit /b 1
