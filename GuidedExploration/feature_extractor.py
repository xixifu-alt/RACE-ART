"""Extract functional partitions and syntactic SQL patterns from DBMS documentation."""
from __future__ import annotations

import glob
import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

from TestDBMS.knowledge.documentation_manager import DocumentationManager

from .feature_taxonomy import (
    FunctionalRegion,
    SyntacticSubregion,
    SUPPORTED_DBMS,
)

DBMS_SPECIFIC_FILE_MARKERS: Dict[str, tuple] = {
    "duckdb": ("duckdb_specific", "04_duckdb"),
    "postgresql": (
        "postgresql_features",
        "postgresql_official",
        "postgresql_19",
        "19_devel",
        "04_postgresql",
        "05_postgresql",
        "06_postgresql",
    ),
    "sqlite": ("06_advanced", "advanced_features"),
}

_SQL_FENCE_RE = re.compile(r"```(?:sql|SQL)?\s*\n(.*?)```", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")


def resolve_doc_folder(doc_folder: str) -> str:
    if os.path.isabs(doc_folder):
        return doc_folder
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.normpath(os.path.join(project_root, doc_folder))


def _partition_kind_for_file(filepath: str, dbms: str) -> str:
    name = os.path.basename(filepath).lower()
    for marker in DBMS_SPECIFIC_FILE_MARKERS.get(dbms, ()):
        if marker.lower() in name:
            return "specific"
    return "common"


def _normalize_sql_oneline(raw: str, max_len: int = 480) -> str:
    lines = [ln.rstrip() for ln in raw.strip().splitlines() if ln.strip()]
    if not lines:
        return ""
    text = " ".join(lines)
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def _extract_sql_blocks(text: str, max_reference_len: int = 1500) -> Tuple[str, str]:
    """Return (syntax_path_one_liner, reference_sql_block)."""
    for match in _SQL_FENCE_RE.finditer(text):
        raw = match.group(1).strip()
        if not raw:
            continue
        one_line = _normalize_sql_oneline(raw)
        reference = raw if len(raw) <= max_reference_len else raw[: max_reference_len - 3] + "..."
        if one_line:
            return one_line, reference
    return "", ""


def _slice_section_body(lines: List[str], start: int, max_level: int = 3) -> str:
    body: List[str] = []
    for i in range(start + 1, len(lines)):
        stripped = lines[i].strip()
        m = _HEADING_RE.match(stripped)
        if m and len(m.group(1)) <= max_level:
            break
        body.append(lines[i])
    return "\n".join(body)


def _find_heading(lines: List[str], level: int, title: str) -> Optional[int]:
    prefix = "#" * level + " "
    target = title.strip()
    for i, line in enumerate(lines):
        if line.strip() == prefix + target:
            return i
    return None


def extract_syntax_from_document(
    content: str,
    section_name: str,
    feature_name: Optional[str] = None,
    *,
    max_reference_len: int = 1500,
) -> Tuple[str, str]:
    """First SQL example under ### feature (fallback ## section)."""
    lines = content.splitlines()
    idx: Optional[int] = None
    if feature_name:
        idx = _find_heading(lines, 3, feature_name)
    if idx is None and section_name:
        idx = _find_heading(lines, 2, section_name)
    if idx is None:
        return "", ""
    body = _slice_section_body(lines, idx)
    return _extract_sql_blocks(body, max_reference_len=max_reference_len)


def _parse_markdown_file(
    filepath: str,
    content: str,
    dbms: str,
    *,
    max_example_len: int = 480,
    max_reference_len: int = 1500,
) -> List[FunctionalRegion]:
    """Direct markdown parse: # chapter → ## functional → ### syntactic + SQL."""
    lines = content.splitlines()
    kind = _partition_kind_for_file(filepath, dbms)
    basename = os.path.basename(filepath)

    current_chapter = ""
    current_section = ""
    section_start: Optional[int] = None
    regions: List[FunctionalRegion] = []

    def flush_section() -> None:
        nonlocal current_section, section_start
        if not current_section or section_start is None:
            return
        end = len(lines)
        for j in range(section_start + 1, len(lines)):
            m = _HEADING_RE.match(lines[j].strip())
            if m and len(m.group(1)) <= 2:
                end = j
                break
        body_lines = lines[section_start:end]
        subregions: List[SyntacticSubregion] = []
        feature_positions: List[Tuple[str, int]] = []
        for i, line in enumerate(body_lines):
            m = _HEADING_RE.match(line.strip())
            if m and m.group(1) == "###":
                feature_positions.append((m.group(2).strip(), i))

        if feature_positions:
            for feat_name, rel_start in feature_positions:
                abs_start = section_start + rel_start
                feat_body = _slice_section_body(lines, abs_start, max_level=3)
                one, ref = _extract_sql_blocks(feat_body, max_reference_len)
                if one:
                    one = _normalize_sql_oneline(one, max_example_len)
                subregions.append(
                    SyntacticSubregion(
                        name=feat_name,
                        syntax_path_example=one or f"-- {feat_name}",
                        reference_sql=ref,
                    )
                )
        else:
            sec_body = _slice_section_body(lines, section_start, max_level=2)
            one, ref = _extract_sql_blocks(sec_body, max_reference_len)
            if one:
                one = _normalize_sql_oneline(one, max_example_len)
            subregions.append(
                SyntacticSubregion(
                    name=current_section,
                    syntax_path_example=one or f"-- {current_section}",
                    reference_sql=ref,
                )
            )

        if subregions:
            regions.append(
                FunctionalRegion(
                    name=f"{current_chapter} — {current_section}",
                    functional_name=current_section,
                    document_chapter=current_chapter or basename,
                    subregions=tuple(subregions),
                    partition_kind=kind,
                    source_file=filepath,
                )
            )
        current_section = ""
        section_start = None

    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line.strip())
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip()
        if level == 1:
            flush_section()
            current_chapter = title
        elif level == 2:
            flush_section()
            current_section = title
            section_start = i
        elif level == 3 and section_start is not None:
            pass

    flush_section()
    return regions


