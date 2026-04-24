import os
import json
import re 
import requests
import string

from .metadata_extractor import load_json, save_json
from .ocr import extract_text
from .llm import extract_article_fields, get_toc_articles
from .verifier.verify_article_title import verify_article_title
from .verifier.verify_article_authors import verify_article_authors
from thefuzz import fuzz # pip install thefuzz

def _is_fuzzy_match(s1, s2, threshold=95):
    if not s1 or not s2:
        return False
    return fuzz.ratio(s1.lower(), s2.lower()) >= threshold

def extract_doi(ocr_text):
    """
    Finds a DOI pattern in OCR text.
    Pattern: 10.XXXX/anything_until_space_or_end
    """
    match = re.search(r"10\.\d{4}/\S+", ocr_text) 
    if match:
        doi = match.group().rstrip(".,;:)")
        return doi
    return None


def create_doi_link(doi):
    """Creates a full DOI URL."""
    return f"https://doi.org/{doi}"  


def get_external_link(doi_link):
    """
    Follows a DOI link redirect and returns the final URL.

    Args:
        doi_link: DOI URL (e.g. "https://doi.org/10.1017/ajil.2025.10129")

    Returns:
        str: The final redirected URL, or None if it fails
    """
    if not doi_link:
        return None

    try:
        response = requests.head(doi_link, allow_redirects=True, timeout=10)
        if response.status_code == 200:
            print(f"      OK External link: {response.url}")
            return response.url 
        else:
            print(f"      NO External link failed (status {response.status_code})")
            return None
    except requests.RequestException as e: 
        print(f"      NO External link error: {e}")
        return None


def extract_article_doi(start_page, end_page, ocr_filepath):
    """
    Extracts DOI from an article's pages. Stops at first DOI found.

    Args:
        start_page: File position where the article starts (1-based)
        end_page: File position where the article ends (1-based)
        ocr_filepath: Path to ocrData JSON

    Returns:
        dict with doi and link, or None if no DOI found
    """

    ocr_data = load_json(ocr_filepath)
    entries = ocr_data.get("entries", [])

    for i in range(start_page - 1, end_page):
        if i < 0 or i >= len(entries):
            continue

        entry = entries[i]
        file_name = entry.get("fileName", "")
        ocr_text = entry.get("ocrText", "")

        if not ocr_text:
            print(f"      Running OCR on {file_name}...")
            ocr_text = extract_text(entry.get("filePath", ""), preprocess=True)

            if not ocr_text.strip():
                continue

            entry["ocrText"] = ocr_text

        doi = extract_doi(ocr_text)

        if doi:
            link = create_doi_link(doi)
            print(f"      OK DOI found on {file_name}: {doi}")
            save_json(ocr_filepath, ocr_data)
            return {"doi": doi, "link": link}

    save_json(ocr_filepath, ocr_data)
    print(f"      NO DOI found in pages {start_page}-{end_page}")
    return None


def extract_article_info(start_page, end_page, ocr_filepath):
    """
    Extracts title and authors from an article's pages.

    Scans the first few pages of the article, runs OCR if needed,
    and uses LLM to extract title and authors. Verifies both fields.

    Args:
        start_page: File position where the article starts (1-based)
        end_page: File position where the article ends (1-based)
        ocr_filepath: Path to ocrData JSON

    Returns:
        dict with title, authors, or empty values if extraction fails
    """

    ocr_data = load_json(ocr_filepath)
    entries = ocr_data.get("entries", [])

    # Only scan first few pages of the article 
    pages_to_scan = end_page - start_page + 1 

    result = {
        "title": None,
        "authors": None
    }

    for i in range(pages_to_scan):
        page_idx = start_page - 1 + i 

        print(f"      Scanning page {page_idx + 1} for article info...")  

        if page_idx < 0 or page_idx >= len(entries):
            continue

        entry = entries[page_idx]
        file_name = entry.get("fileName", "")
        ocr_text = entry.get("ocrText", "")

        # Run OCR if not already stored
        if not ocr_text:
            print(f"      Running OCR on {file_name}...")
            ocr_text = extract_text(entry.get("filePath", ""), preprocess=True)

            if not ocr_text.strip():
                print(f"      OCR returned empty text. Skipping.")
                continue

            entry["ocrText"] = ocr_text

        # Call LLM to extract title and authors
        print(f"      Extracting from {file_name}...")
        extracted, raw = extract_article_fields(ocr_text, image_path=entry.get("filePath")) 
        print(f"      LLM raw: {raw}")

        # Verify title
        if result["title"] is None:
            title_value = extracted.get("title")
            is_valid, reason = verify_article_title(title_value)
            if is_valid:
                result["title"] = title_value
                print(f"      OK title = \"{title_value}\"")
            else:
                print(f"      NO title: {reason}")

        # Verify authors
        if result["authors"] is None:
            authors_value = extracted.get("authors")
            is_valid, reason = verify_article_authors(authors_value)
            if is_valid:
                result["authors"] = authors_value
                print(f"      OK authors = {authors_value}")
            else:
                print(f"      NO authors: {reason}")

        # Stop if both fields are verified
        if result["title"] and result["authors"]:
            break

    # Save updated ocrData with any new OCR text
    save_json(ocr_filepath, ocr_data)

    return result 
    

