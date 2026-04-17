import json
import re
import base64
import os 
from ollama import chat  
from .ocr import log_error, _current_journal 
from openai import OpenAI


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



# model_name = "qwen3.5:9b" 
model_name = os.getenv("MODEL_NAME")
api_key = os.getenv("API_KEY")
base_url = os.getenv("BASE_URL")

print(model_name) 
safe_model_name = re.sub(r"[^A-Za-z0-9._-]+", "_", model_name)


client = OpenAI(
    api_key= api_key,  
    base_url=base_url
)

llm_in_tokens = 0
llm_out_tokens = 0
llm_calls = 0
llm_calls_fails = 0

def _call_llm(system_prompt, user_content, image_path=None):

    global llm_in_tokens, llm_out_tokens, llm_calls, llm_calls_fails

    """
    Internal helper to call the LLM and return the raw response string.
    Optionally accepts an image_path to include as vision input.
    """
    user_message = {"role": "user", "content": user_content}

    # Add image if provided
    if image_path and os.path.exists(image_path):
        with open(image_path, "rb") as img_file:
            b64_image = base64.b64encode(img_file.read()).decode("utf-8")
        user_message["content"] = [
            {"type": "text",      "text": user_content},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_image}"}}
        ]

    try: 
        response = client.chat.completions.create(
        # response = chat( 
            # model="Qwen/Qwen3.5-9B", 
            # model="placeholder",
            # model="openai/gpt-oss-120b",    # openai/gpt-oss-20b
            # model=model_name,  
            # model="Qwen/Qwen3.5-397B-A17B", 
            model=model_name,
            messages=[
                # For API Calls 
                {"role": "system", "content": system_prompt},
                user_message

                # # For Ollama Calls
                # {"role": "system", "content": system_prompt},
                # {
                #     "role": "user", 
                #     "content": user_content,
                #     "images":  [image_path]  
                # }
            ],
            # options={"temperature": 0},     # Works with Ollama 
            # options={
            #     # "temperature": 0,
            #     "num_predict": 4096  # ← increase from default to handle large TOCs
            # },
            # temperature=0,                  # Works with API 
            max_tokens=4096                 #  Works with API 
            # timeout=60       # Only works with API (not Ollama) # Set a timeout for the OCR operation 
            # keep_alive="1m"   # Only works with Ollama (not API) # Keep the container alive for 1 min to speed up subsequent OCR calls on the same journal 
        )

        raw = response.choices[0].message.content.strip() 
        # raw = response.message.content.strip() 

        # Extract the token usage
        llm_in_tokens += response.usage.prompt_tokens
        llm_out_tokens += response.usage.completion_tokens
        llm_calls += 1

        # print(f"LLM In Token: {llm_in_tokens} --- Out Token: {llm_out_tokens}") 

        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
            raw = raw.rsplit("```", 1)[0]
            raw = raw.strip()

        return raw
    except Exception as e:
        log_error(
            "LLM",
            "API call failed",
            image=str(image_path) if image_path else "",
            journal=_current_journal,
            details=str(e)
        )
        llm_calls_fails += 1
        print(f"    LLM error: {e}")
        return ""


# def _call_llm_multiple_images(system_prompt, user_content, image_paths=None):
#     """
#     Internal helper to call the LLM with multiple images.
#     image_paths: list of file paths e.g. ["/path/a.png", "/path/b.png"]
#     """
#     # Filter to only existing files
#     valid_images = [p for p in (image_paths or []) if p and os.path.exists(p)]

#     try:
#         response = chat(
#             model=model_name,
#             messages=[
#                 {"role": "system", "content": system_prompt},
#                 {
#                     "role":    "user",
#                     "content": user_content,
#                     "images":  valid_images  # ← list of paths
#                 }
#             ],
#             keep_alive="1m"
#         )

#         raw = response.message.content.strip()

#         if raw.startswith("```"):
#             raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
#             raw = raw.rsplit("```", 1)[0]
#             raw = raw.strip()

