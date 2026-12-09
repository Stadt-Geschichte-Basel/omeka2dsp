import json
from pathlib import Path

import pytest

from omeka2dsp import datamodel
from omeka2dsp.datamodel import DataModelError

MODEL_FILE = Path(__file__).parent.parent / "data" / "data_model_dasch.json"


def raw() -> dict:
    return json.loads(MODEL_FILE.read_text(encoding="utf-8"))


def load_dict(tmp_path, data: dict):
    path = tmp_path / "model.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return datamodel.load(path)


def test_real_model_file_loads():
    model = datamodel.load(MODEL_FILE)
    project = model.project
    assert [lst.name for lst in project.lists] == [
        "language",
        "type",
        "license",
        "temporal",
        "format",
    ]
    assert sum(len(lst.nodes) for lst in project.lists) == 35
    ontology = model.ontology("SGB")
    assert len(ontology.properties) == 18
    assert {r.name for r in ontology.resources} == {
        "Document",
        "Text",
        "Image",
        "Parent",
        "ResourceWithoutMedia",
    }


def test_super_is_always_a_list():
    resources = {
        r.name: r for r in datamodel.load(MODEL_FILE).ontology("SGB").resources
    }
    assert resources["Document"].supers == ["DocumentRepresentation"]
    assert resources["Image"].supers == ["StillImageRepresentation", "dcterms:Image"]


def test_unknown_key_fails_with_its_path(tmp_path):
    data = raw()
    data["project"]["lists"][1]["nodes"][2]["colour"] = "red"
    with pytest.raises(DataModelError) as error:
        load_dict(tmp_path, data)
    assert "project.lists.1.nodes.2.colour: unknown key" in str(error.value)


def test_unknown_cardinality_fails(tmp_path):
    data = raw()
    data["project"]["ontologies"][0]["resources"][0]["cardinalities"][0][
        "cardinality"
    ] = "2"
    with pytest.raises(DataModelError, match="cardinalities.0.cardinality"):
        load_dict(tmp_path, data)


def test_users_and_groups_keep_only_their_name(tmp_path):
    data = raw()
    data["project"]["users"] = [
        {"username": "u", "password": "hunter2", "email": "u@example.org"}
    ]
    data["project"]["groups"] = [{"name": "g", "descriptions": {"en": "x"}}]
    project = load_dict(tmp_path, data).project
    assert [u.model_dump() for u in project.users] == [{"username": "u"}]
    assert [g.model_dump() for g in project.groups] == [{"name": "g"}]
    assert "hunter2" not in project.model_dump_json()


def test_external_prefixes_leave_out_the_project_ontology():
    model = datamodel.load(MODEL_FILE)
    assert model.external_prefixes("SGB") == {"dcterms": "http://purl.org/dc/terms/"}


def test_missing_ontology_fails():
    with pytest.raises(DataModelError, match="no ontology Other"):
        datamodel.load(MODEL_FILE).ontology("Other")