def process_articles(articles, page_offset, ocr_filepath, metadata_filepath, issue_key="-1"): 
    """
    Loops through all articles, extracts title and authors for each,
    and saves results to metadata JSON.

    Args:
        articles: List of dicts with 'id' and 'page' from TOC extraction
        page_offset: Offset to convert printed page to file position
        ocr_filepath: Path to ocrData JSON
        metadata_filepath: Path to metadata JSON
        total_pages: Total number of pages in the journal
    """
    ocr_data = load_json(ocr_filepath) 
    total_pages = ocr_data.get("totalPages") 

    metadata = load_json(metadata_filepath) 
    metadata["pages"] = []

    for i, article in enumerate(articles):

        print("Article_Info") 
        print(i, article) 
        start_page = int(article["page"]) + page_offset
        native_page = str(article["page"])

        if i < len(articles) - 1:
            end_page = int(articles[i + 1]["page"]) + page_offset - 1 
        else:
            end_page = total_pages

        print(f"\n  [{i + 1}/{len(articles)}] {article['id'][:60]}...")
        print(f"    Pages: {start_page} - {end_page}")

        result = extract_article_info(start_page, end_page, ocr_filepath)
        # doi_result = extract_article_doi(start_page, end_page, ocr_filepath)

        # external_link = None
        # if doi_result:
        #     external_link = get_external_link(doi_result["link"])

        # metadata["articles"].append({ 
        #     "page": article["page"],
        #     "startFile": start_page,
        #     "endFile": end_page, 
        #     "title": result.get("title"),
        #     "authors": result.get("authors"), 
        #     "doi": doi_result.get("doi") if doi_result else None, 
        #     "link": doi_result.get("link") if doi_result else None, 
        #     "external_link": external_link 
        # })

        metadata["pages"].append({
            "id": i + 1,
            "native": native_page 
        })

        section = {
            # "page": article["page"],
            # "startFile": start_page, 
            # "endFile": end_page, 
            "title": result.get("title", ""), 
            "citation": "",
            "description": "",
            # "doi": doi_result.get("doi", "") if doi_result else "",
            # "external_url": external_link or "",
            "authors": result.get("authors", []) or [], 
            "issue": issue_key 
        }

        metadata["sections"][str(i + 1)] = section

        

    save_json(metadata_filepath, metadata)  

    print(f"\n  {len(articles)} articles saved to: {metadata_filepath}")

    return "complete"  