def build_taxonomy_from_documentation(
    doc_folder: str,
    dbms_type: str,
    *,
    max_example_len: int = 480,
    max_reference_len: int = 1500,
) -> List[FunctionalRegion]:
    """Build taxonomy by scanning all ``.md`` files under the DBMS documentation folder."""
    dbms = dbms_type.lower()
    if dbms not in SUPPORTED_DBMS:
        raise ValueError(f"Unsupported DBMS: {dbms_type}. Supported: {sorted(SUPPORTED_DBMS)}")

    folder = resolve_doc_folder(doc_folder)
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"Documentation folder not found: {folder}")

    md_files = sorted(glob.glob(os.path.join(folder, "*.md")))
    if not md_files:
        raise FileNotFoundError(f"No .md documentation files in: {folder}")

    regions: List[FunctionalRegion] = []
    for path in md_files:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        regions.extend(
            _parse_markdown_file(
                path,
                content,
                dbms,
                max_example_len=max_example_len,
                max_reference_len=max_reference_len,
            )
        )

    if not regions:
        regions = _build_taxonomy_via_doc_manager(
            folder, dbms, max_example_len=max_example_len, max_reference_len=max_reference_len
        )

    if not regions:
        raise ValueError(
            f"No functional regions extracted for {dbms} from {folder}. "
            "Expected markdown with # / ## / ### headings and ```sql blocks."
        )

    return regions


def _build_taxonomy_via_doc_manager(
    folder: str,
    dbms: str,
    *,
    max_example_len: int,
    max_reference_len: int,
) -> List[FunctionalRegion]:
    """Fallback using DocumentationManager TOC (same layout as main TestDBMS project)."""
    dm = DocumentationManager(folder)
    regions: List[FunctionalRegion] = []
    for topic in dm.table_of_contents:
        filepath = topic.get("filepath") or topic.get("file", "")
        content = dm.documents.get(filepath, "")
        chapter = topic.get("title", "")
        for section in topic.get("sections", []):
            sec_name = section.get("name", "").strip()
            if not sec_name:
                continue
            subregions: List[SyntacticSubregion] = []
            feats = section.get("features") or []
            if feats:
                for feat in feats:
                    one, ref = extract_syntax_from_document(
                        content, sec_name, feat, max_reference_len=max_reference_len
                    )
                    if one:
                        one = _normalize_sql_oneline(one, max_example_len)
                    subregions.append(
                        SyntacticSubregion(
                            name=feat,
                            syntax_path_example=one or f"-- {feat}",
                            reference_sql=ref,
                        )
                    )
            else:
                one, ref = extract_syntax_from_document(
                    content, sec_name, None, max_reference_len=max_reference_len
                )
                if one:
                    one = _normalize_sql_oneline(one, max_example_len)
                subregions.append(
                    SyntacticSubregion(
                        name=sec_name,
                        syntax_path_example=one or f"-- {sec_name}",
                        reference_sql=ref,
                    )
                )
            if subregions:
                kind = _partition_kind_for_file(filepath, dbms)
                regions.append(
                    FunctionalRegion(
                        name=f"{chapter} — {sec_name}",
                        functional_name=sec_name,
                        document_chapter=chapter,
                        subregions=tuple(subregions),
                        partition_kind=kind,
                        source_file=filepath,
                    )
                )
    return regions


def get_taxonomy_for_dbms(
    dbms_type: str,
    doc_folder: Optional[str] = None,
) -> List[FunctionalRegion]:
    if not doc_folder:
        raise ValueError("Set target.documentation_folder in the DBMS config file.")
    return build_taxonomy_from_documentation(resolve_doc_folder(doc_folder), dbms_type)


def taxonomy_stats(taxonomy: Sequence[FunctionalRegion]) -> Dict[str, int]:
    subs = sum(len(r.subregions) for r in taxonomy)
    with_sql = sum(
        1
        for r in taxonomy
        for s in r.subregions
        if s.reference_sql and not s.syntax_path_example.startswith("--")
    )
    return {
        "functional_regions": len(taxonomy),
        "syntactic_subregions": subs,
        "subregions_with_doc_sql": with_sql,
        "common_regions": sum(1 for r in taxonomy if r.partition_kind == "common"),
        "specific_regions": sum(1 for r in taxonomy if r.partition_kind == "specific"),
    }


def split_taxonomy_by_kind(
    taxonomy: Sequence[FunctionalRegion],
) -> tuple[List[FunctionalRegion], List[FunctionalRegion]]:
    common = [r for r in taxonomy if r.partition_kind == "common"]
    specific = [r for r in taxonomy if r.partition_kind == "specific"]
    return common, specific
