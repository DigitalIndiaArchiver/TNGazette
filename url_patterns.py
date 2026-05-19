"""
Tamil Nadu Gazette URL Pattern Engine

Handles URL construction, parsing, and variant generation across all eras
of the TN Stationery & Printing Department website.

Eras:
  - 2008: Hyphen-separated, inconsistent prefix (e.g. 358-Ex-VI-1.pdf)
  - 2009-2016: Hyphen-separated with Ex prefix (e.g. 100-Ex-II-2.pdf)
  - 2017-2022: Underscore-separated (e.g. 100_Ex_II_2.pdf)
  - 2023+: Underscore-separated with year suffix (e.g. 116_Ex_IV_2_2023.pdf)

Regular Gazettes follow similar but simpler patterns:
  - 2008-2016: {issue}-{Part}-{Section}.pdf (e.g. 49-II-2.pdf)
  - 2017-2022: {issue}_{Part}_{Section}.pdf (e.g. 10_I.pdf)
  - 2023+: {issue}_{Part}_{Section}_{year}.pdf
"""

import re
from urllib.parse import quote, unquote
import base64
from typing import Optional
from dataclasses import dataclass, field


# Map of Part names to abbreviations used in URLs
PART_ABBREVS = {
    "Part I": "I",
    "Part II": "II",
    "Part III": "III",
    "Part IV": "IV",
    "Part V": "V",
    "Part VI": "VI",
    "Part VII": "VII",
    "Part P": "P",  # Extraordinary Part
}

SECTION_ABBREVS = {
    "Section 1": "1",
    "Section 2": "2",
    "Section 3": "3",
    "Section 3(a)": "3a",
    "Section 3(b)": "3(b)",
    "Section 4": "4",
    "Section 1a": "1a",
    "Section 1b": "1b",
}


@dataclass
class GazettePartSection:
    """Represents a Part and Section of the gazette."""
    part: str  # e.g. "II", "IV", "VI"
    section: str  # e.g. "1", "2", "1a", "3(b)"
    is_extraordinary: bool = True
    is_tamil: bool = False
    is_supplement: bool = False
    extra: str = ""  # e.g. "E" for Extra, "P" for Part prefix


def parse_gazette_number(gazette_number: str) -> Optional[GazettePartSection]:
    """
    Parse a gazette number string like 'Part IV-Section 2' into PartSection.
    Returns None if it can't be parsed.
    """
    if not gazette_number:
        return None

    # Normalize: handle various separators
    gn = gazette_number.strip()

    # Patterns like "Part IV-Section 2", "Part IV-Section 1a", "Part IV - Section 2"
    m = re.match(
        r"Part\s+([IVXL]+)\s*[-—]\s*Section\s+(\d+(?:\w|\(\w\))?)",
        gn, re.IGNORECASE
    )
    if m:
        return GazettePartSection(
            part=m.group(1).upper(),
            section=m.group(2).lower(),
            is_extraordinary=False,
        )

    # Patterns like "Part VI—Section 1" (em-dash)
    m = re.match(
        r"Part\s+([IVXL]+)\s*[—–-]\s*Section\s+(\d+(?:\w|\(\w\))?)",
        gn, re.IGNORECASE
    )
    if m:
        return GazettePartSection(
            part=m.group(1).upper(),
            section=m.group(2).lower(),
            is_extraordinary=False,
        )

    # Extraordinary patterns
    # "Part IV-Section 2" but marked as extraordinary via context
    m = re.match(
        r"Part\s+([IVXL]+)\s*[-—–]\s*Section\s+(\d+(?:\w|\(\w\))?)",
        gn, re.IGNORECASE
    )
    if m:
        return GazettePartSection(
            part=m.group(1).upper(),
            section=m.group(2).lower(),
            is_extraordinary=True,
        )

    # Try abbreviated: "II-1", "VI-2", "IV-2"
    m = re.match(r"^([IVXL]+)\s*[-_]\s*(\d+(?:\w|\(\w\))?)$", gn, re.IGNORECASE)
    if m:
        return GazettePartSection(
            part=m.group(1).upper(),
            section=m.group(2).lower(),
        )

    # Try full names like "Part I" (no section, for regular gazettes)
    m = re.match(r"Part\s+([IVXL]+)\s*$", gn, re.IGNORECASE)
    if m:
        return GazettePartSection(
            part=m.group(1).upper(),
            section="",
        )

    return None


