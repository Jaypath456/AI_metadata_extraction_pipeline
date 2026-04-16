import os
import shutil 
import sys
import time 
import json
from datetime import datetime
import argparse

# Handle both direct run and package import
if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from source.article_extractor import process_articles, extract_toc_articles_entries, process_articles_toc, extract_toc_articles_entries_sequence
    from source.find_page_offset import get_page_offset_from_split
    from source.initiateFiles import create_ocr_json, create_metadata_json, save_metadata_to_output
    from source.metadata_extractor import extract_metadata, find_title_page, find_editor_page, find_introduction_page
    from source.scan_articles import scan_articles
    from source.toc_checker import check_toc, check_toc_split_pages
    from source.llm import model_name, is_title_page, extract_page_issue_number, is_english_journal, is_english_toc_page
    from source.toc_extractor import get_toc_pages, extract_toc_articles
    from source.ocr import save_logs, set_journal, extract_text
    from source.split_issue_pages import SplitIssueCount
    from source.metadata_extractor import load_json, save_json
    from source import llm
    from source import ocr
else:
    from .source.article_extractor import process_articles, extract_toc_articles_entries, process_articles_toc, extract_toc_articles_entries_sequence
    from .source.find_page_offset import get_page_offset_from_split
    from .source.initiateFiles import create_ocr_json, create_metadata_json, save_metadata_to_output
    from .source.metadata_extractor import extract_metadata, find_title_page, find_editor_page, find_introduction_page
    from .source.scan_articles import scan_articles
    from .source.toc_checker import check_toc, check_toc_split_pages
    from .source.llm import model_name, is_title_page, extract_page_issue_number, is_english_journal, is_english_toc_page
    from .source.toc_extractor import get_toc_pages, extract_toc_articles
    from .source.ocr import save_logs, set_journal, extract_text
    from .source.split_issue_pages import SplitIssueCount
    from .source.metadata_extractor import load_json, save_json
    from .source import llm
    from .source import ocr
    


def initiate_temp_files(base_folder): 

    # Clear temp folder before starting: 
    # temp_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp")
    # if os.path.exists(temp_path):
    #     shutil.rmtree(temp_path)
    # os.makedirs(temp_path, exist_ok=True)  

    # -- TEMP -- 
    # Create temp folder if not present:
    results_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp") 
    os.makedirs(results_path, exist_ok=True)  

    # Create OCR JSON file from the given base folder: 
    ocr_fp = create_ocr_json(base_folder) 

    # Create metadata JSON file from the given base folder: 
    metadata_fp = create_metadata_json(base_folder) 

    return ocr_fp, metadata_fp 


def has_toc(toc_pages) -> bool:
    return toc_pages if toc_pages else []


def update_title_from_structure(base_folder, metadata_filepath):
    """
    Reads title from structure.yml and updates metadata if structure has a non-empty title.
    Keeps existing metadata title if structure title is empty.
    """
    structure_path = os.path.join(base_folder, "structure.yml")
    if not os.path.exists(structure_path):
        print("  No structure.yml found — keeping existing title")
        return

    try:
        import yaml
        with open(structure_path, "r", encoding="utf-8") as f:
            structure = yaml.safe_load(f)

        structure_title = (structure.get("title") or "").strip()

        if not structure_title:
            print("  structure.yml has no title — keeping existing title")
            return

        metadata = load_json(metadata_filepath)
        existing_title = (metadata.get("title") or "").strip()

        print(f"  structure.yml title: \"{structure_title}\"")
        print(f"  metadata title:      \"{existing_title}\"")

        metadata["title"] = structure_title
        save_json(metadata_filepath, metadata)
        print(f"  Title updated to: \"{structure_title}\"")

    except Exception as e:
        print(f"  Failed to read structure.yml title: {e}")


def get_toc_page_scan_count(split_pages, base_folder):
    """
    Reads structure.yml pages and counts non-numeric native pages
    before the first numeric page within the split_pages range.

    Returns:
        0 — starts with numeric (no prefix pages)
        1, 2, 3... — number of non-numeric pages found before first numeric
    """
    import yaml

    structure_path = os.path.join(base_folder, "structure.yml")
    if not os.path.exists(structure_path):
        print(f"  No structure.yml found — defaulting toc_page_scan_count to 0")
        return 0

    with open(structure_path, "r", encoding="utf-8") as f:
        structure = yaml.safe_load(f)

    start_page = split_pages["start_page"]
    end_page   = split_pages["end_page"]

    pages = structure.get("pages", [])

    # Filter pages within split range
    ranged = [p for p in pages if start_page <= p.get("id", -1) <= end_page]

    count = 0
    for page in ranged:
        native = str(page.get("native", "")).strip()
        # Strip brackets e.g. [i] → i, then check if numeric
        cleaned = native.lstrip("[").rstrip("]")
        if cleaned.lstrip("-").isdigit():
            break  # first numeric page found — stop
        count += 1

    print(f"  toc_page_scan_count: {count} (from structure.yml pages {start_page}–{end_page})")
    
    # buffer = 3
    # return count + buffer

    print(f"Page Count for {count}") 

    isStrict = False 

    if (count < 2): 
        count += 1 
        isStrict = True

    print(f"Page Count for {count} && Is Strict: {isStrict}")  

    return count, isStrict


def _deduplicate_editor_in_sections(metadata, editor_title, save_path=None):
    """
    Removes any non-typed editor-like section that duplicates
    the properly saved editor section (type=notes).
    """
    if not editor_title:
        return metadata

    EDITOR_PREFIXES = [
        "editor's note", "editors note", "editors' note",
        "editor note", "from the editor", "letter from the editor",
        "editor's letter",
    ]

    sections = metadata.get("sections", {})
    keys_to_remove = []

    for key, sec in sections.items():
        if sec.get("type") == "notes":
            continue  # keep the properly typed one

        sec_title = (sec.get("title") or sec.get("description") or "").lower().strip()
        is_editor_like = any(p in sec_title for p in EDITOR_PREFIXES)

        if is_editor_like:
            keys_to_remove.append(key)
            print(f"  Removed duplicate editor section at key {key}: '{sec.get('title')}'")

    for key in keys_to_remove:
        del metadata["sections"][key]

    if keys_to_remove and save_path:
        save_json(save_path, metadata)

    return metadata


