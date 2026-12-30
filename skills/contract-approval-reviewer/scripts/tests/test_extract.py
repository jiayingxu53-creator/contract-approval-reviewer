from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

from docx import Document
from lxml import etree

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from extract import extract_contract

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"


def _inject_existing_rev_and_comment(docx_path: Path) -> None:
    """Inject one pre-existing w:ins, one w:del, and one comment into docx_path."""
    with zipfile.ZipFile(docx_path, "r") as zin:
        entries = {n: zin.read(n) for n in zin.namelist()}
    root = etree.fromstring(entries["word/document.xml"])
    body = root.find(f"{W}body")
    p = body.find(f"{W}p")

    d = etree.SubElement(p, f"{W}del", {f"{W}id": "10", f"{W}author": "Counterparty"})
    dr = etree.SubElement(d, f"{W}r")
    dt = etree.SubElement(dr, f"{W}delText")
    dt.text = "旧条款"

    ins = etree.SubElement(p, f"{W}ins", {f"{W}id": "11", f"{W}author": "Counterparty"})
    ir = etree.SubElement(ins, f"{W}r")
    it = etree.SubElement(ir, f"{W}t")
    it.text = "新条款"

    etree.SubElement(p, f"{W}commentRangeStart", {f"{W}id": "12"})
    etree.SubElement(p, f"{W}commentRangeEnd", {f"{W}id": "12"})
    cr = etree.SubElement(p, f"{W}r")
    etree.SubElement(cr, f"{W}commentReference", {f"{W}id": "12"})

    c_root = etree.Element(f"{W}comments", nsmap={"w": W_NS})
    c = etree.SubElement(c_root, f"{W}comment", {f"{W}id": "12", f"{W}author": "LegalA"})
    cp = etree.SubElement(c, f"{W}p")
    crr = etree.SubElement(cp, f"{W}r")
    ct = etree.SubElement(crr, f"{W}t")
    ct.text = "既有历史批注"

    entries["word/document.xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    entries["word/comments.xml"] = etree.tostring(c_root, xml_declaration=True, encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(docx_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for n, data in entries.items():
            zout.writestr(n, data)


def _write_minimal_pdf(path: Path, ascii_text: str) -> None:
    """Write a minimal valid single-page PDF containing ascii_text (no external deps)."""
    stream_body = f"BT /F1 12 Tf 72 720 Td ({ascii_text}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream_body)} >> stream\n".encode("latin-1") + stream_body + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(buf))
        buf.extend(o)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    path.write_bytes(bytes(buf))


class TestExtract(unittest.TestCase):
    def test_docx_paragraphs_tables_revisions_and_comments(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.docx"
            doc = Document()
            doc.add_paragraph("甲方：测试科技有限公司")
            doc.add_paragraph("乙方：供应商有限公司")
            tbl = doc.add_table(rows=2, cols=2)
            tbl.cell(0, 0).text = "阶段"
            tbl.cell(0, 1).text = "比例"
            tbl.cell(1, 0).text = "首付款"
            tbl.cell(1, 1).text = "30%"
            doc.save(str(p))
            _inject_existing_rev_and_comment(p)

            res = extract_contract(p)
            self.assertEqual(res["format"], "docx")
            self.assertEqual(len(res["source_sha256"]), 64)
            self.assertEqual(res["stats"]["table_count"], 1)
            self.assertEqual(res["stats"]["existing_revision_count"], 2)
            self.assertEqual(res["stats"]["existing_comment_count"], 1)
            self.assertIn("EXISTING_TRACK_CHANGES", res["risk_flags"])
            self.assertIn("EXISTING_COMMENTS", res["risk_flags"])
            self.assertTrue(any(x["anchor"] == "T01-R02-C02" and x["text"] == "30%" for x in res["paragraphs"]))

    def test_empty_and_corrupted_docx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty_p = Path(td) / "empty.docx"
            empty_p.write_bytes(b"")
            res1 = extract_contract(empty_p)
            self.assertIn("EMPTY_DOCUMENT", res1["risk_flags"])

            bad_p = Path(td) / "bad.docx"
            bad_p.write_bytes(b"not a real zip file")
            res2 = extract_contract(bad_p)
            self.assertIn("CORRUPTED_FILE", res2["risk_flags"])

    def test_gb18030_txt_fallback_and_empty_txt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gb_p = Path(td) / "legacy.txt"
            gb_p.write_bytes("采购合同\n甲方：示例公司\n总价：人民币壹拾万元整".encode("gb18030"))
            res = extract_contract(gb_p)
            self.assertEqual(res["encoding"], "gb18030")
            self.assertIn("ENCODING_FALLBACK", res["risk_flags"])
            self.assertIn("采购合同", res["full_text"])

            e_p = Path(td) / "empty.txt"
            e_p.write_bytes(b"")
            res_e = extract_contract(e_p)
            self.assertIn("EMPTY_DOCUMENT", res_e["risk_flags"])

    def test_pdf_text_extraction_and_low_density(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdf_ok = Path(td) / "ok.pdf"
            _write_minimal_pdf(pdf_ok, "Master Services Agreement total fee RMB 100000 governing law PRC")
            res = extract_contract(pdf_ok)
            self.assertEqual(res["format"], "pdf")
            self.assertIn("Master Services Agreement", res["full_text"])
            self.assertNotIn("LOW_TEXT_DENSITY", res["risk_flags"])

            pdf_low = Path(td) / "low.pdf"
            _write_minimal_pdf(pdf_low, "Hi")
            res_low = extract_contract(pdf_low, enable_ocr=False)
            self.assertIn("LOW_TEXT_DENSITY", res_low["risk_flags"])
            self.assertIn("SCAN_REQUIRES_OCR", res_low["risk_flags"])

    def test_security_boundaries(self) -> None:
        with self.assertRaises(ValueError):
            extract_contract("bad\x00path.docx")
        with self.assertRaises(FileNotFoundError):
            extract_contract("definitely_missing_contract_file_12345.docx")
        with tempfile.TemporaryDirectory() as td:
            big_p = Path(td) / "big.txt"
            big_p.write_text("hello world", encoding="utf-8")
            with self.assertRaises(ValueError):
                extract_contract(big_p, max_bytes=5)
            bad_ext = Path(td) / "file.exe"
            bad_ext.write_bytes(b"MZ")
            with self.assertRaises(ValueError):
                extract_contract(bad_ext)


if __name__ == "__main__":
    unittest.main()
