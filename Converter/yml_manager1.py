import os
import json
import re
import yaml
import argparse
import logging
from copy import deepcopy
import sys

# 1. Move your path definitions UP here
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)

# 2. Add the project root to the system path
sys.path.append(PROJECT_ROOT)

# 3. NOW you can safely import from Combinator

from Combinator.author_normalization import (
    DEFAULT_DB_COLUMN,
    DEFAULT_DB_TABLE,
    get_db_connection,
    normalize_authors_in_sections,
)

BASE_DIR       = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT   = os.path.dirname(BASE_DIR)
RESULTS_DIR    = os.path.join(PROJECT_ROOT, "Combinator", "results")
INPUT_BASE_DIR = os.path.join(PROJECT_ROOT, "Input")
OUTPUT_DIR     = os.path.join(PROJECT_ROOT, "Output")
ERROR_FILE     = os.path.join(BASE_DIR, "error.txt")


class IndentNoAliasDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def ensure_parent_dir(path):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_yaml(path):
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def normalize_authors_before_yaml(input_json):

    print("Normalizing authors using PostgreSQL database (if configured)...") 

    db_table = os.getenv("AUTHOR_NORMALIZATION_DB_TABLE", DEFAULT_DB_TABLE).strip()
    db_column = os.getenv("AUTHOR_NORMALIZATION_DB_COLUMN", DEFAULT_DB_COLUMN).strip()

    connection = None

    try:

        print(f"Checking PostgreSQL configuration for author normalization...") 
        print(os.getenv("DATABASE_URL")        or os.getenv("PGDATABASE") or (os.getenv("PGHOST") and os.getenv("PGUSER")))
        postgres_configured = bool(
            os.getenv("DATABASE_URL")
            or os.getenv("PGDATABASE")
            or (os.getenv("PGHOST") and os.getenv("PGUSER"))
        )

        if not postgres_configured:
            print("PostgreSQL environment variables not fully configured. Skipping author normalization.") 
            logging.info(
                "Author normalization skipped: PostgreSQL environment is not configured"
            )
            return input_json

        connection = get_db_connection()
        logging.info(
            "Author normalization enabled using PostgreSQL source table=%s column=%s",
            db_table,
            db_column,
        )

        return normalize_authors_in_sections(
            input_json,
            db_connection=connection,
            table_name=db_table,
            column_name=db_column,
        )
    except Exception as exc:
        print(f"Warning: Author normalization failed, continuing without it: {exc}")
        logging.warning("Author normalization failed, continuing without it: %s", exc)
        return input_json
    finally:
        if connection is not None:
            connection.close()


def extract_issue_years(input_json):
    issue_dates = input_json.get("issue_date", {})
    years = set()

    for value in issue_dates.values():
        text = normalize_text(value)
        match = re.search(r"\b(\d{4})\b", text)
        if match:
            years.add(int(match.group(1)))

    if not years:
        fallback = normalize_text(input_json.get("date", ""))
        match = re.search(r"\b(\d{4})\b", fallback)
        if match:
            years.add(int(match.group(1)))

    return sorted(years)


def save_yaml(data, path, date_years=None):
    ensure_parent_dir(path)

    ordered = {}

    if date_years and len(date_years) == 1:
        ordered["date"] = date_years[0]
    elif date_years and len(date_years) > 1:
        ordered["date"] = date_years
    else:
        ordered["date"] = ""

    for key, value in data.items():
        if key != "date":
            ordered[key] = value

    with open(path, "w", encoding="utf-8") as f:
        f.write("---\n")
        yaml.dump(
            ordered,
            f,
            Dumper=IndentNoAliasDumper,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
            width=1000,
            indent=2,
        )


def log_error(message):
    print(f"[LOG] {message.rstrip()}")
    logging.warning(message.rstrip())


def normalize_text(value):
    if value is None:
        return ""
    value = str(value)
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = value.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return value


def normalize_text_list(values):
    if not isinstance(values, list):
        return []
    cleaned = []
    for value in values:
        text = normalize_text(value)
        if text:
            cleaned.append(text)
    return cleaned

def _is_pre_content_type(rec_type: str) -> bool:
    """Return True for section types that go before the issue/TOC."""
    return rec_type in ("titlepage",)


