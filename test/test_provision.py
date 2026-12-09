import copy
import json
import logging
from pathlib import Path

import pytest
import requests
from typer.testing import CliRunner

from fake_dsp import FakeDsp
from fakes import SETTINGS
from omeka2dsp import cli, datamodel, payload, provision
from omeka2dsp.cli import app
from omeka2dsp.dsp import Dsp
from omeka2dsp.fields import Project
from omeka2dsp.lists import find_list, resolve

ROOT = Path(__file__).parent.parent
MODEL_FILE = ROOT / "data" / "data_model_dasch.json"
MODEL = datamodel.load(MODEL_FILE)
ONTOLOGY = MODEL.ontology("SGB")
LISTS = MODEL.project.lists
# The model says 4001. The settings say 0856. Every request must use 0856.
PROD = SETTINGS.model_copy(update={"project_short_code": "0856"})
NODES = sum(len(item.nodes) for item in LISTS)
# 1 project, the lists with their nodes, 1 ontology, the properties, the classes.
TOTAL = 1 + len(LISTS) + NODES + 1 + len(ONTOLOGY.properties) + len(ONTOLOGY.resources)


def client(fake: FakeDsp) -> Dsp:
    http = requests.Session()
    http.mount("https://", fake)
    return Dsp.login(PROD, http)


def seed(
    fake: FakeDsp,
    *,
    skip_nodes: frozenset[str] = frozenset(),
    skip_entities: frozenset[str] = frozenset(),
    ontology: bool = True,
    lists: bool = True,
) -> None:
    """Fill the fake the way dsp-tools does: DSP labels, no node names."""
    project = fake.add_project()
    iris = {item.name: "http://rdfh.ch/lists/0856/none" for item in LISTS}
    if lists:
        for item in LISTS:
            nodes = [
                next(iter(n.labels.values())).capitalize()
                for n in item.nodes
                if n.name not in skip_nodes
            ]
            iris[item.name] = fake.add_list(item.name, item.labels, nodes)
    if not ontology:
        return
    target = Project(
        iri=project["id"],
        shortcode="0856",
        ontology_name="SGB",
        ontology_iri=fake.add_ontology(),
    )
    for prop in ONTOLOGY.properties:
        if f"SGB:{prop.name}" not in skip_entities:
            body = payload.property_body(MODEL, target, prop.name, None, iris)
            fake.add_entity(body["@graph"][0])
    for resource in ONTOLOGY.resources:
        if f"SGB:{resource.name}" not in skip_entities:
            body = payload.resource_class(MODEL, target, resource.name, None)
            fake.add_entity(body["@graph"][0])


def plans(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records if r.getMessage().startswith("PLAN ")
    ]


def warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_empty_server_dry_run_plans_every_step_and_writes_nothing(caplog):
    caplog.set_level(logging.INFO)
    fake = FakeDsp()
    count = provision.run(PROD, MODEL, client(fake), apply=False)
    assert count == TOTAL == 65
    assert fake.writes() == []
    assert fake.project is None and not fake.lists and fake.onto is None
    lines = plans(caplog)
    assert len(lines) == TOTAL
    text = "\n".join(lines)
    for part in (
        "PLAN POST /admin/projects project 0856",
        "list language",
        "node language/language_de",
        "ontology SGB",
        "property SGB:hasTitle",
        "class SGB:Image",
    ):
        assert part in text
    # A link property needs its class, and a class needs its properties.
    at = {
        line.split(" ", 4)[3] + " " + line.split(" ", 4)[4].split(" ")[0]: i
        for i, line in enumerate(lines)
        if " class " in line or " property " in line
    }
    assert (
        at["class SGB:Parent"]
        < at["property SGB:linkToParentObject"]
        < at["class SGB:Image"]
    )
    assert "Dry run: 65 requests planned" in caplog.text
    assert "project: System Admin" in caplog.text
    assert "class: System Admin or project admin" in caplog.text