#         return raw
#     except Exception as e:
#         log_error(
#             "LLM",
#             "API call failed",
#             image=str(image_paths),
#             journal=_current_journal,
#             details=str(e)
#         )
#         print(f"    LLM error: {e}")
#         return ""
    

    
# def _call_llm(system_prompt, user_content, image_path=None): 
#     """
#     Internal helper to call the LLM and return the raw response string.
#     """

#     add_instructions = "If you dont know then dont hallucinate, just say null or None. Returning anything other than valid JSON will crash the pipeline.\n\n" 

#     response = client.chat.completions.create( 
#         # model= "google/gemma-3n-E4B-it", 
#         model= "Qwen/Qwen3-Next-80B-A3B-Instruct", 
#         messages=[
#             # {"role": "system", "content": add_instructions + system_prompt},
#             {"role": "system", "content": system_prompt}, 
#             {"role": "user", "content": user_content}
#         ]
#     )

#     raw =  response.choices[0].message.content.strip()

#     # Clean up markdown code fences if present 
#     if raw.startswith("```"):
#         raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
#         raw = raw.rsplit("```", 1)[0]
#         raw = raw.strip()

#     return raw 


# def _call_llm(system_prompt, user_content):
#     """
#     Internal helper to call the LLM and return the raw response string.
#     """
#     response = chat(
#         model=model_name,
#         messages=[
#             {"role": "system", "content": system_prompt},
#             {"role": "user", "content": user_content}
#         ]
#     )

#     raw = response.message.content.strip()

#     # Clean up markdown code fences if present 
#     if raw.startswith("```"):
#         raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
#         raw = raw.rsplit("```", 1)[0]
#         raw = raw.strip()

#     return raw  

# "You are part of a development pipeline. "
#         "Returning anything other than valid JSON will crash the pipeline.\n\n"
#         "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
#         "TASK: Extract all articles/entries from this Table of Contents text.\n\n"
#         "For each entry extract:\n"
#         "  - id: The full article title including author name if present\n"
#         "  - page: The page number associated with that entry\n\n"



def is_english_journal(ocr_text, image_path=None):
    """
    Determines if the journal content is in English.
    Returns (bool, raw_response)
    """
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "You will receive OCR text and optionally an image of a journal page.\n\n"
        "TASK: Is the primary language of this journal page ENGLISH?\n\n"
        "Answer YES if:\n"
        "  - The main body text is written in English\n"
        "  - Most headings, titles and content are in English\n\n"
        "Answer NO if:\n"
        "  - The main body text is in another language (e.g. French, Spanish, Romanian, Arabic)\n"
        "  - Only minor elements like author names or citations are in English\n\n"
        "RULES:\n"
        "  - Respond with ONLY YES or NO\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Is the primary language of this page English?\n\n{ocr_text}",
        image_path=image_path
    )

    return raw.strip().upper().startswith("YES"), raw

def is_english_toc_page(ocr_text, image_path=None):
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "TASK: Is this TABLE OF CONTENTS page written primarily in ENGLISH?\n\n"
        "Answer YES if:\n"
        "  - The MAJORITY of article titles listed are in English\n"
        "  - Even if some titles are in another language, if most are English — answer YES\n"
        "  - The TOC contains a significant portion of English content\n\n"
        "Answer NO if:\n"
        "  - The MAJORITY of article titles are in another language (e.g. Portuguese, Spanish, French)\n"
        "  - Only page numbers or author names happen to be in English\n"
        "  - Almost all titles are non-English\n\n"
        "RULES:\n"
        "  - Respond with ONLY YES or NO\n"
        "  - When in doubt, prefer YES if at least half the titles are English\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Is the majority of this TOC page in English?\n\n{ocr_text}",
        image_path=image_path
    )

    return raw.strip().upper().startswith("YES"), raw


