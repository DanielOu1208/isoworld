"""Local SimpleHTTPRequestHandler with strict single-byte-range support for tile packs.

Run browser checks serially: python3 tools/serve_packed.py --directory site_packed --port 8767
Unpacked source can still use python3 -m http.server. No external dependencies.
"""
import argparse
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class RangeHandler(SimpleHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= 400:
            super().log_request(code, size)

    def send_head(self):
        self.remaining = None
        value = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        if value is None or not path.is_file():
            return super().send_head()
        size = path.stat().st_size
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
        start, end = 0, size - 1
        if m and (m[1] or m[2]):
            if not m[1]:
                start = max(0, size - int(m[2]))
            else:
                start = int(m[1])
                if m[2]:
                    end = min(end, int(m[2]))
        if not m or not (m[1] or m[2]) or start > end or start >= size or (not m[1] and int(m[2]) == 0):
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        f = path.open("rb")
        f.seek(start)
        self.remaining = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(self.remaining))
        self.end_headers()
        return f

    def copyfile(self, source, output):
        if self.remaining is None:
            return super().copyfile(source, output)
        remaining = self.remaining
        while remaining:
            chunk = source.read(min(65536, remaining))
            if not chunk:
                break
            output.write(chunk)
            remaining -= len(chunk)


if __name__ == "__main__":
    from functools import partial
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--directory", required=True)
    ap.add_argument("--port", type=int, default=8767)
    args = ap.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(RangeHandler, directory=args.directory)) as server:
        print(f"Serving {args.directory} with Range on http://127.0.0.1:{args.port}/", flush=True)
        server.serve_forever()
