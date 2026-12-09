"""Portable NOMAD datatype mappings shared by conversion and browser editing.

Only explicit NumPy bit widths establish exact integer limits. Platform-dependent
aliases retain signedness, but never borrow the converter host's integer width.
Python int has no intrinsic fixed width.
"""
from __future__ import annotations

import json
import re

# (type_kind, type_data) -> LinkML type. None: explicit Any plus a diagnostic.
TYPE_RANGES: dict[tuple[str, str], str | None] = {
    ("python", "str"): "string",
    ("python", "bool"): "boolean",
    ("python", "int"): "integer",
    ("python", "float"): "double",
    ("python", "complex"): None,
    ("numpy", "int32"): "integer",
    ("numpy", "int64"): "integer",
    ("numpy", "float32"): "float",
    ("numpy", "float64"): "double",
    ("numpy", "str_"): "string",
    ("numpy", "complex128"): None,
    ("custom", "nomad.metainfo.data_type.Datetime"): "datetime",
    ("custom", "nomad.metainfo.data_type.URL"): "uri",
    ("custom", "nomad.metainfo.data_type.Capitalized"): "string",
    ("custom", "nomad.metainfo.data_type.JSON"): None,
    ("custom", "nomad.metainfo.data_type.Any"): None,
    ("custom", "nomad.metainfo.data_type.Bytes"): None,
}
TYPE_RANGES.update({("numpy", name): "integer" for name in
                    ("int8", "int16", "uint8", "uint16", "uint32", "uint64", "int_", "uint", "intp", "uintp", "byte", "short", "intc", "longlong", "ubyte", "ushort", "uintc", "ulonglong")})
TYPE_RANGES[("numpy", "bool_")] = "boolean"

def datatype_fields(kind: str, name: str) -> tuple[dict, list[str]]:
    """Native range/limits and constraints that cannot be established portably."""
    fields = {"range": TYPE_RANGES.get((kind, name)) or "Any"}
    limitations = []
    if kind == "numpy" and fields["range"] == "integer":
        match = re.fullmatch(r"(u?)int(8|16|32|64)", name)
        if match:
            unsigned, width = match.groups()
            bits = int(width)
            fields["minimum_value"] = 0 if unsigned else -(2 ** (bits - 1))
            fields["maximum_value"] = 2 ** (bits if unsigned else bits - 1) - 1
        else:
            if name.startswith("u"):
                fields["minimum_value"] = 0
            limitations.append(f"integer width for NumPy alias {name} is not explicit; exact limits cannot be established from source_type")
    return fields, limitations


def _nomad_type(kind: str, data: str) -> str:
    """The extractor's text for a NOMAD datatype (`range.name`, annotation `source_type`)."""
    return json.dumps({"type_data": data, "type_kind": kind}, sort_keys=True)


# Editable NOMAD dtypes: the name offered, the NOMAD type, its LinkML range and
# the text NOMAD shows for it (what the extractor puts in `display_dtype`).
NOMAD_DTYPES: dict[str, dict[str, object]] = {
    name: {"source_type": _nomad_type(kind, data), "range": TYPE_RANGES[(kind, data)], "display": display}
    for name, kind, data, display in (
        ("bool", "python", "bool", "m_bool(bool)"),
        ("str", "python", "str", "m_str(str)"),
        ("datetime", "custom", "nomad.metainfo.data_type.Datetime", "Datetime"),
        ("int", "python", "int", "m_int32(int)"),
        ("float", "python", "float", "m_float64(float)"),
        ("int32", "numpy", "int32", "m_int32(int32)"),
        ("int64", "numpy", "int64", "m_int64(int64)"),
        ("float32", "numpy", "float32", "m_float32(float32)"),
        ("float64", "numpy", "float64", "m_float64(float64)"),
    )
}

for _name in ("int8", "int16", "uint8", "uint16", "uint32", "uint64", "int_", "uint", "intp", "uintp", "byte", "short", "intc", "longlong", "ubyte", "ushort", "uintc", "ulonglong", "bool_", "str_"):
    NOMAD_DTYPES[_name] = {
        "source_type": _nomad_type("numpy", _name),
        "range": TYPE_RANGES[("numpy", _name)],
        "display": _name,
    }

