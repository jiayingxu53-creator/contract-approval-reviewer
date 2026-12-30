"""Safe OOXML Word/WPS native tracked-changes (w:ins / w:del) & comments engine.

Strictly permissive dependencies: lxml (BSD-3-Clause) + stdlib zipfile (PSF-2.0).
Zero silent loss: oversized edits, ambiguous targets, and heterogeneous cross-run
spans automatically downgrade to paragraph-level comments with explicit risk flags.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import zipfile

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
COMMENTS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
COMMENTS_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
W = f"{{{W_NS}}}"
XML_SPACE = f"{{{XML_NS}}}space"

MAX_INLINE_CHARS = 120
MAX_INLINE_RATIO = 0.80


def _index_paragraphs(doc_root: etree._Element) -> dict[str, etree._Element]:
    """Map stable anchors (P001, T01-R01-C01) to their lxml <w:p> elements."""
    mapping: dict[str, etree._Element] = {}
    body = doc_root.find(f"{W}body")
    if body is None:
        return mapping
    p_idx = 0
    t_idx = 0
    for child in body:
        if child.tag == f"{W}p":
            p_idx += 1
            mapping[f"P{p_idx:03d}"] = child
        elif child.tag == f"{W}tbl":
            t_idx += 1
            for r_idx, tr in enumerate(child.findall(f"{W}tr"), start=1):
                for c_idx, tc in enumerate(tr.findall(f"{W}tc"), start=1):
                    first_p = tc.find(f"{W}p")
                    if first_p is not None:
                        mapping[f"T{t_idx:02d}-R{r_idx:02d}-C{c_idx:02d}"] = first_p
    return mapping


def _visible_text_of_p(p_elem: etree._Element) -> str:
    parts: list[str] = []
    for node in p_elem.iter():
        if node.tag == f"{W}t":
            if any(anc.tag == f"{W}del" for anc in node.iterancestors()):
                continue
            parts.append(node.text or "")
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag == f"{W}br":
            parts.append("\n")
    return "".join(parts)


def _rpr_sig(r_elem: etree._Element) -> bytes:
    rpr = r_elem.find(f"{W}rPr")
    return etree.tostring(rpr) if rpr is not None else b""


def _clone_rpr(r_elem: etree._Element) -> etree._Element | None:
    rpr = r_elem.find(f"{W}rPr")
    return deepcopy(rpr) if rpr is not None else None


def _make_run(text: str, rpr: etree._Element | None, is_del: bool = False) -> etree._Element:
    r = etree.Element(f"{W}r")
    if rpr is not None:
        r.append(deepcopy(rpr))
    t_tag = f"{W}delText" if is_del else f"{W}t"
    t = etree.SubElement(r, t_tag)
    t.set(XML_SPACE, "preserve")
    t.text = text
    return r


def _make_del(rev_id: int, text: str, rpr: etree._Element | None, author: str, date_iso: str) -> etree._Element:
    d = etree.Element(f"{W}del")
    d.set(f"{W}id", str(rev_id))
    d.set(f"{W}author", author)
    d.set(f"{W}date", date_iso)
    d.append(_make_run(text, rpr, is_del=True))
    return d


def _make_ins(rev_id: int, text: str, rpr: etree._Element | None, author: str, date_iso: str) -> etree._Element:
    ins = etree.Element(f"{W}ins")
    ins.set(f"{W}id", str(rev_id))
    ins.set(f"{W}author", author)
    ins.set(f"{W}date", date_iso)
    ins.append(_make_run(text, rpr, is_del=False))
    return ins


def _make_comment_element(
    comment_id: int,
    text: str,
    author: str,
    initials: str,
    date_iso: str,
) -> etree._Element:
    c = etree.Element(f"{W}comment")
    c.set(f"{W}id", str(comment_id))
    c.set(f"{W}author", author)
    c.set(f"{W}date", date_iso)
    c.set(f"{W}initials", initials)
    for line in (text or "").splitlines() or [""]:
        p = etree.SubElement(c, f"{W}p")
        r = etree.SubElement(p, f"{W}r")
        t = etree.SubElement(r, f"{W}t")
        t.set(XML_SPACE, "preserve")
        t.text = line
    return c


def _attach_paragraph_comment(p_elem: etree._Element, comment_id: int) -> None:
    """Wrap paragraph content (after w:pPr) in commentRangeStart/End + commentReference."""
    ppr = p_elem.find(f"{W}pPr")
    insert_pos = list(p_elem).index(ppr) + 1 if ppr is not None else 0

    start = etree.Element(f"{W}commentRangeStart")
    start.set(f"{W}id", str(comment_id))
    end = etree.Element(f"{W}commentRangeEnd")
    end.set(f"{W}id", str(comment_id))
    ref_r = etree.Element(f"{W}r")
    ref = etree.SubElement(ref_r, f"{W}commentReference")
    ref.set(f"{W}id", str(comment_id))

    p_elem.insert(insert_pos, start)
    p_elem.append(end)
    p_elem.append(ref_r)


def _attach_inline_comment(
    p_elem: etree._Element,
    anchor_nodes: list[etree._Element],
    comment_id: int,
) -> None:
    """Wrap the specified direct child nodes of p_elem with a comment range."""
    if not anchor_nodes:
        _attach_paragraph_comment(p_elem, comment_id)
        return
    first = anchor_nodes[0]
    last = anchor_nodes[-1]
    start = etree.Element(f"{W}commentRangeStart")
    start.set(f"{W}id", str(comment_id))
    end = etree.Element(f"{W}commentRangeEnd")
    end.set(f"{W}id", str(comment_id))
    ref_r = etree.Element(f"{W}r")
    ref = etree.SubElement(ref_r, f"{W}commentReference")
    ref.set(f"{W}id", str(comment_id))

    first.addprevious(start)
    last.addnext(ref_r)
    last.addnext(end)


def _next_max_id(doc_root: etree._Element, comments_root: etree._Element | None) -> int:
    max_id = 0
    for root in (doc_root, comments_root):
        if root is None:
            continue
        for elem in root.iter():
            vid = elem.get(f"{W}id")
            if vid is not None:
                try:
                    num = int(vid)
                    if num > max_id:
                        max_id = num
                except ValueError:
                    continue
    return max_id + 1


def _ensure_comments_root(existing_bytes: bytes | None) -> etree._Element:
    if existing_bytes:
        try:
            return etree.fromstring(existing_bytes)
        except etree.XMLSyntaxError:
            pass
    nsmap = {"w": W_NS}
    return etree.Element(f"{W}comments", nsmap=nsmap)


def _ensure_content_type(ct_bytes: bytes) -> bytes:
    root = etree.fromstring(ct_bytes)
    for ov in root.findall(f"{{{CT_NS}}}Override"):
        if ov.get("PartName") == "/word/comments.xml":
            return ct_bytes
    ov = etree.SubElement(root, f"{{{CT_NS}}}Override")
    ov.set("PartName", "/word/comments.xml")
    ov.set("ContentType", COMMENTS_CT)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _ensure_comments_rel(rels_bytes: bytes | None) -> bytes:
    if rels_bytes:
        root = etree.fromstring(rels_bytes)
    else:
        root = etree.Element(f"{{{REL_NS}}}Relationships", nsmap={None: REL_NS})
    for rel in root.findall(f"{{{REL_NS}}}Relationship"):
        if rel.get("Type") == COMMENTS_REL_TYPE:
            return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    # pick unused rId
    existing_ids = {rel.get("Id", "") for rel in root.findall(f"{{{REL_NS}}}Relationship")}
    idx = 1
    while f"rId{idx}" in existing_ids:
        idx += 1
    rel = etree.SubElement(root, f"{{{REL_NS}}}Relationship")
    rel.set("Id", f"rId{idx}")
    rel.set("Type", COMMENTS_REL_TYPE)
    rel.set("Target", "comments.xml")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _find_direct_text_runs(p_elem: etree._Element) -> list[dict[str, Any]]:
    """Collect direct child <w:r> elements containing plain <w:t> (skipping w:ins/w:del/complex fields)."""
    runs: list[dict[str, Any]] = []
    pos = 0
    for child in list(p_elem):
        if child.tag != f"{W}r":
            continue
        # Only simple single-text runs without special non-text children (except rPr)
        non_text = [c for c in child if c.tag not in {f"{W}rPr", f"{W}t"}]
        if non_text:
            continue
        t_nodes = child.findall(f"{W}t")
        if len(t_nodes) != 1:
            continue
        txt = t_nodes[0].text or ""
        runs.append({
            "elem": child,
            "start": pos,
            "end": pos + len(txt),
            "text": txt,
            "sig": _rpr_sig(child),
            "rpr": _clone_rpr(child),
        })
        pos += len(txt)
    return runs


def _apply_inline_in_paragraph(
    p_elem: etree._Element,
    action: str,
    target_text: str,
    replacement_text: str,
    author: str,
    date_iso: str,
    id_alloc: list[int],
) -> tuple[bool, str, list[etree._Element]]:
    """Attempt safe inline edit inside direct <w:r> children.

    Returns (succeeded, reason_if_failed, affected_nodes_for_comment).
    """
    runs = _find_direct_text_runs(p_elem)
    if not runs:
        return False, "NO_SIMPLE_RUNS", []

    joined = "".join(r["text"] for r in runs)
    idx = joined.find(target_text)
    if idx < 0:
        return False, "CROSS_COMPLEX_RUN", []
    end_idx = idx + len(target_text)

    # Identify overlapping runs
    overlap = [r for r in runs if r["end"] > idx and r["start"] < end_idx]
    if not overlap:
        return False, "CROSS_COMPLEX_RUN", []

    # Check style homogeneity when spanning multiple runs
    sigs = {r["sig"] for r in overlap}
    if len(sigs) > 1:
        return False, "CROSS_RUN_SPAN", []

    # Ensure overlapping runs are contiguous direct children in p_elem
    children_list = list(p_elem)
    indices = [children_list.index(r["elem"]) for r in overlap]
    if indices != list(range(indices[0], indices[0] + len(indices))):
        return False, "NON_CONTIGUOUS_RUNS", []

    first_run = overlap[0]
    last_run = overlap[-1]
    prefix_text = first_run["text"][: idx - first_run["start"]]
    suffix_text = last_run["text"][end_idx - last_run["start"] :]
    rpr = first_run["rpr"]

    new_nodes: list[etree._Element] = []
    comment_nodes: list[etree._Element] = []

    if prefix_text:
        new_nodes.append(_make_run(prefix_text, rpr, is_del=False))

    if action == "replace":
        del_id = id_alloc[0]
        id_alloc[0] += 1
        ins_id = id_alloc[0]
        id_alloc[0] += 1
        d_node = _make_del(del_id, target_text, rpr, author, date_iso)
        i_node = _make_ins(ins_id, replacement_text, rpr, author, date_iso)
        new_nodes.extend([d_node, i_node])
        comment_nodes.extend([d_node, i_node])
    elif action == "delete":
        del_id = id_alloc[0]
        id_alloc[0] += 1
        d_node = _make_del(del_id, target_text, rpr, author, date_iso)
        new_nodes.append(d_node)
        comment_nodes.append(d_node)
    elif action == "insert_after":
        ins_id = id_alloc[0]
        id_alloc[0] += 1
        orig_node = _make_run(target_text, rpr, is_del=False)
        i_node = _make_ins(ins_id, replacement_text, rpr, author, date_iso)
        new_nodes.extend([orig_node, i_node])
        comment_nodes.extend([orig_node, i_node])
    else:
        return False, "UNSUPPORTED_ACTION", []

    if suffix_text:
        new_nodes.append(_make_run(suffix_text, rpr, is_del=False))

    insert_at = children_list.index(first_run["elem"])
    for r in overlap:
        p_elem.remove(r["elem"])
    for offset, node in enumerate(new_nodes):
        p_elem.insert(insert_at + offset, node)

    return True, "", comment_nodes


def apply_redline_plan(
    source_docx: str | Path,
    plan: dict[str, Any],
    output_docx: str | Path,
    author: str | None = None,
    initials: str | None = None,
) -> dict[str, Any]:
    """Apply a redline_plan.json onto source_docx and write output_docx (never mutates source)."""
    src = Path(source_docx).resolve()
    dst = Path(output_docx).resolve()
    if src == dst:
        raise ValueError("Refusing to overwrite source .docx; specify a different output_docx path.")
    dst.parent.mkdir(parents=True, exist_ok=True)

    use_author = author or str(plan.get("author") or "法务审批助手")
    use_initials = initials or str(plan.get("initials") or "LA")
    date_iso = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    items: list[dict[str, Any]] = list(plan.get("items") or [])

    with zipfile.ZipFile(src, "r") as zin:
        entries = {name: zin.read(name) for name in zin.namelist()}

    if "word/document.xml" not in entries:
        raise ValueError(f"Invalid .docx (missing word/document.xml): {src}")

    doc_root = etree.fromstring(entries["word/document.xml"])
    comments_root = _ensure_comments_root(entries.get("word/comments.xml"))
    id_alloc = [_next_max_id(doc_root, comments_root)]
    anchor_map = _index_paragraphs(doc_root)
    all_paragraphs = list(anchor_map.items())

    applied_inline: list[dict[str, Any]] = []
    applied_comments: list[dict[str, Any]] = []
    downgraded: list[dict[str, Any]] = []
    not_found: list[dict[str, Any]] = []
    risk_flags: list[str] = []
    comments_added = 0

    def _add_comment_xml(text: str) -> int:
        nonlocal comments_added
        cid = id_alloc[0]
        id_alloc[0] += 1
        comments_root.append(_make_comment_element(cid, text, use_author, use_initials, date_iso))
        comments_added += 1
        return cid

    for item in items:
        item_id = str(item.get("id") or "")
        action = str(item.get("action") or "comment_only")
        p_anchor = str(item.get("paragraph_anchor") or "").strip()
        target = str(item.get("target_text") or "")
        replacement = str(item.get("replacement_text") or "")
        comment_txt = str(item.get("comment") or "").strip()
        force_large = bool(item.get("force_large_edit", False))

        # Resolve target paragraph
        target_p: etree._Element | None = None
        resolved_anchor = p_anchor
        ambiguous = False

        if p_anchor and p_anchor in anchor_map:
            cand_p = anchor_map[p_anchor]
            if not target or target in _visible_text_of_p(cand_p):
                target_p = cand_p
            else:
                # Explicit anchor provided, but target missing there -> never silently jump to another clause
                not_found.append({"id": item_id, "anchor": p_anchor, "target_text": target[:60]})
                risk_flags.append("REDLINE_TARGET_NOT_FOUND")
                continue
        elif target:
            matches = [(a, p) for a, p in all_paragraphs if target in _visible_text_of_p(p)]
            if len(matches) == 1:
                resolved_anchor, target_p = matches[0]
            elif len(matches) > 1:
                resolved_anchor, target_p = matches[0]
                ambiguous = True

        if target_p is None:
            not_found.append({"id": item_id, "anchor": p_anchor, "target_text": target[:60]})
            risk_flags.append("REDLINE_TARGET_NOT_FOUND")
            continue

        p_text = _visible_text_of_p(target_p)

        # Pure comment_only
        if action == "comment_only":
            cid = _add_comment_xml(comment_txt or f"[{item_id}] 请人工复核本条内容。")
            _attach_paragraph_comment(target_p, cid)
            applied_comments.append({"id": item_id, "anchor": resolved_anchor, "comment_id": cid})
            continue

        # Safety guardrail 1: ambiguous target across multiple paragraphs
        if ambiguous:
            note = comment_txt or ""
            if replacement:
                note += f"\n建议改为：{replacement}"
            cid = _add_comment_xml(f"[自动降级为批注-多处匹配] {note}".strip())
            _attach_paragraph_comment(target_p, cid)
            downgraded.append({"id": item_id, "anchor": resolved_anchor, "reason": "AMBIGUOUS_TARGET", "comment_id": cid})
            risk_flags.append("REDLINE_DOWNGRADED_TO_COMMENT")
            continue

        # Safety guardrail 2: oversized edit check (skip tiny scalar cells/values < 20 chars)
        if action in {"replace", "delete"} and not force_large:
            is_oversized = len(target) > MAX_INLINE_CHARS or (len(p_text) >= 20 and len(target) / len(p_text) > MAX_INLINE_RATIO)
            if is_oversized:
                note = comment_txt or ""
                if action == "replace" and replacement:
                    note += f"\n建议改为：{replacement}"
                elif action == "delete":
                    note += "\n建议删除该片段。"
                cid = _add_comment_xml(f"[自动降级为批注-大段修改] {note}".strip())
                _attach_paragraph_comment(target_p, cid)
                downgraded.append({"id": item_id, "anchor": resolved_anchor, "reason": "OVERSIZED_EDIT", "comment_id": cid})
                risk_flags.append("REDLINE_DOWNGRADED_TO_COMMENT")
                continue

        # Attempt inline OOXML tracked edit
        ok, fail_reason, comment_nodes = _apply_inline_in_paragraph(
            target_p,
            action=action,
            target_text=target,
            replacement_text=replacement,
            author=use_author,
            date_iso=date_iso,
            id_alloc=id_alloc,
        )
        if ok:
            cid: int | None = None
            if comment_txt:
                cid = _add_comment_xml(comment_txt)
                _attach_inline_comment(target_p, comment_nodes, cid)
            applied_inline.append({
                "id": item_id,
                "action": action,
                "anchor": resolved_anchor,
                "target_text": target[:60],
                "comment_id": cid,
            })
        else:
            # Downgrade safely to paragraph comment
            note = comment_txt or ""
            if action == "replace" and replacement:
                note += f"\n建议将“{target}”改为：“{replacement}”"
            elif action == "insert_after" and replacement:
                note += f"\n建议在“{target}”后补充：“{replacement}”"
            elif action == "delete":
                note += f"\n建议删除：“{target}”"
            cid = _add_comment_xml(f"[自动降级为批注-{fail_reason}] {note}".strip())
            _attach_paragraph_comment(target_p, cid)
            downgraded.append({
                "id": item_id,
                "anchor": resolved_anchor,
                "reason": fail_reason,
                "comment_id": cid,
            })
            risk_flags.append("REDLINE_DOWNGRADED_TO_COMMENT")

    entries["word/document.xml"] = etree.tostring(doc_root, xml_declaration=True, encoding="UTF-8", standalone=True)
    if comments_added > 0 or "word/comments.xml" in entries:
        entries["word/comments.xml"] = etree.tostring(comments_root, xml_declaration=True, encoding="UTF-8", standalone=True)
        if "[Content_Types].xml" in entries:
            entries["[Content_Types].xml"] = _ensure_content_type(entries["[Content_Types].xml"])
        entries["word/_rels/document.xml.rels"] = _ensure_comments_rel(entries.get("word/_rels/document.xml.rels"))

    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)

    return {
        "source_docx": str(src),
        "output_docx": str(dst),
        "author": use_author,
        "total_items": len(items),
        "applied_inline_count": len(applied_inline),
        "applied_comment_only_count": len(applied_comments),
        "downgraded_count": len(downgraded),
        "not_found_count": len(not_found),
        "applied_inline": applied_inline,
        "applied_comments": applied_comments,
        "downgraded": downgraded,
        "not_found": not_found,
        "risk_flags": list(dict.fromkeys(risk_flags)),
    }