def _is_editor_type(rec: dict) -> bool:
    """Return True for editor/notes sections that go after TOC but before articles."""
    if rec.get("type") == "notes":
        return True
    desc = (rec.get("description") or "").lower()
    if "letter from the editor" in desc or "editor" in desc:
        return True
    # Also check title field
    title = (rec.get("title") or "").lower()
    if "letter from the editor" in title or "editor" in title:
        return True
    return False

def update_pages_sections(
    structure_yml: dict,
    result: dict,
    records_by_issue: dict,
    issue_keys: list,
    input_json: dict,
) -> dict:
    output = deepcopy(result)
    pages = deepcopy(structure_yml.get("pages", []))
    if not pages:
        return output

    new_sections = result.get("sections", {})
    volume_sid = get_volume_section_id(new_sections)

    # ------------------------------------------------------------------ #
    # 1. Build per-issue lookup using old max sid as the boundary
    # ------------------------------------------------------------------ #
    old_max_sid = get_max_section_id(structure_yml.get("sections", {"0": {}}))

    sorted_new_sids = sorted(
        (int(k), v) for k, v in new_sections.items()
        if int(k) > old_max_sid
    )

    sid_iter = iter(sorted_new_sids)
    issue_meta = {}

    for issue_key in issue_keys:
        toc_enabled = is_toc_enabled_for_issue(input_json, issue_key)
        records = records_by_issue.get(issue_key, [])

        # Separate records same way as append_issue_sections
        titlepage_recs = [r for r in records if _is_pre_content_type(r.get("type", ""))]
        editor_recs    = [r for r in records if _is_editor_type(r)]
        article_recs   = [r for r in records
                          if not _is_pre_content_type(r.get("type", ""))
                          and not _is_editor_type(r)]

        # Skip titlepage sids (they go under volume, not issue)
        titlepage_articles = []
        for rec in titlepage_recs:
            try:
                art_sid, _ = next(sid_iter)
            except StopIteration:
                break
            titlepage_articles.append({
                "sid":               art_sid,
                "first_page_native": str(rec["start_native"]),
                "last_page_native":  str(rec["end_native"]),
                "first_page":        rec.get("first_page"),
                "last_page":         rec.get("last_page"),
            })

        # Issue sid
        try:
            issue_sid, _ = next(sid_iter)
        except StopIteration:
            break

        # TOC sid
        toc_sid = None
        if toc_enabled:
            try:
                toc_sid, _ = next(sid_iter)
            except StopIteration:
                pass

        # Editor + article sids
        articles = []
        for rec in (editor_recs + article_recs):
            try:
                art_sid, _ = next(sid_iter)
            except StopIteration:
                break
            articles.append({
                "sid":               art_sid,
                "first_page_native": str(rec["start_native"]),
                "last_page_native":  str(rec["end_native"]),
                "first_page":        rec.get("first_page"),
                "last_page":         rec.get("last_page"),
            })

        # Combine titlepage + editor + articles for page matching
        all_issue_articles = titlepage_articles + articles

        issue_meta[issue_key] = {
            "issue_sid": issue_sid,
            "toc_sid":   toc_sid,
            "articles":  all_issue_articles,
        }
        

    # ------------------------------------------------------------------ #
    # 2. Find the first page whose section list has exactly [volume_sid]
    # ------------------------------------------------------------------ #
    start_idx = None
    for i, page in enumerate(pages):
        sec_list = page.get("section", [])
        if len(sec_list) == 1 and int(sec_list[0]) == volume_sid:
            start_idx = i
            break

    if start_idx is None:
        return output

    # ------------------------------------------------------------------ #
    # 3. Walk pages from start_idx, assigning section lists
    # ------------------------------------------------------------------ #
    def is_numeric(val):
        try:
            int(str(val).strip())
            return True
        except ValueError:
            return False

    def native_str(val):
        return str(val).strip()

    issue_key_iter    = iter(issue_keys)
    current_issue_key = next(issue_key_iter, None)
    current_issue_sid = None
    current_toc_sid   = None
    current_art_idx   = -1
    current_article   = None
    in_article        = False

    for i in range(start_idx, len(pages)):
        page     = pages[i]
        sec_list = page.get("section", [])

        if len(sec_list) > 1:
            continue

        if current_issue_key is None:
            break  # no more issues — trailing pages, leave alone

        meta              = issue_meta.get(current_issue_key, {})
        current_issue_sid = meta.get("issue_sid")
        current_toc_sid   = meta.get("toc_sid")
        articles          = meta.get("articles", [])

        native = native_str(page.get("native", ""))

        if not is_numeric(native):
            if in_article and current_article:
                page["section"] = [current_article["sid"], current_issue_sid, volume_sid]
            else:
                # Find the owning section by first_page ranges:
                # sort sections that have first_page, then find the last one
                # whose first_page <= this page's id
                page_id = page.get("id")
                matched_art = None
                if page_id is not None:
                    # Build sorted list of sections with first_page
                    sections_with_fp = sorted(
                        [a for a in articles if a.get("first_page") is not None],
                        key=lambda a: a["first_page"]
                    )
                    # Also include TOC pages from input_json
                    toc_pages = []
                    if current_toc_sid is not None:
                        toc_data = input_json.get("TOC", {})
                        if isinstance(toc_data, dict):
                            for pages_list in toc_data.values():
                                if isinstance(pages_list, list):
                                    toc_pages.extend(pages_list)

                    # Check TOC pages first (known from pipeline detection)
                    if toc_pages and page_id in toc_pages:
                        new_sec_list = []
                        if current_toc_sid is not None:
                            new_sec_list.append(current_toc_sid)
                        new_sec_list.append(current_issue_sid)
                        new_sec_list.append(volume_sid)
                        page["section"] = new_sec_list
                        current_art_idx = -1
                        current_article = None
                        in_article      = False
                        continue

                    # Find the section whose first_page is <= page_id,
                    # and the next section hasn't started yet
                    for idx_a, art in enumerate(sections_with_fp):
                        fp = art["first_page"]
                        if idx_a + 1 < len(sections_with_fp):
                            upper = sections_with_fp[idx_a + 1]["first_page"] - 1
                        else:
                            upper = page_id
                        if fp <= page_id <= upper:
                            matched_art = art
                            break

                if matched_art:
                    art_sec = new_sections.get(str(matched_art["sid"]), new_sections.get(matched_art["sid"], {}))
                    if art_sec.get("type") == "titlepage":
                        page["section"] = [matched_art["sid"], volume_sid]
                    else:
                        page["section"] = [matched_art["sid"], current_issue_sid, volume_sid]
                else:
                    # Default: assign to TOC
                    new_sec_list = []
                    if current_toc_sid is not None:
                        new_sec_list.append(current_toc_sid)
                    new_sec_list.append(current_issue_sid)
                    new_sec_list.append(volume_sid)
                    page["section"] = new_sec_list

                current_art_idx = -1
                current_article = None
                in_article      = False

        else:
            # ── Numeric native page ──────────────────────────────────────
            native_int = int(native)

            # Try to start the next article if not currently in one
            if not in_article or current_article is None:
                next_idx = current_art_idx + 1
                if next_idx < len(articles):
                    candidate = articles[next_idx]
                    fp = candidate["first_page_native"]
                    lp = candidate["last_page_native"]
                    # FIX: also match if we're WITHIN the article's range, not just at the start
                    if fp and is_numeric(fp) and lp and is_numeric(lp):
                        if int(fp) <= native_int <= int(lp):
                            current_art_idx = next_idx
                            current_article = candidate
                            in_article      = True
                    elif fp and is_numeric(fp) and int(fp) == native_int:
                        current_art_idx = next_idx
                        current_article = candidate
                        in_article      = True

            # Check if we've passed the end of the current article
            if in_article and current_article:
                lp = current_article["last_page_native"]
                if lp and is_numeric(lp) and native_int > int(lp):
                    next_idx = current_art_idx + 1
                    if next_idx < len(articles):
                        candidate = articles[next_idx]
                        fp = candidate["first_page_native"]
                        if fp and is_numeric(fp) and int(fp) == native_int:
                            current_art_idx = next_idx
                            current_article = candidate
                            in_article      = True
                        else:
                            in_article      = False
                            current_article = None
                    else:
                        # No more articles in this issue
                        in_article        = False
                        current_article   = None
                        next_issue_key    = next(issue_key_iter, None)
                        current_issue_key = next_issue_key
                        break  # trailing page — leave alone

            if in_article and current_article:
                page["section"] = [current_article["sid"], current_issue_sid, volume_sid]

            # Check if this was the last page of the last article in the issue
            if (
                in_article
                and current_article
                and current_article["last_page_native"]
                and is_numeric(current_article["last_page_native"])
                and native_int == int(current_article["last_page_native"])
                and current_art_idx == len(articles) - 1
            ):
                next_issue_key    = next(issue_key_iter, None)
                current_issue_key = next_issue_key
                current_art_idx   = -1
                current_article   = None
                in_article        = False

    output["pages"] = pages
    return output

