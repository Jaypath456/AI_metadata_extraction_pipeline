import os
import time 
import json
import argparse 

from source.initiateFiles import create_ocr_json
from source.ocr import extract_text, set_journal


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
    # metadata_fp = create_metadata_json(base_folder)

    return ocr_fp  

def load_json(filepath):
    """Load and return a JSON file."""
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f) 


def save_json(filepath, data):
    """Save data to a JSON file."""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)


def ocr_journal(ocr_filepath):

    start = time.time()
    journal_name = os.path.basename(ocr_filepath)
    set_journal(journal_name)   
    print("Extracting OCR text for journal:", journal_name) 

    ocr_fp = initiate_temp_files(ocr_filepath)

    ocr_data = load_json(ocr_fp) 
    entries = ocr_data.get("entries", [])
    total_pages = ocr_data.get("totalPages", len(entries))

    for i in range(total_pages): 

        entry = entries[i]
        file_name = entry.get("fileName", "")
        ocr_text = entry.get("ocrText", "")

        if not ocr_text:
            print(f"  Running OCR on {file_name}...")
            ocr_text = extract_text(entry.get("filePath", ""), preprocess=True)

            # print(ocr_text) 

            if not ocr_text.strip():
                continue

            entry["ocrText"] = ocr_text 

    elapsed = round(time.time() - start, 2) 
    hours = int(elapsed // 3600)
    mins  = int((elapsed % 3600) // 60)
    secs  = int(elapsed % 60) 
    print(f"  OCR completed for {journal_name} {total_pages} pages in {elapsed} i.e. {hours:02d}:{mins:02d}:{secs:02d}")

    save_json(ocr_fp, ocr_data)
    



def run_all_journals(data_folder="../Input"): 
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

    for i, folder in enumerate(folders, 1):
        base_folder = os.path.join(data_folder, folder)
        print(f"\n{'='*60}")
        print(f"[{i}/{len(folders)}] Processing: {folder}")
        print(f"{'='*60}")

        start = time.time()

        try:
            ocr_journal(base_folder)
            elapsed = round(time.time() - start, 2)
            print(f"  Journal: {folder} | Time: {elapsed}s | Status: success")
        except Exception as e:
            elapsed = round(time.time() - start, 2)
            print(f"  Journal: {folder} | Time: {elapsed}s | Status: error | Error: {str(e)}")


if __name__ == "__main__": 

    # # # Testing code for running the OCR pipeline: 
    # # run_ocr_pipeline("Input/ajil0120no1") 

    # # All journals: 
    # run_all_journals("Input") 

    parser = argparse.ArgumentParser(description="JournalIndexing OCR Pipeline")
    parser.add_argument(
        "journal",
        nargs="?",
        default="all",
        help='Journal folder name or path (e.g. "ajil0120no1" or "Input/ajil0120no1") or "all" to run all'
    )

    args = parser.parse_args()

    if args.journal == "all": 
        run_all_journals("../Input")
    else:
        journal_path = args.journal.rstrip("/")
        # Support: "ajil0120no1", "Input/ajil0120no1", "../Input/ajil0120no1"
        if not os.path.exists(os.path.join(journal_path, "png")):
            # Try prepending ../Input/ if path doesn't work directly
            journal_path = os.path.join("../Input", os.path.basename(journal_path))
        ocr_journal(journal_path)