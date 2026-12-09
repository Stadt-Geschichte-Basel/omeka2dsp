import json
from pathlib import Path

import pytest

from omeka2dsp import datamodel, payload
from omeka2dsp.fields import Project
from omeka2dsp.media import PRIVATE_FILE_PERMISSIONS
from omeka2dsp.plan import Change
from omeka2dsp.values import OmekaRecord

PROJECT = Project(iri="p", shortcode="0001", ontology_name="SGB", ontology_iri="o")
RESOURCE = {"@id": "r", "@type": "SGB:Image"}
MODEL_FILE = Path(__file__).parent.parent / "data" / "data_model_dasch.json"
MODEL = json.loads(MODEL_FILE.read_text())
MODEL_DEF = datamodel.load(MODEL_FILE)
TARGET = Project(
    iri="http://rdfh.ch/projects/abc",
    shortcode="0856",
    ontology_name="SGB",
    ontology_iri="https://api.example.org/ontology/0856/SGB/v2",
)
LAST_MODIFIED = {"@type": "xsd:dateTimeStamp", "@value": "2026-12-09T10:00:00Z"}


def test_text_payload_has_text_file_value():
    body = payload.create(PROJECT, "Text", OmekaRecord(), [], "parent", "x.csv")
    assert body["knora-api:hasTextFileValue"] == {
        "@type": "knora-api:TextFileValue",
        "knora-api:fileValueHasFilename": "x.csv",
    }
    assert body["SGB:linkToParentObjectValue"]["@type"] == "knora-api:LinkValue"


def test_restricted_file_value_has_permissions():
    record = OmekaRecord()
    restricted = payload.create(PROJECT, "Image", record, [], "p", "x.jp2", True)
    public = payload.create(PROJECT, "Image", record, [], "p", "x.jp2")
    key = "knora-api:hasStillImageFileValue"
    assert restricted[key]["knora-api:hasPermissions"] == PRIVATE_FILE_PERMISSIONS
    assert "knora-api:hasPermissions" not in public[key]


def test_media_payload_has_no_is_part_of():
    """The ontology allows isPartOf only on Parent."""
    record = OmekaRecord.parse({"dcterms:isPartOf": [{"@value": "Band 4"}]})
    assert "SGB:isPartOf" in payload.create(PROJECT, "Parent", record, [])
    assert "SGB:isPartOf" not in payload.create(PROJECT, "Image", record, [])


def test_change_bodies():
    def value(action, **kw):
        change = Change(
            field="hasTitle", action=action, value_type="knora-api:TextValue", **kw
        )
        return payload.change(PROJECT, RESOURCE, change)["SGB:hasTitle"]

    assert value("create", value="T") == {
        "@type": "knora-api:TextValue",
        "knora-api:valueAsString": "T",
    }
    assert value("update", value="T", value_id="v")["@id"] == "v"
    assert value("delete", value="T", value_id="v") == {
        "@id": "v",
        "@type": "knora-api:TextValue",
    }


def test_text_class_copies_document_properties():
    project = PROJECT.model_copy(
        update={"ontology_iri": "http://x/ontology/4001/SGB/v2"}
    )
    body = payload.resource_class(MODEL_DEF, project, "Text", {"@value": "t"})
    [cls] = body["@graph"]
    assert cls["@id"] == "SGB:Text"
    assert cls["rdfs:subClassOf"][0] == {"@id": "knora-api:TextRepresentation"}
    restrictions = {r["owl:onProperty"]["@id"]: r for r in cls["rdfs:subClassOf"][1:]}
    assert "SGB:linkToParentObject" in restrictions
    assert restrictions["SGB:hasTitle"]["owl:cardinality"] == 1