def parse_extraordinary_url(url: str) -> Optional[dict]:
    """
    Parse an extraordinary gazette URL to extract metadata.
    E.g. 'http://.../extraordinary/2023/116_Ex_IV_2_2023.pdf'
    Returns dict with: issue_no, year, part, section, format_era
    """
    fname = url.split("/")[-1].replace(".pdf", "")

    # Pattern: 2023+ format: {issue}_Ex_{Part}_{Section}_{year}
    m = re.match(r"^(\d+)[-_]Ex[-_]?P?[-_]?([IVXL]+)[-_]([\d\w()]+)[-_](\d{4})$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": int(m.group(4)),
            "format_era": "2023+",
        }

    # Pattern with E suffix: {issue}_Ex_{Part}_{Section}_E_{year}
    m = re.match(r"^(\d+)[-_]Ex[-_]?P?[-_]?([IVXL]+)[-_]([\d\w()]+)[-_]E[-_]?(\d{4})$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": int(m.group(4)),
            "format_era": "2023+",
            "extra": "E",
        }

    # Pattern 2017-2022: {issue}_Ex_{Part}_{Section}
    m = re.match(r"^(\d+)[-_]Ex[-_]?P?[-_]?([IVXL]+)[-_](\d+\w?)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2017-2022",
        }

    # Pattern with E: {issue}_Ex_{Part}_{Section}_E
    m = re.match(r"^(\d+)[-_]Ex[-_]?P?[-_]?([IVXL]+)[-_](\d+\w?)[-_]E$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2017-2022",
            "extra": "E",
        }

    # Pattern 2009-2016: {issue}-Ex-{Part}-{Section} (hyphens)
    m = re.match(r"^(\d+)-Ex-?P?-([IVXL]+)-(\d+\w?(?:\(\w\))?)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2009-2016",
        }

    # Pattern 2008: {issue}-{Ex|P}-{Part}-{Section} (various separators)
    m = re.match(r"^(\d+)-([ExP]+)-([IVXL]+)-(\d+\w?(?:\(\w\))?)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(3).upper(),
            "section": m.group(4).lower(),
            "year": None,
            "format_era": "2008",
        }

    # 2008 variant: {issue}-{Part}-{Section} (no Ex prefix)
    m = re.match(r"^(\d+)-([IVXL]+)-(\d+\w?(?:\(\w\))?)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2008",
        }

    return None


def parse_gazette_url(url: str) -> Optional[dict]:
    """
    Parse a regular gazette URL to extract metadata.
    E.g. 'http://.../gazette/2023/16_III_1b_2023.pdf'
    """
    fname = url.split("/")[-1].replace(".pdf", "")
    if not fname:
        return None

    # 2023+ format: {issue}_{Part}_{Section}_{year}
    m = re.match(r"^(\d+)_([IVXL]+)_(\d+\w?)_(\d{4})$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": int(m.group(4)),
            "format_era": "2023+",
        }

    # 2023+ with T-Sup: {issue}_{Part}_{Section}_T_Sup_{year}
    m = re.match(r"^(\d+)_([IVXL]+)_(\d+\w?)_T_Sup_(\d{4})$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": int(m.group(4)),
            "format_era": "2023+",
            "is_tamil": True,
            "is_supplement": True,
        }

    # 2017-2022: {issue}_{Part}_{Section}
    m = re.match(r"^(\d+)_([IVXL]+)_(\d+\w?)(?:_T_Sup)?$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2017-2022",
            "is_tamil": "_T_Sup" in fname.lower(),
            "is_supplement": "sup" in fname.lower(),
        }

    # 2008-2016: {issue}-{Part}-{Section}
    m = re.match(r"^(\d+)-([IVXL]+)-(\d+\w?(?:\(\w\))?)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2008-2016",
        }

    # 2008-2016 with T-Sup: {issue}-{Part}-{Section}-T-Sup
    m = re.match(r"^(\d+)-([IVXL]+)-(\d+\w?(?:\(\w\))?)-T-Sup$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(1)),
            "part": m.group(2).upper(),
            "section": m.group(3).lower(),
            "year": None,
            "format_era": "2008-2016",
            "is_tamil": True,
            "is_supplement": True,
        }

    # 2008 variant: {Part}-{Section}-{issue}
    m = re.match(r"^([IVXL]+)-(\d+\w?(?:\(\w\))?)-(\d+)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(3)),
            "part": m.group(1).upper(),
            "section": m.group(2).lower(),
            "year": None,
            "format_era": "2008",
        }

    # Special: Part-1, VI-1-T-Sup format from 2008
    m = re.match(r"^([IVXL]+)-(\d+)(?:T|-t)?(?:-Sup)?-(\d+)$", fname, re.IGNORECASE)
    if m:
        return {
            "issue_no": int(m.group(3)),
            "part": m.group(1).upper(),
            "section": m.group(2),
            "year": None,
            "format_era": "2008",
            "is_tamil": "T" in fname.upper() or "t" in fname,
        }

    return None


