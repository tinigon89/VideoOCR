@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo   VideoOCR - Cai them cho card NVIDIA
echo ==========================================
echo.
echo Cai PyTorch ban CUDA, audio-separator va onnxruntime-gpu cho hai viec:
echo   - Tach giong khoi nhac nen truoc khi nhan dang
echo   - Doc phu de tren hinh (OCR) bang GPU, nhanh gap khoang 4 lan CPU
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
"%PY%" -m pip install -r requirements-gpu.txt
if errorlevel 1 goto fail

echo [..] Dang doi onnxruntime sang ban GPU
"%PY%" -m videoocr.gpu --onnxruntime-gpu
if errorlevel 1 goto fail

"%PY%" -c "import torch; print('[OK] GPU: ' + torch.cuda.get_device_name(0) if torch.cuda.is_available() else '[!] PyTorch khong thay GPU, tach nen va OCR se chay bang CPU.')"
echo.
echo [OK] Xong. OCR tu dung GPU. Tach nen thi bat o "Tach giong khoi nhac nen"
echo      o trang Nhan dang giong noi; lan dau app tai model BS-RoFormer (khoang 640 MB).
pause
exit /b 0

:fail
echo.
echo [X] Cai that bai. Kiem tra ket noi mang roi chay lai.
pause
exit /b 1
