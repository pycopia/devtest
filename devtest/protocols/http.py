# ty: ignore[invalid-await]
"""A REST/HTTP for both synchronous and asynchronous clients.
"""

import hashlib
import socket
import ssl
from collections.abc import Callable, Iterable
from http import HTTPStatus, cookies
from typing import Any, BinaryIO, cast
from urllib import parse

import h11
import rfc3986
from rfc3986 import builder

from devtest import json
from devtest.core import exceptions
from devtest.os import time
from devtest.io import socket as async_socket
from devtest.io import ssl as async_ssl

__all__ = [
    'AsyncWebInterface', 'HttpControllerError', 'HttpProtocolError', 'SimpleWebInterface',
    'SyncWebInterface'
]

TargetEncoder = Callable[[str, dict | None], str]


class HttpControllerError(exceptions.ControllerError):
    """Raised for any error in the HTTP interface."""


class HttpProtocolError(Exception):
    """Raised for any error in the HTTP interface."""


class HttpResponseError(HttpProtocolError):
    """Raised for any error in the HTTP interface."""

    @property
    def code(self):
        return self.args[0]

    @property
    def reason(self):
        return self.args[1]

    @property
    def body(self) -> bytes | None:
        """Body of response indicating an error, if known."""
        try:
            return self._body
        except AttributeError:
            return None

    @body.setter
    def body(self, body: bytes):
        self._body = body

    @property
    def headers(self) -> Any:
        """Headers of response indicating an error, if known."""
        try:
            return self._headers
        except AttributeError:
            return None

    @headers.setter
    def headers(self, headers: list[tuple]):
        self._headers = headers

    def get_header(self, name: bytes) -> bytes | None:
        if hasattr(self, "_headers"):
            for hname, hval in self._headers:
                if name == hname:
                    return hval
        return None


class HTTPResponse:
    """Response from HTTP methods."""

    def __init__(self, status: HTTPStatus, headers: list[tuple], body: Any = None):
        self._status: HTTPStatus = status
        self._headers: list[tuple] = headers
        self.body: Any = body

    def __str__(self):
        headers = "\n  ".join(f"{n}: {v}" for n, v in self._headers)
        return f"HTTPResponse: {self._status}\n  {headers}"

    @property
    def status(self):
        return self._status

    @property
    def headers(self):
        return self._headers[:]

    def raise_for_status(self) -> None:
        # ty: ignore[unresolved-attribute]
        if self._status.is_client_error or self._status.is_server_error:
            error = HttpResponseError(self._status.value, self._status.description)
            error.headers = self._headers[:]
            error.body = self.body
            raise error

    def find_header(self, name: str):
        bname = name.lower().encode("ascii")
        for hname, hval in self._headers:
            if bname == hname:
                yield hval.decode("ascii")


def _default_target_encoder(path: str, params: dict | None = None):
    url = builder.URIBuilder()
    url = url.add_path(path)
    if params:
        url = url.add_query_from(params)
    return url.finalize().unsplit()


class _WebInterface:

    def __init__(self,
                 hostname: str,
                 target_encoder: TargetEncoder = _default_target_encoder,
                 accept: str = "application/json",
                 extra_headers: list | None = None,
                 port: int = 80,
                 usessl: bool = False):
        self._hostname = hostname
        self._port = port
        self._usessl = usessl
        self.protocol = "https" if usessl else "http"
        self._sock: async_socket.Socket | socket.socket | None = None
        self._conn: h11.Connection | None = None
        self._target_encoder: TargetEncoder = target_encoder
        self._ssl_context = None
        self._headers = [
            ("Host", self._hostname),
            ("User-Agent", h11.PRODUCT_ID),
            ("Accept", accept),
            ("Connection", "close"),
        ]
        if extra_headers and isinstance(extra_headers, list):
            self._headers.extend(extra_headers)

    def fileno(self):
        if self._sock is not None:
            return self._sock.fileno()
        else:
            return -1

    def get_headers(self, *tuples):
        """get base HTTP headers with additions appended."""
        return self._headers + list(tuples)

    @classmethod
    def from_url(cls,
                 urlstr,
                 target_encoder=_default_target_encoder,
                 accept="text/*",
                 extra_headers=None):
        url = rfc3986.urlparse(urlstr)
        assert url.host is not None
        cl = cls(hostname=url.host,
                 target_encoder=target_encoder,
                 accept=accept,
                 extra_headers=extra_headers,
                 port=url.port or 80)
        assert url.scheme is not None
        cl.protocol = url.scheme
        return cl