def filter_english_toc_pages(toc_pages, ocr_filepath):
    """
    For non-English journals — checks each TOC page and returns
    English TOC pages if any exist, otherwise returns all TOC pages.

    Args:
        toc_pages: list of page numbers identified as TOC
        ocr_filepath: path to ocrData JSON

    Returns:
        list of page numbers (English TOC pages, or all if none are English)
    """
    if not toc_pages:
        return toc_pages

    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    english_toc_pages = []

    print(f"\n  Checking TOC pages for English content: {toc_pages}")

    for page_num in toc_pages:
        idx = page_num - 1
        if idx < 0 or idx >= len(entries):
            continue

        entry    = entries[idx]
        ocr_text = entry.get("ocrText", "")
        img_path = entry.get("filePath")

        if not ocr_text:
            ocr_text = extract_text(img_path, preprocess=True) if img_path else ""
            if ocr_text.strip():
                entry["ocrText"] = ocr_text

        is_eng, raw = is_english_toc_page(ocr_text, image_path=img_path)
        print(f"    Page {page_num} — isEnglishTOC: {is_eng} | raw: {raw.strip()}")

        if is_eng:
            english_toc_pages.append(page_num)

    save_json(ocr_filepath, ocr_data)

    if english_toc_pages:
        print(f"  ✓ Found English TOC pages: {english_toc_pages}")
        return english_toc_pages
    else:
        print(f"  No English TOC found — using all TOC pages: {toc_pages}")
        return toc_pages

def ocr_pipeline_articles_metadata(base_folder, split_pages, volume, metadata_filepath, ocr_filepath, isEnglish = True):

    print(f"OCR pipeline Articles Metadata --- Received base_folder: {base_folder}") 

    # Extract from split_pages
    issue_num  = split_pages["issue"]
    start_page = split_pages["start_page"]
    end_page   = split_pages["end_page"]

    print(f"\n\n\nCURRENT ISSUE: {issue_num}\n\n\n")

    # Set current journal for logging context
    journal_name = os.path.basename(base_folder)
    set_journal(journal_name) 

    # Get Page Offset: The pages before Article Page Number 1 
    page_offset = get_page_offset_from_split(split_pages)  
    print(f"\nEstimated page offset: {page_offset}")  

    toc_page_scan_count, isStrict = get_toc_page_scan_count(split_pages, base_folder)

    # Extract and verify metadata: 
    metadata = extract_metadata(ocr_filepath, metadata_filepath, toc_page_scan_count, volume, issue_num, start_page)    

    if(str(issue_num) == '1' or int(issue_num) == 1): 
        title = metadata["title"]  
        # Find Title Page 
        metadata = find_title_page(start_page - 1, metadata_filepath, ocr_filepath, title, issue_num) 

    # Find Editor Note 
    metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, issue_num, start_page, toc_page_scan_count)

    # Introduction Page 
    metadata, intro_title, intro_section_data = find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page, toc_page_scan_count)

    toc_pages = None

    if(toc_page_scan_count != 0): 
        print(f"\nTOC page scan count: {toc_page_scan_count}")
        # Table of Contents (ToC) checking process:
        toc_results = check_toc(ocr_filepath, base_folder, split_pages, toc_page_scan_count, isStrict) 
        # print("TOC Check Results:") 
        # print(json.dumps(toc_results, indent=4)) 

        # Get Page who has ToC: If not then return None 
        toc_pages = get_toc_pages(toc_results) 

        # ── For non-English journals, prefer English TOC if available ──
        if not isEnglish and toc_pages:
            toc_pages = filter_english_toc_pages(toc_pages, ocr_filepath)

    # Return in metadata if we have table of content
    issue_key = str(split_pages["issue"])  # ← use split_pages issue, not issue_list[0]
    metadata["TOC"][issue_key] = has_toc(toc_pages)  # ← merge, don't replace entire dict

    with open(metadata_filepath, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)

    isCalculated = False

    # Extracting Articles List from TOC pages: If toc_pages is None or empty, it will skip this step and return None
    if toc_pages: 
        print(f"\nTOC found on page(s): {toc_pages}") 

        # Parse True if you want to use LLM for article extraction, False for regex-based extraction
        # def extract_toc_articles_entries(ocr_filepath, toc_page_numbers, folder_path):
        # articles = extract_toc_articles_entries(ocr_filepath, toc_pages, base_folder)    
        articles = extract_toc_articles_entries_sequence(ocr_filepath, toc_pages, base_folder) 
        print("Extracted Articles from TOC:")
        # print(json.dumps(articles, indent=4))  

        if articles:
            # metadata = process_articles_toc(articles, page_offset, end_page, ocr_filepath, metadata_filepath, issue_key)
            metadata = process_articles_toc(articles, page_offset, end_page, ocr_filepath, metadata_filepath, issue_key, editor_section)
            isCalculated = True 
            
            # scanning remaining articles 

            # ── Find first non-editor article to determine gap ──
            EDITOR_PREFIXES = [
                "editor's note", "editors note", "editors' note",
                "editor note", "from the editor", "letter from the editor",
                "editor's letter",
            ]

            def is_editor_article(article):
                title = (article.get("title") or "").lower().strip()
                return any(p in title for p in EDITOR_PREFIXES)

            first_real_article = next(
                (a for a in articles if not is_editor_article(a)),
                None
            )

            if first_real_article:
                first_article_file_page = first_real_article["page"] + page_offset
                gap_start = start_page + toc_page_scan_count   
                gap_end   = first_article_file_page - 1

                if gap_end >= gap_start:
                    print(f"\n\n  ── Gap scan: checking pages {gap_start}→{gap_end} for editor/intro ──\n\n")
                    gap_pages = gap_end - gap_start + 1

                    if not editor_section:
                        metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, issue_num,start_page=gap_start, MAX_PAGES=gap_pages)
                        if editor_section:
                            metadata = _deduplicate_editor_in_sections(metadata, editor_title, save_path=metadata_filepath)

                    if not intro_section_data:
                        metadata, intro_title, intro_section_data = find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page=gap_start, MAX_PAGES=gap_pages)
    
    if not isCalculated:
        print(f"\n⚠ No articles extracted from TOC. Falling back to sequential scan...")
        metadata = scan_articles(split_pages, page_offset, ocr_filepath, metadata_filepath, issue_key)  

        # ── Check for TOC if not already found ──
        if not has_toc(toc_pages) and toc_page_scan_count != 0:
            print(f"\n  Re-checking for TOC after scan...")
            toc_results_retry = check_toc(ocr_filepath, base_folder, split_pages, toc_page_scan_count, isStrict)
            toc_pages_retry   = get_toc_pages(toc_results_retry)

            if not isEnglish and toc_pages_retry:
                toc_pages_retry = filter_english_toc_pages(toc_pages_retry, ocr_filepath)

            if toc_pages_retry:
                print(f"  ✓ TOC found on retry: {toc_pages_retry}")
                metadata["TOC"][issue_key] = has_toc(toc_pages_retry)

                # ── Extract articles from English TOC and replace scan_articles results ──
                articles_retry = extract_toc_articles_entries_sequence(ocr_filepath, toc_pages_retry, base_folder)

                if articles_retry:
                    print(f"  ✓ Re-processing articles from English TOC — replacing scan_articles results")

                    # Clear existing scan_articles sections (keep only non-article sections)
                    STRUCTURAL_TYPES = {"titlepage", "notes", "intro", "contents", "comments"}
                    existing_sections = metadata.get("sections", {})
                    metadata["sections"] = {
                        k: v for k, v in existing_sections.items()
                        if v.get("type") in STRUCTURAL_TYPES
                    }
                    metadata["pages"] = []
                    save_json(metadata_filepath, metadata)

                    metadata = process_articles_toc(
                        articles_retry, page_offset, end_page,
                        ocr_filepath, metadata_filepath, issue_key, editor_section
                    )
                    print(f"  ✓ Articles replaced with English TOC results")
                else:
                    print(f"  ✗ No articles extracted from retry TOC — keeping scan_articles results")
                    save_json(metadata_filepath, metadata)

        # ── Gap scan: find first real article from saved sections ──
        metadata = load_json(metadata_filepath)   # ← reload to get latest state
        sections = metadata.get("sections", {}) if metadata else {}

        EDITOR_PREFIXES = [
            "editor's note", "editors note", "editors' note",
            "editor note", "from the editor", "letter from the editor",
            "editor's letter", "foreword", "preface",
        ]

        first_real_page = None
        for sec in sorted(sections.values(), key=lambda s: s.get("first_page", 9999)):
            sec_type  = sec.get("type", "")
            sec_title = (sec.get("title") or "").lower().strip()
            is_editor = any(p in sec_title for p in EDITOR_PREFIXES) or sec_type == "notes"
            if not is_editor and sec.get("first_page"):
                first_real_page = sec["first_page"]
                break

        if first_real_page:
            gap_start = start_page + toc_page_scan_count   
            gap_end   = first_real_page - 1

            if gap_end >= gap_start:
                print(f"\n\n  ── Gap scan: checking pages {gap_start}→{gap_end} for editor/intro ──\n\n") 
                gap_pages = gap_end - gap_start + 1

                if not editor_section:
                    metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, issue_num, start_page=gap_start, MAX_PAGES=gap_pages)
                    if editor_section:
                        metadata = _deduplicate_editor_in_sections(metadata, editor_title, save_path=metadata_filepath)

                if not intro_section_data:
                    metadata, intro_title, intro_section_data = find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page=gap_start, MAX_PAGES=gap_pages)


    # ----- END ----- 

    print(f"\nExtracted Metadata for {journal_name}\n") 
    # print(json.dumps(metadata, indent=4))  

    return metadata  


