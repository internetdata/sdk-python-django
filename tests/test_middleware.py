"""The adapter, through a real Django request cycle, plus the shared corpus.

A test client connects from ``127.0.0.1``, which is a bogon and is answered locally
without a request. Anything that needs a served answer therefore has to arrive wearing
a public address, through a selector.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import logging
import os
import pathlib
import re
import socket
import threading
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, make_server

import django
import httpx
import pytest
from asgiref.sync import sync_to_async
from django.conf import settings

settings.configure(
    DEBUG=True,
    SECRET_KEY="test",
    ALLOWED_HOSTS=["*"],
    ROOT_URLCONF=__name__,
    MIDDLEWARE=["internetdata_django.InternetDataMiddleware"],
    DATABASES={},
    INTERNETDATA={},
)
django.setup()

from django.core.exceptions import ImproperlyConfigured
from django.core.wsgi import get_wsgi_application
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.template import engines
from django.template.response import TemplateResponse
from django.test import AsyncClient, Client, RequestFactory, override_settings
from django.urls import path
from django.utils.decorators import method_decorator
from django.utils.deprecation import MiddlewareMixin
from django.views import View
from django.views.decorators.csrf import csrf_protect
from internetdata import InternetData

from internetdata_django import (
    InternetDataMiddleware,
    block_if,
    default_ip_selector,
    header_ip_selector,
    lookup,
    xff_ip_selector,
)

CORPUS = json.loads(
    (pathlib.Path(__file__).parent.parent / "testdata/testdata.json").read_text()
)
MIDDLEWARE = CORPUS["middleware"]
# Served answers from the lookup corpus: the free plan's, and a paid plan's.
ANSWERS: dict[str, dict[str, Any]] = {case["name"]: case["body"] for case in CORPUS["lookup"]}
FREE = ANSWERS["free-answer"]
PAID = ANSWERS["paid-full-shape"]
ELSEWHERE = {**FREE, "location": {**FREE["location"], "country": "FR"}}
PUBLIC_IP = PAID["ip"]
EMBARGO = {"location": {"country": ["DE", "AT"]}}


def view(request: Any) -> JsonResponse:
    found = lookup(request)
    result = found.result if found else None
    return JsonResponse(
        {
            "ip": found.ip if found else None,
            "country": result.location.country if result else None,
            "is_vpn": result.is_vpn if result else None,
            "is_bogon": result.is_bogon if result else None,
            "error": type(found.error).__name__ if found and found.error else None,
            "attached": found is not None,
        }
    )


@block_if(EMBARGO)
def guarded(request: Any) -> JsonResponse:
    return view(request)


@block_if(EMBARGO)
async def guarded_async(request: Any) -> JsonResponse:
    return view(request)


@block_if(
    EMBARGO,
    on_blocked=lambda request, found: JsonResponse(
        {"why": found.result.location.country}, status=451
    ),
)
def guarded_custom(request: Any) -> JsonResponse:
    return view(request)


@block_if(EMBARGO, fail_closed=True)
def guarded_closed(request: Any) -> JsonResponse:
    return view(request)


# The corpus through the decorator: each case sets the condition, and the guard is
# built per request so its warn-once starts clean.
CASE: dict[str, Any] = {}


def corpus(request: Any) -> JsonResponse:
    return block_if(CASE["condition"], on_warn=CASE["warnings"].append)(view)(request)  # type: ignore[no-any-return]


urlpatterns = [
    path("", view),
    path("guarded", guarded),
    path("guarded-async", guarded_async),
    path("guarded-custom", guarded_custom),
    path("guarded-closed", guarded_closed),
    path("corpus", corpus),
]


def serving(
    body: dict[str, Any], *, status: int = 200, headers: dict[str, str] | None = None
) -> InternetData:
    """A client whose every answer is ``body`` for the address asked about, recording
    those addresses."""

    def handle(request: httpx.Request) -> httpx.Response:
        ip = request.url.path.lstrip("/")
        asked.append(ip)
        return httpx.Response(status, json={**body, "ip": ip}, headers=headers)

    asked: list[str] = []
    client = InternetData(cache=False, retries=0, transport=httpx.MockTransport(handle))
    client.asked = asked  # type: ignore[attr-defined]
    return client


def call(headers: dict[str, str] | None = None, **options: Any) -> Any:
    settings.INTERNETDATA = options
    return Client(
        **{f"HTTP_{k.upper().replace('-', '_')}": v for k, v in (headers or {}).items()}
    )


def get(client: Any, url: str = "/") -> tuple[int, dict[str, Any]]:
    response = client.get(url)
    return response.status_code, json.loads(response.content or b"{}")


def fixed_ip(_request: Any) -> str:
    return PUBLIC_IP


def test_enriches_the_request_and_leaves_the_decision_to_the_app() -> None:
    client = serving(FREE)
    status, body = get(call(client=client, ip_selector=fixed_ip))
    assert status == 200
    assert body["attached"] is True
    assert body["country"] == "AT"
    assert body["is_vpn"] is None, "The free plan leaves is_vpn out, and absent is not false"
    assert body["ip"] == PUBLIC_IP
    assert client.asked == [PUBLIC_IP]


def test_blocks_on_a_country_and_passes_another_country() -> None:
    status, body = get(
        call(client=serving(FREE), ip_selector=fixed_ip, block_condition=EMBARGO)
    )
    assert status == 403
    assert body == {"error": "access denied"}
    assert body.get("attached") is None, "the view answered a blocked request"

    status, _ = get(
        call(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition={"location": {"country": "DE"}},
        )
    )
    assert status == 200


def test_blocks_on_a_network_type_and_on_anonymity() -> None:
    status, _ = get(
        call(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition={"asn": {"type": "hosting"}},
        )
    )
    assert status == 403, "the network's type is a paid answer's"

    warnings: list[str] = []
    status, _ = get(
        call(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition={"asn": {"type": "hosting"}},
            on_warn=warnings.append,
        )
    )
    assert status == 200, "a free answer carries no type, so the term never matches"
    assert len(warnings) == 1 and warnings[0].startswith("block_condition names asn.type,")

    status, _ = get(
        call(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition=[{"is_tor": True}, {"is_vpn": True}],
        )
    )
    assert status == 403


@pytest.mark.parametrize(
    ("name", "condition"),
    [
        ("company", {"company": {"type": "hosting"}}),
        ("abuse", {"abuse": {"email": "abuse@m247.ro"}}),
    ],
)
def test_a_condition_inside_company_or_abuse_reads_what_the_answer_carried(
    name: str, condition: dict[str, Any]
) -> None:
    assert name not in FREE, "a free answer carries neither"
    warnings: list[str] = []
    status, _ = get(
        call(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition=condition,
            on_warn=warnings.append,
        )
    )
    assert status == 200, "the free answer reads empty, so the term never matches"
    assert len(warnings) == 1 and warnings[0].startswith(f"block_condition names {name},")

    status, _ = get(call(client=serving(PAID), ip_selector=fixed_ip, block_condition=condition))
    assert status == 403, "a paid answer carries the object, so the term matches it"


def test_a_condition_reaches_the_evidence_fields() -> None:
    status, _ = get(
        call(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition={"vpn": {"provider": "nordvpn"}},
        )
    )
    assert status == 200, "a different provider must not match"

    status, _ = get(
        call(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition={"vpn": {"provider": "MULLVAD"}},
        )
    )
    assert status == 403, "a provider must compare without case"


def test_an_on_blocked_of_none_leaves_the_middlewares_own_refusal() -> None:
    status, body = get(
        call(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition=EMBARGO,
            on_blocked=None,
        )
    )
    assert (status, body) == (403, {"error": "access denied"})


def test_on_blocked_replaces_the_refusal() -> None:
    status, body = get(
        call(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition=EMBARGO,
            on_blocked=lambda request, found: JsonResponse(
                {"why": found.result.location.country}, status=451
            ),
        )
    )
    assert status == 451
    assert body == {"why": "AT"}


def test_skip_leaves_the_request_untouched() -> None:
    client = serving(FREE)
    put_to_skip: list[str] = []

    def skip(request: Any) -> bool:
        put_to_skip.append(request.path)
        return bool(request.path == "/")

    status, body = get(
        call(client=client, ip_selector=fixed_ip, block_condition=EMBARGO, skip=skip)
    )
    assert status == 200
    assert body["attached"] is False
    assert client.asked == []
    assert put_to_skip == ["/"]


def test_lookup_is_the_attached_answer_or_none() -> None:
    """``request.internetdata`` exists only on a request the middleware looked up, so a
    view reading it where ``skip`` applies would raise ``AttributeError``, a 500."""
    request = HttpRequest()
    assert lookup(request) is None
    request.internetdata = found = object()  # type: ignore[attr-defined]
    assert lookup(request) is found


def test_a_failing_lookup_lets_the_visitor_through() -> None:
    failing = serving({"error": "boom"}, status=500)
    status, body = get(call(client=failing, ip_selector=fixed_ip, block_condition=EMBARGO))
    assert status == 200
    assert body["error"] == "InternetDataError"


# The test that matters. Every other assertion here would pass whether or not the
# selector is right, because a direct connection has nothing to confuse.
def test_a_forged_x_forwarded_for_is_ignored_by_default() -> None:
    client = serving(FREE)
    _, body = get(call({"X-Forwarded-For": PUBLIC_IP}, client=client))
    assert body["ip"] == "127.0.0.1", "REMOTE_ADDR is the socket peer; the header is a forgery"
    assert client.asked == [], "and a bogon is answered locally, so nothing was asked"

    explicit = serving(FREE)
    _, body = get(
        call({"X-Forwarded-For": PUBLIC_IP}, client=explicit, ip_selector=xff_ip_selector())
    )
    assert body["ip"] == PUBLIC_IP
    assert explicit.asked == [PUBLIC_IP]


class _Quiet(WSGIRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass


# RFC 9110 section 5.3: two `X-Forwarded-For` lines are one list. The test client builds an
# environ with one key per header, so it cannot send two lines; a WSGI server is what joins
# them, and this serves the request to a real one over a socket. The address is PUBLIC, since
# a bogon is answered locally and the lookup would never reach the stub.
def test_a_repeated_x_forwarded_for_is_one_list_counted_from_the_right() -> None:
    client = serving(FREE)
    settings.INTERNETDATA = {"client": client, "ip_selector": xff_ip_selector(1)}
    server = make_server("127.0.0.1", 0, get_wsgi_application(), handler_class=_Quiet)
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    try:
        with socket.create_connection(server.server_address[:2], timeout=10) as sock:
            sock.sendall(
                b"GET / HTTP/1.1\r\nHost: localhost\r\n"
                b"X-Forwarded-For: 6.6.6.6\r\nX-Forwarded-For: 8.8.4.4\r\n"
                b"Connection: close\r\n\r\n"
            )
            served = b""
            while chunk := sock.recv(65536):
                served += chunk
    finally:
        thread.join(10)
        server.server_close()
    assert served.startswith((b"HTTP/1.0 200", b"HTTP/1.1 200")), served[:80]
    assert client.asked == ["8.8.4.4"], "the rightmost hop is the second line's"


def test_a_header_selector_reads_the_edge_that_writes_it() -> None:
    client = serving(FREE)
    _, body = get(
        call(
            {"CF-Connecting-IP": "45.83.91.9"},
            client=client,
            ip_selector=header_ip_selector("CF-Connecting-IP"),
        )
    )
    assert body["ip"] == "45.83.91.9"
    assert client.asked == ["45.83.91.9"]


def test_depth_counts_trusted_hops_from_the_right() -> None:
    client = serving(FREE)
    get(
        call(
            {"X-Forwarded-For": f"{PUBLIC_IP}, 70.41.3.18, 150.172.238.178"},
            client=client,
            ip_selector=xff_ip_selector(1),
        )
    )
    assert client.asked == ["150.172.238.178"]


def test_a_private_client_address_is_answered_locally_and_never_blocks() -> None:
    client = serving(FREE)
    status, body = get(
        call(
            client=client,
            block_condition={"asn": {"type": "hosting"}},
            ip_selector=default_ip_selector,
        )
    )
    assert status == 200, "local development must not lock you out of your own app"
    assert body["is_bogon"] is True
    assert client.asked == []


# The corpus's `bogonWarning`, through a request cycle with a header selector: a visitor can
# write that header, so the warning is said once whatever the address, and names it without its
# zone, which is any text at all.
def test_a_non_public_client_address_is_warned_of_once_and_without_its_zone(
    caplog: pytest.LogCaptureFixture,
) -> None:
    case = MIDDLEWARE["bogonWarning"]
    selector = header_ip_selector("X-Client-IP")
    stub = serving(FREE)
    warnings: list[str] = []
    client = call(
        client=stub,
        ip_selector=selector,
        block_condition={"is_hosting": True},
        on_warn=warnings.append,
    )

    for ip in case["ips"]:
        response = client.get("/", HTTP_X_CLIENT_IP=ip)
        assert json.loads(response.content)["is_bogon"] is True, ip
    assert len(warnings) == case["warnings"], warnings
    assert stub.asked == []

    client.get("/", HTTP_X_CLIENT_IP=PUBLIC_IP)
    assert len(warnings) == case["warnings"] + 1 and "is_hosting" in warnings[-1], warnings

    zoned = call(client=serving(FREE), ip_selector=selector)
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        zoned.get("/", HTTP_X_CLIENT_IP=case["zoned"]["ip"])
    [line] = [r.getMessage() for r in caplog.records if r.name == "internetdata"]
    assert f"as {case['zoned']['names']}, which is not a public address" in line
    assert "forged" not in line and "\x1b" not in line


# Nothing in a sync request can await an ``async def`` ``on_warn``, so its lines go to the log.
def test_an_async_on_warn_loses_no_line(caplog: pytest.LogCaptureFixture) -> None:
    async def sink(_message: str) -> None:
        raise AssertionError("nothing awaits it")

    client = call(client=serving(FREE), on_warn=sink)
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        status, body = get(client)

    assert status == 200 and body["attached"] is True
    lines = [r.getMessage() for r in caplog.records if r.name == "internetdata"]
    assert "not a public address" in lines[0]
    assert "on_warn must be a plain function" in lines[1]


def test_a_condition_that_constrains_nothing_is_refused_at_construction() -> None:
    settings.INTERNETDATA = {"block_condition": {"is_vpn": False}}
    with pytest.raises(ValueError, match="constrains nothing"):
        InternetDataMiddleware(lambda request: JsonResponse({}))


@pytest.mark.parametrize(
    ("options", "error", "match"),
    [
        ({"retries": -1}, ValueError, "retries"),
        ({"retries": float("nan")}, ValueError, "retries"),
        ({"retries": "2"}, ValueError, "retries"),
        ({"block_condition": []}, ValueError, "blocks nothing"),
        ({"block_condition": "is_vpn"}, TypeError, "mapping of members"),
    ],
)
def test_a_retry_count_or_condition_that_blocks_nothing_is_refused_at_construction(
    options: dict[str, Any], error: type[Exception], match: str
) -> None:
    """Each built, and then failed open on every request or never blocked anyone."""
    settings.INTERNETDATA = options
    with pytest.raises(error, match=match):
        InternetDataMiddleware(lambda request: JsonResponse({}))


@pytest.mark.parametrize("case", MIDDLEWARE["conditions"], ids=lambda c: c["name"])
def test_corpus_conditions(case: dict[str, Any]) -> None:
    ip = case.get("bogon") or case["body"]["ip"]
    client = serving(case.get("body") or {})
    warnings: list[str] = []
    status, body = get(
        call(
            client=client,
            ip_selector=lambda _request, ip=ip: ip,
            block_condition=case["condition"],
            on_warn=warnings.append,
        )
    )
    assert status == (403 if case["expect"]["blocked"] else 200), case["why"]
    if not case["expect"]["blocked"]:
        # A request the middleware never saw is a 200 with no warning too, so a case that
        # expects neither would pass with the middleware removed: assert what it attached.
        assert body["attached"] is True and body["ip"] == ip, case["why"]
        assert client.asked == ([] if case.get("bogon") else [ip]), case["why"]
    reported = [w for w in warnings if "does not include" in w]
    assert len(reported) == (1 if case["expect"]["missing"] else 0), case["why"]
    for member in case["expect"]["missing"]:
        assert member in reported[0], case["why"]


def test_block_if_refuses_only_the_view_it_decorates() -> None:
    client = serving(FREE)
    browser = call(client=client, ip_selector=fixed_ip)
    status, body = get(browser, "/guarded")
    assert status == 403
    assert body == {"error": "access denied"}
    status, body = get(browser, "/")
    assert status == 200, "the middleware itself has no condition, so other views are open"
    assert body["country"] == "AT"
    assert client.asked == [PUBLIC_IP, PUBLIC_IP], (
        "one lookup per request, none by the decorator"
    )

    elsewhere = serving({**FREE, "location": {**FREE["location"], "country": "FR"}})
    status, body = get(call(client=elsewhere, ip_selector=fixed_ip), "/guarded")
    assert status == 200
    assert body["attached"] is True


def test_block_if_guards_an_async_view() -> None:
    status, body = get(call(client=serving(FREE), ip_selector=fixed_ip), "/guarded-async")
    assert status == 403
    assert body == {"error": "access denied"}

    elsewhere = serving({**FREE, "location": {**FREE["location"], "country": "FR"}})
    status, _ = get(call(client=elsewhere, ip_selector=fixed_ip), "/guarded-async")
    assert status == 200


def test_block_if_on_blocked_replaces_the_refusal() -> None:
    status, body = get(call(client=serving(FREE), ip_selector=fixed_ip), "/guarded-custom")
    assert status == 451
    assert body == {"why": "AT"}


def test_block_if_lets_a_skipped_request_through() -> None:
    client = serving(FREE)
    put_to_skip: list[str] = []

    def skip(request: Any) -> bool:
        put_to_skip.append(request.path)
        return True

    status, body = get(call(client=client, ip_selector=fixed_ip, skip=skip), "/guarded")
    assert status == 200
    assert body["attached"] is False
    assert client.asked == []
    assert put_to_skip == ["/guarded"]


def test_block_if_fails_open_unless_told_to_fail_closed() -> None:
    failing = serving({"error": "boom"}, status=500)
    status, body = get(call(client=failing, ip_selector=fixed_ip), "/guarded")
    assert status == 200
    assert body["error"] == "InternetDataError"

    status, body = get(call(client=failing, ip_selector=fixed_ip), "/guarded-closed")
    assert status == 403
    assert body == {"error": "access denied"}


def test_block_if_without_the_middleware_is_a_configuration_error() -> None:
    request = RequestFactory().get("/guarded")
    with pytest.raises(ImproperlyConfigured, match="InternetDataMiddleware"):
        guarded(request)


def test_block_if_refuses_a_condition_that_constrains_nothing() -> None:
    with pytest.raises(ValueError, match="constrains nothing"):
        block_if({"is_vpn": False})(view)


def test_block_if_warns_once_naming_the_view() -> None:
    warnings: list[str] = []

    @block_if({"location": {"city": "Vienna"}}, on_warn=warnings.append)
    def city(request: Any) -> JsonResponse:
        return view(request)

    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    for _ in range(2):
        request = RequestFactory().get("/")
        InternetDataMiddleware(city)(request)
    assert len(warnings) == 1
    assert "block_if on test_block_if_warns_once_naming_the_view.<locals>.city" in warnings[0]
    assert "location.city" in warnings[0]


@pytest.mark.parametrize("case", MIDDLEWARE["conditions"], ids=lambda c: c["name"])
def test_corpus_conditions_through_block_if(case: dict[str, Any]) -> None:
    ip = case.get("bogon") or case["body"]["ip"]
    client = serving(case.get("body") or {})
    CASE.update(condition=case["condition"], warnings=[])
    status, body = get(call(client=client, ip_selector=lambda _request, ip=ip: ip), "/corpus")
    assert status == (403 if case["expect"]["blocked"] else 200), case["why"]
    if not case["expect"]["blocked"]:
        assert body["attached"] is True and body["ip"] == ip, case["why"]
    reported = [w for w in CASE["warnings"] if "does not include" in w]
    assert len(reported) == (1 if case["expect"]["missing"] else 0), case["why"]
    for member in case["expect"]["missing"]:
        assert member in reported[0], case["why"]


# Built exactly as the README builds it: the key from the environment and nothing else.
# Every other test hands the middleware a client, so none of them could see a core that
# cannot start from a key alone. The test client's loopback peer is a bogon, answered
# with no request.
@pytest.mark.parametrize("key", ["a-key", None])
def test_the_middleware_starts_the_way_the_readme_builds_it(
    monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    if key is None:
        monkeypatch.delenv("INTERNETDATA_API_KEY", raising=False)
    else:
        monkeypatch.setenv("INTERNETDATA_API_KEY", key)
    status, body = get(call(api_key=os.environ.get("INTERNETDATA_API_KEY")))

    assert status == 200
    assert body["attached"] is True
    assert body["is_bogon"] is True
    assert body["error"] is None


GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


@block_if({"is_hosting": True})
def guarded_hosting(request: Any) -> JsonResponse:
    return view(request)


urlpatterns.append(path("guarded-hosting", guarded_hosting))


def api_answering(
    monkeypatch: pytest.MonkeyPatch,
    verdicts: dict[str, str] | None,
    *,
    verdict: str = "not_bot",
    vouched: bool = True,
) -> list[str | None]:
    """The API's host, answering every lookup as a match for ``{"is_hosting": True}``, with
    the address's operator ``vouched`` for or not, and, for a sent agent, with the verdict
    ``verdicts`` holds for it, ``verdict`` for any other (None: no verdict, as a free
    answer has). Returns the ``user_agent`` each lookup sent."""
    sent: list[str | None] = []

    def handle(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        agent = request.url.params.get("user_agent")
        sent.append(agent)
        body: dict[str, Any] = {**PAID, "ip": request.url.path.lstrip("/"), "is_hosting": True}
        body["bot"] = {**PAID["bot"], "verified": vouched}
        if agent and verdicts is not None:
            served = verdicts.get(agent, verdict)
            body["user_agent"] = {"agent": "Googlebot", "kind": "bot", "verdict": served}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setenv("INTERNETDATA_API_KEY", "a-key")
    return sent


def visit(user_agent: str | None, url: str = "/", peer: str = PUBLIC_IP, **options: Any) -> int:
    """One request through the README's settings, plus ``options``."""
    headers = {} if user_agent is None else {"User-Agent": user_agent}
    client = call(headers, api_key=os.environ["INTERNETDATA_API_KEY"], **options)
    return int(client.get(url, REMOTE_ADDR=peer).status_code)


