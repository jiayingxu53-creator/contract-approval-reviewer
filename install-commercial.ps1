param(
    [switch]$WithOCR
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ReqFile = Join-Path $ScriptDir "requirements-commercial.txt"

Write-Host "[contract-approval-reviewer] Installing commercial-safe core dependencies..." -ForegroundColor Cyan
python -m pip install --upgrade pip
python -m pip install -r $ReqFile

if ($WithOCR) {
    Write-Host "[contract-approval-reviewer] Installing optional offline CPU OCR dependencies (Apache-2.0 / BSD-3-Clause)..." -ForegroundColor Cyan
    python -m pip install "pypdfium2>=4.26.0" "rapidocr-onnxruntime>=1.3.0"
}

Write-Host "[contract-approval-reviewer] Verifying imports..." -ForegroundColor Cyan
python -c "import docx, lxml, pypdf, pdfplumber, yaml, openpyxl; print('CORE_OK')"
if ($WithOCR) {
    python -c "import pypdfium2, rapidocr_onnxruntime; print('OCR_OK')"
}

Write-Host "[contract-approval-reviewer] Installation complete." -ForegroundColor Green
