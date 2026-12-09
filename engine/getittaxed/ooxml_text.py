"""Encode and decode one OOXML ST_Xstring text node without losing literals.

Escaping is separate from XML entity escaping. An escaped leading underscore
protects the literal spelling of another escape; decoding must be one pass.
https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/d34ae755-c53f-4a44-a363-c6dd3ee018a4
"""
import re


_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")
_SURROGATE = re.compile("[\ud800-\udfff]")
# CR is valid XML but must be escaped to survive XML newline normalization.
# Tabs and line feeds remain ordinary text-node characters.
_ESCAPED_CHARACTER = "[\x00-\x08\x0b-\x1f\ufffe\uffff]"
_ESCAPE_REQUIRED = re.compile(_ESCAPED_CHARACTER)
_LITERAL_START = re.compile(r"_(?=x[0-9A-Fa-f]{4}(?:_|" + _ESCAPED_CHARACTER + r"))")


def decode_xstring(value):
    result = _ESCAPE.sub(lambda match: chr(int(match[1], 16)), value)
    if _SURROGATE.search(result):
        try:
            result = result.encode("utf-16-le", errors="surrogatepass").decode("utf-16-le")
        except UnicodeError as exc:
            raise ValueError("An OOXML string contains an unpaired UTF-16 surrogate.") from exc
    return result


def encode_xstring(value):
    if _SURROGATE.search(value):
        raise ValueError("An OOXML output string contains an unpaired UTF-16 surrogate.")
    # Protect input literals before introducing escapes for actual characters.
    # Match only the leading underscore so overlapping spellings such as
    # _x0041_x0042_ protect both starts instead of consuming their shared '_'.
    # A following control also emits '_': protect _x0041 followed by CR before
    # encoding that CR, so the two outputs cannot accidentally form _x0041_.
    protected = _LITERAL_START.sub("_x005F_", value)
    return _ESCAPE_REQUIRED.sub(lambda match: f"_x{ord(match[0]):04X}_", protected)