def test_apply_on_an_empty_server_then_verify_finds_nothing_to_create(caplog):
    caplog.set_level(logging.INFO)
    fake = FakeDsp()
    dsp = client(fake)
    assert provision.run(PROD, MODEL, dsp, apply=True) == TOTAL
    assert len(fake.writes()) == TOTAL
    assert "Verify: nothing to create" in caplog.text
    assert [r for r in fake.writes() if r["method"] != "POST"] == []
    assert fake.onto is not None
    assert len(fake.onto["entities"]) == len(ONTOLOGY.properties) + len(
        ONTOLOGY.resources
    )
    assert warnings(caplog) == []
    # A second run changes nothing.
    assert provision.run(PROD, MODEL, dsp, apply=True) == 0
    assert len(fake.writes()) == TOTAL


def test_requests_use_the_settings_and_never_the_model_file_server(caplog):
    caplog.set_level(logging.INFO)
    fake = FakeDsp()
    provision.run(PROD, MODEL, client(fake), apply=True)
    everything = json.dumps(fake.writes()) + caplog.text
    assert "4001" not in everything
    assert "rdu-13" not in everything
    assert MODEL.prefixes["SGB"] not in everything
    project_request = fake.writes()[0]
    assert project_request["body"]["shortcode"] == "0856"
    assert "https://api.test.com/ontology/0856/SGB/v2" in everything


def test_sync_finds_every_list_and_node_that_provision_created():
    fake = FakeDsp()
    dsp = client(fake)
    provision.run(PROD, MODEL, dsp, apply=True)
    record = dsp.project_record()
    assert record is not None
    project, _ = provision.project_from(record, PROD)
    found = dsp.lists(project)
    for item in LISTS:
        assert find_list(found, item.name) is not None
        for node in item.nodes:
            label = next(iter(node.labels.values()))
            assert resolve(found, item.name, label) is not None, (item.name, label)


def test_partly_filled_server_gets_only_the_missing_items():
    skipped_nodes = frozenset({LISTS[0].nodes[-1].name, LISTS[1].nodes[0].name})
    skipped_entities = frozenset({"SGB:hasAbstract", "SGB:Text"})
    fake = FakeDsp()
    seed(fake, skip_nodes=skipped_nodes, skip_entities=skipped_entities)
    assert fake.onto is not None
    before = copy.deepcopy(fake.onto["entities"])
    lists_before = copy.deepcopy(fake.lists)
    assert provision.run(PROD, MODEL, client(fake), apply=True) == 4
    writes = fake.writes()
    assert {w["method"] for w in writes} == {"POST"}
    nodes = {w["body"]["name"] for w in writes if w["path"].startswith("/admin/lists/")}
    assert nodes == skipped_nodes
    created = [w["body"]["@graph"][0]["@id"] for w in writes if "@graph" in w["body"]]
    assert created == ["SGB:hasAbstract", "SGB:Text"]
    # Existing items stay as they were.
    assert {k: v for k, v in fake.onto["entities"].items() if k in before} == before
    for iri, item in lists_before.items():
        assert fake.lists[iri]["labels"] == item["labels"]
        assert fake.lists[iri]["nodes"][: len(item["nodes"])] == item["nodes"]


def test_full_server_gets_no_request_and_no_warning(caplog):
    caplog.set_level(logging.INFO)
    fake = FakeDsp()
    seed(fake)
    assert provision.run(PROD, MODEL, client(fake), apply=True) == 0
    assert fake.writes() == []
    assert "Verify: nothing to create" in caplog.text
    assert warnings(caplog) == []
    assert provision.run(PROD, MODEL, client(fake), apply=False) == 0
    assert "Dry run: nothing to create" in caplog.text


def test_project_create_without_system_admin_stops_with_the_dasch_message():
    fake = FakeDsp(system_admin=False, project_admin=True)
    with pytest.raises(provision.ProvisionError) as error:
        provision.run(PROD, MODEL, client(fake), apply=True)
    assert str(error.value) == (
        "The project does not exist and this user is not System Admin. "
        "Ask DaSCH to create project 0856."
    )
    # The rejected project request is the last request.
    assert fake.sent[-1]["path"] == "/admin/projects"
    assert len(fake.writes()) == 1


def test_a_later_step_without_rights_names_the_rights_and_stops():
    fake = FakeDsp(system_admin=False, project_admin=False)
    seed(fake, lists=False, ontology=False)
    with pytest.raises(provision.ProvisionError) as error:
        provision.run(PROD, MODEL, client(fake), apply=True)
    assert "System Admin or project admin" in str(error.value)
    assert "list" in str(error.value)
    assert len(fake.writes()) == 1


