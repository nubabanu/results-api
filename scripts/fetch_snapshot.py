# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Download the per-question results of sql-under-compression from Hugging Face.

The files are fetched at a fixed dataset revision, so a second run gives the same
bytes. Their SHA-256 digests go into snapshot.json, and the API refuses to start
when a bundled file no longer matches its digest.
"""

import hashlib
import json
import urllib.request
from pathlib import Path

DATASET = "ZuhalSicim/sql-under-compression"
# Revision of 29 November 2026. Moving to a newer one is a deliberate edit of this line.
REVISION = "3f4a85fa1106850802e84dfce2946a255f623fa1"
FILES = ("data/paired.csv", "data/per_question.csv", "data/summary.csv")
LICENSE = "CC-BY-SA-4.0"  # inherited from Spider, see the dataset card
# The three files are about 640 kB together; a much larger answer is not this dataset.
MAX_FILE_BYTES = 5_000_000
TIMEOUT_SECONDS = 30  # the download takes about a second; this only ends a hung connection
TARGET = Path(__file__).resolve().parents[1] / "src" / "results_api" / "data" / "sql-under-compression"


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
        body: bytes = response.read(MAX_FILE_BYTES + 1)
    if len(body) > MAX_FILE_BYTES:
        raise SystemExit(f"{url} is larger than {MAX_FILE_BYTES} bytes")
    return body


def main() -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    digests = {}
    for name in FILES:
        body = download(f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{name}")
        path = TARGET / Path(name).name
        path.write_bytes(body)
        digests[path.name] = hashlib.sha256(body).hexdigest()
    manifest = {
        "dataset": DATASET,
        "revision": REVISION,
        "source_url": f"https://huggingface.co/datasets/{DATASET}/tree/{REVISION}",
        "license": LICENSE,
        "sha256": digests,
    }
    text = json.dumps(manifest, indent=2) + "\n"
    (TARGET / "snapshot.json").write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(digests)} files of {DATASET}@{REVISION[:7]} to {TARGET}")


if __name__ == "__main__":
    main()