def extract_article_fields_non_english(ocr_text, image_path=None):
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Extract the article title and authors from the text below.\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with keys: title, title_english, authors\n"
        "  - title: The article title in its original language\n"
        "  - title_english: The English title if the article has one, otherwise null\n"
        "    (Some articles have both a native language title AND an English title on the page)\n"
        "  - authors: A list of author names, each as a string\n"
        "  - Use null for any field you cannot find\n"
        "  - Do NOT include journal name, volume, or issue as the title\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT (bilingual article):\n"
        '{"title": "Título em Português", "title_english": "Title in English", "authors": ["John Smith"]}\n\n'
        "EXAMPLE OUTPUT (English only):\n"
        '{"title": "The Rise of International Law", "title_english": null, "authors": ["John Smith"]}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"title": None, "title_english": None, "authors": None}

    return result, raw



def get_toc_articles(ocr_text, image_path=None):
    """
    Extract all articles from TOC with title, authors and page number.

    Returns:
        (list, str): (parsed list, raw LLM response)
    """
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        # "TASK: Extract all articles from this Table of Contents.\n\n". # OLD
        "TASK: Extract ALL entries from this Table of Contents including articles, editor, notes, comments, and any other named sections.\n\n" # NEW
        "For each article extract:\n"
        "  - title: The full article title as a string\n"
        "  - authors: A list of author names, each as a string\n"
        "  - page: The page number associated with that entry as an integer\n\n"
        # "RULES:\n"
        # "  - Return ONLY a JSON array of objects with keys: title, authors, page\n"
        # "  - Use null for any field you cannot find\n"
        # "  - Do NOT include journal name, volume, issue number, or section headers as entries\n"
        # "  - Do NOT wrap in markdown code fences or add any explanation\n"
        # "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT:\n"
        '[{"title": "The Rise and Fall of International Law", "authors": ["John Smith"], "page": 1}]\n'
    )

    # raw = _call_llm_multiple_images(
    #     system_prompt,
    #     f"Below is the OCR text of the Table of Contents. The images of the same page is also attached — use BOTH.\n\nTOC TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
    #     image_paths=image_paths
    # )
    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision. Visual cues like large bold titles and author names below them are strong signals.\n\nPAGE TEXT:\n-----------------\n{ocr_text}\n-----------------\n",
        image_path=image_path 
    )

    try:
        result = json.loads(raw)
        if not isinstance(result, list):
            result = []
    except json.JSONDecodeError:
        result = []

    return result, raw


def is_title_page(ocr_text, title, image_path=None):
    """
    Asks LLM if this page is the title page of a journal issue.

    Returns:
        tuple: (bool, str) - True if title page, False otherwise, plus raw response
    """

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        f"TASK: Is this the FRONT COVER / TITLE PAGE of the journal '{title}'?\n\n"
        "Answer YES if you see:\n"
        f"  - The journal title '{title}' displayed prominently (REQUIRED)\n"
        "  - Volume or issue number\n"
        "  - Year or date\n"
        "  - May include a list of article titles WITHOUT page numbers\n"
        "  - May include a university seal or logo\n\n"
        "Answer NO if:\n"
        "  - The journal title is missing\n"
        "  - Articles are listed WITH PAGE NUMBERS (that's a table of contents, contents, in this issue)\n"
        "  - It's the start of an article — even if the journal name appears on the page, if there is an article title, author name, abstract, or body text, it is NOT a title page\n\n"
        "RULES:\n"
        "  - Respond with ONLY YES or NO\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Is this the front cover / title page of '{title}'?\n\n{ocr_text}",
        image_path=image_path
    )

    return raw.strip().upper().startswith("YES"), raw


