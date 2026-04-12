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
    from source.metadata_extractor import extract_metadata, find_title_page, find_editor_page
    from source.scan_articles import scan_articles
    from source.toc_checker import check_toc
    from source.llm import model_name, is_title_page
    from source.toc_extractor import get_toc_pages, extract_toc_articles
    from source.ocr import save_logs, set_journal
    from source.split_issue_pages import SplitIssueCount
    from source.metadata_extractor import load_json, save_json
else:
    from .source.article_extractor import process_articles, extract_toc_articles_entries, process_articles_toc, extract_toc_articles_entries_sequence
    from .source.find_page_offset import get_page_offset_from_split
    from .source.initiateFiles import create_ocr_json, create_metadata_json, save_metadata_to_output
    from .source.metadata_extractor import extract_metadata, find_title_page, find_editor_page
    from .source.scan_articles import scan_articles
    from .source.toc_checker import check_toc
    from .source.llm import model_name, is_title_page
    from .source.toc_extractor import get_toc_pages, extract_toc_articles
    from .source.ocr import save_logs, set_journal
    from .source.split_issue_pages import SplitIssueCount
    from .source.metadata_extractor import load_json, save_json
    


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

    if (count == 0): 
        count += 1 
        isStrict = True

    print(f"Page Count for {count} && Is Strict: {isStrict}")  

    return count, isStrict



def ocr_pipeline_articles_metadata(base_folder, split_pages, volume, metadata_filepath, ocr_filepath):

    print(f"OCR pipeline Articles Metadata --- Received base_folder: {base_folder}") 

    # Extract from split_pages
    issue_num  = split_pages["issue"]
    start_page = split_pages["start_page"]
    end_page   = split_pages["end_page"]

    # Set current journal for logging context
    journal_name = os.path.basename(base_folder)
    set_journal(journal_name) 

    # Get Page Offset: The pages before Article Page Number 1 
    page_offset = get_page_offset_from_split(split_pages)  
    print(f"\nEstimated page offset: {page_offset}")  

    # Extract and verify metadata: 
    # def extract_metadata(ocr_filepath, metadata_filepath, MAX_PAGES=10, volume=None, Issue=None, start_page=None):
    metadata = extract_metadata(ocr_filepath, metadata_filepath, page_offset or 1, volume, issue_num, start_page)    # if page_offset is 0 
    # metadata = extract_metadata(ocr_filepath, metadata_filepath, page_offset)   

    if(issue_num == '1'): 
        title = metadata["title"]  
        # Find Title Page 
        metadata = find_title_page(start_page - 1, metadata_filepath, ocr_filepath, title, issue_num) 

    # Find Editor Note 
    # def find_editor_page(metadata_filepath, ocr_filepath, MAX_PAGES=10, start_page=1):
    metadata, editor_title, editor_section = find_editor_page(metadata_filepath, ocr_filepath, start_page, MAX_PAGES=10)

    toc_page_scan_count, isStrict = get_toc_page_scan_count(split_pages, base_folder)

    toc_pages = None

    if(toc_page_scan_count != 0): 
        print(f"\nTOC page scan count: {toc_page_scan_count}")
        # Table of Contents (ToC) checking process:
        toc_results = check_toc(ocr_filepath, base_folder, split_pages, toc_page_scan_count, isStrict) 
        # print("TOC Check Results:") 
        # print(json.dumps(toc_results, indent=4)) 

        # Get Page who has ToC: If not then return None 
        toc_pages = get_toc_pages(toc_results) 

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
        print(json.dumps(articles, indent=4))  

        if articles:
            # metadata = process_articles_toc(articles, page_offset, end_page, ocr_filepath, metadata_filepath, issue_key)
            metadata = process_articles_toc(articles, page_offset, end_page, ocr_filepath, metadata_filepath, issue_key, editor_section)
            isCalculated = True 
    
    if not isCalculated:
        print(f"\n⚠ No articles extracted from TOC. Falling back to sequential scan...")
        print("Not Implemented yet sequential scan ")
        scan_articles(split_pages, page_offset, ocr_filepath, metadata_filepath, issue_key)  


    # ----- END ----- 

    print(f"\nExtracted Metadata for {journal_name}\n") 
    # print(json.dumps(metadata, indent=4))  

    return metadata  


def ocr_pipeline_entry_point(base_folder, Issue = [], volume=None):  

    start = time.time()
    journal_name = os.path.basename(base_folder) 

    print(f"\nStarting OCR pipeline for: {base_folder}") 

    split_Pages = SplitIssueCount(Issue, base_folder); 

    print(f"Split issues:\n{json.dumps(split_Pages, indent=2)}") 

    # Initialize temp files and get their paths: 
    ocr_filepath, metadata_filepath = initiate_temp_files(base_folder)
        
    for split_page in split_Pages:

        metadata = ocr_pipeline_articles_metadata(base_folder, split_page, volume, metadata_filepath, ocr_filepath)   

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

    # Is_This_TOC_HARD_Check() 


    # # # Testing code for running the OCR pipeline: 
    # # run_ocr_pipeline("Input/ajil0120no1") 

    # # All journals: 
    # run_all_journals("Input") 

    # parser = argparse.ArgumentParser(description="JournalIndexing OCR Pipeline")
    # parser.add_argument(
    #     "journal",
    #     nargs="?",
    #     default="all",
    #     help='Journal folder name or path (e.g. "ajil0120no1" or "Input/ajil0120no1") or "all" to run all'
    # )

    # args = parser.parse_args()

    # if args.journal == "all": 
    #     run_all_journals("../Input")
    # else:
    #     journal_path = args.journal.rstrip("/")
    #     # Support: "ajil0120no1", "Input/ajil0120no1", "../Input/ajil0120no1"
    #     if not os.path.exists(os.path.join(journal_path, "png")):
    #         # Try prepending ../Input/ if path doesn't work directly
    #         journal_path = os.path.join("../Input", os.path.basename(journal_path))
    #     run_ocr_pipeline(journal_path)



    parser = argparse.ArgumentParser(description="JournalIndexing OCR Pipeline")
    parser.add_argument(
        "journal",
        nargs="?",
        default="all",
        help='Journal folder name or path (e.g. "ajil0120no1") or "all" to run all'
    )
    parser.add_argument(
        "--issue",
        nargs="+",
        default=None,
        help='Issue number(s) e.g. --issue 1 or --issue 1 2 3'
    )
    parser.add_argument(
        "--volume",
        default=None,
        help='Volume number e.g. --volume 71'
    )

    args = parser.parse_args()

    if args.journal == "all":
        run_all_journals("../Input") 
    else:
        journal_path = args.journal.rstrip("/")
        if not os.path.exists(os.path.join(journal_path, "png")):
            journal_path = os.path.join("../Input", os.path.basename(journal_path))

        issue_list = [int(i) for i in args.issue] if args.issue else [1]
        volume = int(args.volume) if args.volume else None 

        print(f"  Running with issues: {issue_list}") 
        print(f"  Running with volume: {volume}") 

    ocr_pipeline_entry_point(journal_path, Issue=issue_list, volume=volume) 


# python3 ocr_pipeline.py ../Input/anuaiclaw --issue 4
# python3 ocr_pipeline.py ../Input/ambank --issue 2 3
# python3 ocr_pipeline.py ../Input/ajil0120no1 --issue 1 2 3 4