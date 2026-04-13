import os
import sys
import json
from pathlib import Path
from difflib import SequenceMatcher

# Allow running this file directly during testing
if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Combinator.merge_sections import merge_sections

PROJECT_ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) 

# Define source directories for each type of result
SOURCE_FILES = {
    "crossref": PROJECT_ROOT / "CrossRef" / "results",
    "webscraper": PROJECT_ROOT / "Webscraper" / "results",
    "llm": PROJECT_ROOT / "LLM" / "results",
}

# Priority order: first has highest priority
# SOURCE_PRIORITY = ["crossref", "webscraper", "llm"]
SOURCE_PRIORITY = ["crossref", "llm", "webscraper"]

# Loading JSON file utility
def load_json(filepath):
    """Load and return a JSON file."""
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)

# Load data from each source for the given journal, if available. Handle errors gracefully.
def load_sources(folder_name):
    """
    Loads JSON from each source folder for the given journal.
    
    Looks for any JSON file containing the folder_name in each source directory.
    
    Args:
        folder_name: Journal folder name (e.g. "ajil0120no1")
    
    Returns:
        dict: {source_name: data} for each source that has results
    """
    sources = {}

    for source_name, source_path in SOURCE_FILES.items():
        if not source_path.exists():
            # print(f"  ✗ {source_name}: folder not found ({source_path})")
            continue

        # Find JSON files matching the folder name
        matched_files = [
            f for f in source_path.iterdir()
            if f.suffix == ".json" and folder_name in f.name
        ]

        if not matched_files:
            # print(f"  ✗ {source_name}: no results for '{folder_name}'")
            continue

        # If multiple matches, take the most recent (alphabetically last)
        matched_files.sort()
        selected = matched_files[-1]

        try:
            data = load_json(selected)
            sources[source_name] = data
            # print(f"  ✓ {source_name}: loaded {selected.name}")
        except (json.JSONDecodeError, Exception) as e:
            print(f"  ✗ {source_name}: failed to load {selected.name} — {e}")

    return sources

# Create output template 
def create_output_template(folder_name):
    """Creates an empty output JSON structure."""
    return {
        "journalName": "", 
        "title": "",
        "volume": "",
        "issue": [],
        "issue_date": {},
        "TOC": {}, 
        "pages": [],
        "sections": {}
    }

# Save combined results 
def save_combined(folder_name, combined_data, location="results"):
    """Saves the combined JSON to Combinator/results/."""
    output_dir = PROJECT_ROOT / "Combinator" / location
    output_dir.mkdir(exist_ok=True)

    output_filepath = output_dir / f"{folder_name}.json"

    with open(output_filepath, "w", encoding="utf-8") as f:
        json.dump(combined_data, f, indent=2, ensure_ascii=False)

    print(f"\n  Output saved to: {output_filepath}")
    return output_filepath

# Merge meta data 
def merge_metadata(sources):
    """
    Merges top-level metadata fields (title, volume, date) from all sources.
    Takes the first non-empty value by priority order.
    """
    result = {
        "journalName": "",
        "title":       "",
        "volume":      "",
        "issue":       [],
        "issue_date":  {},
        "TOC":         {}
    }

    # Simple fields — take first non-empty by priority
    for field in ["journalName", "title", "volume"]:
        for source in SOURCE_PRIORITY:
            if source not in sources:
                continue
            value = sources[source].get(field, None)
            if value is not None and value != "":
                result[field] = value
                # print(f"    {field}: \"{value}\" (from {source})")
                break

    # issue — merge all lists from all sources
    seen_issues = set()
    for source in SOURCE_PRIORITY:
        if source not in sources:
            continue
        value = sources[source].get("issue", [])
        if isinstance(value, list):
            for v in value:
                if v and str(v) not in seen_issues:
                    result["issue"].append(str(v))
                    seen_issues.add(str(v))
        elif value and str(value) not in seen_issues:
            result["issue"].append(str(value))
            seen_issues.add(str(value))

    # issue_date — merge dicts from all sources
    for source in SOURCE_PRIORITY:
        if source not in sources:
            continue
        value = sources[source].get("issue_date", {})
        if isinstance(value, dict):
            for k, v in value.items():
                if k not in result["issue_date"] and v:
                    result["issue_date"][k] = v
                    # print(f"    issue_date[{k}]: \"{v}\" (from {source})")

    # TOC — merge dicts from all sources
    for source in SOURCE_PRIORITY:
        if source not in sources:
            continue
        value = sources[source].get("TOC", {})
        if isinstance(value, dict):
            for k, v in value.items():
                if k not in result["TOC"]:
                    result["TOC"][k] = v
                    # print(f"    TOC[{k}]: {v} (from {source})")
        elif isinstance(value, bool) and value:
            result["TOC"]["-1"] = value

    # print(f"    issue: {result['issue']}")
    return result

