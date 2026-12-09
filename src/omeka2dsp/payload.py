"""JSON-LD bodies for create, change, erase, and file permissions."""

from collections.abc import Mapping, Sequence
from typing import Any

from omeka2dsp.datamodel import DataModel, DataModelError
from omeka2dsp.fields import Kind, Project, fields_for
from omeka2dsp.lists import DspList
from omeka2dsp.media import FILE_VALUES, PRIVATE_FILE_PERMISSIONS
from omeka2dsp.plan import Change
from omeka2dsp.values import TEXT_ENTRY_KEYS, Entry, OmekaRecord, first_literal, wanted

# A DSP request body. The keys depend on the ontology prefix.
JsonLd = dict[str, Any]

CONTENT_KEYS = {
    "knora-api:TextValue": "knora-api:valueAsString",
    "knora-api:ListValue": "knora-api:listValueAsListNode",
    "knora-api:LinkValue": "knora-api:linkValueHasTargetIri",
}


def context(project: Project) -> dict[str, str]:
    return {
        "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "knora-api": "http://api.knora.org/ontology/knora-api/v2#",
        project.ontology_name: f"{project.ontology_iri}#",
        "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
    }


def entry(value_type: str, value: str | Entry) -> Entry:
    """A new DSP value. A text entry keeps only the keys that DSP accepts."""
    if isinstance(value, Mapping):
        return {k: v for k, v in value.items() if k in TEXT_ENTRY_KEYS}
    key = CONTENT_KEYS[value_type]
    content = value if value_type == "knora-api:TextValue" else {"@id": value}
    return {"@type": value_type, key: content}


def create(
    project: Project,
    resource_class: str,
    record: OmekaRecord,
    lists: Sequence[DspList],
    parent_iri: str | None = None,
    filename: str | None = None,
    restricted: bool = False,
) -> JsonLd:
    """The body of POST /v2/resources for an Omeka record.

    A restricted file gets its permissions in the body, so it is never public.
    """
    body: JsonLd = {
        "@context": context(project),
        "@type": project.name(resource_class),
        "knora-api:attachedToProject": {"@id": project.iri},
        "rdfs:label": first_literal(record.get("dcterms:title")),
    }
    for field in fields_for(resource_class):
        if field.kind is Kind.LINK:
            if parent_iri:
                link = entry(field.value_type, parent_iri)
                body[project.name(f"{field.prop}Value")] = link
            continue
        values = wanted(field, record, lists).values
        entries = [entry(field.value_type, value) for value in values]
        if field.kind is Kind.RICH_TEXT or field.many:
            if entries:
                body[project.name(field.prop)] = entries
        elif entries or field.required:
            body[project.name(field.prop)] = (
                entries[0] if entries else entry(field.value_type, "")
            )
    if filename and resource_class in FILE_VALUES:
        prop, value_type = FILE_VALUES[resource_class]
        body[prop] = {"@type": value_type, "knora-api:fileValueHasFilename": filename}
        if restricted:
            body[prop]["knora-api:hasPermissions"] = PRIVATE_FILE_PERMISSIONS
    return body


def change(project: Project, resource: Mapping[str, Any], value: Change) -> JsonLd:
    """The body of a value create, update, or delete request."""
    if value.action == "delete":
        dsp_value: Entry = {"@id": value.value_id, "@type": value.value_type}
    else:
        dsp_value = entry(value.value_type, value.value or "")
        if value.action == "update" and value.value_id:
            dsp_value["@id"] = value.value_id
    return {
        "@context": context(project),
        "@id": resource["@id"],
        "@type": resource["@type"],
        project.name(value.field): dsp_value,
    }


def erase(project: Project, resource: Mapping[str, Any]) -> JsonLd:
    body: JsonLd = {
        "@context": context(project),
        "@id": resource["@id"],
        "@type": resource["@type"],
    }
    if "knora-api:lastModificationDate" in resource:
        body["knora-api:lastModificationDate"] = resource[
            "knora-api:lastModificationDate"
        ]
    return body


def file_permissions(
    project: Project,
    resource: Mapping[str, Any],
    prop: str,
    value: Entry,
    permissions: str,
) -> JsonLd:
    """The body that sets the permissions of a file value."""
    return {
        "@context": context(project),
        "@id": resource["@id"],
        "@type": resource["@type"],
        prop: {
            "@id": value["@id"],
            "@type": value["@type"],
            "knora-api:hasPermissions": permissions,
        },
    }


CARDINALITIES = {
    "1": ("owl:cardinality", 1),
    "0-1": ("owl:maxCardinality", 1),
    "0-n": ("owl:minCardinality", 0),
    "1-n": ("owl:minCardinality", 1),
}


def _ref(name: str, project: Project) -> str:
    """A class or property in a request body.

    A bare name belongs to knora-api. A name with a colon is a prefixed name, and
    a leading colon means the project ontology.
    """
    if name.startswith(":"):
        return project.name(name[1:])
    return name if ":" in name else f"knora-api:{name}"


def _literals(values: Mapping[str, str]) -> list[dict[str, str]]:
    return [{"@language": k, "@value": v} for k, v in values.items()]


