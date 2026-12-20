#
# media-tools
# Copyright (C) 2019-2026 Olivier Korach
# mailto:olivier.korach AT gmail DOT com
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 3 of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public License
# along with this program; if not, write to the Free Software Foundation,
# Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
#

"""Tests of the HTTPS connections that tolerate the certificates refused by the strict check"""

import http.server
import shutil
import ssl
import subprocess
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import musicbrainzngs
import pytest

from mediatools import cover_art, tls


@pytest.fixture(autouse=True)
def strict_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with the strict check on, and the changes made to musicbrainzngs are undone at its end"""
    monkeypatch.setattr(tls._Policy, "strict", True)
    monkeypatch.setattr(musicbrainzngs.compat, "build_opener", musicbrainzngs.compat.build_opener)


def refused() -> ssl.SSLCertVerificationError:
    """Returns the error of a certificate refused by the strict check"""
    return ssl.SSLCertVerificationError(1, "certificate verify failed: Basic Constraints of CA cert not marked critical")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (refused(), True),
        (urllib.error.URLError(refused()), True),
        (musicbrainzngs.NetworkError(cause=urllib.error.URLError(refused())), True),
        (urllib.error.URLError(ConnectionResetError()), False),
        (musicbrainzngs.ResponseError(), False),
        (ValueError("x"), False),
        (None, False),
    ],
)
def test_is_verification_error(error: BaseException | None, expected: bool) -> None:
    """The failure of a certificate is found in the errors of urllib and of musicbrainzngs that wrap it"""
    assert tls.is_verification_error(error) is expected


def test_fallback_retries_once_without_the_strict_check() -> None:
    """A call refused by the strict check is made again, once, and the next ones are not strict"""
    calls = mock.Mock(side_effect=[urllib.error.URLError(refused()), "data"])
    assert tls.with_fallback(calls) == "data"
    assert calls.call_count == 2
    assert not tls.context().verify_flags & ssl.VERIFY_X509_STRICT
    assert tls.with_fallback(lambda: "again") == "again"


def test_fallback_raises_the_other_errors_without_retry() -> None:
    """Other errors are not retried, and a certificate refused when the check is already off is a real invalid certificate"""
    calls = mock.Mock(side_effect=OSError("down"))
    with pytest.raises(OSError, match="down"):
        tls.with_fallback(calls)
    assert calls.call_count == 1
    assert tls._Policy.strict
    tls._Policy.strict = False
    calls = mock.Mock(side_effect=urllib.error.URLError(refused()))
    with pytest.raises(urllib.error.URLError):
        tls.with_fallback(calls)
    assert calls.call_count == 1


def test_musicbrainzngs_connections_are_relaxed_too() -> None:
    """After the fallback the openers made by musicbrainzngs (searches and Cover Art Archive) have a context without the strict check"""
    tls.with_fallback(mock.Mock(side_effect=[urllib.error.URLError(refused()), None]))
    opener = musicbrainzngs.compat.build_opener(urllib.request.HTTPHandler())
    https = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler)]
    assert len(https) == 1
    assert not https[0]._context.verify_flags & ssl.VERIFY_X509_STRICT


def test_cover_search_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """A search refused by the strict check is made again and finds the cover"""
    release = {"id": "id1", "title": "Love Deluxe", "artist-credit-phrase": "Sade"}
    search = mock.Mock(side_effect=[musicbrainzngs.NetworkError(cause=urllib.error.URLError(refused())), {"release-list": [release]}])
    monkeypatch.setattr(cover_art.musicbrainzngs, "search_releases", search)
    monkeypatch.setattr(cover_art.musicbrainzngs, "get_image_front", mock.Mock(side_effect=musicbrainzngs.ResponseError()))
    assert cover_art._musicbrainz_cover("Sade", "Love Deluxe") is None  # No cover for the release, but the search was retried
    assert search.call_count == 2


@pytest.fixture(name="https_server")
def fixture_https_server(tmp_path: Path) -> Iterator[tuple[str, str]]:
    """A local HTTPS server whose certificate is signed by a CA with non critical basic constraints. Yields its URL and the file of its CA"""
    if shutil.which("openssl") is None:
        pytest.skip("openssl is needed to generate the certificates")
    (tmp_path / "ca.cnf").write_text("[ext]\nbasicConstraints=CA:TRUE\nkeyUsage=keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n")
    (tmp_path / "leaf.cnf").write_text("[ext]\nsubjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n")
    commands = [
        "req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 2 -subj /CN=TestCA -extensions ext -config ca.cnf",
        "req -newkey rsa:2048 -nodes -keyout leaf.key -out leaf.csr -subj /CN=localhost",
        "x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out leaf.pem -days 2 -extfile leaf.cnf -extensions ext",
    ]
    for command in commands:
        subprocess.run(["openssl", *command.split()], cwd=tmp_path, check=True, capture_output=True)  # noqa: S607

    class Handler(http.server.BaseHTTPRequestHandler):
        """Answers hello"""

        def do_GET(self) -> None:
            """Answers a GET request"""
            self.send_response(200)
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"hello")

        def log_message(self, *args: object) -> None:
            """Doesn't log the requests"""

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "leaf.pem", tmp_path / "leaf.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"https://localhost:{server.server_port}/", str(tmp_path / "ca.pem")
    server.shutdown()
    server.server_close()


def trust(monkeypatch: pytest.MonkeyPatch, ca_file: str) -> None:
    """Makes the HTTPS connections trust a CA"""
    create_default_context = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda *_, **kwargs: create_default_context(cafile=ca_file, **kwargs))


def test_real_connection_with_a_ca_not_marked_critical(https_server: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Real HTTPS server: the strict check refuses its CA, the call goes through without it"""
    url, ca_file = https_server
    trust(monkeypatch, ca_file)
    try:
        tls.open_url(url, 10).close()
    except urllib.error.URLError as e:
        if not tls.is_verification_error(e) or "critical" not in str(e):
            # For instance an antivirus inspecting the HTTPS connections, even the local ones, replaces the certificate of the server
            pytest.skip(f"the connection fails for another reason: {e}")
    else:
        pytest.skip("this version of Python doesn't refuse a CA with non critical basic constraints")
    with tls.with_fallback(lambda: tls.open_url(url, 10)) as response:
        assert response.read() == b"hello"
    with tls.open_url(url, 10) as response:  # The next connections don't fail first
        assert response.read() == b"hello"


def test_unknown_ca_is_still_refused(https_server: tuple[str, str]) -> None:
    """The certificates are still verified: a server whose CA is not trusted is refused, with or without the strict check"""
    with pytest.raises(urllib.error.URLError) as e:
        tls.with_fallback(lambda: tls.open_url(https_server[0], 10))
    assert tls.is_verification_error(e.value)
    assert not tls._Policy.strict  # The strict check was turned off for the retry, which failed too
