# apify-dataset-merge-dedupe

**Merge Apify datasets and remove duplicates with Python.** One file, standard library only, no packages to install. It reads the items of the Apify datasets you list, merges them in that order, drops duplicates by the fields you choose, and writes JSONL or CSV, or appends the result to another Apify dataset.

Apify datasets only. It does not read CSV, Excel or Google Sheets files.

Typical jobs: combine the output of several runs of the same Actor, deduplicate by URL or another key, or write only the items you have not seen on an earlier run.

- Python 3.9 or newer, standard library only.
- Reads and writes through the Apify API (`GET` and `POST /v2/datasets/{id}/items`) with your API token. Reading is paged, writing is chunked below the 5 MB request limit.
- MIT licensed.

## Quick start

```bash
export APIFY_TOKEN=...   # Apify Console > Settings > API & Integrations

# merge two datasets in order, drop repeats of the same url, write JSONL
python3 merge_datasets.py DATASET_ID_1 DATASET_ID_2 --dedupe-fields url --out merged.jsonl

# the same, as CSV (nested values are written as JSON text)
python3 merge_datasets.py DATASET_ID_1 DATASET_ID_2 --dedupe-fields url --out merged.csv

# dotted paths reach nested fields; several fields must all match
python3 merge_datasets.py A B --dedupe-fields seller.id,sku --keep last --normalize

# append the result to another dataset instead of a file
python3 merge_datasets.py A B --dedupe-fields url --push-to TARGET_DATASET_ID
```

A dataset can be given as its ID or as `username~dataset-name`.

## Only the new items across runs

```bash
python3 merge_datasets.py A --dedupe-fields url --only-new state.json --out new_items.jsonl
```

`state.json` holds the keys already seen. Items whose key is in it are skipped, and this run's keys are added to it afterwards. Keep the file between runs (for example commit it from a scheduled job). Use the same `--dedupe-fields` every time, because the key depends on them.

## Rules for duplicates

- `--dedupe-fields a,b.c`: items with the same values in all of these fields are duplicates. Dotted paths reach nested fields.
- No fields given: the whole item must be identical.
- An item that has none of the dedupe fields is never treated as a duplicate.
- `--keep first` (default) keeps the first copy in merged order (datasets in the order listed, items in dataset order). `--keep last` keeps the last copy but leaves it in the position of the first.
- `--normalize` ignores case and extra spaces when comparing strings. The output values are not changed.
- `--no-dedupe` is a plain merge.
- `--add-source` adds `_sourceDatasetId` to every item.

## Options

| Flag | Meaning |
|---|---|
| `DATASETS...` | One or more dataset IDs or `username~name`, merged in this order |
| `--dedupe-fields` | Comma separated, dotted paths allowed |
| `--keep first\|last` | Which copy survives, default `first` |
| `--normalize` | Case and whitespace-insensitive comparison of strings |
| `--no-dedupe` | Keep every copy |
| `--add-source` | Add `_sourceDatasetId` |
| `--only-new STATE_FILE` | Skip keys seen in earlier runs, then update the file |
| `--out FILE` | `.jsonl` or `.csv`; with no `--out` and no `--push-to`, JSONL goes to stdout |
| `--push-to ID` | Append the result to this Apify dataset |

A one-line JSON summary (`read`, `written`, `removed`) is printed to stderr. Exit code 2 means `APIFY_TOKEN` is missing, 1 means an API request failed.

## Limits

- Everything is read into memory before it is merged, so it suits datasets that fit in your RAM.
- It does not filter items or rename fields.
- Pushing to a dataset is not atomic. If a request fails partway, the earlier chunks are already in the target dataset.
- Hidden fields (names starting with `#`) are returned by the API as stored and are kept.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The 14 tests are offline. They run against a local `ThreadingHTTPServer` that imitates the two dataset endpoints, and cover paging, the bearer header, keep first and last, nested fields, items without the key, normalizing, the state file, JSONL and CSV output, chunked pushes and the missing-token exit.

## Hosted version on Apify

Disclosure: I (fecklesspleb) built and sell usage of the Apify Actor [Merge Datasets and Deduplicate (Limited Permissions)](https://apify.com/fecklesspleb/dataset-merge-dedupe). It runs inside Apify, so you pick the datasets in a picker and it works under limited permissions. It also filters items, keeps or renames fields, and keeps its own "only new items" state between runs. Price: $0.25 per 1,000 output items, plus a small start fee and $0.0015 per 1,000 input items read. This script is separate and free.

## License and disclaimers

MIT. See [LICENSE](LICENSE). Not affiliated with Apify beyond using its public API. Author: fecklesspleb.
