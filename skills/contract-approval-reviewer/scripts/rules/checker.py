"""Deterministic PRC commercial contract rule checker & approval routing engine.

Covers:
- Chinese uppercase vs Arabic lowercase RMB amount consistency (Exact Decimal math)
- Installment payment percentage sum verification (= 100%)
- Tax-inclusive / tax-exclusive / VAT rate consistency
- Required elements completeness by contract type
- Position-aware PRC legal/commercial redline pattern scanning
- YAML-driven enterprise approval routing matrix
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import re
from typing import Any

import yaml

PLAYBOOKS_DIR = Path(__file__).resolve().parents[2] / "playbooks"
DEFAULT_PLAYBOOK = PLAYBOOKS_DIR / "default-cn-commercial.yaml"
DEFAULT_MATRIX = PLAYBOOKS_DIR / "approval-matrix.example.yaml"

CN_DIGITS = {
    "零": 0, "〇": 0,
    "壹": 1, "一": 1,
    "贰": 2, "貳": 2, "两": 2, "二": 2,
    "叁": 3, "參": 3, "三": 3,
    "肆": 4, "四": 4,
    "伍": 5, "五": 5,
    "陆": 6, "陸": 6, "六": 6,
    "柒": 7, "七": 7,
    "捌": 8, "八": 8,
    "玖": 9, "九": 9,
}
CN_SMALL_UNITS = {"拾": 10, "十": 10, "佰": 100, "百": 100, "仟": 1000, "千": 1000}
CN_BIG_UNITS = {"万": 10000, "萬": 10000, "亿": 100000000, "億": 100000000}

UPPER_AMOUNT_RE = re.compile(
    r"((?:[零〇壹贰貳叁參肆伍陆陸柒捌玖拾佰仟]+[万萬亿億]*)+[圆元](?:[零〇壹贰貳叁參肆伍陆陸柒捌玖][角分]?){0,4}整?)"
)
ARABIC_AMOUNT_RE = re.compile(
    r"(?:人民币|RMB|￥|¥|小写[：:\s]*|¥\s*)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(万元|万|元)?"
)
ARABIC_FALLBACK_RE = re.compile(
    r"([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)\s*(万元|元)"
)
PAYMENT_SENTENCE_HINT_RE = re.compile(r"(付款|支付|分期|预付|首付|进度款|尾款|质保金|验收款|结算)")
PERCENT_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*[%％]")
TAX_RATE_RE = re.compile(r"(?:税率[为：\s]*|增值税.{0,6}?|VAT\s*)(13|9|6|3|1)\s*[%％]")


def _parse_cn_int_section(text: str) -> Decimal:
    total = Decimal(0)
    section = Decimal(0)
    current = Decimal(0)
    for ch in text:
        if ch in CN_DIGITS:
            current = Decimal(CN_DIGITS[ch])
        elif ch in CN_SMALL_UNITS:
            unit = Decimal(CN_SMALL_UNITS[ch])
            if current == 0:
                current = Decimal(1)
            section += current * unit
            current = Decimal(0)
        elif ch in CN_BIG_UNITS:
            unit = Decimal(CN_BIG_UNITS[ch])
            section = (section + current) * unit
            total += section
            section = Decimal(0)
            current = Decimal(0)
    return total + section + current


def parse_cn_upper_amount(text: str) -> Decimal | None:
    """Parse Chinese uppercase RMB amount (e.g., 壹拾贰万叁仟肆佰伍拾元伍角整) to Decimal yuan."""
    if not text:
        return None
    s = text.strip().replace(" ", "").replace("人民币", "").rstrip("整正")
    if "圆" in s:
        int_part, frac_part = s.split("圆", 1)
    elif "元" in s:
        int_part, frac_part = s.split("元", 1)
    else:
        return None
    yuan = _parse_cn_int_section(int_part)
    cents = Decimal(0)
    jiao_match = re.search(r"([零〇壹贰貳叁參肆伍陆陸柒捌玖])角", frac_part)
    fen_match = re.search(r"([零〇壹贰貳叁參肆伍陆陸柒捌玖])分", frac_part)
    if jiao_match:
        cents += Decimal(CN_DIGITS[jiao_match.group(1)]) * Decimal("0.1")
    if fen_match:
        cents += Decimal(CN_DIGITS[fen_match.group(1)]) * Decimal("0.01")
    return (yuan + cents).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _to_decimal_amount(num_str: str, unit: str | None) -> Decimal | None:
    try:
        val = Decimal(num_str.replace(",", ""))
    except InvalidOperation:
        return None
    if unit in ("万元", "万"):
        val *= Decimal(10000)
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def check_amount_consistency(paragraphs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Decimal | None]:
    """Compare paired Chinese uppercase and Arabic lowercase RMB figures in the same paragraph."""
    findings: list[dict[str, Any]] = []
    max_amount: Decimal | None = None

    for para in paragraphs:
        text = para["text"]
        anchor = para["anchor"]
        upper_matches = list(UPPER_AMOUNT_RE.finditer(text))
        if not upper_matches:
            # still record Arabic amounts to infer contract value
            for m in ARABIC_AMOUNT_RE.finditer(text):
                val = _to_decimal_amount(m.group(1), m.group(2))
                if val is not None and (max_amount is None or val > max_amount):
                    max_amount = val
            continue

        for um in upper_matches:
            upper_raw = um.group(1)
            upper_val = parse_cn_upper_amount(upper_raw)
            if upper_val is None:
                continue
            if max_amount is None or upper_val > max_amount:
                max_amount = upper_val

            # Search nearby window (prefer before/after uppercase within same paragraph)
            arabic_val: Decimal | None = None
            arabic_raw = ""
            # First search Arabic prefixed amounts
            candidates = list(ARABIC_AMOUNT_RE.finditer(text))
            if not candidates:
                candidates = list(ARABIC_FALLBACK_RE.finditer(text))
            if candidates:
                # pick candidate closest to uppercase match position
                best = min(candidates, key=lambda c: abs(c.start() - um.start()))
                arabic_raw = best.group(0).strip()
                arabic_val = _to_decimal_amount(best.group(1), best.group(2))
                if arabic_val is not None and (max_amount is None or arabic_val > max_amount):
                    max_amount = arabic_val

            if arabic_val is not None and abs(upper_val - arabic_val) > Decimal("0.01"):
                findings.append({
                    "rule_id": "AMOUNT_MISMATCH",
                    "severity": "P0",
                    "category": "价款与算术校验",
                    "title": "人民币大小写金额不一致",
                    "anchor": anchor,
                    "target_text": upper_raw,
                    "snippet": text[:160],
                    "detail": f"大写金额解析为 ¥{upper_val:,.2f}，邻近小写金额为 ¥{arabic_val:,.2f}（差额 ¥{abs(upper_val - arabic_val):,.2f}）。",
                    "legal_basis": "票据及商事合同严谨性原则（通常以大写为准但极易引发履约争议）",
                    "suggestion": "请立即核实最终商务总价，统一修正大小写金额表述并由业务与财务双签确认。",
                    "negotiation_fallback": "重新出具修正版合同并在签章前复核报价单。",
                })

    return findings, max_amount


def check_payment_ratios(paragraphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect installment schedules in payment clauses/tables and verify percentages sum to 100%."""
    findings: list[dict[str, Any]] = []
    # Collect paragraphs that look like installment steps
    payment_paras = [p for p in paragraphs if PAYMENT_SENTENCE_HINT_RE.search(p["text"])]

    # Case 1: single paragraph mentions >= 2 installment percentages
    checked_single: set[str] = set()
    for p in payment_paras:
        pcts = [Decimal(m.group(1)) for m in PERCENT_RE.finditer(p["text"])]
        # exclude tax rates explicitly written as "税率13%" / "6%增值税"
        filtered: list[Decimal] = []
        for m in PERCENT_RE.finditer(p["text"]):
            ctx = p["text"][max(0, m.start() - 6): min(len(p["text"]), m.end() + 6)]
            if any(k in ctx for k in ("税率", "增值税", "违约金", "滞纳金", "利息", "折扣")):
                continue
            filtered.append(Decimal(m.group(1)))
        if len(filtered) >= 2:
            total = sum(filtered, Decimal(0))
            if abs(total - Decimal(100)) > Decimal("0.01"):
                checked_single.add(p["anchor"])
                findings.append({
                    "rule_id": "PAYMENT_RATIO_NOT_100",
                    "severity": "P0",
                    "category": "价款与付款",
                    "title": f"分期付款比例合计不等于 100%（当前合计 {total.normalize()}%）",
                    "anchor": p["anchor"],
                    "target_text": p["text"][:60],
                    "snippet": p["text"][:160],
                    "detail": f"检测到付款比例序列 {[float(x) for x in filtered]}，合计为 {total}%，与 100% 存在偏差 {total - Decimal(100)}%。",
                    "legal_basis": "企业财税与结算内控红线",
                    "suggestion": "核对各阶段付款节点比例（预付款/里程碑款/验收款/质保金），确保总和严格等于 100%。",
                    "negotiation_fallback": "如尾款以实际结算为准，请明确写明差额结算公式。",
                })

    # Case 2: consecutive non-single payment paragraphs (e.g., 1）预付30% / 2）验收40% / 3）尾款25%)
    step_re = re.compile(r"^\s*(?:[0-9一二三四五六七八九十]+[、.．)）]|第[一二三四五六]笔|第[一二三四五六]期|（[0-9一二三四五六]）|\([0-9]+\))")
    group: list[tuple[dict[str, Any], Decimal]] = []

    def _flush_group() -> None:
        if len(group) >= 2:
            total = sum((v for _, v in group), Decimal(0))
            if abs(total - Decimal(100)) > Decimal("0.01"):
                anchors = ", ".join(p["anchor"] for p, _ in group)
                vals = [float(v) for _, v in group]
                first_p = group[0][0]
                findings.append({
                    "rule_id": "PAYMENT_RATIO_NOT_100",
                    "severity": "P0",
                    "category": "价款与付款",
                    "title": f"分期付款比例合计不等于 100%（当前合计 {total.normalize()}%）",
                    "anchor": anchors,
                    "target_text": first_p["text"][:60],
                    "snippet": " | ".join(p["text"][:45] for p, _ in group)[:180],
                    "detail": f"跨段落付款节点比例 {vals} 合计为 {total}%，偏差 {total - Decimal(100)}%。",
                    "legal_basis": "企业财税与结算内控红线",
                    "suggestion": "核对各期付款比例（预付/交付/验收/质保），修正至合计 100%。",
                    "negotiation_fallback": "明确未覆盖比例的结算触发条件。",
                })

    for p in paragraphs:
        if p["anchor"] in checked_single:
            _flush_group()
            group = []
            continue
        if p["is_table_cell"]:
            continue
        txt = p["text"]
        if step_re.search(txt) and PAYMENT_SENTENCE_HINT_RE.search(txt):
            matches = [
                Decimal(m.group(1))
                for m in PERCENT_RE.finditer(txt)
                if not any(k in txt[max(0, m.start() - 6): min(len(txt), m.end() + 6)] for k in ("税率", "增值税", "违约金", "滞纳金"))
            ]
            if len(matches) == 1:
                group.append((p, matches[0]))
                continue
        if group:
            _flush_group()
            group = []
    if group:
        _flush_group()

    return findings