def is_editor_page(ocr_text, image_path=None):
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Determine if this is an EDITOR'S PAGE and extract the title and authors.\n\n"
        "An editor's page includes:\n"
        "  - Letter from the Editor\n"
        "  - Editor's Note\n"
        "  - Editors Note\n"
        "  - From the Editor\n"
        "  - Editor's Letter\n"
        "  - Introductory text signed by an Editor-in-Chief or Managing Editor\n"
        "  - Introductory text signed by an Editor-in-Chief or Managing Editor\n"
        "  - The letter must be present in the editor note\n\n"
        "This is NOT an editor's page:\n"
        "  - A regular article with an author (not an editor)\n"
        "  - A title page or front cover\n"
        "  - A table of contents\n"
        "  - A list of editorial board members (masthead)\n"
        "  - A mention of it.\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with keys: isEditorPage, title, authors\n"
        "  - isEditorPage: true or false\n"
        "  - title: The title of the editor's page or null if not an editor's page\n"
        "  - It should be a decicated page not a small mention of it.\n"
        "  - authors: A list of author/editor names who signed the page, or [] if none found\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "  - Volume & Issue Numbers are not title of an Editor Page\n\n"
        "EXAMPLE OUTPUT (if editor's page):\n"
        '{"isEditorPage": true, "title": "Editors Note: Something", "authors": ["Rebecca Yant", "Max Kobernick"]}\n\n'
        "EXAMPLE OUTPUT (if not editor's page):\n"
        '{"isEditorPage": false, "title": null, "authors": []}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Is this an editor's letter or note? Extract the title and authors if so.\n\n{ocr_text}",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
        if "authors" not in result:
            result["authors"] = []
    except json.JSONDecodeError:
        result = {"isEditorPage": False, "title": None, "authors": []}

    return result, raw


def is_english_title(title: str) -> bool:
    """Quick check if a title appears to be in English."""
    if not title:
        return False

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "TASK: Is this article title written in English?\n\n"
        "Answer YES if the title is in English.\n"
        "Answer NO if the title is in another language.\n\n"
        "RULES:\n"
        "  - Respond with ONLY YES or NO\n"
    )

    raw = _call_llm(system_prompt, f"Is this title in English?\n\n{title}")
    return raw.strip().upper().startswith("YES")


def get_article_title_from_page(ocr_text, image_path=None):
    """
    Extracts the actual article title from the page — regardless of language.
    Used to correct generic TOC labels like 'Translations', 'Continued', etc.
    """
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "TASK: Extract the ARTICLE TITLE from this page.\n\n"
        "The title is the main heading at the top of the article — it may be in any language.\n"
        "If the article has both a native language title AND an English title, return the English one.\n"
        "If only a non-English title exists, return that.\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with key: title\n"
        "  - title: The article title string, or null if not found\n"
        "  - Do NOT wrap in markdown code fences\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT:\n"
        '{"title": "The Rise and Fall of International Law"}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Extract the article title from this page.\n\n{ocr_text}",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
        return result.get("title")
    except json.JSONDecodeError:
        return None
    


def get_english_title_for_article(ocr_filepath, file_page, ocr_text=None, image_path=None):
    """
    For non-English journals — checks if an article has an English title on its first page.
    Many journals include both native language and English titles.
    
    Returns: English title string or None
    """
    if not ocr_text and not image_path:
        return None

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive OCR text and an image of an article's first page.\n\n"
        "TASK: Find the ENGLISH title of this article if one exists.\n\n"
        "Many non-English journals include:\n"
        "  - An English title alongside the native language title\n"
        "  - A translated title in a subtitle or footnote\n"
        "  - Both versions on the first page\n\n"
        "Return the English title if found, null if the article only has a non-English title.\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with key: englishTitle\n"
        "  - englishTitle: The English title string, or null if not found\n"
        "  - Do NOT wrap in markdown code fences\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT (English title found):\n"
        '{"englishTitle": "The Promise and Peril of AI for People with Disabilities"}\n\n'
        "EXAMPLE OUTPUT (no English title):\n"
        '{"englishTitle": null}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Find the English title of this article if one exists.\n\n{ocr_text or ''}",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
        return result.get("englishTitle")
    except json.JSONDecodeError:
        return None