def is_toc_enabled(input_json):
    toc_value = input_json.get("TOC", False)
    if isinstance(toc_value, str):
        return toc_value.strip().lower() == "true"
    if isinstance(toc_value, dict):
        return any(bool(v) for v in toc_value.values())
    return bool(toc_value)


def is_toc_enabled_for_issue(input_json, issue_key):
    toc_value = input_json.get("TOC", False)
    if isinstance(toc_value, str):
        return toc_value.strip().lower() == "true"
    if isinstance(toc_value, dict):
        issue_val = toc_value.get(str(issue_key), False)
        if isinstance(issue_val, str):
            return issue_val.strip().lower() == "true"
        return bool(issue_val)
    return bool(toc_value)


def build_empty_section(template=None):
    base = {
        "citation": "",
        "countries": [],
        "country_code": " ",
        "creator": [],
        "date": "",
        "description": "",
        "docket_num": "",
        "doi": "",
        "external_url": "",
        "judge": 0,
        "orcid": [],
        "release_date": "",
        "release_date_weekly": "",
        "section_num": "",
        "subject": [],
        "title": "",
        "title_num": "",
        "treaty_noc": "",
        "type": "",
        "type_num": "",
    }
    if isinstance(template, dict):
        merged = deepcopy(base)
        merged.update(deepcopy(template))
        return merged
    return deepcopy(base)


