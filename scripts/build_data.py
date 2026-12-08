# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Build src/results_api/data/projects.json from committed result files in the source repositories.

Every number the API serves about a project is computed here from values in a
committed result file, read with `git show <commit>:<path>` so that uncommitted
edits never count. The build stops at the first number it cannot trace: a missing
file or key, a value that is not a number, a figure that does not round to the
value published for it, or a digit typed into a headline instead of a placeholder.

Locally:  python scripts/build_data.py --repos-dir ..
In CI:    python scripts/build_data.py --repos-dir "$RUNNER_TEMP/sources" --fetch --check
"""

import argparse
import ast
import hashlib
import json
import operator
import re
import string
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "sources" / "projects.toml"
OUTPUT = ROOT / "src" / "results_api" / "data" / "projects.json"
GITHUB = "https://github.com/zuhalsicim"
# A number standing on its own in headline text, such as 252, 8.0 or 1,034. Digits that
# are part of a name (q4_k_m, float32, e5-small, recall@5, 4-bit) do not count.
LITERAL_NUMBER = re.compile(r"(?<![\w@.,-])\d+(?:[.,]\d+)*(?![\w-])")
OPERATORS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


class TraceError(Exception):
    """A number that cannot be traced to a committed source file."""


def resolve_pointer(document: Any, pointer: str) -> Any:
    """Follow an RFC 6901 JSON pointer such as /comparisons/0/mean."""
    if pointer and not pointer.startswith("/"):
        raise TraceError(f"JSON pointer must start with '/': {pointer!r}")
    for raw in pointer.split("/")[1:]:
        token = raw.replace("~1", "/").replace("~0", "~")
        try:
            document = document[int(token)] if isinstance(document, list) else document[token]
        except (KeyError, IndexError, ValueError, TypeError) as error:
            raise TraceError(f"no value at {pointer!r}") from error
    return document


def evaluate(expression: str, values: Mapping[str, float]) -> float:
    """Evaluate + - * / and parentheses over named values; anything else is refused."""

    def walk(node: ast.expr) -> float:
        match node:
            case ast.BinOp(left=left, op=op, right=right) if type(op) in OPERATORS:
                return OPERATORS[type(op)](walk(left), walk(right))
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                return -walk(operand)
            case ast.Constant(value=int() | float() as number) if not isinstance(number, bool):
                return float(number)
            case ast.Name(id=name) if name in values:
                return values[name]
        raise TraceError(f"{expression!r}: only numbers, input names, + - * / and parentheses are allowed")

    try:
        return walk(ast.parse(expression, mode="eval").body)
    except SyntaxError as error:
        raise TraceError(f"{expression!r} is not an arithmetic expression") from error
    except ZeroDivisionError as error:
        raise TraceError(f"{expression!r} divides by zero") from error


def names_in(expression: str) -> set[str]:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as error:
        raise TraceError(f"{expression!r} is not an arithmetic expression") from error
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def format_number(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def git(repository: Path, *args: str) -> bytes:
    completed = subprocess.run(["git", "-C", str(repository), *args], capture_output=True, check=False)
    if completed.returncode != 0:
        message = completed.stderr.decode(errors="replace").strip()
        raise TraceError(f"git {' '.join(args)} in {repository}: {message}")
    return completed.stdout


def read_inputs(spec: Mapping[str, Any], repository: Path) -> dict[str, dict[str, Any]]:
    commit = spec["commit"]
    files: dict[str, tuple[Any, str]] = {}
    inputs = {}
    for name, reference in spec["inputs"].items():
        path, _, pointer = reference.partition("#")
        if path not in files:
            body = git(repository, "show", f"{commit}:{path}")
            files[path] = (json.loads(body), hashlib.sha256(body).hexdigest())
        document, digest = files[path]
        value = resolve_pointer(document, pointer)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TraceError(f"{reference} is {value!r}, not a number")
        inputs[name] = {
            "name": name,
            "file": path,
            "pointer": pointer,
            "value": value,
            "file_sha256": digest,
            "url": f"{GITHUB}/{spec['repo']}/blob/{commit}/{path}",
        }
    return inputs


def build_figure(spec: Mapping[str, Any], inputs: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    used = names_in(spec["expression"])
    if unknown := used - inputs.keys():
        raise TraceError(f"figure {spec['name']} uses undeclared inputs {sorted(unknown)}")
    exact = evaluate(spec["expression"], {name: inputs[name]["value"] for name in used})
    decimals = spec["decimals"]
    value = round(exact, decimals) if decimals else round(exact)
    if value != spec["expected"]:
        raise TraceError(
            f"figure {spec['name']}: the source gives {value}, the published value is {spec['expected']}"
        )
    return {
        "name": spec["name"],
        "value": value,
        "decimals": decimals,
        "unit": spec["unit"],
        "expression": spec["expression"],
        "inputs": [inputs[name] for name in sorted(used)],
    }


def render_headline(template: str, figures: Mapping[str, Mapping[str, Any]]) -> str:
    parts = list(string.Formatter().parse(template))
    literal_text = " ".join(text for text, _, _, _ in parts)
    if match := LITERAL_NUMBER.search(literal_text):
        raise TraceError(f"headline contains {match.group()!r}, a number that is not a {{figure}}")
    placeholders = {field for _, field, _, _ in parts if field is not None}
    if missing := placeholders - figures.keys():
        raise TraceError(f"headline uses unknown figures {sorted(missing)}")
    if unused := figures.keys() - placeholders:
        raise TraceError(f"figures {sorted(unused)} are not in the headline")
    return template.format_map(
        {name: format_number(figure["value"], figure["decimals"]) for name, figure in figures.items()}
    )


def build_project(spec: Mapping[str, Any], repos_dir: Path) -> dict[str, Any]:
    repository = repos_dir / spec["repo"]
    inputs = read_inputs(spec, repository)
    figures = {figure["name"]: build_figure(figure, inputs) for figure in spec["figures"]}
    used_inputs = {item["name"] for figure in figures.values() for item in figure["inputs"]}
    if unused := inputs.keys() - used_inputs:
        raise TraceError(f"inputs {sorted(unused)} are not used by any figure")
    main = figures[spec["headline_figure"]]
    # GitHub shows a folder under /tree/ and a file under /blob/.
    kind = git(repository, "cat-file", "-t", f"{spec['commit']}:{spec['proof']}").decode().strip()
    view = "tree" if kind == "tree" else "blob"
    proof_url = f"{GITHUB}/{spec['repo']}/{view}/{spec['commit']}/{spec['proof']}"
    return {
        "slug": spec["slug"],
        "title": spec["title"],
        "headline": render_headline(spec["headline"], figures),
        "value": main["value"],
        "unit": main["unit"],
        "repo_url": f"{GITHUB}/{spec['repo']}",
        "proof_url": proof_url,
        "commit": spec["commit"],
        "figures": list(figures.values()),
    }


def build(spec: Mapping[str, Any], repos_dir: Path) -> dict[str, Any]:
    projects = []
    for project in spec["projects"]:
        try:
            projects.append(build_project(project, repos_dir))
        except TraceError as error:
            raise TraceError(f"{project['slug']}: {error}") from error
    return {"projects": projects}


def fetch_missing(spec: Mapping[str, Any], repos_dir: Path) -> None:
    """Clone repositories that are not in repos_dir yet, without file contents.

    `git show` then downloads only the few files it reads (a blobless clone).
    """
    for name in sorted({project["repo"] for project in spec["projects"]}):
        target = repos_dir / name
        if not target.exists():
            command = ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout"]
            subprocess.run([*command, f"{GITHUB}/{name}.git", str(target)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repos-dir", type=Path, required=True, help="folder with one clone per repository")
    parser.add_argument("--fetch", action="store_true", help="clone missing repositories from GitHub first")
    parser.add_argument(
        "--check", action="store_true", help="compare with the committed file instead of writing"
    )
    args = parser.parse_args()
    spec = tomllib.loads(SPEC.read_text(encoding="utf-8"))
    if args.fetch:
        fetch_missing(spec, args.repos_dir)
    try:
        catalog = build(spec, args.repos_dir)
    except TraceError as error:
        sys.exit(f"cannot trace {error}")
    text = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    if not args.check:
        OUTPUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {len(catalog['projects'])} projects to {OUTPUT.relative_to(ROOT)}")
    elif OUTPUT.read_text(encoding="utf-8") != text:
        sys.exit(f"{OUTPUT.relative_to(ROOT)} differs from the source files; run scripts/build_data.py")
    else:
        print(f"{OUTPUT.relative_to(ROOT)} matches the source files")


if __name__ == "__main__":
    main()