def _process_issue_with_toc(base_folder, split_pages, toc_pages, volume,
                             metadata_filepath, ocr_filepath, isEnglish=True,
                             isScanPages=True, prev_date=None):
    """
    Process a single issue when we already know its TOC page(s).
    
    isScanPages=True  → full scan (metadata, title page, editor page)
    isScanPages=False → skip heavy scans, reuse prev_date, just extract articles
    """
    issue_num    = split_pages["issue"]
    start_page   = split_pages["start_page"]
    end_page     = split_pages["end_page"]
    journal_name = os.path.basename(base_folder)
    set_journal(journal_name)

    page_offset = split_pages.get("page_offset")
    if page_offset is None:
        page_offset = get_page_offset_from_split(split_pages)
    print(f"  Page offset: {page_offset}")

    issue_key          = str(issue_num)
    editor_section     = None
    editor_title       = None        
    intro_section_data = None
    intro_title        = None        

    MAX_META_PAGES = max(page_offset, 1) 

    # if isScanPages:
        # ── Full scan: metadata, title page, editor page ──
    MAX_META_PAGES = max(page_offset, 1) 
    metadata = extract_metadata(ocr_filepath, metadata_filepath, MAX_META_PAGES, volume, issue_num, start_page)

    if(str(issue_num) == '1' or int(issue_num) == 1): 
        title    = metadata.get("title", "")
        metadata = find_title_page(start_page - 1, metadata_filepath, ocr_filepath, title, issue_num)

    metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, issue_num, start_page, MAX_META_PAGES)

    metadata, intro_title, intro_section_data = find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page, MAX_META_PAGES)
    # else:
    #     # ── Skip heavy scans — load existing metadata and reuse date ──
    #     print(f"  Skipping metadata/editor scan for Issue {issue_num} (isScanPages=False)")
    #     metadata = load_json(metadata_filepath)

    #     if metadata:
    #         # Add issue number to the issue list if not already there
    #         if "issue" not in metadata:
    #             metadata["issue"] = []
    #         if issue_key not in metadata["issue"]:
    #             metadata["issue"].append(issue_key)

    #         # Set date for this issue
    #         if "issue_date" not in metadata:
    #             metadata["issue_date"] = {}
    #         if prev_date:
    #             metadata["issue_date"][issue_key] = prev_date
    #             print(f"  Using date from previous issue: {prev_date}")

    #         # Save immediately
    #         with open(metadata_filepath, "w", encoding="utf-8") as f:
    #             json.dump(metadata, f, indent=4, ensure_ascii=False)

    # Store TOC pages in metadata
    if "TOC" not in metadata:
        metadata["TOC"] = {}
    metadata["TOC"][issue_key] = has_toc(toc_pages)

    with open(metadata_filepath, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)

    isCalculated = False

    # ── For non-English journals, prefer English TOC if available ──
    if not isEnglish and toc_pages:
        toc_pages = filter_english_toc_pages(toc_pages, ocr_filepath)

    print(f"  TOC found on page(s): {toc_pages}")
    articles = extract_toc_articles_entries_sequence(ocr_filepath, toc_pages, base_folder)
    print("  Extracted Articles from TOC:")
    # print(json.dumps(articles, indent=4))

    if articles:
        metadata = process_articles_toc(articles, page_offset, end_page, ocr_filepath, metadata_filepath, issue_key, editor_section)
        isCalculated = True

        # scanning remaining articles 

            # ── Find first non-editor article to determine gap ──
        EDITOR_PREFIXES = [
            "editor's note", "editors note", "editors' note",
            "editor note", "from the editor", "letter from the editor",
            "editor's letter",
        ]

        def is_editor_article(article):
            title = (article.get("title") or "").lower().strip()
            return any(p in title for p in EDITOR_PREFIXES)

        first_real_article = next(
            (a for a in articles if not is_editor_article(a)),
            None
        )

        if first_real_article:
            first_article_file_page = first_real_article["page"] + page_offset
            gap_start = start_page + MAX_META_PAGES
            gap_end   = first_article_file_page - 1

            if gap_end >= gap_start:
                print(f"\n\n  ── Gap scan: checking pages {gap_start}→{gap_end} for editor/intro ──\n\n")
                gap_pages = gap_end - gap_start + 1

                if not editor_section:
                    metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, issue_num,start_page=gap_start, MAX_PAGES=gap_pages)
                    if editor_section:
                        metadata = _deduplicate_editor_in_sections(metadata, editor_title, save_path=metadata_filepath)

                if not intro_section_data:
                    metadata, intro_title, intro_section_data = find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page=gap_start, MAX_PAGES=gap_pages)

    if not isCalculated:
        print(f"\n⚠ No articles extracted from TOC. Falling back to sequential scan...")
        metadata = scan_articles(split_pages, page_offset, ocr_filepath, metadata_filepath, issue_key)

        # ── Check for TOC if not already found ──
        if not has_toc(toc_pages):
            print(f"\n  Re-checking for TOC after scan...")
            toc_scan_count, isStrict = get_toc_page_scan_count(split_pages, base_folder)

            if toc_scan_count != 0:
                toc_results_retry = check_toc(ocr_filepath, base_folder, split_pages, toc_scan_count, isStrict)
                toc_pages_retry   = get_toc_pages(toc_results_retry)

                if not isEnglish and toc_pages_retry:
                    toc_pages_retry = filter_english_toc_pages(toc_pages_retry, ocr_filepath)

                if toc_pages_retry:
                    print(f"  ✓ TOC found on retry: {toc_pages_retry}")
                    metadata["TOC"][issue_key] = has_toc(toc_pages_retry)

                    articles_retry = extract_toc_articles_entries_sequence(ocr_filepath, toc_pages_retry, base_folder)

                    if articles_retry:
                        print(f"  ✓ Re-processing articles from English TOC — replacing scan_articles results")
                        STRUCTURAL_TYPES = {"titlepage", "notes", "intro", "contents", "comments"}
                        existing_sections = metadata.get("sections", {})
                        metadata["sections"] = {
                            k: v for k, v in existing_sections.items()
                            if v.get("type") in STRUCTURAL_TYPES
                        }
                        metadata["pages"] = []
                        save_json(metadata_filepath, metadata)

                        metadata = process_articles_toc(
                            articles_retry, page_offset, end_page,
                            ocr_filepath, metadata_filepath, issue_key, editor_section
                        )
                        print(f"  ✓ Articles replaced with English TOC results")
                    else:
                        print(f"  ✗ No articles extracted from retry TOC — keeping scan_articles results")
                        save_json(metadata_filepath, metadata)

        # ── Gap scan: find first real article from saved sections ──
        metadata = load_json(metadata_filepath)   # ← reload to get latest state
        sections = metadata.get("sections", {}) if metadata else {}

        EDITOR_PREFIXES = [
            "editor's note", "editors note", "editors' note",
            "editor note", "from the editor", "letter from the editor",
            "editor's letter", "foreword", "preface",
        ]

        first_real_page = None
        for sec in sorted(sections.values(), key=lambda s: s.get("first_page", 9999)):
            sec_type  = sec.get("type", "")
            sec_title = (sec.get("title") or "").lower().strip()
            is_editor = any(p in sec_title for p in EDITOR_PREFIXES) or sec_type == "notes"
            if not is_editor and sec.get("first_page"):
                first_real_page = sec["first_page"]
                break

        if first_real_page:
            gap_start = start_page + MAX_META_PAGES
            gap_end   = first_real_page - 1

            if gap_end >= gap_start:
                print(f"\n\n  ── Gap scan: checking pages {gap_start}→{gap_end} for editor/intro ──\n\n") 
                gap_pages = gap_end - gap_start + 1

                if not editor_section:
                    metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, issue_num, start_page=gap_start, MAX_PAGES=gap_pages)
                    if editor_section:
                        metadata = _deduplicate_editor_in_sections(metadata, editor_title, save_path=metadata_filepath)

                if not intro_section_data:
                    metadata, intro_title, intro_section_data = find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page=gap_start, MAX_PAGES=gap_pages)

    print(f"\nExtracted Metadata for {journal_name}\n")
    return metadata