def is_probably_noncontent(title):
    t = normalize_text(title).lower()
    patterns = [
        "front matter",
        "back matter",
        "backmatter",
        "cover and front matter",
        "coverandfrontmatter",
        "cover and back matter",
        "coverandbackmatter",
        "frontmatter",
        "issue information",
    ]
    return any(p in t for p in patterns)


def build_creator_list(sec):
    creators = normalize_text_list(sec.get("creator", []))
    if creators:
        return creators

    authors = normalize_text_list(sec.get("authors", []))
    if authors:
        return authors

    author_items = []
    for key, value in sec.items():
        m = re.fullmatch(r"author_(\d+)", str(key))
        if m:
            idx = int(m.group(1))
            author_items.append((idx, normalize_text(value)))

    author_items.sort(key=lambda x: x[0])
    return [value for _, value in author_items if value]


def detect_new_json_format(input_json):

    sections = input_json.get("sections", {})
    for sec in sections.values():
        if "first_page_native" in sec or "issue" in sec:
            return True
    return False


def build_article_records_from_json(input_json, skip_probable_matter=True):

    use_new_format = detect_new_json_format(input_json)

    json_sections = input_json.get("sections", {})
    ordered_section_items = sorted(json_sections.items(), key=lambda kv: int(kv[0]))
    records = []

    if use_new_format:
        for old_sid_str, sec in ordered_section_items:
            title_raw = normalize_text(sec.get("title", ""))
            if skip_probable_matter and is_probably_noncontent(title_raw):
                continue

            raw_first_page_native = sec.get("first_page_native")
            start_native = normalize_text(raw_first_page_native) if raw_first_page_native is not None else ""

            raw_last_page_native = sec.get("last_page_native")
            end_native = normalize_text(raw_last_page_native) if raw_last_page_native is not None else ""

            issue_key = normalize_text(sec.get("issue", ""))
            if not issue_key:
                # Sections without explicit issue (titlepage, editor) inherit
                # the first issue from input_json
                raw_issue = input_json.get("issue", "1")
                if isinstance(raw_issue, list) and raw_issue:
                    issue_key = normalize_text(raw_issue[0])
                else:
                    issue_key = normalize_text(raw_issue) if raw_issue else "1"

            records.append({
                "old_sid":       int(old_sid_str),
                "start_native":  start_native,
                "end_native":    end_native,
                "page_mappable": bool(start_native),
                "issue_key":     issue_key,
                "title":         title_raw,
                "creator":       build_creator_list(sec),
                "doi":           normalize_text(sec.get("doi", "")),
                "external_url":  normalize_text(sec.get("external_url", sec.get("url", ""))),
                "citation":      normalize_text(sec.get("citation", "")),
                "description":   normalize_text(sec.get("description", "")),
                "subject":       normalize_text_list(sec.get("subject", [])),
                "type":          normalize_text(sec.get("type", "")),
                "date":          normalize_text(sec.get("date", "")),
                "release_date":  normalize_text(sec.get("release_date", "")),
                "orcid":         normalize_text_list(sec.get("orcid", [])),
                "first_page":    sec.get("first_page"),  # ← THIS LINE IS MISSING
                "last_page":     sec.get("last_page"),   # ← THIS LINE IS MISSING
            })

    else:
        json_pages = input_json.get("pages", [])
        max_len = min(len(json_pages), len(ordered_section_items))

        for idx in range(max_len):
            page_obj         = json_pages[idx]
            old_sid_str, sec = ordered_section_items[idx]

            title_raw = normalize_text(sec.get("title", ""))
            if skip_probable_matter and is_probably_noncontent(title_raw):
                continue

            start_native = normalize_text(page_obj.get("native", ""))

            records.append({
                "old_sid":       int(old_sid_str),
                "start_native":  start_native,
                "end_native":    "",
                "page_mappable": bool(start_native),
                "issue_key":     "1",
                "title":         title_raw,
                "creator":       build_creator_list(sec),
                "doi":           normalize_text(sec.get("doi", "")),
                "external_url":  normalize_text(sec.get("external_url", sec.get("url", ""))),
                "citation":      normalize_text(sec.get("citation", "")),
                "description":   normalize_text(sec.get("description", "")),
                "subject":       normalize_text_list(sec.get("subject", [])),
                "type":          normalize_text(sec.get("type", "")),
                "date":          normalize_text(sec.get("date", "")),
                "release_date":  normalize_text(sec.get("release_date", "")),
                "orcid":         normalize_text_list(sec.get("orcid", [])),
            })

    return records


