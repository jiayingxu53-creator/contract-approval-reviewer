#!/usr/bin/env python3
"""Lightweight CLI entrypoint for contract-approval-reviewer.

Subcommands:
  extract   Extract text, tables, revisions, comments, SHA256, and risk flags
  check     Run deterministic arithmetic/compliance checks & approval routing
  diff      Compare baseline template vs counterparty draft
  redline   Apply redline_plan.json to .docx with OOXML tracked changes/comments
  qa        Verify OOXML structure, comment wiring, and python-docx reopen
  report    Generate the 4-piece package from precomputed JSON files
  pipeline  Run full end-to-end approval review pipeline
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from diff import diff_contracts, render_diff_markdown
from extract import extract_contract
from redline import apply_redline_plan, verify_redlined_docx
from report import build_default_plan_from_findings, generate_reports
from rules import check_contract


def _write_json(path: str | Path, data: Any) -> None:
    p = Path(path).resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _cmd_extract(args: argparse.Namespace) -> int:
    data = extract_contract(args.input, enable_ocr=args.ocr)
    _write_json(args.out, data)
    print(f"[EXTRACT OK] format={data['format']} paras={data['stats']['paragraph_count']} flags={data['risk_flags']}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    extracted = extract_contract(args.input, enable_ocr=args.ocr)
    res = check_contract(
        extracted,
        stance=args.stance,
        contract_type=args.type,
        amount_override=args.amount,
        is_standard_template=args.standard_template,
        playbook_path=args.playbook,
        matrix_path=args.matrix,
    )
    _write_json(args.out, res)
    rt = res["approval_routing"]
    print(f"[CHECK OK] verdict={rt['verdict']} counts={rt['risk_counts']} chain={rt['approval_chain']}")
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    base = extract_contract(args.baseline)
    rev = extract_contract(args.revised)
    res = diff_contracts(base, rev)
    _write_json(args.out, res)
    if args.md:
        md_p = Path(args.md).resolve()
        md_p.parent.mkdir(parents=True, exist_ok=True)
        md_p.write_text(render_diff_markdown(res), encoding="utf-8")
    print(f"[DIFF OK] changes={res['summary']['total_changes']} sensitive={res['summary']['sensitive_changes']}")
    return 0


def _cmd_redline(args: argparse.Namespace) -> int:
    plan = _read_json(args.plan)
    log = apply_redline_plan(args.source, plan, args.out, author=args.author)
    if args.log:
        _write_json(args.log, log)
    print(
        f"[REDLINE OK] inline={log['applied_inline_count']} comments={log['applied_comment_only_count']} "
        f"downgraded={log['downgraded_count']} not_found={log['not_found_count']}"
    )
    return 0


def _cmd_qa(args: argparse.Namespace) -> int:
    res = verify_redlined_docx(args.redlined, original_path=args.original)
    if args.out:
        _write_json(args.out, res)
    print(f"[QA {'PASSED' if res['passed'] else 'FAILED'}] checks={len(res['checks'])} errors={len(res['errors'])}")
    if not res["passed"]:
        for err in res["errors"]:
            print(f"  ERROR: {err}", file=sys.stderr)
        return 1
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    extracted = _read_json(args.extract)
    check = _read_json(args.check)
    plan = _read_json(args.plan) if args.plan else None
    rlog = _read_json(args.redline_log) if args.redline_log else None
    qa = _read_json(args.qa) if args.qa else None
    outputs = generate_reports(extracted, check, args.out_dir, plan=plan, redline_log=rlog, qa_result=qa)
    print(f"[REPORT OK] files={list(outputs.keys())}")
    return 0


def _cmd_pipeline(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted = extract_contract(args.input, enable_ocr=args.ocr)
    check = check_contract(
        extracted,
        stance=args.stance,
        contract_type=args.type,
        amount_override=args.amount,
        is_standard_template=args.standard_template,
        playbook_path=args.playbook,
        matrix_path=args.matrix,
    )
    plan = _read_json(args.plan) if args.plan else build_default_plan_from_findings(check, author=args.author)

    redline_log: dict[str, Any] | None = None
    qa_result: dict[str, Any] | None = None
    redlined_name: str | None = None
    extra_flags: list[str] = []

    if extracted["format"] == "docx" and "CORRUPTED_FILE" not in extracted["risk_flags"] and "EMPTY_DOCUMENT" not in extracted["risk_flags"]:
        redlined_name = f"03_{extracted['source_stem']}_redlined.docx"
        redlined_path = out_dir / redlined_name
        redline_log = apply_redline_plan(args.input, plan, redlined_path, author=args.author)
        qa_result = verify_redlined_docx(redlined_path, original_path=args.input)
        if not qa_result["passed"]:
            extra_flags.append("OOXML_QA_FAILED")
    else:
        extra_flags.append("SOURCE_NOT_DOCX_NO_REDLINE" if extracted["format"] != "docx" else "SOURCE_UNEDITABLE_NO_REDLINE")

    outputs = generate_reports(
        extracted,
        check,
        out_dir,
        plan=plan,
        redline_log=redline_log,
        qa_result=qa_result,
        redlined_docx_name=redlined_name,
        extra_flags=extra_flags,
    )
    # Persist intermediate JSONs inside out_dir/meta for downstream audit
    meta_dir = out_dir / "_meta"
    _write_json(meta_dir / "extract.json", extracted)
    _write_json(meta_dir / "check.json", check)
    _write_json(meta_dir / "redline_plan.json", plan)
    if redline_log:
        _write_json(meta_dir / "redline_log.json", redline_log)
    if qa_result:
        _write_json(meta_dir / "qa.json", qa_result)

    print(
        f"[PIPELINE OK] verdict={check['approval_routing']['verdict']} "
        f"counts={check['approval_routing']['risk_counts']} "
        f"qa={'PASSED' if (qa_result and qa_result['passed']) else 'SKIPPED'} "
        f"files={len(outputs)}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="contract_cli", description="PRC Commercial Contract Approval & Review CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract", help="Extract contract text/tables/revisions/comments")
    p_ext.add_argument("input")
    p_ext.add_argument("-o", "--out", required=True)
    p_ext.add_argument("--ocr", action="store_true")
    p_ext.set_defaults(func=_cmd_extract)

    p_chk = sub.add_parser("check", help="Run deterministic checks & approval routing")
    p_chk.add_argument("input")
    p_chk.add_argument("--stance", choices=["party_a", "party_b", "neutral"], required=True)
    p_chk.add_argument("--type", choices=["procurement", "sales", "tech_service", "nda", "general"], required=True)
    p_chk.add_argument("--amount", type=float, default=None)
    p_chk.add_argument("--standard-template", action="store_true")
    p_chk.add_argument("--playbook", default=None)
    p_chk.add_argument("--matrix", default=None)
    p_chk.add_argument("--ocr", action="store_true")
    p_chk.add_argument("-o", "--out", required=True)
    p_chk.set_defaults(func=_cmd_check)

    p_dif = sub.add_parser("diff", help="Diff baseline template vs counterparty draft")
    p_dif.add_argument("baseline")
    p_dif.add_argument("revised")
    p_dif.add_argument("-o", "--out", required=True)
    p_dif.add_argument("--md", default=None)
    p_dif.set_defaults(func=_cmd_diff)

    p_red = sub.add_parser("redline", help="Apply redline_plan.json onto .docx")
    p_red.add_argument("source")
    p_red.add_argument("--plan", required=True)
    p_red.add_argument("-o", "--out", required=True)
    p_red.add_argument("--author", default="法务审批助手")
    p_red.add_argument("--log", default=None)
    p_red.set_defaults(func=_cmd_redline)

    p_qa = sub.add_parser("qa", help="Verify OOXML integrity of redlined .docx")
    p_qa.add_argument("redlined")
    p_qa.add_argument("--original", default=None)
    p_qa.add_argument("-o", "--out", default=None)
    p_qa.set_defaults(func=_cmd_qa)

    p_rep = sub.add_parser("report", help="Render 4-piece package from JSON artifacts")
    p_rep.add_argument("--extract", required=True)
    p_rep.add_argument("--check", required=True)
    p_rep.add_argument("--plan", default=None)
    p_rep.add_argument("--redline-log", default=None)
    p_rep.add_argument("--qa", default=None)
    p_rep.add_argument("--out-dir", required=True)
    p_rep.set_defaults(func=_cmd_report)

    p_pip = sub.add_parser("pipeline", help="End-to-end extract -> check -> redline -> QA -> report")
    p_pip.add_argument("input")
    p_pip.add_argument("--stance", choices=["party_a", "party_b", "neutral"], required=True)
    p_pip.add_argument("--type", choices=["procurement", "sales", "tech_service", "nda", "general"], required=True)
    p_pip.add_argument("--amount", type=float, default=None)
    p_pip.add_argument("--standard-template", action="store_true")
    p_pip.add_argument("--playbook", default=None)
    p_pip.add_argument("--matrix", default=None)
    p_pip.add_argument("--plan", default=None)
    p_pip.add_argument("--author", default="法务审批助手")
    p_pip.add_argument("--ocr", action="store_true")
    p_pip.add_argument("--out-dir", required=True)
    p_pip.set_defaults(func=_cmd_pipeline)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
