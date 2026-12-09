"""
`extractor/scripts/nomad.py` against the real NOMAD profile environments.

Slow, and the environments must be set up first, so these are deselected by default:

    uv sync --project environments/<profile>
    pytest -m slow extractor/tests/test_nomad_real.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from extractor.contract import validate_document
from extractor.runner import run_script
from extractor.tests.parity import differences

pytestmark = pytest.mark.slow

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

# Modules whose display values are compared with the legacy graph.
COMPARED_MODULES = {
    "nomad-simulations": ["model_method", "model_system", "general"],
    "nomad-measurements": ["xrd.schema", "transmission.schema", "general"],
}


@pytest.fixture()
def profile(request, tmp_path, monkeypatch):
    monkeypatch.setenv("SCHEMA_STUDIO_HOME", str(tmp_path / "home"))
    from api.sources import schema_source

    selected = schema_source.SCHEMA_PROFILES[request.param]
    if not schema_source.schema_available(selected):
        pytest.skip(f"environment for {selected.key} is not set up")
    return selected


def _extract(profile, *arguments: str) -> dict:
    payload = run_script(profile.environment, SCRIPTS / "nomad.py", arguments=("--dist", profile.package_dist, *arguments))
    assert payload["ok"] is True
    return validate_document(payload["result"])


def _legacy(profile, command: str, **arguments):
    payload = run_script(profile.environment, SCRIPTS / "legacy.py", arguments=(command, json.dumps(arguments)))
    return payload["result"]


@pytest.mark.parametrize("profile", ["nomad-simulations", "nomad-measurements"], indirect=True)
def test_the_whole_profile_is_read_into_a_valid_document(profile):
    from api.sources import schema_source

    arguments = ["--base", profile.default_base_namespace]
    for method in profile.discovery:
        arguments += ["--discovery", method]
    document = _extract(profile, *arguments)

    commit = document["source"]["commit"]
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert commit == schema_source.current_schema_info(profile).commit
    assert "nomad-lab" in document["source"]["dependencies"]
    catalog = _legacy(profile, "catalog", base=profile.default_base_namespace, dist=profile.package_dist, discovery=list(profile.discovery))
    assert [module["name"] for module in document["modules"]] == [module["package"] for module in catalog["modules"]]
    assert f"{profile.default_package}.{profile.default_root}" in {item["id"] for item in document["classes"]}
    assert document["usage"]
    # Only metainfo framework references and categories may be left out.
    for row in document["report"]:
        assert row["status"] in {"skipped", "partial", "warning"}
        assert any(text in row["reason"] for text in ("framework", "Category", "declaration was not read", "defines no sections")), row


@pytest.mark.parametrize("profile", ["nomad-simulations", "nomad-measurements"], indirect=True)
def test_display_values_match_the_legacy_graph(profile):
    for name in COMPARED_MODULES[profile.key]:
        package = f"{profile.default_base_namespace}.{name}"
        document = _extract(profile, "--module", package, "--no-usage")
        graph = _legacy(profile, "graph", package=package, base_namespace=profile.default_base_namespace)

        assert any(node["kind"] == "quantity" for node in graph["nodes"]), package
        assert differences(document, graph, profile.default_base_namespace) == [], package


@pytest.mark.parametrize("profile", ["nomad-simulations", "nomad-measurements"], indirect=True)
def test_usage_matches_the_legacy_usage_index(profile):
    document = _extract(profile, "--module", profile.default_package, "--root", profile.default_root)
    class_id = f"{profile.default_package}.{profile.default_root}"

    expected = [{k: v for k, v in entry.items() if v is not None} for entry in _legacy(profile, "usage", section_id=class_id)]
    key = lambda entry: json.dumps(entry, sort_keys=True)  # noqa: E731
    assert sorted(document["usage"].get(class_id, []), key=key) == sorted(expected, key=key)


@pytest.mark.parametrize("profile", ["nomad-simulations", "nomad-measurements"], indirect=True)
def test_actual_quantity_datatypes_match_converter_and_editor(profile, tmp_path):
    """Use actual Quantity normalization in each isolated NOMAD environment."""
    from api.sources.edits import NOMAD_DTYPES, _nomad_type_fields
    from api.sources.to_linkml import convert_nomad
    from api.sources.linkml_yaml import dump_yaml
    from linkml_runtime.processing.referencevalidator import ReferenceValidator
    from linkml_runtime.utils.schemaview import SchemaView

    module = tmp_path / "dtype_probe.py"
    module.write_text('''
import builtins
from datetime import datetime
import numpy as np
from nomad.metainfo import MSection, Quantity
from nomad.metainfo.metainfo import MetainfoError

names = ''' + repr(list(NOMAD_DTYPES)) + '''
definitions = {}
for name in names:
    dtype = datetime if name == 'datetime' else getattr(builtins, name) if name in ('bool', 'str', 'int', 'float') else getattr(np, name)
    definitions[name] = Quantity(type=dtype)
Datatypes = type('Datatypes', (MSection,), {'__module__': __name__, **definitions})

# NOMAD normalizes unsigned constructor arguments to signed definitions and values.
for name in ('uint8', 'uint16', 'uint32', 'uint64'):
    section = Datatypes()
    setattr(section, name, -1)
    assert int(getattr(section, name)) == -1
    assert getattr(section, name).dtype.kind == 'i'
for name in ('longlong', 'ulonglong'):
    try:
        Quantity(type=getattr(np, name))
    except (TypeError, ValueError, MetainfoError):
        pass
    else:
        raise AssertionError(f'{name} is now accepted: review the editor mapping')
''')
    doc = _extract(profile, "--source-root", str(tmp_path), "--module", "dtype_probe", "--no-usage")
    assert doc['report'] == []
    result = convert_nomad(doc)
    owner = 'dtype_probe.Datatypes'
    attrs = result.schema['classes'][owner]['attributes']
    raw_attrs = {attr['name']: attr for row in doc['classes'] if row['id'] == owner for attr in row['attributes']}
    for name in NOMAD_DTYPES:
        raw_type = json.loads(raw_attrs[name]['range']['name'])
        assert raw_type == json.loads(NOMAD_DTYPES[name]['source_type']), name
        imported = attrs[name]
        edited = _nomad_type_fields(result.schema, 'quantity', {'dtype': name})
        for field in ('range', 'minimum_value', 'maximum_value'):
            assert imported.get(field) == edited.get(field), (name, field)
        assert imported['annotations']['display_dtype'] == edited['annotations']['display_dtype'], name
        assert json.loads(imported['annotations']['source_type']) == raw_type
    for bits in (8, 16, 32, 64):
        signed, unsigned = attrs[f'int{bits}'], attrs[f'uint{bits}']
        assert json.loads(unsigned['annotations']['source_type'])['type_data'] == f'int{bits}'
        for slot in (signed, unsigned):
            assert slot['minimum_value'] == -(2**(bits-1))
            assert slot['maximum_value'] == 2**(bits-1)-1
    assert attrs['float16']['range'] == 'float'
    assert json.loads(attrs['float16']['annotations']['source_type'])['type_data'] == 'float16'
    assert len(result.report) == 1
    assert result.report[0]['path'] == f'{owner}.float16'
    assert 'half-precision' in result.report[0]['reason']
    text = dump_yaml(result.schema, profile=profile.key, source=doc['source'], tools={})
    assert dump_yaml(result.schema, profile=profile.key, source=doc['source'], tools={}) == text
    validator = ReferenceValidator(SchemaView(text))
    assert not validator.validate({'uint64': -1, 'int64': 2**63-1, 'float16': 1.5}, target=owner).results
    assert validator.validate({'uint8': 128}, target=owner).results
