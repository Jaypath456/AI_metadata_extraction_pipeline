import argparse
import logging
import os
import subprocess
import sys
from pathlib import Path
import json 
import time

from Combinator.combine_results_v2 import combine_folder as combine_folder_results
from Converter.manager import dispatch as convert_journal_result
from CrossRef.extract import process_folder
from Utilities.app_logging import setup_logging
from Webscraper.databaseScrape import process as process_database_fallback
from Webscraper.recursiveScrape import scrape_from_database_urls
from Webscraper.scraper import scrape_from_crossref_result, scrape_without_crossref
from LLM.ocr_pipeline import ocr_pipeline_entry_point
from evaluation import evaluationScore 


# def start_ocr_pipeline(folder_name, folder_path, llm_dir):
#     ocr_script = llm_dir / "ocr_pipeline.py"
#     command = [sys.executable, str(ocr_script), str(folder_path)]
#     process = subprocess.Popen(
#         command,
#         cwd=str(llm_dir),
#         stdout=subprocess.PIPE,
#         stderr=subprocess.PIPE,
#         text=True,
#     )
#     logging.info(
#         "Started OCR pipeline asynchronously for folder=%s pid=%s command=%s cwd=%s",
#         folder_name,
#         process.pid,
#         command,
#         llm_dir,
#     )
#     return process


def wait_for_ocr_pipeline(folder_name, ocr_process):
    logging.info(
        "Waiting for OCR pipeline process to finish for folder=%s child_pid=%s",
        folder_name,
        ocr_process.pid,
    )
    stdout, stderr = ocr_process.communicate()

    if ocr_process.returncode == 0:
        logging.info(
            "OCR pipeline completed for folder=%s pid=%s",
            folder_name,
            ocr_process.pid,
        )
    else:
        logging.error(
            "OCR pipeline failed for folder=%s pid=%s returncode=%s stderr=%s",
            folder_name,
            ocr_process.pid,
            ocr_process.returncode,
            stderr.strip(),
        )

    if stdout.strip():
        logging.info("OCR pipeline stdout for folder=%s:\n%s", folder_name, stdout.strip())
    if stderr.strip() and ocr_process.returncode == 0:
        logging.warning("OCR pipeline stderr for folder=%s:\n%s", folder_name, stderr.strip())


