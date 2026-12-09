"""DSP API client: login, search, read, create, change, erase, ingest."""

import logging
import urllib.parse
from dataclasses import dataclass, replace
from typing import Any, Literal

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from omeka2dsp.fields import Project
from omeka2dsp.settings import Settings

log = logging.getLogger(__name__)

JsonLd = dict[str, Any]


class DspError(RuntimeError):
    """A DSP request that did not return status 200."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def retry_session(settings: Settings) -> requests.Session:
    """A session that retries a request when DSP answers 429."""
    # A 429 means DSP did not process the request, so a retry of a POST is safe.
    retry = Retry(
        total=settings.dsp_retries,
        connect=0,
        read=0,
        other=0,
        status=settings.dsp_retries,
        status_forcelist=[429],
        allowed_methods=None,
        backoff_factor=0.5,
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def quote(iri: str) -> str:
    return urllib.parse.quote(iri, safe="")


@dataclass(frozen=True)
class Dsp:
    settings: Settings
    session: requests.Session
    token: str = ""

    def _send(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        host: str | None = None,
        timeout: float | None = None,
        **kw,
    ) -> requests.Response:
        headers = {**kw.pop("headers", {})}
        if auth:
            headers["Authorization"] = f"Bearer {self.token}"
        response = self.session.request(
            method,
            f"{host or self.settings.api_host}{path}",
            headers=headers,
            timeout=timeout or self.settings.http_timeout,
            **kw,
        )
        if response.status_code != 200:
            raise DspError(
                f"{response.status_code}: {response.text}", response.status_code
            )
        return response

    @classmethod
    def login(cls, settings: Settings, session: requests.Session) -> Dsp:
        credentials = {
            "email": settings.dsp_user,
            "password": settings.dsp_pwd.get_secret_value(),
        }
        dsp = cls(settings, session)
        response = dsp._send("POST", "/v2/authentication", auth=False, json=credentials)
        log.info("Login successful")
        return replace(dsp, token=response.json()["token"])

    def project_record(self) -> JsonLd | None:
        """The project with the configured short code. None when DSP has none."""
        code = self.settings.project_short_code
        try:
            response = self._send(
                "GET", f"/admin/projects/shortcode/{code}", auth=False
            )
        except DspError as error:
            if error.status == 404:
                return None
            raise
        return response.json()["project"]

    def post(self, path: str, body: JsonLd) -> JsonLd:
        """Send a JSON body with POST. Return the JSON answer."""
        return self._send("POST", path, json=body).json()

    def project(self) -> Project:
        code = self.settings.project_short_code
        response = self._send("GET", f"/admin/projects/shortcode/{code}", auth=False)
        data = response.json()["project"]
        iri = data["id"]
        log.info(f"project Iri: {iri}")
        name = self.settings.ontology_name
        ontologies = [o.rstrip("#") for o in data.get("ontologies") or []]
        if not ontologies:
            ontologies = [f"{self.settings.api_host}/ontology/{code}/{name}/v2"]
        # A project can have more than one ontology: take the configured one.
        matches = [o for o in ontologies if o.endswith(f"/{name}/v2")]
        if not matches:
            raise DspError(f"project {iri} has no ontology {name}: {ontologies}")
        return Project(
            iri=iri, shortcode=code, ontology_name=name, ontology_iri=matches[0]
        )

    def lists(self, project: Project) -> list[JsonLd]:
        """All project lists. A failed request stops the run.

        A missing list would turn each lookup into a deletion.
        """
        index = self._send(
            "GET", "/admin/lists/", auth=False, params={"projectIri": project.iri}
        )
        lists = [
            self._send("GET", f"/v2/lists/{quote(item['id'])}", auth=False).json()
            for item in index.json()["lists"]
        ]
        log.info("Got Lists from project")
        return lists

    def ontology(self, project: Project) -> JsonLd:
        path = f"/v2/ontologies/allentities/{quote(project.ontology_iri)}"
        return self._send("GET", path).json()

    def ontology_metadata(self, project: Project) -> JsonLd:
        return self._send("GET", f"/v2/ontologies/metadata/{quote(project.iri)}").json()

    def create_class(self, body: JsonLd) -> JsonLd:
        return self._send("POST", "/v2/ontologies/classes", json=body).json()

    def find(
        self, project: Project, resource_class: str, identifier: str
    ) -> str | None:
        """The IRI of the resource in this class with this identifier."""
        p = project.prefix
        literal = identifier.replace("\\", "\\\\").replace('"', '\\"')
        query = f"""
            PREFIX knora-api: <http://api.knora.org/ontology/knora-api/v2#>
            PREFIX {p} <{project.ontology_iri}#>
            CONSTRUCT {{
                ?metadata knora-api:isMainResource true .
                ?metadata {p}hasIdentifier ?identifierValue .
                ?metadata {p}hasTitle ?title .
            }} WHERE {{
                ?metadata a {resource_class} .
                ?metadata {p}hasIdentifier ?identifierValue .
                ?identifierValue knora-api:valueAsString ?identifier .
                ?metadata {p}hasTitle ?title .
                FILTER(?identifier = "{literal}")
            }}
            """
        # A failed search stops the run. "Not found" would create a duplicate.
        response = self._send(
            "POST",
            "/v2/searchextended",
            data=query.encode("utf-8"),
            headers={"Content-Type": "application/sparql-query; charset=utf-8"},
        )
        return response.json().get("@id")

    def resource(self, iri: str) -> JsonLd:
        return self._send("GET", f"/v2/resources/{quote(iri)}").json()

    def create(self, body: JsonLd) -> str | None:
        """Create a resource. Return its IRI."""
        headers = {"X-Asset-Ingested": "true"}
        return (
            self._send("POST", "/v2/resources", json=body, headers=headers)
            .json()
            .get("@id")
        )

    def change(
        self, action: Literal["create", "update", "delete"], body: JsonLd
    ) -> None:
        headers = {"X-Asset-Ingested": "true"}
        if action == "delete":
            self._send("POST", "/v2/values/delete", json=body, headers=headers)
        else:
            method = "PUT" if action == "update" else "POST"
            self._send(method, "/v2/values", json=body, headers=headers)

    def restrict(self, body: JsonLd) -> None:
        self._send("PUT", "/v2/values", json=body)

    def erase(self, body: JsonLd) -> None:
        """Erase a resource and its file. This needs project-admin rights."""
        self._send("POST", "/v2/resources/erase", json=body)

    def ingest(self, filename: str, content: bytes) -> str:
        """Upload a file to the ingest service. Return the internal file name."""
        code = self.settings.project_short_code
        response = self._send(
            "POST",
            f"/projects/{code}/assets/ingest/{urllib.parse.quote(filename)}",
            host=self.settings.ingest_host,
            timeout=self.settings.ingest_timeout,
            data=content,
            headers={"Content-Type": "application/octet-stream"},
        )
        return response.json()["internalFilename"]
