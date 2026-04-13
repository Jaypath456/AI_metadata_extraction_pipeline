"""
Normalize section authors in a result JSON using fuzzy matching.

Usage:
    python author_normalization.py <json_file>
    python author_normalization.py <json_file> --source csv --authors-csv path\\to\\authors_data.csv

Default source:
    PostgreSQL

Environment variables for PostgreSQL:
    DATABASE_URL
    or PGHOST / PGPORT / PGDATABASE / PGUSER / PGPASSWORD
    Optional:
        PGAUTHOR_TABLE
        PGAUTHOR_COLUMN

Output:
    <input_stem>_authors_normalized.json
"""

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path
from difflib import SequenceMatcher
from unidecode import unidecode

try:
    from rapidfuzz import fuzz
except ImportError:
    class _FuzzFallback:
        @staticmethod
        def ratio(left, right):
            return SequenceMatcher(None, left, right).ratio() * 100

        @staticmethod
        def token_sort_ratio(left, right):
            left_tokens = " ".join(sorted(left.split()))
            right_tokens = " ".join(sorted(right.split()))
            return SequenceMatcher(None, left_tokens, right_tokens).ratio() * 100

    fuzz = _FuzzFallback()

try:
    import psycopg
except ImportError:
    psycopg = None

try:
    import psycopg2
except ImportError:
    psycopg2 = None


THRESHOLD = 90
LAST_NAME_THRESHOLD = 85
FIRST_NAME_THRESHOLD = 70
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_AUTHORS_CSV = SCRIPT_DIR / "authors_data.csv"
DEFAULT_DB_TABLE = "authors"
DEFAULT_DB_COLUMN = "author"
CANDIDATE_LIMIT = 250
OUTPUT_DIR = SCRIPT_DIR / "results_normalized_authors"


def normalize_name(name: str):
    if not name:
        return []

    name = str(name).lower().strip()
    name = unidecode(name)       # ← Özsü → Ozsu, Ü → U etc.   # Database has author ['Ozsu, Umut'] and we had ['Umut Özsü'] which did not match. TO FIX this we used unidecode
    name = name.replace("'", "")

    if "," in name:
        parts = [part.strip() for part in name.split(",")]
        if len(parts) >= 2:
            name = parts[1] + " " + parts[0]

    # name = re.sub(r"[^a-z\s]", "", name)
    return [token for token in name.split() if token]

def format_author_name(name: str) -> str:
    """
    Formats author name to 'Last, First Middle' format.
    If already in 'Last, First' format, returns as-is.
    Input: 'Jack Tiedemann' → 'Tiedemann, Jack'
    Input: 'Steven L. Schwarcz' → 'Schwarcz, Steven L.'
    Input: 'Tiedemann, Jack' → 'Tiedemann, Jack' (unchanged)
    """
    if not name or not name.strip():
        return name

    # Already in Last, First format
    if "," in name:
        return name.strip()

    tokens = name.strip().split()
    if len(tokens) == 1:
        return name.strip()

    # Last token is last name, rest are first/middle
    last = tokens[-1]
    first_middle = " ".join(tokens[:-1])
    return f"{last}, {first_middle}"

def extract_first_last(tokens):
    if not tokens:
        return "", ""
    if len(tokens) == 1:
        return tokens[0], tokens[0]
    return tokens[0], tokens[-1]


def extract_middle_tokens(tokens):
    if len(tokens) <= 2:
        return []
    return tokens[1:-1]


def compute_score(name1, name2):
    tokens_1 = normalize_name(name1)
    tokens_2 = normalize_name(name2)

    if not tokens_1 or not tokens_2:
        return 0.0

    canon_1 = " ".join(sorted(tokens_1))
    canon_2 = " ".join(sorted(tokens_2))

    base_score = fuzz.token_sort_ratio(canon_1, canon_2)

    first_1, last_1 = extract_first_last(tokens_1)
    first_2, last_2 = extract_first_last(tokens_2)

    first_score = fuzz.ratio(first_1, first_2)
    last_score = fuzz.ratio(last_1, last_2)

    final_score = (0.5 * base_score) + (0.2 * first_score) + (0.3 * last_score)
    return round(final_score, 2)


def initials_compatible(first_1, first_2):
    if not first_1 or not first_2:
        return False
    return first_1[0] == first_2[0]


def middle_tokens_compatible(tokens_1, tokens_2):
    middle_1 = extract_middle_tokens(tokens_1)
    middle_2 = extract_middle_tokens(tokens_2)

    if not middle_1 or not middle_2:
        return True

    if len(middle_1) != len(middle_2):
        return False

    for left, right in zip(middle_1, middle_2):
        if left == right:
            continue
        if left[0] != right[0]:
            return False

    return True


