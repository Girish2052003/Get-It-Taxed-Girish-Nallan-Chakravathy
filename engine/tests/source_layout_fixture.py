"""Explicit layout declarations for synthetic authored source fixtures.

Callers supply the captions and requirement they authored. This helper never
reads an inferred source header or manufactures a production interpretation.
It exists only in the test tree; ordinary model planning still makes and reviews
its own current-source declaration.
"""

import copy


def source_header(captions, requirement, *, row=1, mode="header", preamble=()):
    return {"mode": mode, "row": row,
            "cells": [{"column": column, "value": value}
                      for column, value in enumerate(captions, 1) if value is not None and value != ""],
            "preamble": copy.deepcopy(list(preamble)), "requirement": copy.deepcopy(requirement)}


def with_headers(operation, declarations):
    result = copy.deepcopy(operation)
    if "table_id" in result:
        if "relation" in result:
            raise ValueError("An authored fixture cannot select both a table and a relation")
        result["relation"] = {"type": "source", "table_id": result.pop("table_id")}
    used = set()

    def bind(node):
        kind = node["type"]
        if kind in ("source", "family"):
            identity = node["table_id" if kind == "source" else "family_id"]
            if identity in declarations:
                if "header" in node:
                    raise ValueError("An authored fixture has two header decisions for one source")
                node["header"] = copy.deepcopy(declarations[identity])
                used.add(identity)
        elif kind == "union":
            for child in node["inputs"]:
                bind(child)
        elif kind == "join":
            bind(node["left"])
            bind(node["right"])
        elif kind in ("group", "project"):
            bind(node["input"])
        else:
            raise ValueError("Unrecognized relation in an authored fixture")

    if "relation" in result:
        bind(result["relation"])
    if set(declarations) != used:
        raise ValueError("An authored header decision does not identify a selected relation leaf")
    return result
