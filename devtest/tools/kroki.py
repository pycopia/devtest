# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#     http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Function to convert an image description to a graphic using the kroki figure server.
"""

import sys
import os

from docopt import docopt

from devtest.protocols import http

_MIME_MAP = {
    "svg": "image/svg+xml",
    "png": "image/png",
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}


def fetch_image(server: str,
                generator: str,
                sourcefile: str,
                outputfile: str,
                outputformat: str | None = None,
                options: dict | None = None):
    if outputformat is None:
        _, outputformat = os.path.splitext(outputfile)
        outputformat = outputformat.removeprefix(".")
    accept = _MIME_MAP.get(outputformat)
    if accept is None:
        raise ValueError(f"Unsupported format type: {outputformat}")
    with open(sourcefile, "r") as fo:
        source = fo.read()
    headers = [("Accept", f"{accept},application/json;q=0.9")]
    if options:
        for key, value in options.items():
            headers.append((f"Kroki-Diagram-Options-{key}", str(value)))
    with http.SimpleWebInterface(server, extra_headers=headers) as client:
        resp = client.post_request(f"/{generator}",
                                   data=source,
                                   content_type="text/plain; charset=utf-8")
    resp.raise_for_status()
    with open(outputfile, "wb") as fo:
        fo.write(resp.body)


def main(argv):
    """Get a diagram from a diagram description using Kroki server.

    Usage:
        kroki [options] <generator> <source> <output> [--option=<option>...]

    Options:
        -h --help               Show this help message.
        --saveerror             Save any error response to a file (kroki_error.png)
        --server=<server>       The server to use. [default: http://localhost:8000]
        --format=<format>       The format to output.
        --option=<option>...    Option, as key:value, to send to generator.
                                May be used more than once.
    """
    arguments = docopt(main.__doc__, argv=argv[1:])
    if arguments["--option"]:
        options = {}
        for opt in arguments["--option"]:
            key, _, val = opt.partition(":")
            options[key] = val
    else:
        options = None
    try:
        fetch_image(arguments["--server"],
                    arguments["<generator>"],
                    arguments["<source>"],
                    arguments["<output>"],
                    arguments["--format"],
                    options=options)
    except http.HttpResponseError as err:
        content_type = err.get_header(b"content-type")
        print("ERROR: Failed to create image:", err, file=sys.stderr)
        if b"image" in content_type:
            if arguments["--saveerror"]:
                _, ext = content_type.split(b"/")
                with open(b"kroki_error.%s" % ext, "wb") as fo:
                    fo.write(err.body)
                print(f"Error saved to kroki_error.{ext.decode('ascii')}", file=sys.stderr)
        else:
            content = http.decode_content(content_type, err.body)
            print(content, file=sys.stderr)
        return 1
    return 0


def entry_point():
    return main(sys.argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