def test_allow_bots_sends_the_requests_own_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = api_answering(monkeypatch, {GOOGLEBOT: "verified"})

    visit(GOOGLEBOT, allow_bots=True)
    visit("", peer="45.83.91.2", allow_bots=True)
    visit(None, peer="45.83.91.3", allow_bots=True)

    assert sent == [GOOGLEBOT, None, None], "an empty or absent header sent an agent"


def test_without_allow_bots_no_user_agent_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = api_answering(monkeypatch, {GOOGLEBOT: "verified"})

    status = visit(GOOGLEBOT, block_condition={"is_hosting": True})

    assert sent == [None]
    assert status == 403


@pytest.mark.parametrize(
    ("verdict", "status"), [("verified", 200), ("spoofed", 403), ("not_bot", 403)]
)
@pytest.mark.parametrize("url", ["/", "/guarded-hosting"])
def test_a_verified_crawler_passes_a_condition_it_meets_and_no_other_does(
    monkeypatch: pytest.MonkeyPatch, url: str, verdict: str, status: int
) -> None:
    sent = api_answering(monkeypatch, {GOOGLEBOT: verdict})
    options: dict[str, Any] = {"allow_bots": True}
    if url == "/":
        options["block_condition"] = {"is_hosting": True}

    assert visit(GOOGLEBOT, url=url, **options) == status
    assert sent == [GOOGLEBOT]


