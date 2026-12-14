"""Strict streaming JSON readers; working memory is bounded by the largest item."""

import json
import re

_BOUNDARY = re.compile(r'[ \t\r\n,\]}:]')


class _Cursor:
    def __init__(self, stream, decoder, chunk_size):
        if type(chunk_size) is not int or chunk_size < 1:
            raise ValueError("JSON chunk size must be a positive integer")
        self.stream, self.decoder, self.chunk_size = stream, decoder, chunk_size
        self.buffer, self.position, self.ended = "", 0, False

    def refill(self):
        more = self.stream.read(self.chunk_size)
        self.buffer = self.buffer[self.position:] + more
        self.position = 0
        self.ended = not more

    def peek(self):
        while True:
            while self.position < len(self.buffer) and self.buffer[self.position] in " \t\r\n":
                self.position += 1
            if self.position < len(self.buffer):
                return self.buffer[self.position]
            if self.ended:
                return ""
            self.refill()

    def expect(self, character):
        if self.peek() != character:
            raise ValueError(f"Expected {character!r} in JSON stream")
        self.position += 1

    def value(self):
        first = self.peek()
        if not first:
            raise ValueError("Missing JSON value")
        if first not in '[{"':
            # raw_decode may accept a prefix of a number at a chunk boundary.
            # Read the complete scalar token, then validate with the same decoder.
            parts = []
            while True:
                boundary = _BOUNDARY.search(self.buffer, self.position)
                end = boundary.start() if boundary else len(self.buffer)
                parts.append(self.buffer[self.position:end])
                self.position = end
                if boundary or self.ended:
                    return self.decoder.decode("".join(parts))
                self.refill()
        while True:
            try:
                value, finish = self.decoder.raw_decode(self.buffer, self.position)
            except json.JSONDecodeError:
                if self.ended:
                    raise
                self.refill()
            else:
                self.position = finish
                return value

    def array(self):
        self.expect("[")
        if self.peek() == "]":
            self.position += 1
            return
        while True:
            value = self.value()
            separator = self.peek()
            if separator == "]":
                self.position += 1
                yield value
                return
            if separator != ",":
                raise ValueError("JSON array item lacks a comma or closing bracket")
            self.position += 1
            if self.peek() in ("", "]"):
                raise ValueError("JSON array has a missing item after its comma")
            yield value

    def named_arrays(self):
        self.expect("{")
        seen = set()
        if self.peek() == "}":
            self.position += 1
            return
        while True:
            if self.peek() != '"':
                raise ValueError("JSON object requires a quoted member name")
            name = self.value()
            if name in seen:
                raise ValueError(f"Duplicate JSON key {name!r}")
            seen.add(name)
            self.expect(":")
            if self.peek() != "[":
                raise _NotNamedArrays()
            rows = self.array()
            yield name, rows
            # The next member begins only after the current array closes.
            for _ in rows:
                pass
            separator = self.peek()
            if separator == "}":
                self.position += 1
                return
            if separator != ",":
                raise ValueError("JSON object member lacks a comma or closing brace")
            self.position += 1

    def finish(self):
        if self.peek():
            raise ValueError("Trailing data after JSON value")


class _NotNamedArrays(ValueError):
    """The object has an ordinary non-array field, rather than only tables."""


def iter_array(stream, decoder, chunk_size=65536):
    cursor = _Cursor(stream, decoder, chunk_size)
    yield from cursor.array()
    cursor.finish()


def has_named_arrays(stream, decoder, chunk_size=65536):
    """Probe a seekable object without retaining its array contents; rewind always.

    Preserve the existing distinction: a nonempty object of arrays defines
    named tables; an empty or mixed object is an ordinary single record.
    """
    start = stream.tell()
    cursor = _Cursor(stream, decoder, chunk_size)
    try:
        count = 0
        for _, rows in cursor.named_arrays():
            count += 1
            for _ in rows:
                pass
        cursor.finish()
        return count > 0
    except _NotNamedArrays:
        return False
    finally:
        stream.seek(start)


def iter_named_arrays(stream, decoder, chunk_size=65536):
    """Yield table names and sequential item iterators after a successful probe."""
    cursor = _Cursor(stream, decoder, chunk_size)
    yield from cursor.named_arrays()
    cursor.finish()


def nested_scalar_fields(record):
    """Expose object scalars with reversible RFC 6901 paths; never expand arrays.

    Top-level fields retain their existing spelling and all original structured
    values are preserved. A source-wide collision check belongs to the table
    reader because a literal name may first occur in a later record.
    """
    def escape(key):
        return key.replace("~", "~0").replace("/", "~1")

    pending = []
    for key, value in reversed(tuple(record.items())):
        if isinstance(value, dict):
            pending.append(("/" + escape(key), value))
    while pending:
        pointer, value = pending.pop()
        if isinstance(value, dict):
            for key, child in reversed(tuple(value.items())):
                pending.append((pointer + "/" + escape(key), child))
        elif not isinstance(value, list):
            yield "json-pointer:" + pointer, pointer, value
