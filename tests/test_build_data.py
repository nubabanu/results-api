# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

import build_data
from build_data import TraceError


@pytest.fixture
def repos(tmp_path: Path) -> Path:
    """One repository, demo, with a committed result file and an uncommitted edit."""
    repository = tmp_path / "demo"
    (repository / "results").mkdir(parents=True)
    result = {"runs": [{"correct": 614, "questions": 1034}, {"correct": 647}], "label": "q4", "a/b": 1}
    (repository / "results" / "run.json").write_text(json.dumps(result), encoding="utf-8")

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repository), *args], check=True, capture_output=True)

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "results")
    (repository / "results" / "run.json").write_text("{}", encoding="utf-8")
    return tmp_path


def commit_of(repos: Path) -> str:
    return build_data.git(repos / "demo", "rev-parse", "HEAD").decode().strip()


def project(repos: Path, **changes: Any) -> dict[str, Any]:
    spec = {
        "slug": "demo",
        "title": "Demo",
        "repo": "demo",
        "commit": commit_of(repos),
        "proof": "results",
        "headline": "{loss} points lower on {questions} questions.",
        "headline_figure": "loss",
        "inputs": {
            "q4": "results/run.json#/runs/0/correct",
            "f16": "results/run.json#/runs/1/correct",
            "n": "results/run.json#/runs/0/questions",
        },
        "figures": [
            {
                "name": "loss",
                "expression": "(f16 - q4) / n * 100",
                "decimals": 1,
                "expected": 3.2,
                "unit": "points",
            },
            {"name": "questions", "expression": "n", "decimals": 0, "expected": 1034, "unit": "questions"},
        ],
    }
    return spec | changes


def test_builds_from_the_committed_file_not_the_working_tree(repos: Path) -> None:
    [built] = build_data.build({"projects": [project(repos)]}, repos)["projects"]
    commit = commit_of(repos)
    assert built["headline"] == "3.2 points lower on 1,034 questions."
    assert (built["value"], built["unit"]) == (3.2, "points")
    assert built["proof_url"] == f"https://github.com/zuhalsicim/demo/tree/{commit}/results"
    loss = built["figures"][0]
    assert [item["name"] for item in loss["inputs"]] == ["f16", "n", "q4"]
    assert loss["inputs"][0]["url"] == f"https://github.com/zuhalsicim/demo/blob/{commit}/results/run.json"
    assert len(loss["inputs"][0]["file_sha256"]) == 64


def test_a_file_proof_links_to_the_blob(repos: Path) -> None:
    [built] = build_data.build({"projects": [project(repos, proof="results/run.json")]}, repos)["projects"]
    assert "/blob/" in built["proof_url"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"inputs": {"q4": "results/run.json#/runs/9/correct"}}, "no value at"),
        ({"inputs": {"q4": "results/run.json#/label"}}, "not a number"),
        ({"inputs": {"q4": "results/missing.json#/x"}}, "git show"),
        ({"headline": "{loss} points lower on 1034 questions."}, "'1034'"),
        ({"headline": "{loss} points lower."}, "not in the headline"),
        ({"headline": "{loss} on {questions} of {total}."}, "unknown figures"),
        ({"commit": "0" * 40}, "git show"),
    ],
)
def test_untraceable_numbers_stop_the_build(repos: Path, changes: dict[str, Any], message: str) -> None:
    spec = project(repos)
    for key, value in changes.items():
        spec[key] = spec[key] | value if isinstance(value, dict) else value
    with pytest.raises(TraceError, match=message):
        build_data.build({"projects": [spec]}, repos)


def test_a_figure_that_differs_from_the_published_value_stops_the_build(repos: Path) -> None:
    spec = project(repos)
    spec["figures"][0]["expected"] = 3.3
    with pytest.raises(TraceError, match=re.escape("the source gives 3.2, the published value is 3.3")):
        build_data.build({"projects": [spec]}, repos)


def test_unused_and_undeclared_inputs_stop_the_build(repos: Path) -> None:
    spec = project(repos)
    spec["inputs"]["spare"] = "results/run.json#/runs/1/correct"
    with pytest.raises(TraceError, match="not used"):
        build_data.build({"projects": [spec]}, repos)
    spec = project(repos)
    spec["figures"][1]["expression"] = "total"
    with pytest.raises(TraceError, match="undeclared"):
        build_data.build({"projects": [spec]}, repos)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [("1 + 2 * 3", 7.0), ("(a - b) / 4", 0.5), ("-a * 100", -300.0), ("a / b * 100", 300.0)],
)
def test_evaluate(expression: str, expected: float) -> None:
    assert build_data.evaluate(expression, {"a": 3.0, "b": 1.0}) == expected