def test_a_project_admin_can_do_everything_but_the_project_step():
    fake = FakeDsp(system_admin=False, project_admin=True)
    seed(fake, lists=False, ontology=False)
    assert provision.run(PROD, MODEL, client(fake), apply=True) == TOTAL - 1


def test_drifted_class_and_property_give_warnings_and_no_write(caplog):
    caplog.set_level(logging.INFO)
    fake = FakeDsp()
    seed(fake)
    assert fake.onto is not None
    entities = fake.onto["entities"]
    # Text: hasTitle gets another cardinality, hasRights is gone, hasX is new.
    parts = entities["SGB:Text"]["rdfs:subClassOf"]
    for part in parts:
        if part.get("owl:onProperty", {}).get("@id") == "SGB:hasTitle":
            part["owl:maxCardinality"] = part.pop("owl:cardinality")
    entities["SGB:Text"]["rdfs:subClassOf"] = [
        p for p in parts if p.get("owl:onProperty", {}).get("@id") != "SGB:hasRights"
    ] + [
        {
            "@type": "owl:Restriction",
            "owl:minCardinality": 0,
            "owl:onProperty": {"@id": "SGB:hasX"},
        }
    ]
    entities["SGB:hasDate"]["knora-api:objectType"] = {"@id": "knora-api:IntValue"}
    before = copy.deepcopy(entities)
    assert provision.run(PROD, MODEL, client(fake), apply=True) == 0
    assert fake.writes() == []
    assert entities == before
    text = "\n".join(warnings(caplog))
    assert (
        "SGB:Text differs from the data model: SGB:hasTitle has cardinality 0-1, the model has 1"
        in text
    )
    assert (
        "SGB:Text differs from the data model: cardinality 0-1 on SGB:hasRights is missing"
        in text
    )
    assert "SGB:Text differs from the data model: SGB:hasX is not in the model" in text
    assert (
        "SGB:hasDate differs from the data model: object type is knora-api:IntValue, the model has knora-api:TextValue"
        in text
    )
    assert len(warnings(caplog)) == 4


def model_with(tmp_path, change) -> datamodel.DataModel:
    """The shipped model, with a change to its ontology."""
    data = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
    change(data["project"]["ontologies"][0])
    path = tmp_path / "model.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return datamodel.load(path)


def test_a_link_property_with_the_prefixed_class_name_waits_for_its_class(tmp_path):
    def change(onto):
        for prop in onto["properties"]:
            if prop["object"] == ":Parent":
                prop["object"] = "SGB:Parent"

    fake = FakeDsp()
    model = model_with(tmp_path, change)
    assert provision.run(PROD, model, client(fake), apply=True) == TOTAL


def test_a_class_waits_for_its_local_base_class_and_drift_names_it(caplog, tmp_path):
    def change(onto):
        text = next(r for r in onto["resources"] if r["name"] == "Text")
        text["super"] = [text["super"], ":Base"]
        # The base class comes after the class that needs it.
        onto["resources"].append(
            {"name": "Base", "super": "Resource", "labels": {"en": "Base"}}
        )

    fake = FakeDsp()
    model = model_with(tmp_path, change)
    assert provision.run(PROD, model, client(fake), apply=True) == TOTAL + 1
    assert fake.onto is not None
    text = fake.onto["entities"]["SGB:Text"]
    text["rdfs:subClassOf"] = [
        p for p in text["rdfs:subClassOf"] if p.get("@id") != "SGB:Base"
    ]
    caplog.set_level(logging.INFO)
    assert provision.run(PROD, model, client(fake), apply=True) == 0
    assert warnings(caplog) == [
        "SGB:Text differs from the data model: base class SGB:Base is missing"
    ]


def test_a_property_waits_for_its_local_superproperty(tmp_path):
    def change(onto):
        template = next(p for p in onto["properties"] if p["name"] == "hasTitle")
        base = {**template, "name": "hasBase"}
        child = {**template, "name": "hasChild", "super": [":hasBase"]}
        # The child comes before the base property that it needs.
        onto["properties"] += [child, base]

    fake = FakeDsp()
    model = model_with(tmp_path, change)
    assert provision.run(PROD, model, client(fake), apply=True) == TOTAL + 2