class AsyncWebInterface(_WebInterface):
    """Asynchronous, non-blocking HTTP interface."""

    async def close(self):
        if self._sock is not None:
            await self._send_event(h11.ConnectionClosed())
            await self._sock.close()
            self._sock = None
            self._conn = None
            self._ssl_context = None

    async def _send_event(self, event):
        assert self._conn is not None
        assert self._sock is not None
        msg = self._conn.send(event)
        if msg:
            await self._sock.sendall(msg)

    async def _next_event(self):
        assert self._conn is not None
        assert self._sock is not None
        while True:
            event = self._conn.next_event()
            if event is h11.NEED_DATA:
                data = await self._sock.recv(65536)
                self._conn.receive_data(data)
                continue
            return event

    async def _connect(self):
        if self._sock is None:
            self._conn = h11.Connection(our_role=h11.CLIENT)
            sock = await async_socket.create_connection((self._hostname, self._port))
            if self.protocol.endswith("s"):
                ctx = async_ssl.create_default_context()
                sock = await ctx.wrap_socket(sock, server_hostname=self._hostname)
                self._ssl_context = ctx
            self._sock = sock

    async def get_request(self, path, params=None):
        await self._connect()
        assert self._conn is not None
        assert self._sock is not None
        resp_body = []
        req_event = h11.Request(method="GET",
                                target=self._target_encoder(path, params),
                                headers=self._headers)
        msg = self._conn.send(req_event)
        await self._sock.sendall(msg)
        await self._send_event(h11.EndOfMessage())
        while True:
            ev = await self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                await self.close()
                break
            elif evt is h11.ConnectionClosed:
                await self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
            elif evt is h11.Data:
                resp_body.append(ev.data)
        if resp_body:
            response.body = b"".join(resp_body)
        else:
            response.body = b""
        return response

    async def head_request(self, path, params=None):
        await self._connect()
        assert self._conn is not None
        assert self._sock is not None
        req_event = h11.Request(method="HEAD",
                                target=self._target_encoder(path, params),
                                headers=self._headers)
        msg = self._conn.send(req_event)
        await self._sock.sendall(msg)
        await self._send_event(h11.EndOfMessage())
        while True:
            ev = await self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                await self.close()
                break
            elif evt is h11.ConnectionClosed:
                await self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
        return response

    async def _request_with_data(self, method, path, data=None, params=None):
        await self._connect()
        assert self._conn is not None
        assert self._sock is not None
        if data:
            body = json.encode_bytes(data)
            headers = self.get_headers((b"Content-Type", b"application/json; charset=UTF-8"),
                                       (b"Content-Length", str(len(body)).encode("ascii")))
        else:
            body = None
            headers = self.get_headers()
        req_event = h11.Request(
            method=method,
            target=self._target_encoder(path, params),
            headers=headers,
        )
        msg = self._conn.send(req_event)
        await self._sock.sendall(msg)
        if body:
            msg = self._conn.send(h11.Data(data=body))
            await self._sock.sendall(msg)
        await self._send_event(h11.EndOfMessage())

        resp_body = []
        while True:
            ev = await self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                await self.close()
                break
            elif evt is h11.ConnectionClosed:
                await self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
            elif evt is h11.Data:
                resp_body.append(ev.data)
        if resp_body:
            response.body = b"".join(resp_body)
        return response

    async def put_request(self, path, data=None, params=None):
        return await self._request_with_data("PUT", path, data=data, params=params)

    async def post_request(self, path, data=None, params=None):
        return await self._request_with_data("POST", path, data=data, params=params)

    async def delete_request(self, path, params=None):
        await self._connect()
        assert self._conn is not None
        assert self._sock is not None
        req_event = h11.Request(method="DELETE",
                                target=self._target_encoder(path, params),
                                headers=self._headers)
        msg = self._conn.send(req_event)
        await self._sock.sendall(msg)
        await self._send_event(h11.EndOfMessage())
        while True:
            ev = await self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                await self.close()
                break
            elif evt is h11.ConnectionClosed:
                await self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
        return response