def extract_toc_articles_entries(ocr_filepath, toc_page_numbers, folder_path):
    """
    Extracts title, authors and page number for each article from TOC pages.

    Returns:
        list of dicts with title, authors, page — or None if nothing found
    """
    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    # Combine OCR text from TOC pages
    combined_ocr = ""
    # toc_images = []
    first_toc_image = None

    for page_num in toc_page_numbers:
        idx = page_num - 1
        if idx < 0 or idx >= len(entries):
            print(f"  NO Page {page_num} out of range. Skipping.")
            continue

        ocr_text = entries[idx].get("ocrText", "")
        if ocr_text.strip():
            combined_ocr += ocr_text + "\n"
            # img_path = entries[idx].get("filePath")
            # if img_path:
            #     toc_images.append(img_path) 
            print(f"  OK Loaded OCR for page {page_num} ({entries[idx].get('fileName', '')})")
            if first_toc_image is None:
                first_toc_image = entries[idx].get("filePath") 
        else:
            print(f"  NO No OCR text for page {page_num}")

    if not combined_ocr.strip():
        print("No OCR text found for TOC pages.")
        return None

    print("\nExtracting articles from TOC using LLM...")
    # articles, raw = get_toc_articles(combined_ocr, image_paths=toc_images) 
    articles, raw = get_toc_articles(combined_ocr, image_path=first_toc_image)  

    if not articles:
        print(f"  Failed to parse or empty response. Raw: {raw[:100]}")
        return None

    print(f"\n  Found {len(articles)} articles:")
    for a in articles:
        print(f"    {str(a.get('title', ''))[:60]} | authors: {a.get('authors')} | page: {a.get('page')}")

    # Save to temp
    folder_name   = os.path.basename(folder_path)
    json_filename = f"articles_{folder_name}.json"
    project_root  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    output_path   = os.path.join(project_root, "temp", json_filename)

    with open(output_path, "w") as f:
        json.dump(articles, f, indent=2)

    save_json(ocr_filepath, ocr_data)

    return articles 


def _clean_editor_title(raw_title):
    prefixes = [
        "editor's note:", "editors note:", "editor note:",
        "note from the editor:", "from the editor:",
        "letter from the editor:", "editor's letter:",
        # ── WITHOUT colon — entire title is the prefix ──
        "editor's note", "editors note", "editors' note",
        "editor note", "from the editor", "letter from the editor",
        "editor's letter", "Editorial", "editorial",
    ]
    
    raw_title_stripped = raw_title.strip()
    normalized = raw_title_stripped.lower().replace("\u2019", "'").replace("'", "'")

    matched_prefix_str = ""
    prefix_length = 0

    for p in prefixes:
        title_slice = normalized[:len(p)]
        if fuzz.ratio(title_slice, p) >= 90:
            matched_prefix_str = p
            prefix_length = len(p)
            break

    if matched_prefix_str:
        remainder = raw_title_stripped[prefix_length:].strip()
        remainder = re.sub(r'^[:\s\-]+', '', remainder)
        formatted_prefix = string.capwords(matched_prefix_str.replace(":", ""))

        if remainder:
            return remainder, formatted_prefix
        else:
            # Entire title was the prefix — return empty title, prefix as description
            return "", formatted_prefix

    return raw_title_stripped, ""


import re

def normalize_author(name: str) -> str:
    """Remove parenthetical parts from author names e.g. '(Nguyen), Chloe Wallace' → 'Chloe Wallace'"""
    if not name:
        return name
    # Remove leading parenthetical: "(Nguyen), Chloe Wallace" → "Chloe Wallace"
    name = re.sub(r'^\([^)]*\),?\s*', '', name).strip()
    # Remove trailing parenthetical: "Chloe Wallace (Nguyen)" → "Chloe Wallace"
    name = re.sub(r'\s*\([^)]*\)\s*$', '', name).strip()
    return name

