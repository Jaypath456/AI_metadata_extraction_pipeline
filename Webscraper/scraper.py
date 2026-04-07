import json
import logging
import os
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

try:
    from .journals import JOURNALS
    from .metadata_utils import (
        extract_citation_metadata,
        is_article,
        normalize_metadata,
        metadata_score,
    )
except ImportError:
    from journals import JOURNALS
    from metadata_utils import (
        extract_citation_metadata,
        is_article,
        normalize_metadata,
        metadata_score,
    )

HEADERS = {"User-Agent": "Mozilla/5.0"}
MAX_DEPTH = 5
logger = logging.getLogger(__name__)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUTPUT_DIR = os.path.join(SCRIPT_DIR, "output")
DEFAULT_RESULTS_DIR = os.path.join(SCRIPT_DIR, "results")

SKIP_PATTERNS = ["login", "contact", "about", "terms", "privacy", "signup", "register"]

SKIP_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png", ".zip", ".gif", ".svg", ".css", ".js"]


# ======================================
# Detect if URL is a domain-only URL
# ======================================
def is_domain_only(url):
    path = urlparse(url).path
    return path in ("", "/") or path.lower() in ("/index.html", "/home")


# ======================================
# Recursive crawler
# ======================================
def crawl(url, base_domain, base_path, journal_name, visited, articles, depth=0):

    if depth > MAX_DEPTH:
        return

    if url in visited:
        return

    visited.add(url)

    logger.info("Webscraper visiting journal=%s depth=%s url=%s", journal_name, depth, url)
    print("  " * depth + f"Visiting: {url}")

    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            logger.warning(
                "Webscraper received non-200 response journal=%s url=%s status=%s",
                journal_name,
                url,
                r.status_code,
            )
            return
    except Exception as e:
        logger.exception("Webscraper request failed journal=%s url=%s", journal_name, url)
        print("  " * depth + f"Error: {e}")
        return

    soup = BeautifulSoup(r.text, "html.parser")

    meta = extract_citation_metadata(soup)

    # Check if article and score it
    if is_article(meta):
        clean_meta = normalize_metadata(meta, journal_name)
        score = metadata_score(clean_meta)

        if score >= 8:
            clean_meta["score"] = score
            articles[url] = clean_meta
            logger.info(
                "Webscraper article found journal=%s url=%s score=%s",
                journal_name,
                url,
                score,
            )
            print("  " * depth + f"ARTICLE FOUND (score={score})")
        else:
            logger.info(
                "Webscraper skipped low-score page journal=%s url=%s score=%s",
                journal_name,
                url,
                score,
            )
            print("  " * depth + f"SKIPPED (low score={score})")

    # Follow all links on the page
    for a in soup.find_all("a", href=True):

        next_url = urljoin(url, a["href"])
        next_url = next_url.split("#")[0]  # strip fragments
        next_url = next_url.strip()

        if not next_url.startswith("http"):
            continue

        parsed_next = urlparse(next_url)

        # Guard 1: stay on same domain
        if parsed_next.netloc != base_domain:
            continue

        # Guard 2: if a specific path was given, stay within it
        # if domain-only URL was given, base_path is None so skip this check
        if base_path and not parsed_next.path.startswith(base_path):
            continue

        # Guard 3: skip binary/static files
        if any(next_url.lower().endswith(ext) for ext in SKIP_EXTENSIONS):
            continue

        # Guard 4: skip obviously useless pages
        if any(p in next_url.lower() for p in SKIP_PATTERNS):
            continue

        # Guard 5: already visited
        if next_url in visited:
            continue

        crawl(next_url, base_domain, base_path, journal_name, visited, articles, depth + 1)


def fetch_page(url, journal_name, context):
    logger.info("Webscraper fetching %s journal=%s url=%s", context, journal_name, url)

    try:
        response = requests.get(url, headers=HEADERS, timeout=20)
        response.raise_for_status()
        return response
    except Exception:
        logger.exception("Webscraper request failed during %s journal=%s url=%s", context, journal_name, url)
        return None


