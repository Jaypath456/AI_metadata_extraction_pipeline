import json
from difflib import SequenceMatcher
import re

from .metadata_extractor import load_json, save_json 
from .ocr import extract_text
from .llm import is_new_article, extract_article_fields, is_english_title, get_article_title_from_page, extract_article_fields_non_english, is_article_start
from .article_extractor import extract_article_doi, get_external_link
from .verifier.verify_article_title import verify_article_title
from .verifier.verify_article_authors import verify_article_authors 


# def load_json(filepath):
#     with open(filepath, "r", encoding="utf-8") as f:
#         return json.load(f)


# def save_json(filepath, data):
#     with open(filepath, "w", encoding="utf-8") as f:
#         json.dump(data, f, indent=4, ensure_ascii=False)


def _titles_are_duplicate(title_a: str, title_b: str, threshold: float = 0.9) -> bool:
    if not title_a or not title_b:
        return False
    a = title_a.lower().strip()
    b = title_b.lower().strip()
    return SequenceMatcher(None, a, b).ratio() >= threshold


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


def scan_articles(split_pages, page_offset, ocr_filepath, metadata_filepath, issue_key="-1"):
    """
    Sequentially scans pages to detect article boundaries
    when no TOC is available.

    1. Start from first article page (offset + 1)
    2. For each page, ask LLM: "Is this the start of a new article?"
    3. When a new article is detected, extract title/authors from that page
    4. Previous article's end page = current page - 1
    5. Extract DOI for each detected article
    """

    ocr_data = load_json(ocr_filepath)
    entries = ocr_data.get("entries", [])
    total_pages = ocr_data.get("totalPages", len(entries))

    metadata = load_json(metadata_filepath)

    # ── Extract range from split_pages ──
    start_page = split_pages["start_page"]
    end_page   = split_pages["end_page"]
    # page_offset = split_pages["end_page"] - int(split_pages["end_page_native"])

    # 0-based indices
    start_index = start_page - 1 
    end_index   = end_page        # exclusive


    # metadata["articles"] = []
    # start_index = page_offset  # 0-based index for first article page
    article_boundaries = []    # List of page indices where new articles start

    print(f"\n{'='*60}")
    print(f"Sequential Article Scan (No TOC)")
    print(f"Starting from file position: {start_index + 1}")
    print(f"Total pages to scan: {total_pages - start_index}")
    print(f"{'='*60}\n")

    # Phase 1: Detect article boundaries
    print("Phase 1: Detecting article boundaries...\n")

    # for i in range(start_index, total_pages):

    for i in range(start_index, end_index):
        if i >= len(entries):
            print(f"Reached end of entries at index {i}. Stopping scan.") 
            break 

        entry = entries[i]
        file_name = entry.get("fileName", "")
        ocr_text = entry.get("ocrText", "")

        if not ocr_text:
            print(f"  Running OCR on {file_name}...")
            ocr_text = extract_text(entry.get("filePath", ""), preprocess=True)

            if not ocr_text.strip():
                continue

            entry["ocrText"] = ocr_text

        # Ask LLM if this is the start of a new article
        result = is_new_article(ocr_text, image_path=entry.get("filePath"))  

        if result: 
            article_boundaries.append(i)
            print(f"  OK New article detected at page {i + 1} ({file_name})")
        else:
            print(f"  - Page {i + 1} ({file_name}) — continuation")

    save_json(ocr_filepath, ocr_data)

    if not article_boundaries:
        print("\n  WARN No articles detected.")
        return metadata

    print(f"\n  Detected {len(article_boundaries)} article(s)")

    # Phase 1.5: Verify boundaries — only keep pages where a valid title is found
    # Phase 1.5: Verify boundaries
    verified_boundaries = []
    MAX_RETRIES = 3

    for boundary in article_boundaries:
        ocr_text = entries[boundary].get("ocrText", "")
        file_path = entries[boundary].get("filePath")

        title_valid = False
        extracted = {}

        for attempt in range(MAX_RETRIES):
            extracted, raw = extract_article_fields(ocr_text, image_path=file_path)
            title_valid, _ = verify_article_title(extracted.get("title"))
            if title_valid:
                break
            print(f"  Attempt {attempt + 1}/{MAX_RETRIES} failed for page {boundary + 1}")

        if title_valid:
            detected_title = extracted.get("title", "")

            # ── Fuzzy deduplicate: skip if too similar to previous article ──
            if verified_boundaries:
                last_boundary    = verified_boundaries[-1]
                last_ocr_text    = entries[last_boundary].get("ocrText", "")
                last_extracted, _ = extract_article_fields(last_ocr_text, image_path=entries[last_boundary].get("filePath"))
                last_title       = last_extracted.get("title", "")

                if _titles_are_duplicate(detected_title, last_title):
                    print(f"  SKIP Page {boundary + 1} — duplicate title: '{detected_title[:50]}'")
                    continue

            verified_boundaries.append(boundary)
            print(f"  OK Page {boundary + 1} verified as article start: '{detected_title[:50]}'")
        else:
            print(f"  NO Page {boundary + 1} filtered out (no valid title after {MAX_RETRIES} attempts)")

    article_boundaries = verified_boundaries 
    print(f"\n  Verified {len(article_boundaries)} article(s)")


    # Phase 2: Extract data for each article
    print(f"\nPhase 2: Extracting article data...\n")

    # ── Compute section offset from existing sections in metadata ──
    section_offset = len(metadata.get("sections", {}))
    print(f"  Existing sections: {section_offset} — articles will start from slot {section_offset + 1}")

    MAX_RETRIES = 3

    for i, start_idx in enumerate(article_boundaries):
        if i < len(article_boundaries) - 1:
            end_idx = article_boundaries[i + 1] - 1
        else:
            end_idx = end_index - 1 

        start_file  = start_idx + 1
        end_file    = end_idx + 1
        native_file = str(start_file - page_offset)

        print(f"\n  [{i + 1}/{len(article_boundaries)}] Pages: {start_file} - {end_file}") 

        ocr_text  = entries[start_idx].get("ocrText", "")
        file_path = entries[start_idx].get("filePath")

        result = {"title": None, "authors": None}

        for attempt in range(MAX_RETRIES):
            extracted, raw = extract_article_fields(ocr_text, image_path=file_path)

            # Only update fields still missing
            if not result["title"]:
                title_val = extracted.get("title")
                title_valid, _ = verify_article_title(title_val)
                if title_valid:
                    result["title"] = title_val

            if not result["authors"]:
                authors_val = extracted.get("authors")
                authors_valid, _ = verify_article_authors(authors_val)
                if authors_valid:
                    result["authors"] = authors_val

            print(f"    Attempt {attempt + 1}/{MAX_RETRIES} — title: {result['title'] is not None} | authors: {result['authors'] is not None}")

            # Stop if both found
            if result["title"] and result["authors"]:
                break

        print(f"    Title: {str(result.get('title', 'N/A'))[:60]}")
        print(f"    Authors: {result.get('authors', 'N/A')}")


        # # Extract DOI
        # doi_result = extract_article_doi(start_file, end_file, ocr_filepath) 

        # external_link = None
        # if doi_result:
        #     external_link = get_external_link(doi_result["link"]) 

        metadata["pages"].append({
            "id":     i + 1 + section_offset,
            "native": native_file
        })

        # metadata["sections"][str(i + 1)] = {
        #     "title":   result.get("title") or "",
        #     "authors": result.get("authors") or [],
        #     "issue":   issue_key
        # }

        section = {
            # "page": native_file,
            "title":   result.get("title") or "",
            # "citation": "",
            # "description": "",
            # "doi": doi_result.get("doi", "") if doi_result else "",
            "doi": "",
            "external_url": "",
            # "external_url": external_link or "",
            # "authors": result.get("authors") or [],
            "authors": [normalize_author(a) for a in (result.get("authors") or []) if a],
            "first_page": start_file, 
            "last_page": end_file, 
            "first_page_native": start_file - page_offset, 
            "last_page_native": end_file - page_offset, 
            "issue": issue_key
        }

        # Offset section index by 1 if editor section already occupies slot 1
        metadata["sections"][str(i + 1 + section_offset)] = section 

    save_json(metadata_filepath, metadata)
    print(f"\n  {len(article_boundaries)} articles saved to: {metadata_filepath}")

    return metadata 