@pytest.mark.parametrize(
    "expression", ["__import__('os')", "a ** 2", "a if b else 0", "True + a", "'x'", "a +", "a / 0", "c"]
)
def test_evaluate_refuses_everything_but_arithmetic(expression: str) -> None:
    with pytest.raises(TraceError):
        build_data.evaluate(expression, {"a": 3.0, "b": 1.0})


def test_names_in_rejects_broken_expressions() -> None:
    assert build_data.names_in("(a - b) * 2") == {"a", "b"}
    with pytest.raises(TraceError):
        build_data.names_in("a +")


def test_json_pointer_escapes() -> None:
    document = {"a/b": {"m~n": [10, 20]}}
    assert build_data.resolve_pointer(document, "/a~1b/m~0n/1") == 20
    assert build_data.resolve_pointer(document, "") == document
    with pytest.raises(TraceError, match="must start"):
        build_data.resolve_pointer(document, "a")


def test_literal_numbers_in_text() -> None:
    allowed = "4-bit q4_k_m, float32, e5-small, recall@5 and Qwen2.5-Coder-1.5B at f16"
    assert not build_data.LITERAL_NUMBER.search(allowed)
    for text in ["got 252 through", "a 1,034-question run", "8.0 %", "(95 % CI)"]:
        assert build_data.LITERAL_NUMBER.search(text), text


def run_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spec: dict[str, Any], *args: str) -> Path:
    spec_file = tmp_path / "projects.toml"
    spec_file.write_text(toml_of(spec), encoding="utf-8")
    output = tmp_path / "out" / "projects.json"
    output.parent.mkdir(exist_ok=True)
    monkeypatch.setattr(build_data, "ROOT", tmp_path)
    monkeypatch.setattr(build_data, "SPEC", spec_file)
    monkeypatch.setattr(build_data, "OUTPUT", output)
    monkeypatch.setattr("sys.argv", ["build_data.py", *args])
    build_data.main()
    return output


def toml_of(spec: dict[str, Any]) -> str:
    # The test spec is flat enough to write by hand; the standard library only reads TOML.
    project = spec["projects"][0]
    lines = ["[[projects]]"]
    lines += [f"{key} = {json.dumps(project[key])}" for key in project if key not in {"inputs", "figures"}]
    lines += [
        "[projects.inputs]",
        *(f"{key} = {json.dumps(value)}" for key, value in project["inputs"].items()),
    ]
    for figure in project["figures"]:
        lines += ["[[projects.figures]]", *(f"{key} = {json.dumps(value)}" for key, value in figure.items())]
    return "\n".join(lines) + "\n"


def test_main_writes_then_checks(
    monkeypatch: pytest.MonkeyPatch, repos: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = {"projects": [project(repos)]}
    output = run_main(monkeypatch, repos, spec, "--repos-dir", str(repos))
    assert json.loads(output.read_text(encoding="utf-8"))["projects"][0]["value"] == 3.2
    run_main(monkeypatch, repos, spec, "--repos-dir", str(repos), "--check")
    assert "matches the source files" in capsys.readouterr().out
    output.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="differs from the source files"):
        run_main(monkeypatch, repos, spec, "--repos-dir", str(repos), "--check")


def test_main_reports_an_untraceable_number(monkeypatch: pytest.MonkeyPatch, repos: Path) -> None:
    spec = {"projects": [project(repos, headline="{loss} points lower on {questions} of 1034.")]}
    with pytest.raises(SystemExit, match="cannot trace demo: headline contains '1034'"):
        run_main(monkeypatch, repos, spec, "--repos-dir", str(repos))


def test_fetch_clones_missing_repositories(
    monkeypatch: pytest.MonkeyPatch, repos: Path, tmp_path: Path
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(repos / "demo"), str(remote / "demo.git")], check=True
    )
    monkeypatch.setattr(build_data, "GITHUB", remote.as_uri())
    fresh = tmp_path / "fresh"
    build_data.fetch_missing({"projects": [project(repos)]}, fresh)
    assert build_data.git(fresh / "demo", "show", f"{commit_of(repos)}:results/run.json").startswith(b"{")
