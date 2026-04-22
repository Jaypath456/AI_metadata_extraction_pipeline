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


def _is_pre_content_type(rec_type: str) -> bool:
    """Return True for section types that go before the issue/TOC."""
    return rec_type in ("titlepage",)


_EDITOR_PATTERN = re.compile(r'\beditor\b', re.IGNORECASE)


def _is_editor_type(rec: dict) -> bool:
    if rec.get("type") == "notes":
        return True
    for field in ("description", "title"):
        if _EDITOR_PATTERN.search(rec.get(field) or ""):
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


def _try_int(val):
    """Safely convert a value to int, returning None on failure."""
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def update_pages_sections(
    structure_yml: dict,
    result: dict,
    records_by_issue: dict,
    issue_keys: list,
    input_json: dict,
) -> dict:
    output = deepcopy(result)
    pages = deepcopy(output.get("pages", []))
    if not pages:
        return output

    new_sections = result.get("sections", {})
    volume_sid = get_volume_section_id(new_sections)

    start_idx = None
    for i, page in enumerate(pages):
        sec_list = page.get("section", [])
        if len(sec_list) == 1 and int(sec_list[0]) == volume_sid:
            start_idx = i
            break

    if start_idx is None:
        return output

    old_max_sid = get_max_section_id(structure_yml.get("sections", {"0": {}}))

    sorted_new_sids = sorted(
        (int(k), v) for k, v in new_sections.items()
        if int(k) > old_max_sid
    )
    sid_iter = iter(sorted_new_sids)

    issue_meta = {}

    for issue_key in issue_keys:
        toc_enabled = is_toc_enabled_for_issue(input_json, issue_key)
        records     = records_by_issue.get(issue_key, [])

        records_sorted = sorted(records, key=lambda r: r.get("first_page") or 0)

        titlepage_recs = [r for r in records_sorted if _is_pre_content_type(r.get("type", ""))]
        editor_recs    = [r for r in records_sorted if _is_editor_type(r)]
        article_recs   = [r for r in records_sorted
                          if not _is_pre_content_type(r.get("type", ""))
                          and not _is_editor_type(r)]

        titlepage_articles = []
        for rec in titlepage_recs:
            try:
                art_sid, _ = next(sid_iter)
            except StopIteration:
                break
            titlepage_articles.append({
                "sid":               art_sid,
                "first_page":        rec.get("first_page"),
                "last_page":         rec.get("last_page"),
                "first_page_native": rec.get("first_page_native"),
                "last_page_native":  rec.get("last_page_native"),
                "type":              "titlepage",
            })

        try:
            issue_sid, _ = next(sid_iter)
        except StopIteration:
            break

        toc_sid      = None
        toc_page_ids = []
        if toc_enabled:
            try:
                toc_sid, _ = next(sid_iter)
            except StopIteration:
                pass
            toc_data = input_json.get("TOC", {})
            if isinstance(toc_data, dict):
                raw = toc_data.get(str(issue_key), [])
                toc_page_ids = sorted(raw) if isinstance(raw, list) else []
            elif isinstance(toc_data, list):
                toc_page_ids = sorted(toc_data)

        content_articles = []
        for rec in (editor_recs + article_recs):
            try:
                art_sid, _ = next(sid_iter)
            except StopIteration:
                break
            content_articles.append({
                "sid":               art_sid,
                "first_page":        rec.get("first_page"),
                "last_page":         rec.get("last_page"),
                "first_page_native": rec.get("first_page_native"),
                "last_page_native":  rec.get("last_page_native"),
                "type":              rec.get("type", ""),
            })

        toc_insection = None
        if toc_sid is not None:
            toc_sec = new_sections.get(str(toc_sid), new_sections.get(toc_sid, {}))
            toc_insection = toc_sec.get("insection")

        issue_meta[issue_key] = {
            "issue_sid":      issue_sid,
            "toc_sid":        toc_sid,
            "toc_page_ids":   toc_page_ids,
            "toc_insection":  toc_insection,
            "titlepage_arts": titlepage_articles,
            "content_arts":   content_articles,
        }

    pageid_to_idx = {page["id"]: i for i, page in enumerate(pages)}

    def safe_int(val):
        try: return int(val)
        except: return 0

    max_page_id = max((safe_int(p["id"]) for p in pages), default=0)

    def assign(page_obj, section_list):
        page_obj["section"] = section_list

    blocks = []

    for issue_key in issue_keys:
        if issue_key not in issue_meta:
            continue
        meta = issue_meta[issue_key]
        issue_sid     = meta["issue_sid"]
        toc_sid       = meta["toc_sid"]
        toc_page_ids  = meta["toc_page_ids"]
        toc_insection = meta["toc_insection"]

        for tp in meta["titlepage_arts"]:
            if tp.get("first_page") is not None:
                blocks.append({
                    "fp":        tp["first_page"],
                    "lp":        tp.get("last_page"),
                    "lp_native": _try_int(tp.get("last_page_native")),
                    "fp_native": _try_int(tp.get("first_page_native")),
                    "section":   [tp["sid"], volume_sid],
                    "new_sid":   tp["sid"],
                })

        if toc_sid is not None and toc_page_ids:
            toc_fp = min(toc_page_ids)
            toc_section = (
                [toc_sid, issue_sid, volume_sid]
                if toc_insection != volume_sid
                else [toc_sid, volume_sid]
            )
            blocks.append({
                "fp":        toc_fp,
                "lp":        None,
                "lp_native": None,
                "fp_native": None,
                "section":   toc_section,
                "new_sid":   toc_sid,
            })

        for art in meta["content_arts"]:
            if art.get("first_page") is not None:
                blocks.append({
                    "fp":        art["first_page"],
                    "lp":        art.get("last_page"),
                    "lp_native": _try_int(art.get("last_page_native")),
                    "fp_native": _try_int(art.get("first_page_native")),
                    "section":   [art["sid"], issue_sid, volume_sid],
                    "new_sid":   art["sid"],
                })

    blocks.sort(key=lambda x: x["fp"])

    pageid_to_native = {}
    for page in pages:
        native_val = _try_int(page.get("native"))
        if native_val is not None:
            pageid_to_native[page["id"]] = native_val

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

    _last_pre = []
    for _p in pages:
        _sec = _p.get("section", [])
        if _sec and _sec != [volume_sid]:
            _last_pre = list(_sec)
        elif (not _sec or _sec == [volume_sid]) and _last_pre:
            _p["section"] = list(_last_pre)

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
                "old_sid":            int(old_sid_str),
                "start_native":       start_native,
                "end_native":         end_native,
                "page_mappable":      bool(sec.get("first_page") is not None),
                "issue_key":          issue_key,
                "title":              title_raw,
                "creator":            build_creator_list(sec),
                "doi":                normalize_text(sec.get("doi", "")),
                "external_url":       normalize_text(sec.get("external_url", sec.get("url", ""))),
                "citation":           normalize_text(sec.get("citation", "")),
                "description":        normalize_text(sec.get("description", "")),
                "subject":            normalize_text_list(sec.get("subject", [])),
                "type":               normalize_text(sec.get("type", "")),
                "date":               normalize_text(sec.get("date", "")),
                "release_date":       normalize_text(sec.get("release_date", "")),
                "orcid":              normalize_text_list(sec.get("orcid", [])),
                "first_page":         sec.get("first_page"),
                "last_page":          sec.get("last_page"),
                "first_page_native":  raw_first_page_native,
                "last_page_native":   raw_last_page_native,
                # --- source field for ainame/aiscore derivation ---
                "source":             normalize_text(sec.get("source", "")),
            })

    else:
        json_pages = input_json.get("pages", [])
        max_len = min(len(json_pages), len(ordered_section_items))

        for idx in range(max_len):
            page_obj         = json_pages[idx]
            old_sid_str, sec = ordered_section_items[idx]

            title_raw = apply_title_case(normalize_text(sec.get("title", "")))
            if skip_probable_matter and is_probably_noncontent(title_raw):
                continue

            start_native = normalize_text(page_obj.get("native", ""))

            records.append({
                "old_sid":            int(old_sid_str),
                "start_native":       start_native,
                "end_native":         "",
                "page_mappable":      False,
                "issue_key":          "1",
                "title":              title_raw,
                "creator":            build_creator_list(sec),
                "doi":                normalize_text(sec.get("doi", "")),
                "external_url":       normalize_text(sec.get("external_url", sec.get("url", ""))),
                "citation":           normalize_text(sec.get("citation", "")),
                "description":        normalize_text(sec.get("description", "")),
                "subject":            normalize_text_list(sec.get("subject", [])),
                "type":               normalize_text(sec.get("type", "")),
                "date":               normalize_text(sec.get("date", "")),
                "release_date":       normalize_text(sec.get("release_date", "")),
                "orcid":              normalize_text_list(sec.get("orcid", [])),
                "first_page":         None,
                "last_page":          None,
                "first_page_native":  None,
                "last_page_native":   None,
                # --- source field for ainame/aiscore derivation ---
                "source":             normalize_text(sec.get("source", "")),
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

    raw_issue = input_json.get("issue", "1")
    if isinstance(raw_issue, list):
        issue_keys = [normalize_text(i) for i in raw_issue if normalize_text(i)]
    else:
        issue_keys = [normalize_text(raw_issue)] if normalize_text(raw_issue) else ["1"]

    all_records = build_article_records_from_json(
        input_json=input_json,
        skip_probable_matter=skip_probable_matter,
    )
    records_by_issue: dict = {}
    for rec in all_records:
        records_by_issue.setdefault(rec["issue_key"], []).append(rec)
    for ik in records_by_issue:
        records_by_issue[ik].sort(key=lambda r: r.get("first_page") or 0)

    new_sections: dict = {}

    for issue_key in issue_keys:
        toc_enabled   = is_toc_enabled_for_issue(input_json, issue_key)
        issue_records = records_by_issue.get(issue_key, [])

        titlepage_recs = [r for r in issue_records if _is_pre_content_type(r.get("type", ""))]
        editor_recs    = [r for r in issue_records if _is_editor_type(r)]
        article_recs   = [r for r in issue_records
                          if not _is_pre_content_type(r.get("type", ""))
                          and not _is_editor_type(r)]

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

    # --- ainame / aiscore derived from source field ---
    ainame, aiscore = _source_to_ai_fields(rec.get("source", ""))
    sec["ainame"]  = ainame
    sec["aiscore"] = aiscore

    return sec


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
            structure_yml=structure_yml,
            result=result,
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