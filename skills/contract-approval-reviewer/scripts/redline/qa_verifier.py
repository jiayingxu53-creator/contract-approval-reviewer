"""Automated OOXML structural & python-docx reopen QA verifier."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import zipfile

from docx import Document
from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
COMMENTS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
W = f"{{{W_NS}}}"


def verify_redlined_docx(
    redlined_path: str | Path,
    original_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate XML well-formedness, comment wiring, w:del rules, ID integrity, and table count."""
    rpath = Path(redlined_path).resolve()
    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    def _record(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "passed": ok, "detail": detail})
        if not ok:
            errors.append(f"[{name}] {detail}")

    if not rpath.is_file():
        _record("file_exists", False, f"File not found: {rpath}")
        return {"passed": False, "path": str(rpath), "checks": checks, "errors": errors, "warnings": warnings}

    # 1. ZIP & XML well-formedness
    try:
        zf = zipfile.ZipFile(rpath, "r")
    except zipfile.BadZipFile as exc:
        _record("zip_valid", False, f"Bad ZIP archive: {exc}")
        return {"passed": False, "path": str(rpath), "checks": checks, "errors": errors, "warnings": warnings}

    entries: dict[str, bytes] = {}
    xml_errors: list[str] = []
    with zf:
        for name in zf.namelist():
            data = zf.read(name)
            entries[name] = data
            if name.endswith(".xml") or name.endswith(".rels"):
                try:
                    etree.fromstring(data)
                except etree.XMLSyntaxError as exc:
                    xml_errors.append(f"{name}: {exc}")

    _record("xml_well_formed", not xml_errors, "All XML/RELS parts parsed cleanly." if not xml_errors else "; ".join(xml_errors))
    if "word/document.xml" not in entries:
        _record("has_document_xml", False, "Missing word/document.xml")
        return {"passed": False, "path": str(rpath), "checks": checks, "errors": errors, "warnings": warnings}

    doc_root = etree.fromstring(entries["word/document.xml"])

    # 2. Comment range symmetry & comments.xml wiring
    starts = {el.get(f"{W}id") for el in doc_root.iter(f"{W}commentRangeStart")}
    ends = {el.get(f"{W}id") for el in doc_root.iter(f"{W}commentRangeEnd")}
    refs = {el.get(f"{W}id") for el in doc_root.iter(f"{W}commentReference")}
    has_comments_part = "word/comments.xml" in entries
    comment_ids: set[str | None] = set()
    if has_comments_part:
        c_root = etree.fromstring(entries["word/comments.xml"])
        comment_ids = {el.get(f"{W}id") for el in c_root.findall(f"{W}comment")}

        # Check Content_Types override
        ct_ok = False
        if "[Content_Types].xml" in entries:
            ct_root = etree.fromstring(entries["[Content_Types].xml"])
            ct_ok = any(ov.get("PartName") == "/word/comments.xml" for ov in ct_root.findall(f"{{{CT_NS}}}Override"))
        _record("comments_content_type", ct_ok, "/word/comments.xml Override present." if ct_ok else "Missing Override for /word/comments.xml in [Content_Types].xml")

        # Check document.xml.rels relationship
        rel_ok = False
        if "word/_rels/document.xml.rels" in entries:
            rels_root = etree.fromstring(entries["word/_rels/document.xml.rels"])
            rel_ok = any(rel.get("Type") == COMMENTS_REL_TYPE for rel in rels_root.findall(f"{{{REL_NS}}}Relationship"))
        _record("comments_relationship", rel_ok, "Comments relationship present." if rel_ok else "Missing comments relationship in word/_rels/document.xml.rels")

    sym_ok = (starts == ends == refs) and starts.issubset(comment_ids)
    _record(
        "comment_id_symmetry",
        sym_ok,
        f"starts={len(starts)}, ends={len(ends)}, refs={len(refs)}, comments={len(comment_ids)}"
        if sym_ok
        else f"Mismatch: starts={sorted(str(x) for x in starts)}, ends={sorted(str(x) for x in ends)}, refs={sorted(str(x) for x in refs)}, defined={sorted(str(x) for x in comment_ids)}",
    )

    # 3. w:del must use w:delText (zero w:t inside w:del)
    bad_del = 0
    del_count = 0
    for d in doc_root.iter(f"{W}del"):
        del_count += 1
        if list(d.iter(f"{W}t")):
            bad_del += 1
        if not list(d.iter(f"{W}delText")):
            warnings.append(f"w:del id={d.get(f'{W}id')} has no w:delText child.")
    _record("del_uses_delText", bad_del == 0, f"Checked {del_count} w:del elements; invalid={bad_del}")

    # 4. Unique integer w:id across w:ins and w:del
    rev_ids: list[str] = []
    bad_rev_ids: list[str] = []
    for tag in ("ins", "del"):
        for el in doc_root.iter(f"{W}{tag}"):
            vid = el.get(f"{W}id")
            if vid is None or not vid.isdigit():
                bad_rev_ids.append(str(vid))
            else:
                rev_ids.append(vid)
    dup_rev_ids = sorted({x for x in rev_ids if rev_ids.count(x) > 1})
    rev_ok = (not bad_rev_ids) and (not dup_rev_ids)
    _record(
        "revision_ids_unique",
        rev_ok,
        f"Checked {len(rev_ids)} revisions (all unique integers)."
        if rev_ok
        else f"bad={bad_rev_ids}, duplicates={dup_rev_ids}",
    )

    # 5. python-docx reopen test & table count check
    try:
        doc = Document(str(rpath))
        _ = [p.text for p in doc.paragraphs]
        r_tables = len(doc.tables)
        _record("python_docx_reopen", True, f"Opened cleanly ({len(doc.paragraphs)} body paragraphs, {r_tables} tables).")
        if original_path is not None and Path(original_path).is_file():
            orig_doc = Document(str(original_path))
            o_tables = len(orig_doc.tables)
            _record(
                "table_count_preserved",
                r_tables == o_tables,
                f"tables={r_tables} (original={o_tables})",
            )
    except Exception as exc:
        _record("python_docx_reopen", False, f"python-docx failed to reopen: {exc}")

    return {
        "passed": len(errors) == 0,
        "path": str(rpath),
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }
