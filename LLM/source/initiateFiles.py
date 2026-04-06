import os
import json
from datetime import datetime
import shutil

from .llm import safe_model_name

def create_metadata_json(base_folder):
    """
    Creates a sample metadata JSON file in the temp folder.
    Other scripts will populate the fields as they process data.
    """
    journal_name = os.path.basename(base_folder)

    metadata = {
        "journalName": journal_name,
        "volume": "",
        "title": "",
        "issue": [],           # list e.g. ["1", "2"]
        "issue_date": {},      # per-issue date e.g. {"1": "June 2025"}  — filled later by LLM
        "TOC": {},             # per-issue TOC e.g. {"1": true, "2": false} — filled later
        "pages": [],
        "sections": {}         # each section will have "issue": "1" or "2"
    }

    json_filename = f"metadata_{safe_model_name}_{journal_name}.json" 
    results_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp") 
    json_filepath = os.path.join(results_path, json_filename) 

    with open(json_filepath, "w", encoding="utf-8") as f: 
        json.dump(metadata, f, indent=4, ensure_ascii=False)

    print(f"Created metadata: {json_filepath}")

    return json_filepath    

def create_ocr_json(base_folder):
    """
    Scans the png folder inside the given base_folder,
    counts all valid image files, and creates an ocrData JSON file.
    """

    folder_path = os.path.join(base_folder, "png")

    if not os.path.exists(folder_path):
        print(f"Error: Folder png '{folder_path}' does not exist.")

        folder_path = os.path.join(base_folder, "tiff") 
        if not os.path.exists(folder_path):
            print(f"Error: Folder tiff '{folder_path}' does not exist.")
            return

    # Collect valid image files
    valid_extensions = ('.png', '.jpg', '.jpeg', '.tif','.tiff', '.bmp')
    files = [f for f in os.listdir(folder_path) if f.lower().endswith(valid_extensions)]
    files.sort()

    total_pages = len(files)

    # Extract journal name from the base folder path
    journal_name = os.path.basename(base_folder) 

    # Current date and time
    now = datetime.now()
    date_str = now.strftime("%d-%m-%Y") 
    time_str = now.strftime("%H:%M:%S")
    # datetime_str = now.strftime("%Y%m%d_%H%M%S")

    # ── Check for existing temp file ──
    # json_filename = f"ocrData_{safe_model_name}_{journal_name}.json"
    json_filename = f"ocrData_{journal_name}.json"
    results_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp")
    json_filepath = os.path.join(results_path, json_filename)

    existing_ocr_map = {}
    if os.path.exists(json_filepath):
        print(f"  Found existing ocrData for '{journal_name}' — reusing ocrText, updating filePaths...")
        try:
            with open(json_filepath, "r", encoding="utf-8") as f:
                existing_data = json.load(f)
            # Build map: fileName → ocrText
            for entry in existing_data.get("entries", []):
                file_name = entry.get("fileName", "")
                ocr_text  = entry.get("ocrText", "")
                if file_name and ocr_text:
                    existing_ocr_map[file_name] = ocr_text
            print(f"  Loaded {len(existing_ocr_map)} existing OCR entries")
        except Exception as e:
            print(f"  Failed to load existing ocrData: {e} — starting fresh")

    # Build entries list
    entries = []
    for file_name in files:
        file_path = os.path.join(folder_path, file_name)
        entries.append({
            "fileName": file_name,
            "filePath": os.path.abspath(file_path),
            "ocrText": existing_ocr_map.get(file_name, "")
        })

    structure_path = os.path.join(base_folder, "structure.yml") 

    # Build the JSON structure
    ocr_data = {
        "journalName": journal_name,
        "date": date_str,
        "time": time_str,
        "totalPages": total_pages,
        "structurePath": os.path.abspath(structure_path) if os.path.exists(structure_path) else None,
        "entries": entries
    }

    # Create output JSON file 
    # json_filename = f"ocrData_{safe_model_name}_{journal_name}.json"
    json_filename = f"ocrData_{journal_name}.json"
    results_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp") 
    json_filepath = os.path.join(results_path, json_filename) 

    with open(json_filepath, "w", encoding="utf-8") as f:
        json.dump(ocr_data, f, indent=4, ensure_ascii=False)

    print(f"Created: {json_filepath}") 
    print(f"Total pages found: {total_pages}")

    return json_filepath

def save_metadata_to_output(metadata_filepath, base_folder):
    """
    Copies the metadata JSON from temp/ to output/ with a timestamped name.
    """
    journal_name = os.path.basename(base_folder)
    datetime_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results")  
    os.makedirs(output_dir, exist_ok=True)  

    output_filename = f"{journal_name}.json"  
    output_filepath = os.path.join(output_dir, output_filename) 

    shutil.copy2(metadata_filepath, output_filepath)

    print(f"Metadata saved to: {output_filepath}") 
    return output_filepath 

# if __name__ == "__main__":

    # # Testing code for initializing OCR JSON file: 
    # json_filepath = create_ocr_json("Input/ajil0120no1")   
    # print(f"JSON file created at: {json_filepath}")
