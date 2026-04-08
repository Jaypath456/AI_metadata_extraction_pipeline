import os 
# from openai import OpenAI
from ollama import chat  
import time 

# The script and the keys file are in the exact same folder now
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


# client = OpenAI(
#     api_key= os.getenv("API_KEY"), 
#     base_url=os.getenv("BASE_URL") 
#     # base_url="https://model-w7pgrn1w.api.baseten.co/environments/production/sync/v1"
# )

model_name = os.getenv("MODEL_NAME")

def _call_llm():

    print("Calling LLM") 

    try: 
        # response = client.chat.completions.create(
        response = chat(

            model=model_name,
            messages=[
                {
                    "role":"system",
                    "content":"You are a helpful and harmless assistant. You are Llama developed by Meta. You should think step-by-step."
                 },
                 {
                    "role":"user",
                    "content":"What is 500 + 700 ?" 
                }
            ],
            # temperature=0,                  # Works with API 

        )

        # raw = response.choices[0].message.content.strip() 
        raw = response.message.content.strip() 

        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
            raw = raw.rsplit("```", 1)[0]
            raw = raw.strip()

        print(f"LLM Response: {raw}") 

        return raw
    except Exception as e:
        print(f"LLM error: {e}")
        return ""


if __name__ == "__main__":
    print(os.getenv("API_KEY")) 
    print(os.getenv("BASE_URL"))
    print(os.getenv("MODEL_NAME"))

    start = time.time() 
    _call_llm() 

    elapsed = round(time.time() - start, 2) 
    hours = int(elapsed // 3600)
    mins  = int((elapsed % 3600) // 60)
    secs  = int(elapsed % 60) 
    print(f"  Resopnse in {elapsed} i.e. {hours:02d}:{mins:02d}:{secs:02d}") 