def _admin_literals(values: Mapping[str, str]) -> list[dict[str, str]]:
    """Labels and comments for the admin API (lists and projects)."""
    return [{"language": k, "value": v} for k, v in values.items()]


def project_create(model: DataModel, shortcode: str) -> JsonLd:
    """The body of POST /admin/projects. The short code comes from the settings."""
    project = model.project
    return {
        "shortname": project.shortname,
        "shortcode": shortcode,
        "longname": project.longname,
        "description": _admin_literals(project.descriptions),
        "keywords": project.keywords,
        "selfjoin": False,
    }


def list_node(
    project: Project,
    name: str,
    labels: Mapping[str, str],
    comments: Mapping[str, str],
    parent_iri: str | None = None,
) -> JsonLd:
    """The body of POST /admin/lists (root node) or POST /admin/lists/{parent} (child).

    DSP rejects an empty comment list on a child node, so a node without a
    comment gets its label as comment.
    """
    body: JsonLd = {
        "projectIri": project.iri,
        "name": name,
        "labels": _admin_literals(labels),
        "comments": _admin_literals(comments or labels),
    }
    if parent_iri:
        body["parentNodeIri"] = parent_iri
    return body


def _ontology_context(model: DataModel, project: Project) -> dict[str, str]:
    return {
        "knora-api": "http://api.knora.org/ontology/knora-api/v2#",
        "salsah-gui": "http://api.knora.org/ontology/salsah-gui/v2#",
        "owl": "http://www.w3.org/2002/07/owl#",
        "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
        **model.external_prefixes(project.ontology_name),
        project.ontology_name: f"{project.ontology_iri}#",
    }


def ontology_create(model: DataModel, project: Project) -> JsonLd:
    """The body of POST /v2/ontologies."""
    ontology = model.ontology(project.ontology_name)
    body: JsonLd = {
        "knora-api:ontologyName": project.ontology_name,
        "knora-api:attachedToProject": {"@id": project.iri},
        "rdfs:label": ontology.label,
        "@context": {
            "knora-api": "http://api.knora.org/ontology/knora-api/v2#",
            "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        },
    }
    if ontology.comment:
        body["rdfs:comment"] = ontology.comment
    return body


def _entity_request(
    model: DataModel, project: Project, last_modified: Any, entity: JsonLd
) -> JsonLd:
    return {
        "@id": project.ontology_iri,
        "@type": "owl:Ontology",
        "knora-api:lastModificationDate": last_modified,
        "@graph": [entity],
        "@context": _ontology_context(model, project),
    }


def property_body(
    model: DataModel,
    project: Project,
    name: str,
    last_modified: Any,
    list_iris: Mapping[str, str],
) -> JsonLd:
    """The body of POST /v2/ontologies/properties for one property of the model.

    `list_iris` maps a list name of the model to the IRI of its root node on DSP.
    """
    prop = next(
        p for p in model.ontology(project.ontology_name).properties if p.name == name
    )
    attributes = []
    for key, value in prop.gui_attributes.items():
        if key == "hlist":
            if value not in list_iris:
                raise DataModelError(f"{name} names the unknown list {value}")
            attributes.append(f"hlist=<{list_iris[value]}>")
        else:
            attributes.append(f"{key}={value}")
    entity: JsonLd = {
        "@id": project.name(prop.name),
        "@type": "owl:ObjectProperty",
        "rdfs:label": _literals(prop.labels),
        "rdfs:subPropertyOf": [{"@id": _ref(s, project)} for s in prop.supers],
        "knora-api:objectType": {"@id": _ref(prop.object_type, project)},
        "salsah-gui:guiElement": {"@id": f"salsah-gui:{prop.gui_element}"},
    }
    if prop.comments:
        entity["rdfs:comment"] = _literals(prop.comments)
    if attributes:
        entity["salsah-gui:guiAttribute"] = attributes
    return _entity_request(model, project, last_modified, entity)


def resource_class(
    model: DataModel, project: Project, name: str, last_modified: Any
) -> JsonLd:
    """The body of POST /v2/ontologies/classes for one class of the model.

    The cardinalities are in the class body. Their properties must exist.
    SGB:Text (knora-api:TextRepresentation) stores CSV and JSON files unchanged.
    """
    resources = model.ontology(project.ontology_name).resources
    resource = next((r for r in resources if r.name == name), None)
    if resource is None:
        raise DataModelError(f"the data model has no class {name}")
    restrictions = [
        {
            "@type": "owl:Restriction",
            CARDINALITIES[c.cardinality][0]: CARDINALITIES[c.cardinality][1],
            "owl:onProperty": {"@id": _ref(c.propname, project)},
            "salsah-gui:guiOrder": c.gui_order,
        }
        for c in resource.cardinalities
    ]
    entity: JsonLd = {
        "@id": project.name(name),
        "@type": "owl:Class",
        "rdfs:label": _literals(resource.labels),
        "rdfs:subClassOf": [{"@id": _ref(s, project)} for s in resource.supers]
        + restrictions,
    }
    if resource.comments:
        entity["rdfs:comment"] = _literals(resource.comments)
    return _entity_request(model, project, last_modified, entity)