# Merge pages 
def merge_pages(sources, merged_sections, unmatched_map):
    """
    Creates page entries matching the final merged sections.
    
    Each section gets one page entry. Uses priority order for native page number.
    Tracks which original source/key each merged section came from.

    Args:
        sources: dict of {source_name: data}
        merged_sections: final merged sections dict
        unmatched_map: dict mapping new section key → (source_name, original_key)
                       for sections that were added from non-crossref sources

    Returns:
        list of page dicts
    """

    # Build page lookup: source → key → page data
    page_lookup = {}
    for source_name in SOURCE_PRIORITY:
        if source_name not in sources:
            continue
        pages = sources[source_name].get("pages", [])
        page_lookup[source_name] = {}
        for page in pages:
            page_lookup[source_name][str(page.get("id", ""))] = page

    merged_pages = []

    for section_key in sorted(merged_sections.keys(), key=lambda x: int(x)):

        page_entry = {"id": int(section_key), "native": ""}

        # Check if this section was an unmatched addition
        if section_key in unmatched_map:
            source_name, original_key = unmatched_map[section_key]
            if source_name in page_lookup and original_key in page_lookup[source_name]:
                source_page = page_lookup[source_name][original_key]
                page_entry["native"] = str(source_page.get("native", ""))
                # Preserve extra fields like webscraper's section array
                for field, value in source_page.items():
                    if field not in page_entry and value:
                        page_entry[field] = value
                # print(f"      Page {section_key}: native={page_entry['native']} (from {source_name})")
        else:
            # This was a crossref-based section — get page by priority
            for source_name in SOURCE_PRIORITY:
                if source_name not in page_lookup:
                    continue
                if section_key in page_lookup[source_name]:
                    source_page = page_lookup[source_name][section_key]
                    if not page_entry["native"]:
                        page_entry["native"] = str(source_page.get("native", ""))
                    # Add extra fields from this source
                    for field, value in source_page.items():
                        if field not in page_entry and value:
                            page_entry[field] = value

            if page_entry["native"]:
                print(f"      Page {section_key}: native={page_entry['native']}")
            else:
                print(f"      Page {section_key}: no native page found")

        merged_pages.append(page_entry)

    return merged_pages


PAGE_NUMBER_FIELDS = ["first_page", "last_page", "first_page_native", "last_page_native"]

def enrich_crossref_with_pages(crossref_sections, sources):

    llm_sections = sources.get("llm", {}).get("sections", {})

    # ── Step 1: Inject titlepage from LLM first ──
    enriched = {}
    offset = 0

    for k, sec in llm_sections.items():
        if sec.get("type") == "titlepage":
            print(f"      ✓ Titlepage injected from LLM (key {k})")
            titlepage = dict(sec)
            titlepage["source"] = "llm"
            enriched["1"] = titlepage
            offset = 1
            break

    # ── Matching helpers ──
    def normalize_author(name: str) -> str:
        cleaned = name.lower().strip().replace(",", "")
        return " ".join(sorted(cleaned.split()))

    def authors_match(authors_a, authors_b, threshold=0.85):
        if not authors_a or not authors_b:
            return False
        clean_a = [normalize_author(a) for a in authors_a if a]
        clean_b = [normalize_author(b) for b in authors_b if b]
        for a in clean_a:
            for b in clean_b:
                if SequenceMatcher(None, a, b).ratio() >= threshold:
                    return True
        return False

    def find_best_donor_section(cr_section):
        cr_title   = (cr_section.get("title") or "").lower().strip()
        cr_authors = cr_section.get("creator") or cr_section.get("authors") or []

        best_score   = 0.0
        best_section = None

        for k, donor_sec in llm_sections.items():
            if donor_sec.get("type") == "titlepage":
                continue  # skip titlepage — already handled

            donor_title   = (donor_sec.get("title") or "").lower().strip()
            donor_authors = donor_sec.get("authors") or []

            title_score = SequenceMatcher(None, cr_title, donor_title).ratio() if (cr_title and donor_title) else 0.0

            if title_score >= 0.85:
                if title_score > best_score:
                    best_score   = title_score
                    best_section = donor_sec
                continue

            if cr_authors and authors_match(cr_authors, donor_authors, threshold=0.90):
                if best_section is None:
                    best_score   = 0.5
                    best_section = donor_sec

        return best_section

    # ── Step 2: Enrich crossref sections ──
    for key, cr_section in crossref_sections.items():
        section = dict(cr_section)
        section["source"] = "crossref"

        for field in PAGE_NUMBER_FIELDS:
            if section.get(field) is not None:
                try:
                    section[field] = int(section[field])
                except (ValueError, TypeError):
                    pass

        donor_sec = find_best_donor_section(cr_section)

        for field in PAGE_NUMBER_FIELDS:
            if section.get(field) is not None:
                continue
            if donor_sec and donor_sec.get(field) is not None:
                section[field] = int(donor_sec[field])
                print(f"      ✓ Section {key}: filled {field}={donor_sec[field]} (from llm)")

        if not section.get("type", "") and donor_sec and donor_sec.get("type", ""):
            section["type"] = donor_sec["type"]
            print(f"      ✓ Section {key}: filled type='{donor_sec['type']}' (from llm)")

        # Shift key by offset to account for prepended titlepage
        enriched[str(int(key) + offset)] = section

    return enriched


