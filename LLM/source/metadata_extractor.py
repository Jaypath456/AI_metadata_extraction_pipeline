import os
import json
import string
import re
from thefuzz import fuzz

from .ocr import extract_text 
from .llm import extract_metadata_fields, is_title_page, is_editor_page, is_introduction_page
from .verifier.verify_volume import verify_volume
from .verifier.verify_date import verify_date
from .verifier.verify_title import verify_title
from .verifier.verify_issue import verify_issue
from .verifier.verify_issn import verify_issn
from .verifier.verify_eissn import verify_eissn

# Field descriptions passed to the LLM (only pending ones are sent)
# FIELD_DESCRIPTIONS = {
#     "volume": 'The volume number (e.g. "89")',
#     "date": 'The publication date (e.g. "January 2026")',
#     "title": 'The full journal title (e.g. "The Modern Law Review")',
#     "issue_number": 'The issue number (e.g. "1")',
#     "issn": 'The print ISSN (e.g. "0002-9300")',
#     "eissn": 'The electronic E-ISSN (e.g. "2161-7953")',
# }

# FIELD_DESCRIPTIONS = {
#     "volume": 'The volume number (e.g. "89")',
#     "date": 'The publication date (e.g. "January 2026")',
#     "title": 'The full journal title (e.g. "The Modern Law Review")', 
#     "issue": 'The issue number (e.g. "1")' 
# }

# FIELD_DESCRIPTIONS = {
#     "volume": 'The volume number (e.g. "89"). May appear as "VOLUME 143"',
#     "date":   'The publication date (e.g. "January 2026")',
#     "title":  'The full journal title (e.g. "The Modern Law Review")',
#     # "issue":  'The issue number (e.g. "1"). May appear as "NUMBER 1" or "No. 1" or "Issue 1"',
#     "issue":  'The issue number (e.g. "1"). May appear as "NUMBER 1", "No. 1", "Issue 1", or as a Roman numeral like "ISSUE I" or "ISSUE II". Extract only the number or roman numeral, not the word "ISSUE"',
# }

# Issue and Volume are been given by the client 
FIELD_DESCRIPTIONS_NEW = {
    "title":  'The full journal title (e.g. "The Modern Law Review")',
    "date":   'The publication date (e.g. "January 2026")',
}

# Verifier for each field
FIELD_VERIFIERS = {
    "volume": verify_volume,
    "date": verify_date,
    "title": verify_title,
    "issue": verify_issue,
    "issn": verify_issn,
    "eissn": verify_eissn,
}


def load_json(filepath):
    """Load and return a JSON file."""
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f) 


def save_json(filepath, data):
    """Save data to a JSON file."""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)


def extract_metadata(ocr_filepath, metadata_filepath, MAX_PAGES=10, volume=None, Issue=None, start_page=None):
    """
    Iterates through pages in ocrData JSON, extracts metadata fields
    via a single LLM call per page (only requesting pending fields),
    verifies them, and updates the metadata JSON.

    Stops when all required fields are verified or MAX_PAGES is reached.

    Args:
        ocr_filepath: Path to ocrData_{journalName}_{dateTime}.json
        metadata_filepath: Path to metadata_{journalName}.json

    Returns:
        dict: The updated metadata.
    """

    ocr_data = load_json(ocr_filepath)
    metadata = load_json(metadata_filepath)
    entries = ocr_data.get("entries", [])

    # Track which fields have been successfully verified
    verified_fields = {}
    # pending_fields = set(FIELD_DESCRIPTIONS.keys()) 
    pending_fields = set(FIELD_DESCRIPTIONS_NEW.keys()) 

    # Limit total pages to scan to avoid long runtimes, as currently this is development code and we want quick iterations.
    # total_pages = min(len(entries), MAX_PAGES) 
    # Determine start index — if start_page provided, find that entry
    start_index = 0
    if start_page is not None:
        # start_page is 1-based page id, entries are 0-indexed
        start_index = max(0, start_page - 1) 
        print(f"  Starting metadata scan from page {start_page} (entry index {start_index})")

    total_pages = MAX_PAGES

    print(f"\n{'='*60}")
    print(f"Metadata Extraction - {ocr_data.get('journalName', 'Unknown')}")
    print(f"Pages available: {len(entries)} | Scanning from: {start_index + 1} | Will scan up to: {MAX_PAGES} pages")
    print(f"Fields to extract: {', '.join(pending_fields)}")
    print(f"{'='*60}\n") 

    for i, entry in enumerate(entries[start_index: start_index + MAX_PAGES]):

        # Stop if all fields are verified
        if not pending_fields:
            print(f"\nAll required fields verified! Stopped at page {i}.") 
            break

        file_path = entry.get("filePath", "")
        file_name = entry.get("fileName", "")

        print(f"\n--- Page {i + 1}/{total_pages} ({file_name}) ---")
        print(f"    Remaining fields: {', '.join(pending_fields)}")

        # Get OCR text for this page
        ocr_text = entry.get("ocrText", "")

        # If ocrText is empty, run OCR on the image
        if not ocr_text:
            print(f"    Running OCR on {file_name}...")
            ocr_text = extract_text(file_path, preprocess=True)

            if not ocr_text.strip():
                print(f"    OCR returned empty text. Skipping page.")
                continue

            # Update ocrText in the entry for future use
            entry["ocrText"] = ocr_text

        # Build pending fields dict with only what we still need
        pending_descriptions = {
            key: FIELD_DESCRIPTIONS_NEW[key] for key in pending_fields 
        }

        # Single LLM call for all pending fields
        print(f"    Calling LLM for: {', '.join(pending_fields)}...")
        result, raw_response = extract_metadata_fields(ocr_text, pending_descriptions, image_path=file_path)
        print(f"    LLM raw: {raw_response}") 

        # Verify each returned field
        fields_to_remove = []

        for field_name in list(pending_fields):
            value = result.get(field_name)
            verifier = FIELD_VERIFIERS[field_name]
            is_valid, reason = verifier(value) 

            if is_valid:
                # # Convert roman numerals to digits for issue field
                # if field_name == "issue":
                #     ROMAN_TO_INT = {
                #         "I": "1", "II": "2", "III": "3", "IV": "4", "V": "5",
                #         "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10",
                #         "XI": "11", "XII": "12"
                #     }
                #     value = ROMAN_TO_INT.get(str(value).strip().upper(), value)

                verified_fields[field_name] = value 
                fields_to_remove.append(field_name) 
                print(f"    OK {field_name} = \"{value}\" ({reason})")
            else:
                print(f"    NO {field_name}: {reason}") 

        # Remove verified fields from pending set
        for field_name in fields_to_remove:
            pending_fields.discard(field_name)

    # Update metadata JSON with verified fields
    for field_name, value in verified_fields.items():
        if field_name == "date":
            issue_key = str(Issue) if Issue is not None else "-1"
            normalized_value = re.sub(r',\s*(\d{4})$', r' \1', str(value).strip())
            metadata["issue_date"][issue_key] = normalized_value
        # elif field_name == "issue":
        #     # Store as list — append if not already present
        #     if not isinstance(metadata["issue"], list):
        #         metadata["issue"] = []
        #     issue_str = str(value)
        #     if issue_str not in metadata["issue"]:
        #         metadata["issue"].append(issue_str)
        else:
            metadata[field_name] = value

    if volume is not None:
        metadata['volume'] = volume

    if Issue is not None:
        issue_str = str(Issue)
        if not isinstance(metadata["issue"], list):
            metadata["issue"] = []
        if issue_str not in metadata["issue"]:
            metadata["issue"].append(issue_str)

    save_json(metadata_filepath, metadata)

    # Also save updated ocrData (with ocrText filled in for scanned pages)
    save_json(ocr_filepath, ocr_data)

    # Summary
    print(f"\n{'='*60}")
    print(f"EXTRACTION SUMMARY")
    print(f"{'='*60}")
    print(f"  Verified: {len(verified_fields)}/{len(FIELD_DESCRIPTIONS_NEW)}")

    for field_name in FIELD_DESCRIPTIONS_NEW:
        if field_name in verified_fields:
            print(f"    OK {field_name}: \"{verified_fields[field_name]}\"")
        else:
            print(f"    NO {field_name}: NOT FOUND")

    if pending_fields:
        print(f"\n  WARN Missing after {total_pages} pages: {', '.join(pending_fields)}")

    print(f"\n  Metadata saved to: {metadata_filepath}")
    print(f"{'='*60}\n")

    return metadata


def find_title_page(pageToFind, metadata_filepath, ocr_filepath, title, issue_num):

    metadata = load_json(metadata_filepath)

    ocr_data = load_json(ocr_filepath)

    entries  = ocr_data.get("entries", [])

    entry    = entries[pageToFind]
    ocr_text = entries[pageToFind].get("ocrText", "") 
    img_path = entries[pageToFind].get("filePath") 

    print(f"\nFinding Title Page on {pageToFind + 1}") 

    if not ocr_text:
        print(f"    No OCR text. Running OCR on {entry.get('fileName', '')}...")
        ocr_text = extract_text(img_path, preprocess=True) if img_path else ""

        if ocr_text.strip():
            entry["ocrText"] = ocr_text
            save_json(ocr_filepath, ocr_data)
        else:
            print(f"    OCR returned empty.")

    titlePage, raw = is_title_page(ocr_text, title, image_path=img_path if img_path else None)   

    print(f"Title page on {pageToFind + 1}: {titlePage} --- Raw: {raw}\n")  

    if(titlePage): 

        if "sections" not in metadata:
            metadata["sections"] = {}

        section = {
            "description": "Title Page", 
            "first_page": pageToFind + 1, 
            "last_page": pageToFind + 1,
            "id": pageToFind + 1, 
            "type": "titlepage", 
            "issue": issue_num
        }

        section_key = str(len(metadata["sections"]) + 1)

        # Add the section to metadata
        metadata["sections"][section_key] = section

        # Save the updated metadata
        save_json(metadata_filepath, metadata)

        # print(f"  Title Page found at page {pageToFind + 1}")
        # save_json(ocr_filepath, ocr_data)

    return metadata 


