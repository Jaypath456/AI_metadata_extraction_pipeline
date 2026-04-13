import os
from pathlib import Path
import tempfile
import cv2
import numpy as np
import pytesseract
from PIL import Image
from ollama import chat
from datetime import datetime
import subprocess
import base64
from PIL import Image as PILImage

# ── In-memory log store ───────────────────────────────────────────────────────

_logs = []

_current_journal = ""

def set_journal(journal_name: str) -> None:
    global _current_journal
    _current_journal = journal_name


def log_error(source: str, message: str, image: str = "", journal: str = "", details: str = "") -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"{timestamp}  |  ERROR  |  [{source}]  |  journal={journal}  |  image={os.path.basename(image)}  |  {message}"
    if details:
        entry += f"  |  {details}"
    _logs.append(entry)
    print(f"    LOG: {entry}")


def log_warning(source: str, message: str, image: str = "", journal: str = "", details: str = "") -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"{timestamp}  |  WARNING  |  [{source}]  |  journal={journal}  |  image={os.path.basename(image)}  |  {message}"
    if details:
        entry += f"  |  {details}"
    _logs.append(entry)
    print(f"    LOG: {entry}")


def save_logs(output_dir: str, journal_name: str) -> str:
    """
    Saves in-memory logs to a journal-specific log file.
    Each run creates a new file named logs_{journal}_{datetime}.txt
    """
    os.makedirs(output_dir, exist_ok=True)

    datetime_str = datetime.now().strftime("%b%d_%H-%M")
    log_filename = f"logs_{journal_name}_{datetime_str}.txt"
    log_path = os.path.join(output_dir, log_filename)

    with open(log_path, "w", encoding="utf-8") as f:
        f.write(f"── Run: {journal_name}  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ──\n\n")
        if _logs:
            f.write("\n".join(_logs))
            f.write("\n")
        else:
            f.write("  No errors or warnings.\n")

    print(f"\n  Logs saved to: {log_path}")
    return log_path


def configure_tesseract():
    env_tesseract = os.getenv("TESSERACT_CMD", "").strip()
    env_tessdata = os.getenv("TESSDATA_PREFIX", "").strip()
    candidate_paths = []

    if env_tesseract:
        candidate_paths.append(Path(env_tesseract))

    candidate_paths.extend(
        [
            Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
            Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        ]
    )

    for candidate in candidate_paths:
        if candidate.exists():
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            tessdata_dir = candidate.parent / "tessdata"
            expected_traineddata = tessdata_dir / "eng.traineddata"
            env_tessdata_path = Path(env_tessdata) if env_tessdata else None
            env_traineddata = env_tessdata_path / "eng.traineddata" if env_tessdata_path else None

            if tessdata_dir.exists() and expected_traineddata.exists():
                if not env_tessdata_path or not env_traineddata.exists():
                    os.environ["TESSDATA_PREFIX"] = str(tessdata_dir) + os.sep
                    print(f"Using TESSDATA_PREFIX: {os.environ['TESSDATA_PREFIX']}")
                else:
                    os.environ["TESSDATA_PREFIX"] = str(env_tessdata_path) + os.sep
                    print(f"Using TESSDATA_PREFIX from environment: {os.environ['TESSDATA_PREFIX']}")
            print(f"Using Tesseract executable: {candidate}")
            return str(candidate)

    current_cmd = getattr(pytesseract.pytesseract, "tesseract_cmd", "tesseract")
    if env_tessdata:
        print(f"Using TESSDATA_PREFIX from environment: {env_tessdata}")
    print(f"Using Tesseract executable from PATH: {current_cmd}")
    return current_cmd 

configure_tesseract() 

def extract_text_tesseract(image_input, preprocess=False):
    image_obj = None
    # preprocess = False 

    try: 
        if isinstance(image_input, str):
            if not os.path.exists(image_input):
                return ""
            if preprocess:
                img = cv2.imread(image_input)
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                _, img_processed = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)
                image_obj = Image.fromarray(img_processed)
            else:
                image_obj = Image.open(image_input)
        elif isinstance(image_input, Image.Image):
            if preprocess:
                rgb_image = image_input.convert('RGB')
                open_cv_image = cv2.cvtColor(np.array(rgb_image), cv2.COLOR_RGB2BGR)
                gray = cv2.cvtColor(open_cv_image, cv2.COLOR_BGR2GRAY)
                _, img_processed = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)
                image_obj = Image.fromarray(img_processed)
            else:
                image_obj = image_input

        if image_obj:
            # custom_config = r'--oem 3 --psm 6'
            custom_config = r'--oem 3 --psm 4'
            return pytesseract.image_to_string(image_obj, config=custom_config)
        return ""
    except Exception as e:
        log_error("Tesseract OCR", "OCR failed", image=str(image_input), journal=_current_journal, details=str(e))
        print(f"    Tesseract OCR error: {e}") 
        return ""
    

import re

