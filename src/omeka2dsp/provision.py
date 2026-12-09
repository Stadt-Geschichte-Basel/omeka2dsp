"""Create the DSP project, lists, ontology, properties, and classes that sync needs.

Each step reads DSP first and creates only what is missing. Provision never
changes or deletes anything. A class or property that differs from the data
model gets a warning and stays as it is.
"""

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from omeka2dsp import payload
from omeka2dsp.datamodel import DataModel, DataModelError, OntologyDef
from omeka2dsp.dsp import Dsp, DspError, JsonLd, quote
from omeka2dsp.fields import Project
from omeka2dsp.lists import find_list, resolve
from omeka2dsp.payload import CARDINALITIES, ref
from omeka2dsp.preflight import number
from omeka2dsp.settings import Settings

log = logging.getLogger(__name__)

SYSTEM_ADMIN = "System Admin"
PROJECT_ADMIN = "System Admin or project admin"
# Step -> (DSP call, rights that the call needs). DSP API v41.1.0.
RIGHTS = {
    "project": ("POST /admin/projects", SYSTEM_ADMIN),
    "list": ("POST /admin/lists, POST /admin/lists/{parent}", PROJECT_ADMIN),
    "ontology": ("POST /v2/ontologies", PROJECT_ADMIN),
    "property": ("POST /v2/ontologies/properties", PROJECT_ADMIN),
    "class": ("POST /v2/ontologies/classes", PROJECT_ADMIN),
}
# The cardinality of a DSP restriction -> the cardinality name of the model.
KINDS = {(key, value): name for name, (key, value) in CARDINALITIES.items()}
# The date that a dry run uses for an ontology that does not exist yet.
STUB_DATE = {"@type": "xsd:dateTimeStamp", "@value": "new-ontology-date"}
# A dry run uses this start of a name in place of the IRI of a list it plans.
LIST_STUB = "new-list-"


class ProvisionError(RuntimeError):
    """A step cannot continue. The message tells the user what to do."""


