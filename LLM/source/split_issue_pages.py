import yaml
import os
import re


def _load_structure(base_folder):
    structure_path = os.path.join(base_folder, "structure.yml")
    if not os.path.exists(structure_path):
        print(f"  structure.yml not found in {base_folder}")
        return None
    with open(structure_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _is_roman_native(native_str: str) -> bool:
    """Returns True if native is a roman numeral page like '[i]', '[ii]'"""
    return bool(re.match(r'^\[([ivxlcdm]+)\]$', str(native_str).strip(), re.IGNORECASE))


def _find_issue_boundaries(pages: list) -> list:
    """
    Finds issue start boundaries.

    A boundary is detected when:
    1. We encounter [i] (first roman numeral) after a run of integer pages
       — romans after romans do NOT create a new boundary
    2. Integer resets to 1 after being higher (and we're in an integer run)

    Pattern: [i][ii][iii]...1 2 3...        → 1 boundary at [i]
    Pattern: 1 2 3...1 2 3...               → 1 boundary at second 1
    Pattern: [i][ii]...1 2...[i][ii]...1 2  → 2 boundaries, each at [i]
    """
    boundaries = []

    in_roman_run = False     # currently in a roman numeral block
    last_int_seen = None     # last integer native seen

    for page in pages:
        native = str(page.get("native", "")).strip()
        section = page.get("section", [])
        is_single = len(section) == 1

        if not is_single:
            # Multi-section page — reset tracking
            in_roman_run = False
            last_int_seen = None
            continue

        is_roman = _is_roman_native(native)

        if is_roman:
            # Only a boundary if we're NOT already in a roman run
            # i.e. [i] after integers or after multi-section pages
            if not in_roman_run:
                boundaries.append(page)
                in_roman_run = True

        else:
            # Integer page
            in_roman_run = False  # exiting roman run
            try:
                native_int = int(native)
                # Boundary if integer resets to 1 after being higher
                # AND we were not just in a roman run (roman→1 is same issue)
                if native_int == 1 and last_int_seen is not None and last_int_seen > 1:
                    boundaries.append(page)
                last_int_seen = native_int
            except (ValueError, TypeError):
                pass

    return boundaries


def SplitIssueCount(issue_list: list, base_folder: str) -> list:
    """
    Splits issue list into page ranges by reading structure.yml.

    Args:
        issue_list: list of issue numbers e.g. ["1"] or ["2", "3"] or ["4"]
        base_folder: path to journal folder containing structure.yml

    Returns:
        split_Issues: list of dicts with issue, start_page, start_page_native,
                      end_page, end_page_native
    """

    data = _load_structure(base_folder)
    if not data:
        return [], False

    pages = data.get("pages", [])
    if not pages:
        print("  No pages found in structure.yml")
        return [], False

    total_issues = len(issue_list)
    last_page = pages[-1]

    # ── Find issue boundaries ──
    boundaries = _find_issue_boundaries(pages)

    print(f"  Found {len(boundaries)} issue boundary(ies):")
    for b in boundaries:
        print(f"    id={b['id']} native={b.get('native')} section={b.get('section')}")

    # ── Single issue ──
    # For single issue we use the LAST boundary as start
    # (not page[0] which may belong to a previous issue)
    if total_issues == 1:
        if boundaries:
            start_page = boundaries[0]  
        else:
            # No boundary found — fall back to first page with single section
            start_page = next(
                (p for p in pages if len(p.get("section", [])) == 1),
                pages[0]
            )

        return [{
            "issue":             str(issue_list[0]),
            "start_page":        start_page["id"],
            "start_page_native": str(start_page.get("native", "")),
            "end_page":          last_page["id"],
            "end_page_native":   str(last_page.get("native", "")),
        }], False
    
    isDuplicate = False

    # ── Multiple issues ──
    if len(boundaries) == 0:
        # No boundaries at all — can't split, use duplicate path
        print(f"  ⚠ No boundaries found — cannot split")
        isDuplicate = True

    elif len(boundaries) < total_issues:
        print(f"  ⚠ Only {len(boundaries)} boundary(ies) for {total_issues} issues")
        print(f"  → Partial structure: building splits from available boundaries")
        # isDuplicate stays False

    split_issues = []

    if isDuplicate:
        # Return full range for both issues (existing behaviour)
        for issue_num in issue_list:
            split_issues.append({
                "issue":             int(issue_num),
                "start_page":        pages[0]["id"],
                "start_page_native": str(pages[0].get("native", "")),
                "end_page":          last_page["id"],
                "end_page_native":   str(last_page.get("native", "")),
            })
        return split_issues, True

    for idx, issue_num in enumerate(issue_list):
        if idx < len(boundaries):
            start_page = boundaries[idx]
            if idx + 1 < len(boundaries):
                next_boundary_id = boundaries[idx + 1]["id"]
                end_page = next(
                    (p for p in reversed(pages) if p["id"] < next_boundary_id),
                    start_page
                )
            else:
                end_page = last_page
        else:
            # Issue already assigned in structure.yml — pages before first boundary
            start_page = pages[0]
            end_page   = next(
                (p for p in reversed(pages) if p["id"] < boundaries[0]["id"]),
                pages[0]
            )

        split_issues.append({
            "issue":             int(issue_num),
            "start_page":        start_page["id"],
            "start_page_native": str(start_page.get("native", "")),
            "end_page":          end_page["id"],
            "end_page_native":   str(end_page.get("native", "")),
        })

    print(f"\n  Split Issues:")
    for s in split_issues:
        print(f"    Issue {s['issue']}: pages {s['start_page']} ({s['start_page_native']}) → {s['end_page']} ({s['end_page_native']})")

    return split_issues, isDuplicate