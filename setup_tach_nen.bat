@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo   VideoOCR - Cai thu vien tach nen
echo ==========================================
echo.
echo Tuy chon "Tach giong khoi nhac nen" can PyTorch ban CUDA va audio-separator.
echo Se tai ve khoang 3 GB. Can card NVIDIA, driver tu 570 tro len.
echo.

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [X] Chua co moi truong ao. Chay setup.bat truoc.
    pause
    exit /b 1
)

echo [..] Dang cai PyTorch ban CUDA 12.8
"%PY%" -m pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 goto fail

echo [..] Dang cai audio-separator
"%PY%" -m pip install -r requirements-tach-nen.txt
if errorlevel 1 goto fail

"%PY%" -c "import torch; print('[OK] GPU: ' + torch.cuda.get_device_name(0) if torch.cuda.is_available() else '[!] PyTorch khong thay GPU, tach nen se chay bang CPU va rat cham.')"
echo.
echo [OK] Xong. Bat o "Tach giong khoi nhac nen" o trang Nhan dang giong noi.
echo      Lan chay dau app tu tai model BS-RoFormer (khoang 640 MB).
pause
exit /b 0

:fail
echo.
echo [X] Cai that bai. Kiem tra ket noi mang roi chay lai.
pause
exit /b 1