@dataclass
class _Run:
    settings: Settings
    model: DataModel
    dsp: Dsp
    apply: bool
    # A verify pass repeats no warning.
    quiet: bool = False
    requests: int = 0

    def write(
        self, step: str, path: str, body: JsonLd, what: str, stub: JsonLd
    ) -> JsonLd:
        """Send a POST request. A dry run logs the request and returns the stub."""
        self.requests += 1
        if not self.apply:
            text = json.dumps(body, ensure_ascii=False)
            log.info(f"PLAN POST {path} {what} {text}")
            return stub
        try:
            answer = self.dsp.post(path, body)
        except DspError as error:
            log.error(f"POST {path} {what} -> {error}")
            if error.status == 403:
                raise self.denied(step) from None
            raise
        log.info(f"POST {path} {what} -> 200")
        return answer

    def denied(self, step: str) -> ProvisionError:
        call, rights = RIGHTS[step]
        if step == "project":
            code = self.settings.project_short_code
            return ProvisionError(
                "The project does not exist and this user is not System Admin. "
                f"Ask DaSCH to create project {code}."
            )
        return ProvisionError(
            f"This user may not create a {step} ({call}). The step needs {rights}. "
            "Earlier steps stay applied. Run provision again with a user that has the rights."
        )

    def project(self) -> tuple[Project, bool, bool]:
        """The project, and whether the project and its ontology exist on DSP."""
        code = self.settings.project_short_code
        path = f"/admin/projects/shortcode/{code}"
        record = self.dsp.project_record()
        log.info(f"GET {path} -> {'found' if record else '404'}")
        existed = record is not None
        if record is None:
            body = payload.project_create(self.model, code)
            stub = {"project": {"id": f"new-project-{code}", "ontologies": []}}
            record = self.write(
                "project", "/admin/projects", body, f"project {code}", stub
            )["project"]
        project, has_ontology = project_from(record, self.settings)
        return project, existed, has_ontology

    def lists(self, project: Project, existed: bool) -> dict[str, str]:
        """Create the missing lists and nodes. Return the root IRI of each list."""
        found = self.dsp.lists(project) if existed else []
        known = [lst for lst in found if lst.get("@id")]
        roots: dict[str, str] = {}
        wanted = self.model.project.lists
        missing = [d.name for d in wanted if find_list(known, d.name) is None]
        if missing and not self.quiet:
            # A list with another label is not the list that sync looks for.
            for other in known:
                if not any(find_list([other], d.name) for d in wanted):
                    log.warning(
                        f"existing list {other.get('rdfs:label')!r} {other.get('@id')} "
                        f"matches no list of the data model. Provision creates: {missing}"
                    )
        for item in wanted:
            root = find_list(known, item.name)
            if root is None:
                stub = {"list": {"listinfo": {"id": f"{LIST_STUB}{item.name}"}}}
                body = payload.list_node(project, item.name, item.labels, item.comments)
                answer = self.write(
                    "list", "/admin/lists", body, f"list {item.name}", stub
                )
                roots[item.name] = answer["list"]["listinfo"]["id"]
                lookup = []
            else:
                roots[item.name] = root["@id"]
                lookup = known
            for node in item.nodes:
                names = [*node.labels.values(), node.name]
                if any(resolve(lookup, item.name, name) for name in names):
                    continue
                path = f"/admin/lists/{quote(roots[item.name])}"
                body = payload.list_node(
                    project, node.name, node.labels, {}, roots[item.name]
                )
                self.write("list", path, body, f"node {item.name}/{node.name}", {})
        return roots

    def ontology(
        self, project: Project, has_ontology: bool
    ) -> tuple[Project, JsonLd, Any]:
        """Create the ontology when it is missing. Return the project, the entities and the date."""
        if has_ontology:
            path = f"/v2/ontologies/allentities/{quote(project.ontology_iri)}"
            graph = self.dsp.ontology(project)
            log.info(f"GET {path} -> found")
            return project, graph, graph["knora-api:lastModificationDate"]
        name = project.ontology_name
        body = payload.ontology_create(self.model, project)
        stub = {
            "@id": project.ontology_iri,
            "knora-api:lastModificationDate": STUB_DATE,
        }
        answer = self.write(
            "ontology", "/v2/ontologies", body, f"ontology {name}", stub
        )
        project = project.model_copy(update={"ontology_iri": answer["@id"].rstrip("#")})
        return project, {}, answer["knora-api:lastModificationDate"]

    def entities(
        self,
        project: Project,
        graph: JsonLd,
        date: Any,
        list_iris: dict[str, str],
        only: str | None = None,
    ) -> None:
        """Create the missing properties and classes in the order of their needs.

        Each request carries the last modification date of the ontology, so the
        requests run one after the other.
        """
        ontology = self.model.ontology(project.ontology_name)
        entities = {e["@id"]: e for e in graph.get("@graph", []) if "@id" in e}
        todo = _todo(project, ontology, only)
        for name, _, _ in todo:
            if name in entities:
                for problem in _drift(
                    project, ontology, name, entities[name], list_iris
                ):
                    if not self.quiet:
                        log.warning(f"{name} differs from the data model: {problem}")
        todo = [item for item in todo if item[0] not in entities]
        available = set(entities)
        while todo:
            item = next((i for i in todo if i[2] <= available), None)
            if item is None:
                needs = {n: sorted(d - available) for n, _, d in todo}
                raise ProvisionError(
                    f"Cannot create {needs}: each needs entities that DSP does not "
                    "have and the data model does not define. Run provision first."
                )
            todo.remove(item)
            name, kind, _ = item
            if kind == "property":
                body = payload.property_body(
                    self.model,
                    project,
                    name.removeprefix(project.prefix),
                    date,
                    list_iris,
                )
                path = "/v2/ontologies/properties"
            else:
                body = payload.resource_class(
                    self.model, project, name.removeprefix(project.prefix), date
                )
                path = "/v2/ontologies/classes"
            stub = {"knora-api:lastModificationDate": date}
            answer = self.write(kind, path, body, f"{kind} {name}", stub)
            date = self.next_date(project, answer, date)
            available.add(name)

    def next_date(self, project: Project, answer: JsonLd, date: Any) -> Any:
        if not self.apply:
            return date
        if "knora-api:lastModificationDate" in answer:
            return answer["knora-api:lastModificationDate"]
        return self.dsp.ontology(project)["knora-api:lastModificationDate"]


