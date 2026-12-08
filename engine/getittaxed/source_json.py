"""Incremental strict JSON array decoding with memory bounded by a record."""

import json


def iter_array(stream, decoder, chunk_size=65536):
    buffer, position, ended = "", 0, False

    def refill():
        nonlocal buffer, position, ended
        more = stream.read(chunk_size)
        buffer = buffer[position:] + more
        position = 0
        ended = not more

    def next_character():
        nonlocal position
        while True:
            while position < len(buffer) and buffer[position] in " \t\r\n":
                position += 1
            if position < len(buffer):
                return buffer[position]
            if ended:
                return ""
            refill()

    if next_character() != "[":
        raise ValueError("JSON record stream requires an array")
    position += 1
    if next_character() != "]":
        while True:
            while True:
                try:
                    value, finish = decoder.raw_decode(buffer, position)
                    break
                except json.JSONDecodeError:
                    if ended:
                        raise
                    refill()
            position = finish
            yield value
            separator = next_character()
            if separator == "]":
                break
            if separator != ",":
                raise ValueError("JSON array item lacks a comma or closing bracket")
            position += 1
            if next_character() in ("", "]"):
                raise ValueError("JSON array has a missing item after its comma")
    position += 1
    if next_character():
        raise ValueError("Trailing data after JSON array")