def inspect_article_url(url, journal_name):
    response = fetch_page(url, journal_name, "article-check")
    if response is None:
        return None, False

    soup = BeautifulSoup(response.text, "html.parser")
    meta = extract_citation_metadata(soup)

    if not is_article(meta):
        logger.warning("Webscraper found non-article page journal=%s url=%s", journal_name, url)
        return None, False

    clean_meta = normalize_metadata(meta, journal_name)
    score = metadata_score(clean_meta)
    clean_meta["score"] = score

    logger.info(
        "Webscraper inspected DOI landing page journal=%s url=%s score=%s",
        journal_name,
        url,
        score,
    )
    return clean_meta, True


def resolve_doi_url(doi):
    doi = doi.strip()
    doi_url = f"https://doi.org/{doi}"

    try:
        response = requests.get(doi_url, headers=HEADERS, timeout=20, allow_redirects=True)
        response.raise_for_status()
        final_url = response.url
        logger.info("Resolved DOI %s to %s", doi, final_url)
        return final_url
    except Exception:
        logger.exception("Failed to resolve DOI %s", doi)
        return None


def load_dois_from_crossref_result(result_file):
    with open(result_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    doi_entries = []
    for section in data.get("sections", {}).values():
        doi = section.get("doi")
        if doi:
            doi_entries.append(
                {
                    "doi": doi.strip(),
                    "issue": str(section.get("issue") or "").strip(),
                }
            )

    unique_entries = []
    seen_dois = set()
    for entry in doi_entries:
        doi = entry["doi"]
        if doi not in seen_dois:
            unique_entries.append(entry)
            seen_dois.add(doi)

    logger.info("Loaded %s unique DOI(s) from %s", len(unique_entries), result_file)
    return data, unique_entries


def article_sort_key(item):
    url, metadata = item
    first_page = metadata.get("first_page")
    title = (metadata.get("title") or "").lower()
    doi = (metadata.get("doi") or "").lower()

    if first_page and str(first_page).isdigit():
        return (0, int(first_page), title, doi, url)

    return (1, float("inf"), title, doi, url)


def extract_page_id_from_url(url):
    match = re.search(r"/(\d+)/?$", urlparse(url).path)
    if match:
        return int(match.group(1))
    return ""


def build_page_entry(url, metadata, page_id):
    volume = metadata.get("volume")
    issue = metadata.get("issue")
    page_entry = {
        "id": page_id,
        "native": metadata.get("first_page") or "",
    }

    if volume or issue:
        page_entry["section"] = [
            int(volume) if str(volume).isdigit() else volume or "",
            int(issue) if str(issue).isdigit() else issue or "",
        ]

    return page_entry


def normalize_issue_value(value):
    if value is None:
        return ""

    value = str(value).strip()
    if not value:
        return ""

    return str(int(value)) if value.isdigit() else value


def derive_issue_list(articles, base_metadata=None):
    if base_metadata:
        issue_value = base_metadata.get("issue")
        if isinstance(issue_value, list):
            normalized = [normalize_issue_value(issue) for issue in issue_value]
            normalized = [issue for issue in normalized if issue]
            if normalized:
                return normalized
        elif issue_value:
            normalized = normalize_issue_value(issue_value)
            if normalized:
                return [normalized]

    issues = []
    seen = set()
    for metadata in articles.values():
        issue = normalize_issue_value(metadata.get("issue"))
        if issue and issue not in seen:
            issues.append(issue)
            seen.add(issue)

    if issues:
        return sorted(issues, key=lambda issue: (0, int(issue)) if issue.isdigit() else (1, issue.lower()))

    return ["1"]


def derive_issue_date_map(articles, issue_list, base_metadata=None):
    if base_metadata and isinstance(base_metadata.get("issue_date"), dict):
        issue_date = {
            str(key): value
            for key, value in base_metadata["issue_date"].items()
            if value
        }
        if issue_date:
            return issue_date

    issue_date = {}
    for issue in issue_list:
        for metadata in articles.values():
            article_issue = normalize_issue_value(metadata.get("issue")) or "1"
            if article_issue != issue:
                continue

            value = (
                metadata.get("publication_date")
                or metadata.get("online_date")
                or metadata.get("year")
                or ""
            )
            value = str(value).strip()
            if value:
                issue_date[issue] = value
                break

    return issue_date


def derive_journal_title(folder_name, articles, base_metadata=None):
    if base_metadata:
        title = (base_metadata.get("title") or "").strip()
        if title:
            return title

    for metadata in articles.values():
        title = (metadata.get("journal_title") or "").strip()
        if title:
            return title

    return folder_name


def format_articles_as_sections(folder_name, articles, page_id_mode="sequential", base_metadata=None):
    pages = []
    sections = {}
    issue_list = derive_issue_list(articles, base_metadata=base_metadata)

    for index, (url, metadata) in enumerate(sorted(articles.items(), key=article_sort_key), 1):
        authors = metadata.get("authors") or []
        issue = normalize_issue_value(metadata.get("issue")) or issue_list[0]

        if page_id_mode == "url_tail":
            page_id = extract_page_id_from_url(url)
        else:
            page_id = index

        pages.append(build_page_entry(url, metadata, page_id))
        section = {
            "title": metadata.get("title") or "",
            "citation": "",
            "description": metadata.get("abstract") or "",
            "doi": metadata.get("doi") or "",
            "external_url": metadata.get("article_url") or url,
            "authors": authors,
            "issue": issue,
        }

        sections[str(index)] = section

    if page_id_mode == "url_tail":
        pages.sort(
            key=lambda page: (
                0 if isinstance(page["id"], int) else 1,
                page["id"] if isinstance(page["id"], int) else str(page["id"]),
            )
        )

    return {
        "journalName": folder_name,
        "volume": str((base_metadata or {}).get("volume") or next((metadata.get("volume") for metadata in articles.values() if metadata.get("volume")), "") or ""),
        "title": derive_journal_title(folder_name, articles, base_metadata=base_metadata),
        "issue": issue_list,
        "issue_date": derive_issue_date_map(articles, issue_list, base_metadata=base_metadata),
        "TOC": {},
        "pages": pages,
        "sections": sections,
    }


def blank_results_dois(formatted_output):
    for section in (formatted_output.get("sections") or {}).values():
        if isinstance(section, dict) and "doi" in section:
            section["doi"] = ""
    return formatted_output


def write_raw_output(folder_name, articles, output_dir=None):
    if output_dir is None:
        output_dir = DEFAULT_OUTPUT_DIR

    os.makedirs(output_dir, exist_ok=True)
    output_file = os.path.join(output_dir, f"{folder_name}.json")

    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(articles, f, indent=4, ensure_ascii=False)

    logger.info("Webscraper saved raw output folder=%s output=%s article_count=%s", folder_name, output_file, len(articles))
    return output_file


def write_results_output(folder_name, articles, results_dir=None, page_id_mode="sequential", base_metadata=None):
    if results_dir is None:
        results_dir = DEFAULT_RESULTS_DIR

    os.makedirs(results_dir, exist_ok=True)
    result_file = os.path.join(results_dir, f"{folder_name}.json")
    formatted_output = format_articles_as_sections(
        folder_name,
        articles,
        page_id_mode=page_id_mode,
        base_metadata=base_metadata,
    )
    formatted_output = blank_results_dois(formatted_output)

    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(formatted_output, f, indent=2, ensure_ascii=False)

    logger.info("Webscraper saved formatted results folder=%s output=%s section_count=%s", folder_name, result_file, len(articles))
    return result_file


def build_null_article_record(folder_name, doi, external_url):
    return {
        "journal": folder_name,
        "journal_title": None,
        "title": None,
        "authors": None,
        "author_affiliation": None,
        "doi": doi,
        "issn": None,
        "volume": None,
        "issue": None,
        "first_page": None,
        "last_page": None,
        "publication_date": None,
        "online_date": None,
        "year": None,
        "publisher": None,
        "abstract": None,
        "keywords": None,
        "pdf_url": None,
        "article_url": external_url,
        "is_cover_page": None,
        "score": None,
    }


def scrape_from_crossref_result(folder_name, result_file, output_dir=None, results_dir=None):
    logger.info("Webscraper started for folder=%s using CrossRef file=%s", folder_name, result_file)

    if not os.path.exists(result_file):
        logger.warning("Webscraper skipped folder=%s because CrossRef result file does not exist", folder_name)
        return None

    crossref_data, doi_entries = load_dois_from_crossref_result(result_file)
    if not doi_entries:
        logger.warning("Webscraper skipped folder=%s because no DOI values were found", folder_name)
        return None

    articles = {}

    for entry in doi_entries:
        doi = entry["doi"]
        crossref_issue = entry["issue"]
        logger.info("Webscraper resolving DOI for folder=%s doi=%s", folder_name, doi)
        start_url = resolve_doi_url(doi)
        if not start_url:
            logger.warning("Webscraper could not resolve DOI for folder=%s doi=%s; recording null article", folder_name, doi)
            null_article = build_null_article_record(folder_name, doi, None)
            if crossref_issue:
                null_article["issue"] = crossref_issue
            articles[f"https://doi.org/{doi}"] = null_article
            continue

        article_data, is_article_page = inspect_article_url(start_url, folder_name)
        if is_article_page and article_data is not None:
            article_data["article_url"] = article_data.get("article_url") or start_url
            if crossref_issue and not article_data.get("issue"):
                article_data["issue"] = crossref_issue
            articles[start_url] = article_data
        else:
            logger.warning(
                "Webscraper DOI landing page is not an article for folder=%s doi=%s; recording null article",
                folder_name,
                doi,
            )
            null_article = build_null_article_record(folder_name, doi, start_url)
            if crossref_issue:
                null_article["issue"] = crossref_issue
            articles[start_url] = null_article

    if not articles:
        logger.warning("Webscraper found no article records for folder=%s after processing DOI list", folder_name)
        return None

    raw_output_file = write_raw_output(folder_name, articles, output_dir=output_dir)
    results_output_file = write_results_output(
        folder_name,
        articles,
        results_dir=results_dir,
        page_id_mode="sequential",
        base_metadata=crossref_data,
    )
    return {"raw_output_file": raw_output_file, "results_output_file": results_output_file}


def scrape_without_crossref(folder_name):
    logger.info(
        "Webscraper placeholder reached for folder=%s because no CrossRef result is available yet",
        folder_name,
    )
    return None


# ======================================
# MAIN
# ======================================
if __name__ == "__main__":

    os.makedirs("output", exist_ok=True)

    for journal_name, start_url in JOURNALS.items():

        print(f"\n===== Crawling {journal_name} =====")

        visited = set()
        articles = {}

        parsed = urlparse(start_url)
        domain = parsed.netloc

        # If a specific path is given, lock crawl to that path
        # If it's a domain-only URL, base_path = None (crawl everything)
        if is_domain_only(start_url):
            base_path = None
            print(f"Mode: Full site crawl ({domain})")
        else:
            base_path = parsed.path
            print(f"Mode: Path-scoped crawl ({domain}{base_path})")

        crawl(start_url, domain, base_path, journal_name, visited, articles)

        output_file = f"output/{journal_name}.json"

        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(articles, f, indent=4, ensure_ascii=False)

        print(f"\nSaved → {output_file}")
        print(f"Pages visited : {len(visited)}")
        print(f"Articles found: {len(articles)}")
