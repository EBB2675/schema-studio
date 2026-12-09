"""Conversion of NOMAD extraction documents into LinkML, on small hand-written documents."""
from __future__ import annotations

import json
from typing import Any

import pytest
import yaml
from linkml_runtime.utils.schemaview import SchemaView

from api.sources.linkml_yaml import dump_yaml
from api.sources.to_linkml import ConversionError, convert_nomad
from api.sources.to_linkml.common import element_id

M = "pkg.mod"
STR = '{"type_data": "str", "type_kind": "python"}'
FLOAT64 = '{"type_data": "float64", "type_kind": "numpy"}'


def quantity(name: str, type_: str = STR, **extra: Any) -> dict[str, Any]:
    return {"name": name, "kind": "quantity", "range": {"kind": "datatype", "name": type_}, **extra}


def subsection(name: str, target: str, repeats: bool) -> dict[str, Any]:
    return {"name": name, "kind": "subsection", "range": {"kind": "class", "name": target}, "repeats": repeats}


def cls(name: str, attributes: list[dict], bases: list[str] = (), inherited: list[tuple[str, str]] = (), **extra) -> dict:
    """A class whose effective attributes are its own plus `inherited` (name, declaring class)."""
    class_id = f"{M}.{name}"
    effective = [{"name": a["name"], "kind": a["kind"], "declaring_class_id": class_id} for a in attributes]
    effective += [{"name": attr, "kind": "quantity", "declaring_class_id": f"{M}.{owner}"} for attr, owner in inherited]
    return {"id": class_id, "name": name, "bases": [f"{M}.{b}" for b in bases], "attributes": attributes,
            "effective_attributes": effective, **extra}


def document(classes: list[dict], enums: list[dict] = (), report: list[dict] = (), name: str = "nomad-simulations") -> dict:
    return {
        "contract_version": "1.0",
        "source": {"name": name, "version": "1.0", "module": M, "commit": "abc123",
                   "dependencies": {"nomad-lab": "1.4.3"}},
        "classes": list(classes), "enums": list(enums), "report": list(report),
    }


def view(schema: dict) -> SchemaView:
    return SchemaView(dump_yaml(schema, profile="nomad-simulations", source={}, tools={}))


def partial_reasons(report: list[dict]) -> dict[str, str]:
    return {row["path"]: row["reason"] for row in report if row["status"] == "partial"}


def test_multiple_inheritance_becomes_is_a_and_mixins():
    doc = document([
        cls("Base", [quantity("a")]),
        cls("Mixin", [quantity("b")]),
        cls("Child", [quantity("c")], bases=["Base", "Mixin"], inherited=[("a", "Base"), ("b", "Mixin")]),
    ])
    result = convert_nomad(doc)
    child = result.schema["classes"][f"{M}.Child"]
    assert child["is_a"] == f"{M}.Base"
    assert child["mixins"] == [f"{M}.Mixin"]
    assert child["title"] == "Child"
    assert json.loads(child["annotations"]["source_bases"]) == [f"{M}.Base", f"{M}.Mixin"]
    assert {str(slot.name) for slot in view(result.schema).class_induced_slots(f"{M}.Child")} == {"a", "b", "c"}
    assert partial_reasons(result.report) == {}


def test_repeating_subsections_are_multivalued():
    doc = document([
        cls("Item", []),
        cls("Holder", [subsection("items", f"{M}.Item", True), subsection("first", f"{M}.Item", False)]),
    ])
    attributes = convert_nomad(doc).schema["classes"][f"{M}.Holder"]["attributes"]
    assert attributes["items"]["multivalued"] is True
    assert attributes["first"]["multivalued"] is False
    assert attributes["items"]["range"] == f"{M}.Item"
    assert attributes["items"]["annotations"]["source_kind"] == "subsection"


def test_units_known_unmapped_and_refused():
    doc = document([cls("C", [
        quantity("energy", FLOAT64, unit="joule"),
        quantity("pressure", FLOAT64, unit="joule / meter ** 3"),
        quantity("hartree_energy", FLOAT64, unit="hartree"),
        quantity("speed", FLOAT64, unit="rpm"),
    ])])
    result = convert_nomad(doc)
    attributes = result.schema["classes"][f"{M}.C"]["attributes"]
    assert attributes["energy"]["unit"] == {"ucum_code": "J"}
    assert attributes["pressure"]["unit"] == {"ucum_code": "J/m3"}
    assert "unit" not in attributes["hartree_energy"]
    assert attributes["hartree_energy"]["annotations"]["source_unit"] == "hartree"
    assert "unit" not in attributes["speed"]
    reasons = partial_reasons(result.report)
    assert reasons[f"{M}.C.hartree_energy"] == "unmapped source unit: hartree"
    assert reasons[f"{M}.C.speed"].startswith("refused source unit: rpm")
    assert f"{M}.C.energy" not in reasons