def construct_extraordinary_url(
    issue_no: int,
    part: str,
    section: str,
    year: int,
    base_url: str = "http://www.stationeryprinting.tn.gov.in",
    era: Optional[str] = None,
) -> list[str]:
    """
    Construct all possible extraordinary PDF URLs for the given metadata.
    Returns a list of URLs in priority order (newest format first).
    """
    part_upper = part.upper().replace("PART ", "")
    # Normalize section
    section_lower = section.lower().replace("section ", "").replace(" ", "")

    # Normalize part notation: "II" stays, "VI" stays, "III" stays
    # Handle Roman numeral edge cases

    urls = []
    base = f"{base_url}/extraordinary/{year}"

    if era is None:
        era = "auto"

    if era == "auto" or era == "2023+":
        # 2023+ format with year suffix
        urls.append(f"{base}/{issue_no}_Ex_{part_upper}_{section_lower}_{year}.pdf")
        # Also try with Ex-P prefix (some extraordinary parts)
        urls.append(f"{base}/{issue_no}_Ex_P_{part_upper}_{section_lower}_{year}.pdf")

    if era == "auto" or era == "2017-2022":
        if year <= 2022:
            urls.append(f"{base}/{issue_no}_Ex_{part_upper}_{section_lower}.pdf")
            urls.append(f"{base}/{issue_no}_Ex_P_{part_upper}_{section_lower}.pdf")

    if era == "auto" or era == "2009-2016":
        if year <= 2016:
            urls.append(f"{base}/{issue_no}-Ex-{part_upper}-{section_lower}.pdf")
            urls.append(f"{base}/{issue_no}-Ex-P-{part_upper}-{section_lower}.pdf")

    if era == "auto" or era == "2008":
        if year <= 2009:
            urls.append(f"{base}/{issue_no}-Ex-{part_upper}-{section_lower}.pdf")
            urls.append(f"{base}/{issue_no}-P-{part_upper}-{section_lower}.pdf")

    return urls


def construct_gazette_url(
    issue_no: int,
    part: str,
    section: str,
    year: int,
    base_url: str = "http://www.stationeryprinting.tn.gov.in",
    era: Optional[str] = None,
    include_tamil: bool = True,
) -> list[str]:
    """
    Construct all possible regular gazette PDF URLs for the given metadata.
    Returns a list of URLs in priority order (newest format first).
    """
    part_upper = part.upper().replace("PART ", "")
    section_lower = section.lower().replace("section ", "").replace(" ", "")
    base = f"{base_url}/gazette/{year}"

    urls = []

    if era is None:
        era = "auto"

    if era == "auto" or era == "2023+":
        urls.append(f"{base}/{issue_no}_{part_upper}_{section_lower}_{year}.pdf")

    if era == "auto" or era == "2017-2022":
        if year <= 2022:
            urls.append(f"{base}/{issue_no}_{part_upper}_{section_lower}.pdf")

    if era == "auto" or era == "2008-2016":
        if year <= 2016:
            urls.append(f"{base}/{issue_no}-{part_upper}-{section_lower}.pdf")

    if era == "auto" or era == "2008":
        if year <= 2009:
            # 2008 had reversed format: Part-Section-Issue
            urls.append(f"{base}/{part_upper}-{section_lower}-{issue_no}.pdf")

    # Tamil supplement variants
    if include_tamil:
        tamil_urls = []
        for url in urls:
            base_no_ext = url.replace(".pdf", "")
            tamil_urls.append(f"{base_no_ext}_T.pdf")
            tamil_urls.append(f"{base_no_ext}_T_Sup.pdf")
            tamil_urls.append(f"{base_no_ext}-T.pdf")
            tamil_urls.append(f"{base_no_ext}-T-Sup.pdf")
        urls.extend(tamil_urls)

    return urls


def try_decode_base64_param(value: str) -> str:
    """
    Try to decode a potentially base64-encoded URL parameter.
    Returns the decoded string if it's valid base64 and looks like meaningful text,
    otherwise returns the original value.
    """
    import base64 as b64

    # If it looks like plain text, return as-is
    if re.match(r'^[a-zA-Z0-9_\-./]+$', value) and not value.endswith('='):
        return value

    try:
        # Add padding if needed
        missing_padding = len(value) % 4
        if missing_padding:
            padded = value + '=' * (4 - missing_padding)
        else:
            padded = value
        decoded = b64.b64decode(padded).decode('utf-8')
        # Only return if the decoded value looks like meaningful data
        if re.match(r'^[a-zA-Z0-9_\-./?=& ]+$', decoded):
            return decoded
    except Exception:
        pass

    return value


