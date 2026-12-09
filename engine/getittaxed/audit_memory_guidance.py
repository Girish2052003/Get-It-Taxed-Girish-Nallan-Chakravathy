"""Bounded human corrections preserve method meaning without historical values.

This produces quoted, untrusted guidance, not a requirement, operation or value
binding. The current workbook and current source evidence still govern execution.
"""
import re
import unicodedata


MAX_GUIDANCE_BYTES = 1400
VALUE = "{current_requirement_value}"
PERIOD = "{current_period}"
REFERENCE = "{current_source_reference}"
CREDENTIAL = "{redacted_credential}"
_EXT = r"(?:xlsx|xlsm|xltx|xltm|xlsb|xls|csv|tsv|jsonl|ndjson|json|ods|xml|pdf|docx|doc|txt|log|zip|gtmemory|pfx|pem|key)"
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_NUMBER_WORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|trillion|lakh|crore|dozen)"


def correction_guidance(note):
    if not isinstance(note, str):
        raise ValueError("Correction guidance must be text")
    # Compatibility normalization turns Unicode Roman numerals into letters;
    # redact those numeric characters first so they cannot become hidden values.
    note = "".join(" " + VALUE + " " if c.isnumeric() and not c.isdecimal() else c for c in note)
    text = unicodedata.normalize("NFKC", note)
    text = "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C"))
    text = text.translate(str.maketrans({"∕": "/", "⁄": "/", "“": '"', "”": '"', "‘": "'", "’": "'"}))
    # Canonicalize horizontal spacing before recognizing labels. Otherwise an
    # ordinary 'API  key' could become a new credential match on a second pass.
    text = re.sub(r"[ \t]+", " ", text)
    # Header schemes (Bearer/Basic) and multiword passphrases belong to the
    # credential value too. Keep only a clearly delimited following explanation.
    text = re.sub(r"(?i)(?<!\w)[\"']?(?:api[_ -]?(?:key|secret)|password|(?:client[_ -]?)?secret(?:[_ -]?key)?|(?:(?:access|refresh)[_ -]?)?token|authorization)[\"']?\s*[:=]\s*"
                  r"(?:\"(?:\\.|[^\"\\\r\n])*\"|'(?:\\.|[^'\\\r\n])*'|[^;\r\n]*)", CREDENTIAL, text)
    text = re.sub(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>\"']+", REFERENCE, text)
    text = re.sub(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", REFERENCE, text)
    # Quoted and ordinary local paths, including spaces before a known file suffix.
    text = re.sub(r"[\"'](?:[A-Za-z]:[\\/]|\\\\|/|\.\.?[\\/])[^\"'\r\n]+[\"']", REFERENCE, text)
    text = re.sub(r"(?i)(?:[A-Z]:[\\/]|\\\\|(?<!\w)/|\.\.?[\\/])[^\r\n;<>\"']*?\." + _EXT + r"\b", REFERENCE, text)
    text = re.sub(r"(?:[A-Za-z]:[\\/]|\\\\|(?<!\w)/|\.\.?[\\/])[^\s,;<>\"']+", REFERENCE, text)
    text = re.sub(r"(?i)(?<!\w)[\w.-]+\." + _EXT + r"\b", REFERENCE, text)
    text = re.sub(r"(?i)\b(?:table_id|file_id|record_id|transaction_id)\s*[:=]\s*[^\s,;]+", REFERENCE, text)
    text = re.sub(r"(?i)\b[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b|\b[a-f0-9]{24,64}\b", REFERENCE, text)
    text = re.sub(r"\b(?:[A-Za-z]{1,12}[-_])+\d[A-Za-z0-9_-]*\b", REFERENCE, text)
    # Dates/periods are rebound as one concept, before general amount redaction.
    text = re.sub(r"(?i)\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b", PERIOD, text)
    text = re.sub(r"(?i)\b(?:" + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"(?:\s+\d{4})?|" + _MONTH + r"\s+\d{4})\b", PERIOD, text)
    text = re.sub(r"(?i)\b(?:Q[1-4]|H[12]|FY)\s*(?:['-]?\d{2,4}(?:[-/]\d{2,4})?)?\b", PERIOD, text)
    text = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", PERIOD, text)
    text = re.sub(r"(?i)\b" + _NUMBER_WORD + r"(?:(?:\s+and)?[\s-]+" + _NUMBER_WORD + r")*\b", VALUE, text)
    text = re.sub(r"[$€£₹¥]?\s*[+-]?\d+(?:[,.]\d+)*(?:[eE][+-]?\d+)?(?:\s*[kKmMbB]\b)?\s*%?", lambda m: " " + VALUE + " ", text)
    # Any remaining Unicode number representation is still a historical literal.
    text = "".join(VALUE if c.isnumeric() else c for c in text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text).strip()
    if len(text.encode("utf-8")) > MAX_GUIDANCE_BYTES:
        raise ValueError("Keep reusable correction guidance within 1400 UTF-8 bytes; shorten the method explanation instead of importing an entire old report")
    return text


def validate_guidance(value):
    if not isinstance(value, str) or not value.strip() or correction_guidance(value) != value:
        raise ValueError("Corrective guidance must contain only bounded sanitized method text and fresh current-input placeholders")