def test_shapes_become_array_expressions():
    doc = document([cls("C", [
        quantity("scalar", FLOAT64, shape=[]),
        quantity("matrix", FLOAT64, shape=[3, 3]),
        quantity("vector", FLOAT64, shape=["*"]),
        quantity("ranged", FLOAT64, shape=["1..*"]),
        quantity("positions", FLOAT64, shape=["n_atoms", 3]),
    ])])
    result = convert_nomad(doc)
    attributes = result.schema["classes"][f"{M}.C"]["attributes"]
    assert "array" not in attributes["scalar"]
    assert attributes["scalar"]["annotations"]["source_shape"] == "[]"
    assert attributes["matrix"]["array"] == {"exact_number_dimensions": 2, "dimensions": [
        {"alias": "axis_0", "exact_cardinality": 3}, {"alias": "axis_1", "exact_cardinality": 3}]}
    assert attributes["vector"]["array"] == {"exact_number_dimensions": 1, "dimensions": [{"alias": "axis_0"}]}
    assert attributes["ranged"]["array"]["dimensions"] == [{"alias": "axis_0", "minimum_cardinality": 1}]
    assert attributes["positions"]["array"]["dimensions"][0] == {"alias": "n_atoms"}
    assert json.loads(attributes["positions"]["annotations"]["source_shape"]) == ["n_atoms", 3]
    reasons = partial_reasons(result.report)
    assert set(reasons) == {f"{M}.C.positions", f"{M}.C.matrix"}
    assert "n_atoms" in reasons[f"{M}.C.positions"]


def test_enums_keep_order_and_metadata():
    enum_id = f"{M}.C.kind"
    doc = document(
        [cls("C", [{"name": "kind", "kind": "quantity", "range": {"kind": "enum", "name": enum_id},
                    "annotations": {"display_dtype": "Enum", "source_type": '{"type_kind": "enum"}'}}])],
        enums=[{"id": enum_id, "values": ["z", {"value": "a", "title": "A", "description": "first",
                                                 "annotations": {"rank": 1}}]}],
    )
    schema = convert_nomad(doc).schema
    values = schema["enums"][enum_id]["permissible_values"]
    assert list(values) == ["z", "a"]
    assert values["a"] == {"title": "A", "description": "first", "annotations": {"rank": "1"}}
    slot = schema["classes"][f"{M}.C"]["attributes"]["kind"]
    assert slot["range"] == enum_id
    assert slot["annotations"]["source_type"] == '{"type_kind": "enum"}'
    assert "source_annotations" not in slot["annotations"]
    assert [str(v) for v in view(schema).get_enum(enum_id).permissible_values] == ["z", "a"]


def test_datatypes_and_bounds():
    def bounded(bound: str, **settings) -> str:
        data = {"type_bound": bound, "type_bound_clamp": False, "type_bound_on_violation": "raise",
                "type_bound_slack": 0.0, "type_data": "pkg.data_types.m_float_bounded", "type_dtype": "float",
                "type_kind": "custom"}
        return json.dumps(data | settings, sort_keys=True)

    doc = document([cls("C", [
        quantity("text"),
        quantity("value", FLOAT64),
        quantity("when", '{"type_data": "nomad.metainfo.data_type.Datetime", "type_kind": "custom"}'),
        quantity("amplitude", '{"type_data": "complex128", "type_kind": "numpy"}'),
        quantity("fraction", bounded("[0,1]")),
        quantity("positive", bounded("(0,)")),
        quantity("occupation", bounded("[0,2]", type_bound_clamp=True)),
        quantity("lattice", '{"disable_shape_check": true, "type_data": "float64", "type_kind": "numpy"}'),
    ])])
    result = convert_nomad(doc)
    attributes = result.schema["classes"][f"{M}.C"]["attributes"]
    assert attributes["text"]["range"] == "string"
    assert attributes["value"]["range"] == "double"
    assert attributes["when"]["range"] == "datetime"
    assert attributes["amplitude"]["range"] == "Any"
    assert attributes["amplitude"]["annotations"]["source_type"] == '{"type_data": "complex128", "type_kind": "numpy"}'
    assert (attributes["fraction"]["range"], attributes["fraction"]["minimum_value"], attributes["fraction"]["maximum_value"]) == ("double", 0, 1)
    assert attributes["positive"]["range"] == "double" and "minimum_value" not in attributes["positive"]
    assert "minimum_value" not in attributes["occupation"] and "maximum_value" not in attributes["occupation"]
    assert attributes["lattice"]["range"] == "double"
    reasons = partial_reasons(result.report)
    assert set(reasons) == {f"{M}.C.{name}" for name in ("amplitude", "positive", "occupation", "lattice")}
    assert any(row["reason"].startswith("unmapped source type: numpy complex128; linkml:Any retains unknown representation") for row in result.report)
    assert "type_bound_clamp=True" in reasons[f"{M}.C.occupation"]