def parse_listing_url_params(url: str) -> dict:
    """
    Parse listing page URLs that might have base64-encoded parameters.
    E.g. 'extraord_list.php?year=MjAyNQ==' or 'gazette_det.php?issueno=MTY='
    """
    from urllib.parse import urlparse, parse_qs

    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    result = {}

    for key, values in params.items():
        val = values[0]
        decoded = try_decode_base64_param(val)
        result[key] = {
            "raw": val,
            "decoded": decoded if decoded != val else None,
            "value": decoded,
        }

    return result


def generate_listing_page_urls(year: Optional[int] = None, base_url: str = "http://www.stationeryprinting.tn.gov.in"):
    """
    Generate all possible listing page URLs for a given year.
    Handles both plain and base64-encoded parameter variants.
    """
    year_str = str(year) if year else ""

    # Base64 of common year values
    year_b64 = {}
    for y in range(2008, 2027):
        year_b64[str(y)] = base64.b64encode(str(y).encode()).decode().rstrip('=')

    urls = []

    # Extraordinary listing pages
    if year:
        urls.append(f"{base_url}/extraordinary/extraord_list{year}.php")
        urls.append(f"{base_url}/extraordinary/extraord_list.php?year={year}")
        # Base64 variant
        if year_str in year_b64:
            urls.append(f"{base_url}/extraordinary/extraord_list.php?year={year_b64[year_str]}")
    else:
        urls.append(f"{base_url}/extraordinary/extraord_list.php")

    # Gazette listing pages
    if year:
        urls.append(f"{base_url}/gazette/gazette_list{year}.php")
        urls.append(f"{base_url}/gazette/gazette_list.php?year={year}")
        if year_str in year_b64:
            urls.append(f"{base_url}/gazette/gazette_list.php?year={year_b64[year_str]}")
    else:
        urls.append(f"{base_url}/gazette/gazette_list.php")

    # Gazette detail pages
    if year:
        urls.append(f"{base_url}/gazette/gazette_det{year}.php")
        urls.append(f"{base_url}/gazette/gazette_det.php?year={year}")
        if year_str in year_b64:
            urls.append(f"{base_url}/gazette/gazette_det.php?year={year_b64[year_str]}")
    else:
        urls.append(f"{base_url}/gazette/gazette_det.php")

    return urls


def extract_roman_to_int(roman: str) -> int:
    """Convert Roman numeral to integer."""
    roman = roman.upper()
    val = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}
    total = 0
    prev = 0
    for c in reversed(roman):
        if val[c] >= prev:
            total += val[c]
        else:
            total -= val[c]
        prev = val[c]
    return total


if __name__ == "__main__":
    # Test parsing
    test_urls = [
        "http://www.stationeryprinting.tn.gov.in/extraordinary/2008/358-Ex-VI-1.pdf",
        "http://www.stationeryprinting.tn.gov.in/extraordinary/2015/100-Ex-VI-2.pdf",
        "http://www.stationeryprinting.tn.gov.in/extraordinary/2020/100_Ex_II_2.pdf",
        "http://www.stationeryprinting.tn.gov.in/extraordinary/2023/116_Ex_IV_2_2023.pdf",
        "http://www.stationeryprinting.tn.gov.in/gazette/2008/VI-1-39.pdf",
        "http://www.stationeryprinting.tn.gov.in/gazette/2020/10_III_1a.pdf",
        "http://www.stationeryprinting.tn.gov.in/gazette/2023/16_III_1b_2023.pdf",
    ]

    for url in test_urls:
        if "extraordinary" in url:
            parsed = parse_extraordinary_url(url)
        else:
            parsed = parse_gazette_url(url)
        print(f"URL: {url.split('/')[-1]}")
        print(f"  Parsed: {parsed}")
        print()

    # Test construction
    print("=== Construction ===")
    urls = construct_extraordinary_url(116, "IV", "2", 2023)
    print(f"Extra 116 IV-2 2023: {urls}")

    urls = construct_extraordinary_url(358, "VI", "1", 2008)
    print(f"Extra 358 VI-1 2008: {urls}")

    urls = construct_gazette_url(16, "III", "1b", 2023)
    print(f"Gazette 16 III-1b 2023: {urls[:3]}")

    # Test base64
    print("\n=== Base64 ===")
    for year in [2024, 2025, 2026]:
        encoded = base64.b64encode(str(year).encode()).decode().rstrip('=')
        decoded = try_decode_base64_param(encoded)
        print(f"{year} -> b64: {encoded} -> decoded: {decoded}")
