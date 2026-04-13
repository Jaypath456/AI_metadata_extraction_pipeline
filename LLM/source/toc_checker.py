import datetime
import json     
import time
import os
import time

from .metadata_extractor import load_json, save_json 
from .ocr import extract_text
from .llm import extract_toc_page, safe_model_name, extract_toc_page_strict, extract_toc_page_with_issue_strict, extract_toc_page_with_issue


def ReturnResults(total_start, count, pages, folder_name="unknown"): 
    total_elapsed = round(time.time() - total_start, 2)

    # Save results to JSON
    base_dir = os.path.dirname(os.path.abspath(__file__))
    os.makedirs(os.path.join(base_dir, "EVAL"), exist_ok=True)

    json_filename = f"toc_{safe_model_name}_{folder_name}.json"  
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  
    output_path = os.path.join(project_root, "temp", json_filename) 
    # output_path = os.path.join(base_dir, "EVAL", f"toc_results_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json") 

    toc_true  = sum(1 for p in pages if p["is_toc"]) 
    toc_false = len(pages) - toc_true 

    result_data = {
        "total_pages": count,
        "total_pages_scanned": len(pages),
        "total_time_s": total_elapsed,
        "toc_found"    : toc_true,
        "toc_not_found": toc_false,
        "timestamp"  : datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), 
        "pages"      : pages
    }

    with open(output_path, "w") as f:
        json.dump(result_data, f, indent=2)

    return result_data 


def check_toc(ocr_filepath, folder_path, split_pages, max_page_scan=15, isStrict=False): 

    # ── Extract range from split_pages ── 
    start_page = split_pages["start_page"]
    end_page   = split_pages["end_page"]
    print(f"  Scanning TOC for issue {split_pages['issue']}: pages {start_page} → {end_page}")
    
    pages = []
    total_start = time.time()
    count = 0
    is_toc_found = False
    folder_name = os.path.basename(folder_path) 

    ocr_data = load_json(ocr_filepath) 
    entries = ocr_data.get("entries", []) 

    # ── Slice entries to issue range (1-based id → 0-based index) ──
    start_index = start_page - 1
    end_index   = end_page        # slice end is exclusive so no -1 needed
    issue_entries = entries[start_index:end_index]

    # for i, entry in enumerate(entries[:]): 
    for i, entry in enumerate(issue_entries):


        # print(f"\nScanning page {i + 1}/{total_files} - {entry.get('fileName', 'unknown')}") 
        # Correct
        print(f"\nScanning page {start_page + i}/{end_page}...")

        file_path = entry.get("filePath", "")
        file_name = entry.get("fileName", "")

        ocr_text = entry.get("ocrText", "") 

        if not ocr_text:
            print(f"    Running OCR on {file_name}...")
            ocr_text = extract_text(file_path, preprocess=True)

            if not ocr_text.strip():
                print(f"    OCR returned empty text. Skipping page.")
                continue

            # Update ocrText in the entry for future use 
            entry["ocrText"] = ocr_text 

        start = time.time()

        if(isStrict):
            print(f"Checking for ToC STRICT on page {start_page + i}...") 
            llm_result = extract_toc_page_strict(entry["ocrText"], image_path=file_path)  
        else: 
            print(f"Checking for ToC on page {start_page + i}...")
            llm_result = extract_toc_page(entry["ocrText"], image_path=file_path)    
            
        elapsed = round(time.time() - start, 2)

        result = llm_result.strip().upper().split()
        if not result:
            print("    LLM returned empty response. Skipping page.")
            continue

        result = result[0]

        # result = llm_result.strip().upper().split()[0] 

        print(f"LLM Result: {llm_result}") 
        print("Time taken:", elapsed) 

        if(result == "YES"):
            print("TOC found on this page!")
            is_toc_found = True
            if(max_page_scan == count + 1): 
                max_page_scan += 1  
        elif(is_toc_found):
                print("TOC already found. Stopping further scans.") 
                return ReturnResults(total_start, count, pages, folder_name)     
        
        is_toc = result == "YES"

        pages.append({
            "page"    : start_page + i, 
            "file"    : file_name,
            "is_toc"  : is_toc,
            "response": llm_result, 
            "time_s"  : elapsed
        })

        save_json(ocr_filepath, ocr_data)

        count += 1 

        if count >= max_page_scan:  # Limit to first 10 pages for testing 
            return ReturnResults(total_start, count, pages, folder_name) 
    
    # NEWLY ADDED: CHECK 
    return ReturnResults(total_start, count, pages, folder_name) 