class SyncWebInterface(_WebInterface):
    """Blocking HTTP interface."""

    def __del__(self):
        self.close()

    def close(self):
        if self._sock is not None:
            self._send_event(h11.ConnectionClosed())
            self._sock.close()
            self._sock = None
            self._conn = None

    def _send_event(self, event):
        assert self._conn is not None
        assert self._sock is not None
        msg = self._conn.send(event)
        if msg:
            self._sock.sendall(msg)

    def _next_event(self):
        assert self._conn is not None
        assert self._sock is not None
        while True:
            event = self._conn.next_event()
            if event is h11.NEED_DATA:
                data = self._sock.recv(65536)
                self._conn.receive_data(data)  # ty: ignore[invalid-argument-type]
                continue
            return event

    def _connect(self):
        if self._sock is None:
            self._conn = h11.Connection(our_role=h11.CLIENT)
            sock = socket.create_connection((self._hostname, self._port))
            # TODO(dart) ssl
            self._sock = sock

    def get_request(self, path, params=None):
        """Perform a GET with optional query parameters."""
        self._connect()
        assert self._conn is not None
        assert self._sock is not None
        resp_body = []
        req_event = h11.Request(method="GET",
                                target=self._target_encoder(path, params),
                                headers=self._headers)
        msg = self._conn.send(req_event)
        self._sock.sendall(msg)
        self._send_event(h11.EndOfMessage())
        while True:
            ev = self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                self.close()
                break
            elif evt is h11.ConnectionClosed:
                self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
            elif evt is h11.Data:
                resp_body.append(ev.data)
        response.body = b"".join(resp_body)
        return response

    def _request_with_data(self, method, path, data=None, params=None):
        self._connect()
        assert self._conn is not None
        assert self._sock is not None
        if data:
            body = json.encode_bytes(data)
            headers = self.get_headers((b"Content-Type", b"application/json; charset=UTF-8"),
                                       (b"Content-Length", str(len(body)).encode("ascii")))
        else:
            body = None
            headers = self.get_headers()
        req_event = h11.Request(
            method=method,
            target=self._target_encoder(path, params),
            headers=headers,
        )
        msg = self._conn.send(req_event)
        self._sock.sendall(msg)
        if body:
            msg = self._conn.send(h11.Data(data=body))
            self._sock.sendall(msg)
        self._send_event(h11.EndOfMessage())

        resp_body = []
        while True:
            ev = self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                self.close()
                break
            elif evt is h11.ConnectionClosed:
                self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
            elif evt is h11.Data:
                resp_body.append(ev.data)
        response.body = b"".join(resp_body)
        return response

    def put_request(self, path, data=None, params=None):
        return self._request_with_data("PUT", path, data=data, params=params)

    def post_request(self, path, data=None, params=None):
        return self._request_with_data("POST", path, data=data, params=params)

    def delete_request(self, path, params=None):
        self._connect()
        assert self._conn is not None
        assert self._sock is not None
        req_event = h11.Request(method="DELETE",
                                target=self._target_encoder(path, params),
                                headers=self._headers)
        msg = self._conn.send(req_event)
        self._sock.sendall(msg)
        self._send_event(h11.EndOfMessage())
        while True:
            ev = self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:  # noqa: SIM114
                self.close()
                break
            elif evt is h11.ConnectionClosed:
                self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
        return response