def _build_splits_from_toc(toc_results, issue_list, split_pages):
    issue_toc_starts = []
    for iss in issue_list:
        pages = toc_results.get(str(iss), [])
        if pages:
            issue_toc_starts.append((str(iss), min(pages)))

    issue_toc_starts.sort(key=lambda x: x[1])

    new_splits = []
    for idx, (iss_key, toc_start) in enumerate(issue_toc_starts):
        start = split_pages["start_page"] if idx == 0 else toc_start

        if idx + 1 < len(issue_toc_starts):
            # End = one page before next issue's TOC start
            end = issue_toc_starts[idx + 1][1] - 1
        else:
            end = split_pages["end_page"]

        new_splits.append({
            "issue":             iss_key,
            "start_page":        start,
            "start_page_native": str(start) if idx > 0 else split_pages["start_page_native"],
            "end_page":          split_pages["end_page"],          # ← always full doc end
            "end_page_native":   split_pages["end_page_native"],   # ← always full doc end
            "page_offset":       split_pages.get("page_offset", 0),
        })

    print(f"\n  Inferred splits from TOC positions:")
    for s in new_splits:
        print(f"    Issue {s['issue']}: pages {s['start_page']} → {s['end_page']}")

    return new_splits


def ocr_pipeline_articles_metadata_no_split(base_folder, split_pages, issue, volume, metadata_filepath, ocr_filepath, isEnglish = True):

    print(f"OCR pipeline Articles Metadata NO SPLIT --- Received base_folder: {base_folder}")

    journal_name = os.path.basename(base_folder)
    set_journal(journal_name)

    page_offset = get_page_offset_from_split(split_pages)
    print(f"\nEstimated page offset: {page_offset}")
    split_pages["page_offset"] = page_offset

    toc_page_scan_count, isStrict = get_toc_page_scan_count(split_pages, base_folder)

    toc_results = {}

    if toc_page_scan_count != 0:
        print(f"\nTOC page scan count: {toc_page_scan_count}")
        toc_results = check_toc_split_pages(ocr_filepath, issue, base_folder, split_pages, toc_page_scan_count, isStrict)
        print(json.dumps(toc_results, indent=4))

    missing_issues = [iss for iss, pages in toc_results.items() if not pages]
    all_toc_found  = len(missing_issues) == 0 and len(toc_results) > 0

    # ── Case 1: TOC found for ALL issues ──
    # Infer boundary from TOC page positions — no binary search needed
    if all_toc_found:
        print(f"   TOC found for all issues — inferring boundary from TOC pages")
        new_split_Pages = _build_splits_from_toc(toc_results, issue, split_pages)

    # ── Case 2: Some issues missing TOC — use binary search ──
    else:
        if missing_issues:
            print(f"   No TOC found for issues: {missing_issues}")
        new_split_Pages = _fallback_find_boundary_and_process(base_folder, split_pages, issue, volume, metadata_filepath, ocr_filepath)

    if not new_split_Pages:
        print("  ✗ Could not determine splits — aborting")
        return None

    # ── Process each issue ──
    metadata     = None
    prev_date    = None

    for sp in new_split_Pages:
        iss_key             = str(sp["issue"])
        toc_pages_for_issue = toc_results.get(iss_key, [])
        is_first_issue      = (iss_key == str(issue[0]))

        if toc_pages_for_issue:
            print(f"\n  ✓ Processing Issue {iss_key} with TOC pages: {toc_pages_for_issue}")
            # isScanPages=True for first issue (need metadata/editor scan)
            # isScanPages=False for subsequent issues (reuse date, skip heavy scans)
            isScanPages = is_first_issue
            metadata = _process_issue_with_toc(
                base_folder, sp, toc_pages_for_issue, volume,
                metadata_filepath, ocr_filepath, isEnglish,
                isScanPages=isScanPages,
                prev_date=prev_date
            )
        else:
            print(f"\n  ⚠ No TOC for Issue {iss_key} — using ocr_pipeline_articles_metadata")
            metadata = ocr_pipeline_articles_metadata(base_folder, sp, volume, metadata_filepath, ocr_filepath, isEnglish)

        # Carry date forward to next issue
        if metadata:
            issue_date_map = metadata.get("issue_date", {})
            date_val = issue_date_map.get(iss_key) or metadata.get("date")
            if date_val:
                prev_date = date_val

        update_title_from_structure(base_folder, metadata_filepath)

    print(f"\nExtracted Metadata for {journal_name}\n")
    return metadata


