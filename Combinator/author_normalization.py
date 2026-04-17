"""
Normalize section authors in a result JSON using fuzzy matching.

Usage:
    python author_normalization.py <json_file>
    python author_normalization.py <json_file> --source csv --authors-csv path/to/authors_data.csv

Default source: PostgreSQL

Environment variables for PostgreSQL:
    DATABASE_URL
    or PGHOST / PGPORT / PGDATABASE / PGUSER / PGPASSWORD
    Optional: PGAUTHOR_TABLE, PGAUTHOR_COLUMN

Output:
    <input_stem>_authors_normalized.json

────────────────────────────────────────────────────────────────────────────────
ALGORITHM OVERVIEW
────────────────────────────────────────────────────────────────────────────────

Every input name is first classified into one of three types:

  Type A  No comma          "Victoria Prussen Spears", "James Norris-Jones"
  Type B  Suffix-comma      "Peter J. Lahny, IV"   (after-comma = suffix token)
  Type C  Canonical         "Lahny, Peter J. IV"   (after-comma = given name)

From the type we extract:
  real_surname  — lowercase surname used for the DB LIKE query
  canonical     — "Surname, Given [Suffix]" form (Types A/B are converted; C unchanged)

DB query strategy (3-tier):
  1. Surname-first:  WHERE lower(author) LIKE lower('{real_surname}, %')
                     Returns clean, canonical entries.  → surname_hit = True
  2. Token fallback: All tokens as AND-chained LIKE patterns.  → surname_hit = False
  3. Last resort:    LIKE '%{last_surname_token}%' only.       → surname_hit = False

Scoring:
  score = 0.5 * base_token_sort_ratio
        + 0.2 * first_name_ratio
        + 0.3 * surname_ratio

  position_bonus (tiebreaker, NEVER added to score to avoid cap issues):
    +10  candidate surname is single-token AND exactly equals real_surname
    + 3  candidate surname is compound AND ends with real_surname

Accept thresholds:
  surname_hit = True  → last_score ≥ 85  (normal)
  surname_hit = False → last_score ≥ 98  (strict: prevents Collar → Collard at 92.3)

Fallback (no accepted match):
  format_author_name(input) → "Surname, Given [Suffix]"
  Works for all three input types, preserves original casing.
────────────────────────────────────────────────────────────────────────────────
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
        def ratio(a, b):
            return SequenceMatcher(None, a, b).ratio() * 100

        @staticmethod
        def token_sort_ratio(a, b):
            a2 = " ".join(sorted(a.split()))
            b2 = " ".join(sorted(b.split()))
            return SequenceMatcher(None, a2, b2).ratio() * 100

    fuzz = _FuzzFallback()

try:
    import psycopg
except ImportError:
    psycopg = None

try:
    import psycopg2
except ImportError:
    psycopg2 = None


# ── Constants ──────────────────────────────────────────────────────────────────

THRESHOLD                  = 90
LAST_NAME_THRESHOLD_NORMAL = 85   # surname-first query HIT
LAST_NAME_THRESHOLD_STRICT = 98   # surname-first query MISSED (blocks Collar→Collard)
FIRST_NAME_THRESHOLD       = 70
CANDIDATE_LIMIT            = 250

# Tokens that appear after the primary surname / at the end of a name.
SUFFIX_TOKENS = frozenset({
    "jr", "sr", "ii", "iii", "iv", "v", "vi", "esq", "phd", "md", "jd"
})

SCRIPT_DIR          = Path(__file__).resolve().parent
DEFAULT_AUTHORS_CSV = SCRIPT_DIR / "authors_data.csv"
DEFAULT_DB_TABLE    = "authors"
DEFAULT_DB_COLUMN   = "author"
OUTPUT_DIR          = SCRIPT_DIR / "results_normalized_authors"


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — NAME CLASSIFICATION & PARSING
# ══════════════════════════════════════════════════════════════════════════════

def _is_suffix(token: str) -> bool:
    """True if token is a name suffix (Jr, Sr, II, III, IV …)."""
    return token.lower().rstrip(".") in SUFFIX_TOKENS


# ── Special character map (from special_character_conversions.xlsx) ───────────
# Applied BEFORE unidecode so these project-specific mappings take precedence
# over unidecode's defaults (e.g. æ→ae, œ→oe in unidecode vs. æ→a, œ→o here).
# ß is excluded from the uppercase mirror because "ß".upper() == "SS" (two chars),
# which str.maketrans rejects as a key.
SPECIAL_CHAR_MAP: dict[str, str] = {
    # a-variants
    "à": "a", "á": "a", "â": "a", "ä": "a", "æ": "a",
    "ã": "a", "å": "a", "ā": "a", "ă": "a", "ǎ": "a",
    # c-variants
    "ç": "c", "ć": "c",
    # e-variants
    "è": "e", "é": "e", "ê": "e", "ë": "e", "ē": "e", "ė": "e", "ę": "e",
    # i-variants
    "ì": "i", "í": "i", "î": "i", "ï": "i", "ī": "i", "į": "i", "ı": "i",
    # l-variants
    "ł": "l",
    # n-variants
    "ñ": "n", "ń": "n",
    # o-variants
    "ò": "o", "ó": "o", "ô": "o", "ö": "o", "œ": "o",
    "ø": "o", "ō": "o", "õ": "o",
    # s-variants (ß excluded from uppercase mirror — handled separately below)
    "ś": "s", "š": "s", "ș": "s", "ş": "s", "ß": "ss",
    # t-variants (Romanian)
    "ț": "t", "ţ": "t",
    # u-variants
    "ù": "u", "ú": "u", "û": "u", "ü": "u", "ū": "u", "ų": "u",
    # y-variants
    "ÿ": "y",
    # z-variants
    "ž": "z", "ź": "z", "ż": "z",
    # symbols
    "§": "sec.",
}

# str.maketrans keys must be single characters.
# ß is excluded from the uppercase mirror because "ß".upper() == "SS" (two chars).
_CHAR_TRANS = str.maketrans({
    **SPECIAL_CHAR_MAP,
    **{k.upper(): v for k, v in SPECIAL_CHAR_MAP.items() if len(k.upper()) == 1},
})


def _clean_lower(name: str) -> str:
    """Lowercase + project special-char map + unidecode + strip apostrophes."""
    s = str(name).lower().strip()
    s = s.translate(_CHAR_TRANS)   # project-specific map takes priority
    s = unidecode(s)               # mops up anything else not in the map
    s = s.replace("'", "")
    return s


def _capitalize_token(token: str) -> str:
    """Title-case a single token, preserving hyphen structure.
    'NORRIS-JONES' → 'Norris-Jones', 'mlesnita' → 'Mlesnita'
    """
    return "-".join(part.capitalize() for part in token.split("-"))


def _transliterate(name: str) -> str:
    """
    Strip diacritics and normalize casing on a final output name string.

    - Applies SPECIAL_CHAR_MAP then unidecode to remove all diacritics.
    - Title-cases every token so ALL-CAPS surnames become title-case.
    - Preserves comma structure and hyphenated names.

    Examples:
      'MLEȘNIŢǍ, Vasilica' → 'Mlesnita, Vasilica'
      'NORRIS-JONES, James' → 'Norris-Jones, James'
      'Müller, Jörg'        → 'Muller, Jorg'
    """
    s = name.translate(_CHAR_TRANS)
    s = unidecode(s)
    # Title-case each whitespace-separated token; the comma stays attached
    # to whichever token it is part of (e.g. "Mlesnita,") so the
    # "Surname, Given" structure is preserved without special handling.
    return " ".join(_capitalize_token(t) for t in s.split())


def _strip_trailing_suffixes(tokens: list) -> tuple[list, list]:
    """
    Separate trailing suffix tokens from core tokens.
    Returns (core_tokens, suffix_tokens).
    Example: ["peter", "j.", "lahny", "iv"] → (["peter", "j.", "lahny"], ["iv"])
    """
    core = list(tokens)
    suffixes: list = []
    while core and _is_suffix(core[-1]):
        suffixes.insert(0, core.pop())
    return core, suffixes


def classify_and_parse(name: str) -> dict:
    """
    Parse a raw author name into structured components.

    Return dict keys:
      type          : "A" | "B" | "C"
      real_surname  : str  — lowercase, used for DB query  (LIKE '{real_surname}, %')
      canonical     : str  — "Surname, Given [Suffix]" (Types A/B converted; C kept as-is)
      surname_tokens: list — lowercase tokens forming the surname
      given_tokens  : list — lowercase first/middle tokens (no surname, no suffix)
      suffix_tokens : list — lowercase suffix tokens
      all_tokens    : list — ALL lowercase tokens (used for token-set scoring)
    """
    if not name or not str(name).strip():
        return _empty_parse()

    raw     = str(name).strip()
    lowered = _clean_lower(raw)

    # ── Type A: no comma ───────────────────────────────────────────────────────
    if "," not in lowered:
        tokens = [t for t in lowered.split() if t]
        core, suffix_toks = _strip_trailing_suffixes(tokens)

        if not core:
            return _empty_parse()

        surname_toks = [core[-1]]
        given_toks   = core[:-1]

        parts = [" ".join(given_toks)] if given_toks else []
        if suffix_toks:
            parts.append(" ".join(suffix_toks))
        canonical = f"{core[-1]}, {' '.join(parts)}" if parts else core[-1]

        return {
            "type"          : "A",
            "real_surname"  : core[-1],
            "canonical"     : canonical,
            "surname_tokens": surname_toks,
            "given_tokens"  : given_toks,
            "suffix_tokens" : suffix_toks,
            "all_tokens"    : tokens,
        }

    # Has a comma — split on FIRST comma only
    comma_pos   = lowered.index(",")
    before_low  = lowered[:comma_pos].strip()
    after_low   = lowered[comma_pos + 1:].strip()
    after_toks  = [t for t in after_low.split() if t]
    first_after = after_toks[0] if after_toks else ""

    # ── Type B: suffix-comma  "First Last, IV" ────────────────────────────────
    if first_after and _is_suffix(first_after):
        before_toks = [t for t in before_low.split() if t]
        core, extra = _strip_trailing_suffixes(before_toks)
        suffix_toks = after_toks + extra          # suffixes from both sides

        if not core:
            return _empty_parse()

        surname_toks = [core[-1]]
        given_toks   = core[:-1]

        parts = [" ".join(given_toks)] if given_toks else []
        if suffix_toks:
            parts.append(" ".join(suffix_toks))
        canonical = f"{core[-1]}, {' '.join(parts)}" if parts else core[-1]

        return {
            "type"          : "B",
            "real_surname"  : core[-1],
            "canonical"     : canonical,
            "surname_tokens": surname_toks,
            "given_tokens"  : given_toks,
            "suffix_tokens" : suffix_toks,
            "all_tokens"    : before_toks + after_toks,
        }

    # ── Type C: canonical  "Surname, First [Middle] [Suffix]" ─────────────────
    surname_toks         = [t for t in before_low.split() if t]
    after_core, sfx_toks = _strip_trailing_suffixes(after_toks)

    return {
        "type"          : "C",
        "real_surname"  : before_low,          # full before-comma (handles compound surnames)
        "canonical"     : raw,                 # already canonical — preserve original casing
        "surname_tokens": surname_toks,
        "given_tokens"  : after_core,
        "suffix_tokens" : sfx_toks,
        "all_tokens"    : surname_toks + after_toks,
    }


def _empty_parse() -> dict:
    return {
        "type": "A", "real_surname": "", "canonical": "",
        "surname_tokens": [], "given_tokens": [],
        "suffix_tokens": [], "all_tokens": [],
    }


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — FORMAT FALLBACK
# ══════════════════════════════════════════════════════════════════════════════

def format_author_name(name: str) -> str:
    """
    Convert any input format → canonical "Surname, Given [Suffix]".
    Preserves original casing.  Returns input unchanged if already Type C.

    Type A "Victoria Prussen Spears"  →  "Spears, Victoria Prussen"
    Type B "Peter J. Lahny, IV"       →  "Lahny, Peter J. IV"
    Type C "Lahny, Peter J. IV"       →  "Lahny, Peter J. IV"  (unchanged)
    """
    if not name or not str(name).strip():
        return name

    raw    = str(name).strip()
    parsed = classify_and_parse(raw)

    if parsed["type"] == "C":
        return raw

    if parsed["type"] == "B":
        # Split on first comma; before = "Peter J. Lahny", after = "IV ..."
        comma_idx  = raw.index(",")
        before_raw = raw[:comma_idx].strip().split()
        after_raw  = raw[comma_idx + 1:].strip().split()

        # Strip any suffix tokens from the tail of before_raw
        core_before: list = list(before_raw)
        extra_sfx: list = []
        while core_before and _is_suffix(core_before[-1]):
            extra_sfx.insert(0, core_before.pop())
        suffix_raw = after_raw + extra_sfx

        if not core_before:
            return raw

        surname = core_before[-1]
        given   = core_before[:-1]

    else:
        # Type A: "Victoria Prussen Spears"
        raw_tokens = raw.split()
        core_raw: list = list(raw_tokens)
        suffix_raw: list = []
        while core_raw and _is_suffix(core_raw[-1]):
            suffix_raw.insert(0, core_raw.pop())

        if not core_raw:
            return raw

        surname = core_raw[-1]
        given   = core_raw[:-1]

    parts: list[str] = []
    if given:
        parts.append(" ".join(given))
    if suffix_raw:
        parts.append(" ".join(suffix_raw))

    return f"{surname}, {' '.join(parts)}" if parts else surname


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 3 — SCORING
# ══════════════════════════════════════════════════════════════════════════════

def _score_pair(parsed_inp: dict, candidate: str) -> dict:
    """
    Score a candidate string against a pre-parsed input.

    Returns:
      score         : weighted composite (0–100)
      last_score    : surname similarity (0–100)
      first_score   : first-given-name similarity (0–100)
      position_bonus: tiebreaker — NEVER added to score
    """
    parsed_cand = classify_and_parse(candidate)

    inp_toks  = parsed_inp["all_tokens"]
    cand_toks = parsed_cand["all_tokens"]

    if not inp_toks or not cand_toks:
        return {"score": 0.0, "last_score": 0.0, "first_score": 0.0, "position_bonus": 0.0}

    # Base: token-set similarity (order-agnostic, handles format differences)
    base = fuzz.token_sort_ratio(
        " ".join(sorted(inp_toks)),
        " ".join(sorted(cand_toks)),
    )

    # Surname similarity
    inp_last   = " ".join(parsed_inp["surname_tokens"])
    cand_last  = " ".join(parsed_cand["surname_tokens"])
    last_score = fuzz.ratio(inp_last, cand_last) if (inp_last and cand_last) else 0.0

    # First-given-name similarity (first token only)
    inp_first   = parsed_inp["given_tokens"][0]  if parsed_inp["given_tokens"]  else ""
    cand_first  = parsed_cand["given_tokens"][0] if parsed_cand["given_tokens"] else ""
    first_score = fuzz.ratio(inp_first, cand_first) if (inp_first and cand_first) else 0.0

    score = round(0.5 * base + 0.2 * first_score + 0.3 * last_score, 2)

    # ── Position bonus (tiebreaker) ────────────────────────────────────────────
    # Problem solved: both "Spears, Victoria Prussen" and "Prussen Spears, Victoria"
    # produce identical token sets → identical score.  Position bonus breaks the tie
    # by rewarding whichever candidate's surname is a single token matching real_surname.
    #
    # "Spears, Victoria Prussen" → surname_tokens=["spears"]          len=1 → +10 ✓
    # "Prussen Spears, Victoria" → surname_tokens=["prussen","spears"] len>1 → +3  ✗
    position_bonus = 0.0
    inp_real = parsed_inp.get("real_surname", "")
    if inp_real and parsed_cand["surname_tokens"]:
        cand_sname = parsed_cand["surname_tokens"]
        if len(cand_sname) == 1 and cand_sname[0] == inp_real:
            position_bonus = 10.0
        elif len(cand_sname) > 1 and cand_sname[-1] == inp_real:
            position_bonus = 3.0

    return {
        "score"         : score,
        "last_score"    : round(last_score, 2),
        "first_score"   : round(first_score, 2),
        "position_bonus": position_bonus,
    }


def _middle_tokens_compatible(inp: dict, cand: dict) -> bool:
    """Middle tokens must agree by initial when both sides provide them."""
    inp_mid  = inp["given_tokens"][1:]
    cand_mid = cand["given_tokens"][1:]
    if not inp_mid or not cand_mid:
        return True
    if len(inp_mid) != len(cand_mid):
        return False
    return all(a[0] == b[0] for a, b in zip(inp_mid, cand_mid))


def find_best_match(author: str, candidates: list, surname_hit: bool) -> tuple:
    """
    Find the best candidate from the list.

    surname_hit=True  → LAST_NAME_THRESHOLD_NORMAL (85) — DB query returned canonical entries
    surname_hit=False → LAST_NAME_THRESHOLD_STRICT  (98) — prevents Collar→Collard (ratio 92)

    Comparison key: (score, position_bonus) — bonus is the tiebreaker only.

    Returns (best_candidate | None, details_dict).
    """
    parsed_inp     = classify_and_parse(author)
    last_threshold = LAST_NAME_THRESHOLD_NORMAL if surname_hit else LAST_NAME_THRESHOLD_STRICT

    best_name    = None
    best_score   = -1.0
    best_bonus   = -1.0
    best_details: dict = {
        "score": 0.0, "last_score": 0.0, "first_score": 0.0,
        "position_bonus": 0.0, "accepted": False,
    }

    for candidate in candidates:
        details     = _score_pair(parsed_inp, candidate)
        parsed_cand = classify_and_parse(candidate)

        given_inp  = parsed_inp["given_tokens"]
        given_cand = parsed_cand["given_tokens"]
        initials_ok = (
            bool(given_inp) and bool(given_cand) and given_inp[0][0] == given_cand[0][0]
        )

        accepted = (
            details["score"]      >= THRESHOLD
            and details["last_score"]  >= last_threshold
            and (details["first_score"] >= FIRST_NAME_THRESHOLD or initials_ok)
            and _middle_tokens_compatible(parsed_inp, parsed_cand)
        )

        s = details["score"]
        b = details["position_bonus"]

        if s > best_score or (s == best_score and b > best_bonus):
            best_score   = s
            best_bonus   = b
            best_name    = candidate
            best_details = dict(details)
            best_details["accepted"] = accepted

    return best_name, best_details


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4 — DATABASE / CSV ACCESS
# ══════════════════════════════════════════════════════════════════════════════

def get_db_connection():
    url = os.getenv("DATABASE_URL")
    if psycopg is not None:
        return psycopg.connect(url) if url else psycopg.connect(
            host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
            dbname=os.getenv("PGDATABASE"), user=os.getenv("PGUSER"),
            password=os.getenv("PGPASSWORD"),
        )
    if psycopg2 is not None:
        return psycopg2.connect(url) if url else psycopg2.connect(
            host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
            dbname=os.getenv("PGDATABASE"), user=os.getenv("PGUSER"),
            password=os.getenv("PGPASSWORD"),
        )
    raise RuntimeError("No PostgreSQL client. Install psycopg[binary] or psycopg2-binary.")


def load_candidates_from_postgres(
    name: str,
    connection,
    table_name: str = DEFAULT_DB_TABLE,
    column_name: str = DEFAULT_DB_COLUMN,
) -> tuple:
    """
    Fetch candidate authors from PostgreSQL.

    Returns (candidates: list[str], surname_hit: bool).

    Three-tier strategy
    ───────────────────
    Tier 1  Surname-first  LIKE '{real_surname}, %'
            Returns only canonical "Surname, Given" entries — no compound-surname
            imposters.  Sets surname_hit=True → normal accept threshold used.

    Tier 2  Token fallback  All name tokens as AND-chained LIKE '%token%' patterns.
            May return entries with different but similar surnames (e.g. Collard
            when we searched for Collar).  Sets surname_hit=False → strict threshold.

    Tier 3  Surname substring  LIKE '%{last_surname_token}%'
            Last resort for unusual names.  surname_hit=False.

    When no candidates survive all tiers, the caller falls back to
    format_author_name() and the original input is never corrupted.
    """
    parsed       = classify_and_parse(name)
    real_surname = parsed["real_surname"]

    if not real_surname:
        return [], False

    surname_sql = f"""
        SELECT DISTINCT {column_name}
        FROM   {table_name}
        WHERE  {column_name} IS NOT NULL
          AND  lower({column_name}) LIKE lower(%s)
        LIMIT  %s
    """

    # ── Tier 1: surname-first query ────────────────────────────────────────────
    with connection.cursor() as cur:
        cur.execute(surname_sql, (f"{real_surname}, %", CANDIDATE_LIMIT))
        tier1 = [r[0] for r in cur.fetchall() if r and r[0]]

    if tier1:
        return tier1, True      # clean candidates, normal threshold

    # ── Tier 2: all-token AND query ────────────────────────────────────────────
    tokens = parsed["all_tokens"]
    if tokens:
        like_pats   = [f"%{t}%" for t in tokens]
        and_filters = " AND ".join(
            f"lower({column_name}) LIKE %s" for _ in tokens
        )
        token_sql = f"""
            SELECT DISTINCT {column_name}
            FROM   {table_name}
            WHERE  {column_name} IS NOT NULL
              AND  {and_filters}
            LIMIT  %s
        """
        with connection.cursor() as cur:
            cur.execute(token_sql, [*like_pats, CANDIDATE_LIMIT])
            tier2 = [r[0] for r in cur.fetchall() if r and r[0]]

        if tier2:
            return tier2, False   # potential impostors, strict threshold

    # ── Tier 3: surname substring ──────────────────────────────────────────────
    last_tok = parsed["surname_tokens"][-1] if parsed["surname_tokens"] else real_surname
    with connection.cursor() as cur:
        cur.execute(surname_sql, (f"%{last_tok}%", CANDIDATE_LIMIT))
        tier3 = [r[0] for r in cur.fetchall() if r and r[0]]

    return tier3, False


def load_author_database(csv_path: Path) -> list:
    candidates: list = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if "author" not in (reader.fieldnames or []):
            raise ValueError(f"CSV must contain 'author' column: {csv_path}")
        for row in reader:
            a = (row.get("author") or "").strip()
            if a:
                candidates.append(a)
    unique = list(dict.fromkeys(candidates))
    print(f"Loaded {len(unique)} author candidate(s) from {csv_path}")
    return unique


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 5 — MAIN NORMALIZATION
# ══════════════════════════════════════════════════════════════════════════════

def normalize_authors_in_sections(
    data,
    candidates=None,
    db_connection=None,
    table_name: str = DEFAULT_DB_TABLE,
    column_name: str = DEFAULT_DB_COLUMN,
):
    """
    Walk every section's authors list, replacing each entry with the best
    canonical DB match, or a self-formatted version when no match is found.

    Decision path for each author
    ──────────────────────────────
    1. Fetch candidates from DB (3-tier) or CSV.
    2. find_best_match() → best candidate + accept/reject decision.
    3a. Accepted DB match  → use the DB string (ensure it has a comma),
                             then _transliterate() to strip diacritics / fix casing.
    3b. No accepted match  → format_author_name(original input),
                             then _transliterate() to strip diacritics / fix casing.
    """
    sections      = data.get("sections", {})
    total_authors = 0
    replaced_count = 0

    for section_key, section in sections.items():
        authors = section.get("authors")
        if not isinstance(authors, list):
            continue

        updated: list = []

        for author in authors:
            total_authors += 1

            if not author or not str(author).strip():
                updated.append(author)
                continue

            # ── Fetch candidates ───────────────────────────────────────────────
            if db_connection is not None:
                candidates_for, surname_hit = load_candidates_from_postgres(
                    author, db_connection,
                    table_name=table_name, column_name=column_name,
                )
            else:
                candidates_for = candidates or []
                surname_hit    = False      # CSV mode: always strict

            # ── Find best match ────────────────────────────────────────────────
            if candidates_for:
                best_match, details = find_best_match(author, candidates_for, surname_hit)
            else:
                best_match, details = None, {"accepted": False}

            # ── Apply result ───────────────────────────────────────────────────
            if best_match and details.get("accepted"):
                # If the DB entry somehow lacks a comma (< 0.4 % of DB), format it
                raw_final = best_match if "," in best_match else format_author_name(best_match)
            else:
                raw_final = format_author_name(author)

            # Strip diacritics and normalize casing on all output (covers
            # ALL-CAPS surnames, Romanian/other diacritics, unidecode remainder).
            final = _transliterate(raw_final)

            if final != author:
                replaced_count += 1
            updated.append(final)

        section["authors"] = updated

    return data


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 6 — CLI
# ══════════════════════════════════════════════════════════════════════════════

def build_output_path(input_path: Path) -> Path:
    OUTPUT_DIR.mkdir(exist_ok=True)
    return OUTPUT_DIR / f"{input_path.stem}_authors_normalized.json"


def main():
    parser = argparse.ArgumentParser(description="Normalize authors in a JSON result file")
    parser.add_argument("json_file")
    parser.add_argument("--source",      choices=["postgres", "csv"], default="postgres")
    parser.add_argument("--authors-csv", default=str(DEFAULT_AUTHORS_CSV))
    parser.add_argument("--db-table",    default=DEFAULT_DB_TABLE)
    parser.add_argument("--db-column",   default=DEFAULT_DB_COLUMN)
    args = parser.parse_args()

    json_path = Path(args.json_file).resolve()
    if not json_path.exists():
        print(f"Input JSON not found: {json_path}")
        sys.exit(1)

    with json_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    connection = None
    candidates = None

    if args.source == "csv":
        csv_path = Path(args.authors_csv).resolve()
        if not csv_path.exists():
            print(f"Authors CSV not found: {csv_path}")
            sys.exit(1)
        candidates = load_author_database(csv_path)
    else:
        connection = get_db_connection()
        print(f"Connected to PostgreSQL  table={args.db_table}  column={args.db_column}")

    try:
        updated = normalize_authors_in_sections(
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
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(updated, fh, indent=2, ensure_ascii=False)

    print(f"\nSaved normalized JSON → {output_path}")


if __name__ == "__main__":
    main()