class SimpleWebInterface:
    """Simple, blocking HTTP/HTTPS client interface."""

    def __init__(self, baseurl: str, extra_headers: Iterable[tuple] | None = None):
        url = builder.URIBuilder.from_uri(baseurl)
        if url.host is None or url.scheme is None:
            raise ValueError("Invalid base URL: needs at least host and scheme.")
        if not url.port:
            url.port = "443" if url.scheme == "https" else "80"
        assert url.host is not None
        self._headers: list[tuple[str, str]] = [
            ("Host", url.host),
            ("User-Agent", h11.PRODUCT_ID),
            ("Connection", "keep-alive"),
        ]
        if extra_headers and isinstance(extra_headers, list):
            self._headers.extend(extra_headers)
        self._need_ssl: bool = url.scheme.endswith("s")
        self._sock: socket.SocketType | None = None
        self._conn: h11.Connection | None = None
        self._cookie: cookies.SimpleCookie = cookies.SimpleCookie()
        self._url: builder.URIBuilder = url

    def __del__(self):
        self.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def fileno(self) -> int:
        if self._sock is not None:
            return self._sock.fileno()
        else:
            return -1

    @property
    def baseurl(self) -> str:
        return self._url.finalize().unsplit()

    @property
    def cookie(self):
        return self._cookie

    def _get_headers(self, *tuples):
        """get base HTTP headers with additions appended."""
        hl = self._headers + list(tuples)
        cookieval = self._cookie.output(attrs={}, header="", sep="; ").strip()
        if cookieval:
            hl.append(("Cookie", cookieval))
        return hl

    def close(self):
        if self._sock is not None:
            self._send_event(h11.ConnectionClosed())
            self._sock.close()
            self._sock = None
            self._conn = None

    def _send_event(self, event):
        assert self._conn is not None
        assert self._sock is not None
        msg = self._conn.send(event)
        if msg:
            self._sock.sendall(msg)

    @time.timeout(maxtime=10.0)
    def _next_event(self):
        assert self._conn is not None
        assert self._sock is not None
        while True:
            event = self._conn.next_event()
            if event is h11.NEED_DATA:
                data = self._sock.recv(65536)
                if not data:  # Try once more if no data, may be keep-alive connection.
                    data = self._sock.recv(65536)
                self._conn.receive_data(data)
                continue
            return event

    def _connect(self):
        if self._sock is None:
            assert self._url.port is not None
            self._sock = socket.create_connection((self._url.host, int(self._url.port)))
            if self._need_ssl:
                context = ssl.create_default_context()
                self._sock = context.wrap_socket(self._sock, server_hostname=self._url.host)
            self._conn = h11.Connection(our_role=h11.CLIENT)

    def _request(self,
                 method: str,
                 path: str,
                 data: Any | None = None,
                 content_type: str | None = None,
                 fragment: str | None = None,
                 query: str | None = None,
                 params: dict | None = None) -> HTTPResponse:
        self._connect()
        msgbody = None
        send_headers = self._get_headers()
        if content_type:
            cast(str, content_type)
            send_headers.append((b"Content-Type", content_type.encode("ascii")))
            if data:
                msgbody = encode_content(content_type, data)
                send_headers.append((b"Content-Length", str(len(msgbody)).encode("ascii")))
        target = encode_target(path=path, fragment=fragment, query=query, params=params)
        req_event = h11.Request(method=method, target=target, headers=send_headers)
        # asserts are for mypy type checking
        assert self._conn is not None
        assert self._sock is not None
        msg = self._conn.send(req_event)
        assert msg is not None
        self._sock.sendall(msg)
        if msgbody:
            msg = self._conn.send(h11.Data(data=msgbody))
            assert msg is not None
            self._sock.sendall(msg)
        self._send_event(h11.EndOfMessage())

        resp_body: list = []
        response: HTTPResponse | None = None
        resp_content_type = None
        while True:
            ev = self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:
                if self._conn.our_state == h11.DONE and self._conn.their_state == h11.DONE:
                    self._conn.start_next_cycle()
                elif self._conn.our_state == h11.MUST_CLOSE:
                    self.close()
                else:
                    raise HttpProtocolError(
                        f"our state: {self._conn.our_state}, their state: {self._conn.their_state}")
                break
            elif evt is h11.ConnectionClosed:
                self.close()
                break
            elif evt is h11.Response:
                response = HTTPResponse(HTTPStatus(ev.status_code), list(ev.headers))
            elif evt is h11.Data:
                resp_body.append(ev.data)
        if response is None:
            raise HttpProtocolError("Invalid state: no Response found.")
        for header_name, header_value in response.headers:
            if header_name == b"content-type":
                resp_content_type = header_value
            elif header_name == b"set-cookie":
                self._cookie.load(header_value.decode("ascii"))
        if resp_body:
            if resp_content_type is not None:
                body = decode_content(resp_content_type, b"".join(resp_body))
            else:
                body = b"".join(resp_body)
        else:
            body = b""
        response.body = body
        return response

    def get_request(self,
                    path: str,
                    content_type: str = "text/html",
                    fragment: str | None = None,
                    query: str | None = None,
                    params: dict | None = None) -> HTTPResponse:
        """Perform a GET request with path and optional query parameters."""
        return self._request("GET",
                             path=path,
                             data=None,
                             content_type=content_type,
                             fragment=fragment,
                             query=query,
                             params=params)

    def head_request(self,
                     path: str,
                     content_type: str = "*/*",
                     fragment: str | None = None,
                     query: str | None = None,
                     params: dict | None = None) -> HTTPResponse:
        """Perform a HEAD request with path and optional query parameters."""
        return self._request("HEAD",
                             path=path,
                             data=None,
                             content_type=content_type,
                             fragment=fragment,
                             query=query,
                             params=params)

    def post_request(self,
                     path: str,
                     data: Any,
                     content_type: str,
                     fragment: str | None = None,
                     query: str | None = None,
                     params: dict | None = None) -> HTTPResponse:
        """Perform a POST with path, data, content type, and optional query parameters."""
        return self._request("POST",
                             path=path,
                             data=data,
                             content_type=content_type,
                             fragment=fragment,
                             query=query,
                             params=params)

    def put_request(self,
                    path: str,
                    data: Any,
                    content_type: str,
                    params: dict | None = None) -> HTTPResponse:
        """Perform a PUT with path, data, content type, and optional query parameters."""
        return self._request("PUT", path, data=data, content_type=content_type, params=params)

    def delete_request(self, path: str, params: dict | None = None) -> HTTPResponse:
        """Perform a DELETE request with path and optional query parameters."""
        return self._request("DELETE", path, params=params)

    def download(self,
                 path: str,
                 filestream: BinaryIO,
                 data: Any = None,
                 params: dict | None = None):
        """Perform a GET or POST and write body to filestream, with optional query parameters.

        Also computes the SHA256 checksum of downloaded content for comparison to externally
        provided checksum.

        Args:
            path: URL path component
            filestream: Binary writeable object.
            data: data to send as a POST method.
            params: optional query parameters.

        Returns:
            headers, hexdigest
        """
        self._connect()
        headers = []
        hasher = hashlib.sha256()
        method = "POST" if data else "GET"
        req_event = h11.Request(method=method,
                                target=encode_target(path=path, params=params),
                                headers=self._headers)
        assert self._conn is not None
        assert self._sock is not None
        msg = self._conn.send(req_event)
        assert msg is not None
        self._sock.sendall(msg)
        self._send_event(h11.EndOfMessage())
        while True:
            ev = self._next_event()
            evt = type(ev)
            if evt is h11.EndOfMessage:
                if self._conn.our_state == h11.DONE and self._conn.their_state == h11.DONE:
                    self._conn.start_next_cycle()
                elif self._conn.our_state == h11.MUST_CLOSE:
                    self.close()
                else:
                    raise HttpProtocolError(
                        f"our state: {self._conn.our_state}, their state: {self._conn.their_state}")
                break
            elif evt is h11.ConnectionClosed:
                self.close()
                break
            elif evt is h11.Response:
                if ev.status_code not in (200, 201, 304):
                    raise HttpProtocolError(
                        f'Bad HTTP response, code: {ev.status_code} {ev.reason.decode("ascii")}')
                headers = list(ev.headers)
            elif evt is h11.Data:
                filestream.write(ev.data)
                hasher.update(ev.data)
        return headers, hasher.hexdigest()


