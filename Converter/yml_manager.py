import os
import json
import re
import yaml
import argparse
import logging
from copy import deepcopy
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)

sys.path.append(PROJECT_ROOT)

from Combinator.author_normalization import (
    DEFAULT_DB_COLUMN,
    DEFAULT_DB_TABLE,
    get_db_connection,
    normalize_authors_in_sections,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
RESULTS_DIR = os.path.join(PROJECT_ROOT, "Combinator", "results")
INPUT_BASE_DIR = os.path.join(PROJECT_ROOT, "Input")
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "Output")
ERROR_FILE = os.path.join(BASE_DIR, "error.txt")

VOLUME_SECTION_ID = 1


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
        print("Checking PostgreSQL configuration for author normalization...")
        print(os.getenv("DATABASE_URL") or os.getenv("PGDATABASE") or (os.getenv("PGHOST") and os.getenv("PGUSER")))
        postgres_configured = bool(
            os.getenv("DATABASE_URL")
            or os.getenv("PGDATABASE")
            or (os.getenv("PGHOST") and os.getenv("PGUSER"))
        )

        if not postgres_configured:
            print("PostgreSQL environment variables not fully configured. Skipping author normalization.")
            logging.info("Author normalization skipped: PostgreSQL environment is not configured")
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


# ---------------------------------------------------------------------------
# Title and name casing helpers
# ---------------------------------------------------------------------------

_TITLE_MINOR_WORDS = frozenset({
    # articles
    'a', 'an', 'the',
    # coordinating conjunctions
    'and', 'but', 'or', 'nor', 'for', 'so', 'yet',
    # short prepositions
    'at', 'by', 'in', 'of', 'on', 'to', 'up', 'as', 'via', 'per',
})


def _is_all_caps(text: str) -> bool:
    """Return True when ≥80% of alphabetic characters are uppercase."""
    alpha = [c for c in text if c.isalpha()]
    if not alpha:
        return False
    return sum(1 for c in alpha if c.isupper()) / len(alpha) >= 0.8


def _cap_word(word: str) -> str:
    """Capitalise one word, handling hyphens (e.g. CROSS-BORDER → Cross-Border)."""
    if '-' in word:
        return '-'.join(_cap_word(part) for part in word.split('-'))
    if not word:
        return word
    return word[0].upper() + word[1:].lower()


def apply_title_case(text: str) -> str:
    """Convert an all-caps journal title to proper title case.

    Rules (Chicago / APA style):
    - First and last word always capitalised.
    - Minor words (articles, short prepositions, coordinating conjunctions)
      lowercased unless they are the first or last word.
    - First word after a colon, em-dash, question mark, or exclamation mark
      is always capitalised.
    - Already-mixed-case strings are returned unchanged.
    """
    if not _is_all_caps(text):
        return text

    words = text.split()
    if not words:
        return text

    result = []
    force_cap = True  # always capitalise the first word

    for i, word in enumerate(words):
        is_last = (i == len(words) - 1)
        # Strip leading/trailing punctuation to identify the bare word
        bare = re.sub(r'^[^a-zA-Z]+|[^a-zA-Z]+$', '', word).lower()

        if force_cap or is_last or bare not in _TITLE_MINOR_WORDS:
            result.append(_cap_word(word))
        else:
            result.append(word.lower())

        # Capitalise the next word if this one ends with : — ? !
        force_cap = bool(re.search(r'[:\u2014?!]$', word))

    return ' '.join(result)


def apply_name_case(name: str) -> str:
    """Convert an all-caps author name to proper name case.

    Handles 'LAST, FIRST' format as well as plain 'FIRSTNAME LASTNAME'.
    Already-mixed-case names are returned unchanged.
    """
    if not _is_all_caps(name):
        return name
    # Apply title() per comma-separated part so 'AFAKO, BARNEY' → 'Afako, Barney'
    parts = name.split(',')
    return ', '.join(part.strip().title() for part in parts)

def _journal_name_has_issue(journal_name: str) -> bool:

    return bool(re.fullmatch(r"[a-zA-Z]+\d+[a-zA-Z]+\d+", journal_name))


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


def is_integer_native(native):
    native = normalize_text(native)
    return bool(re.fullmatch(r"\d+", native))


def _is_pre_content_type(rec_type: str) -> bool:
    """Return True for section types that go before the issue/TOC."""
    return rec_type in ("titlepage",)