def test_display_annotations_and_descriptions_are_carried_through():
    doc = document([cls("C", [
        quantity("documented", description="Has a description.",
                 annotations={"display_dtype": "str", "display_shape": "[]", "other": 3}),
        quantity("bare"),
    ], description="A class.")])
    schema = convert_nomad(doc).schema
    c = schema["classes"][f"{M}.C"]
    assert c["description"] == "A class."
    documented, bare = c["attributes"]["documented"], c["attributes"]["bare"]
    assert documented["description"] == "Has a description."
    assert documented["annotations"]["display_dtype"] == "str"
    assert documented["annotations"]["display_shape"] == "[]"
    assert "display_card" not in documented["annotations"]
    assert json.loads(documented["annotations"]["source_annotations"]) == {"other": 3}
    # No description in the source means none in LinkML; nothing generic is filled in.
    assert "description" not in bare
    assert not any(key.startswith("display_") for key in bare["annotations"])


def test_ids_prefixes_and_no_reference_application_terms():
    result = convert_nomad(document([cls("C", [quantity("x")])], name="nomad-measurements"))
    schema = result.schema
    assert schema["default_prefix"] == "nomadmeas"
    assert set(schema["prefixes"]) == {"linkml", "nomadmeas"}
    c = schema["classes"][f"{M}.C"]
    assert c["class_uri"] == "nomadmeas:pkg%2Emod%2EC"
    assert c["attributes"]["x"]["slot_uri"] == "nomadmeas:pkg%2Emod%2EC.x"
    assert schema["annotations"]["source_commit"] == "abc123"
    text = json.dumps(schema)
    assert "smat" not in text and "schematerial" not in text
    assert element_id("nomadsim", ("a%b.c", "d")) == "nomadsim:a%25b%2Ec.d"
    with pytest.raises(ConversionError):
        element_id("other", ("a",))


def test_extraction_report_rows_are_kept():
    row = {"path": f"{M}.Gone", "status": "skipped", "reason": "not a section"}
    result = convert_nomad(document([cls("C", [])], report=[row]))
    assert result.report[0] == row


def test_inheritance_mismatch_is_partial_and_the_schema_is_kept():
    doc = document([
        cls("Base", [quantity("a"), quantity("b")]),
        cls("Unrelated", [quantity("z")]),
        # The source says `Child` has `z` from a class LinkML does not see as an ancestor.
        cls("Child", [], bases=["Base"], inherited=[("a", "Base"), ("b", "Base"), ("z", "Unrelated")]),
        # The source says `Other` does not have `b`, but LinkML inherits it.
        cls("Other", [], bases=["Base"], inherited=[("a", "Base")]),
    ])
    result = convert_nomad(doc)
    reasons = partial_reasons(result.report)
    assert set(reasons) == {f"{M}.Child.z", f"{M}.Other.b"}
    assert "LinkML does not inherit it" in reasons[f"{M}.Child.z"]
    assert "LinkML inherits this attribute" in reasons[f"{M}.Other.b"]
    assert set(result.schema["classes"]) == {f"{M}.{name}" for name in ("Base", "Unrelated", "Child", "Other")}


def test_redeclared_attribute_keeps_its_own_definition():
    """LinkML takes a redeclared attribute as it is; nothing is filled in from the base."""
    doc = document([
        cls("Base", [quantity("a", FLOAT64, description="From the base.", unit="joule")]),
        cls("Child", [quantity("a")], bases=["Base"]),
    ])
    result = convert_nomad(doc)
    assert partial_reasons(result.report) == {}
    induced = view(result.schema).induced_slot("a", f"{M}.Child")
    assert (induced.range, induced.description, induced.unit) == ("string", None, None)