def check_tax_consistency(paragraphs: list[dict[str, Any]], contract_type: str) -> list[dict[str, Any]]:
    """Verify tax-inclusive / tax-exclusive / VAT rate math & flag missing invoice type."""
    findings: list[dict[str, Any]] = []
    if contract_type == "nda":
        return findings

    full_text = "\n".join(p["text"] for p in paragraphs)
    incl_re = re.compile(r"(?<!不)含税[总金价款额费]{0,4}[为：:\s¥￥RMB]*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(万元|元)?")
    excl_re = re.compile(r"不含税[总金价款额费]{0,4}[为：:\s¥￥RMB]*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(万元|元)?")

    for p in paragraphs:
        t = p["text"]
        m_incl = incl_re.search(t)
        m_excl = excl_re.search(t)
        m_rate = TAX_RATE_RE.search(t)
        if m_incl and m_excl and m_rate:
            incl = _to_decimal_amount(m_incl.group(1), m_incl.group(2))
            excl = _to_decimal_amount(m_excl.group(1), m_excl.group(2))
            rate = Decimal(m_rate.group(1)) / Decimal(100)
            if incl is not None and excl is not None:
                expected_incl = (excl * (Decimal(1) + rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if abs(expected_incl - incl) > Decimal("1.00"):
                    findings.append({
                        "rule_id": "TAX_CALC_MISMATCH",
                        "severity": "P1",
                        "category": "财税发票",
                        "title": "含税价、不含税价与税率验算不一致",
                        "anchor": p["anchor"],
                        "target_text": t[:60],
                        "snippet": t[:160],
                        "detail": f"不含税 ¥{excl:,.2f} × (1+{int(rate*100)}%) = ¥{expected_incl:,.2f}，但文本写为含税 ¥{incl:,.2f}。",
                        "legal_basis": "《增值税法》及财务入账合规要求",
                        "suggestion": "请财务复核含税价、不含税价与税额拆分，确保四舍五入误差不超过 ¥1.00。",
                        "negotiation_fallback": "明确以不含税价加法定增值税率计算总价。",
                    })

    if "含税" in full_text and not any(k in full_text for k in ("专用发票", "增值税专票", "普通发票", "增值税普票", "普票", "专票")):
        findings.append({
            "rule_id": "MISSING_TAX_TYPE_HINT",
            "severity": "P2",
            "category": "财税发票",
            "title": "约定含税金额但未明确发票类型",
            "anchor": "全文",
            "target_text": "",
            "snippet": "全文出现“含税”表述，但未明确开具“增值税专用发票”或“普通发票”。",
            "detail": "未明确发票类型可能影响进项税抵扣与结算周期。",
            "legal_basis": "企业进项抵扣与财税合规要求",
            "suggestion": "补充发票类型（增值税专用发票/普通发票）、税率及“见票付款”约定。",
            "negotiation_fallback": "至少明确开票延迟不构成付款方违约。",
        })

    return findings


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data if isinstance(data, dict) else {}


def _check_required_elements(
    full_text: str,
    playbook: dict[str, Any],
    contract_type: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    req = playbook.get("required_elements", {})
    specs = list(req.get("common", [])) + list(req.get("by_type", {}).get(contract_type, []))
    seen: set[str] = set()
    low_text = full_text.lower()
    for spec in specs:
        eid = spec.get("id", "")
        if eid in seen:
            continue
        seen.add(eid)
        keywords = spec.get("keywords", [])
        min_hits = int(spec.get("min_hits", 1))
        hits = sum(1 for kw in keywords if kw.lower() in low_text)
        if hits < min_hits:
            findings.append({
                "rule_id": f"MISSING_{eid}",
                "severity": spec.get("severity", "P2"),
                "category": "必备要素",
                "title": f"疑似缺失必备条款：{spec.get('name', eid)}",
                "anchor": "全文",
                "target_text": "",
                "snippet": f"关键词命中 {hits}/{min_hits}（检查项：{'/'.join(keywords)}）",
                "detail": f"全文未充分体现“{spec.get('name', eid)}”相关约定。",
                "legal_basis": spec.get("legal_basis", "商事合同完备性标准"),
                "suggestion": f"建议补充明确的“{spec.get('name', eid)}”条款，避免履约及举证空白。",
                "negotiation_fallback": "若在附件或主协议中已另有约定，请在正文增设索引说明。",
            })
    return findings


def _check_risk_patterns(
    paragraphs: list[dict[str, Any]],
    full_text: str,
    playbook: dict[str, Any],
    stance: str,
    contract_type: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    patterns = playbook.get("risk_patterns", [])

    for pat in patterns:
        if pat.get("mode") == "custom_check_in_engine":
            continue
        allowed_stances = pat.get("stances", ["party_a", "party_b", "neutral"])
        allowed_types = pat.get("types", ["procurement", "sales", "tech_service", "nda", "general"])
        if stance not in allowed_stances or contract_type not in allowed_types:
            continue

        pid = pat["id"]
        if pat.get("mode") == "both_present":
            groups = pat.get("all_keywords", [])
            if all(any(kw in full_text for kw in grp) for grp in groups):
                # locate first matching paragraph containing any group keyword
                hit_p = next(
                    (p for p in paragraphs if any(kw in p["text"] for kw in groups[0]) and any(kw in p["text"] for kw in groups[1])),
                    next((p for p in paragraphs if any(kw in p["text"] for kw in groups[0])), None),
                )
                findings.append({
                    "rule_id": pid,
                    "severity": pat["severity"],
                    "category": pat.get("category", "风险条款"),
                    "title": pat["name"],
                    "anchor": hit_p["anchor"] if hit_p else "全文",
                    "target_text": (hit_p["text"][:60] if hit_p else ""),
                    "snippet": (hit_p["text"][:160] if hit_p else "全文同时包含仲裁与诉讼表述"),
                    "detail": "同一合同内同时出现仲裁与法院诉讼解决机制，极易被认定为“或裁或审”无效仲裁条款。",
                    "legal_basis": pat.get("legal_basis", ""),
                    "suggestion": pat.get("suggestion", ""),
                    "negotiation_fallback": pat.get("fallback", ""),
                })
            continue

        regex_str = pat.get("regex")
        if not regex_str:
            continue
        compiled = re.compile(regex_str, re.IGNORECASE)
        neg_ctx = pat.get("negative_context")
        matched_any = False
        for p in paragraphs:
            m = compiled.search(p["text"])
            if not m:
                continue
            if neg_ctx and neg_ctx in full_text:
                continue
            matched_any = True
            findings.append({
                "rule_id": pid,
                "severity": pat["severity"],
                "category": pat.get("category", "风险条款"),
                "title": pat["name"],
                "anchor": p["anchor"],
                "target_text": m.group(0),
                "snippet": p["text"][:160],
                "detail": f"命中风险表述：“{m.group(0)}”",
                "legal_basis": pat.get("legal_basis", ""),
                "suggestion": pat.get("suggestion", ""),
                "negotiation_fallback": pat.get("fallback", ""),
            })
            break  # one finding per rule id keeps report crisp; semantic review can expand
        _ = matched_any
    return findings


def route_approval_matrix(
    matrix: dict[str, Any],
    contract_type: str,
    amount: Decimal | None,
    is_standard_template: bool,
    findings: list[dict[str, Any]],
) -> dict[str, Any]:
    p0_count = sum(1 for f in findings if f["severity"] == "P0")
    p1_count = sum(1 for f in findings if f["severity"] == "P1")
    p2_count = sum(1 for f in findings if f["severity"] == "P2")

    approvers: list[str] = []
    reasons: list[str] = []
    tier_name = "金额未识别（按常规及以上审慎路由）"

    if contract_type == "nda":
        nda_cfg = matrix.get("nda_override", {})
        if is_standard_template:
            approvers.extend(nda_cfg.get("standard_approvers", ["业务部门负责人", "法务部"]))
            tier_name = "NDA 标准模板快速通道"
            reasons.append("使用我方标准 NDA 模板")
        else:
            approvers.extend(nda_cfg.get("non_standard_approvers", ["业务部门负责人", "法务部负责人", "分管副总"]))
            tier_name = "NDA 非标条款审核通道"
            reasons.append("对方来稿或非标准 NDA 条款")
    else:
        tiers = matrix.get("amount_tiers", [])
        chosen = None
        if amount is not None:
            for t in tiers:
                lo = Decimal(str(t.get("min_amount", 0)))
                hi = Decimal(str(t["max_amount"])) if "max_amount" in t and t["max_amount"] is not None else None
                if amount >= lo and (hi is None or amount <= hi):
                    chosen = t
                    break
        if chosen is None and tiers:
            # default conservatively to 2nd tier if amount unknown
            chosen = tiers[min(1, len(tiers) - 1)]
        if chosen:
            tier_name = chosen.get("name", tier_name)
            approvers.extend(chosen.get("base_approvers", []))
            if amount is not None:
                reasons.append(f"合同参考金额 ¥{amount:,.2f}，命中档位“{tier_name}”")
            else:
                reasons.append(f"未能自动识别唯一金额，审慎适用档位“{tier_name}”")
            if not is_standard_template:
                approvers.extend(chosen.get("non_standard_extra", []))
                reasons.append("非我方标准模板（对方来稿/定制条款），升级加签")

    esc = matrix.get("escalation_rules", {})
    if p0_count > 0:
        cfg = esc.get("p0_present", {})
        verdict = cfg.get("verdict", "建议驳回重谈")
        approvers.extend(cfg.get("extra_approvers", ["法务部负责人", "分管副总"]))
        reasons.append(f"检出 {p0_count} 项 P0 否决红线：{cfg.get('reason', '')}")
    elif p1_count > 0 or not is_standard_template:
        cfg = esc.get("p1_present", {})
        verdict = cfg.get("verdict", "附条件通过")
        approvers.extend(cfg.get("extra_approvers", ["法务部"]))
        if p1_count > 0:
            reasons.append(f"检出 {p1_count} 项 P1 必改项：{cfg.get('reason', '')}")
    else:
        cfg = esc.get("clean_pass", {})
        verdict = cfg.get("verdict", "建议通过")
        reasons.append(cfg.get("reason", "无阻断性风险"))

    # Deduplicate preserving order
    dedup_approvers = list(dict.fromkeys(approvers))
    # Override verdict for unreadable/empty documents
    if any(f["rule_id"] in {"EXTRACT_EMPTY_DOCUMENT", "EXTRACT_CORRUPTED_FILE", "EXTRACT_ENCRYPTED_PDF"} for f in findings):
        verdict = "退回补充（文档为空或无法读取）"
    return {
        "verdict": verdict,
        "tier_name": tier_name,
        "reference_amount": float(amount) if amount is not None else None,
        "is_standard_template": is_standard_template,
        "approval_chain": dedup_approvers,
        "routing_reasons": reasons,
        "risk_counts": {"P0": p0_count, "P1": p1_count, "P2": p2_count},
    }


def check_contract(
    extracted: dict[str, Any],
    stance: str = "party_a",
    contract_type: str = "general",
    amount_override: float | Decimal | None = None,
    is_standard_template: bool = False,
    playbook_path: str | Path | None = None,
    matrix_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run all deterministic rule checks & approval matrix routing on extracted contract."""
    if stance not in {"party_a", "party_b", "neutral"}:
        raise ValueError(f"Invalid stance: {stance} (expected party_a/party_b/neutral)")
    if contract_type not in {"procurement", "sales", "tech_service", "nda", "general"}:
        raise ValueError(f"Invalid contract_type: {contract_type}")

    pb = _load_yaml(Path(playbook_path) if playbook_path else DEFAULT_PLAYBOOK)
    mx = _load_yaml(Path(matrix_path) if matrix_path else DEFAULT_MATRIX)

    paragraphs = extracted.get("paragraphs", [])
    full_text = extracted.get("full_text", "")
    findings: list[dict[str, Any]] = []

    amt_findings, inferred_amount = check_amount_consistency(paragraphs)
    findings.extend(amt_findings)
    findings.extend(check_payment_ratios(paragraphs))
    findings.extend(check_tax_consistency(paragraphs, contract_type=contract_type))
    findings.extend(_check_required_elements(full_text, pb, contract_type=contract_type))
    findings.extend(_check_risk_patterns(paragraphs, full_text, pb, stance=stance, contract_type=contract_type))

    # Surface extraction-level flags as informational P1/P2 findings if critical
    for flag in extracted.get("risk_flags", []):
        if flag == "EXISTING_TRACK_CHANGES":
            findings.append({
                "rule_id": "EXTRACT_EXISTING_REVISIONS",
                "severity": "P1",
                "category": "文档状态",
                "title": "原合同含未接受的 Word 修订痕迹",
                "anchor": "全文",
                "target_text": "",
                "snippet": f"检测到 {len(extracted.get('existing_revisions', []))} 处既有修订痕迹。",
                "detail": "原稿尚有未接受/未拒绝的历史修订，直接审批可能导致双方理解不一致。",
                "legal_basis": "版本控制与定稿留痕规范",
                "suggestion": "先确认是否需要逐条接受/拒绝历史修订，或基于清洁版与修订对照确认最终条款。",
                "negotiation_fallback": "保留原批注并在本次修订稿中继续递增 revision id 避免冲突。",
            })
        elif flag in {"EMPTY_DOCUMENT", "CORRUPTED_FILE", "ENCRYPTED_PDF"}:
            findings.append({
                "rule_id": f"EXTRACT_{flag}",
                "severity": "P0",
                "category": "文档状态",
                "title": f"合同文件为空、损坏或加密不可读（{flag}）",
                "anchor": "全文",
                "target_text": "",
                "snippet": f"提取器显式风险标记：{flag}",
                "detail": "系统未能从该文件中读取到有效合同正文，严禁在未人工核阅的情况下放行审批。",
                "legal_basis": "企业内控审慎性红线（禁止盲审放行）",
                "suggestion": "请要求提交方重新上传完整、未加密、可复制的 .docx 或文本型 .pdf 合同文件后再发起审批。",
                "negotiation_fallback": "如为加密文件，请由经办人线下解密后提交受控审阅副本。",
            })
        elif flag == "EXISTING_COMMENTS":
            findings.append({
                "rule_id": "EXTRACT_EXISTING_COMMENTS",
                "severity": "P2",
                "category": "文档状态",
                "title": "原合同含既有审阅批注",
                "anchor": "全文",
                "target_text": "",
                "snippet": f"检测到 {len(extracted.get('existing_comments', []))} 条历史批注。",
                "detail": "审批前请核查对方/业务既有批注是否均已关闭。",
                "legal_basis": "版本控制与协同规范",
                "suggestion": "逐条答复并闭合历史批注。",
                "negotiation_fallback": "保留历史批注供法务回溯。",
            })

    # Sort findings by severity P0 -> P1 -> P2
    sev_rank = {"P0": 0, "P1": 1, "P2": 2}
    findings.sort(key=lambda x: (sev_rank.get(x["severity"], 9), x["rule_id"]))

    final_amount = (
        Decimal(str(amount_override)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amount_override is not None
        else inferred_amount
    )

    routing = route_approval_matrix(
        matrix=mx,
        contract_type=contract_type,
        amount=final_amount,
        is_standard_template=is_standard_template,
        findings=findings,
    )

    return {
        "source_name": extracted.get("source_name", ""),
        "source_sha256": extracted.get("source_sha256", ""),
        "stance": stance,
        "contract_type": contract_type,
        "playbook_version": pb.get("version", "1.0.0"),
        "findings": findings,
        "approval_routing": routing,
    }