def test_a_cardinality_on_a_built_in_property_is_no_need_and_no_drift(caplog, tmp_path):
    def change(onto):
        text = next(r for r in onto["resources"] if r["name"] == "Text")
        text["cardinalities"].append(
            {"propname": "knora-api:hasComment", "cardinality": "0-n", "gui_order": 99}
        )

    fake = FakeDsp()
    model = model_with(tmp_path, change)
    assert provision.run(PROD, model, client(fake), apply=True) == TOTAL
    caplog.set_level(logging.INFO)
    assert provision.run(PROD, model, client(fake), apply=True) == 0
    assert warnings(caplog) == []


def test_a_property_bound_to_another_list_gives_a_warning(caplog):
    fake = FakeDsp()
    seed(fake)
    assert fake.onto is not None
    prop = fake.onto["entities"]["SGB:hasLanguageList"]
    iris = {item["name"]: iri for iri, item in fake.lists.items()}
    right, wrong = iris["language"], iris["format"]
    assert prop["salsah-gui:guiAttribute"] == [f"hlist=<{right}>"]
    caplog.set_level(logging.INFO)
    # DSP can return one attribute as a string. A correct binding gives no warning.
    prop["salsah-gui:guiAttribute"] = f"hlist=<{right}>"
    assert provision.run(PROD, MODEL, client(fake), apply=True) == 0
    assert warnings(caplog) == []
    prop["salsah-gui:guiAttribute"] = f"hlist=<{wrong}>"
    before = copy.deepcopy(fake.onto["entities"])
    assert provision.run(PROD, MODEL, client(fake), apply=True) == 0
    assert fake.onto["entities"] == before
    assert warnings(caplog) == [
        f"SGB:hasLanguageList differs from the data model: the list is {wrong}, the model has {right}"
    ]


def test_a_planned_list_gives_no_binding_warning(caplog):
    fake = FakeDsp()
    seed(fake, lists=False)
    caplog.set_level(logging.INFO)
    provision.run(PROD, MODEL, client(fake), apply=False)
    assert not any("the list is" in w for w in warnings(caplog))


def test_users_and_groups_are_skipped_and_the_password_stays_out(caplog, tmp_path):
    caplog.set_level(logging.INFO)
    data = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
    data["project"]["users"] = [{"username": "u1", "password": "hunter2"}]
    data["project"]["groups"] = [{"name": "g1"}]
    path = tmp_path / "model.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    fake = FakeDsp()
    provision.run(PROD, datamodel.load(path), client(fake), apply=True)
    assert "skipped user u1" in caplog.text
    assert "skipped group g1" in caplog.text
    assert "hunter2" not in caplog.text + json.dumps(fake.sent)
    # The log never shows the DSP password or the token.
    assert "secret" not in caplog.text
    assert "token" not in caplog.text.lower()


def test_captured_dsp_lists_parse_and_unmatched_roots_give_a_warning(
    caplog, monkeypatch
):
    """The 0856 fixture has no language or license list. Its temporal list is
    labelled Era, which sync does not find. Its type list lacks one node."""
    caplog.set_level(logging.INFO)
    captured = json.loads(
        (ROOT / "data" / "example_api_get_listvalues.json").read_text()
    )
    monkeypatch.setattr(Dsp, "lists", lambda self, project: captured)
    fake = FakeDsp()
    seed(fake, lists=False)
    provision.run(PROD, MODEL, client(fake), apply=False)
    lines = "\n".join(plans(caplog))
    for created in ("list language", "list license", "list temporal"):
        assert f"PLAN POST /admin/lists {created}" in lines
    assert "PLAN POST /admin/lists type" not in lines
    assert "PLAN POST /admin/lists format" not in lines
    assert any("'Era'" in w and "matches no list" in w for w in warnings(caplog))
    # "InteractiveResource" is not "interactive resource".
    assert "node type/type_interactive_resource" in lines


def setup_cli(monkeypatch, tmp_path, fake: FakeDsp) -> None:
    monkeypatch.chdir(tmp_path)
    for name, value in {
        "API_HOST": "https://api.test.com",
        "INGEST_HOST": "https://ingest.test.com",
        "PROJECT_SHORT_CODE": "0856",
        "DSP_USER": "user@test.com",
        "DSP_PWD": "secret",
    }.items():
        monkeypatch.setenv(name, value)
    http = requests.Session()
    http.mount("https://", fake)
    monkeypatch.setattr(cli, "retry_session", lambda settings: http)