def test_a_condition_naming_the_verdict_refuses_a_forged_crawler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_answering(monkeypatch, {GOOGLEBOT: "spoofed"})

    status = visit(
        GOOGLEBOT, allow_bots=True, block_condition={"user_agent": {"verdict": "spoofed"}}
    )

    assert status == 403


def crawler(n: int) -> str:
    return f"Mozilla/5.0 (compatible; Examplebot/{n}.0)"


@pytest.mark.parametrize(("vouched", "fifth"), [(False, 403), (True, 200)])
def test_one_address_is_looked_up_with_at_most_four_crawler_agents(
    monkeypatch: pytest.MonkeyPatch, vouched: bool, fifth: int
) -> None:
    sent = api_answering(monkeypatch, {}, verdict="verified", vouched=vouched)
    settings.INTERNETDATA = {
        "client": InternetData(api_key="a-key", cache=False, retries=0),
        "allow_bots": True,
        "block_condition": {"is_hosting": True},
    }
    client = Client()

    def status(agent: str, peer: str = PUBLIC_IP) -> int:
        return int(client.get("/", REMOTE_ADDR=peer, HTTP_USER_AGENT=agent).status_code)

    assert [status(crawler(n)) for n in range(1, 6)] == [200, 200, 200, 200, fifth]
    assert status(crawler(1)) == 200, "a known agent is still sent"
    assert status(crawler(5), "45.83.91.2") == 200, "another address has its own four"
    assert sent == [
        crawler(1),
        crawler(2),
        crawler(3),
        crawler(4),
        None,
        crawler(1),
        crawler(5),
    ]