def is_introduction_page(ocr_text, journal_title=None, image_path=None):
    
    title_hint = f" The journal's full title is '{journal_title}'." if journal_title else ""

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        f"TASK: Determine if this is an INTRODUCTION PAGE of a journal issue.{title_hint}\n\n"
        "An introduction page includes:\n"
        "  - A page titled 'Introduction' with introductory text about the issue\n"
        "  - A page titled 'About [Journal Name or Abbreviation]' describing the journal\n"
        "  - A page titled 'Foreword' or 'Preface' introducing the issue (not signed by an editor)\n"
        "  - A page that introduces the issue's theme, scope, or content\n\n"
        "This is NOT an introduction page:\n"
        "  - An editor's note or letter signed by an editor\n"
        "  - A table of contents\n"
        "  - A title page or front cover\n"
        "  - A list of editorial board members (masthead)\n"
        "  - The first page of a regular article\n"
        "  - A continuation page of an article (has a page number in header/footer, running title, or footnotes)\n"
        "  - A page with a running header showing author names\n"
        "  - A small mention or excerpt — it must be a dedicated page\n"
        "  - Body text that happens to summarize other articles — it must have 'Introduction', 'Foreword', or 'About [Journal]' as a clear heading at the TOP\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with keys: isIntroductionPage, title\n"
        "  - isIntroductionPage: true or false\n"
        "  - title: The title of the introduction page (e.g. 'Introduction', 'About SDLP') or null\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT (if introduction page):\n"
        '{"isIntroductionPage": true, "title": "Introduction"}\n\n'
        "EXAMPLE OUTPUT (if not introduction page):\n"
        '{"isIntroductionPage": false, "title": null}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Is this a dedicated introduction page for a journal issue?\n\n{ocr_text}",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"isIntroductionPage": False, "title": None}

    return result, raw


def is_new_article(ocr_text, image_path=None):
    """
    Asks LLM if this page is the start of a new article.

    Returns:
        bool: True if new article, False otherwise
    """

    # system_prompt = (
    #     "You are part of a development pipeline. "
    #     "Returning anything other than YES or NO will crash the pipeline.\n\n"
    #     "TASK: Is this the FIRST page of a new article in a journal?\n\n"
    #     "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
    #     "A first page of a new article MUST have:\n"
    #     "  - An article title prominently displayed\n"
    #     "  - Author name(s) below the title\n"
    #     "  - The beginning of an abstract, introduction, or body text\n\n"
    #     "A first page of a new article OFTEN has:\n"
    #     "  - A DOI or footnote with article metadata\n"
    #     "  - An institutional affiliation for the authors\n\n"
    #     "This is NOT a first page of an article:\n"
    #     "  - A title page or front matter with editorial board, publisher info, or copyright notices\n"
    #     "  - A table of contents or index page\n"
    #     "  - A continuation of text with no new title/author at the top\n"
    #     "  - A blank, advertisement, or subscription page\n\n" 
    #     "IMPORTANT: A page must have BOTH a title AND author name(s) to be a first page.\n\n"
    #     "RULES:\n"
    #     "  - Respond with ONLY the word YES or NO\n" 
    #     "  - Do NOT explain or add any other text\n" 
    # )

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "TASK: Is this the FIRST page of a new article in a journal?\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "A first page of a new article MUST have:\n"
        "  - An article title prominently displayed\n"
        "  - Author name(s) below the title\n"
        "  - The beginning of an abstract, introduction, or body text\n\n"
        "A first page of a new article OFTEN has:\n"
        "  - A DOI or footnote with article metadata\n"
        "  - An institutional affiliation for the authors\n\n"
        "This is NOT a first page of an article:\n"
        "  - A title page or front matter with editorial board, publisher info, or copyright notices\n"
        "  - A title page or front matter with editorial board, publisher info, or copyright notices\n"
        "  - A table of contents or index page\n"
        "  - A table of contents or index page\n"
        "  - A continuation of text with no new title/author at the top\n"
        "  - A continuation of text with no new title/author at the TOP of the page\n"
        "  - A blank, advertisement, or subscription page\n\n" 
        "  - A blank, advertisement, or subscription page\n"
        "IMPORTANT: A page must have BOTH a title AND author name(s) to be a first page.\n\n"
        "  - A page that starts with a section heading (like 'III.' or 'Introduction') — "
        "these are continuations of an existing article, not a new one\n"
        "  - A page showing numbered outline entries or sub-sections with page numbers\n\n"
        "CRITICAL: The author name MUST appear on THIS page directly under the title. "
        "If you only see a section heading or roman numeral outline entry at the top, answer NO.\n\n"
        "RULES:\n"
        "  - Respond with ONLY the word YES or NO\n" 
        "  - Do NOT explain or add any other text\n" 
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision. Visual cues like large bold titles and author names below them are strong signals.\n\nPAGE TEXT:\n-----------------\n{ocr_text}\n-----------------\n",
        image_path=image_path
    )

    return raw.strip().upper().startswith("YES") 