def run_cli(monkeypatch, tmp_path, fake: FakeDsp, *args: str):
    setup_cli(monkeypatch, tmp_path, fake)
    return CliRunner().invoke(
        app, ["provision", "--model", str(MODEL_FILE), "--log-file", "p.log", *args]
    )


def test_cli_is_a_dry_run_by_default(monkeypatch, tmp_path):
    fake = FakeDsp()
    result = run_cli(monkeypatch, tmp_path, fake)
    assert result.exit_code == 0
    assert fake.writes() == []
    assert "Dry run: 65 requests planned" in result.output
    log = (tmp_path / "p.log").read_text(encoding="utf-8")
    assert "PLAN POST /admin/projects" in log
    assert "secret" not in log
    assert "token" not in log.lower()


def test_cli_apply_sends_the_requests(monkeypatch, tmp_path):
    fake = FakeDsp()
    result = run_cli(monkeypatch, tmp_path, fake, "--apply")
    assert result.exit_code == 0
    assert len(fake.writes()) == TOTAL
    assert "Verify: nothing to create" in (tmp_path / "p.log").read_text("utf-8")
    again = run_cli(monkeypatch, tmp_path, fake, "--apply")
    assert again.exit_code == 0
    assert len(fake.writes()) == TOTAL


def test_cli_stops_with_exit_code_1_without_system_admin(monkeypatch, tmp_path):
    fake = FakeDsp(system_admin=False)
    result = run_cli(monkeypatch, tmp_path, fake, "--apply")
    assert result.exit_code == 1
    assert "Ask DaSCH to create project 0856." in result.output
    assert "Ask DaSCH to create project 0856." in (tmp_path / "p.log").read_text(
        "utf-8"
    )


def test_cli_model_error_stops_before_network(monkeypatch, tmp_path):
    def no_network(*args, **kwargs):
        pytest.fail("network access with a bad model file")

    data = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
    data["project"]["colour"] = "red"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name in (
        "API_HOST",
        "INGEST_HOST",
        "PROJECT_SHORT_CODE",
        "DSP_USER",
        "DSP_PWD",
    ):
        monkeypatch.setenv(name, "set")
    monkeypatch.setattr(requests.Session, "request", no_network)
    result = CliRunner().invoke(app, ["provision", "--model", str(bad)])
    assert result.exit_code == 1
    assert "project.colour: unknown key" in result.output


def run_alias(monkeypatch, tmp_path, fake: FakeDsp, *args: str):
    run_cli(monkeypatch, tmp_path, fake)  # sets the environment and the fake
    return CliRunner().invoke(
        app, ["add-text-class", "--model", str(MODEL_FILE), *args]
    )


def test_add_text_class_is_the_class_step_of_provision(monkeypatch, tmp_path):
    fake = FakeDsp()
    seed(fake, skip_entities=frozenset({"SGB:Text"}))
    dry = run_alias(monkeypatch, tmp_path, fake)
    assert dry.exit_code == 0
    assert "PLAN POST /v2/ontologies/classes class SGB:Text" in dry.output
    assert fake.writes() == []
    applied = run_alias(monkeypatch, tmp_path, fake, "--apply")
    assert applied.exit_code == 0
    [write] = fake.writes()
    assert write["body"]["@graph"][0]["@id"] == "SGB:Text"
    # The class exists now: a second run sends nothing.
    run_alias(monkeypatch, tmp_path, fake, "--apply")
    assert len(fake.writes()) == 1


def test_add_text_class_needs_the_project_and_the_properties(monkeypatch, tmp_path):
    result = run_alias(monkeypatch, tmp_path, FakeDsp(), "--apply")
    assert result.exit_code == 1
    assert "Run provision first." in result.output
    fake = FakeDsp()
    seed(fake, skip_entities=frozenset({"SGB:Text", "SGB:hasTitle"}))
    result = run_alias(monkeypatch, tmp_path, fake, "--apply")
    assert result.exit_code == 1
    assert "SGB:Text" in result.output
    assert fake.writes() == []