def scan_articles_nonenglish(split_pages, page_offset, ocr_filepath, metadata_filepath, issue_key="-1"):
    """
    Like scan_articles but optimized for non-English journals.
    
    Key differences:
    1. extract_article_fields returns both title (native) and title_english
    2. Duplicate detection checks both native and English titles cross-language
    3. If English title exists, store it as final title
    4. Extracts DOI from first page via regex
    """

    ocr_data    = load_json(ocr_filepath)
    entries     = ocr_data.get("entries", [])
    total_pages = ocr_data.get("totalPages", len(entries))
    metadata    = load_json(metadata_filepath)

    start_page  = split_pages["start_page"]
    end_page    = split_pages["end_page"]
    start_index = start_page - 1
    end_index   = end_page

    article_boundaries = []

    print(f"\n{'='*60}")
    print(f"Sequential Article Scan — Non-English")
    print(f"Starting from file position: {start_index + 1}")
    print(f"Total pages to scan: {total_pages - start_index}")
    print(f"{'='*60}\n")

    # ── Phase 1: Detect article boundaries ──
    print("Phase 1: Detecting article boundaries...\n")

    for i in range(start_index, end_index):
        if i >= len(entries):
            print(f"Reached end of entries at index {i}. Stopping scan.")
            break

        entry     = entries[i]
        file_name = entry.get("fileName", "")
        ocr_text  = entry.get("ocrText", "")

        if not ocr_text:
            print(f"  Running OCR on {file_name}...")
            ocr_text = extract_text(entry.get("filePath", ""), preprocess=True)
            if not ocr_text.strip():
                continue
            entry["ocrText"] = ocr_text

        result = is_new_article(ocr_text, image_path=entry.get("filePath"))

        if result:
            article_boundaries.append(i)
            print(f"  OK New article detected at page {i + 1} ({file_name})")
        else:
            print(f"  - Page {i + 1} ({file_name}) — continuation")

    save_json(ocr_filepath, ocr_data)

    if not article_boundaries:
        print("\n  WARN No articles detected.")
        return metadata

    print(f"\n  Detected {len(article_boundaries)} article(s)")

    # ── Phase 1.5: Verify boundaries with bilingual duplicate detection ──
    verified_boundaries     = []
    verified_native_titles  = []
    verified_english_titles = []
    MAX_RETRIES = 3

    for boundary in article_boundaries:
        ocr_text  = entries[boundary].get("ocrText", "")
        file_path = entries[boundary].get("filePath")

        title_valid = False
        extracted   = {}

        for attempt in range(MAX_RETRIES):
            extracted, raw = extract_article_fields_non_english(ocr_text, image_path=file_path)
            title_valid, _ = verify_article_title(extracted.get("title"))
            if title_valid:
                break
            print(f"  Attempt {attempt + 1}/{MAX_RETRIES} failed for page {boundary + 1}")

        if title_valid:
            native_title  = extracted.get("title", "") or ""
            english_title = extracted.get("title_english", "") or ""

            # ── Duplicate check against both native and English titles ──
            is_dup = False
            for prev_native, prev_english in zip(verified_native_titles, verified_english_titles):
                if native_title and prev_native and _titles_are_duplicate(native_title, prev_native):
                    is_dup = True; break
                if english_title and prev_english and _titles_are_duplicate(english_title, prev_english):
                    is_dup = True; break
                if native_title and prev_english and _titles_are_duplicate(native_title, prev_english):
                    is_dup = True; break
                if english_title and prev_native and _titles_are_duplicate(english_title, prev_native):
                    is_dup = True; break

            if is_dup:
                print(f"  SKIP Page {boundary + 1} — duplicate: '{native_title[:50]}'")
                continue

            verified_boundaries.append(boundary)
            verified_native_titles.append(native_title)
            verified_english_titles.append(english_title)
            print(f"  OK Page {boundary + 1} — native: '{native_title[:40]}' | english: '{english_title[:40]}'")
        else:
            print(f"  NO Page {boundary + 1} filtered out (no valid title after {MAX_RETRIES} attempts)")

    article_boundaries = verified_boundaries
    print(f"\n  Verified {len(article_boundaries)} article(s)")

    # ── Check if first article has English title — determines strategy ──
    has_english = any(t for t in verified_english_titles if t and is_english_title(t))
    print(f"  Journal has English titles: {has_english}")

    # ── Phase 2: Extract data for each article ──
    print(f"\nPhase 2: Extracting article data...\n")

    section_offset = len(metadata.get("sections", {}))
    print(f"  Existing sections: {section_offset} — articles will start from slot {section_offset + 1}")

    MAX_RETRIES = 3

    for i, start_idx in enumerate(article_boundaries):
        if i < len(article_boundaries) - 1:
            end_idx = article_boundaries[i + 1] - 1
        else:
            end_idx = end_index - 1

        start_file  = start_idx + 1
        end_file    = end_idx + 1
        native_file = str(start_file - page_offset)

        print(f"\n  [{i + 1}/{len(article_boundaries)}] Pages: {start_file} - {end_file}")

        ocr_text  = entries[start_idx].get("ocrText", "")
        file_path = entries[start_idx].get("filePath")

        result = {"title": None, "title_english": None, "authors": None}

        for attempt in range(MAX_RETRIES):
            extracted, raw = extract_article_fields_non_english(ocr_text, image_path=file_path)

            if not result["title"]:
                title_val = extracted.get("title")
                title_valid, _ = verify_article_title(title_val)
                if title_valid:
                    result["title"]         = title_val
                    result["title_english"] = extracted.get("title_english")

            if not result["authors"]:
                authors_val = extracted.get("authors")
                authors_valid, _ = verify_article_authors(authors_val)
                if authors_valid:
                    result["authors"] = authors_val

            print(f"    Attempt {attempt + 1}/{MAX_RETRIES} — title: {result['title'] is not None} | authors: {result['authors'] is not None}")

            if result["title"] and result["authors"]:
                break

        # ── Determine final title ──
        native_title  = result.get("title") or ""
        english_title = result.get("title_english") or (verified_english_titles[i] if i < len(verified_english_titles) else "")

        if english_title and is_english_title(english_title):
            final_title = english_title
            print(f"    Using English title: '{final_title[:60]}'")
        elif has_english and native_title and not is_english_title(native_title):
            # Fall back to page scan for English title
            print(f"    Scanning page for English title...")
            page_title = get_article_title_from_page(ocr_text=ocr_text, image_path=file_path)
            if page_title and is_english_title(page_title):
                final_title = page_title
                print(f"    ✓ English title from page: '{final_title[:60]}'")
            else:
                final_title = native_title
                print(f"    No English title found — keeping native")
        else:
            final_title = native_title

        print(f"    Title: {str(final_title)[:60]}")
        print(f"    Authors: {result.get('authors', 'N/A')}")

        # ── Extract DOI via regex ──
        doi          = ""
        external_url = ""
        doi_match    = re.search(r'\b(10\.\d{4,}/[^\s]+)', ocr_text or "")
        if doi_match:
            doi = doi_match.group(1).rstrip('.,;)')
            ext = get_external_link(doi)
            if ext:
                external_url = ext
            print(f"    ✓ DOI: {doi}")

        metadata["pages"].append({
            "id":     i + 1 + section_offset,
            "native": native_file
        })

        section = {
            "title":             final_title,
            "doi":               doi,
            "external_url":      external_url,
            "authors":           result.get("authors") or [],
            "first_page":        start_file,
            "last_page":         end_file,
            "first_page_native": start_file - page_offset,
            "last_page_native":  end_file - page_offset,
            "issue":             issue_key
        }

        metadata["sections"][str(i + 1 + section_offset)] = section

    save_json(metadata_filepath, metadata)
    print(f"\n  {len(article_boundaries)} articles saved to: {metadata_filepath}")

    return metadata