def test_a_browsers_user_agent_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = api_answering(monkeypatch, {}, verdict="verified")
    browser = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/151.0.0.0"

    status = visit(browser, allow_bots=True, block_condition={"is_hosting": True})

    assert sent == [None]
    assert status == 403


def test_an_answer_without_a_verdict_warns_once(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = api_answering(monkeypatch, None)
    warnings: list[str] = []
    settings.INTERNETDATA = {
        "api_key": os.environ["INTERNETDATA_API_KEY"],
        "allow_bots": True,
        "on_warn": warnings.append,
    }
    client = Client(HTTP_USER_AGENT=GOOGLEBOT)

    client.get("/", REMOTE_ADDR=PUBLIC_IP)
    client.get("/", REMOTE_ADDR="45.83.91.2")

    assert sent == [GOOGLEBOT, GOOGLEBOT]
    assert len([w for w in warnings if "user_agent verdict" in w]) == 1, warnings


# The README's own settings block, run as written and served a PUBLIC peer with a forged
# X-Forwarded-For: the key must reach the API when it is set and no Authorization go out when it is not, and
# the socket address must be the one looked up. The test above is answered with no
# request, so it passed with the key dropped. httpx's own transport answers for the API's
# host alone, so nothing leaves the machine.
@pytest.mark.parametrize("key", ["a-key", None])
def test_the_readme_middleware_sends_its_key_for_a_public_peer(
    monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    sent: list[tuple[str, str | None]] = []

    def handle(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        sent.append((request.url.path, request.headers.get("Authorization")))
        return httpx.Response(200, json={**FREE, "ip": PUBLIC_IP})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    if key is None:
        monkeypatch.delenv("INTERNETDATA_API_KEY", raising=False)
    else:
        monkeypatch.setenv("INTERNETDATA_API_KEY", key)
    readme = (pathlib.Path(__file__).parent.parent / "README.md").read_text()
    [quickstart, *_] = re.findall(r"```python\n(.*?)```", readme, re.DOTALL)
    names: dict[str, Any] = {}
    exec(quickstart, names)  # noqa: S102 - our own README
    with override_settings(MIDDLEWARE=names["MIDDLEWARE"], INTERNETDATA=names["INTERNETDATA"]):
        client = Client(HTTP_X_FORWARDED_FOR="1.1.1.1")
        response = client.get("/", REMOTE_ADDR=PUBLIC_IP)
    status, body = response.status_code, json.loads(response.content)

    assert status == 200
    assert body["ip"] == PUBLIC_IP, "the socket peer is looked up; the header is a forgery"
    assert body["error"] is None and body["country"] == "AT"
    assert len(sent) == 1 and sent[0][0].endswith(PUBLIC_IP)
    assert sent[0][1] == (f"Bearer {key}" if key else None)


# The bot flag is a paid answer's: the README's middleware with a condition on it, served a PUBLIC
# peer, refuses a crawler's address and lets a person's through with no warning, and warns once
# that a free answer, which lacks the flag, can never match.
@pytest.mark.parametrize("paid", [True, False], ids=["a paid answer", "a free answer"])
def test_a_condition_on_the_bot_flag_refuses_a_bot_from_a_public_peer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, paid: bool
) -> None:
    bot = ANSWERS["paid-bot"]
    served = (
        {bot["ip"]: bot, PUBLIC_IP: PAID}
        if paid
        else {ip: {**FREE, "ip": ip} for ip in (bot["ip"], PUBLIC_IP)}
    )
    sent: list[str] = []

    def handle(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        ip = request.url.path.lstrip("/")
        sent.append(ip)
        return httpx.Response(200, json=served[ip])

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setenv("INTERNETDATA_API_KEY", "a-key")
    client = call(
        api_key=os.environ.get("INTERNETDATA_API_KEY"), block_condition={"is_bot": True}
    )
    statuses = [
        client.get("/", REMOTE_ADDR=peer).status_code for peer in (bot["ip"], PUBLIC_IP)
    ]

    assert statuses == ([403, 200] if paid else [200, 200])
    assert sent == [bot["ip"], PUBLIC_IP]
    warned = [r for r in caplog.records if "names is_bot" in r.getMessage()]
    assert bool(warned) is not paid, "only an answer without the flag is a plan gap"


# IP Place is a paid answer's too: the README's middleware with a condition on `is_place` or on
# `place.category`, served a PUBLIC peer, refuses an address that serves a place and lets any
# other through, and warns once that a free answer, which lacks both, can never match.
PLACE_IP = "185.143.36.10"


@pytest.mark.parametrize(
    "condition",
    [{"is_place": True}, {"place": {"category": "airport"}}],
    ids=["the flag", "the category"],
)
@pytest.mark.parametrize("paid", [True, False], ids=["a paid answer", "a free answer"])
def test_a_condition_on_a_place_refuses_it_from_a_public_peer(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    condition: dict[str, Any],
    paid: bool,
) -> None:
    place = {**ANSWERS["paid-every-detail"], "ip": PLACE_IP}
    served = (
        {PLACE_IP: place, PUBLIC_IP: PAID}
        if paid
        else {ip: {**FREE, "ip": ip} for ip in (PLACE_IP, PUBLIC_IP)}
    )
    sent: list[str] = []

    def handle(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        ip = request.url.path.lstrip("/")
        sent.append(ip)
        return httpx.Response(200, json=served[ip])

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setenv("INTERNETDATA_API_KEY", "a-key")
    client = call(api_key=os.environ.get("INTERNETDATA_API_KEY"), block_condition=condition)
    statuses = [client.get("/", REMOTE_ADDR=peer).status_code for peer in (PLACE_IP, PUBLIC_IP)]

    assert statuses == ([403, 200] if paid else [200, 200])
    assert sent == [PLACE_IP, PUBLIC_IP]
    warned = [r for r in caplog.records if "names " in r.getMessage()]
    assert bool(warned) is not paid, "only an answer without the member is a plan gap"


# A capped answer is a failed lookup to the middleware: the request goes on with nothing
# attached unless it fails closed, and one error naming quota_exceeded is logged.
CAPPED = MIDDLEWARE["capped"]


def test_a_capped_lookup_lets_the_request_through_with_nothing_attached() -> None:
    assert CAPPED["expect"]["attached"] is False and CAPPED["expect"]["failOpen"] == "next"
    client = serving(CAPPED["body"])

    status, body = get(
        call(client=client, ip_selector=fixed_ip, block_condition={"is_vpn": True})
    )

    assert status == 200
    assert body["error"] == "CappedAnswerError"
    assert body["country"] is None, "the capped answer is the error's, never attached"
    assert client.asked == [PUBLIC_IP]


def test_a_capped_lookup_is_refused_when_the_middleware_fails_closed() -> None:
    assert CAPPED["expect"]["failClosed"] == "refuse"
    status, _ = get(
        call(
            client=serving(CAPPED["body"]),
            ip_selector=fixed_ip,
            block_condition={"is_vpn": True},
            fail_closed=True,
        )
    )
    assert status == 403


def test_a_capped_lookup_logs_one_error_naming_quota_exceeded_however_many_requests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = CAPPED["expect"]["log"]
    visitor = call(client=serving(CAPPED["body"]), ip_selector=fixed_ip)

    with caplog.at_level(logging.DEBUG, logger="internetdata"):
        for _ in range(6):
            assert visitor.get("/").status_code == 200

    logged = [r for r in caplog.records if r.levelno >= getattr(logging, log["level"].upper())]
    assert len(logged) == 1 and log["names"] in logged[0].getMessage()


def test_block_if_passes_a_capped_lookup_unless_it_fails_closed() -> None:
    visitor = call(client=serving(CAPPED["body"]), ip_selector=fixed_ip)

    assert visitor.get("/guarded").status_code == 200
    assert visitor.get("/guarded-closed").status_code == 403


# A key past its quota is refused with a 429 quota_exceeded and no answer (corpus
# `middleware.quotaSpent`): the same failed lookup as the capped answer above, which the same
# line reports.
SPENT = MIDDLEWARE["quotaSpent"]


def spent() -> InternetData:
    return serving(SPENT["body"], status=SPENT["status"], headers=SPENT["headers"])


def test_a_spent_quota_lets_the_request_through_with_nothing_attached() -> None:
    assert SPENT["expect"]["failOpen"] == {"passes": True, "attached": False}
    client = spent()

    status, body = get(
        call(client=client, ip_selector=fixed_ip, block_condition=SPENT["condition"])
    )

    assert status == 200
    assert body["error"] == "InternetDataError"
    assert body["country"] is None, "no answer is attached"
    assert client.asked == [PUBLIC_IP]


def test_a_spent_quota_is_refused_when_the_adapter_fails_closed() -> None:
    assert SPENT["expect"]["failClosed"]["passes"] is False
    status, _ = get(
        call(
            client=spent(),
            ip_selector=fixed_ip,
            block_condition=SPENT["condition"],
            fail_closed=True,
        )
    )
    assert status == 403


def test_a_spent_quota_logs_one_error_naming_quota_exceeded_however_many_requests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = SPENT["expect"]["log"]
    visitor = call(client=spent(), ip_selector=fixed_ip)

    with caplog.at_level(logging.DEBUG, logger="internetdata"):
        for _ in range(6):
            assert visitor.get("/").status_code == 200

    logged = [
        r
        for r in caplog.records
        if r.name == "internetdata" and r.levelno >= getattr(logging, log["level"].upper())
    ]
    assert len(logged) == 1 and log["names"] in logged[0].getMessage()


@pytest.mark.parametrize(
    ("status", "headers"),
    [(500, {}), (401, {}), (403, {}), (400, {}), (429, {"Retry-After": "7"})],
)
def test_a_failure_that_is_not_a_spent_quota_logs_no_quota_line(
    caplog: pytest.LogCaptureFixture, status: int, headers: dict[str, str]
) -> None:
    visitor = call(
        client=serving({"error": "no"}, status=status, headers=headers),
        ip_selector=fixed_ip,
        block_condition={"is_vpn": True},
    )
    with caplog.at_level(logging.DEBUG, logger="internetdata"):
        got, body = get(visitor)

    assert got == 200 and body["error"] == "InternetDataError"
    assert not [r for r in caplog.records if "quota_exceeded" in r.getMessage()]


def test_block_if_passes_a_spent_quota_unless_it_fails_closed() -> None:
    visitor = call(client=spent(), ip_selector=fixed_ip)

    assert visitor.get("/guarded").status_code == 200
    assert visitor.get("/guarded-closed").status_code == 403


# method_decorator applies the decorator to a new function on every request.
def test_block_if_through_method_decorator_warns_once_per_view() -> None:
    warnings: list[str] = []
    gate = block_if({"location": {"city": "Vienna"}}, on_warn=warnings.append)

    class Checkout(View):
        @method_decorator(gate)
        def get(self, request: Any) -> JsonResponse:
            return view(request)

    class Signup(View):
        @method_decorator(gate)
        def get(self, request: Any) -> JsonResponse:
            return view(request)

    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    for _ in range(3):
        for guarded_view in (Checkout.as_view(), Signup.as_view()):
            request = RequestFactory().get("/")
            assert InternetDataMiddleware(guarded_view)(request).status_code == 200

    named = sorted(w.split(" names ")[0] for w in warnings)
    prefix = "block_if on test_block_if_through_method_decorator_warns_once_per_view.<locals>."
    assert named == [f"{prefix}Checkout.get", f"{prefix}Signup.get"]


# A failed lookup is logged by the core, at most once a minute, and the request passes or not by
# ``fail_closed``. Three requests each, so a line logged every time shows.
FAILED = MIDDLEWARE["failedLookups"]


@pytest.mark.parametrize("fail_closed", [False, True], ids=["failOpen", "failClosed"])
@pytest.mark.parametrize("case", FAILED["cases"], ids=lambda c: c["name"])
def test_corpus_failed_lookups(
    case: dict[str, Any], fail_closed: bool, caplog: pytest.LogCaptureFixture
) -> None:
    client = call(
        client=serving(case["body"], status=case["status"], headers=case["headers"]),
        ip_selector=fixed_ip,
        block_condition=FAILED["condition"],
        fail_closed=fail_closed,
    )
    with caplog.at_level(logging.DEBUG, logger="internetdata"):
        responses = [get(client) for _ in range(3)]

    expect = FAILED["expect"]["failClosed" if fail_closed else "failOpen"]
    for status, body in responses:
        assert status == (200 if expect["passes"] else 403)
        if expect["passes"]:
            assert body["country"] is None and body["error"], "nothing may be attached"
    told = [r for r in caplog.records if "a lookup raised" in r.getMessage()]
    if case["log"] is None:
        assert told == []
        return
    [line] = told
    message = line.getMessage()
    assert (
        line.levelno == {"error": logging.ERROR, "warn": logging.WARNING}[case["log"]["level"]]
    )
    assert f"a lookup raised {case['log']['names']}" in message
    assert f"was {'refused' if fail_closed else 'let through'}" in message
    assert PUBLIC_IP not in message
    assert not any(str(value) in message for value in case["body"].values())


@pytest.mark.parametrize("key", MIDDLEWARE["noKey"]["keys"], ids=repr)
def test_corpus_no_key(
    key: str | None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("INTERNETDATA_API_KEY", raising=False)
    case = MIDDLEWARE["noKey"]
    client = call(api_key=key)
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        for _ in range(2):
            _, body = get(client)
            assert body["attached"] is True
    told = [r for r in caplog.records if case["names"] in r.getMessage()]
    assert len(told) == case["warnings"], [r.getMessage() for r in caplog.records]


def test_a_client_of_the_callers_is_warned_of_no_key_by_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        _, body = get(call(client=serving(FREE)))
    assert body["attached"] is True
    assert not [r for r in caplog.records if MIDDLEWARE["noKey"]["names"] in r.getMessage()]


# The agent travels in the lookup's URL, so it is cut to what the API reads.
@pytest.mark.parametrize("agent", MIDDLEWARE["longAgent"]["agents"], ids=["quotes", "euros"])
def test_corpus_long_agent(agent: dict[str, Any]) -> None:
    case = MIDDLEWARE["longAgent"]
    sent: list[str | None] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.params.get("user_agent"))
        return httpx.Response(200, json={**FREE, "ip": case["ip"], "is_vpn": True})

    client = call(
        client=InternetData(cache=False, retries=0, transport=httpx.MockTransport(handle)),
        ip_selector=lambda _request: case["ip"],
        block_condition=case["condition"],
        allow_bots=True,
    )
    full = agent["prefix"] + agent["repeat"] * agent["times"]
    status = client.get("/", HTTP_USER_AGENT=full).status_code

    assert status == (403 if case["expect"]["blocked"] else 200)
    assert len(sent) == case["expect"]["requests"]
    assert sent == [full.encode()[: agent["sentBytes"]].decode()]
    assert len(sent[0].encode()) == agent["sentBytes"]  # type: ignore[union-attr]


NOTED: list[str | None] = []


def note(request: HttpRequest, found: Any) -> Any:
    """An on_blocked that only logs, or forgets its return."""
    NOTED.append(found.ip)


@block_if(EMBARGO, on_blocked=note)
def guarded_noted(request: HttpRequest) -> JsonResponse:
    return view(request)


@block_if(EMBARGO, on_blocked=note)
async def guarded_noted_async(request: HttpRequest) -> JsonResponse:
    return view(request)


urlpatterns.append(path("guarded-noted", guarded_noted))
urlpatterns.append(path("guarded-noted-async", guarded_noted_async))


@pytest.mark.parametrize("url", ["/guarded-noted", "/guarded-noted-async"])
def test_block_if_still_refuses_when_on_blocked_returns_nothing(url: str) -> None:
    NOTED.clear()
    client = call(client=serving(FREE), ip_selector=fixed_ip)
    assert get(client, url) == (403, {"error": "access denied"})
    assert NOTED == [PUBLIC_IP], "on_blocked was still asked"


def test_an_on_blocked_that_returns_nothing_still_refuses() -> None:
    NOTED.clear()
    client = call(
        client=serving(FREE), ip_selector=fixed_ip, block_condition=EMBARGO, on_blocked=note
    )
    assert get(client) == (403, {"error": "access denied"})
    assert NOTED == [PUBLIC_IP], "on_blocked was still asked"


@pytest.mark.parametrize(
    "on_blocked",
    ["myproject.views.refused", True, HttpResponse(status=403)],
    ids=["a-dotted-path", "True", "a-response"],
)
def test_an_on_blocked_that_cannot_be_called_is_refused_where_it_is_built(
    on_blocked: Any,
) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "on_blocked": on_blocked}
    # Django builds its middleware with the application, before any request.
    with pytest.raises(TypeError, match="on_blocked must be callable"):
        get_wsgi_application()
    with pytest.raises(TypeError, match="on_blocked must be callable"):
        block_if(EMBARGO, on_blocked=on_blocked)


@pytest.mark.parametrize("option", ["skip", "ip_selector"])
def test_an_async_skip_or_selector_stops_the_application(option: str) -> None:
    """Neither is awaited: an async ``skip`` answered a coroutine, which is true, so every
    request was skipped, and an async selector resolved no address. Both let a visitor the
    condition names in."""

    async def never_awaited(_request: Any) -> None:
        return None

    settings.INTERNETDATA = {"client": serving(FREE), option: never_awaited}
    with pytest.raises(TypeError, match=f"{option} must not be async"):
        get_wsgi_application()


def test_a_skip_that_answers_a_coroutine_skips_nobody() -> None:
    async def check(_request: Any) -> bool:
        return False

    client = call(
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        skip=lambda request: check(request),
    )
    assert get(client) == (403, {"error": "access denied"})


# A settings file may well write `DEBUG and handler`, which is unset when it is False.
@pytest.mark.parametrize("unset", [None, False, ""])
def test_an_unset_on_blocked_leaves_the_403(unset: Any) -> None:
    client = call(
        client=serving(FREE), ip_selector=fixed_ip, block_condition=EMBARGO, on_blocked=unset
    )
    assert get(client) == (403, {"error": "access denied"})
    get_wsgi_application()
    block_if(EMBARGO, on_blocked=unset)


class Refuser:
    def __call__(self, request: HttpRequest, found: Any) -> JsonResponse:
        return self.refuse(request, found)

    def refuse(self, request: HttpRequest, found: Any) -> JsonResponse:
        return JsonResponse({"why": found.result.location.country}, status=451)


@pytest.mark.parametrize(
    "on_blocked",
    [Refuser(), Refuser().refuse, functools.partial(Refuser.refuse, Refuser())],
    ids=["an-object", "a-bound-method", "a-partial"],
)
def test_on_blocked_takes_any_callable(on_blocked: Any) -> None:
    client = call(
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        on_blocked=on_blocked,
    )
    assert get(client) == (451, {"why": "AT"})


def passing_on(view_func: Any) -> Any:
    """Another decorator between ``method_decorator`` and ``block_if``."""

    @functools.wraps(view_func)
    def wrapper(request: Any, *args: Any, **kwargs: Any) -> Any:
        return view_func(request, *args, **kwargs)

    return wrapper


@method_decorator(block_if(EMBARGO), name="dispatch")
class AsyncDispatchGuarded(View):
    async def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


@method_decorator([block_if(EMBARGO), passing_on], name="dispatch")
class AsyncDispatchStacked(View):
    async def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


@method_decorator(block_if(EMBARGO), name="options")
class AsyncOptionsGuarded(View):
    async def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


@method_decorator(block_if(EMBARGO), name="http_method_not_allowed")
class AsyncRefusingGuarded(View):
    async def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


urlpatterns.append(path("async-dispatch", AsyncDispatchGuarded.as_view()))
urlpatterns.append(path("async-stacked", AsyncDispatchStacked.as_view()))
urlpatterns.append(path("async-options", AsyncOptionsGuarded.as_view()))
urlpatterns.append(path("async-refusing", AsyncRefusingGuarded.as_view()))


@pytest.mark.parametrize("server", ["wsgi", "asgi"])
@pytest.mark.parametrize(
    ("method", "url", "passes"),
    [
        ("get", "/async-dispatch", 200),
        ("get", "/async-stacked", 200),
        ("options", "/async-options", 200),
        ("put", "/async-refusing", 405),
    ],
)
def test_method_decorator_on_an_async_views_sync_methods_refuses_with_a_403(
    server: str, method: str, url: str, passes: int
) -> None:
    """Django awaits what these return on an async view, so a refusal has to be awaitable."""
    for body, status in ((FREE, 403), (ELSEWHERE, passes)):
        call(client=serving(body), ip_selector=fixed_ip)
        if server == "wsgi":
            response = getattr(Client(), method)(url)
        else:
            response = asyncio.run(getattr(AsyncClient(), method)(url))
        assert response.status_code == status, f"{url} {server}"
        if status == 403:
            assert json.loads(response.content) == {"error": "access denied"}


@pytest.mark.parametrize("case", MIDDLEWARE["invalidConditions"], ids=lambda c: c["name"])
def test_corpus_a_condition_that_constrains_nothing_is_refused(case: dict[str, Any]) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "block_condition": case["condition"]}
    # Django builds its middleware with the application, before any request.
    with pytest.raises(ValueError, match="constrains nothing"):
        get_wsgi_application()
    # A per-view check refuses it as the view is decorated.
    with pytest.raises(ValueError, match="constrains nothing"):
        block_if(case["condition"])(view)


async def refuse_later(request: HttpRequest, found: Any) -> JsonResponse:
    return JsonResponse({"why": found.result.location.country}, status=451)


@method_decorator(block_if(EMBARGO, on_blocked=refuse_later), name="dispatch")  # type: ignore[arg-type]
class AsyncDispatchRefusedLater(View):
    async def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


urlpatterns.append(path("async-later", AsyncDispatchRefusedLater.as_view()))


def test_an_async_on_blocked_on_an_async_views_dispatch_still_answers() -> None:
    """Django awaited what such an ``on_blocked`` handed back there before the refusal was
    made awaitable, so it has to be awaited for it now."""
    call(client=serving(FREE), ip_selector=fixed_ip)
    response = asyncio.run(AsyncClient().get("/async-later"))
    assert response.status_code == 451
    assert json.loads(response.content) == {"why": "AT"}


async def refuse_later(request: HttpRequest, found: Any) -> HttpResponse:
    await asyncio.sleep(0)
    return JsonResponse({"why": "later"}, status=451)


async def note_later(request: HttpRequest, found: Any) -> Any:
    await asyncio.sleep(0)
    NOTED.append(found.ip)


class RefuseLater:
    async def __call__(self, request: HttpRequest, found: Any) -> HttpResponse:
        return await refuse_later(request, found)


ASYNC_REFUSALS: dict[str, tuple[Any, tuple[int, dict[str, Any]]]] = {
    "async-def": (refuse_later, (451, {"why": "later"})),
    "returns-nothing": (note_later, (403, {"error": "access denied"})),
    "async-call": (RefuseLater(), (451, {"why": "later"})),
}


def _sync_view(request: HttpRequest) -> JsonResponse:
    return view(request)


async def _async_view(request: HttpRequest) -> JsonResponse:
    return view(request)


class _SyncClass(View):
    def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


class _AsyncClass(View):
    async def get(self, request: HttpRequest) -> JsonResponse:
        return view(request)


for _name, (_refuser, _) in ASYNC_REFUSALS.items():
    _gate = block_if(EMBARGO, on_blocked=_refuser)

    @method_decorator(_gate, name="dispatch")
    class _Sync(_SyncClass):
        pass

    @method_decorator(_gate, name="dispatch")
    class _Async(_AsyncClass):
        pass

    urlpatterns += [
        path(f"later/{_name}/sync", _gate(_sync_view)),
        path(f"later/{_name}/async", _gate(_async_view)),
        path(f"later/{_name}/sync-class", _Sync.as_view()),
        path(f"later/{_name}/async-class", _Async.as_view()),
    ]


def _through(protocol: str, url: str) -> tuple[int, dict[str, Any]]:
    if protocol == "wsgi":
        return get(Client(), url)
    response = asyncio.run(AsyncClient().get(url))
    return response.status_code, json.loads(response.content)


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
@pytest.mark.parametrize("name", ASYNC_REFUSALS)
@pytest.mark.parametrize("kind", ["sync", "async"])
def test_an_async_on_blocked_answers_for_the_middleware(
    protocol: str, name: str, kind: str
) -> None:
    refuser, expected = ASYNC_REFUSALS[name]
    settings.INTERNETDATA = {
        "client": serving(FREE),
        "ip_selector": fixed_ip,
        "block_condition": EMBARGO,
        "on_blocked": refuser,
    }
    url = "/" if kind == "sync" else f"/later/{name}/async"
    assert _through(protocol, url) == expected


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
@pytest.mark.parametrize("name", ASYNC_REFUSALS)
@pytest.mark.parametrize("kind", ["sync", "async", "sync-class", "async-class"])
def test_an_async_on_blocked_answers_for_block_if(protocol: str, name: str, kind: str) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    NOTED.clear()
    assert _through(protocol, f"/later/{name}/{kind}") == ASYNC_REFUSALS[name][1]
    if name == "returns-nothing":
        assert NOTED == [PUBLIC_IP], "on_blocked was still asked"


def _unwrapped(method: Any) -> Any:
    """A decorator that keeps no trace of the method it wraps, as one without
    ``functools.wraps`` does, so ``block_if`` cannot tell that Django awaits it."""

    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        return method(request, *args, **kwargs)

    return wrapper


for _name, (_refuser, _) in ASYNC_REFUSALS.items():

    @method_decorator([block_if(EMBARGO, on_blocked=_refuser), _unwrapped], name="dispatch")
    class _Hidden(_AsyncClass):
        pass

    urlpatterns.append(path(f"later/{_name}/hidden", _Hidden.as_view()))


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
@pytest.mark.parametrize("name", ASYNC_REFUSALS)
def test_an_async_on_blocked_answers_where_the_method_is_not_known_to_be_awaited(
    protocol: str, name: str
) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    assert _through(protocol, f"/later/{name}/hidden") == ASYNC_REFUSALS[name][1]


# An async view may call a sync view that block_if guards, or a helper of its own, directly or
# through sync_to_async. It gets no awaitable back from such a call for a visitor who passes,
# so it must get none for one who is refused.
async def _calls_it(request: HttpRequest, guarded_view: Any) -> HttpResponse:
    return guarded_view(request)  # type: ignore[no-any-return]


async def _sends_it_to_a_thread(request: HttpRequest, guarded_view: Any) -> HttpResponse:
    return await sync_to_async(guarded_view)(request)  # type: ignore[no-any-return]


def _calling(how: Any, gate: Any) -> Any:
    guarded_view = gate(_sync_view)

    async def outer(request: HttpRequest) -> HttpResponse:
        return await how(request, guarded_view)  # type: ignore[no-any-return]

    return outer


def _calling_from_a_class(gate: Any) -> Any:
    class _Outer(View):
        @method_decorator(gate)
        def helper(self, request: HttpRequest) -> HttpResponse:
            return view(request)

        async def get(self, request: HttpRequest) -> HttpResponse:
            return self.helper(request)  # type: ignore[no-any-return]

    return _Outer.as_view()


for _name, (_refuser, _) in ASYNC_REFUSALS.items():
    _gate = block_if(EMBARGO, on_blocked=_refuser)
    urlpatterns += [
        path(f"called/{_name}/directly", _calling(_calls_it, _gate)),
        path(f"called/{_name}/in-a-thread", _calling(_sends_it_to_a_thread, _gate)),
        path(f"called/{_name}/from-a-method", _calling_from_a_class(_gate)),
    ]


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
@pytest.mark.parametrize("name", ASYNC_REFUSALS)
@pytest.mark.parametrize("how", ["directly", "in-a-thread", "from-a-method"])
def test_an_async_on_blocked_answers_where_an_async_view_calls_a_sync_one(
    protocol: str, name: str, how: str
) -> None:
    url = f"/called/{name}/{how}"
    NOTED.clear()
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    assert _through(protocol, url) == ASYNC_REFUSALS[name][1]
    if name == "returns-nothing":
        assert NOTED == [PUBLIC_IP], "on_blocked was still asked"

    settings.INTERNETDATA = {"client": serving(ELSEWHERE), "ip_selector": fixed_ip}
    status, body = _through(protocol, url)
    assert (status, body["country"]) == (200, "FR")


LOCALE: contextvars.ContextVar[str] = contextvars.ContextVar("LOCALE", default="unset")


async def refuse_in_the_requests_context(request: HttpRequest, found: Any) -> HttpResponse:
    await asyncio.sleep(0)
    return JsonResponse({"why": LOCALE.get()}, status=451)


def test_an_on_blocked_an_async_view_reaches_directly_runs_in_the_requests_context() -> None:
    guarded_view = block_if(EMBARGO, on_blocked=refuse_in_the_requests_context)(_sync_view)

    async def outer(request: HttpRequest) -> HttpResponse:
        LOCALE.set("de")
        return guarded_view(request)  # type: ignore[no-any-return]

    urlpatterns.append(path("called/context", outer))
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    assert _through("asgi", "/called/context") == (451, {"why": "de"})


def _around(as_view: Any) -> Any:
    """An async decorator around a class-based view, which awaits what the class hands it."""

    async def wrapper(request: HttpRequest) -> HttpResponse:
        return await as_view(request)  # type: ignore[no-any-return]

    return wrapper


@method_decorator(
    [block_if(EMBARGO, on_blocked=refuse_later), _unwrapped],  # type: ignore[arg-type]
    name="dispatch",
)
class _HiddenInside(_AsyncClass):
    pass


urlpatterns.append(path("called/around", _around(_HiddenInside.as_view())))


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
def test_an_async_decorator_around_a_hidden_method_still_answers(protocol: str) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    assert _through(protocol, "/called/around") == (451, {"why": "later"})


FORWARDED = MIDDLEWARE["forwardedPort"]


# Some proxies write a visitor's address with its port. REMOTE_ADDR holds one too where the
# server takes it from such a header, as uvicorn before 0.45 does behind a proxy it trusts.
@pytest.mark.parametrize("through", ["xff", "default"])
@pytest.mark.parametrize("case", FORWARDED["cases"], ids=lambda c: c["name"])
def test_an_address_that_arrives_with_its_port_is_refused(
    case: dict[str, str], through: str
) -> None:
    served = serving(PAID)
    handed: list[str | None] = []
    options: dict[str, Any] = {
        "client": served,
        "block_condition": FORWARDED["condition"],
        "on_blocked": lambda request, found: handed.append(found.ip),
    }
    if through == "xff":
        options["ip_selector"] = xff_ip_selector()
        response = call({"X-Forwarded-For": case["address"]}, **options).get("/")
    else:
        response = call(**options).get("/", REMOTE_ADDR=case["address"])

    assert response.status_code == 403
    assert served.asked == [case["asked"]]
    assert handed == [case["asked"]]


def readme_check() -> Any:
    """The README's own check of a forged crawler the verdict rule cannot see."""
    [block] = [
        code
        for code in re.findall(r"```python\n(.*?)```", README, re.DOTALL)
        if "def refuse_unchecked_crawlers" in code
    ]
    names: dict[str, Any] = {}
    exec(block, names)  # noqa: S102 - our own README
    return names["refuse_unchecked_crawlers"]


README = (pathlib.Path(__file__).parent.parent / "README.md").read_text()
refuse_unchecked_crawlers = readme_check()


def crawler_answers(
    verdict: str, bot: dict[str, Any] | None, sent: list[str | None]
) -> InternetData:
    """Answers carrying ``bot`` where the plan has it, and ``verdict`` for a sent agent,
    recording the agent each lookup sent in ``sent``."""

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.params.get("user_agent"))
        body: dict[str, Any] = {**FREE, "ip": request.url.path.lstrip("/")}
        if bot is not None:
            body["bot"] = bot
        if "user_agent" in request.url.params:
            body["user_agent"] = {"agent": "Googlebot", "kind": "bot", "verdict": verdict}
        return httpx.Response(200, json=body)

    return InternetData(cache=False, retries=0, transport=httpx.MockTransport(handle))


@pytest.mark.parametrize(
    ("verdict", "bot", "status"),
    [
        ("spoofed", {}, 403),
        ("verified", {**PAID["bot"], "verified": True}, 200),
        ("verified", None, 200),
    ],
    ids=["a-forged-crawler", "a-real-one", "a-plan-without-bot"],
)
def test_the_readmes_check_refuses_a_forged_crawler_past_the_fourth_agent(
    verdict: str, bot: dict[str, Any] | None, status: int
) -> None:
    sent: list[str | None] = []
    settings.INTERNETDATA = {
        "client": crawler_answers(verdict, bot, sent),
        "allow_bots": True,
        "block_condition": {"user_agent": {"verdict": "spoofed"}},
    }
    middleware = [
        "internetdata_django.InternetDataMiddleware",
        f"{__name__}.refuse_unchecked_crawlers",
    ]
    with override_settings(MIDDLEWARE=middleware):
        client = Client()

        def visit(agent: str, peer: str = PUBLIC_IP) -> int:
            return int(client.get("/", REMOTE_ADDR=peer, HTTP_USER_AGENT=agent).status_code)

        assert [visit(crawler(n)) for n in range(1, 7)] == [status] * 6
        assert visit("Mozilla/5.0") == 200, "a browser claims no crawler"
        assert visit(crawler(1), "127.0.0.1") == 200, "a private address is answered locally"
    assert sent == [*[crawler(n) for n in range(1, 5)], None, None, None]


# What an async view, its decorators and Django's own hooks do with the refusal it hands back
# before the async on_blocked has run.
def _template_refusal(request: HttpRequest, found: Any) -> Any:
    async def later() -> TemplateResponse:
        template = engines["django"].from_string("refused {{ why }}")
        return TemplateResponse(request, template, {"why": found.ip}, status=451)

    return later()


class AddsContext(MiddlewareMixin):  # type: ignore[misc]
    def process_template_response(self, request: HttpRequest, response: Any) -> Any:
        response.context_data = {**(response.context_data or {}), "site": "here"}
        response.context_data["more"] = 1
        return response


TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates"}]
_gate_later = block_if(EMBARGO, on_blocked=refuse_later)
_gate_template = block_if(EMBARGO, on_blocked=_template_refusal)


async def _marks_it(request: HttpRequest) -> HttpResponse:
    response: HttpResponse = _gate_later(_sync_view)(request)
    response["X-Marked"] = "yes"
    response.set_cookie("seen", "1")
    return response


async def _returns_the_template(request: HttpRequest) -> HttpResponse:
    return _gate_template(_sync_view)(request)  # type: ignore[no-any-return]


urlpatterns.append(path("deferred/marked", _marks_it))
urlpatterns.append(path("deferred/template", _returns_the_template))
urlpatterns.append(path("deferred/template-direct", _gate_template(_sync_view)))
if django.VERSION >= (5, 0):
    # Django's decorators take an async view from 5.0.
    urlpatterns.append(path("deferred/decorated", csrf_protect(_marks_it)))


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
def test_what_an_async_view_sets_on_a_refusal_is_on_the_answer(protocol: str) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    urls = ["/deferred/marked"]
    if django.VERSION >= (5, 0):
        urls.append("/deferred/decorated")
    for url in urls:
        client: Any = Client() if protocol == "wsgi" else AsyncClient()
        response = client.get(url)
        if protocol == "asgi":
            response = asyncio.run(response)
        assert (response.status_code, response["X-Marked"]) == (451, "yes"), url
        assert response.cookies["seen"].value == "1", url
        assert json.loads(response.content) == {"why": "later"}


@pytest.mark.parametrize("protocol", ["wsgi", "asgi"])
@pytest.mark.parametrize("url", ["/deferred/template", "/deferred/template-direct"])
def test_an_async_on_blocked_may_answer_with_a_template_response(
    protocol: str, url: str
) -> None:
    settings.INTERNETDATA = {"client": serving(FREE), "ip_selector": fixed_ip}
    middleware = [*settings.MIDDLEWARE, f"{__name__}.AddsContext"]
    with override_settings(TEMPLATES=TEMPLATES, MIDDLEWARE=middleware):
        client: Any = Client() if protocol == "wsgi" else AsyncClient()
        response = client.get(url)
        if protocol == "asgi":
            response = asyncio.run(response)

    assert response.status_code == 451
    assert response.content == f"refused {PUBLIC_IP}".encode()
