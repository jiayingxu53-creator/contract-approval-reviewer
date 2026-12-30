from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

from docx import Document
from docx.shared import RGBColor
from lxml import etree

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from redline import apply_redline_plan, verify_redlined_docx

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"


class TestRedlineAndQA(unittest.TestCase):
    def test_inline_replace_delete_insert_and_table_cell(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.docx"
            dst = Path(td) / "dst_redlined.docx"
            doc = Document()
            p1 = doc.add_paragraph()
            r = p1.add_run("违约金为合同总价的40%，并按日计算。")
            r.bold = True
            p2 = doc.add_paragraph("双方应在争议发生时向人民法院起诉。")
            p3 = doc.add_paragraph("本条款应保留并补充说明。")
            tbl = doc.add_table(rows=1, cols=2)
            tbl.cell(0, 0).text = "付款账期"
            tbl.cell(0, 1).text = "90日"
            doc.save(str(src))

            plan = {
                "author": "TestLegal",
                "initials": "TL",
                "items": [
                    {
                        "id": "R1",
                        "action": "replace",
                        "paragraph_anchor": "P001",
                        "target_text": "40%",
                        "replacement_text": "20%",
                        "comment": "违约金下调至20%",
                    },
                    {
                        "id": "R2",
                        "action": "delete",
                        "paragraph_anchor": "P002",
                        "target_text": "并",
                        "comment": "不存在测试",
                    },
                    {
                        "id": "R3",
                        "action": "insert_after",
                        "paragraph_anchor": "P003",
                        "target_text": "补充说明",
                        "replacement_text": "（需双方书面确认）",
                        "comment": "补充书面确认要件",
                    },
                    {
                        "id": "R4",
                        "action": "replace",
                        "paragraph_anchor": "T01-R01-C02",
                        "target_text": "90日",
                        "replacement_text": "30日",
                        "comment": "缩短账期",
                    },
                ],
            }
            _ = p2, p3
            log = apply_redline_plan(src, plan, dst)
            self.assertEqual(log["applied_inline_count"], 3)
            self.assertEqual(log["not_found_count"], 1)
            self.assertIn("REDLINE_TARGET_NOT_FOUND", log["risk_flags"])

            qa = verify_redlined_docx(dst, original_path=src)
            self.assertTrue(qa["passed"], msg=str(qa["errors"]))

            # Refuse overwriting source
            with self.assertRaises(ValueError):
                apply_redline_plan(src, plan, src)

    def test_safety_downgrades(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.docx"
            dst = Path(td) / "dst.docx"
            doc = Document()
            doc.add_paragraph("短段落全文将被替换导致比例超过百分之八十阈值。")
            doc.add_paragraph("重复词出现于本段。")
            doc.add_paragraph("重复词再次出现于本段。")
            pmix = doc.add_paragraph()
            r1 = pmix.add_run("跨样式")
            r1.bold = True
            r2 = pmix.add_run("异构文本片段")
            r2.font.color.rgb = RGBColor(0xFF, 0x00, 0x00)
            doc.save(str(src))

            plan = {
                "items": [
                    {
                        "id": "D1",
                        "action": "replace",
                        "paragraph_anchor": "P001",
                        "target_text": "短段落全文将被替换导致比例超过百分之八十阈值。",
                        "replacement_text": "新文本",
                        "comment": "超大编辑应降级",
                    },
                    {
                        "id": "D2",
                        "action": "replace",
                        "target_text": "重复词",
                        "replacement_text": "新词",
                        "comment": "多处歧义应降级",
                    },
                    {
                        "id": "D3",
                        "action": "replace",
                        "paragraph_anchor": "P004",
                        "target_text": "跨样式异构文本片段",
                        "replacement_text": "统一文本",
                        "comment": "跨异构run应降级",
                    },
                ]
            }
            log = apply_redline_plan(src, plan, dst)
            self.assertEqual(log["applied_inline_count"], 0)
            self.assertEqual(log["downgraded_count"], 3)
            reasons = {d["reason"] for d in log["downgraded"]}
            self.assertEqual(reasons, {"OVERSIZED_EDIT", "AMBIGUOUS_TARGET", "CROSS_RUN_SPAN"})
            self.assertTrue(verify_redlined_docx(dst, original_path=src)["passed"])

    def test_qa_detects_broken_comment_and_del_with_wt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "broken.docx"
            doc = Document()
            doc.add_paragraph("测试段落")
            doc.save(str(bad))
            # Corrupt XML inside document.xml: add orphan commentRangeStart and w:t inside w:del
            with zipfile.ZipFile(bad, "r") as zin:
                entries = {n: zin.read(n) for n in zin.namelist()}
            root = etree.fromstring(entries["word/document.xml"])
            p = root.find(f"{W}body").find(f"{W}p")
            etree.SubElement(p, f"{W}commentRangeStart", {f"{W}id": "999"})
            d = etree.SubElement(p, f"{W}del", {f"{W}id": "dup", f"{W}author": "X"})
            r = etree.SubElement(d, f"{W}r")
            t = etree.SubElement(r, f"{W}t")
            t.text = "非法w:t"
            entries["word/document.xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            with zipfile.ZipFile(bad, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for n, data in entries.items():
                    zout.writestr(n, data)

            qa = verify_redlined_docx(bad)
            self.assertFalse(qa["passed"])
            err_blob = "\n".join(qa["errors"])
            self.assertIn("comment_id_symmetry", err_blob)
            self.assertIn("del_uses_delText", err_blob)
            self.assertIn("revision_ids_unique", err_blob)


if __name__ == "__main__":
    unittest.main()
