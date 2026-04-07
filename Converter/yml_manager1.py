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
        "cover and front matter",
        "cover and back matter",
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
    """
    Returns True if sections carry their own first_page/issue fields
    (new format), False if a parallel pages array is used (old format).
    """
    sections = input_json.get("sections", {})
    for sec in sections.values():
        if "first_page" in sec or "issue" in sec:
            return True
    return False


def build_article_records_from_json(input_json, skip_probable_matter=True):
    """
    Supports both JSON formats.

    NEW FORMAT: sections carry first_page, last_page, and issue directly.
      - start_native comes from section["first_page"]
      - end_native   comes from section["last_page"]  (may be null)
      - issue_key    comes from section["issue"]
      - If first_page is null, the record is still included with
        page_mappable=False. It appears as a fully-populated section in
        the output; it just has no page range assignment (this file does
        not update pages anyway, so all records are treated equally here).

    OLD FORMAT: a parallel pages array maps section order to native values.
      - start_native comes from pages[idx]["native"]
      - end_native   is always "" (old format has no last_page field)
      - Records with an empty start_native are still included
        (page_mappable=False) rather than being skipped.
    """
    use_new_format = detect_new_json_format(input_json)

    json_sections = input_json.get("sections", {})
    ordered_section_items = sorted(json_sections.items(), key=lambda kv: int(kv[0]))
    records = []

    if use_new_format:
        for old_sid_str, sec in ordered_section_items:
            title_raw = normalize_text(sec.get("title", ""))
            if skip_probable_matter and is_probably_noncontent(title_raw):
                continue

            raw_first_page = sec.get("first_page")
            start_native = normalize_text(raw_first_page) if raw_first_page is not None else ""

            raw_last_page = sec.get("last_page")
            end_native = normalize_text(raw_last_page) if raw_last_page is not None else ""

            issue_key = normalize_text(sec.get("issue", "1"))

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


def build_new_issue_section(input_json: dict, volume_sid: int) -> dict:
    issue_value = normalize_text(input_json.get("issue", ""))
    return {
        "citation": "",
        "countries": ["", "", ""],
        "country_code": " ",
        "creator": [],
        "date": normalize_text(input_json.get("date", "")),
        "description": f"Issue {issue_value}" if issue_value else "",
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


def append_issue_sections(
    input_json: dict,
    structure_yml: dict,
    skip_probable_matter: bool = True,
) -> dict:
    output = deepcopy(structure_yml)
    existing_sections: dict = output.get("sections", {})

    if not existing_sections:
        raise ValueError("structure.yml has no existing sections to append to.")

    volume_sid        = get_volume_section_id(existing_sections)
    max_sid           = get_max_section_id(existing_sections)
    
    raw_issue = input_json.get("issue", "1")
    if isinstance(raw_issue, list):
        issue_key = normalize_text(raw_issue[0]) if raw_issue else "1"
    else:
        issue_key = normalize_text(raw_issue) or "1"

    toc_enabled = is_toc_enabled_for_issue(input_json, issue_key)
    new_issue_sid     = max_sid + 1
    new_toc_sid       = (max_sid + 2) if toc_enabled else None
    article_start_sid = (max_sid + 3) if toc_enabled else (max_sid + 2)

    new_sections: dict = {
        new_issue_sid: build_new_issue_section(input_json, volume_sid),
    }

    if toc_enabled:
        new_sections[new_toc_sid] = build_new_toc_section(new_issue_sid)

    article_records = build_article_records_from_json(
        input_json=input_json,
        skip_probable_matter=skip_probable_matter,
    )

    next_sid = article_start_sid
    for rec in article_records:
        new_sections[next_sid] = build_new_article_section(rec, new_issue_sid)
        next_sid += 1

    merged = {**existing_sections, **new_sections}
    output["sections"] = dict(sorted(merged.items(), key=lambda kv: int(kv[0])))

    return output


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
        input_json = normalize_authors_before_yaml(input_json)
        
        date_years = extract_issue_years(input_json)

        result = append_issue_sections(
            input_json=input_json,
            structure_yml=structure_yml,
            skip_probable_matter=not keep_probable_matter,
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