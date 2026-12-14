# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#     http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Unit tests for the http protocol module.
"""

import pytest

from devtest.protocols import http


class TestSimpleWebInterface:

    def test_get(self, webserver):
        client = http.SimpleWebInterface(webserver.base_url)
        resp = client.get_request("/ping")
        resp.raise_for_status()
        assert resp.status == 200

    def test_head(self, webserver):
        client = http.SimpleWebInterface(webserver.base_url)
        resp = client.head_request("/ping")
        resp.raise_for_status()
        assert resp.status == 200
        assert not bool(resp.body)

    def test_post(self, webserver):
        client = http.SimpleWebInterface(webserver.base_url)
        resp = client.post_request("/json", {"akey": "avalue"}, content_type="application/json")
        resp.raise_for_status()
        assert isinstance(resp.body, dict)
        assert resp.body["method"] == "POST"
        assert resp.body["body"] == '{"akey": "avalue"}'

    def test_raises(self, webserver):
        client = http.SimpleWebInterface(webserver.base_url)
        with pytest.raises(http.HttpResponseError) as exc_info:
            resp = client.get_request("/status/404")
            resp.raise_for_status()
        exc = exc_info.value
        assert isinstance(exc.code, int)
        assert exc.code == 404
        assert isinstance(exc.reason, str)

    def test_request_timeout(self, webserver):
        client = http.SimpleWebInterface(webserver.base_url)
        with pytest.raises(TimeoutError):
            client.get_request("/delay/20")