def decode_content(content_type: bytes, data: bytes) -> Any:
    content_value, params = _parse_header_with_params(content_type)
    if b"json" in content_value:
        return json.decode_bytes(data)
    elif b"text/html" in content_value:
        charset = params.get(b"charset", b"utf-8")
        return data.decode(charset.decode("ascii"))
    elif b"application/octet-stream" in content_value:
        return data
    else:
        return data  # TODO(keith) add decode callbacks.


def encode_content(content_type: str, data: Any) -> bytes:
    if isinstance(data, bytes):  # allow for pre-encoded content.
        return data
    if "json" in content_type:
        return json.encode_bytes(data)
    if "application/x-www-form-urlencoded" in content_type:
        return parse.urlencode(data).encode("utf-8")
    if "text/plain" in content_type:
        _, params = _parse_header_with_params(content_type.encode("ascii"))
        charset = params.get(b"charset", b"utf-8")
        return data.encode(charset.decode("ascii"))
    else:
        raise HttpProtocolError(f"Unhandled encode content-type: {content_type}.")


def encode_target(path: str | None = None,
                  fragment: str | None = None,
                  query: str | None = None,
                  params: dict | None = None):
    url = builder.URIBuilder()
    if path:
        url = url.add_path(path)
    if fragment:
        url = url.add_fragment(fragment)
    if query:
        url = url.add_query(query)
    if params:
        url = url.add_query_from(params)
    return url.finalize().unsplit()


def parse_url(urlstr):
    return rfc3986.urlparse(urlstr)


def _parse_header_with_params(text: bytes) -> tuple[bytes, dict]:
    parts = text.split(b";")
    value = parts.pop(0).strip()
    params = {}
    for part in map(bytes.strip, parts):
        n, v = part.split(b"=", 1)
        if v.startswith(b'"'):
            params[n] = v[1:-1]
        else:
            params[n] = v
    return value, params


if __name__ == "__main__":
    import sys
    urlarg = sys.argv[1] if len(sys.argv) > 1 else "https://powerdroid.net/"
    url = rfc3986.urlparse(urlarg)
    c = SimpleWebInterface(url.unsplit(), extra_headers=[("Accept", "*/*")])
    resp = c.get_request(str(url.path))
    print(resp.status)
    resp.raise_for_status()
    print(resp.headers)
    print(resp.body)
    c.close()