def is_article_start(ocr_text, image_path=None):
    """
    More permissive variant of is_new_article — used by scan_first_article
    to find the very first article in a journal.
    Allows section headers like 'ARTICLES', 'NOTES', 'COMMENTS' above the title.
    """

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "TASK: Is this the FIRST page of an article in a journal?\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "A first page of an article MUST have:\n"
        "  - An article title prominently displayed\n"
        "  - Author name(s) on the same page below the title\n"
        "  - The beginning of body text, abstract, or a table of contents for that article\n\n"
        "A first page of an article OFTEN has:\n"
        "  - A DOI or footnote with article metadata\n"
        "  - An institutional affiliation for the authors\n"
        "  - A section label like 'ARTICLES', 'NOTES', 'COMMENTS', 'ESSAY' above the title — this is OK\n\n"
        "This is NOT a first page of an article:\n"
        "  - A letter from the editor, editor's note, foreword, preface, or editorial\n"
        "  - A journal-level table of contents listing multiple articles with page numbers\n"
        "  - A title page or front cover of the entire journal issue\n"
        "  - An editorial board, masthead, or copyright page\n"
        "  - A continuation of body text with no new title or author at the top\n"
        "  - A blank, advertisement, or subscription page\n"
        "  - A page that starts with a section heading (like 'III.' or 'Introduction') — "
        "these are continuations of an existing article, not a new one\n"
        "  - A page showing numbered outline entries or sub-sections with page numbers\n\n"
        "IMPORTANT: A page must have BOTH a title AND author name(s) to qualify.\n\n"
        "CRITICAL: The author name MUST appear on THIS page directly under the title. "
        "If you only see a section heading or roman numeral outline entry at the top, answer NO.\n\n"
        "RULES:\n"
        "  - Respond with ONLY YES or NO\n"
        "  - Do NOT explain or add any other text\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image is also attached — use BOTH to make your decision. Visual cues like large bold titles and author names below them are strong signals.\n\nPAGE TEXT:\n-----------------\n{ocr_text}\n-----------------\n",
        image_path=image_path
    )

    return raw.strip().upper().startswith("YES")



def extract_article_fields(ocr_text, image_path=None):
    """
    Extract article title and authors from article OCR text in a single LLM call.

    Args:
        ocr_text: The OCR text from article pages.

    Returns:
        (dict, str): (parsed result dict, raw LLM response)
    """

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Extract the article title and authors from the text below.\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with keys: title, authors\n"
        "  - title: The full article title as a string. If the article has both a non-English title and an English title, return the English title\n"
        "  - authors: A list of author names, each as a string\n"
        "  - Use null for any field you cannot find\n"
        "  - Do NOT include journal name, volume, or issue as the title\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT:\n"
        '{"title": "The Rise and Fall of International Law", "authors": ["John Smith", "Jane Doe"]}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"title": None, "authors": None}

    return result, raw

def extract_metadata_fields(ocr_text, pending_fields, image_path=None):
    """
    Extract multiple metadata fields in a single LLM call.

    Args:
        ocr_text: The OCR text from a journal page.
        pending_fields: dict of fields still needed, e.g.
            {
                "volume": "The volume number (e.g. \"89\")",
                "date": "The publication date (e.g. \"January 2026\")",
                "title": "The full journal title (e.g. \"The Modern Law Review\")",
                "issue_number": "The issue number (e.g. \"1\")"
            }

    Returns:
        (dict, str): (parsed result dict, raw LLM response)
    """

    # Build the fields description dynamically from pending_fields
    fields_list = "\n".join(
        f"  - {key}: {desc}" for key, desc in pending_fields.items() 
    )

    # Build example output with only the pending keys 
    example = {key: "<value>" for key in pending_fields}
    example_str = json.dumps(example)

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Extract the following metadata from the journal text below:\n"
        f"{fields_list}\n\n"
        "RULES:\n"
        f" - Return ONLY a JSON object with these keys: {', '.join(pending_fields.keys())}\n"
        "  - Use null for any field you cannot find\n"
        "  - Do NOT include any keys other than the ones listed above\n"
        "  - Do NOT wrap the JSON in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n" 
        "EXAMPLE OUTPUT:\n"
        f"{example_str}\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nJOURNAL TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    # print("fields_list: " + fields_list)
    # print("\n") 
    # print("example_str: " + example_str)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {key: None for key in pending_fields}

    return result, raw 