def get_file_page_from_native(native_page, structure_path):
    """
    Looks up the file page id for a given native page number from structure.yml.
    
    Args:
        native_page: native printed page number (int or str)
        structure_path: path to structure.yml
        
    Returns:
        int: file page id, or None if not found
    """
    import yaml
    import os

    if not os.path.exists(structure_path):
        return None

    with open(structure_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    pages = data.get("pages", [])
    target = str(native_page).strip()

    for page in pages:
        if str(page.get("native", "")).strip() == target:
            return page["id"]

    return None


def process_articles_toc(articles, page_offset, end_page, ocr_filepath, metadata_filepath, issue_key="-1", editor_section=None, structure_path=None):

    metadata = load_json(metadata_filepath)

    if "pages" not in metadata:
        metadata["pages"] = []
    if "sections" not in metadata:
        metadata["sections"] = {}

    def _clean(s):
            s = re.sub(r'[^\w\s]', '', s.lower())
            return re.sub(r'\s+', ' ', s).strip()

    # Filter out TOC articles that duplicate the already-found editor section
    if editor_section:
        # 1. Get existing data from the editor section
        exist_title = (editor_section.get("title") or "").strip()
        exist_desc  = (editor_section.get("description") or "").strip()
        
        # We clean these once for easier matching
        clean_exist_title = _clean(exist_title)
        clean_exist_desc = _clean(exist_desc)

        original_count = len(articles)
        filtered = []

        for i, a in enumerate(articles):
            toc_raw_title = (a.get("title") or "").strip()
    
            # 1. Split TOC title into Components
            toc_title_part, toc_prefix_part = _clean_editor_title(toc_raw_title)
            
            is_duplicate = False

            # 2. Match Logic

            # Check 1: Does the remainder match the existing Title?
            if _is_fuzzy_match(toc_title_part, exist_title):
                is_duplicate = True
                
            # Check 2: Does the TOC title part match the existing Description?
            # (Covers cases where the TOC Title is just "Editor's Note")
            elif _is_fuzzy_match(toc_title_part, exist_desc):
                is_duplicate = True
                
            # Check 3: Does the prefix part match the existing Description?
            elif toc_prefix_part and _is_fuzzy_match(toc_prefix_part, exist_desc):
                is_duplicate = True
            
            # # Priority 1: Compare Titles (if both exist)
            # if clean_exist_title and clean_toc_title:
            #     if _is_fuzzy_match(clean_exist_title, clean_toc_title):
            #         is_duplicate = True
            
            # # Priority 2: If no title match, compare TOC prefix to existing Description
            # # This catches cases where one side only says "Editor's Note"
            # if not is_duplicate:
            #     if _is_fuzzy_match(clean_exist_desc, clean_toc_prefix) or \
            #     _is_fuzzy_match(clean_exist_desc, clean_toc_title):
            #         is_duplicate = True

            if is_duplicate:
                print(f"  Skipping duplicate: '{toc_raw_title}' matched existing editor section.")
                
                toc_page = int(a.get("page")) if a.get("page") is not None else None 
                if toc_page is not None:
                    # Update local tracker
                    editor_section["first_page_native"] = toc_page

                    # how do I implement last page over here. 
                    if i < len(articles) - 1:
                        end_file_value = int(articles[i + 1].get("page", 0)) 
                    else:
                        end_file_value = end_page
                    
                    # 3. Update the global metadata dictionary
                    for sk, sv in metadata.get("sections", {}).items():
                        # Identify the correct section to update
                        # We match by type and fuzzy title/desc to be sure
                        if sv.get("type") == "notes" and (
                            _is_fuzzy_match(_clean(sv.get("title", "")), toc_title_part) or 
                            _is_fuzzy_match(_clean(sv.get("description", "")), clean_exist_desc)
                        ):
                            # Update native page
                            sv["first_page_native"] = toc_page
                            sv["last_page_native"] = end_file_value - 1    # how to call the last page here 

                            temp_first = sv["first_page"] 
                            difference = end_file_value - toc_page
                            sv["last_page"] = temp_first + difference - 1
                            
                            # Fill in missing Title if TOC has a better one
                            if not sv.get("title") or not sv.get("title").strip():
                                sv["title"] = toc_title_part
                            
                            # Fill in missing Description (Prefix)
                            if not sv.get("description") or not sv.get("description").strip():
                                sv["description"] = toc_prefix_part 
                            
                            break
                continue

            filtered.append(a)

        articles = filtered
        if len(articles) < original_count:
            print(f"  Removed {original_count - len(articles)} duplicate(s) of editor section")

    # Start section key from after existing sections
    section_offset = len(metadata["sections"])

    for i, article in enumerate(articles):
        native_page = str(article.get("page", ""))

        # start_file = int(article.get("page", 0)) + page_offset
        # if i < len(articles) - 1:
        #     end_file = int(articles[i + 1].get("page", 0)) + page_offset - 1
        # else:
        #     end_file = end_page
        # ── Try to get exact file page from structure.yml ──
        start_file = None
        if structure_path:
            start_file = get_file_page_from_native(native_page, structure_path)

        # Fallback to page_offset if not found in structure
        if start_file is None:
            start_file = int(article.get("page", 0)) + page_offset

        # end_file from next article's start or end_page
        if i < len(articles) - 1:
            next_native = str(articles[i + 1].get("page", ""))
            end_file = None
            if structure_path:
                next_file = get_file_page_from_native(next_native, structure_path)
                if next_file:
                    end_file = next_file - 1
            if end_file is None:
                end_file = int(articles[i + 1].get("page", 0)) + page_offset - 1
        else:
            end_file = end_page

        # Page id continues from existing pages
        page_id = len(metadata["pages"]) + 1

        metadata["pages"].append({
            "id":     page_id,
            "native": native_page
        })

        section_key = str(section_offset + i + 1)
        section = {
            "title":        article.get("title", "") or "",
            # "authors":      article.get("authors", []) or [],
            "authors": [normalize_author(a) for a in (article.get("authors") or []) if a],
            "doi":          article.get("doi", "") or "",
            "external_url": article.get("external_url", "") or "",
            "first_page": start_file, 
            "last_page": end_file, 
            "first_page_native": start_file - page_offset, 
            "last_page_native": end_file - page_offset, 
            "issue":        issue_key
        }

        metadata["sections"][section_key] = section

        print(f"  [{i + 1}/{len(articles)}] {str(article.get('title', ''))[:60]}")
        print(f"    Authors: {article.get('authors')}")
        print(f"    Page: {native_page} | File: {start_file}-{end_file}")

    save_json(metadata_filepath, metadata)
    print(f"\n  {len(articles)} articles saved to: {metadata_filepath}")

    return metadata

def extract_toc_articles_entries_sequence(ocr_filepath, toc_page_numbers, folder_path):
    """
    Extracts title, authors and page number from TOC pages one page at a time.
    Combines results from all pages into a single list.

    Returns:
        list of dicts with title, authors, page — or None if nothing found
    """
    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    all_articles = []

    for page_num in toc_page_numbers:
        idx = page_num - 1
        if idx < 0 or idx >= len(entries):
            print(f"  NO Page {page_num} out of range. Skipping.")
            continue

        ocr_text = entries[idx].get("ocrText", "")
        img_path = entries[idx].get("filePath")

        if not ocr_text.strip():
            print(f"  No OCR text for page {page_num}. Running OCR...")
            ocr_text = extract_text(img_path, preprocess=True) if img_path else ""

            if not ocr_text.strip():
                print(f"  OCR returned empty for page {page_num}. Skipping.")
                continue

        # print(f"\n  Extracting articles from TOC page {page_num}...")
        # articles, raw = get_toc_articles(ocr_text, image_path=img_path if img_path else None)

        print(f"\n  Extracting articles from TOC page {page_num}...")
        articles = []
        MAX_RETRIES = 3
        for attempt in range(MAX_RETRIES):
            articles, raw = get_toc_articles(ocr_text, image_path=img_path if img_path else None)
            if articles:
                break
            print(f"  Attempt {attempt + 1}/{MAX_RETRIES} failed. Raw: {raw}") 

        if not articles:
            print(f"  NO No articles found on page {page_num} after {MAX_RETRIES} attempts. Skipping.")
            continue

        print(f"  OK Found {len(articles)} articles on page {page_num}")
        for a in articles:
            print(f"    {str(a.get('title', ''))[:60]} | authors: {a.get('authors')} | page: {a.get('page')}")

        all_articles.extend(articles)

    if not all_articles:
        print("No articles found across all TOC pages.")
        return None

    # Deduplicate by title in case pages overlap
    seen_titles = set()
    unique_articles = []
    for a in all_articles:
        title = (a.get("title") or "").strip().lower()
        if title and title not in seen_titles:
            seen_titles.add(title)
            unique_articles.append(a)
        elif not title:
            unique_articles.append(a)

    print(f"\n  Total unique articles found: {len(unique_articles)}")

    # Save to temp
    folder_name   = os.path.basename(folder_path)
    json_filename = f"articles_{folder_name}.json"
    project_root  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    output_path   = os.path.join(project_root, "temp", json_filename)

    with open(output_path, "w") as f: 
        json.dump(unique_articles, f, indent=2)

    save_json(ocr_filepath, ocr_data)

    return unique_articles