def compute_match_details(name1, name2):
    tokens_1 = normalize_name(name1)
    tokens_2 = normalize_name(name2)

    if not tokens_1 or not tokens_2:
        return {
            "score": 0.0,
            "base_score": 0.0,
            "first_score": 0.0,
            "last_score": 0.0,
            "accepted": False,
        }

    canon_1 = " ".join(sorted(tokens_1))
    canon_2 = " ".join(sorted(tokens_2))
    base_score = fuzz.token_sort_ratio(canon_1, canon_2)

    first_1, last_1 = extract_first_last(tokens_1)
    first_2, last_2 = extract_first_last(tokens_2)

    first_score = fuzz.ratio(first_1, first_2)
    last_score = fuzz.ratio(last_1, last_2)
    score = compute_score(name1, name2)

    accepted = (
        score >= THRESHOLD
        and last_score >= LAST_NAME_THRESHOLD
        and (first_score >= FIRST_NAME_THRESHOLD or initials_compatible(first_1, first_2))
        and middle_tokens_compatible(tokens_1, tokens_2)
    )

    return {
        "score": round(score, 2),
        "base_score": round(base_score, 2),
        "first_score": round(first_score, 2),
        "last_score": round(last_score, 2),
        "accepted": accepted,
    }


def load_author_database(csv_path: Path):
    candidates = []

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "author" not in (reader.fieldnames or []):
            raise ValueError(f"CSV must contain an 'author' column: {csv_path}")

        for row in reader:
            author = (row.get("author") or "").strip()
            if author:
                candidates.append(author)

    unique_candidates = list(dict.fromkeys(candidates))
    print(f"Loaded {len(unique_candidates)} author candidate(s) from {csv_path}")
    return unique_candidates


def get_db_connection():
    database_url = os.getenv("DATABASE_URL")

    if psycopg is not None:
        if database_url:
            return psycopg.connect(database_url)
        return psycopg.connect(
            host=os.getenv("PGHOST", "localhost"),
            port=os.getenv("PGPORT", "5432"),
            dbname=os.getenv("PGDATABASE"),
            user=os.getenv("PGUSER"),
            password=os.getenv("PGPASSWORD"),
        )

    if psycopg2 is not None:
        if database_url:
            return psycopg2.connect(database_url)
        return psycopg2.connect(
            host=os.getenv("PGHOST", "localhost"),
            port=os.getenv("PGPORT", "5432"),
            dbname=os.getenv("PGDATABASE"),
            user=os.getenv("PGUSER"),
            password=os.getenv("PGPASSWORD"),
        )

    raise RuntimeError(
        "PostgreSQL client not installed. Install `psycopg[binary]` or `psycopg2-binary`."
    )


def load_candidates_from_postgres(name, connection, table_name=DEFAULT_DB_TABLE, column_name=DEFAULT_DB_COLUMN):
    # print("SEARCHING", name)
    tokens = normalize_name(name)
    # print("After normalization", tokens)
    first_name, last_name = extract_first_last(tokens)
    # print("first and last names", first_name, last_name)
    if not last_name:
        return []

    like_patterns = [f"%{t.lower()}%" for t in tokens]
    filters = [f"lower({column_name}) LIKE %s" for _ in tokens]

    dynamic_where = ""
    if filters:
        dynamic_where = " AND " + " AND ".join(filters)
    
    test_sql = f"""
        SELECT DISTINCT {column_name}
        FROM {table_name}   
        WHERE {column_name} IS NOT NULL
        {dynamic_where}
        LIMIT %s
    """
    params = [*like_patterns, CANDIDATE_LIMIT]

    # print("query", test_sql)
    # print(params)

    exact_sql = f"""
        SELECT DISTINCT {column_name}
        FROM {table_name}
        WHERE {column_name} IS NOT NULL
          AND lower({column_name}) = lower(%s)
        LIMIT 5
    """

    narrowed_sql = f"""
        SELECT DISTINCT {column_name}
        FROM {table_name}
        WHERE {column_name} IS NOT NULL
          AND lower({column_name}) LIKE %s
          AND lower({column_name}) LIKE %s
        LIMIT %s
    """

    last_only_sql = f"""
        SELECT DISTINCT {column_name}
        FROM {table_name}
        WHERE {column_name} IS NOT NULL
          AND lower({column_name}) LIKE %s
        LIMIT %s
    """

    with connection.cursor() as cursor:
        cursor.execute(exact_sql, (str(name).strip(),))
        exact_matches = [row[0] for row in cursor.fetchall() if row and row[0]]
        if exact_matches:
            print(f"    Candidate source: exact DB match ({len(exact_matches)})")
            return exact_matches

        first_pattern = f"%{first_name}%" if first_name else "%"
        last_pattern = f"%{last_name}%"
        # print("firstname pattern", first_pattern)
        # print("lastname pattern", last_pattern)

        # print("excuting query for ", last_pattern, first_pattern, CANDIDATE_LIMIT)
        # cursor.execute(narrowed_sql, (last_pattern, first_pattern, CANDIDATE_LIMIT))
        cursor.execute(test_sql, params)

        narrowed_matches = [row[0] for row in cursor.fetchall() if row and row[0]]
        if narrowed_matches:
            # print(f"    Candidate source: narrowed DB query ({len(narrowed_matches)})")
            # print(narrowed_matches)
            return narrowed_matches

        cursor.execute(last_only_sql, (last_pattern, CANDIDATE_LIMIT))
        last_only_matches = [row[0] for row in cursor.fetchall() if row and row[0]]
        # print(f"    Candidate source: surname-only DB query ({len(last_only_matches)})")
        return last_only_matches


