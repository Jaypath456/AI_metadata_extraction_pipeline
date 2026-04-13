# Integrated-Hein

## Setup

```bash
# Clone the repo
git clone <your-repo-url>
cd Integrated-Hein

# Create virtual environment
# If using pyenv (.python-version will auto-select the correct version):
python -m venv env

# If not using pyenv, specify Python 3.12 manually:
python3.12 -m venv env

# Activate it
source env/bin/activate        # macOS/Linux
# env\Scripts\activate         # Windows

# Install dependencies
pip install -r requirements.txt
```

### Environment Variables

Before running the project, you must set up your local API keys and model configurations. 

1. Create a new file in the root directory of the project and name it `api_keys.local`.
2. Open the file and add the following three variables (replace `your_api_key_here` with your actual API key) & (replace `your_base_url_here` with the base url):

```text
API_KEY=your_api_key_here
BASE_URL=your_base_url_here
MODEL_NAME=qwen3.5:9b
BASE_URL_OCR=your_ocr_base_url_here
MODEL_NAME_OCR=None
```

## Input Data

Place all journal folders inside a folder named `Input/` in the project root:

```
Input/
├── ajil0120no1/
├── blj0143no1/
└── ...
```

Setup database

Create table
CREATE TABLE authors (
id INT,
author TEXT,
hague_flag INT
);

import csv file with this config

Format → CSV
Header → ON
Delimiter → ,
Quote → "
Escape → "

add the connection url in the enviroment variable
$env:DATABASE_URL = "postgresql://postgres:REAL_PASSWORD@localhost:5432/postgres"
