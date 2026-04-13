import argparse
import json
import pandas as pd
from pathlib import Path

def process_json_to_excel(folder_path: str, output_filename: str):
    folder = Path(folder_path)

    # 1. Validate the directory
    if not folder.is_dir():
        print(f"Error: The path '{folder_path}' is not a valid directory.")
        return

    all_data = []

    # Helper function to expand the nested token dictionaries into their own columns
    def flatten_tokens(d):
        if 'tokens_llm' in d and isinstance(d['tokens_llm'], dict):
            # Extract inner keys and merge them into the main dictionary, then delete the original nested dict
            d.update(d.pop('tokens_llm'))
            
        if 'tokens_ocr' in d and isinstance(d['tokens_ocr'], dict):
            d.update(d.pop('tokens_ocr'))
            
        return d

    # 2. Iterate through all .json files in the folder
    for json_file in folder.glob("*.json"):
        try:
            with open(json_file, 'r', encoding='utf-8') as f:
                data = json.load(f)

                # Scenario A: The JSON is a list of dictionaries (multiple rows)
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            item = flatten_tokens(item) # Flatten before appending
                            all_data.append(item)
                            
                # Scenario B: The JSON is a single dictionary (one row)
                elif isinstance(data, dict):
                    data = flatten_tokens(data) # Flatten before appending
                    all_data.append(data)
                    
                else:
                    print(f"Warning: '{json_file.name}' does not contain a standard dictionary or list. Skipping.")

        except json.JSONDecodeError:
            print(f"Error: Could not decode '{json_file.name}'. Ensure it is valid JSON.")
        except Exception as e:
            print(f"Error processing '{json_file.name}': {e}")

    # 3. Check if we actually found any data
    if not all_data:
        print(f"No valid JSON data found in '{folder_path}' to write to Excel.")
        return

    # 4. Convert to DataFrame and Export
    try:
        df = pd.DataFrame(all_data)
        
        # --- NEW: Replace any missing data (NaN) with 0 ---
        df = df.fillna(0) 
        
        df.to_excel(output_filename, index=False)
        print(f"Success! Compiled {len(df)} rows from JSON files into '{output_filename}'.")
    except Exception as e:
        print(f"Error saving to Excel: {e}")

if __name__ == "__main__":
    # Set up command-line arguments
    parser = argparse.ArgumentParser(description="Compile all JSON files in a directory into a single Excel file.")
    parser.add_argument("folder", help="The path to the folder containing your JSON files.")
    parser.add_argument("-o", "--output", default="compiled_data.xlsx", help="The name of the output Excel file (default: compiled_data.xlsx).")

    args = parser.parse_args()

    process_json_to_excel(args.folder, args.output)