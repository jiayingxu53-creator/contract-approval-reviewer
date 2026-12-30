"""Zero-silent-loss contract extractor for .docx, .pdf, .txt, and .md.

Strictly permissive dependencies only:
- python-docx (MIT), lxml (BSD-3-Clause), pypdf (BSD-3-Clause), pdfplumber (MIT)
- Optional CPU OCR: pypdfium2 (Apache-2.0/BSD-3-Clause), rapidocr_onnxruntime (Apache-2.0)
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any
import zipfile

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
MAX_FILE_BYTES_DEFAULT = 50 * 1024 * 1024  # 50 MB safety cap
LOW_TEXT_DENSITY_THRESHOLD = 30  # chars per page


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_path(file_path: str | Path, max_bytes: int) -> Path:
    raw = str(file_path)
    if "\x00" in raw:
        raise ValueError("Invalid path containing null byte.")
    p = Path(raw).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Contract file not found: {p}")
    size = p.stat().st_size
    if size > max_bytes:
        raise ValueError(f"File exceeds safety size limit ({size} > {max_bytes} bytes): {p.name}")
    return p


def _collect_paragraph_text(p_elem: etree._Element) -> str:
    """Collect visible text in a paragraph (excludes w:delText inside w:del)."""
    parts: list[str] = []
    for node in p_elem.iter():
        if node.tag == f"{W}t":
            # skip text inside w:del just in case
            if any(anc.tag == f"{W}del" for anc in node.iterancestors()):
                continue
            if node.text:
                parts.append(node.text)
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag == f"{W}br":
            parts.append("\n")
    return "".join(parts)


def _extract_revision_text(rev_elem: etree._Element, is_del: bool) -> str:
    tag = f"{W}delText" if is_del else f"{W}t"
    return "".join(n.text or "" for n in rev_elem.iter(tag))


def _extract_docx(path: Path) -> dict[str, Any]:
    risk_flags: list[str] = []
    paragraphs: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    existing_revisions: list[dict[str, Any]] = []
    existing_comments: list[dict[str, Any]] = []

    if path.stat().st_size == 0:
        risk_flags.append("EMPTY_DOCUMENT")
        return {
            "paragraphs": paragraphs,
            "tables": tables,
            "existing_revisions": existing_revisions,
            "existing_comments": existing_comments,
            "page_count": 0,
            "risk_flags": risk_flags,
        }

    try:
        zf = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError):
        risk_flags.append("CORRUPTED_FILE")
        return {
            "paragraphs": paragraphs,
            "tables": tables,
            "existing_revisions": existing_revisions,
            "existing_comments": existing_comments,
            "page_count": 0,
            "risk_flags": risk_flags,
        }

    with zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            risk_flags.append("CORRUPTED_FILE")
            return {
                "paragraphs": paragraphs,
                "tables": tables,
                "existing_revisions": existing_revisions,
                "existing_comments": existing_comments,
                "page_count": 0,
                "risk_flags": risk_flags,
            }
        try:
            doc_root = etree.fromstring(zf.read("word/document.xml"))
        except etree.XMLSyntaxError:
            risk_flags.append("CORRUPTED_FILE")
            return {
                "paragraphs": paragraphs,
                "tables": tables,
                "existing_revisions": existing_revisions,
                "existing_comments": existing_comments,
                "page_count": 0,
                "risk_flags": risk_flags,
            }

        body = doc_root.find(f"{W}body")
        if body is None:
            risk_flags.append("EMPTY_DOCUMENT")
        else:
            p_idx = 0
            t_idx = 0
            for child in body:
                if child.tag == f"{W}p":
                    p_idx += 1
                    txt = _collect_paragraph_text(child)
                    paragraphs.append({
                        "anchor": f"P{p_idx:03d}",
                        "text": txt,
                        "is_table_cell": False,
                    })
                elif child.tag == f"{W}tbl":
                    t_idx += 1
                    rows_data: list[list[str]] = []
                    for r_idx, tr in enumerate(child.findall(f"{W}tr"), start=1):
                        row_cells: list[str] = []
                        for c_idx, tc in enumerate(tr.findall(f"{W}tc"), start=1):
                            cell_ps = [_collect_paragraph_text(p) for p in tc.findall(f"{W}p")]
                            cell_text = "\n".join(x for x in cell_ps if x != "").strip()
                            row_cells.append(cell_text)
                            if cell_text:
                                paragraphs.append({
                                    "anchor": f"T{t_idx:02d}-R{r_idx:02d}-C{c_idx:02d}",
                                    "text": cell_text,
                                    "is_table_cell": True,
                                })
                        rows_data.append(row_cells)
                    tables.append({
                        "table_id": f"T{t_idx:02d}",
                        "rows": rows_data,
                    })

        # Existing tracked changes detection
        for tag_name, rev_type, is_del in (("ins", "insert", False), ("del", "delete", True)):
            for elem in doc_root.iter(f"{W}{tag_name}"):
                existing_revisions.append({
                    "id": elem.get(f"{W}id", ""),
                    "type": rev_type,
                    "author": elem.get(f"{W}author", ""),
                    "date": elem.get(f"{W}date", ""),
                    "text": _extract_revision_text(elem, is_del=is_del),
                })
        if existing_revisions:
            risk_flags.append("EXISTING_TRACK_CHANGES")

        # Existing comments detection
        if "word/comments.xml" in names:
            try:
                c_root = etree.fromstring(zf.read("word/comments.xml"))
                for c_elem in c_root.findall(f"{W}comment"):
                    c_text = "\n".join(_collect_paragraph_text(p) for p in c_elem.findall(f"{W}p")).strip()
                    existing_comments.append({
                        "id": c_elem.get(f"{W}id", ""),
                        "author": c_elem.get(f"{W}author", ""),
                        "date": c_elem.get(f"{W}date", ""),
                        "text": c_text,
                    })
                if existing_comments:
                    risk_flags.append("EXISTING_COMMENTS")
            except etree.XMLSyntaxError:
                risk_flags.append("CORRUPTED_COMMENTS_XML")

    non_empty_text = "".join(p["text"].strip() for p in paragraphs)
    if not non_empty_text:
        risk_flags.append("EMPTY_DOCUMENT")

    return {
        "paragraphs": paragraphs,
        "tables": tables,
        "existing_revisions": existing_revisions,
        "existing_comments": existing_comments,
        "page_count": max(1, len(paragraphs) // 35) if non_empty_text else 0,
        "risk_flags": risk_flags,
    }


def _try_ocr_pdf(path: Path) -> list[str]:
    """Optional offline CPU OCR fallback using pypdfium2 + rapidocr_onnxruntime."""
    import pypdfium2 as pdfium  # type: ignore
    from rapidocr_onnxruntime import RapidOCR  # type: ignore

    ocr = RapidOCR()
    doc = pdfium.PdfDocument(str(path))
    pages_text: list[str] = []
    try:
        for i in range(len(doc)):
            page = doc[i]
            bitmap = page.render(scale=2.0)
            pil_image = bitmap.to_pil()
            result, _ = ocr(pil_image)
            lines = [item[1] for item in (result or []) if len(item) >= 2 and item[1]]
            pages_text.append("\n".join(lines))
    finally:
        doc.close()
    return pages_text


def _extract_pdf(path: Path, enable_ocr: bool = False) -> dict[str, Any]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    risk_flags: list[str] = []
    paragraphs: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []

    if path.stat().st_size == 0:
        return {
            "paragraphs": [],
            "tables": [],
            "existing_revisions": [],
            "existing_comments": [],
            "page_count": 0,
            "risk_flags": ["EMPTY_DOCUMENT"],
        }

    try:
        reader = PdfReader(str(path))
    except (PdfReadError, OSError, ValueError):
        return {
            "paragraphs": [],
            "tables": [],
            "existing_revisions": [],
            "existing_comments": [],
            "page_count": 0,
            "risk_flags": ["CORRUPTED_FILE"],
        }

    if reader.is_encrypted:
        try:
            res = reader.decrypt("")
            if res == 0:
                return {
                    "paragraphs": [],
                    "tables": [],
                    "existing_revisions": [],
                    "existing_comments": [],
                    "page_count": 0,
                    "risk_flags": ["ENCRYPTED_PDF"],
                }
        except Exception:
            return {
                "paragraphs": [],
                "tables": [],
                "existing_revisions": [],
                "existing_comments": [],
                "page_count": 0,
                "risk_flags": ["ENCRYPTED_PDF"],
            }

    page_count = len(reader.pages)
    if page_count == 0:
        return {
            "paragraphs": [],
            "tables": [],
            "existing_revisions": [],
            "existing_comments": [],
            "page_count": 0,
            "risk_flags": ["EMPTY_DOCUMENT"],
        }

    page_texts: list[str] = []
    for p in reader.pages:
        try:
            page_texts.append((p.extract_text() or "").strip())
        except Exception:
            page_texts.append("")
            if "PDF_PAGE_EXTRACT_WARNING" not in risk_flags:
                risk_flags.append("PDF_PAGE_EXTRACT_WARNING")

    # Try pdfplumber for tables (silently record warning if unavailable/fails)
    try:
        import pdfplumber

        with pdfplumber.open(str(path)) as pdf:
            t_idx = 0
            for page in pdf.pages:
                for raw_tbl in page.extract_tables() or []:
                    if not raw_tbl:
                        continue
                    t_idx += 1
                    cleaned_rows = [[(c or "").strip() for c in row] for row in raw_tbl]
                    tables.append({"table_id": f"T{t_idx:02d}", "rows": cleaned_rows})
    except Exception:
        risk_flags.append("PDF_TABLE_EXTRACT_FALLBACK")

    avg_density = sum(len(t) for t in page_texts) / max(1, page_count)
    if avg_density < LOW_TEXT_DENSITY_THRESHOLD:
        risk_flags.append("LOW_TEXT_DENSITY")
        if enable_ocr:
            try:
                ocr_texts = _try_ocr_pdf(path)
                if sum(len(t.strip()) for t in ocr_texts) > sum(len(t.strip()) for t in page_texts):
                    page_texts = ocr_texts
                    risk_flags.append("SCAN_OCR_FALLBACK")
                else:
                    risk_flags.append("SCAN_REQUIRES_OCR")
            except Exception:
                risk_flags.append("OCR_UNAVAILABLE_FALLBACK")
        else:
            risk_flags.append("SCAN_REQUIRES_OCR")

    p_idx = 0
    for pg_no, txt in enumerate(page_texts, start=1):
        for line in txt.splitlines():
            clean = line.strip()
            if not clean:
                continue
            p_idx += 1
            paragraphs.append({
                "anchor": f"PG{pg_no:02d}-P{p_idx:03d}",
                "text": clean,
                "is_table_cell": False,
                "page": pg_no,
            })

    if not "".join(p["text"] for p in paragraphs).strip():
        risk_flags.append("EMPTY_DOCUMENT")

    return {
        "paragraphs": paragraphs,
        "tables": tables,
        "existing_revisions": [],
        "existing_comments": [],
        "page_count": page_count,
        "risk_flags": risk_flags,
    }


def _extract_text_file(path: Path) -> dict[str, Any]:
    risk_flags: list[str] = []
    raw_bytes = path.read_bytes()
    if not raw_bytes:
        return {
            "paragraphs": [],
            "tables": [],
            "existing_revisions": [],
            "existing_comments": [],
            "page_count": 0,
            "encoding": "empty",
            "risk_flags": ["EMPTY_DOCUMENT"],
        }

    text: str | None = None
    used_encoding = "utf-8"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            text = raw_bytes.decode(enc)
            used_encoding = enc
            break
        except UnicodeDecodeError:
            continue

    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")
        used_encoding = "utf-8-replace"
        risk_flags.append("ENCODING_FALLBACK")
    elif used_encoding not in ("utf-8-sig", "utf-8"):
        risk_flags.append("ENCODING_FALLBACK")

    paragraphs: list[dict[str, Any]] = []
    p_idx = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        p_idx += 1
        paragraphs.append({
            "anchor": f"P{p_idx:03d}",
            "text": line.strip(),
            "is_table_cell": False,
        })

    if not paragraphs:
        risk_flags.append("EMPTY_DOCUMENT")

    return {
        "paragraphs": paragraphs,
        "tables": [],
        "existing_revisions": [],
        "existing_comments": [],
        "page_count": max(1, len(paragraphs) // 40) if paragraphs else 0,
        "encoding": used_encoding,
        "risk_flags": risk_flags,
    }


def extract_contract(
    file_path: str | Path,
    enable_ocr: bool = False,
    max_bytes: int = MAX_FILE_BYTES_DEFAULT,
) -> dict[str, Any]:
    """Extract structured content, metadata, SHA256, and explicit risk flags."""
    p = _validate_path(file_path, max_bytes=max_bytes)
    stat = p.stat()
    ext = p.suffix.lower()
    sha256 = compute_sha256(p)

    if ext == ".docx":
        data = _extract_docx(p)
        fmt = "docx"
    elif ext == ".pdf":
        data = _extract_pdf(p, enable_ocr=enable_ocr)
        fmt = "pdf"
    elif ext in {".txt", ".md", ".markdown"}:
        data = _extract_text_file(p)
        fmt = ext.lstrip(".")
    else:
        raise ValueError(f"Unsupported contract format: {ext} (supported: .docx, .pdf, .txt, .md)")

    paragraphs = data["paragraphs"]
    body_text = "\n".join(item["text"] for item in paragraphs if item["text"].strip())
    risk_flags = list(dict.fromkeys(data["risk_flags"]))  # preserve order, deduplicate

    return {
        "source_path": str(p),
        "source_name": p.name,
        "source_stem": p.stem,
        "source_sha256": sha256,
        "file_size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
        "extracted_at": datetime.now(tz=timezone.utc).isoformat(),
        "format": fmt,
        "encoding": data.get("encoding", "xml/binary"),
        "page_count": data["page_count"],
        "paragraphs": paragraphs,
        "tables": data["tables"],
        "existing_revisions": data["existing_revisions"],
        "existing_comments": data["existing_comments"],
        "full_text": body_text,
        "stats": {
            "paragraph_count": len(paragraphs),
            "table_count": len(data["tables"]),
            "char_count": len(body_text),
            "existing_revision_count": len(data["existing_revisions"]),
            "existing_comment_count": len(data["existing_comments"]),
        },
        "risk_flags": risk_flags,
    }
