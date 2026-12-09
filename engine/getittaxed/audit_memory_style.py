"""Finite observation-writing features with no historical narrative or figures.

These are observable formatting/language markers, not a judgment that a report
is well written or financially correct. Every returned value is a fixed enum.
"""
import re


FEATURES = {
    "layout": {"paragraph", "paragraphs", "bullets", "numbered_list", "mixed_list"},
    "sentences": {"one", "few", "several"},
    "paragraph_length": {"brief", "medium", "extended"},
    "word_length": {"short", "mixed", "long"},
    "formality_markers": {"formal", "conversational", "mixed", "not_observed"},
    "evidence_markers": {"present", "not_observed"},
    "value_placeholders": {"none", "one", "several"},
}
_WORDS = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", re.UNICODE)
_BOUND = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")
_NUMBER = re.compile(r"(?<!\w)[+-]?(?:\d+(?:[,.]\d+)*|\.\d+)(?:\s*%)?")
_FORMAL = {"accordingly", "therefore", "pursuant", "however", "furthermore", "consequently", "observed", "indicates", "reconciled", "variance", "evidenced"}
_PLAIN = {"okay", "hey", "basically", "stuff", "yeah", "awesome", "yep"}


def observation_style(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 32767 or text.startswith("="):
        return None
    # Replace values before sentence segmentation so a decimal separator or date
    # does not become an extra sentence. Neither values nor words are returned.
    value_count = len(_BOUND.findall(text)) + len(_NUMBER.findall(_BOUND.sub("", text)))
    clean = _NUMBER.sub(" BOUNDVALUE ", _BOUND.sub(" BOUNDVALUE ", text))
    words = [word for word in _WORDS.findall(clean) if word != "BOUNDVALUE"]
    if len(words) < 6:
        return None  # Short headings/identifiers are not narrative examples.
    paragraphs = [part for part in re.split(r"\n\s*\n", clean.strip()) if part.strip()]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    bullets = sum(bool(re.match(r"^[-*•]\s+", line)) for line in lines)
    numbered = sum(bool(re.match(r"^(?:\d+[.)]|[A-Za-z][.)])\s+", line)) for line in lines)
    if bullets and numbered:
        layout = "mixed_list"
    elif bullets:
        layout = "bullets"
    elif numbered:
        layout = "numbered_list"
    else:
        layout = "paragraphs" if len(paragraphs) > 1 else "paragraph"
    sentences = max(1, len([part for part in re.split(r"[.!?]+(?:\s|$)", clean) if _WORDS.search(part)]))
    average_paragraph = len(words) / max(1, len(paragraphs))
    average_word = sum(len(word) for word in words) / len(words)
    vocabulary = {word.casefold() for word in words}
    formal, plain = bool(vocabulary & _FORMAL), bool(vocabulary & _PLAIN)
    return {
        "layout": layout,
        "sentences": "one" if sentences == 1 else "few" if sentences <= 3 else "several",
        "paragraph_length": "brief" if average_paragraph <= 35 else "medium" if average_paragraph <= 90 else "extended",
        "word_length": "short" if average_word < 4 else "long" if average_word > 6 else "mixed",
        "formality_markers": "mixed" if formal and plain else "formal" if formal else "conversational" if plain else "not_observed",
        "evidence_markers": "present" if re.search(r"\b(?:source|evidence|workbook|records?|annexure|schedule|reference|reconciled)\b", text, re.I) else "not_observed",
        "value_placeholders": "none" if value_count == 0 else "one" if value_count == 1 else "several",
    }


def validate_style(value):
    if not isinstance(value, dict) or set(value) != set(FEATURES) or any(value[key] not in allowed for key, allowed in FEATURES.items()):
        raise ValueError("Observation style contains unsupported features or historical prose")


def historical_styles(template, reports):
    # A report-only import has no defensible change comparison. Its finite
    # features are explicitly unclassified report-text candidates; provenance
    # carries the missing template through review, retrieval and backup.
    originals = {sheet["name"]: {c["address"]: c for c in sheet.get("cells", [])}
                 for sheet in (template or {}).get("sheets", [])}
    features = []
    for report in reports:
        for sheet in report.get("sheets", []):
            if template is not None and sheet["name"] not in originals:
                continue  # An unmatched sheet has no defensible change comparison.
            for cell in sheet.get("cells", []):
                before = originals.get(sheet["name"], {}).get(cell["address"], {})
                text = cell.get("value")
                if template is not None and text == before.get("value"):
                    continue
                style = observation_style(text)
                if style is not None and style not in features:
                    features.append(style)
    return features
