import yaml

from .llm import get_page_number
from .ocr import extract_text
from .toc_extractor import load_json, save_json 



def get_last_native_page(structure_path): 
    """
    Reads structure.yml and returns the native page number of the last entry.

    Args:
        structure_path: Path to structure.yml

    Returns:
        int or str: The native page number of the last entry, or None on failure
    """
    with open(structure_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) 

    pages = data.get("pages", [])

    if not pages:
        print("No pages found in structure.yml")
        return None

    last_native = pages[-1].get("native")
    print(f"  Last page native: {last_native}")

    return last_native


def get_page_offset_from_split(split_issue):
    """
    Calculates page offset from split_issue data.
    offset = end_page (file id) - end_page_native (printed number)
    """
    end_page        = split_issue["end_page"]
    end_page_native = split_issue["end_page_native"]

    try:
        offset = end_page - int(end_page_native)

        print(f"\n  end_page (file id): {end_page}")
        print(f"  end_page_native (printed): {end_page_native}")
        print(f"  Page offset: {offset}")
        return offset
    except (ValueError, TypeError):
        print(f"  Could not calculate offset — end_page_native '{end_page_native}' is not an integer")
        return 0