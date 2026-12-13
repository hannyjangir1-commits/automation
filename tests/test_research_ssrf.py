"""SSRF protection and public research safety tests."""

import asyncio
import json
import socket

import httpx
import pytest
from app.security.ssrf import SSRFBlockedError, safe_fetch_public_url, validate_public_url
from app.services.research import fetch_wikipedia_research


def _mock_wikipedia_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve only en.wikipedia.org deterministically to a public IP in mocked HTTP tests."""
    loop = asyncio.get_running_loop()
    orig_getaddrinfo = loop.getaddrinfo

    async def _fake_getaddrinfo(
        host: object,
        port: object,
        *args: object,
        **kwargs: object,
    ) -> list[tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]]:
        if str(host).lower().rstrip(".") == "en.wikipedia.org":
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    ("208.80.154.224", 443),
                )
            ]
        return await orig_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo)


@pytest.mark.asyncio
async def test_ssrf_blocks_private_schemes_ports_and_unlisted_domains() -> None:
    blocked_urls = [
        "http://en.wikipedia.org/wiki/Startup",  # non-HTTPS
        "https://127.0.0.1/admin",
        "https://localhost/secret",
        "https://169.254.169.254/latest/meta-data/",
        "https://user:pass@en.wikipedia.org/wiki/Test",
        "https://en.wikipedia.org:8443/wiki/Test",
        "https://evil-internal.example.com/hook",
    ]
    for url in blocked_urls:
        with pytest.raises(SSRFBlockedError):
            await validate_public_url(url)


@pytest.mark.asyncio
async def test_ssrf_redirect_revalidation_blocks_internal_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_wikipedia_dns(monkeypatch)

    def _redirect_to_localhost(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "https://127.0.0.1/internal"},
        )

    transport = httpx.MockTransport(_redirect_to_localhost)
    with pytest.raises(SSRFBlockedError):
        await safe_fetch_public_url(
            "https://en.wikipedia.org/wiki/Startup_company",
            transport=transport,
        )


@pytest.mark.asyncio
async def test_ssrf_rejects_oversized_and_bad_content_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_wikipedia_dns(monkeypatch)

    def _bad_ct(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/octet-stream"},
            content=b"binary-payload",
        )

    with pytest.raises(SSRFBlockedError, match="content-type"):
        await safe_fetch_public_url(
            "https://en.wikipedia.org/wiki/Startup_company",
            transport=httpx.MockTransport(_bad_ct),
        )

    def _too_large(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"a" * (600 * 1024),
        )

    with pytest.raises(SSRFBlockedError, match="maximum allowed size"):
        await safe_fetch_public_url(
            "https://en.wikipedia.org/wiki/Startup_company",
            transport=httpx.MockTransport(_too_large),
        )


@pytest.mark.asyncio
async def test_wikipedia_research_labels_untrusted_and_strips_html(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_wikipedia_dns(monkeypatch)

    def _wiki_mock(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=json.dumps(
                {
                    "query": {
                        "search": [
                            {
                                "title": "Startup company",
                                "snippet": '<span class="searchmatch">Startup</span> <script>evil()</script> venture.',
                            }
                        ]
                    }
                }
            ).encode("utf-8"),
        )

    findings = await fetch_wikipedia_research(
        "student startup",
        limit=1,
        transport=httpx.MockTransport(_wiki_mock),
    )
    assert len(findings) == 1
    assert findings[0].is_untrusted_external is True
    assert "<script>" not in findings[0].snippet
    assert "[UNTRUSTED EXTERNAL SOURCE:" in findings[0].to_prompt_block()
