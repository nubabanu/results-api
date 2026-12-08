# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""The bundled snapshot of the Hugging Face dataset ZuhalSicim/sql-under-compression.

Loading fails closed: a file whose SHA-256 differs from snapshot.json, a missing
answer, or a published count that the per-question rows do not reproduce stops the
app at startup instead of serving numbers nobody can check.
"""

import base64
import binascii
import csv
import hashlib
import json
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Self

from results_api.models import Answer, AnswerPage, Outcome, Precision, PrecisionResult, Summary
from results_api.power import Change, PairedCounts, sign_test_p

DATA_DIR = Path(__file__).parent / "data" / "sql-under-compression"
DATA_FILES = frozenset({"paired.csv", "per_question.csv", "summary.csv"})
SPIDER_DEV_QUESTIONS = 1034  # size of the Spider development set; checked on load
BASELINE = Precision.F16
CANDIDATE = Precision.Q4_K_M  # the 4-bit file whose loss the power endpoint looks for
RANK = {precision: rank for rank, precision in enumerate(Precision)}
type Key = tuple[int, int]  # (question index, precision rank): the order of all answers


class SnapshotError(Exception):
    """The bundled data is not the published snapshot."""


class InvalidCursorError(ValueError):
    """A cursor this API did not issue."""


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def verify_digests(directory: Path) -> dict[str, str]:
    manifest: dict[str, object] = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
    digests = manifest["sha256"]
    if not isinstance(digests, dict) or digests.keys() != DATA_FILES:
        raise SnapshotError(f"snapshot.json must list the SHA-256 of {sorted(DATA_FILES)}")
    for name, expected in digests.items():
        actual = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        if actual != expected:
            raise SnapshotError(f"{name}: SHA-256 {actual} does not match snapshot.json")
    return {key: str(value) for key, value in manifest.items() if key != "sha256"}


def read_paired(directory: Path) -> list[dict[Precision, bool]]:
    rows = read_rows(directory / "paired.csv")
    if [int(row["index"]) for row in rows] != list(range(SPIDER_DEV_QUESTIONS)):
        raise SnapshotError(f"paired.csv must hold questions 0 to {SPIDER_DEV_QUESTIONS - 1} in order")
    return [{precision: row[f"correct_{precision}"] == "1" for precision in Precision} for row in rows]


def read_answers(directory: Path, paired: list[dict[Precision, bool]]) -> tuple[Answer, ...]:
    answers = []
    for row in read_rows(directory / "per_question.csv"):
        index, precision = int(row["index"]), Precision(row["precision"])
        answer = Answer(
            index=index,
            db_id=row["db_id"],
            precision=precision,
            correct=row["correct"] == "1",
            correct_baseline=paired[index][BASELINE],
            predicted_sql=row["predicted_sql"],
            generated_tokens=int(row["generated_tokens"]),
            seconds=float(row["seconds"]),
            finish_reason=row["finish_reason"],
        )
        if answer.correct != paired[index][precision]:
            raise SnapshotError(f"question {index} at {precision}: per_question.csv and paired.csv disagree")
        answers.append(answer)
    answers.sort(key=key_of)
    expected = [(index, rank) for index in range(SPIDER_DEV_QUESTIONS) for rank in range(len(Precision))]
    if [key_of(answer) for answer in answers] != expected:
        raise SnapshotError("per_question.csv must hold exactly one answer per question and precision")
    return tuple(answers)


def summarise(paired: list[dict[Precision, bool]], published: list[dict[str, str]]) -> list[PrecisionResult]:
    results = []
    for precision in Precision:
        changes = changes_against_baseline(paired, precision)
        counts = PairedCounts.of(changes)
        correct = sum(row[precision] for row in paired)
        results.append(
            PrecisionResult(
                precision=precision,
                correct=correct,
                accuracy_percent=round(correct / len(paired) * 100, 1),
                lost=counts.lost,
                gained=counts.gained,
                sign_test_p=None if precision is BASELINE else sign_test_p(counts.lost, counts.gained),
            )
        )
    recomputed = {
        (str(r.precision), str(r.correct), str(r.accuracy_percent), str(r.lost), str(r.gained))
        for r in results
    }
    stated = {
        (row["precision"], row["correct"], row["accuracy_percent"], row["lost_vs_f16"], row["gained_vs_f16"])
        for row in published
    }
    if recomputed != stated:
        raise SnapshotError("summary.csv does not match the counts in paired.csv")
    return results


def changes_against_baseline(paired: list[dict[Precision, bool]], precision: Precision) -> list[Change]:
    changes = []
    for row in paired:
        if row[BASELINE] == row[precision]:
            changes.append(Change.SAME)
        else:
            changes.append(Change.LOST if row[BASELINE] else Change.GAINED)
    return changes


def key_of(answer: Answer) -> Key:
    return (answer.index, RANK[answer.precision])


def encode_cursor(key: Key) -> str:
    # Opaque to clients, so the format can change without breaking them.
    return base64.urlsafe_b64encode(f"{key[0]}.{key[1]}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> Key:
    try:
        text = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("ascii")
        index, rank = (int(part) for part in text.split("."))
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise InvalidCursorError("not a cursor from this API") from error
    if not (0 <= index < SPIDER_DEV_QUESTIONS and 0 <= rank < len(Precision)):
        raise InvalidCursorError("not a cursor from this API")
    return index, rank


def matches(answer: Answer, outcome: Outcome) -> bool:
    match outcome:
        case Outcome.CORRECT:
            return answer.correct
        case Outcome.WRONG:
            return not answer.correct
        case Outcome.LOST:
            return answer.correct_baseline and not answer.correct
        case Outcome.GAINED:
            return not answer.correct_baseline and answer.correct


@dataclass(frozen=True, slots=True)
class SqlResults:
    summary: Summary
    answers: tuple[Answer, ...]  # sorted by Key
    keys: tuple[Key, ...]
    candidate_changes: tuple[Change, ...]  # per question, CANDIDATE against BASELINE

    @classmethod
    def load(cls, directory: Path = DATA_DIR) -> Self:
        manifest = verify_digests(directory)
        paired = read_paired(directory)
        answers = read_answers(directory, paired)
        summary = Summary(
            dataset=manifest["dataset"],
            revision=manifest["revision"],
            source_url=manifest["source_url"],
            license=manifest["license"],
            questions=len(paired),
            baseline=BASELINE,
            precisions=tuple(summarise(paired, read_rows(directory / "summary.csv"))),
        )
        return cls(
            summary=summary,
            answers=answers,
            keys=tuple(key_of(answer) for answer in answers),
            candidate_changes=tuple(changes_against_baseline(paired, CANDIDATE)),
        )

    def page(
        self, precision: Precision | None, outcome: Outcome | None, limit: int, cursor: str | None
    ) -> AnswerPage:
        """Answers in (question, precision) order after the cursor; raises InvalidCursorError."""
        start = bisect_right(self.keys, decode_cursor(cursor)) if cursor else 0
        selected = self._filtered(start, precision, outcome)
        items = list(islice(selected, limit))
        has_more = next(selected, None) is not None
        return AnswerPage(
            items=tuple(items), next_cursor=encode_cursor(key_of(items[-1])) if has_more else None
        )

    def _filtered(self, start: int, precision: Precision | None, outcome: Outcome | None) -> Iterator[Answer]:
        for position in range(start, len(self.answers)):
            answer = self.answers[position]
            if (precision is None or answer.precision is precision) and (
                outcome is None or matches(answer, outcome)
            ):
                yield answer