def get_matching_structure_path(journal_name):
    return os.path.join(INPUT_BASE_DIR, journal_name, "structure.yml")


def get_json_files(journal_name=None):
    if not os.path.isdir(RESULTS_DIR):
        raise FileNotFoundError(f"results directory not found: {RESULTS_DIR}")

    if journal_name:
        json_filename = f"{journal_name}.json"
        json_path     = os.path.join(RESULTS_DIR, json_filename)
        if not os.path.exists(json_path):
            raise FileNotFoundError(f"JSON file not found: {json_path}")
        return [json_filename]

    return sorted(
        f for f in os.listdir(RESULTS_DIR)
        if f.lower().endswith(".json")
    )


def get_max_section_id(existing_sections: dict) -> int:
    return max(int(k) for k in existing_sections.keys())


def get_volume_section_id(existing_sections: dict) -> int:
    for sid, sec in existing_sections.items():
        if sec.get("type") == "volume":
            return int(sid)
    return 1


def build_new_issue_section(input_json: dict, volume_sid: int, issue_key: str) -> dict:
    # Use per-issue date if available, fall back to top-level date
    issue_date = normalize_text(
        input_json.get("issue_date", {}).get(issue_key, "")
        or input_json.get("date", "")
    )
    return {
        "citation": "",
        "countries": ["", "", ""],
        "country_code": " ",
        "creator": [],
        "date": issue_date,
        "description": f"Issue {issue_key}" if issue_key else "",
        "docket_num": "",
        "doi": "",
        "external_url": "",
        "insection": volume_sid,
        "judge": 0,
        "orcid": [],
        "release_date": "",
        "release_date_weekly": "",
        "section_num": "",
        "subject": ["", ""],
        "title": "",
        "title_num": "",
        "treaty_noc": "",
        "type": "issue",
        "type_num": "",
    }