def test_cycle_and_unknown_source_are_errors():
    looped = document([cls("A", [], bases=["B"]), cls("B", [], bases=["A"])])
    with pytest.raises(ConversionError, match="cycle"):
        convert_nomad(looped)
    with pytest.raises(ConversionError, match="no LinkML prefix"):
        convert_nomad(document([cls("C", [])], name="something-else"))
    assert convert_nomad(document([cls("C", [])], name="something-else"), prefix="bammd").schema["default_prefix"] == "bammd"


def test_exported_yaml_reads_back_as_the_same_data():
    doc = document([cls("C", [quantity("x", description="line one\nline two")])])
    schema = convert_nomad(doc).schema
    text = dump_yaml(schema, profile="nomad-simulations", source=doc["source"], tools={"linkml-runtime": "1.11.1"})
    assert yaml.safe_load(text) == schema
    assert "description: |-\n" in text
    assert text.splitlines()[:4] == [
        "# LinkML schema exported by schema-studio",
        "# profile: nomad-simulations",
        "# source: nomad-simulations 1.0, commit abc123",
        "# tools: linkml-runtime 1.11.1",
    ]
    keys = list(yaml.safe_load(text))
    assert keys == ["id", "name", "title", "version", "prefixes", "default_prefix", "imports", "annotations", "enums", "classes"]


def test_header_summarises_the_report():
    from api.sources.linkml_yaml import report_summary

    rows = [{"path": "a", "status": "partial", "reason": "x"}, {"path": "b", "status": "partial", "reason": "y"},
            {"path": "c", "status": "skipped", "reason": "z"}]
    text = dump_yaml({"id": "x", "name": "x"}, profile="p", source={}, tools={}, report=rows)
    assert text.splitlines()[4].startswith("# conversion report: 2 partial, 1 skipped (partial: ")
    assert report_summary([]) == "conversion report: everything converted"


def test_download_uses_valid_names_and_a_range_on_every_attribute():
    import re

    from api.sources.core import snapshot_yaml

    enum_id = f"{M}.Child.kind"
    doc = document(
        [
            cls("Base", [quantity("a")]),
            cls("Mixin", [quantity("amplitude", '{"type_data": "complex128", "type_kind": "numpy"}')]),
            cls("Child", [{"name": "kind", "kind": "quantity", "range": {"kind": "enum", "name": enum_id}},
                          subsection("parts", f"{M}.Base", True)],
                bases=["Base", "Mixin"], inherited=[("a", "Base"), ("amplitude", "Mixin")]),
        ],
        enums=[{"id": enum_id, "values": ["x"]}],
    )
    conversion = convert_nomad(doc)
    internal = json.loads(json.dumps(conversion.schema))
    text = snapshot_yaml({"linkml": conversion.schema, "profile": "nomad-simulations", "source": doc["source"],
                          "tools": {}, "report": conversion.report})
    assert conversion.schema == internal  # the app's schema keeps its dotted names
    assert any(row["reason"].startswith("unmapped source type: numpy complex128; linkml:Any retains unknown representation") for row in conversion.report)

    exported = yaml.safe_load(text)
    classes, enums = exported["classes"], exported["enums"]
    identifier = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
    for name, element in [*classes.items(), *enums.items()]:
        assert identifier.match(name) and element["name"] == name, name
    types = set(SchemaView(text).all_types())
    for name, element in classes.items():
        assert element.get("is_a") is None or element["is_a"] in classes
        assert all(base in classes for base in element.get("mixins", ()))
        for slot in (element.get("attributes") or {}).values():
            assert slot.get("range") in {*classes, *enums, *types}, (name, slot["name"])

    child = classes["pkg_mod_Child"]
    assert child["annotations"]["source_id"] == f"{M}.Child"
    assert child["class_uri"] == internal["classes"][f"{M}.Child"]["class_uri"]
    assert child["attributes"]["kind"]["slot_uri"] == internal["classes"][f"{M}.Child"]["attributes"]["kind"]["slot_uri"]
    assert (child["is_a"], child["mixins"]) == ("pkg_mod_Base", ["pkg_mod_Mixin"])
    assert child["attributes"]["kind"]["range"] == "pkg_mod_Child_kind"
    assert child["attributes"]["parts"]["range"] == "pkg_mod_Base"
    assert enums["pkg_mod_Child_kind"]["annotations"]["source_id"] == enum_id
    assert classes["pkg_mod_Mixin"]["attributes"]["amplitude"]["range"] == "Any"
    assert classes["Any"]["class_uri"] == "linkml:Any"