def load_llm_issue_volume(json_path="llm_issue_volume.json"):
    """Loads the issue/volume mapping JSON."""
    if not os.path.exists(json_path):
        print(f"  llm_issue_volume.json not found at {json_path}")
        return []
    with open(json_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_issue_volume(journal_name, llm_data):
    """
    Looks up issue and volume for a given journal name.
    Returns (issue_list, volume) or (None, None) if not found.
    """
    for entry in llm_data:
        if entry.get("journal_name") == journal_name:
            return entry.get("issue", [1]), entry.get("volume", None)
    print(f"  ⚠ No entry found for '{journal_name}' in llm_issue_volume.json")
    return None, None

def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Hein automation pipeline")
    parser.add_argument(
        "--folder",
        help="Run only one folder from Input, for example: ajil0120no1",
    )
    args = parser.parse_args()

    start = time.time()

    log_file = setup_logging()
    project_root = Path(__file__).resolve().parent
    input_dir = project_root / "Input"
    crossref_results_dir = project_root / "CrossRef" / "results"
    webscraper_output_dir = project_root / "Webscraper" / "output"
    webscraper_results_dir = project_root / "Webscraper" / "results"
    llm_dir = project_root / "LLM"
    process_id = os.getpid()

    logging.info("Application started in main.py with pid=%s", process_id)
    print(f"Logging to {log_file}")

    if not input_dir.exists():
        logging.error("Input folder not found: %s", input_dir)
        print(f"Input folder not found: {input_dir}")
        return

    processed_count = 0
    folders = sorted(path for path in input_dir.iterdir() if path.is_dir())

    if args.folder:
        target_folder = input_dir / args.folder
        if not target_folder.exists() or not target_folder.is_dir():
            logging.error("Requested folder not found in Input: %s", target_folder)
            print(f"Requested folder not found in Input: {target_folder}")
            return
        folders = [target_folder]


    # Load JOURNALS issue/volume mapping data for LLM processing 
    llm_data = load_llm_issue_volume("llm_issue_volume.json")

    for folder in folders:
        logging.info(
            "Dispatching folder=%s from main.py main_pid=%s",
            folder.name,
            process_id,
        )
        # ocr_process = start_ocr_pipeline(folder.name, folder, llm_dir)
        # logging.info(
        #     "Current process state for folder=%s main_pid=%s ocr_pid=%s ocr_input_path=%s",
        #     folder.name,
        #     process_id,
        #     ocr_process.pid,
        #     folder,
        # )
        process_folder(folder.name, str(folder))
        crossref_result_file = crossref_results_dir / f"{folder.name}.json"

        if crossref_result_file.exists():
            logging.info(
                "Starting Webscraper for folder=%s using CrossRef result=%s",
                folder.name,
                crossref_result_file,
            )
            scrape_from_crossref_result(
                folder.name,
                str(crossref_result_file),
                output_dir=str(webscraper_output_dir),
                results_dir=str(webscraper_results_dir),
            )
            processed_count += 1
        else:
            logging.info(
                "No CrossRef result found for folder=%s; starting databaseScrape fallback",
                folder.name,
            )
            fallback_result = process_database_fallback(folder.name)
            logging.info(
                "databaseScrape fallback completed for folder=%s status=%s url=%s",
                folder.name,
                fallback_result.get("status"),
                fallback_result.get("url"),
            )
            if fallback_result.get("status") == "matched":
                logging.info(
                    "Starting recursiveScrape for folder=%s using databaseScrape url=%s",
                    folder.name,
                    fallback_result.get("url"),
                )
                scrape_from_database_urls(
                    folder.name,
                    fallback_result.get("urls") or [fallback_result["url"]],
                    output_dir=str(webscraper_output_dir),
                    results_dir=str(webscraper_results_dir),
                )
                processed_count += 1
            else:
                scrape_without_crossref(folder.name)

        # wait_for_ocr_pipeline(folder.name, ocr_process)
        print(f"Input Directory: {input_dir}, Folder: {folder.name}") 
        ocr_input_dir = os.path.join(input_dir, folder.name) 

        issue_list, volume = get_issue_volume(folder.name, llm_data)

        if issue_list is None:
            print(f"ERROR:  Skipping {folder.name} — not in llm_issue_volume.json") 
        else: 
            print(f"Running OCR pipeline for folder: {ocr_input_dir}")
            print(f"  Issue: {issue_list} | Volume: {volume}")
            llm_token_filepath = ocr_pipeline_entry_point(ocr_input_dir, Issue=issue_list, volume=volume) 
        
        logging.info("Starting combinator for folder=%s after OCR wait", folder.name)
        combine_folder_results(folder.name)
        logging.info("Finished combinator for folder=%s", folder.name)
        logging.info("Starting converter for folder=%s after combinator", folder.name)
        convert_output_path = convert_journal_result(folder.name)
        if convert_output_path:
            logging.info("Finished converter for folder=%s output=%s", folder.name, convert_output_path)
        else:
            logging.warning("Converter did not generate output for folder=%s", folder.name)

        
        elapsed = round(time.time() - start, 2) 
        hours = int(elapsed // 3600)
        mins  = int((elapsed % 3600) // 60)
        secs  = int(elapsed % 60) 
        print(f"  Pipleline completed for {folder.name} in {elapsed} i.e. {hours:02d}:{mins:02d}:{secs:02d}") 

        # Construct the path: project_root / Output / journal_name
        evaluation_path = project_root / "Output" / f"{folder.name}.yml"
        
        # Pass it as a string (or omit str() if your function accepts Path objects)
        eval_json = evaluationScore(str(evaluation_path))

        save_final_metrics(llm_token_filepath, eval_json, elapsed) 

    logging.info("Finished processing %s folder(s)", processed_count)
    print(f"Finished processing {processed_count} folder(s)")

import os
import json

def save_final_metrics(tokens_file_path, eval_data_input, elapsed_time):
    """
    Reads the existing token JSON file, uses the evaluation dictionary,
    combines them, and saves the final consolidated metrics.
    """
    # 1. Load the Token Data
    token_data = {}
    if tokens_file_path and os.path.exists(tokens_file_path):
        with open(tokens_file_path, "r", encoding="utf-8") as f:
            token_data = json.load(f)
    else:
        print(f"Warning: Tokens JSON not found at {tokens_file_path}")

    journal_name = token_data.get("journal", "Unknown")
    tokens_llm = token_data.get("tokens_llm", {})
    tokens_ocr = token_data.get("tokens_ocr", {})

    # 2. Handle Evaluation Data (It's already a dictionary!)
    eval_data = {}
    if isinstance(eval_data_input, dict):
        eval_data = eval_data_input
    else:
        print("Warning: Evaluation data provided is not a valid dictionary.")

    meta = eval_data.get("meta", {})
    article_summary = eval_data.get("sections", {}).get("articles", {}).get("summary", {})

    # Format the execution time
    hours = int(elapsed_time // 3600)
    mins = int((elapsed_time % 3600) // 60)
    secs = int(elapsed_time % 60)
    formatted_time = f"{hours:02d}:{mins:02d}:{secs:02d}"

    # 3. Build the combined payload
    data = {
        "journal": journal_name,
        "accuracy": meta.get("overall_score", 0.0),
        "accuracy_sections": meta.get("section_score", 0.0),
        "matched_sections": article_summary.get("matched_count", 0),
        "gt_sections": article_summary.get("total_gt", 0),
        "generated_sections": article_summary.get("total_cand", 0),
        
        "execution_time": formatted_time,
        "execution_time_seconds": elapsed_time,
        
        "tokens_llm": tokens_llm,
        "tokens_ocr": tokens_ocr
    }

    # 4. Save the combined data
    base_dir = os.path.dirname(os.path.abspath(__file__))
    tokens_dir = os.path.join(base_dir, "tokens")
    os.makedirs(tokens_dir, exist_ok=True)
    
    filepath = os.path.join(tokens_dir, f"{journal_name}.json") 
    
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        print(f"  Final metrics successfully saved to: {filepath}")
    except Exception as e:
        print(f"  Failed to save final metrics: {e}")


if __name__ == "__main__":
    main()