def find_best_match(name, candidates):
    best_name = None
    best_details = {
        "score": 0.0,
        "base_score": 0.0,
        "first_score": 0.0,
        "last_score": 0.0,
        "accepted": False,
    }

    for candidate in candidates:
        details = compute_match_details(name, candidate)
        if details["score"] > best_details["score"]:
            best_details = details
            best_name = candidate

    return best_name, best_details


def normalize_authors_in_sections(data, candidates=None, db_connection=None, table_name=DEFAULT_DB_TABLE, column_name=DEFAULT_DB_COLUMN):
    sections = data.get("sections", {})
    total_authors = 0
    replaced_authors = 0

    for section_key, section in sections.items():
        authors = section.get("authors")
        if not isinstance(authors, list):
            print(f"Section {section_key}: no author list found, skipping")
            continue

        # print(f"\nSection {section_key}: processing {len(authors)} author(s)")
        updated_authors = []

        for author in authors:
            total_authors += 1

            if not author or not str(author).strip():
                print("  - Empty author value, keeping as is")
                updated_authors.append(author)
                continue

            if db_connection is not None:
                candidates_for_author = load_candidates_from_postgres(
                    author,
                    db_connection,
                    table_name=table_name,
                    column_name=column_name,
                )
            else:
                candidates_for_author = candidates or []

            if not candidates_for_author:
                # print(f"  - Input author: {author}")
                # print("    Candidate source: none found")
                # print("    Action     : KEPT original")
                updated_authors.append(author)
                continue

            best_match, details = find_best_match(author, candidates_for_author)
            # print(f"  - Input author: {author}")
            # print(f"    Best match : {best_match}")
            # print(f"    Score      : {details['score']}")
            # print(f"    Base/First/Last : {details['base_score']} / {details['first_score']} / {details['last_score']}")

            if best_match and details["accepted"]:
                if best_match != author:
                    # print(f"    Action     : REPLACED -> {best_match}")
                    replaced_authors += 1
                # else:
                #     print("    Action     : MATCHED but already identical")
                updated_authors.append(best_match)
            else:
                formated = format_author_name(author)
                if formated != author:
                    # print("---------------------------- HU ME -------------------------")
                    # print(f"    Action     : FORMATTED -> {formated}")
                    replaced_authors += 1
                    updated_authors.append(formated)
                else:
                    # print("---------------------------- HU TUUUss -------------------------")
                    # print("    Action     : KEPT original")
                    updated_authors.append(author)

        section["authors"] = updated_authors

    # print("\nAuthor normalization summary")
    # print(f"  Authors checked : {total_authors}")
    # print(f"  Authors replaced: {replaced_authors}")
    return data


def build_output_path(input_path: Path):
    OUTPUT_DIR.mkdir(exist_ok=True)
    return OUTPUT_DIR / f"{input_path.stem}_authors_normalized.json"


def main():
    parser = argparse.ArgumentParser(description="Normalize authors in a JSON result file")
    parser.add_argument("json_file", help="Path to the input JSON file")
    parser.add_argument(
        "--source",
        choices=["postgres", "csv"],
        default="postgres",
        help="Author source backend",
    )
    parser.add_argument(
        "--authors-csv",
        default=str(DEFAULT_AUTHORS_CSV),
        help="CSV path when using --source csv",
    )
    parser.add_argument(
        "--db-table",
        default=DEFAULT_DB_TABLE,
        help="PostgreSQL table name when using --source postgres",
    )
    parser.add_argument(
        "--db-column",
        default=DEFAULT_DB_COLUMN,
        help="PostgreSQL author column name when using --source postgres",
    )
    args = parser.parse_args()

    json_path = Path(args.json_file).resolve()
    csv_path = Path(args.authors_csv).resolve()

    if not json_path.exists():
        print(f"Input JSON not found: {json_path}")
        sys.exit(1)

    with json_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    connection = None
    candidates = None

    if args.source == "csv":
        if not csv_path.exists():
            print(f"Author database CSV not found: {csv_path}")
            sys.exit(1)
        candidates = load_author_database(csv_path)
    else:
        connection = get_db_connection()
        print(
            f"Connected to PostgreSQL using table={args.db_table} column={args.db_column}"
        )

    try:
        updated_data = normalize_authors_in_sections(
            data,
            candidates=candidates,
            db_connection=connection,
            table_name=args.db_table,
            column_name=args.db_column,
        )
    finally:
        if connection is not None:
            connection.close()

    output_path = build_output_path(json_path)
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(updated_data, handle, indent=2, ensure_ascii=False)

    print(f"\nSaved normalized JSON to {output_path}")


if __name__ == "__main__":
    main()
