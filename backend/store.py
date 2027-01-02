"""Where published files live: a local folder, or a Google Cloud Storage bucket ("gs://name"). Standard library only."""
import json, os, tempfile, urllib.error, urllib.parse, urllib.request

TYPES = {".json": "application/json", ".jsonl": "application/x-ndjson"}


class Folder:
    def __init__(self, root):
        self.root = root

    def get(self, path):
        try:
            with open(os.path.join(self.root, path), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def list(self, prefix):
        """Paths of the files in a folder ("archive/x/") and below."""
        top = os.path.join(self.root, prefix)
        return sorted(os.path.relpath(os.path.join(d, f), self.root) for d, _, fs in os.walk(top) for f in fs if f.endswith((".json", ".jsonl", ".json.gz")))

    def put(self, path, data, max_age=300):
        p = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p) or ".")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)              # readers see the old file or the new one, never half


class Bucket:
    API = os.environ.get("GCS_ENDPOINT", "https://storage.googleapis.com")
    TOKEN = os.environ.get("GCE_TOKEN_URL", "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token")

    def __init__(self, name):
        self.name = name
        self.token = None

    def _call(self, req, retry=True):
        if self.token is None:
            r = urllib.request.Request(self.TOKEN, headers={"Metadata-Flavor": "Google"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=10) as f:
                self.token = json.load(f)["access_token"]
        req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=60) as f:
                return f.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 429, 500, 502, 503) and retry:
                self.token = None
                return self._call(req, False)
            raise

    def get(self, path):
        q = urllib.parse.quote(path, safe="")
        try:
            return self._call(urllib.request.Request(f"{self.API}/storage/v1/b/{self.name}/o/{q}?alt=media"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise                       # never mistake an outage for "no file": a log would be overwritten

    def list(self, prefix):
        out, page = [], ""
        while True:
            q = urllib.parse.urlencode({"prefix": prefix, "fields": "items/name,nextPageToken", **({"pageToken": page} if page else {})})
            got = json.loads(self._call(urllib.request.Request(f"{self.API}/storage/v1/b/{self.name}/o?{q}")))
            out += [o["name"] for o in got.get("items", [])]
            page = got.get("nextPageToken")
            if not page:
                return out

    def put(self, path, data, max_age=300):
        kind = TYPES.get(os.path.splitext(path)[1], "application/octet-stream")
        meta = json.dumps({"name": path, "contentType": kind, "cacheControl": f"public, max-age={max_age}"}).encode()
        b = b"tide-backend-part"
        while b in data:
            b += b"-"
        body = b"\r\n".join([b"--" + b, b"Content-Type: application/json", b"", meta, b"--" + b,
                             b"Content-Type: " + kind.encode(), b"", data, b"--" + b + b"--", b""])
        self._call(urllib.request.Request(f"{self.API}/upload/storage/v1/b/{self.name}/o?uploadType=multipart", body,
                                          {"Content-Type": "multipart/related; boundary=" + b.decode()}, method="POST"))


def open_store(where):
    return Bucket(where[5:].strip("/")) if where.startswith("gs://") else Folder(where)