def project_from(record: JsonLd, settings: Settings) -> tuple[Project, bool]:
    """The project of a DSP project record, and whether its ontology exists.

    Unlike Dsp.project, this does not guess the ontology IRI when it is missing.
    """
    code, name = settings.project_short_code, settings.ontology_name
    iris = [o.rstrip("#") for o in record.get("ontologies") or []]
    matches = [iri for iri in iris if iri.endswith(f"/{name}/v2")]
    iri = matches[0] if matches else f"{settings.api_host}/ontology/{code}/{name}/v2"
    project = Project(
        iri=record["id"], shortcode=code, ontology_name=name, ontology_iri=iri
    )
    return project, bool(matches)


def _todo(
    project: Project, ontology: OntologyDef, only: str | None
) -> list[tuple[str, str, set[str]]]:
    """(name, kind, names that must exist first) for each entity of the model."""
    if only is not None and all(r.name != only for r in ontology.resources):
        raise DataModelError(f"the data model has no class {only}")
    items: list[tuple[str, str, set[str]]] = []
    for prop in ontology.properties:
        # A property needs its object class and its local superproperties.
        needs = _local([prop.object_type], project)
        needs |= _local(prop.supers, project)
        items.append((project.name(prop.name), "property", needs))
    for resource in ontology.resources:
        # A class needs its local properties and its local base classes.
        # Names from knora-api and other ontologies exist already.
        needs = _local([c.propname for c in resource.cardinalities], project)
        needs |= _local(resource.supers, project)
        items.append((project.name(resource.name), "class", needs))
    if only is not None:
        items = [i for i in items if i[0] == project.name(only)]
    return items


def _local(names: Iterable[str], project: Project) -> set[str]:
    """The names that belong to the project ontology, as prefixed names."""
    refs = (ref(name, project) for name in names)
    return {name for name in refs if name.startswith(project.prefix)}


def _bound_lists(entity: JsonLd) -> set[str]:
    """The IRIs in the hlist attributes of a property. DSP can return one string."""
    attributes = entity.get("salsah-gui:guiAttribute") or []
    attributes = [attributes] if isinstance(attributes, str) else attributes
    return {
        a.removeprefix("hlist=").strip("<>")
        for a in attributes
        if a.startswith("hlist=")
    }


def _kind(restriction: JsonLd) -> str:
    for key in ("owl:cardinality", "owl:maxCardinality", "owl:minCardinality"):
        if key in restriction:
            return KINDS.get(
                (key, number(restriction[key])), f"{key} {restriction[key]}"
            )
    return "no cardinality"