def combine_folder(folder_name):
    print(f"\n{'='*60}")
    print(f"Combining results for: {folder_name}")
    print(f"{'='*60}\n") 

    # Load all available sources
    sources = load_sources(folder_name)

    if not sources:
        print(f"\n  ⚠ No sources found for '{folder_name}'")
        return None

    print(f"\n  Loaded {len(sources)} source(s): {', '.join(sources.keys())}")

    # Initialize combined data
    combined_data = create_output_template(folder_name)

    # Combine logic STARTS here (not implemented in this snippet)

    # Merge top-level metadata
    print("\n  Merging metadata...") 
    metadata = merge_metadata(sources)
    combined_data["journalName"] = metadata["journalName"]
    combined_data["title"] = metadata["title"]
    combined_data["volume"] = metadata["volume"]
    combined_data["issue"] = metadata["issue"]
    combined_data["issue_date"] = metadata["issue_date"]
    combined_data["TOC"] = metadata["TOC"]

    # # Merge sections
    # print("\n  Merging sections...")
    # combined_data["sections"] = merge_sections(sources) 

    # Merge sections
    print("\n  Merging sections...")
    merged_sections, unmatched_map = merge_sections(sources)
    # combined_data["sections"] = merged_sections

    # CrossRef has the most reliable page numbers, so we use its section keys as the base. 
    if "crossref" in sources and sources["crossref"].get("sections"):
        crossref_sections = sources.get("crossref", {}).get("sections", {})  

        combined_data["sections"] = merged_sections

        # Merge pages
        print("\n  Merging pages...")
        combined_data["pages"] = merge_pages(sources, merged_sections, unmatched_map) 

        # Save combined results LLM sections only (for debugging) 
        save_combined(folder_name, combined_data, "results_LLM") 

        enriched_sections = enrich_crossref_with_pages(crossref_sections, sources)
        combined_data["sections"] = enriched_sections 

        # Merge pages
        print("\n  Merging pages...")
        combined_data["pages"] = merge_pages(sources, enriched_sections, unmatched_map) 

        # Save combined results
        save_combined(folder_name, combined_data, "results")  

        return combined_data 


    combined_data["sections"] = merged_sections

    # Merge pages
    print("\n  Merging pages...")
    combined_data["pages"] = merge_pages(sources, merged_sections, unmatched_map)

    # Combine logic ENDS

    # Save combined results
    save_combined(folder_name, combined_data, "results") 

    # print(json.dumps(combined_data, indent=2, ensure_ascii=False))  # For demonstration

    return combined_data 


if __name__ == "__main__":
    combine_folder("amcrimlr0062no4")  

    # journals = [
    #     "ajil0120no1",
    #     "direlaw0021",
    #     "gvnanlj0039no1",
    #     "ecomflr0022no5-6",
    #     "cllpj0045no4"
    # ]

    # for journal in journals:
    #     combine_folder(journal)