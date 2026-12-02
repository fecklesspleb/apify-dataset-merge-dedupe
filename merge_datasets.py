#!/usr/bin/env python3
"""Merge Apify datasets and remove duplicates. Python standard library only.

Reads the items of one or more Apify datasets through the Apify API, merges them in the
order you list them, drops duplicates by the fields you choose, and writes JSONL or CSV
or appends the result to another Apify dataset. Apify datasets only: this does not read
CSV, Excel or Google Sheets.
"""
import argparse
import csv
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

__version__ = "0.1.0"
API = os.environ.get("APIFY_API_BASE", "https://api.apify.com/v2").rstrip("/")
PAGE = 1000          # items per request when reading
PUSH_CHUNK = 500     # most items per request when writing
MAX_BODY_BYTES = 4_000_000   # the dataset endpoint rejects request bodies over 5 MB


def _request(url, token, body=None, method=None, timeout=60):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def read_dataset(dataset_id, token, request=_request):
    """Yield every item of one Apify dataset, in dataset order. dataset_id may be the ID
    or username~dataset-name."""
    offset = 0
    while True:
        qs = urllib.parse.urlencode({"format": "json", "offset": offset, "limit": PAGE})
        raw = request(f"{API}/datasets/{urllib.parse.quote(dataset_id, safe='~')}/items?{qs}", token)
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError(f"dataset {dataset_id}: expected a JSON array of items")
        for it in items:
            yield it
        if len(items) < PAGE:
            return
        offset += len(items)


def get_path(item, dotted):
    """Value at a dotted path such as "seller.id", or (False, None) when it is missing."""
    cur = item
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def norm(v, normalize):
    if normalize and isinstance(v, str):
        return " ".join(v.split()).lower()
    return v


def dedupe_key(item, fields, normalize=False):
    """None means "never a duplicate": the item has none of the dedupe fields.
    No fields given means the whole item must be identical."""
    if not fields:
        return json.dumps(item, sort_keys=True, ensure_ascii=False)
    found, vals = False, []
    for f in fields:
        ok, v = get_path(item, f)
        found = found or ok
        vals.append(norm(v, normalize))
    if not found:
        return None
    return json.dumps(vals, sort_keys=True, ensure_ascii=False)


def merge(sources, fields, keep="first", normalize=False, dedupe=True, seen_before=None):
    """sources: list of (dataset_id, iterable of items).
    Returns (items, new_keys). seen_before is a set of keys from earlier runs; items whose
    key is in it are skipped (the only-new mode)."""
    seen_before = seen_before or set()
    out, index, new_keys = [], {}, set()
    for ds_id, items in sources:
        for it in items:
            key = dedupe_key(it, fields, normalize)
            if key is not None and key in seen_before:
                continue
            if dedupe and key is not None and key in index:
                if keep == "last":
                    out[index[key]] = (ds_id, it)
                continue
            if key is not None:
                index[key] = len(out)
                new_keys.add(key)
            out.append((ds_id, it))
    return out, new_keys


def write_jsonl(rows, fh):
    for it in rows:
        fh.write(json.dumps(it, ensure_ascii=False) + "\n")


def write_csv(rows, fh):
    cols = []
    for it in rows:
        for k in it:
            if k not in cols:
                cols.append(k)
    w = csv.writer(fh)
    w.writerow(cols)
    for it in rows:
        w.writerow([json.dumps(it[c], ensure_ascii=False) if isinstance(it.get(c), (dict, list)) else it.get(c, "") for c in cols])


def chunks(rows, max_items=PUSH_CHUNK, max_bytes=MAX_BODY_BYTES):
    """Split rows into POST bodies of at most max_items items and about max_bytes of JSON
    (the dataset endpoint rejects bodies over 5 MB)."""
    cur, size = [], 2
    for it in rows:
        n = len(json.dumps(it, ensure_ascii=False).encode("utf-8")) + 1
        if cur and (len(cur) >= max_items or size + n > max_bytes):
            yield cur
            cur, size = [], 2
        cur.append(it)
        size += n
    if cur:
        yield cur


def push(rows, dataset_id, token, request=_request):
    for body in chunks(rows):
        request(f"{API}/datasets/{urllib.parse.quote(dataset_id, safe='~')}/items", token,
                body=body, method="POST")


def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return set(json.load(fh))
    except FileNotFoundError:
        return set()


def main(argv=None, request=_request):
    p = argparse.ArgumentParser(description="Merge Apify datasets and remove duplicates.")
    p.add_argument("datasets", nargs="+", help="dataset IDs (or username~name), merged in this order")
    p.add_argument("--dedupe-fields", default="", help="comma separated; dotted paths allowed (seller.id). Empty = whole item")
    p.add_argument("--no-dedupe", action="store_true", help="plain merge, keep every copy")
    p.add_argument("--keep", choices=["first", "last"], default="first")
    p.add_argument("--normalize", action="store_true", help="ignore case and extra spaces when comparing string values")
    p.add_argument("--add-source", action="store_true", help="add _sourceDatasetId to every item")
    p.add_argument("--only-new", metavar="STATE_FILE", help="skip items whose key is in this JSON file, then add this run's keys to it")
    p.add_argument("--out", help="write .jsonl or .csv (default: JSONL on stdout)")
    p.add_argument("--push-to", metavar="DATASET_ID", help="append the result to this Apify dataset")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)

    token = os.environ.get("APIFY_TOKEN")
    if not token:
        print("Set APIFY_TOKEN (Apify Console > Settings > API & Integrations).", file=sys.stderr)
        return 2
    fields = [f.strip() for f in a.dedupe_fields.split(",") if f.strip()]
    seen = load_state(a.only_new) if a.only_new else set()
    try:
        sources = [(d, list(read_dataset(d, token, request))) for d in a.datasets]
    except (urllib.error.URLError, ValueError) as e:
        print(f"read failed: {e}", file=sys.stderr)
        return 1
    total = sum(len(i) for _, i in sources)
    pairs, new_keys = merge(sources, fields, a.keep, a.normalize, not a.no_dedupe, seen)
    rows = []
    for ds_id, it in pairs:
        rows.append({**it, "_sourceDatasetId": ds_id} if a.add_source else it)

    if a.push_to:
        try:
            push(rows, a.push_to, token, request)
        except urllib.error.URLError as e:
            print(f"push failed: {e}", file=sys.stderr)
            return 1
    if a.out and a.out.lower().endswith(".csv"):
        with open(a.out, "w", newline="", encoding="utf-8") as fh:
            write_csv(rows, fh)
    elif a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            write_jsonl(rows, fh)
    elif not a.push_to:
        write_jsonl(rows, sys.stdout)
    if a.only_new:
        with open(a.only_new, "w", encoding="utf-8") as fh:
            json.dump(sorted(seen | new_keys), fh)
    print(json.dumps({"read": total, "written": len(rows), "removed": total - len(rows)}), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