def find_issue_boundary(ocr_filepath, split_Pages, total_pages):
    """
    Binary search to find the exact page where Issue 2 starts.
    
    Returns: page_id of first page of Issue 2, or None if not found.
    """

    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    def get_issue_for_page(page_id):
        """Check a page and a few neighbors to find an issue number."""
        # Try the page itself, then +1, -1, +2, -2
        candidates = [page_id, page_id+1, page_id-1, page_id+2, page_id-2]
        for pid in candidates:
            idx = pid - 1
            if idx < 0 or idx >= len(entries):
                continue
            entry     = entries[idx]
            ocr_text  = entry.get("ocrText", "")
            file_path = entry.get("filePath", "")

            if not ocr_text:
                ocr_text = extract_text(file_path, preprocess=True)
                if not ocr_text.strip():
                    continue

            print(f"  [boundary search] Checking page {pid}...")
            result, raw = extract_page_issue_number(ocr_text, image_path=file_path)
            issue = result.get("issue")
            print(f"  [boundary search] Page {pid} → Issue {issue}  (raw: {raw})")

            if issue is not None:
                return issue

        return None

    lo = 1
    hi = total_pages
    boundary = None

    # Verify Issue 1 starts at page 1 and Issue 2 exists somewhere
    issue_at_lo = get_issue_for_page(lo)
    issue_at_hi = get_issue_for_page(hi)

    if issue_at_lo == issue_at_hi:
        print(f"  ⚠ Both ends return same issue ({issue_at_lo}) — cannot find boundary")
        return None

    print(f"  Binary search: page {lo}=Issue{issue_at_lo}, page {hi}=Issue{issue_at_hi}")

    # Instead of comparing to issue_at_lo, hardcode: anything != 1 means we're past the boundary
    issue_at_lo = 1  # assume issue 1 starts at page 1

    while lo + 1 < hi:
        mid = (lo + hi) // 2
        issue_at_mid = get_issue_for_page(mid)

        # Treat null as "still in issue 1 territory" — keep searching right
        if issue_at_mid is None or issue_at_mid == 1:
            lo = mid
        else:
            hi = mid
            boundary = mid

    print(f"  ✓ Issue boundary found at page {boundary}")
    return boundary


