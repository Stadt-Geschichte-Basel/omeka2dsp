"""A stateful fake of the DSP API for the provision tests.

It keeps a project, lists, and one ontology in memory. It enforces the rules
that provision relies on, and it fails on any request that it does not know.
The OpenAPI file types the ontology bodies as strings, so these rules come from
the DSP documentation and are not proof. The first real run on RDU is the test.
"""

import json
import re
import urllib.parse
from typing import Any

import requests
from requests.adapters import BaseAdapter

from omeka2dsp.dsp import JsonLd

HOST = "https://api.test.com"
KNORA = {"knora-api", "salsah-gui", "owl", "rdfs", "xsd"}


class FakeDsp(BaseAdapter):
    def __init__(
        self,
        code: str = "0856",
        ontology_name: str = "SGB",
        system_admin: bool = True,
        project_admin: bool = True,
    ):
        super().__init__()
        self.code, self.name = code, ontology_name
        self.system_admin, self.project_admin = system_admin, project_admin
        self.project: JsonLd | None = None
        self.lists: dict[str, JsonLd] = {}  # root IRI -> list
        self.onto: JsonLd | None = None
        self.sent: list[dict[str, Any]] = []
        self._ids = 0

    # ---- seeding, without any rule check ----
    def new_iri(self, kind: str) -> str:
        self._ids += 1
        return f"http://rdfh.ch/{kind}/{self.code}/id{self._ids}"

    def add_project(self) -> JsonLd:
        iri = f"http://rdfh.ch/projects/{self.code}"
        self.project = {
            "id": iri,
            "shortcode": self.code,
            "shortname": "sgb",
            "ontologies": [],
        }
        return self.project

    def add_list(self, name: str, labels: dict[str, str], nodes: list[str]) -> str:
        iri = self.new_iri("lists")
        self.lists[iri] = {"id": iri, "name": name, "labels": labels, "nodes": []}
        for label in nodes:
            self.lists[iri]["nodes"].append(
                {"id": self.new_iri("lists"), "label": label}
            )
        return iri

    def add_ontology(self) -> str:
        assert self.project is not None
        iri = f"{HOST}/ontology/{self.code}/{self.name}/v2"
        self.onto = {"iri": iri, "n": 0, "entities": {}}
        self.project["ontologies"].append(iri)
        return iri

    def add_entity(self, entity: JsonLd) -> None:
        assert self.onto is not None
        self.onto["entities"][entity["@id"]] = entity

    @property
    def date(self) -> JsonLd:
        assert self.onto is not None
        return {
            "@type": "xsd:dateTimeStamp",
            "@value": f"2026-12-09T10:00:{self.onto['n']:03d}Z",
        }

    def writes(self) -> list[dict[str, Any]]:
        return [
            r
            for r in self.sent
            if r["method"] != "GET" and r["path"] != "/v2/authentication"
        ]

    # ---- the requests adapter ----
    def send(
        self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None
    ):
        url = urllib.parse.urlsplit(request.url)
        body = request.body
        if isinstance(body, bytes):
            body = json.loads(body)
        record = {
            "method": request.method,
            "path": urllib.parse.unquote(url.path),
            "query": urllib.parse.parse_qs(url.query),
            "body": body,
            "auth": request.headers.get("Authorization"),
        }
        self.sent.append(record)
        status, data = self.route(record)
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(data).encode()
        result.encoding = "utf-8"
        result.url = request.url or ""
        result.request = request
        return result

    def close(self) -> None:
        pass

    def route(self, r: dict[str, Any]) -> tuple[int, Any]:
        method, path, body = r["method"], r["path"], r["body"]
        if (method, path) == ("POST", "/v2/authentication"):
            return 200, {"token": "token"}
        if method == "GET":
            return self.read(path, r["query"])
        if r["auth"] != "Bearer token":
            return 401, {"message": "no token"}
        if (method, path) == ("POST", "/admin/projects"):
            return self.create_project(body)
        if (method, path) == ("POST", "/admin/lists"):
            return self.create_list(body, None)
        if method == "POST" and path.startswith("/admin/lists/"):
            return self.create_list(body, path.removeprefix("/admin/lists/"))
        if (method, path) == ("POST", "/v2/ontologies"):
            return self.create_ontology(body)
        if (method, path) == ("POST", "/v2/ontologies/properties"):
            return self.create_entity(body, "owl:ObjectProperty")
        if (method, path) == ("POST", "/v2/ontologies/classes"):
            return self.create_entity(body, "owl:Class")
        raise AssertionError(f"unknown request {method} {path}")

    # ---- reads ----
    def read(self, path: str, query: dict[str, list[str]]) -> tuple[int, Any]:
        if path.startswith("/admin/projects/shortcode/"):
            code = path.rsplit("/", 1)[1]
            if self.project is None or code != self.code:
                return 404, {"message": "project not found"}
            return 200, {"project": self.project}
        if path in ("/admin/lists", "/admin/lists/"):  # sync uses the slash form
            assert self.project is not None
            assert query["projectIri"] == [self.project["id"]]
            return 200, {"lists": [self.list_info(x) for x in self.lists.values()]}
        if path.startswith("/v2/lists/"):
            lst = self.lists.get(path.removeprefix("/v2/lists/"))
            return (
                (200, self.list_ld(lst))
                if lst
                else (404, {"message": "list not found"})
            )
        if path.startswith("/v2/ontologies/allentities/"):
            if (
                self.onto is None
                or path.rsplit("/v2/ontologies/allentities/", 1)[1] != self.onto["iri"]
            ):
                return 404, {"message": "ontology not found"}
            return 200, self.ontology_ld()
        raise AssertionError(f"unknown request GET {path}")

    def list_info(self, lst: JsonLd) -> JsonLd:
        assert self.project is not None
        return {
            "id": lst["id"],
            "projectIri": self.project["id"],
            "name": lst["name"],
            "labels": [{"value": v, "language": k} for k, v in lst["labels"].items()],
            "comments": [],
            "isRootNode": True,
        }

    def list_ld(self, lst: JsonLd) -> JsonLd:
        """The shape of GET /v2/lists/{iri}: plain labels and no node names."""
        data: JsonLd = {
            "@id": lst["id"],
            "rdfs:label": next(iter(lst["labels"].values())),
        }
        if lst["nodes"]:
            data["knora-api:hasSubListNode"] = [
                {
                    "@id": n["id"],
                    "@type": "knora-api:ListNode",
                    "rdfs:label": n["label"],
                    "knora-api:hasRootNode": {"@id": lst["id"]},
                    "knora-api:listNodePosition": i,
                }
                for i, n in enumerate(lst["nodes"])
            ]
        return data

    def ontology_ld(self) -> JsonLd:
        """Like DSP: add the inherited cardinalities and the ...Value twin of a link property."""
        assert self.onto is not None
        graph = []
        for entity in self.onto["entities"].values():
            entity = json.loads(json.dumps(entity))
            if entity["@type"] == "owl:Class":
                extra = []
                for part in entity["rdfs:subClassOf"]:
                    prop = part.get("owl:onProperty", {}).get("@id", "")
                    target = self.onto["entities"].get(prop)
                    if target and (
                        target["knora-api:objectType"]["@id"].startswith(
                            self.name + ":"
                        )
                    ):
                        extra.append(
                            {**part, "owl:onProperty": {"@id": prop + "Value"}}
                        )
                entity["rdfs:subClassOf"] += extra
                entity["rdfs:subClassOf"].append(
                    {
                        "@type": "owl:Restriction",
                        "owl:cardinality": 1,
                        "owl:onProperty": {"@id": "knora-api:arkUrl"},
                        "knora-api:isInherited": True,
                    }
                )
            graph.append(entity)
        data: JsonLd = {
            "@id": self.onto["iri"],
            "@type": "owl:Ontology",
            "knora-api:lastModificationDate": self.date,
        }
        if graph:
            data["@graph"] = graph
        return data

    # ---- writes ----
    def create_project(self, body: JsonLd) -> tuple[int, Any]:
        if not self.system_admin:
            return 403, {"message": "forbidden"}
        if self.project is not None or body.get("shortcode") != self.code:
            return 400, {"message": "bad project"}
        return 200, {"project": self.add_project()}

    def create_list(self, body: JsonLd, parent: str | None) -> tuple[int, Any]:
        if not (self.system_admin or self.project_admin):
            return 403, {"message": "forbidden"}
        if self.project is None or body.get("projectIri") != self.project["id"]:
            return 400, {"message": "unknown project"}
        if not body.get("labels"):
            return 400, {"message": "labels needed"}
        if parent is None:
            iri = self.add_list(
                body["name"], {x["language"]: x["value"] for x in body["labels"]}, []
            )
            return 200, {
                "list": {"listinfo": self.list_info(self.lists[iri]), "children": []}
            }
        # DSP rejects an empty comment list on a child node.
        if not body.get("comments"):
            return 400, {"message": "comments needed"}
        if parent not in self.lists or body.get("parentNodeIri") != parent:
            return 400, {"message": "unknown parent"}
        label = body["labels"][0]["value"]
        node = {"id": self.new_iri("lists"), "label": label}
        self.lists[parent]["nodes"].append(node)
        return 200, {
            "nodeinfo": {
                "id": node["id"],
                "name": body["name"],
                "position": len(self.lists[parent]["nodes"]) - 1,
            }
        }

    def create_ontology(self, body: JsonLd) -> tuple[int, Any]:
        if not (self.system_admin or self.project_admin):
            return 403, {"message": "forbidden"}
        if self.project is None or body.get("knora-api:attachedToProject") != {
            "@id": self.project["id"]
        }:
            return 400, {"message": "unknown project"}
        if self.onto is not None or body.get("knora-api:ontologyName") != self.name:
            return 400, {"message": "bad ontology"}
        iri = self.add_ontology()
        return 200, {
            "@id": iri,
            "@type": "owl:Ontology",
            "knora-api:lastModificationDate": self.date,
        }

    def create_entity(self, body: JsonLd, kind: str) -> tuple[int, Any]:
        if not (self.system_admin or self.project_admin):
            return 403, {"message": "forbidden"}
        onto = self.onto
        if onto is None or body.get("@id") != onto["iri"]:
            return 400, {"message": "unknown ontology"}
        if body.get("knora-api:lastModificationDate") != self.date:
            return 409, {"message": "stale last modification date"}
        graph = body.get("@graph")
        if (
            not isinstance(graph, list)
            or len(graph) != 1
            or graph[0].get("@type") != kind
        ):
            return 400, {"message": "one entity of the right type needed"}
        entity = graph[0]
        context = body.get("@context", {})
        if context.get(self.name) != onto["iri"] + "#":
            return 400, {"message": "wrong ontology prefix"}
        for prefix in re.findall(r'"@id": "([A-Za-z-]+):', json.dumps(entity)):
            if prefix not in KNORA | {self.name} and prefix not in context:
                return 400, {"message": f"prefix {prefix} is not in the context"}
        if (
            not entity["@id"].startswith(self.name + ":")
            or entity["@id"] in onto["entities"]
        ):
            return 400, {"message": "bad or existing entity"}
        problem = (
            self.check_property(entity)
            if kind == "owl:ObjectProperty"
            else self.check_class(entity)
        )
        if problem:
            return 400, {"message": problem}
        onto["entities"][entity["@id"]] = entity
        onto["n"] += 1
        return 200, {
            "@id": onto["iri"],
            "knora-api:lastModificationDate": self.date,
            "@graph": [entity],
        }

    def known(self, name: str) -> bool:
        assert self.onto is not None
        return not name.startswith(self.name + ":") or name in self.onto["entities"]

    def check_property(self, entity: JsonLd) -> str | None:
        object_type = entity["knora-api:objectType"]["@id"]
        if not self.known(object_type):
            return f"object class {object_type} does not exist"
        for sup in entity.get("rdfs:subPropertyOf", []):
            if not self.known(sup["@id"]):
                return f"superproperty {sup['@id']} does not exist"
        attributes = entity.get("salsah-gui:guiAttribute", [])
        if object_type == "knora-api:ListValue":
            match = [re.fullmatch(r"hlist=<(.+)>", a) for a in attributes]
            if not any(m and m.group(1) in self.lists for m in match):
                return "a list property needs hlist=<IRI of an existing list>"
        return None

    def check_class(self, entity: JsonLd) -> str | None:
        for part in entity["rdfs:subClassOf"]:
            name = part.get("owl:onProperty", part)["@id"]
            if not self.known(name):
                return f"{name} does not exist"
        return None