def extract_toc_page(ocr_text, image_path=None):  

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Is this text a Table of Contents (TOC) page from a journal?\n\n"
        "A Table of Contents page MUST have:\n"
        "  - Multiple article or section titles listed one after another\n"
        "  - Page numbers associated with those titles, typically at the end of the same line\n"
        "  - Page numbers should appear in ascending order across entries\n\n"
        "A Table of Contents page OFTEN has:\n"
        "  - Author names alongside the titles\n"
        "  - Short abstracts or descriptions under each entry\n"
        "  - An organized, repeating structure (title, author, page number)\n\n"
        "IMPORTANT: A continuation of a TOC is still a TOC, even without a heading or title saying 'Table of Contents'.\n\n"
        "NOT a Table of Contents: single articles, title pages, bibliographies, indexes, or header-only pages.\n\n"
        "RULES:\n"
        "  - Page Numbers must always be present\n"
        "  - Respond with ONLY the word YES or NO\n"
        "  - Do NOT explain, justify, or add any other text\n"
        "  - One word only: YES or NO\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    return raw

def extract_toc_page_strict(ocr_text, image_path=None):  

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than YES or NO will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Is this text a Table of Contents (TOC) page from a journal, It mostly has Volume, Issue, Publication Date\n\n"
        "A Table of Contents page MUST have:\n"
        "  - Journal Information like Title, Volume, Issue, Publication Date.\n"
        "  - Multiple article or section titles listed one after another\n"
        "  - Page numbers associated with those titles, typically at the end of the same line\n"
        "  - Page numbers should appear in ascending order across entries\n\n"
        "A Table of Contents page OFTEN has:\n"
        "  - Author names alongside the titles\n"
        "  - Short abstracts or descriptions under each entry\n"
        "  - An organized, repeating structure (title, author, page number)\n\n"
        "IMPORTANT: A continuation of a TOC is still a TOC, even without a heading or title saying 'Table of Contents'.\n\n"
        "NOT a Table of Contents: single articles, title pages, bibliographies, indexes, or header-only pages.\n"
        "NOT a Table of Contents: If the continuation of the TOC has article written after it.\n\n"
        "RULES:\n"
        "  - This is a STRICT TABLE OF CONTENT CHECKER AS THIS COULD BE SCANNING EXTRA PAGES. SO MAKE SURE YOU THINK TWICE THIS SHOULD NOT RETURN A TOC OF SOME ARTICLE\n"
        "  - Page Numbers must always be present\n"
        "  - Respond with ONLY the word YES or NO\n"
        "  - Do NOT explain, justify, or add any other text\n"
        "  - One word only: YES or NO\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    return raw

def extract_toc_page_with_issue(ocr_text, image_path=None):

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Determine if this page is a Table of Contents (TOC) and which issue it belongs to.\n\n"
        "A TOC page has:\n"
        "  - Multiple article or section titles listed one after another\n"
        "  - Page numbers at the end of each line in ascending order\n\n"
        "For the issue number:\n"
        "  - Look for 'Issue X', 'No. X', 'Number X' or similar in the header/footer or TOC heading\n"
        "  - If no issue number is visible, return null\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with keys: toc, issue\n"
        "  - toc: true or false\n"
        "  - issue: the issue number as an integer, or null if not found\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT:\n"
        '{"toc": true, "issue": 1}\n'
        '{"toc": false, "issue": null}\n'
        '{"toc": true, "issue": null}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"toc": False, "issue": None}

    return result, raw