def _fallback_find_boundary_and_process(base_folder, split_pages, issue_list, page_offset, metadata_filepath, ocr_filepath):
    """
    Uses binary search to find where Issue 2 starts.
    Returns new_split_Pages list — does NOT process them (caller decides).
    """
    print("\n  Finding issue boundary via binary search...")

    total_pages = split_pages["end_page"]
    boundary    = find_issue_boundary(ocr_filepath, split_pages, total_pages)

    if boundary is None:
        print("  ✗ Could not find issue boundary")
        # Return the full range as a single split
        return [split_pages]

    # Build per-issue splits
    new_split_Pages = []
    for idx, issue_num in enumerate(issue_list):
        if idx == 0:
            new_sp = {
                "issue":             issue_num,
                "start_page":        split_pages["start_page"],
                "start_page_native": split_pages["start_page_native"],
                "end_page":          boundary - 1,
                "end_page_native":   str(boundary - 1),
                "page_offset":       page_offset,
            }
        else:
            new_sp = {
                "issue":             issue_num,
                "start_page":        boundary,
                "start_page_native": str(boundary),
                "end_page":          split_pages["end_page"],
                "end_page_native":   split_pages["end_page_native"],
            }
        new_split_Pages.append(new_sp)

    print(f"\n  Found boundary at page {boundary}. New splits:")
    for s in new_split_Pages:
        print(f"    Issue {s['issue']}: pages {s['start_page']} → {s['end_page']}")

    return new_split_Pages

def check_is_english(ocr_filepath, start_page=1, max_pages=5):
    """
    Scans up to max_pages to determine if journal is in English.
    Returns True if majority of scanned pages are English.
    """
    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    start_index = max(0, start_page - 1)
    english_count = 0
    scanned = 0

    for i in range(start_index, min(start_index + max_pages, len(entries))):
        entry     = entries[i]
        ocr_text  = entry.get("ocrText", "")
        img_path  = entry.get("filePath")
        file_name = entry.get("fileName", "")

        if not ocr_text:
            ocr_text = extract_text(img_path, preprocess=True) if img_path else ""
            if ocr_text.strip():
                entry["ocrText"] = ocr_text
            else:
                continue

        is_english, raw = is_english_journal(ocr_text, image_path=img_path)
        print(f"  Page {i + 1} ({file_name}) — isEnglish: {is_english} | raw: {raw.strip()}")

        if is_english:
            english_count += 1
        scanned += 1

    save_json(ocr_filepath, ocr_data)

    if scanned == 0:
        print("  Could not determine language — defaulting to English")
        return True

    is_english_journal_result = (english_count / scanned) >= 0.5
    print(f"  Language check: {english_count}/{scanned} pages English → isEnglish={is_english_journal_result}")
    return is_english_journal_result

def check_all_journals_language(input_folder="../Input", max_pages=3):
    """
    Loops through all journal folders in input_folder,
    runs check_is_english on each, and prints a summary.
    """
    if not os.path.exists(input_folder):
        print(f"Input folder not found: {input_folder}")
        return

    journal_folders = [
        f for f in os.listdir(input_folder)
        if os.path.isdir(os.path.join(input_folder, f))
    ]
    journal_folders.sort()

    print(f"\nFound {len(journal_folders)} journal(s) in {input_folder}\n")

    results = {}

    for journal_name in journal_folders:
        base_folder = os.path.join(input_folder, journal_name)
        print(f"\n{'='*50}")
        print(f"Checking: {journal_name}")
        print(f"{'='*50}")

        try:
            ocr_filepath, _ = initiate_temp_files(base_folder)
            isEnglish = check_is_english(ocr_filepath, start_page=1, max_pages=max_pages)
            results[journal_name] = isEnglish
        except Exception as e:
            print(f"  ✗ Error: {e}")
            results[journal_name] = None

    # ── Summary ──
    print(f"\n\n{'='*50}")
    print(f"LANGUAGE CHECK SUMMARY")
    print(f"{'='*50}")
    print(f"{'Journal':<40} {'English'}")
    print(f"{'-'*50}")
    for journal, is_eng in results.items():
        status = "✓ YES" if is_eng else ("✗ NO" if is_eng is False else "? ERROR")
        print(f"{journal:<40} {status}")

    english_count     = sum(1 for v in results.values() if v is True)
    non_english_count = sum(1 for v in results.values() if v is False)
    error_count       = sum(1 for v in results.values() if v is None)

    print(f"\n  Total: {len(results)} | English: {english_count} | Non-English: {non_english_count} | Errors: {error_count}")

    return results


