@echo off
rem ============================================================
rem  一鍵啟動：雙擊這個檔案就會
rem   1. 開一個視窗跑網站（uvicorn，對應 README 的視窗 B）
rem   2. 開一個視窗跑寄信程式（mail.notifier，透過 MCP 寄信，對應視窗 C）
rem   3. 等網站準備好後自動用瀏覽器打開登入頁
rem  已經在執行的程式不會重複開。要停止就把那兩個視窗關掉。
rem ============================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "ENV_NAME=coursereg"
set "URL=http://localhost:8000/"

rem ---- 找 conda 的 activate.bat（常見的安裝位置，找不到再用 where conda）----
set "ACT="
for %%P in ("%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\anaconda3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3") do (
  if not defined ACT if exist "%%~P\Scripts\activate.bat" set "ACT=%%~P\Scripts\activate.bat"
)
if not defined ACT for /f "delims=" %%C in ('where conda 2^>nul') do (
  if not defined ACT if exist "%%~dpC..\Scripts\activate.bat" set "ACT=%%~dpC..\Scripts\activate.bat"
)
if not defined ACT (
  echo 找不到 conda。請確認已安裝 Anaconda / Miniconda，或在 start.bat 裡手動設定 ACT 的路徑。
  pause
  exit /b 1
)

rem ---- 網站：8000 埠已經有人在聽就跳過 ----
netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if errorlevel 1 (
  echo 啟動網站 uvicorn ...
  start "B - uvicorn" cmd /k call "%ACT%" %ENV_NAME% ^&^& uvicorn app.main:app --reload
) else (
  echo 網站已經在執行，跳過。
)

rem ---- 寄信程式：已經有 python 在跑 mail.notifier 就跳過 ----
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*mail.notifier*' -and $_.Name -like 'python*' }) { exit 0 } else { exit 1 }"
if errorlevel 1 (
  echo 啟動寄信程式 mail.notifier ...
  start "C - mail.notifier" cmd /k call "%ACT%" %ENV_NAME% ^&^& python -m mail.notifier
) else (
  echo 寄信程式已經在執行，跳過。
)

rem ---- 等網站回應（最多 30 秒）再打開瀏覽器 ----
echo 等待網站啟動 ...
for /l %%i in (1,1,30) do (
  curl -s -o nul "%URL%" && goto open
  timeout /t 1 /nobreak >nul
)
echo 30 秒內網站沒有回應，請看「B - uvicorn」視窗的錯誤訊息。
pause
exit /b 1

:open
start "" "%URL%"
exit /b 0