def test_download_refuses_names_that_would_clash():
    from api.sources.linkml_yaml import ExportError, export_schema

    with pytest.raises(ExportError, match="would both be exported as 'a_b'"):
        export_schema({"classes": {"a.b": {"name": "a.b"}, "a_b": {"name": "a_b"}}})


def test_namespace_is_the_pages_site():
    schema = convert_nomad(document([cls("C", [])])).schema
    assert schema["prefixes"]["nomadsim"] == "https://ebb2675.github.io/schema-studio/linkml/nomadsim/"
    assert schema["id"] == f"https://ebb2675.github.io/schema-studio/linkml/nomad-simulations/{M}"


@pytest.mark.parametrize('dtype,target', [('builtins.float', 'double'), ('numpy.float32', 'float'),
    ('numpy.float64', 'double'), ('numpy.uint64', 'integer'), ('numpy.bool_', 'boolean'), ('numpy.str_', 'string')])
def test_precision_and_width(dtype, target):
    result = convert_nomad(document([cls('C', [quantity('value', dtype)])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert slot['range'] == target
    assert slot['annotations']['source_type'] == dtype


def test_large_integer_bounds_are_exact():
    limit = 2**63 - 1
    dtype = json.dumps(dict(type_kind='custom', type_data='Bounded', type_dtype='int64', type_bound=f'[0,{limit}]'))
    result = convert_nomad(document([cls('C', [quantity('value', dtype)])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert slot['maximum_value'] == limit
    assert isinstance(slot['maximum_value'], int)
    assert yaml.safe_load(dump_yaml(result.schema, profile='p', source={}, tools={}))['classes'][f'{M}.C']['attributes']['value']['maximum_value'] == limit


def test_runtime_semantics_and_reference_edits_survive_export():
    from api.sources.edits import apply_edit, EditError
    facts = dict(derived=True, derived_callable='pkg.calculate', virtual=True, flexible_unit=True,
                 dimensionality='[length]', cached=True, variable=True, use_full_storage=True)
    ref = dict(name='ref', kind='quantity', range=dict(kind='class', name=f'{M}.Target'),
               annotations=dict(reference_kind='quantity', reference_target_section=f'{M}.Target', reference_target_quantity='value'))
    result = convert_nomad(document([cls('Target', [quantity('value')]), cls('C', [ref, quantity('computed', unit='meter', annotations=facts)])]))
    schema = result.schema
    attrs = schema['classes'][f'{M}.C']['attributes']
    assert attrs['ref']['range'] == 'string'
    assert 'inlined' not in attrs['ref']
    assert 'unit' not in attrs['computed'] and 'readonly' not in attrs['computed']
    assert json.loads(attrs['computed']['annotations']['source_annotations']) == facts
    def edit(op, target, **payload):
        apply_edit(schema, dict(op=op, target=target, payload=payload), rules='nomad')
    with pytest.raises(EditError, match='still used'):
        edit('remove_class', f'{M}.Target')
    edit('rename_class', f'{M}.Target', new_name='Renamed')
    assert attrs['ref']['annotations']['display_dtype'] == 'Reference[mod.Renamed.value]'
    edit('rename_attribute', f'{M}.Renamed', attribute='value', new_name='new_value')
    ref_annotations = attrs['ref']['annotations']
    assert ref_annotations['reference_target_section'] == f'{M}.Renamed'
    assert ref_annotations['reference_target_quantity'] == 'new_value'
    assert ref_annotations['display_dtype'] == 'Reference[mod.Renamed.new_value]'
    assert schema['annotations']['schema_validation_status'] == 'not_validated_after_edits'
    assert any('represented conceptually' in row['reason'] and 'serialization' in row['reason'] for row in result.report)
    with pytest.raises(EditError, match='still used'):
        edit('remove_attribute', f'{M}.Renamed', attribute='new_value')
    edit('set_range', f'{M}.C', attribute='ref', dtype='float')
    assert attrs['ref']['range'] == 'double'
    assert 'reference_target_section' not in attrs['ref']['annotations']
    loaded = yaml.safe_load(dump_yaml(schema, profile='p', source={}, tools={}))
    assert json.loads(loaded['annotations']['source_conversion_report']) == result.report
    assert loaded['classes'][f'{M}.C']['attributes']['computed']['annotations'] == attrs['computed']['annotations']


def test_linkml_instance_reference_containment_and_any():
    from linkml_runtime.processing.referencevalidator import ReferenceValidator
    ref = dict(name='ref', kind='quantity', range=dict(kind='class', name=f'{M}.Item'))
    result = convert_nomad(document([cls('Item', [quantity('name')]), cls('C', [
        ref, subsection('items', f'{M}.Item', True), subsection('first', f'{M}.Item', False),
        quantity('unknown', 'custom.Unknown')])]))
    attrs = result.schema['classes'][f'{M}.C']['attributes']
    assert attrs['items']['inlined_as_list'] is True
    assert attrs['first']['inlined'] is True
    validator = ReferenceValidator(view(result.schema))
    for reference in ('../run/0/system/1', '../uploads/u/archive/e#/data/value'):
        instance = dict(ref=reference, items=[dict(name='one'), dict(name='two')], first=dict(name='first'), unknown={'nested': [1, True]})
        assert validator.normalize(instance, target=f'{M}.C') == instance
        assert not validator.validate(instance, target=f'{M}.C').results


@pytest.mark.parametrize('dtype', ['builtins.complex', 'builtins.bytes', 'numpy.float128', 'numpy.complex64',
    'numpy.datetime64', 'nomad.metainfo.data_type.JSON', 'nomad.metainfo.data_type.Any',
    'nomad.metainfo.data_type.Bytes', 'custom.MyDatatype', '[]'])
def test_unsupported_datatypes_have_explicit_ranges_and_exported_diagnostics(dtype):
    result = convert_nomad(document([cls('C', [quantity('value', dtype)])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert slot['range'] == 'Any'
    assert slot['annotations']['source_type'] == dtype
    assert result.schema['classes']['Any']['class_uri'] == 'linkml:Any'
    assert all(row['path'] == f'{M}.C.value' for row in result.report)
    assert len(result.report) == 1
    assert 'unmapped source type' in result.report[0]['reason']
    assert 'linkml:Any retains unknown representation' in result.report[0]['reason']
    assert json.loads(result.schema['annotations']['source_conversion_report']) == result.report


def test_any_representation_diagnostics_are_portable():
    result = convert_nomad(document([cls('C', [quantity('value', 'custom.Unknown')])]))
    assert any('depends on the consuming LinkML tool' in row['reason'] for row in result.report)


def test_editor_datatypes_match_import_mapping():
    from api.sources.edits import NOMAD_DTYPES
    from api.sources.to_linkml.nomad import _datatype
    from api.sources.to_linkml.common import Report
    for spec in NOMAD_DTYPES.values():
        slot = {}
        report = Report()
        _datatype(slot, spec['source_type'], 'C.value', report)
        assert slot['range'] == spec['range']
        from api.sources.edits import _nomad_type_fields
        dtype = next(name for name, value in NOMAD_DTYPES.items() if value == spec)
        fields = _nomad_type_fields({}, 'quantity', {'dtype': dtype})
        assert slot == {key: value for key, value in fields.items() if key != 'annotations'}
        assert [row['reason'] for row in report.rows] == json.loads(fields['annotations'].get('datatype_conversion_limitations', '[]'))


def test_multidimensional_schema_preserves_structure():
    result = convert_nomad(document([cls('C', [quantity('matrix', FLOAT64, shape=[2, 2])])]))
    assert any('depends on the consuming LinkML tool' in row['reason'] for row in result.report)
    assert result.schema['classes'][f'{M}.C']['attributes']['matrix']['array']['exact_number_dimensions'] == 2


@pytest.mark.parametrize('dtype,low,high', [
    ('int8', -128, 127), ('uint8', 0, 255), ('int16', -32768, 32767),
    ('uint32', 0, 2**32-1), ('int64', -(2**63), 2**63-1), ('uint64', 0, 2**64-1),
])
def test_integer_width_limits(dtype, low, high):
    """Honor extracted types; constructor-input normalization is tested against NOMAD separately."""
    result = convert_nomad(document([cls('C', [quantity('value', f'numpy.{dtype}')])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert (slot['minimum_value'], slot['maximum_value']) == (low, high)
    assert not result.report


@pytest.mark.parametrize('dtype,bound,low,high', [
    ('int8', '[-1000,1000]', -128, 127), ('uint8', '[-50,100]', 0, 100),
    ('int8', '(-2.5,2.5)', -2, 2), ('int8', '(-2,2)', -1, 1),
    ('uint64', '[9007199254740993,18446744073709551614]', 9007199254740993, 18446744073709551614),
    ('int64', '(9.007199254740992e15,)', 9007199254740993, 2**63-1),
])
def test_explicit_integer_bounds_intersect_width(dtype, bound, low, high):
    raw = json.dumps(dict(type_kind='custom', type_data='Bounded', type_dtype=dtype, type_bound=bound))
    result = convert_nomad(document([cls('C', [quantity('value', raw)])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert (slot['minimum_value'], slot['maximum_value']) == (low, high)
    assert not result.report


def test_relaxed_integer_bounds_do_not_replace_intrinsic_limits():
    raw = json.dumps(dict(type_kind='custom', type_data='Bounded', type_dtype='uint8', type_bound='[1,10]', type_bound_clamp=True))
    result = convert_nomad(document([cls('C', [quantity('value', raw)])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert (slot['minimum_value'], slot['maximum_value']) == (0, 255)
    assert any('clamp' in row['reason'] for row in result.report)


def test_unresolved_alias_and_empty_integer_intersection_are_reported():
    raw = json.dumps(dict(type_kind='custom', type_data='Bounded', type_dtype='uint8', type_bound='[-10,-1]'))
    result = convert_nomad(document([cls('C', [quantity('bad', raw), quantity('alias', 'numpy.uintp')])]))
    assert any('empty intersection' in row['reason'] for row in result.report)
    assert any('cannot be established' in row['reason'] for row in result.report)
    slot = result.schema['classes'][f'{M}.C']['attributes']['alias']
    assert slot['minimum_value'] == 0 and 'maximum_value' not in slot


def test_reference_section_display_and_source_report_provenance():
    from api.sources.edits import apply_edits
    ref = dict(name='ref', kind='quantity', range=dict(kind='class', name=f'{M}.Target'), annotations={'display_dtype': 'Reference[mod.Target]'})
    result = convert_nomad(document([cls('Target', []), cls('C', [ref])]))
    original_report = result.schema['annotations']['source_conversion_report']
    edited, applied, conflicts = apply_edits(result.schema, [dict(op='rename_class', target=f'{M}.Target', payload={'new_name': 'New'})], rules='nomad')
    assert applied and not conflicts
    annotations = edited['classes'][f'{M}.C']['attributes']['ref']['annotations']
    assert annotations['display_dtype'] == 'Reference[mod.New]'
    assert annotations['reference_target_section'] == f'{M}.New'
    assert edited['annotations']['source_conversion_report'] == original_report
    assert edited['annotations']['schema_validation_status'] == 'not_validated_after_edits'
    assert result.schema['annotations']['schema_validation_status'].startswith('not_validated; source')
    exported = dump_yaml(edited, profile='nomad-simulations', source={}, tools={}, edited=True, report=result.report)
    assert 'report describes the original source' in exported
    assert yaml.safe_load(exported)['annotations']['source_conversion_report'] == original_report


@pytest.mark.parametrize('dtype,valid,invalid', [('int8', -128, -129), ('int8', 127, 128),
    ('uint64', 2**64-1, 2**64), ('uint64', 0, -1)])
def test_integer_width_constraints_validate_instances(dtype, valid, invalid):
    from linkml_runtime.processing.referencevalidator import ReferenceValidator
    result = convert_nomad(document([cls('C', [quantity('value', f'numpy.{dtype}')])]))
    validator = ReferenceValidator(view(result.schema))
    assert not validator.validate({'value': valid}, target=f'{M}.C').results
    assert validator.validate({'value': invalid}, target=f'{M}.C').results


def test_type_edits_replace_limits_and_keep_legacy_report_provenance():
    from api.sources.edits import apply_edit
    schema = convert_nomad(document([cls('C', [quantity('value', 'numpy.int64')])])).schema
    annotations = schema['annotations']
    original = annotations.pop('source_conversion_report')
    annotations['conversion_report'] = original  # a saved snapshot from before the rename
    slot = schema['classes'][f'{M}.C']['attributes']['value']
    def change(dtype):
        apply_edit(schema, dict(op='set_range', target=f'{M}.C', payload=dict(attribute='value', dtype=dtype)), rules='nomad')
    change('uint8')
    assert (slot['minimum_value'], slot['maximum_value']) == (-128, 127)
    assert slot['annotations']['nomad_requested_dtype'] == 'uint8'
    change('uintp')
    assert (slot['minimum_value'], slot['maximum_value']) == (-(2**63), 2**63-1)
    assert slot['annotations']['nomad_requested_dtype'] == 'uintp'
    change('float')
    assert slot['range'] == 'double'
    assert 'minimum_value' not in slot and 'maximum_value' not in slot
    assert 'datatype_conversion_limitations' not in slot['annotations']
    assert 'nomad_requested_dtype' not in slot['annotations']
    assert annotations['source_conversion_report'] == original
    assert 'conversion_report' not in annotations
    assert annotations['schema_validation_status'] == 'not_validated_after_edits'


@pytest.mark.parametrize('raw', ['numpy.float16', '{"type_kind": "numpy", "type_data": "float16"}'])
def test_float16_preserves_type_and_reports_half_precision(raw):
    result = convert_nomad(document([cls('C', [quantity('value', raw)])]))
    slot = result.schema['classes'][f'{M}.C']['attributes']['value']
    assert slot['range'] == 'float'
    assert slot['annotations']['source_type'] == raw
    assert len(result.report) == 1
    assert 'LinkML does not enforce half-precision' in result.report[0]['reason']
    exported = yaml.safe_load(dump_yaml(result.schema, profile='nomad-simulations', source={}, tools={}))
    assert json.loads(exported['annotations']['source_conversion_report']) == result.report


@pytest.mark.parametrize('dtype', ['longlong', 'ulonglong'])
def test_editor_rejects_numpy_types_not_supported_by_nomad(dtype):
    from api.sources.edits import _nomad_type_fields, EditError
    with pytest.raises(EditError, match='unsupported dtype'):
        _nomad_type_fields({}, 'quantity', {'dtype': dtype})



def test_hdf5_reference_is_a_path_string_but_dataset_remains_any():
    types = {name: json.dumps(dict(type_kind='custom', type_data=f'nomad.datamodel.hdf5.{name}'))
             for name in ('HDF5Reference', 'HDF5Dataset')}
    result = convert_nomad(document([cls('C', [quantity(name, raw) for name, raw in types.items()])]))
    attrs = result.schema['classes'][f'{M}.C']['attributes']
    assert attrs['HDF5Reference']['range'] == 'string'
    assert attrs['HDF5Reference']['annotations']['source_type'] == types['HDF5Reference']
    assert attrs['HDF5Dataset']['range'] == 'Any'
    assert result.schema['classes']['Any']['class_uri'] == 'linkml:Any'
    assert len(result.report) == 1
    assert result.report[0]['path'] == f'{M}.C.HDF5Dataset'
    assert 'unmapped source type: custom nomad.datamodel.hdf5.HDF5Dataset; linkml:Any' in result.report[0]['reason']


@pytest.mark.parametrize('repeats', [False, True])
def test_editor_subsection_structure_matches_conversion(repeats):
    from api.sources.edits import apply_edit
    schema = convert_nomad(document([cls('Item', []), cls('C', [subsection('original', f'{M}.Item', repeats)])])).schema
    owner = f'{M}.C'
    def edit(op, **payload):
        apply_edit(schema, dict(op=op, target=owner, payload=payload), rules='nomad')
    edit('add_attribute', name='edited', kind='subsection', range=f'{M}.Item', multivalued=repeats)
    attrs = schema['classes'][owner]['attributes']
    def structure(slot):
        return {key: slot[key] for key in ('range', 'multivalued', 'inlined', 'inlined_as_list') if key in slot}
    assert structure(attrs['edited']) == structure(attrs['original'])
    edit('set_range', attribute='edited', range=f'{M}.Item')
    assert structure(attrs['edited']) == structure(attrs['original'])
    edit('set_range', attribute='edited', range=f'{M}.Item', multivalued=True)
    assert attrs['edited']['inlined_as_list'] is True
    edit('set_range', attribute='edited', range=f'{M}.Item', multivalued=False)
    assert 'inlined_as_list' not in attrs['edited']
    edit('set_range', attribute='edited', range=f'{M}.Item')
    assert 'inlined_as_list' not in attrs['edited']
    edit('add_attribute', name='value', kind='quantity', dtype='str')
    assert 'inlined_as_list' not in attrs['value']
    attrs['value']['inlined_as_list'] = True  # clear a stale structural flag on editing
    edit('set_range', attribute='value', dtype='str')
    assert 'inlined_as_list' not in attrs['value']