def _keys(node):
    """Yield every dict key in a JSON tree."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _keys(item)


def test_data_model_has_no_subject_list():
    """Subjects are discontinued."""
    assert "hasSubjectList" not in json.dumps(MODEL)
    assert "subject" not in {str(k).lower() for k in _keys(MODEL)}


def test_create_payload_ignores_dcterms_subject():
    record = OmekaRecord.parse({"dcterms:subject": [{"@value": "Stadt"}]})
    body = payload.create(PROJECT, "Parent", record, [])
    assert not [key for key in body if "Subject" in key]


def test_target_fixtures_have_no_subject_list():
    data = Path(__file__).parent.parent / "data"
    for path in [*data.glob("example_payload_*"), *data.glob("example_api_get_*")]:
        assert "hasSubjectList" not in path.read_text(), path.name


def _no_model_iri(body):
    """The body holds nothing from the server that wrote the model file."""
    text = json.dumps(body)
    assert "4001" not in text
    assert "rdu-13" not in text


def test_class_with_two_supers_and_an_external_prefix():
    body = payload.resource_class(MODEL_DEF, TARGET, "Image", LAST_MODIFIED)
    [cls] = body["@graph"]
    supers = [s for s in cls["rdfs:subClassOf"] if "owl:onProperty" not in s]
    assert supers == [
        {"@id": "knora-api:StillImageRepresentation"},
        {"@id": "dcterms:Image"},
    ]
    context = body["@context"]
    assert context["dcterms"] == "http://purl.org/dc/terms/"
    assert context["SGB"] == "https://api.example.org/ontology/0856/SGB/v2#"
    assert body["@id"] == TARGET.ontology_iri
    assert body["knora-api:lastModificationDate"] == LAST_MODIFIED
    _no_model_iri(body)


def test_class_cardinalities_keep_their_gui_order():
    body = payload.resource_class(MODEL_DEF, TARGET, "Parent", LAST_MODIFIED)
    [cls] = body["@graph"]
    restrictions = [s for s in cls["rdfs:subClassOf"] if "owl:onProperty" in s]
    orders = [r["salsah-gui:guiOrder"] for r in restrictions]
    assert orders == sorted(orders)
    by_prop = {r["owl:onProperty"]["@id"]: r for r in restrictions}
    assert by_prop["SGB:hasIdentifier"]["owl:maxCardinality"] == 1
    assert by_prop["SGB:hasTitle"]["owl:cardinality"] == 1


def test_unknown_class_fails():
    with pytest.raises(datamodel.DataModelError, match="no class Nope"):
        payload.resource_class(MODEL_DEF, TARGET, "Nope", LAST_MODIFIED)


def test_list_property_points_to_its_list():
    body = payload.property_body(
        MODEL_DEF, TARGET, "hasLanguageList", LAST_MODIFIED, {"language": "http://l/1"}
    )
    [prop] = body["@graph"]
    assert prop["@id"] == "SGB:hasLanguageList"
    assert prop["knora-api:objectType"] == {"@id": "knora-api:ListValue"}
    assert prop["salsah-gui:guiAttribute"] == ["hlist=<http://l/1>"]
    assert {"@id": "dcterms:language"} in prop["rdfs:subPropertyOf"]
    _no_model_iri(body)


def test_list_property_with_an_unknown_list_fails():
    with pytest.raises(datamodel.DataModelError, match="unknown list language"):
        payload.property_body(MODEL_DEF, TARGET, "hasLanguageList", LAST_MODIFIED, {})


def test_link_property_has_the_project_class_as_object():
    body = payload.property_body(
        MODEL_DEF, TARGET, "linkToParentObject", LAST_MODIFIED, {}
    )
    [prop] = body["@graph"]
    assert prop["knora-api:objectType"] == {"@id": "SGB:Parent"}
    assert prop["rdfs:subPropertyOf"] == [{"@id": "knora-api:hasLinkTo"}]
    assert "salsah-gui:guiAttribute" not in prop


def test_project_body_takes_the_short_code_from_the_caller():
    body = payload.project_create(MODEL_DEF, "0856")
    assert body["shortcode"] == "0856"
    assert body["shortname"] == "sgb"
    assert body["selfjoin"] is False
    _no_model_iri(body)


def test_child_node_without_comment_gets_its_label_as_comment():
    child = payload.list_node(TARGET, "language_de", {"en": "de"}, {}, "http://l/1")
    assert child["comments"] == [{"language": "en", "value": "de"}]
    assert child["parentNodeIri"] == "http://l/1"
    assert child["projectIri"] == TARGET.iri
    root = payload.list_node(TARGET, "language", {"en": "ISO"}, {"en": "note"})
    assert root["comments"] == [{"language": "en", "value": "note"}]
    assert "parentNodeIri" not in root


def test_ontology_body_names_the_configured_ontology():
    body = payload.ontology_create(MODEL_DEF, TARGET)
    assert body["knora-api:ontologyName"] == "SGB"
    assert body["knora-api:attachedToProject"] == {"@id": TARGET.iri}
    assert body["rdfs:label"] == "SGB"
    _no_model_iri({k: v for k, v in body.items() if k != "rdfs:comment"})
