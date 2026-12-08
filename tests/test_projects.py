# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import os
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import build_data
from results_api.models import Precision, ProjectList
from results_api.snapshot import SqlResults

SOURCES_ENV = "RESULTS_API_SOURCES"


def projects(client: TestClient) -> ProjectList:
    response = client.get("/v1/projects")
    assert response.status_code == 200
    return ProjectList.model_validate(response.json())


def test_contract(client: TestClient) -> None:
    catalog = projects(client)
    assert len(catalog.projects) == 11
    assert len({project.slug for project in catalog.projects}) == len(catalog.projects)
    for project in catalog.projects:
        assert project.proof_url.startswith(f"{project.repo_url}/")
        assert project.commit in project.proof_url


def test_every_figure_follows_from_its_recorded_source_values(client: TestClient) -> None:
    for project in projects(client).projects:
        for figure in project.figures:
            values = {item.name: float(item.value) for item in figure.inputs}
            exact = build_data.evaluate(figure.expression, values)
            assert round(exact, figure.decimals) == figure.value, f"{project.slug}/{figure.name}"
            assert all(item.url.endswith(f"/{project.commit}/{item.file}") for item in figure.inputs)


def test_headline_shows_exactly_the_figures(client: TestClient) -> None:
    for project in projects(client).projects:
        text = project.headline
        for figure in project.figures:
            rendered = build_data.format_number(figure.value, figure.decimals)
            assert rendered in text, f"{project.slug}: {rendered} missing"
            text = text.replace(rendered, "", 1)
        assert not build_data.LITERAL_NUMBER.search(text), f"{project.slug}: untraced number in {text!r}"
        assert project.value in {figure.value for figure in project.figures}


def test_numbers_match_the_published_values_in_the_spec(client: TestClient) -> None:
    spec = tomllib.loads(build_data.SPEC.read_text(encoding="utf-8"))
    expected = {
        (project["slug"], figure["name"]): figure["expected"]
        for project in spec["projects"]
        for figure in project["figures"]
    }
    served = {
        (project.slug, figure.name): figure.value
        for project in projects(client).projects
        for figure in project.figures
    }
    assert served == expected


def test_github_results_agree_with_the_hugging_face_snapshot(client: TestClient) -> None:
    sql = next(project for project in projects(client).projects if project.slug == "sql-under-compression")
    figures = {figure.name: figure.value for figure in sql.figures}
    counts = {row.precision: row.correct for row in SqlResults.load().summary.precisions}
    assert figures["q4_correct"] == counts[Precision.Q4_K_M]
    assert figures["f16_correct"] == counts[Precision.F16]


@pytest.mark.skipif(
    SOURCES_ENV not in os.environ,
    reason=f"needs clones of the source repositories; set {SOURCES_ENV} (the CI trace job does)",
)
def test_every_number_equals_the_source_file_value(client: TestClient) -> None:
    spec = tomllib.loads(build_data.SPEC.read_text(encoding="utf-8"))
    rebuilt = ProjectList.model_validate(build_data.build(spec, Path(os.environ[SOURCES_ENV])))
    assert projects(client) == rebuilt