def check_toc_split_pages(ocr_filepath, issue_list, base_folder, split_pages, max_page_scan=15, isStrict=False):
    """
    Scans pages to determine which TOC pages belong to which issue.
    Uses LLM to detect TOC + Issue number, then groups consecutive TOC pages.

    Returns: dict of {issue_key: [page_ids]}
    """

    folder_name = os.path.basename(base_folder)
    total_start = time.time()

    start_page  = split_pages["start_page"]
    end_page    = split_pages["end_page"]

    print(f"  Scanning TOC split pages: {start_page} → {end_page}")

    ocr_data      = load_json(ocr_filepath)
    entries       = ocr_data.get("entries", [])
    issue_entries = entries[start_page - 1:end_page]

    raw_results = []
    count       = 0

    for i, entry in enumerate(issue_entries):
        page_num  = start_page + i
        file_path = entry.get("filePath", "")
        file_name = entry.get("fileName", "")
        ocr_text  = entry.get("ocrText", "")

        print(f"\nScanning page {page_num}/{end_page}...")

        if not ocr_text:
            print(f"    Running OCR on {file_name}...")
            ocr_text = extract_text(file_path, preprocess=True)
            if not ocr_text.strip():
                print(f"    OCR returned empty. Skipping.")
                continue
            entry["ocrText"] = ocr_text

        start = time.time()

        if isStrict:
            result, raw = extract_toc_page_with_issue_strict(ocr_text, image_path=file_path)
        else:
            result, raw = extract_toc_page_with_issue(ocr_text, image_path=file_path)

        elapsed = round(time.time() - start, 2)
        print(f"  LLM raw: {raw}  ({elapsed}s)")

        is_toc    = result.get("toc", False)
        issue_val = result.get("issue", None)

        raw_results.append({
            "page":     page_num,
            "file":     file_name,
            "is_toc":   is_toc,
            "issue":    issue_val,
            "response": raw,
            "time_s":   elapsed,
        })

        save_json(ocr_filepath, ocr_data)
        count += 1

        if count >= max_page_scan:
            break

    # ── Group TOC pages by issue ──
    toc_by_issue = _group_toc_pages(raw_results, issue_list)

    print(f"\n  TOC split results:")
    for iss, pg_list in toc_by_issue.items():
        print(f"    Issue {iss}: pages {pg_list}")

    elapsed_total = round(time.time() - total_start, 2)
    print(f"  check_toc_split_pages done in {elapsed_total}s")

    return toc_by_issue


def _group_toc_pages(raw_results: list, issue_list: list) -> dict:
    """
    Groups consecutive TOC pages by issue.

    Rules:
    - If a TOC page has an explicit issue → assign to that issue
    - If a TOC page has issue=null → inherit from the group's explicit value
    - A gap (non-TOC page between TOC pages) = different group = different issue
    - If still unresolved, assign sequentially from issue_list order
    """

    toc_pages = [r for r in raw_results if r["is_toc"]]

    if not toc_pages:
        return {str(iss): [] for iss in issue_list}

    # ── Step 1: Group into consecutive runs — a gap means a new group ──
    groups = []
    current_group = [toc_pages[0]]

    for prev, curr in zip(toc_pages, toc_pages[1:]):
        # Break group if: gap in pages OR both have explicit but different issue numbers
        gap = curr["page"] != prev["page"] + 1
        different_issues = (
            prev["issue"] is not None
            and curr["issue"] is not None
            and prev["issue"] != curr["issue"]
        )
        if gap or different_issues:
            groups.append(current_group)
            current_group = [curr]
        else:
            current_group.append(curr)
    groups.append(current_group)

    # ── Step 2: Find explicit issue per group ──
    group_issues = []
    for group in groups:
        explicit = next((p["issue"] for p in group if p["issue"] is not None), None)
        group_issues.append(explicit)

    # ── Step 3: Fill null groups sequentially from issue_list ──
    issue_iter    = iter(issue_list)
    result_issues = []

    for explicit in group_issues:
        if explicit is not None:
            result_issues.append(str(explicit))
        else:
            result_issues.append(str(next(issue_iter, "unknown")))

    # ── Step 4: Build final dict {issue_key: [page_ids]} ──
    toc_by_issue = {str(iss): [] for iss in issue_list}

    for group, issue_key in zip(groups, result_issues):
        page_ids = [p["page"] for p in group]
        if issue_key in toc_by_issue:
            toc_by_issue[issue_key].extend(page_ids)
        else:
            toc_by_issue[issue_key] = page_ids

    return toc_by_issue