def scan_first_article(split_pages, page_offset, ocr_filepath, max_pages=50):
    """
    Scans pages sequentially to find the FIRST article start.
    Does NOT save anything — just returns the first article's file page number.

    Args:
        split_pages: split info with start_page, end_page
        page_offset: offset between file page and native page
        ocr_filepath: path to ocrData JSON
        max_pages: max pages to scan before giving up

    Returns:
        int or None: file page number of first article, or None if not found
    """
    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    start_page  = split_pages["start_page"]
    end_page    = split_pages["end_page"]
    start_index = start_page - 1
    end_index   = min(start_index + max_pages, end_page)

    print(f"\n{'='*60}")
    print(f"First Article Scan")
    print(f"Scanning pages {start_page} → {start_page + max_pages - 1} (max {max_pages})")
    print(f"{'='*60}\n")

    for i in range(start_index, end_index):
        if i >= len(entries):
            break

        entry     = entries[i]
        file_name = entry.get("fileName", "")
        ocr_text  = entry.get("ocrText", "")

        if not ocr_text:
            print(f"  Running OCR on {file_name}...")
            ocr_text = extract_text(entry.get("filePath", ""), preprocess=True)
            if not ocr_text.strip():
                print(f"  OCR empty. Skipping.")
                continue
            entry["ocrText"] = ocr_text

        result = is_article_start(ocr_text, image_path=entry.get("filePath"))

        if result:
            file_page = i + 1
            print(f"  ✓ First article found at file page {file_page} ({file_name})")
            save_json(ocr_filepath, ocr_data)
            return file_page

        print(f"  - Page {i + 1} ({file_name}) — not an article start")

    save_json(ocr_filepath, ocr_data)
    print(f"  ✗ No article found in first {max_pages} pages")
    return None