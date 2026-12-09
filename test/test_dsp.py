import pytest
from requests.adapters import HTTPAdapter

from fakes import SETTINGS, response, session
from omeka2dsp.dsp import Dsp, DspError, retry_session
from omeka2dsp.fields import Project

PROJECT = Project(iri="p", shortcode="TEST", ontology_name="SGB", ontology_iri="o")


def test_login_keeps_the_token():
    http, transport = session(
        {("POST", "/v2/authentication"): response(200, {"token": "t"})}
    )
    assert Dsp.login(SETTINGS, http).token == "t"
    assert transport.sent[0]["body"]["password"] == "secret"


def test_failed_list_request_stops_the_run():
    """Safety rule 5."""
    http, _ = session(
        {
            ("GET", "/admin/lists/"): response(200, {"lists": [{"id": "l1"}]}),
            ("GET", "/v2/lists/"): response(500),
        }
    )
    with pytest.raises(DspError):
        Dsp(SETTINGS, http, "t").lists(PROJECT)


def test_all_requests_use_the_timeout():
    http, transport = session()
    client = Dsp(SETTINGS, http, "t")
    client.change("delete", {})
    client.ontology(PROJECT)
    assert {r["timeout"] for r in transport.sent} == {SETTINGS.http_timeout}
    assert transport.sent[0]["url"].endswith("/v2/values/delete")


def test_ingest_uses_the_ingest_timeout():
    http, transport = session(
        {("POST", "/assets/ingest/"): response(data={"internalFilename": "f"})}
    )
    Dsp(SETTINGS, http, "t").ingest("a.txt", b"x")
    assert transport.sent[0]["timeout"] == SETTINGS.ingest_timeout


def test_retry_session_retries_on_429():
    http = retry_session(SETTINGS)
    for scheme in ("https://", "http://"):
        adapter = http.get_adapter(scheme + "x")
        assert isinstance(adapter, HTTPAdapter)
        retry = adapter.max_retries
        assert retry.status_forcelist == [429]
        assert retry.allowed_methods is None
        assert retry.total == retry.status == SETTINGS.dsp_retries
        assert retry.raise_on_status is False


def test_search_escapes_the_identifier():
    http, transport = session(
        {("POST", "/searchextended"): response(200, {"@id": "iri"})}
    )
    assert Dsp(SETTINGS, http, "t").find(PROJECT, "SGB:Parent", 'a"b') == "iri"
    assert 'FILTER(?identifier = "a\\"b")' in transport.sent[0]["body"].decode()


@pytest.mark.parametrize(
    ("method", "part", "call"),
    [
        ("GET", "/admin/projects/", lambda dsp: dsp.project()),
        ("GET", "/v2/resources/", lambda dsp: dsp.resource("iri")),
        ("POST", "/searchextended", lambda dsp: dsp.find(PROJECT, "SGB:Parent", "x")),
    ],
)
def test_reads_check_the_status_first(method, part, call):
    """An error body is not read as data, and a failed search is not "not found"."""
    http, _ = session({(method, part): response(500, {"project": {"id": "p"}})})
    with pytest.raises(DspError):
        call(Dsp(SETTINGS, http, "t"))


def project_session(ontologies):
    data = {"project": {"id": "p", "ontologies": ontologies}}
    return session({("GET", "/admin/projects/"): response(200, data)})[0]


def test_project_takes_the_configured_ontology():
    other, sgb = "http://x/ontology/4001/Other/v2", "http://x/ontology/4001/SGB/v2"
    project = Dsp(SETTINGS, project_session([other, sgb]), "t").project()
    assert project.ontology_iri == sgb
    with pytest.raises(DspError):
        Dsp(SETTINGS, project_session([other]), "t").project()


def test_dsp_error_has_the_status():
    http, _ = session({("GET", "/admin/projects/"): response(404, {"message": "x"})})
    with pytest.raises(DspError) as error:
        Dsp(SETTINGS, http, "t").project()
    assert error.value.status == 404


def test_project_record_is_none_on_404_only():
    http, transport = session({("GET", "/admin/projects/"): response(404, {})})
    assert Dsp(SETTINGS, http, "t").project_record() is None
    assert transport.sent[0]["url"].endswith("/admin/projects/shortcode/TEST")
    for status in (403, 500):
        http, _ = session({("GET", "/admin/projects/"): response(status, {})})
        with pytest.raises(DspError):
            Dsp(SETTINGS, http, "t").project_record()


def test_project_record_returns_the_record():
    http = project_session(["http://x/ontology/TEST/SGB/v2"])
    record = Dsp(SETTINGS, http, "t").project_record()
    assert record == {"id": "p", "ontologies": ["http://x/ontology/TEST/SGB/v2"]}


def test_post_sends_json_with_the_token_and_checks_the_status():
    http, transport = session({("POST", "/v2/ontologies"): response(200, {"@id": "o"})})
    assert Dsp(SETTINGS, http, "t").post("/v2/ontologies", {"a": 1}) == {"@id": "o"}
    assert transport.sent[0]["body"] == {"a": 1}
    http, _ = session({("POST", "/v2/ontologies"): response(403, {})})
    with pytest.raises(DspError) as error:
        Dsp(SETTINGS, http, "t").post("/v2/ontologies", {})
    assert error.value.status == 403