def is_scrap_ocr(text: str) -> bool:
    """
    Detects if OCR output contains too much noise/garbage.
    Returns True if output looks like scrap.
    """
    if not text.strip():
        return True

    lines = text.strip().splitlines()
    scrap_lines = 0
    total_lines = 0

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        total_lines += 1

        # ── Detect dot leader garbage ──
        # Repeated characters like "eee", "EEE", "cece", "aaaa"
        if re.search(r'(.)\1{3,}', stripped):  # same char 4+ times in a row
            scrap_lines += 1
            continue

        # Long sequences of dots mixed with random chars
        if re.search(r'[.\s]{5,}[a-z]{1,3}[.\s]{5,}', stripped, re.IGNORECASE):
            scrap_lines += 1
            continue

        # High ratio of non-alphanumeric characters
        total = len(stripped)
        non_alpha = sum(1 for c in stripped if not c.isalnum() and c not in " ,.-:;'\"()[]&")
        if total > 10 and (non_alpha / total) > 0.6:
            scrap_lines += 1

    if total_lines == 0:
        return True

    scrap_ratio = scrap_lines / total_lines 
    print(f"    Scrap ratio: {scrap_ratio:.2f} ({scrap_lines}/{total_lines} lines)")
    return scrap_lines >= 1  


# 1. Add one more os.path.dirname() to reach the root 'INTEGRATED-HEIN' directory
_keys_path = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 
    "api_keys.local"
)

# Load API keys from local file
if os.path.exists(_keys_path):
    with open(_keys_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ[key.strip()] = value.strip()


model_name = os.getenv("MODEL_NAME_OCR")
api_key = os.getenv("API_KEY")
base_url = os.getenv("BASE_URL_OCR")
 
ocr_in_tokens = 0
ocr_out_tokens = 0
ocr_calls = 0
ocr_calls_fails = 0

from openai import OpenAI

# client = OpenAI(
#     api_key="tgp_v1_ZE17Dd70YCHDqkfpkIbF3jndQ_MoG0jdt4dRRLzrPQE",
#     base_url="https://api.together.xyz/v1"
# )
client = OpenAI(
    api_key=api_key,
    base_url=base_url
)

# OCR_MODEL = "Qwen/Qwen3-Next-80B-A3B-Instruct"

def extract_text(image_input, preprocess=False) -> str:
    """
    Extracts text from an image using vision LLM via Together API.
    Accepts a file path string or PIL Image object.
    preprocess parameter kept for backward compatibility but unused.
    """

    global ocr_in_tokens, ocr_out_tokens, ocr_calls, ocr_calls_fails

    # Tesseract check for empty page 
    # ocr_output = extract_text_tesseract(image_input, preprocess=preprocess)
    
    # if not ocr_output.strip():
    #     print("    Tesseract OCR returned empty text, falling back.") 
    #     return ocr_output 
    
    
    # scrap = is_scrap_ocr(ocr_output)
    # print(f"    Scrap detection: {scrap}")  

    # if scrap: 
    #     print("    Tesseract OCR output looks like scrap, falling back to vision LLM.")  
    # else: 
    #     return ocr_output 
    
    # print(ocr_output) 
    # if not ocr_output.strip():
    #     print("Tesseract OCR returned empty text, falling back.")
    #     return ocr_output 

    # ── Resolve image path ──
    if isinstance(image_input, str):
        if not os.path.exists(image_input):
            return ""
        image_path = image_input
    elif isinstance(image_input, Image.Image):
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            image_input.save(tmp.name)
            image_path = tmp.name
    else:
        return ""

    # # ── Encode image as base64 ──
    # with open(image_path, "rb") as img_file:
    #     b64_image = base64.b64encode(img_file.read()).decode("utf-8")

    print(f"      Running OCR on {image_input} using model {model_name}...") 

    # prompt_text = "Extract the text in the image."            # For DeepSeek-ocr
    prompt_text = "Extract all text from this image exactly as it appears. Return only the extracted text, no explanations."  # For Qwen3-vl

    try: 

        with open(image_path, "rb") as img_file:
            b64_image = base64.b64encode(img_file.read()).decode("utf-8") 
            
        response = client.chat.completions.create(
        # response = chat(
            # model=OCR_MODEL,  # deepseek-ocr
            model=model_name,   
            messages=[
                {
                    "role": "user",

                    # For API: content can be text + image_url 
                    "content": [
                        {"type": "text", "text": prompt_text},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_image}"}}
                    ]

                    # # For Ollama: content is a single string with embedded base64 image
                    # "content": prompt_text,
                    # "images":  [image_path]  
                }
            ],
            # options={"temperature": 0},     # Works with Ollama 
            # temperature=0,                  # Works with API 
            # timeout=60       # Only works with API (not Ollama) # Set a timeout for the OCR operation 
            max_tokens=4096                 #  Works with API 

            # keep_alive="1m"    # Only works with Ollama (not API) # Keep the container alive for 1 min to speed up subsequent OCR calls on the same journal 
        )

        # Extract the token usage
        ocr_in_tokens += response.usage.prompt_tokens
        ocr_out_tokens += response.usage.completion_tokens
        ocr_calls += 1

        # print(f"OCR In Token: {ocr_in_tokens} --- Out Token: {ocr_out_tokens}") 


        return response.choices[0].message.content.strip() 
        # return response.message.content.strip() 
    
    except Exception as e:
        log_error("OCR", "OCR failed", image=str(image_input), journal=_current_journal, details=str(e))
        print(f"    OCR error: {e}") 
        # return ocr_output 
        ocr_calls_fails += 1 
        return extract_text_tesseract(image_input, preprocess=preprocess)


if __name__ == "__main__":

    # Testing code for OCR extraction:
    # directory_sample = "../../Input/ajil0120no1/png/0001.png"
    directory_sample = "../../Input/modlr0089no1/png/0003.png"
    ocr_output = extract_text(directory_sample, preprocess=True)
    print(ocr_output)
