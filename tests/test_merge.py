import csv
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import merge_datasets as m  # noqa: E402

DATA = {
    "dsA": [{"url": "https://a.test/1", "title": "One", "seller": {"id": 7}},
            {"url": "https://a.test/2", "title": "Two"}],
    "dsB": [{"url": "https://a.test/2", "title": "Two (newer)"},
            {"url": "https://a.test/3", "title": "Three"},
            {"title": "no url 1"}, {"title": "no url 1"}],
    "big": [{"n": i} for i in range(2300)],
}
PUSHED = {}
AUTH = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        AUTH.append(self.headers.get("Authorization"))
        path, _, qs = self.path.partition("?")
        ds = path.split("/")[3]
        q = dict(x.split("=") for x in qs.split("&"))
        items = DATA[ds][int(q["offset"]):int(q["offset"]) + int(q["limit"])]
        body = json.dumps(items).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers["Content-Length"])
        PUSHED.setdefault(self.path.split("/")[3], []).append(json.loads(self.rfile.read(n)))
        self.send_response(201)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        m.API = f"http://127.0.0.1:{cls.srv.server_port}/v2"
        os.environ["APIFY_TOKEN"] = "test-token"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()


class Pure(unittest.TestCase):
    def test_dotted_and_missing(self):
        self.assertEqual(m.get_path({"a": {"b": 1}}, "a.b"), (True, 1))
        self.assertEqual(m.get_path({"a": 1}, "a.b"), (False, None))

    def test_no_fields_means_whole_item(self):
        self.assertEqual(m.dedupe_key({"a": 1, "b": 2}, []), m.dedupe_key({"b": 2, "a": 1}, []))
        self.assertNotEqual(m.dedupe_key({"a": 1}, []), m.dedupe_key({"a": 2}, []))

    def test_item_without_fields_is_never_duplicate(self):
        self.assertIsNone(m.dedupe_key({"x": 1}, ["url"]))

    def test_normalize(self):
        self.assertEqual(m.dedupe_key({"t": "  Foo  Bar"}, ["t"], True), m.dedupe_key({"t": "foo bar"}, ["t"], True))
        self.assertNotEqual(m.dedupe_key({"t": "Foo"}, ["t"], False), m.dedupe_key({"t": "foo"}, ["t"], False))

    def test_keep_first_last_and_order(self):
        src = [("A", [{"u": 1, "v": "a"}, {"u": 2, "v": "a"}]), ("B", [{"u": 1, "v": "b"}, {"u": 3, "v": "b"}])]
        first, _ = m.merge(src, ["u"], "first")
        self.assertEqual([i["v"] for _, i in first], ["a", "a", "b"])
        last, _ = m.merge(src, ["u"], "last")
        self.assertEqual([(i["u"], i["v"]) for _, i in last], [(1, "b"), (2, "a"), (3, "b")])

    def test_plain_merge(self):
        src = [("A", [{"u": 1}]), ("B", [{"u": 1}])]
        out, _ = m.merge(src, ["u"], dedupe=False)
        self.assertEqual(len(out), 2)

    def test_seen_before(self):
        src = [("A", [{"u": 1}, {"u": 2}])]
        _, keys = m.merge(src, ["u"])
        out, _ = m.merge(src, ["u"], seen_before=keys)
        self.assertEqual(out, [])


class Api(Base):
    def run_cli(self, *argv):
        err, old = io.StringIO(), sys.stderr
        sys.stderr = err
        try:
            return m.main(list(argv)), err.getvalue()
        finally:
            sys.stderr = old

    def test_reads_all_pages_with_bearer_header(self):
        items = list(m.read_dataset("big", "test-token"))
        self.assertEqual(len(items), 2300)
        self.assertEqual(items[-1], {"n": 2299})
        self.assertIn("Bearer test-token", AUTH)

    def test_cli_jsonl_and_csv(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.jsonl")
            rc, err = self.run_cli("dsA", "dsB", "--dedupe-fields", "url", "--out", out, "--add-source")
            self.assertEqual(rc, 0)
            rows = [json.loads(x) for x in open(out, encoding="utf-8")]
            self.assertEqual(len(rows), 5)  # 2 + 1 new url + 2 items with no url (never duplicates)
            self.assertEqual(rows[1]["_sourceDatasetId"], "dsA")
            self.assertEqual(json.loads(err.strip().splitlines()[-1]), {"read": 6, "written": 5, "removed": 1})
            csv_out = os.path.join(d, "o.csv")
            self.run_cli("dsA", "dsB", "--dedupe-fields", "url", "--out", csv_out)
            r = list(csv.DictReader(open(csv_out, encoding="utf-8")))
            self.assertEqual(r[0]["seller"], '{"id": 7}')

    def test_keep_last_via_cli(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.jsonl")
            self.run_cli("dsA", "dsB", "--dedupe-fields", "url", "--keep", "last", "--out", out)
            titles = [json.loads(x).get("title") for x in open(out, encoding="utf-8")]
            self.assertIn("Two (newer)", titles)
            self.assertNotIn("Two", titles)

    def test_only_new_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            st, out = os.path.join(d, "s.json"), os.path.join(d, "o.jsonl")
            self.run_cli("dsA", "--dedupe-fields", "url", "--only-new", st, "--out", out)
            self.assertEqual(len(open(out, encoding="utf-8").readlines()), 2)
            self.run_cli("dsA", "dsB", "--dedupe-fields", "url", "--only-new", st, "--out", out)
            titles = [json.loads(x).get("title") for x in open(out, encoding="utf-8")]
            self.assertEqual(titles, ["Three", "no url 1", "no url 1"])

    def test_push_in_chunks(self):
        PUSHED.clear()
        rc, _ = self.run_cli("big", "--push-to", "target", "--no-dedupe")
        self.assertEqual(rc, 0)
        self.assertEqual([len(c) for c in PUSHED["target"]], [500] * 4 + [300])

    def test_chunks_respect_byte_limit(self):
        rows = [{"s": "x" * 1000} for _ in range(10)]
        parts = list(m.chunks(rows, max_items=500, max_bytes=3500))
        self.assertEqual([len(c) for c in parts], [3, 3, 3, 1])
        self.assertEqual(sum(parts, []), rows)

    def test_missing_token(self):
        tok = os.environ.pop("APIFY_TOKEN")
        try:
            rc, err = self.run_cli("dsA")
            self.assertEqual(rc, 2)
            self.assertIn("APIFY_TOKEN", err)
        finally:
            os.environ["APIFY_TOKEN"] = tok


if __name__ == "__main__":
    unittest.main()
