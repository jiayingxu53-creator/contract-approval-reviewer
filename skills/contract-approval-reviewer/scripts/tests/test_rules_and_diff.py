from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sys
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from diff import diff_contracts, render_diff_markdown
from rules import (
    check_amount_consistency,
    check_contract,
    check_payment_ratios,
    check_tax_consistency,
    parse_cn_upper_amount,
)


def _mock_extracted(lines: list[str], flags: list[str] | None = None) -> dict:
    paras = [{"anchor": f"P{i:03d}", "text": t, "is_table_cell": False} for i, t in enumerate(lines, start=1)]
    return {
        "source_name": "mock.docx",
        "source_sha256": "a" * 64,
        "paragraphs": paras,
        "full_text": "\n".join(lines),
        "risk_flags": flags or [],
    }


class TestRulesAndDiff(unittest.TestCase):
    def test_cn_upper_amount_parser(self) -> None:
        self.assertEqual(parse_cn_upper_amount("壹拾贰万叁仟肆佰伍拾元伍角陆分"), Decimal("123450.56"))
        self.assertEqual(parse_cn_upper_amount("伍拾万元整"), Decimal("500000.00"))
        self.assertEqual(parse_cn_upper_amount("壹佰零伍万圆整"), Decimal("1050000.00"))
        self.assertIsNone(parse_cn_upper_amount("无效文本"))

    def test_amount_match_and_mismatch(self) -> None:
        ok = _mock_extracted(["本合同总价为人民币壹拾万元整（小写：¥100,000.00）。"])
        f_ok, amt_ok = check_amount_consistency(ok["paragraphs"])
        self.assertEqual(f_ok, [])
        self.assertEqual(amt_ok, Decimal("100000.00"))

        bad = _mock_extracted(["本合同总价为人民币壹拾贰万元整（小写：¥100,000.00）。"])
        f_bad, amt_bad = check_amount_consistency(bad["paragraphs"])
        self.assertEqual(len(f_bad), 1)
        self.assertEqual(f_bad[0]["rule_id"], "AMOUNT_MISMATCH")
        self.assertEqual(f_bad[0]["severity"], "P0")
        self.assertEqual(amt_bad, Decimal("120000.00"))

    def test_payment_ratios_single_and_multi_paragraph(self) -> None:
        ok = _mock_extracted(["付款方式：首付30%，验收款50%，质保尾款20%。"])
        self.assertEqual(check_payment_ratios(ok["paragraphs"]), [])

        bad = _mock_extracted(["分期付款：预付款30%，进度款40%，尾款25%。"])
        res = check_payment_ratios(bad["paragraphs"])
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["rule_id"], "PAYMENT_RATIO_NOT_100")

        multi_bad = _mock_extracted([
            "1）首付款：合同签订后支付30%；",
            "2）验收款：上线验收后支付40%；",
            "3）质保尾款：一年后支付20%。",
        ])
        res_m = check_payment_ratios(multi_bad["paragraphs"])
        self.assertEqual(len(res_m), 1)
        self.assertEqual(res_m[0]["severity"], "P0")

    def test_tax_consistency(self) -> None:
        bad = _mock_extracted(["不含税金额100,000.00元，税率13%，含税总价110,000.00元，开具增值税专用发票。"])
        res = check_tax_consistency(bad["paragraphs"], contract_type="procurement")
        self.assertTrue(any(f["rule_id"] == "TAX_CALC_MISMATCH" for f in res))

        hint = _mock_extracted(["合同含税总价为100,000元。"])
        res2 = check_tax_consistency(hint["paragraphs"], contract_type="sales")
        self.assertTrue(any(f["rule_id"] == "MISSING_TAX_TYPE_HINT" for f in res2))

    def test_legal_redlines_and_approval_routing(self) -> None:
        doc = _mock_extracted([
            "甲方：A公司 统一社会信用代码：91110000123456789A",
            "乙方：B公司",
            "合同总价为人民币壹佰万元整（¥1,000,000.00），开具6%增值税专用发票。",
            "服务交付物验收合格后付款100%。",
            "乙方承担无限连带责任，不设上限。",
            "违约金为合同总价的40%。",
            "本合同下所有知识产权均归甲方单独所有。",
            "双方保密，违约须赔偿。",
            "争议提交北京仲裁委员会仲裁或向甲方所在地人民法院起诉。",
            "签字盖章 日期",
        ])
        res = check_contract(doc, stance="party_b", contract_type="tech_service", is_standard_template=False)
        rule_ids = {f["rule_id"] for f in res["findings"]}
        self.assertIn("DUAL_DISPUTE_CLAUSE", rule_ids)
        self.assertIn("UNLIMITED_LIABILITY", rule_ids)
        self.assertIn("EXCESSIVE_PENALTY", rule_ids)
        self.assertIn("BACKGROUND_IP_GRAB", rule_ids)

        rt = res["approval_routing"]
        self.assertEqual(rt["verdict"], "建议驳回重谈")
        self.assertIn("CEO/总经理", rt["approval_chain"])
        self.assertIn("法务部负责人", rt["approval_chain"])

    def test_diff_sensitive_detection(self) -> None:
        v1 = _mock_extracted(["甲方应在收到发票后30日内付款。", "违约金为合同总价的5%。"])
        v2 = _mock_extracted(["甲方应在收到发票后90日内付款。", "违约金为合同总价的20%。"])
        d = diff_contracts(v1, v2)
        self.assertEqual(d["summary"]["modified"], 2)
        self.assertEqual(d["summary"]["sensitive_changes"], 2)
        md = render_diff_markdown(d)
        self.assertIn("高敏感", md)
        self.assertIn("[-3-]{+9+}0", md)
        self.assertIn("[-5-]{+20+}%", md)

    def test_stage3_regression_fixes(self) -> None:
        # Regression 1: "500万元" must NOT trigger false AMOUNT_MISMATCH (bare "万元")
        nda = _mock_extracted(["如乙方违反保密义务，应向甲方支付固定保密违约金500万元。"])
        f_nda, amt = check_amount_consistency(nda["paragraphs"])
        self.assertEqual(f_nda, [])
        self.assertIsNone(amt)
        nda_res = check_contract(nda, stance="party_b", contract_type="nda")
        self.assertIn("ONE_SIDED_NDA_PENALTY", {f["rule_id"] for f in nda_res["findings"]})

        # Regression 2: "不含税金额" must NOT be misread as "含税金额"
        tax_ok = _mock_extracted(["服务费含税总价为人民币捌拾伍万元整（¥850,000.00），不含税金额801,886.79元，税率6%，开具增值税专用发票。"])
        tax_res = check_tax_consistency(tax_ok["paragraphs"], contract_type="tech_service")
        self.assertFalse(any(f["rule_id"] == "TAX_CALC_MISMATCH" for f in tax_res))

        # Regression 3: EMPTY_DOCUMENT must trigger P0 blocker & return verdict
        empty = _mock_extracted([], flags=["EMPTY_DOCUMENT"])
        e_res = check_contract(empty, stance="neutral", contract_type="general")
        self.assertEqual(e_res["approval_routing"]["verdict"], "退回补充（文档为空或无法读取）")
        self.assertIn("EXTRACT_EMPTY_DOCUMENT", {f["rule_id"] for f in e_res["findings"]})

        # Regression 4: AMOUNT_MISMATCH target_text must be a literal substring in source paragraph
        mm = _mock_extracted(["总价人民币壹佰贰拾万元整（小写：¥1,000,000.00）。"])
        f_mm, _ = check_amount_consistency(mm["paragraphs"])
        self.assertEqual(len(f_mm), 1)
        self.assertIn(f_mm[0]["target_text"], mm["paragraphs"][0]["text"])


if __name__ == "__main__":
    unittest.main()
