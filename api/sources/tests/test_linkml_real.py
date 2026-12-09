"""LinkML export from the real profile environments.

Slow, and the environments must be set up first, so these are deselected by default:

    uv sync --project environments/<profile>
    pytest -m slow api/sources/tests/test_linkml_real.py
"""
from __future__ import annotations

import json
from collections import Counter

import pytest
from linkml_runtime.utils.schemaview import SchemaView

pytestmark = pytest.mark.slow

MODULES = {
    "nomad-simulations": ["nomad_simulations.schema_packages.model_method", "nomad_simulations.schema_packages.general"],
    "nomad-measurements": ["nomad_measurements.xrd.schema", "nomad_measurements.general"],
    "bam-masterdata-v0": ["bam_masterdata.datamodel.v0.object_types", "bam_masterdata.datamodel.v0.creep_test.object_types"],
}


@pytest.mark.parametrize("key,module", [(key, module) for key, modules in MODULES.items() for module in modules])
def test_module_exports_and_loads(key, module, studio_home):
    from api.sources.schema_source import SCHEMA_PROFILES, schema_available
    from api.sources.linkml_yaml import export_name
    from api.sources.snapshots import get_snapshot, snapshot_yaml

    profile = SCHEMA_PROFILES[key]
    if not schema_available(profile):
        pytest.skip(f"environment for {key} is not set up")
    snapshot = get_snapshot(profile, module)
    text = snapshot_yaml(snapshot)
    assert snapshot_yaml(snapshot) == text
    view = SchemaView(text)
    document = snapshot["extraction"]
    for row in document["classes"]:
        induced = {str(slot.name) for slot in view.class_induced_slots(export_name(row["id"]))}
        assert induced == {ref["name"] for ref in row["effective_attributes"]}, row["id"]
    assert not [row for row in snapshot["report"] if row["reason"].startswith("inheritance mismatch")]


@pytest.mark.parametrize("key", sorted(MODULES))
def test_whole_profile_converts(key, studio_home):
    from api.sources.schema_source import SCHEMA_PROFILES, schema_available
    from api.sources.snapshots import get_snapshot

    profile = SCHEMA_PROFILES[key]
    if not schema_available(profile):
        pytest.skip(f"environment for {key} is not set up")
    snapshot = get_snapshot(profile)
    assert len(set(snapshot["linkml"]["classes"]) - {"Any"}) == len(snapshot["extraction"]["classes"])
    if key.startswith("nomad-"):
        _check_nomad_profile(snapshot)


def _check_nomad_profile(snapshot):
    """Audit the full real profile, including diagnostics and numeric definitions."""
    from api.sources.core import snapshot_yaml
    from api.sources.linkml_yaml import export_name

    text = snapshot_yaml(snapshot)
    assert snapshot_yaml(snapshot) == text
    view = SchemaView(text)
    known_ranges = set(view.all_classes()) | set(view.all_enums()) | set(view.all_types())
    for cls in view.all_classes().values():
        for slot in cls.attributes.values():
            assert slot.range in known_ranges, (cls.name, slot.name, slot.range)
    types = Counter()
    for row in snapshot["extraction"]["classes"]:
        attributes = snapshot["linkml"]["classes"][row["id"]].get("attributes", {})
        assert set(str(slot.name) for slot in view.class_induced_slots(export_name(row["id"]))) == {
            ref["name"] for ref in row["effective_attributes"]
        }
        for attr in row["attributes"]:
            if attr["range"]["kind"] != "datatype":
                continue
            try:
                dtype = json.loads(attr["range"]["name"])
            except ValueError:
                continue
            kind, name = dtype.get("type_kind"), dtype.get("type_data")
            types[f"{kind}:{name}"] += 1
            slot = attributes[attr["name"]]
            if kind == "numpy" and name in ("int8", "int16", "int32", "int64"):
                bits = int(name[3:])
                assert slot["range"] == "integer"
                assert slot["minimum_value"] == -(2**(bits-1))
                assert slot["maximum_value"] == 2**(bits-1)-1
            if kind in ("python", "numpy") and name in ("bool", "bool_"):
                assert slot["range"] == "boolean"
            if kind in ("python", "numpy") and name in ("float", "float16", "float32", "float64"):
                assert slot["range"] == ("float" if name in ("float16", "float32") else "double")
    added = snapshot["report"][len(snapshot["extraction"]["report"]):]
    expected = (
        "symbolic shape dimensions", "unmapped source type:", "unmapped source unit:", "refused source unit:",
        "serialized reference retained", "multidimensional array preserved", "linkml:Any retains",
        "source type settings", "exclusive bound", "bound ", "capitalization normalization",
        "NOMAD derived ", "NOMAD virtual ", "NOMAD cached ", "NOMAD flexible_unit ",
        "NOMAD dimensionality ", "NOMAD variable ", "full-storage quantity represented conceptually",
        "float16 mapped to float;",
    )
    assert not [row for row in added if row["status"] != "partial" or not row["reason"].startswith(expected)]
    print(snapshot["profile"], "datatype audit:", dict(sorted(types.items())))
    print(snapshot["profile"], "conversion diagnostics:", dict(sorted(Counter(row["reason"] for row in added).items())))



def test_whole_bam_datamodel_exports_and_loads(studio_home):
    from api.sources.schema_source import SCHEMA_PROFILES, schema_available
    from api.sources.linkml_yaml import ANY_CLASS
    from api.sources.snapshots import get_snapshot, snapshot_yaml

    profile = SCHEMA_PROFILES["bam-masterdata-v0"]
    if not schema_available(profile):
        pytest.skip("environment for bam-masterdata-v0 is not set up")
    snapshot = get_snapshot(profile)
    view = SchemaView(snapshot_yaml(snapshot))
    # The export adds the class `Any` as the range of attributes whose source type has no LinkML type.
    assert len(set(view.all_classes()) - {ANY_CLASS}) == len(snapshot["extraction"]["classes"])
    assert len(view.all_enums()) == len(snapshot["extraction"]["enums"])
    assert not [row for row in snapshot["report"] if row["reason"].startswith("inheritance mismatch")]