def _is_editor_type(rec: dict) -> bool:
    """Return True for editor/notes sections that go after TOC but before articles."""
    if rec.get("type") == "notes":
        return True

    desc = (rec.get("description") or "").lower()
    if re.search(r'\beditor', desc):
        return True

    title = (rec.get("title") or "").lower()
    if re.search(r'\beditor', title):
        return True

    return False


def _source_to_ai_fields(source: str) -> tuple:
    """Map a source string to (ainame, aiscore).

    crossref   -> ("crossref",   100)
    llm        -> ("llm",         85)
    webscraper -> ("webscraper",  50)
    """
    if source == "crossref":
        return "crossref", 100
    elif source == "llm":
        return "llm", 85
    else:
        return "webscraper", 50


def build_empty_section(template=None):
    base = {
        "citation": "",
        "countries": [],
        "ainame": "",
        "aiscore": 0,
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


def build_volume_section():
    return {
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
        "type": "volume",
        "type_num": "",
    }


def build_issue_section(issue_key, input_json, volume_section_id):
    issue_dates = input_json.get("issue_date", {})
    date_value = normalize_text(
        issue_dates.get(issue_key, input_json.get("date", ""))
    )
    return {
        "citation": "",
        "countries": ["", "", ""],
        "country_code": " ",
        "creator": [],
        "date": date_value,
        "description": f"Issue {issue_key}",
        "docket_num": "",
        "doi": "",
        "external_url": "",
        "insection": volume_section_id,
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


def build_toc_section(issue_section_id):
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
        "insection": issue_section_id,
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
        return [apply_name_case(n) for n in creators]

    authors = normalize_text_list(sec.get("authors", []))
    if authors:
        return [apply_name_case(n) for n in authors]

    author_items = []
    for key, value in sec.items():
        m = re.fullmatch(r"author_(\d+)", str(key))
        if m:
            idx = int(m.group(1))
            author_items.append((idx, normalize_text(value)))

    author_items.sort(key=lambda x: x[0])
    return [apply_name_case(value) for _, value in author_items if value]


def detect_new_json_format(input_json):
    sections = input_json.get("sections", {})
    for sec in sections.values():
        if "first_page_native" in sec or "issue" in sec:
            return True
    return False


def collect_unique_issues(input_json):
    sections = input_json.get("sections", {})
    seen = set()
    for sec in sections.values():
        issue_key = normalize_text(sec.get("issue", ""))
        if issue_key:
            seen.add(issue_key)

    if not seen:
        return ["1"]

    def sort_key(k):
        try:
            return (0, int(k))
        except ValueError:
            return (1, k)

    return sorted(seen, key=sort_key)


def build_article_records_from_json(input_json, skip_probable_matter=True):
    use_new_format = detect_new_json_format(input_json)

    json_sections = input_json.get("sections", {})
    ordered_section_items = sorted(json_sections.items(), key=lambda kv: int(kv[0]))

    records = []

    if use_new_format:
        for old_sid_str, sec in ordered_section_items:
            title_raw = apply_title_case(normalize_text(sec.get("title", "")))
            if skip_probable_matter and is_probably_noncontent(title_raw):
                continue

            raw_first_page_native = sec.get("first_page_native")
            start_native = normalize_text(raw_first_page_native) if raw_first_page_native is not None else ""

            raw_last_page_native = sec.get("last_page_native")
            end_native = normalize_text(raw_last_page_native) if raw_last_page_native is not None else ""

            issue_key = normalize_text(sec.get("issue", ""))
            if not issue_key:
                raw_issue = input_json.get("issue", "1")
                if isinstance(raw_issue, list) and raw_issue:
                    issue_key = normalize_text(raw_issue[0])
                else:
                    issue_key = normalize_text(raw_issue) if raw_issue else "1"

            records.append({
                "old_sid":       int(old_sid_str),
                "start_native":  start_native,
                "end_native":    end_native,
                "page_mappable": bool(sec.get("first_page") is not None),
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
                "first_page":    sec.get("first_page"),
                "last_page":     sec.get("last_page"),
                "first_page_native": raw_first_page_native,
                "last_page_native":  raw_last_page_native,
                # --- source field for ainame/aiscore derivation ---
                "source":        normalize_text(sec.get("source", "")),
            })

    else:
        json_pages = input_json.get("pages", [])
        max_len = min(len(json_pages), len(ordered_section_items))

        for idx in range(max_len):
            page_obj = json_pages[idx]
            old_sid_str, sec = ordered_section_items[idx]

            title_raw = apply_title_case(normalize_text(sec.get("title", "")))
            if skip_probable_matter and is_probably_noncontent(title_raw):
                continue

            start_native = normalize_text(page_obj.get("native", ""))

            records.append({
                "old_sid":       int(old_sid_str),
                "start_native":  start_native,
                "end_native":    "",
                "page_mappable": False,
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
                "first_page":    None,
                "last_page":     None,
                "first_page_native": None,
                "last_page_native":  None,
                # --- source field for ainame/aiscore derivation ---
                "source":        normalize_text(sec.get("source", "")),
            })

    return records


def build_sections(article_records, input_json, skip_issue_section=False):
    unique_issues = collect_unique_issues(input_json)

    volume_sid = VOLUME_SECTION_ID
    next_sid = volume_sid + 1

    new_sections = {volume_sid: build_volume_section()}

    records_by_issue = {}
    for rec in article_records:
        ik = rec.get("issue_key", unique_issues[0])
        records_by_issue.setdefault(ik, []).append(rec)

    for ik in records_by_issue:
        records_by_issue[ik].sort(key=lambda r: r.get("first_page") or 0)

    issue_key_to_sid = {}
    issue_key_to_toc_sid = {}

    for issue_key in unique_issues:
        issue_recs = records_by_issue.get(issue_key, [])

        titlepage_recs = [r for r in issue_recs if _is_pre_content_type(r.get("type", ""))]
        editor_recs    = [r for r in issue_recs if _is_editor_type(r)]
        article_recs   = [r for r in issue_recs
                          if not _is_pre_content_type(r.get("type", ""))
                          and not _is_editor_type(r)]

        for rec in titlepage_recs:
            rec["new_sid"] = next_sid
            new_sec = build_empty_section()
            new_sec["type"]         = rec["type"]
            new_sec["title"]        = rec["title"]
            new_sec["creator"]      = rec["creator"]
            new_sec["doi"]          = rec["doi"]
            new_sec["external_url"] = rec["external_url"]
            new_sec["subject"]      = rec["subject"]
            new_sec["description"]  = rec["description"]
            new_sec["orcid"]        = rec["orcid"]
            new_sec["citation"]     = rec["citation"]
            new_sec["insection"]    = volume_sid
            if rec["date"]:
                new_sec["date"] = rec["date"]
            if rec["release_date"]:
                new_sec["release_date"] = rec["release_date"]
            ainame, aiscore = _source_to_ai_fields(rec.get("source", ""))
            new_sec["ainame"]  = ainame
            new_sec["aiscore"] = aiscore
            new_sections[next_sid] = new_sec
            next_sid += 1

        if skip_issue_section:
            issue_sid = volume_sid
        else:
            issue_key_to_sid[issue_key] = next_sid
            new_sections[next_sid] = build_issue_section(issue_key, input_json, volume_sid)
            issue_sid = next_sid
            next_sid += 1

        if is_toc_enabled_for_issue(input_json, issue_key):
            issue_key_to_toc_sid[issue_key] = next_sid
            new_sections[next_sid] = build_toc_section(issue_sid)
            next_sid += 1

        for rec in editor_recs:
            rec["new_sid"] = next_sid
            new_sec = build_empty_section()
            new_sec["type"]         = rec["type"]
            new_sec["title"]        = rec["title"]
            new_sec["creator"]      = rec["creator"]
            new_sec["doi"]          = rec["doi"]
            new_sec["external_url"] = rec["external_url"]
            new_sec["subject"]      = rec["subject"]
            new_sec["description"]  = rec["description"]
            new_sec["orcid"]        = rec["orcid"]
            new_sec["citation"]     = rec["citation"]
            new_sec["insection"]    = issue_sid
            if rec["date"]:
                new_sec["date"] = rec["date"]
            if rec["release_date"]:
                new_sec["release_date"] = rec["release_date"]
            ainame, aiscore = _source_to_ai_fields(rec.get("source", ""))
            new_sec["ainame"]  = ainame
            new_sec["aiscore"] = aiscore
            new_sections[next_sid] = new_sec
            next_sid += 1

        for rec in article_recs:
            rec["new_sid"] = next_sid
            new_sec = build_empty_section()
            new_sec["type"]         = rec["type"]
            new_sec["title"]        = rec["title"]
            new_sec["creator"]      = rec["creator"]
            new_sec["doi"]          = rec["doi"]
            new_sec["external_url"] = rec["external_url"]
            new_sec["subject"]      = rec["subject"]
            new_sec["description"]  = rec["description"]
            new_sec["orcid"]        = rec["orcid"]
            new_sec["citation"]     = rec["citation"]
            new_sec["insection"]    = issue_sid
            if rec["date"]:
                new_sec["date"] = rec["date"]
            if rec["release_date"]:
                new_sec["release_date"] = rec["release_date"]
            ainame, aiscore = _source_to_ai_fields(rec.get("source", ""))
            new_sec["ainame"]  = ainame
            new_sec["aiscore"] = aiscore
            new_sections[next_sid] = new_sec
            next_sid += 1

    first_toc_sid = next(iter(issue_key_to_toc_sid.values()), None)

    section_meta = {
        "volume": volume_sid,
        "issue_key_to_sid": issue_key_to_sid,
        "issue_key_to_toc_sid": issue_key_to_toc_sid,
        "toc": first_toc_sid,
        "article_start": volume_sid + 1,
        "unique_issues": unique_issues,
        "skip_issue_section": skip_issue_section,
    }

    return new_sections, section_meta


# ---------------------------------------------------------------------------
# Page assignment — with shared-page anomaly handling
# ---------------------------------------------------------------------------

def _try_int(val):
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def update_pages_sections(
    structure_pages: list,
    new_sections: dict,
    article_records: list,
    unique_issues: list,
    section_meta: dict,
    input_json: dict,
) -> list:
    pages = deepcopy(structure_pages)
    if not pages:
        return pages

    volume_sid = section_meta["volume"]
    skip_issue_section = section_meta.get("skip_issue_section", False)
    pageid_to_idx = {page["id"]: i for i, page in enumerate(pages)}

    def safe_int(val):
        try: return int(val)
        except: return 0

    max_page_id = max((safe_int(p["id"]) for p in pages), default=0)

    def assign(page_obj, section_list):
        page_obj["section"] = section_list

    records_by_issue = {}
    for rec in article_records:
        ik = rec.get("issue_key", unique_issues[0])
        records_by_issue.setdefault(ik, []).append(rec)

    blocks = []

    for issue_key in unique_issues:
        issue_sid = section_meta["issue_key_to_sid"].get(issue_key, volume_sid)
        toc_sid   = section_meta["issue_key_to_toc_sid"].get(issue_key)

        issue_recs = records_by_issue.get(issue_key, [])
        titlepage_recs = [r for r in issue_recs if _is_pre_content_type(r.get("type", ""))]
        editor_recs    = [r for r in issue_recs if _is_editor_type(r)]
        article_recs_i = [r for r in issue_recs
                          if not _is_pre_content_type(r.get("type", ""))
                          and not _is_editor_type(r)]

        for rec in titlepage_recs:
            if "new_sid" in rec and rec.get("first_page") is not None:
                blocks.append({
                    "fp": rec["first_page"],
                    "lp": rec.get("last_page"),
                    "lp_native": _try_int(rec.get("last_page_native")),
                    "fp_native": _try_int(rec.get("first_page_native")),
                    "section": [rec["new_sid"], volume_sid],
                    "new_sid": rec["new_sid"],
                })

        if toc_sid is not None:
            toc_data = input_json.get("TOC", {})
            toc_page_ids = []
            if isinstance(toc_data, dict):
                raw = toc_data.get(str(issue_key), [])
                if isinstance(raw, list):
                    toc_page_ids = sorted([int(x) for x in raw if str(x).isdigit()])
            elif isinstance(toc_data, list):
                toc_page_ids = sorted([int(x) for x in toc_data if str(x).isdigit()])

            if toc_page_ids:
                toc_fp = min(toc_page_ids)
                toc_sec = new_sections.get(toc_sid, new_sections.get(str(toc_sid), {}))
                toc_insection = toc_sec.get("insection")
                if skip_issue_section:
                    toc_section = [toc_sid, volume_sid]
                else:
                    toc_section = (
                        [toc_sid, issue_sid, volume_sid]
                        if toc_insection != volume_sid
                        else [toc_sid, volume_sid]
                    )
                blocks.append({
                    "fp": toc_fp,
                    "lp": None,
                    "lp_native": None,
                    "fp_native": None,
                    "section": toc_section,
                    "new_sid": toc_sid,
                })

        for rec in (editor_recs + article_recs_i):
            if "new_sid" in rec and rec.get("first_page") is not None:
                if skip_issue_section:
                    sec_list = [rec["new_sid"], volume_sid]
                else:
                    sec_list = [rec["new_sid"], issue_sid, volume_sid]
                blocks.append({
                    "fp": rec["first_page"],
                    "lp": rec.get("last_page"),
                    "lp_native": _try_int(rec.get("last_page_native")),
                    "fp_native": _try_int(rec.get("first_page_native")),
                    "section": sec_list,
                    "new_sid": rec["new_sid"],
                })

    blocks.sort(key=lambda x: x["fp"])

    pageid_to_native = {}
    for page in pages:
        native_val = _try_int(page.get("native"))
        if native_val is not None:
            pageid_to_native[page["id"]] = native_val

    native_to_pageids = {}
    for pid, nat in pageid_to_native.items():
        native_to_pageids.setdefault(nat, []).append(pid)

    shared_page_overrides = {}

    for i in range(len(blocks) - 1):
        curr = blocks[i]
        nxt  = blocks[i + 1]

        curr_lp_native = curr.get("lp_native")
        nxt_fp_native  = nxt.get("fp_native")

        if (
            curr_lp_native is not None
            and nxt_fp_native is not None
            and curr_lp_native == nxt_fp_native
        ):
            shared_pid = nxt["fp"]

            next_section = nxt["section"]
            curr_section = curr["section"]

            combined = [next_section[0], curr_section[0]] + list(next_section[1:])

            shared_page_overrides[shared_pid] = combined

    for i, block in enumerate(blocks):
        fp = block["fp"]
        next_fp = blocks[i + 1]["fp"] if i + 1 < len(blocks) else max_page_id + 1
        lp = next_fp - 1
        if fp > lp:
            lp = fp
        for pid in range(fp, lp + 1):
            if pid not in pageid_to_idx:
                continue
            if pid in shared_page_overrides:
                assign(pages[pageid_to_idx[pid]], shared_page_overrides[pid])
            else:
                assign(pages[pageid_to_idx[pid]], block["section"])

    last_section = []
    for page in pages:
        if page.get("section"):
            last_section = page["section"]
        elif last_section:
            assign(page, last_section)

    first_section = []
    for page in reversed(pages):
        sec = page.get("section", [])
        if sec and sec != [volume_sid]:
            first_section = sec
        elif first_section:
            assign(page, first_section)

    return pages


def build_output(input_json, structure_yml, skip_probable_matter=True, skip_issue_section=False):
    output = deepcopy(structure_yml)

    structure_pages = output.get("pages", [])
    if not structure_pages:
        raise ValueError("structure.yml does not contain pages.")

    article_records = build_article_records_from_json(
        input_json=input_json,
        skip_probable_matter=skip_probable_matter,
    )

    new_sections, section_meta = build_sections(article_records,input_json,
        skip_issue_section=skip_issue_section,
    )
    unique_issues = section_meta["unique_issues"]

    new_pages = update_pages_sections(
        structure_pages=structure_pages,
        new_sections=new_sections,
        article_records=article_records,
        unique_issues=unique_issues,
        section_meta=section_meta,
        input_json=input_json,
    )

    output["sections"] = dict(sorted(new_sections.items(), key=lambda kv: int(kv[0])))
    output["pages"]    = new_pages
    output["series"]   = normalize_text(input_json.get("volume", ""))
    output["title"]    = normalize_text(input_json.get("title", output.get("title", "")))
    output["type"]     = "default"

    return output


def get_matching_structure_path(journal_name):
    return os.path.join(INPUT_BASE_DIR, journal_name, "structure.yml")


def get_json_files(journal_name=None):
    if not os.path.isdir(RESULTS_DIR):
        raise FileNotFoundError(f"results directory not found: {RESULTS_DIR}")

    if journal_name:
        json_filename = f"{journal_name}.json"
        json_path = os.path.join(RESULTS_DIR, json_filename)
        if not os.path.exists(json_path):
            raise FileNotFoundError(f"JSON file not found: {json_path}")
        return [json_filename]

    return sorted(
        f for f in os.listdir(RESULTS_DIR)
        if f.lower().endswith(".json")
    )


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

    skip_issue = not _journal_name_has_issue(journal_name)
    if skip_issue:
        logging.info("Journal '%s' is a 2-part name — issue section will be skipped.", journal_name)

    try:
        input_json    = load_json(json_path)
        structure_yml = load_yaml(structure_path)
        input_json    = normalize_authors_before_yaml(input_json)

        date_years = extract_issue_years(input_json)

        output = build_output(
            input_json=input_json,
            structure_yml=structure_yml,
            skip_probable_matter=not keep_probable_matter,
            skip_issue_section=skip_issue,
        )

        save_yaml(output, output_path, date_years=date_years)
        return output_path

    except Exception as e:
        msg = f"[ERROR] {journal_name}: {e}"
        print(msg)
        log_error(msg)
        logging.exception("yml_manager failed for journal=%s", journal_name)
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