def append_issue_sections(
    input_json: dict,
    structure_yml: dict,
    skip_probable_matter: bool = True,
) -> dict:
    output = deepcopy(structure_yml)
    existing_sections: dict = output.get("sections", {})

    if not existing_sections:
        raise ValueError("structure.yml has no existing sections to append to.")

    volume_sid = get_volume_section_id(existing_sections)
    next_sid   = get_max_section_id(existing_sections) + 1

    # Normalize issue field to always be a list
    raw_issue = input_json.get("issue", "1")
    if isinstance(raw_issue, list):
        issue_keys = [normalize_text(i) for i in raw_issue if normalize_text(i)]
    else:
        issue_keys = [normalize_text(raw_issue)] if normalize_text(raw_issue) else ["1"]

    # Pre-group article records by issue_key
    all_records = build_article_records_from_json(
        input_json=input_json,
        skip_probable_matter=skip_probable_matter,
    )
    records_by_issue: dict = {}
    for rec in all_records:
        records_by_issue.setdefault(rec["issue_key"], []).append(rec)

    new_sections: dict = {}

    for issue_key in issue_keys:
        toc_enabled = is_toc_enabled_for_issue(input_json, issue_key)
        issue_records = records_by_issue.get(issue_key, [])

        # ── Separate records into: titlepage, editor, regular articles ──
        titlepage_recs = [r for r in issue_records if _is_pre_content_type(r.get("type", ""))]
        editor_recs    = [r for r in issue_records if _is_editor_type(r)]
        article_recs   = [r for r in issue_records
                          if not _is_pre_content_type(r.get("type", ""))
                          and not _is_editor_type(r)]

        # ── Ordering: TitlePage → Issue → TOC → Editor → Articles ──

        # 1. TitlePage sections (insection = volume, before issue)
        for rec in titlepage_recs:
            new_sections[next_sid] = build_new_article_section(rec, volume_sid)
            next_sid += 1

        # 2. Issue section
        issue_sid = next_sid
        new_sections[issue_sid] = build_new_issue_section(input_json, volume_sid, issue_key)
        next_sid += 1

        # 3. TOC section (if enabled)
        if toc_enabled:
            new_sections[next_sid] = build_new_toc_section(issue_sid)
            next_sid += 1

        # 4. Editor / Letter from the Editor
        for rec in editor_recs:
            new_sections[next_sid] = build_new_article_section(rec, issue_sid)
            next_sid += 1

        # 5. Regular articles
        for rec in article_recs:
            new_sections[next_sid] = build_new_article_section(rec, issue_sid)
            next_sid += 1

    merged = {**existing_sections, **new_sections}
    output["sections"] = dict(sorted(merged.items(), key=lambda kv: int(kv[0])))
    return output


def build_new_toc_section(new_issue_sid: int) -> dict:
    return {
        "citation": "",
        "countries": [],
        "country_code": " ",
        "creator": [],
        "date": "",
        "description": "Table of Contents",
        "docket_num": "",
        "doi": "",
        "external_url": "",
        "insection": new_issue_sid,
        "judge": 0,
        "orcid": [],
        "release_date": "",
        "release_date_weekly": "",
        "section_num": "",
        "subject": [],
        "title": "",
        "title_num": "",
        "treaty_noc": "",
        "type": "contents",
        "type_num": "",
    }


def build_new_article_section(rec: dict, new_issue_sid: int) -> dict:
    sec = build_empty_section()
    sec["type"]         = rec["type"]
    sec["title"]        = rec["title"]
    sec["creator"]      = rec["creator"]
    sec["doi"]          = rec["doi"]
    sec["external_url"] = rec["external_url"]
    sec["subject"]      = rec["subject"]
    sec["description"]  = rec["description"]
    sec["orcid"]        = rec["orcid"]
    sec["citation"]     = rec["citation"]
    sec["insection"]    = new_issue_sid

    if rec.get("date"):
        sec["date"] = rec["date"]
    if rec.get("release_date"):
        sec["release_date"] = rec["release_date"]

    return sec


# def append_issue_sections(
#     input_json: dict,
#     structure_yml: dict,
#     skip_probable_matter: bool = True,
# ) -> dict:
#     output = deepcopy(structure_yml)
#     existing_sections: dict = output.get("sections", {})

#     if not existing_sections:
#         raise ValueError("structure.yml has no existing sections to append to.")

#     volume_sid = get_volume_section_id(existing_sections)
#     next_sid   = get_max_section_id(existing_sections) + 1

#     # Normalize issue field to always be a list
#     raw_issue = input_json.get("issue", "1")
#     if isinstance(raw_issue, list):
#         issue_keys = [normalize_text(i) for i in raw_issue if normalize_text(i)]
#     else:
#         issue_keys = [normalize_text(raw_issue)] if normalize_text(raw_issue) else ["1"]