def _clean_editor_title(raw_title):
    prefixes = [
        "editor's note:", "editors note:", "editor note:",
        "note from the editor:", "from the editor:",
        "letter from the editor:", "editor's letter:",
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


def find_editor_page(metadata_filepath, ocr_filepath, issue_num, start_page=1, MAX_PAGES=10):
    """
    Iterates through pages to find the editor's note/letter page.
    Stops when found or MAX_PAGES is reached.

    Args:
        metadata_filepath: Path to metadata JSON file
        ocr_filepath: Path to OCR data JSON file
        MAX_PAGES: Maximum pages to scan
        start_page: Page number to start scanning from (1-based)

    Returns:
        tuple: (metadata dict, editor_title or None)
    """

    metadata = load_json(metadata_filepath)
    ocr_data = load_json(ocr_filepath)
    entries = ocr_data.get("entries", [])

    start_index = max(0, start_page - 1)

    print(f"\n{'='*60}")
    print(f"Editor Page Search")
    print(f"Pages available: {len(entries)} | Starting from: {start_page} | Max pages: {MAX_PAGES}")
    print(f"{'='*60}\n")

    editor_title = None
    editor_section_data = None

    for i in range(start_index, min(start_index + MAX_PAGES, len(entries))):
        entry = entries[i]
        page_num = i + 1

        ocr_text = entry.get("ocrText", "")
        img_path = entry.get("filePath")
        file_name = entry.get("fileName", "")

        print(f"--- Page {page_num} ({file_name}) ---")

        if not ocr_text:
            print(f"    No OCR text. Running OCR on {file_name}...")
            ocr_text = extract_text(img_path, preprocess=True) if img_path else ""

            if not ocr_text.strip():
                print(f"    OCR returned empty. Skipping.")
                continue

            entry["ocrText"] = ocr_text

        result, raw = is_editor_page(ocr_text, image_path=img_path if img_path else None)

        print(f"    isEditorPage: {result.get('isEditorPage')} | title: {result.get('title')}")

        if result.get("isEditorPage"):
            editor_title = result.get("title") or "Editor's Note"

            print(f"Before Clean Editor: {editor_title} --- raw: {raw}") 

            title, matched_prefix = _clean_editor_title(editor_title)

            print(f"After Clean Editor editor: {title} --- prefix: {matched_prefix}")  

            editor_authors = result.get("authors") or []

            if "sections" not in metadata:
                metadata["sections"] = {}

            # section_key = str(len(metadata["sections"]) + 1)
                        # Use:
            existing_keys = [int(k) for k in metadata["sections"].keys() if k.isdigit()]
            section_key = str(max(existing_keys) + 1) if existing_keys else "1"

            section = {
                "title": title,
                "description": matched_prefix,
                "authors": editor_authors,
                "first_page": page_num,
                "last_page": page_num,
                "id": page_num, 
                "issue": issue_num, 
                "type": "notes"
            }

            metadata["sections"][section_key] = section
            save_json(metadata_filepath, metadata)

            print(f"\n  Editor page found at page {page_num}: '{editor_title}'")
            print(f"  Saved to sections[{section_key}]")
            editor_section_data = section
            break

    if not editor_title:
        print(f"\n  No editor page found in first {MAX_PAGES} pages.")

    print(f"{'='*60}\n")

    save_json(ocr_filepath, ocr_data)  

    return metadata, editor_title, editor_section_data


def find_introduction_page(metadata_filepath, ocr_filepath, issue_num, start_page=1, MAX_PAGES=10):
    """
    Iterates through pages to find the introduction page of the journal issue.
    Stops when found or MAX_PAGES is reached.

    Returns:
        tuple: (metadata dict, intro_title or None, intro_section_data or None)
    """

    metadata = load_json(metadata_filepath)
    ocr_data = load_json(ocr_filepath)
    entries  = ocr_data.get("entries", [])

    # Get journal title from metadata to help LLM recognise "About SDLP" style pages
    journal_title = metadata.get("title", None)

    start_index = max(0, start_page - 1)

    print(f"\n{'='*60}")
    print(f"Introduction Page Search")
    print(f"Pages available: {len(entries)} | Starting from: {start_page} | Max pages: {MAX_PAGES}")
    print(f"{'='*60}\n")

    intro_title        = None
    intro_section_data = None

    for i in range(start_index, min(start_index + MAX_PAGES, len(entries))):
        entry    = entries[i]
        page_num = i + 1

        ocr_text  = entry.get("ocrText", "")
        img_path  = entry.get("filePath")
        file_name = entry.get("fileName", "")

        print(f"--- Page {page_num} ({file_name}) ---")

        if not ocr_text:
            print(f"    No OCR text. Running OCR on {file_name}...")
            ocr_text = extract_text(img_path, preprocess=True) if img_path else ""

            if not ocr_text.strip():
                print(f"    OCR returned empty. Skipping.")
                continue

            entry["ocrText"] = ocr_text

        result, raw = is_introduction_page(ocr_text, journal_title=journal_title, image_path=img_path)

        print(f"    isIntroductionPage: {result.get('isIntroductionPage')} | title: {result.get('title')}")

        if result.get("isIntroductionPage"):
            intro_title = result.get("title") or "Introduction"

            if "sections" not in metadata:
                metadata["sections"] = {}

            # section_key = str(len(metadata["sections"]) + 1)
                        # Use:
            existing_keys = [int(k) for k in metadata["sections"].keys() if k.isdigit()]
            section_key = str(max(existing_keys) + 1) if existing_keys else "1"

            section = {
                # "title":       intro_title,
                "description": intro_title,
                "authors":     [],
                "first_page":  page_num,
                "last_page":   page_num,
                "id":          page_num,
                "issue":       issue_num,
                "type":        "comments"
            }

            metadata["sections"][section_key] = section
            save_json(metadata_filepath, metadata)

            print(f"\n  Introduction page found at page {page_num}: '{intro_title}'")
            print(f"  Saved to sections[{section_key}]")
            intro_section_data = section
            break

    if not intro_title:
        print(f"\n  No introduction page found in first {MAX_PAGES} pages.")

    print(f"{'='*60}\n")

    save_json(ocr_filepath, ocr_data)

    return metadata, intro_title, intro_section_data

if __name__ == "__main__":
    import glob

    temp_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp") 

    ocr_files = glob.glob(os.path.join(temp_path, "ocrData_*.json"))
    meta_files = glob.glob(os.path.join(temp_path, "metadata_*.json"))

    if ocr_files and meta_files:
        extract_metadata(ocr_files[0], meta_files[0])
    else:
        print("No temp files found. Run ocr_pipeline.py first.")  
