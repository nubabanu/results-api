# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from results_api.snapshot import (
    DATA_DIR,
    DATA_FILES,
    InvalidCursorError,
    SnapshotError,
    SqlResults,
    decode_cursor,
    encode_cursor,
    verify_digests,
)


@pytest.fixture
def data_copy(tmp_path: Path) -> Path:
    target = tmp_path / "snapshot"
    shutil.copytree(DATA_DIR, target)
    return target


def rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="")


def reseal(directory: Path) -> None:
    """Record new digests, as someone would who edits the data on purpose."""
    manifest_path = directory / "snapshot.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sha256"] = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in DATA_FILES
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def test_bundled_snapshot_matches_its_digests() -> None:
    assert verify_digests(DATA_DIR)["revision"] == "3f4a85fa1106850802e84dfce2946a255f623fa1"


def test_a_changed_byte_stops_the_load(data_copy: Path) -> None:
    rewrite(data_copy / "summary.csv", "614", "615")
    with pytest.raises(SnapshotError, match=r"summary\.csv: SHA-256"):
        SqlResults.load(data_copy)


def test_counts_must_agree_with_the_published_summary(data_copy: Path) -> None:
    rewrite(data_copy / "summary.csv", "614", "615")
    reseal(data_copy)
    with pytest.raises(SnapshotError, match="does not match the counts"):
        SqlResults.load(data_copy)


def test_files_must_agree_with_each_other(data_copy: Path) -> None:
    rewrite(
        data_copy / "per_question.csv", "SELECT count(*) FROM singer,1,", "SELECT count(*) FROM singer,0,"
    )
    reseal(data_copy)
    with pytest.raises(SnapshotError, match="disagree"):
        SqlResults.load(data_copy)


def test_every_question_must_be_present(data_copy: Path) -> None:
    paired = data_copy / "paired.csv"
    lines = paired.read_text(encoding="utf-8").splitlines(keepends=True)
    paired.write_text("".join(lines[:-1]), encoding="utf-8", newline="")
    reseal(data_copy)
    with pytest.raises(SnapshotError, match="must hold questions"):
        SqlResults.load(data_copy)


@pytest.mark.parametrize("digests", ["[]", "{}", '{"paired.csv": "00"}'])
def test_a_manifest_must_cover_every_file(data_copy: Path, digests: str) -> None:
    (data_copy / "snapshot.json").write_text(f'{{"sha256": {digests}}}', encoding="utf-8")
    with pytest.raises(SnapshotError, match="must list the SHA-256"):
        SqlResults.load(data_copy)


def test_a_duplicated_answer_is_refused(data_copy: Path) -> None:
    per_question = data_copy / "per_question.csv"
    lines = per_question.read_text(encoding="utf-8").splitlines(keepends=True)
    per_question.write_text("".join([*lines, lines[1]]), encoding="utf-8", newline="")
    reseal(data_copy)
    with pytest.raises(SnapshotError, match="exactly one answer"):
        SqlResults.load(data_copy)


def test_cursor_round_trip() -> None:
    for key in [(0, 0), (1033, 3), (512, 2)]:
        assert decode_cursor(encode_cursor(key)) == key


@pytest.mark.parametrize("cursor", ["", "%%%%", "MS4y.Mw", "LTEuMA", "MTAzNC4w", "MS40", "MS4yLjM"])
def test_invalid_cursors(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor)