def _drift(
    project: Project,
    ontology: OntologyDef,
    name: str,
    entity: JsonLd,
    list_iris: dict[str, str],
) -> list[str]:
    """How an existing property or class differs from the model."""
    local = name.removeprefix(project.prefix)
    prop = next((p for p in ontology.properties if p.name == local), None)
    if prop is not None:
        actual = (entity.get("knora-api:objectType") or {}).get("@id")
        expected = ref(prop.object_type, project)
        problems = []
        if actual != expected:
            problems.append(f"object type is {actual}, the model has {expected}")
        # A planned list has no IRI yet. A property that exists cannot name it.
        wanted = list_iris.get(prop.gui_attributes.get("hlist", ""), "")
        if wanted and not wanted.startswith(LIST_STUB):
            bound = _bound_lists(entity)
            if wanted not in bound:
                found = ", ".join(sorted(bound)) or "none"
                problems.append(f"the list is {found}, the model has {wanted}")
        return problems
    resource = next(r for r in ontology.resources if r.name == local)
    parts = entity.get("rdfs:subClassOf") or []
    parts = [parts] if isinstance(parts, dict) else parts
    # DSP adds the inherited cardinalities and a ...Value twin for each link property.
    twins = {
        project.name(p.name) + "Value"
        for p in ontology.properties
        if _local([p.object_type], project)
    }
    actual_cards = {
        part["owl:onProperty"]["@id"]: _kind(part)
        for part in parts
        if isinstance(part, dict)
        and "owl:onProperty" in part
        and not part.get("knora-api:isInherited")
        and part["owl:onProperty"]["@id"].startswith(project.prefix)
        and part["owl:onProperty"]["@id"] not in twins
    }
    supers = {
        part["@id"]
        for part in parts
        if isinstance(part, dict) and "owl:onProperty" not in part
    }
    problems = [
        f"base class {s} is missing"
        for s in (ref(s, project) for s in resource.supers)
        if s.startswith(("knora-api:", project.prefix)) and s not in supers
    ]
    # Only the properties of the project ontology are compared.
    expected_cards = {
        ref(c.propname, project): c.cardinality
        for c in resource.cardinalities
        if _local([c.propname], project)
    }
    for prop_name, kind in expected_cards.items():
        if prop_name not in actual_cards:
            problems.append(f"cardinality {kind} on {prop_name} is missing")
        elif actual_cards[prop_name] != kind:
            problems.append(
                f"{prop_name} has cardinality {actual_cards[prop_name]}, the model has {kind}"
            )
    problems += [
        f"{prop_name} is not in the model"
        for prop_name in actual_cards
        if prop_name not in expected_cards
    ]
    return problems


def provision(
    settings: Settings, model: DataModel, dsp: Dsp, apply: bool, verify: bool = False
) -> int:
    """One pass over all steps. Return the number of requests sent or planned."""
    run = _Run(settings, model, dsp, apply, quiet=verify)
    if not verify:
        log.info("Rights that each step needs:")
        for step, (call, rights) in RIGHTS.items():
            log.info(f"  {step}: {rights} ({call})")
    try:
        project, existed, has_ontology = run.project()
        list_iris = run.lists(project, existed)
        project, graph, date = run.ontology(project, has_ontology)
        run.entities(project, graph, date, list_iris)
    except KeyError as error:
        raise ProvisionError(f"DSP answered without the key {error}") from None
    if not verify:
        for user in model.project.users:
            log.info(f"skipped user {user.username}: provision does not create users")
        for group in model.project.groups:
            log.info(f"skipped group {group.name}: provision does not create groups")
    return run.requests


def run(settings: Settings, model: DataModel, dsp: Dsp, apply: bool) -> int:
    """Provision DSP. After an apply, read everything back and check it."""
    count = provision(settings, model, dsp, apply)
    if not apply:
        log.info(
            f"Dry run: {count} requests planned. Use --apply to send them."
            if count
            else "Dry run: nothing to create"
        )
        return count
    log.info("Verify: read everything back")
    left = provision(settings, model, dsp, apply=False, verify=True)
    if left:
        raise ProvisionError(f"Verify failed: {left} requests are still planned.")
    log.info("Verify: nothing to create")
    return count


def provision_class(
    settings: Settings, model: DataModel, dsp: Dsp, name: str, apply: bool
) -> int:
    """Create one class of the model. This is the class step of provision."""
    record = dsp.project_record()
    if record is None:
        raise ProvisionError(
            f"Project {settings.project_short_code} does not exist. Run provision first."
        )
    project, has_ontology = project_from(record, settings)
    if not has_ontology:
        raise ProvisionError(
            f"Ontology {project.ontology_name} does not exist. Run provision first."
        )
    run = _Run(settings, model, dsp, apply)
    project, graph, date = run.ontology(project, True)
    run.entities(project, graph, date, {}, only=name)
    return run.requests