def ocr_pipeline_entry_point(base_folder, Issue = [], volume=None):  

    start = time.time()
    journal_name = os.path.basename(base_folder) 


    print("Reseting tokens to 0")
    llm.in_tokens = 0
    llm.out_tokens = 0
    llm.llm_calls = 0
    llm.llm_calls_fails = 0

    print(f"\nStarting OCR pipeline for: {base_folder}, with Issue: {Issue}") 

    split_Pages, isDuplicate = SplitIssueCount(Issue, base_folder); 

    print(f"Split issues:\n{json.dumps(split_Pages, indent=2)}") 

    # Initialize temp files and get their paths: 
    ocr_filepath, metadata_filepath = initiate_temp_files(base_folder)

    print(f"\n\nChecking Language:\n")
    isEnglish = check_is_english(ocr_filepath, start_page=split_Pages[0]["start_page"], max_pages=3) 
    print(f"Is English: {isEnglish} \n\n")


    if(isDuplicate):
        print("\n\n\nDuplicate boundrioes detected\n\n\n")
        metadata = ocr_pipeline_articles_metadata_no_split(base_folder, split_Pages[0], Issue, volume, metadata_filepath, ocr_filepath, isEnglish)
    else:     
        print("\n\n\nIdeal Pipeline: No duplicate boundaries detected, processing each issue split separately\n\n\n")
        for split_page in split_Pages:
            metadata = ocr_pipeline_articles_metadata(base_folder, split_page, volume, metadata_filepath, ocr_filepath, isEnglish)   

    # ── Update title from structure.yml after all issues processed ── 
    update_title_from_structure(base_folder, metadata_filepath) 
    
    elapsed = round(time.time() - start, 2) 
    hours = int(elapsed // 3600)
    mins  = int((elapsed % 3600) // 60)
    secs  = int(elapsed % 60) 
    print(f"  OCR completed for {journal_name} in {elapsed} i.e. {hours:02d}:{mins:02d}:{secs:02d}") 

    # Save to persistent output folder:
    output_filepath = save_metadata_to_output(metadata_filepath, base_folder) 

    # ── Save logs ──
    log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    journal_name = os.path.basename(base_folder)
    save_logs(log_dir, journal_name)


    # Store Token Data
    # print(f"\n\n\nToken Usage: {llm.llm_in_tokens  + llm.llm_out_tokens } --- In Token: {llm.llm_in_tokens } --- Out Token: {llm.llm_out_tokens} --- LLM Calls: {llm.llm_calls}\n\n\n") 
    filepath = save_token_usage(base_folder) 

    return filepath



def save_token_usage(base_folder):
    """
    Saves LLM token usage statistics to a 'tokens' folder.
    The filename will be the name of the base_folder (journal_name).
    """
    # 1. Define the tokens directory path (next to where the script is located)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    tokens_dir = os.path.join(base_dir, "tokens")

    # 2. Create the directory if it doesn't exist
    os.makedirs(tokens_dir, exist_ok=True)

    # 3. Extract the folder name to use as the file name
    journal_name = os.path.basename(os.path.normpath(base_folder))
    filepath = os.path.join(tokens_dir, f"{journal_name}.json")

    # 4. Prepare the JSON payload
    data = {
        "journal": journal_name,
        "accuracy": 0.0,
        "accuracy_sections": 0.0,
        "matched_sections": 0,
        "gt_sections": 0,
        "generated_sections": 0,
        "execution_time": 0, 
        "tokens_llm": {
            "llm_in_tokens": llm.llm_in_tokens,
            "llm_out_tokens": llm.llm_out_tokens,
            "llm_total_tokens": llm.llm_in_tokens + llm.llm_out_tokens,
            "llm_calls": llm.llm_calls,
            "llm_calls_fails": llm.llm_calls_fails,
        },
        "tokens_ocr": {
            "ocr_in_tokens": ocr.ocr_in_tokens,
            "ocr_out_tokens": ocr.ocr_out_tokens,
            "ocr_total_tokens": ocr.ocr_in_tokens + ocr.ocr_out_tokens,
            "ocr_calls": ocr.ocr_calls,
            "ocr_calls_fails": ocr.ocr_calls_fails,
        }
    }

    # 5. Write the data to the file
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        print(f"  Token usage saved to: {filepath}")
    except Exception as e:
        print(f"  Failed to save token usage: {e}")

    return filepath


def run_all_journals(data_folder="Input"):
    """
    Scans the Input folder and runs the OCR pipeline for each journal folder.
    """
    if not os.path.exists(data_folder):
        print(f"Input folder not found: {data_folder}")
        return

    folders = sorted([
        f for f in os.listdir(data_folder)
        if os.path.isdir(os.path.join(data_folder, f))
    ])

    print(f"\nFound {len(folders)} journal(s) in '{data_folder}/':")
    for i, folder in enumerate(folders, 1):
        print(f"  {i}. {folder}")

    results = {}
    timing_data = []
    total_start = time.time()

    for i, folder in enumerate(folders, 1):
        base_folder = os.path.join(data_folder, folder)
        print(f"\n{'='*60}")
        print(f"[{i}/{len(folders)}] Processing: {folder}")
        print(f"{'='*60}")

        start = time.time()

        try:
            metadata, output_filepath = run_ocr_pipeline(base_folder)
            elapsed = round(time.time() - start, 2)
            results[folder] = {"status": "success", "metadata": metadata, "output": output_filepath}
            timing_data.append({"journalName": folder, "time_s": elapsed, "status": "success"})
            print(f"  Time: {elapsed}s")
        except Exception as e:
            elapsed = round(time.time() - start, 2)
            print(f"Error processing {folder}: {e}")
            results[folder] = {"status": "error", "error": str(e)}
            timing_data.append({"journalName": folder, "time_s": elapsed, "status": "error", "error": str(e)})

    total_elapsed = round(time.time() - total_start, 2)

    # Save timing data to output/
    timing_report = {
        "total_journals": len(folders),
        "total_time_s": total_elapsed,
        "journals": timing_data
    }

    project_root = os.path.dirname(os.path.abspath(__file__))
    output_dir = os.path.join(project_root, "output")
    os.makedirs(output_dir, exist_ok=True)

    from datetime import datetime
    datetime_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    timing_filepath = os.path.join(output_dir, f"timing_{datetime_str}.json")

    with open(timing_filepath, "w", encoding="utf-8") as f:
        json.dump(timing_report, f, indent=4, ensure_ascii=False)

    print(f"\nTiming report saved to: {timing_filepath}")

    # Final summary
    print(f"\n{'='*60}")
    print(f"BATCH SUMMARY")
    print(f"{'='*60}")
    success = sum(1 for r in results.values() if r["status"] == "success")
    print(f"  Total: {len(results)} | Success: {success} | Failed: {len(results) - success}")
    print(f"  Total time: {total_elapsed}s")

    for entry in timing_data:
        status = "✓" if entry["status"] == "success" else "✗"
        print(f"  {status} {entry['journalName']} — {entry['time_s']}s")

    return results


# from source.llm import extract_toc_page, extract_toc_page_strict


# ocr_p1 = "In This Issue:\n\nINTERNATIONAL LEGAL MECHANISMS TO ACHIEVE ENVIRONMENTAL\nJUSTICE AND ECOSYSTEM BALANCE IN THE GLOBAL SOUTH\n\n2 | Eprrors Note\nby Rebecca Yant and Max Kobernick\n\n4 | BEYOND BorDERS: SOCIOENVIRONMENTAL DISASTERS AND TRANSNATIONAL LITIGATION\nby Helena C. Refosco and Lutiana Valadares\n\n17. | Tue Biccest Carcu: How THE UNFCCC Loss AND DAMAGE MECHANISM AND\nIUU Data SHARING CAN Support PACIFIC ISLANDS AND THEIR TUNA\nby Chloe Wallace (Nguyen)\n\nhttps://www.american.edu/wel/impact/initiatives-programs/environment/\n\n"

# img_path1 = "/Users/anutej/Code/Git/Integrated-Hein/LLM/0001.png"

# ocr_p2 = "BORROWED ROBES: COMPARATIVE INSIGHTS\nON SUA SPONTE AUTHORITY AND AFFIRMATIVE\nDEFENSES\n\nCesare Cavallini*\n\nAbstract\n\nAffirmative defenses are usually the responsibility of litigants; however, U.S. courts increasingly address them sua sponte under the “Gorilla Rule,” stepping in when issues are so obvious that they are overlooked. If unchecked, such interventions risk turning judges into de facto lawmakers, moving away from their neutral role, while appellate guidance offers mixed signals that can leave lower courts uncertain. Lessons from continental civil-law systems, where proactive judicial involvement is common but carefully limited, show a clear way forward: courts can fill procedural and substantive gaps decisively without overstepping their bounds. This approach corrects procedural stagnation and safeguards party autonomy. This Article argues that adopting structured sua sponte authority in some cases can be crucial for raising affirmative defenses, rather than merely optional. When properly calibrated, judicial initiative transforms perceived overreach into a principled tool, enabling courts to address essential issues parties fail to raise, uphold fairness, and deliver justice efficiently—all while respecting the adversarial process and constitutional limits.\n\nCONTENTS\n\nINTRODUCTION ............................................................................. 220\nI. SUA SPONTE JUDICIAL POWER IN THE U.S. (APPELLATE) COURTS: THE INTRICATE LANDSCAPE ..................................................... 224\nA. WAIVER, FORFEITURE, AND PLAIN ERROR. PREMISE ON THE JUDICIAL INITIATIVE IN AFFIRMATIVE DEFENSES. ..................... 224\nB. THE “GORILLA RULE” AND THE UNQUESTIONED SUA SPONTE RELIEF FROM JURISDICTIONAL ISSUES. ........................................ 226\nC. STATUTE OF LIMITATIONS AND QUALIFIED IMMUNITY ............. 228\nD. RES JUDICATA AND ISSUE PRECLUSION ..................................... 236\nII. FINDING THE SUA SPONTE POWER GUIDELINES ....................... 237\nA. THE COURTS’ TOO-DISCRETIONARY POWERS IN ACTING SUA SPONTE: WHAT ABOUT AFFIRMATIVE DEFENSES? ..................... 238\nB. RAISING OR DECIDING ISSUES SUA SPONTE BY COURTS? ...... 242\n\n219"

# img_path2 = "/Users/anutej/Code/Git/Integrated-Hein/LLM/0219.png"


# def Is_This_TOC_HARD_Check():


#     print("Scanning SDLP Page: Need to Return YES") 
#     llm_result = extract_toc_page_strict(ocr_p1, image_path=img_path1)    
#     print(f'SDLP Response: {llm_result}')



#     print("Scanning BRAN Page: Need to Return YES") 
#     llm_result_2 = extract_toc_page_strict(ocr_p2, image_path=img_path2)    
#     print(f'BRAN Response: {llm_result_2}') 


if __name__ == "__main__":
    check_all_journals_language()

# if __name__ == "__main__": 

#     parser = argparse.ArgumentParser(description="JournalIndexing OCR Pipeline")
#     parser.add_argument(
#         "journal",
#         nargs="?",
#         default="all",
#         help='Journal folder name or path (e.g. "ajil0120no1") or "all" to run all'
#     )
#     parser.add_argument(
#         "--issue",
#         nargs="+",
#         default=None,
#         help='Issue number(s) e.g. --issue 1 or --issue 1 2 3'
#     )
#     parser.add_argument(
#         "--volume",
#         default=None,
#         help='Volume number e.g. --volume 71'
#     )

#     args = parser.parse_args()

#     if args.journal == "all":
#         run_all_journals("../Input") 
#     else:
#         journal_path = args.journal.rstrip("/")
#         if not os.path.exists(os.path.join(journal_path, "png")):
#             journal_path = os.path.join("../Input", os.path.basename(journal_path))

#         issue_list = [int(i) for i in args.issue] if args.issue else [1]
#         volume = int(args.volume) if args.volume else None 

#         print(f"  Running with issues: {issue_list}") 
#         print(f"  Running with volume: {volume}") 

#     ocr_pipeline_entry_point(journal_path, Issue=issue_list, volume=volume) 


# python3 ocr_pipeline.py ../Input/anuaiclaw --issue 4
# python3 ocr_pipeline.py ../Input/ambank --issue 2 3
# python3 ocr_pipeline.py ../Input/ajil0120no1 --issue 1 2 3 4