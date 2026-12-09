"""Excel text wildcard syntax without user-supplied regular expressions."""
import fnmatch


def wildcard_pattern(text, *, whole=True):
    """Translate *, ?, and tilde-escaped literals to a bounded regex pattern.

    fnmatch emits atomic groups for intervening stars, avoiding exponential
    regex backtracking. Its bracket syntax is escaped because Excel wildcard
    criteria treat brackets literally. A final unpaired tilde is literal.
    """
    if not isinstance(text, str) or len(text.encode('utf-16-le')) // 2 > 32767:
        raise ValueError('Excel wildcard pattern exceeds the cell text limit')
    out, position = [], 0
    while position < len(text):
        character = text[position]
        if character == '~' and position + 1 < len(text):
            position += 1
            character = text[position]
            out.append('[' + character + ']' if character in '*?]' else
                       '[[]' if character == '[' else character)
        else:
            out.append('[[]' if character == '[' else '[]]' if character == ']' else character)
        position += 1
    translated = fnmatch.translate(''.join(out))
    return translated if whole else translated.removesuffix(r'\Z').removesuffix(r'\z')
