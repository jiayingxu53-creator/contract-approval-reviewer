from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

from docx import Document
from openpyxl import load_workbook

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import contract_cli


class TestReportAndCLI(unittest.TestCase):
    def test_end_to_end_pipeline_docx_and_txt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            src = td_p / "purchase.docx"
            out_dir = td_p / "out_docx"
            doc = Document()
            doc.add_paragraph("设备采购合同")
            doc.add_paragraph("甲方：星河科技有限公司 统一社会信用代码：91110000123456789X")
            doc.add_paragraph("乙方：远航设备有限公司")
            doc.add_paragraph("合同总价为人民币壹拾贰万元整（小写：¥100,000.00），开具13%增值税专用发票。")
            doc.add_paragraph("付款方式：预付30%，验收40%，质保金20%。")
            doc.add_paragraph("乙方应承担全部直接和间接损失，不设上限。")
            doc.add_paragraph("争议提交北京仲裁委员会仲裁或向甲方所在地人民法院起诉。")
            doc.add_paragraph("甲乙双方盖章并签署日期。")
            doc.save(str(src))
            before_sha = hashlib.sha256(src.read_bytes()).hexdigest()

            rc = contract_cli.main([
                "pipeline",
                str(src),
                "--stance", "party_a",
                "--type", "procurement",
                "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)
            after_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            self.assertEqual(before_sha, after_sha)

            expected = [
                "01_审批签报.md",
                "02_逐条审查与修改意见书.md",
                "03_purchase_redlined.docx",
                "04_审批台账.csv",
                "04_审批台账.xlsx",
                "_AUDIT_MANIFEST.md",
            ]
            for fn in expected:
                self.assertTrue((out_dir / fn).is_file(), f"Missing deliverable: {fn}")

            # CSV UTF-8-SIG BOM check
            csv_bytes = (out_dir / "04_审批台账.csv").read_bytes()
            self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))

            # XLSX multi-sheet check
            wb = load_workbook(str(out_dir / "04_审批台账.xlsx"))
            self.assertEqual(wb.sheetnames, ["审批汇总", "条款风险明细", "规则核验日志"])

            # Non-docx pipeline should explicitly flag SOURCE_NOT_DOCX_NO_REDLINE
            txt = td_p / "nda.txt"
            txt.write_text("双向保密协议\n甲方与乙方相互保密，有效期三年。\n争议由北京人民法院管辖。\n签字盖章", encoding="utf-8")
            out_txt = td_p / "out_txt"
            rc2 = contract_cli.main([
                "pipeline",
                str(txt),
                "--stance", "neutral",
                "--type", "nda",
                "--standard-template",
                "--out-dir", str(out_txt),
            ])
            self.assertEqual(rc2, 0)
            manifest = (out_txt / "_AUDIT_MANIFEST.md").read_text(encoding="utf-8")
            self.assertIn("SOURCE_NOT_DOCX_NO_REDLINE", manifest)


if __name__ == "__main__":
    unittest.main()