#     # Pre-group article records by issue_key
#     all_records = build_article_records_from_json(
#         input_json=input_json,
#         skip_probable_matter=skip_probable_matter,
#     )
#     records_by_issue: dict = {}
#     for rec in all_records:
#         records_by_issue.setdefault(rec["issue_key"], []).append(rec)

#     new_sections: dict = {}

#     for issue_key in issue_keys:
#         toc_enabled = is_toc_enabled_for_issue(input_json, issue_key)

#         # 1. Issue section
#         issue_sid = next_sid
#         new_sections[issue_sid] = build_new_issue_section(input_json, volume_sid, issue_key)
#         next_sid += 1

#         # 2. TOC section (if enabled for this issue)
#         if toc_enabled:
#             new_sections[next_sid] = build_new_toc_section(issue_sid)
#             next_sid += 1

#         # 3. Articles belonging to this issue
#         for rec in records_by_issue.get(issue_key, []):
#             new_sections[next_sid] = build_new_article_section(rec, issue_sid)
#             next_sid += 1

#     merged = {**existing_sections, **new_sections}
#     output["sections"] = dict(sorted(merged.items(), key=lambda kv: int(kv[0])))
#     return output


def process_one_json(json_filename: str, keep_probable_matter: bool = False):
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    journal_name   = os.path.splitext(json_filename)[0]
    json_path      = os.path.join(RESULTS_DIR, json_filename)
    structure_path = get_matching_structure_path(journal_name)
    output_path    = os.path.join(OUTPUT_DIR, f"{journal_name}.yml")

    if not os.path.exists(structure_path):
        msg = f"[SKIP] structure.yml not found for {journal_name}: {structure_path}"
        print(msg)
        log_error(msg)
        logging.warning(msg)
        return None

    try:
        input_json    = load_json(json_path)
        structure_yml = load_yaml(structure_path)
        input_json    = normalize_authors_before_yaml(input_json)

        date_years = extract_issue_years(input_json)

        result = append_issue_sections(
            input_json=input_json,
            structure_yml=structure_yml,
            skip_probable_matter=not keep_probable_matter,
        )

        all_records = build_article_records_from_json(
            input_json=input_json,
            skip_probable_matter=not keep_probable_matter,
        )
        records_by_issue: dict = {}
        for rec in all_records:
            records_by_issue.setdefault(rec["issue_key"], []).append(rec)

        raw_issue = input_json.get("issue", "1")
        if isinstance(raw_issue, list):
            issue_keys = [normalize_text(i) for i in raw_issue if normalize_text(i)]
        else:
            issue_keys = [normalize_text(raw_issue)] if normalize_text(raw_issue) else ["1"]

        result = update_pages_sections(
            structure_yml=structure_yml,   # original — for old sid boundary + page source
            result=result,                 # has appended sections — base for output
            records_by_issue=records_by_issue,
            issue_keys=issue_keys,
            input_json=input_json,
        )

        save_yaml(result, output_path, date_years=date_years)
        logging.info("yml_manager1 appended sections for journal=%s output=%s", journal_name, output_path)
        return output_path

    except Exception as e:
        msg = f"[ERROR] {journal_name}: {e}"
        print(msg)
        log_error(msg)
        logging.exception("yml_manager1 failed for journal=%s", journal_name)
        return None


def process_journal(journal_name: str, keep_probable_matter: bool = False):
    return process_one_json(
        json_filename=f"{journal_name}.json",
        keep_probable_matter=keep_probable_matter,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--journal", help="Process only one journal, e.g. ajil0120no1")
    parser.add_argument(
        "--keep-probable-matter",
        action="store_true",
        help="Keep probable front/back matter instead of skipping it",
    )
    args = parser.parse_args()

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    try:
        json_files = get_json_files(args.journal)
    except Exception as e:
        print(f"[ERROR] {e}")
        return

    if not json_files:
        print(f"[INFO] No JSON files found in {RESULTS_DIR}")
        return

    for json_filename in json_files:
        process_one_json(
            json_filename=json_filename,
            keep_probable_matter=args.keep_probable_matter,
        )


if __name__ == "__main__":
    main()