def extract_toc_page_with_issue_strict(ocr_text, image_path=None):

    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Determine if this page is a Table of Contents (TOC) and which issue it belongs to. "
        "This is a strict check — the page must contain journal information like Title, Volume, Issue, Publication Date.\n\n"
        "A TOC page MUST have:\n"
        "  - Journal information like Title, Volume, Issue, Publication Date\n"
        "  - Multiple article or section titles listed one after another\n"
        "  - Page numbers at the end of each line in ascending order\n\n"
        "For the issue number:\n"
        "  - Look for 'Issue X', 'No. X', 'Number X' or similar in the header/footer or TOC heading\n"
        "  - If no issue number is visible, return null\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with keys: toc, issue\n"
        "  - toc: true or false\n"
        "  - issue: the issue number as an integer, or null if not found\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT:\n"
        '{"toc": true, "issue": 1}\n'
        '{"toc": false, "issue": null}\n'
        '{"toc": true, "issue": null}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"toc": False, "issue": None}

    return result, raw


def extract_page_issue_number(ocr_text, image_path=None):
    """
    Ask LLM which issue number this page belongs to.
    Returns (dict, str): ({"issue": int|null}, raw)
    """
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Which issue number does this journal page belong to?\n\n"
        "Look for clues like:\n"
        "  - Header/footer saying 'Volume X, Issue Y' or 'No. Y'\n"
        "  - Cover page or title page showing issue information\n"
        "  - TOC page listing issue number\n\n"
        "RULES:\n"
        "  - Return ONLY a JSON object with key: issue\n"
        "  - issue: the issue number as an integer, or null if cannot determine\n"
        "  - Do NOT wrap in markdown code fences or add any explanation\n"
        "  - Output must be parseable by json.loads() directly\n\n"
        "EXAMPLE OUTPUT:\n"
        '{"issue": 1}\n'
        '{"issue": 2}\n'
        '{"issue": null}\n'
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nPAGE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"issue": None}

    return result, raw


def get_article_page_numbers(ocr_text, image_path=None):  
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than valid JSON will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: Extract all articles/entries from this Table of Contents text.\n\n"
        "For each entry extract:\n"
        "  - id: The full article title including author name if present\n"
        "  - page: The page number associated with that entry\n\n"
        # "RULES:\n"
        # "  - Return ONLY a JSON array of objects with keys: id, page\n"
        # "  - page must be an integer, not a string\n"
        # "  - Do NOT include journal name, volume, issue number, or section headers as entries\n"
        # "  - Do NOT include abstracts or descriptions in the id, only the title and author\n"
        # "  - Do NOT wrap in markdown code fences or add any explanation\n"
        # "  - Output must be parseable by json.loads() directly\n" 
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    return raw


def get_page_number(ocr_text, image_path=None):  
    system_prompt = (
        "You are part of a development pipeline. "
        "Returning anything other than a number will crash the pipeline.\n\n"
        "You will receive BOTH the OCR text AND an image of the page. Use both.\n\n"
        "TASK: What is the printed page number on this page?\n\n"
        "RULES:\n"
        "  - Return ONLY the page number as a single integer\n"
        "  - Look for the number typically at the top or bottom of the page\n"
        "  - Do NOT return file names, line numbers, or any other number\n"
        "  - Do NOT add any explanation or text\n"
        "  - One number only\n"
    )

    raw = _call_llm(
        system_prompt,
        f"Below is the OCR text of the page. An image of the same page is also attached — use BOTH to make your decision.\n\nARTICLE TEXT:\n-----------------\n{ocr_text}\n-----------------\nJSON Output:\n",
        image_path=image_path
    )

    return raw


def test_ollama(): 
    response = chat(
        model=model_name,
        messages=[
            {
                'role': 'user',
                'content': 'Testing Ollama API with Qwen3.5 model. Please respond with a simple greeting.' 
            }
        ]
    )

    return response.message.content 


if __name__ == "__main__":
    ollama_response = test_ollama() 
    print("Ollama response:", ollama_response)  
