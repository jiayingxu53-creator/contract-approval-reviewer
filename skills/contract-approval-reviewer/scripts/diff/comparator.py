"""Paragraph-level template vs counterparty draft diff comparator."""

from __future__ import annotations

import difflib
import re
from typing import Any

SENSITIVE_CHANGE_RE = re.compile(
    r"([0-9]+|%|％|万|元|天|日|月|年|甲方|乙方|不承担|免除|连带|无限|单方|解除|仲裁|诉讼|知识产权|背景)"
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _inline_diff(a: str, b: str) -> str:
    sm = difflib.SequenceMatcher(None, a, b)
    out: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.append(a[i1:i2])
        elif tag == "delete":
            out.append(f"[-{a[i1:i2]}-]")
        elif tag == "insert":
            out.append(f"{{+{b[j1:j2]}+}}")
        elif tag == "replace":
            out.append(f"[-{a[i1:i2]}-]{{+{b[j1:j2]}+}}")
    return "".join(out)


def diff_contracts(baseline: dict[str, Any], revised: dict[str, Any]) -> dict[str, Any]:
    """Compare two extracted contract dicts and flag sensitive numerical/legal edits."""
    base_ps = [p for p in baseline.get("paragraphs", []) if _norm(p["text"])]
    rev_ps = [p for p in revised.get("paragraphs", []) if _norm(p["text"])]

    base_texts = [_norm(p["text"]) for p in base_ps]
    rev_texts = [_norm(p["text"]) for p in rev_ps]

    sm = difflib.SequenceMatcher(None, base_texts, rev_texts)
    changes: list[dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            pair_count = max(i2 - i1, j2 - j1)
            for k in range(pair_count):
                b_p = base_ps[i1 + k] if i1 + k < i2 else None
                r_p = rev_ps[j1 + k] if j1 + k < j2 else None
                if b_p and r_p:
                    b_txt = _norm(b_p["text"])
                    r_txt = _norm(r_p["text"])
                    inline = _inline_diff(b_txt, r_txt)
                    changed_tokens = re.findall(r"\[-(.+?)-\]|\{\+(.+?)\+\}", inline)
                    changed_blob = " ".join(x or y for x, y in changed_tokens)
                    sensitive = bool(SENSITIVE_CHANGE_RE.search(changed_blob))
                    changes.append({
                        "type": "modified",
                        "base_anchor": b_p["anchor"],
                        "revised_anchor": r_p["anchor"],
                        "base_text": b_txt,
                        "revised_text": r_txt,
                        "inline_diff": inline,
                        "sensitive": sensitive,
                    })
                elif b_p:
                    changes.append({
                        "type": "deleted",
                        "base_anchor": b_p["anchor"],
                        "revised_anchor": "",
                        "base_text": _norm(b_p["text"]),
                        "revised_text": "",
                        "inline_diff": f"[-{_norm(b_p['text'])}-]",
                        "sensitive": bool(SENSITIVE_CHANGE_RE.search(b_p["text"])),
                    })
                elif r_p:
                    changes.append({
                        "type": "added",
                        "base_anchor": "",
                        "revised_anchor": r_p["anchor"],
                        "base_text": "",
                        "revised_text": _norm(r_p["text"]),
                        "inline_diff": f"{{+{_norm(r_p['text'])}+}}",
                        "sensitive": bool(SENSITIVE_CHANGE_RE.search(r_p["text"])),
                    })
        elif tag == "delete":
            for b_p in base_ps[i1:i2]:
                txt = _norm(b_p["text"])
                changes.append({
                    "type": "deleted",
                    "base_anchor": b_p["anchor"],
                    "revised_anchor": "",
                    "base_text": txt,
                    "revised_text": "",
                    "inline_diff": f"[-{txt}-]",
                    "sensitive": bool(SENSITIVE_CHANGE_RE.search(txt)),
                })
        elif tag == "insert":
            for r_p in rev_ps[j1:j2]:
                txt = _norm(r_p["text"])
                changes.append({
                    "type": "added",
                    "base_anchor": "",
                    "revised_anchor": r_p["anchor"],
                    "base_text": "",
                    "revised_text": txt,
                    "inline_diff": f"{{+{txt}+}}",
                    "sensitive": bool(SENSITIVE_CHANGE_RE.search(txt)),
                })

    summary = {
        "total_changes": len(changes),
        "modified": sum(1 for c in changes if c["type"] == "modified"),
        "added": sum(1 for c in changes if c["type"] == "added"),
        "deleted": sum(1 for c in changes if c["type"] == "deleted"),
        "sensitive_changes": sum(1 for c in changes if c["sensitive"]),
    }

    return {
        "baseline_name": baseline.get("source_name", ""),
        "baseline_sha256": baseline.get("source_sha256", ""),
        "revised_name": revised.get("source_name", ""),
        "revised_sha256": revised.get("source_sha256", ""),
        "summary": summary,
        "changes": changes,
    }


def render_diff_markdown(diff_result: dict[str, Any]) -> str:
    s = diff_result["summary"]
    lines = [
        "# 合同版本比对报告（模板 vs 回稿）",
        "",
        f"- **基准版本**：`{diff_result['baseline_name']}` (`{diff_result['baseline_sha256'][:12]}...`)",
        f"- **比对版本**：`{diff_result['revised_name']}` (`{diff_result['revised_sha256'][:12]}...`)",
        f"- **变更汇总**：共 **{s['total_changes']}** 处（修改 {s['modified']} / 新增 {s['added']} / 删除 {s['deleted']}），其中**高敏感变更 {s['sensitive_changes']} 处**",
        "",
        "| # | 类型 | 敏感 | 基准锚点 | 回稿锚点 | 差异对比（`[-删-]` `{+增+}`） |",
        "| :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for idx, ch in enumerate(diff_result["changes"], start=1):
        sens = "🔴 高敏感" if ch["sensitive"] else "常规"
        esc = ch["inline_diff"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {idx} | {ch['type']} | {sens} | {ch['base_anchor'] or '-'} | {ch['revised_anchor'] or '-'} | {esc} |")
    if not diff_result["changes"]:
        lines.append("| - | - | - | - | - | 未发现正文差异 |")
    lines.append("")
    return "\n".join(lines)
