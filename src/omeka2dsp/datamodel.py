"""The data model file (dsp-tools project format) as typed models.

Every model rejects unknown keys. Users and groups are the exception: provision
skips them, so the models keep only the name and drop the rest, such as a password.
"""

from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

# Language code -> text.
Labels = dict[str, str]
GuiAttributes = dict[str, str | int | float]


class DataModelError(ValueError):
    """The data model file is not valid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class _Skipped(BaseModel):
    """A user or group. Provision never creates it, so unknown keys do not matter."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class UserDef(_Skipped):
    username: str


class GroupDef(_Skipped):
    name: str


class NodeDef(_Strict):
    name: str
    labels: Labels


class ListDef(_Strict):
    name: str
    labels: Labels
    comments: Labels = {}
    nodes: list[NodeDef] = []


class CardinalityDef(_Strict):
    propname: str
    cardinality: Literal["1", "0-1", "0-n", "1-n"]
    gui_order: int


def _as_list(value: str | list[str]) -> list[str]:
    return [value] if isinstance(value, str) else value


class PropertyDef(_Strict):
    name: str
    supers: list[str] = Field(alias="super")
    object_type: str = Field(alias="object")
    labels: Labels
    comments: Labels = {}
    gui_element: str
    gui_attributes: GuiAttributes = {}

    _supers = field_validator("supers", mode="before")(_as_list)


class ResourceDef(_Strict):
    name: str
    supers: list[str] = Field(alias="super")
    labels: Labels
    comments: Labels = {}
    cardinalities: list[CardinalityDef] = []

    _supers = field_validator("supers", mode="before")(_as_list)


class OntologyDef(_Strict):
    name: str
    label: str
    comment: str = ""
    properties: list[PropertyDef] = []
    resources: list[ResourceDef] = []


class ProjectDef(_Strict):
    shortcode: str
    shortname: str
    longname: str
    descriptions: Labels = {}
    keywords: list[str] = []
    groups: list[GroupDef] = []
    users: list[UserDef] = []
    lists: list[ListDef] = []
    ontologies: list[OntologyDef] = []


class DataModel(_Strict):
    prefixes: dict[str, str] = {}
    schema_url: str | None = Field(default=None, alias="$schema")
    project: ProjectDef

    def ontology(self, name: str) -> OntologyDef:
        """The ontology with this name."""
        for ontology in self.project.ontologies:
            if ontology.name == name:
                return ontology
        raise DataModelError(f"the data model has no ontology {name}")

    def external_prefixes(self, ontology_name: str) -> dict[str, str]:
        """The prefixes of other vocabularies, such as dcterms.

        The project ontology prefix is left out. Its IRI in the file is the one
        of the server that wrote the file, not the one of the target server.
        """
        return {k: v for k, v in self.prefixes.items() if k != ontology_name}


def load(path: Path) -> DataModel:
    """Read the data model file. Raise DataModelError with the key paths of all errors."""
    try:
        return DataModel.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in e['loc'])}: "
            f"{'unknown key' if e['type'] == 'extra_forbidden' else e['msg']}"
            for e in error.errors()
        )
        raise DataModelError(f"{path}: {problems}") from None
