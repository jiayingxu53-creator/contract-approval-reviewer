# Third-Party Licenses & Commercial Compliance Declaration

All code authored inside `contract-approval-reviewer` is released under the **MIT License**.
Every direct and optional runtime dependency listed below uses a permissive open-source license suitable for internal commercial deployment and closed-source integration. **Zero GPL, AGPL, LGPL, or CC-BY-NC packages are imported or bundled.**

## 1. Core Dependencies (Required for full pipeline)

| Package | Purpose | License | Upstream Attribution |
| :--- | :--- | :--- | :--- |
| `python-docx` | Read `.docx` structure & QA reopen verification | MIT | https://github.com/python-openxml/python-docx |
| `lxml` | Parse & construct OOXML (`w:ins`, `w:del`, `comments.xml`) | BSD-3-Clause | https://github.com/lxml/lxml |
| `pypdf` | Extract text & detect encryption from PDF contracts | BSD-3-Clause | https://github.com/py-pdf/pypdf |
| `pdfplumber` | Extract table structures from text-based PDFs | MIT | https://github.com/jsvine/pdfplumber |
| `PyYAML` | Load commercial playbooks & approval routing matrices | MIT | https://github.com/yaml/pyyaml |
| `openpyxl` | Generate styled multi-sheet Excel approval logs (`.xlsx`) | MIT | https://foss.heptajet.org/openpyxl/openpyxl |

## 2. Optional Dependencies (Offline Scanned-PDF OCR Fallback)

| Package | Purpose | License | Upstream Attribution |
| :--- | :--- | :--- | :--- |
| `pypdfium2` | Render scanned PDF pages to images on CPU | Apache-2.0 / BSD-3-Clause | https://github.com/pypdfium2-team/pypdfium2 |
| `rapidocr-onnxruntime` | Local offline CPU OCR for Chinese/English scanned contracts | Apache-2.0 | https://github.com/RapidAI/RapidOCR |

## 3. Python Standard Library

Uses standard modules including `argparse`, `csv`, `datetime`, `decimal`, `difflib`, `hashlib`, `json`, `pathlib`, `re`, `tempfile`, `unittest`, `xml.etree.ElementTree`, and `zipfile` — all licensed under **PSF-2.0**.

## 4. Explicitly Excluded Copyleft / Restricted Libraries

The following packages are intentionally **NOT** used or bundled to preserve closed-source commercial safety:
- `PyMuPDF` / `fitz` / `pymupdf4llm` (AGPL-3.0)
- `extract-msg`, `marker-pdf`, `pandoc` binaries (GPL-2.0 / GPL-3.0)
- `py7zr` (LGPL-2.1)
- Third-party contract skill texts carrying `CC-BY-NC` or unspecified licenses
