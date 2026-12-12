"""Tests for scripts/interpreters.py, the one source of the Python versions."""

import copy
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "interpreters.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("interpreters", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


interpreters = load_script()


@pytest.fixture
def pyproject() -> dict[str, Any]:
    pytest.importorskip("tomllib")
    result: dict[str, Any] = interpreters._pyproject()
    return result


class TestOutputs:
    def test_cpython_versions_come_from_the_classifiers(
        self, pyproject: dict[str, Any]
    ) -> None:
        classifiers = pyproject["project"]["classifiers"]
        versions = interpreters.cpython_versions(pyproject)
        assert versions
        for version in versions:
            assert f"Programming Language :: Python :: {version}" in classifiers

    def test_versions_sort_as_numbers(self) -> None:
        classifiers = [
            "Programming Language :: Python :: 3",
            "Programming Language :: Python :: 3.10",
            "Programming Language :: Python :: 3.9",
            "Programming Language :: Python :: 3.11",
        ]
        pyproject = {"project": {"classifiers": classifiers}}
        assert interpreters.cpython_versions(pyproject) == ["3.9", "3.10", "3.11"]

    def test_maturin_args(self) -> None:
        args = interpreters.maturin_args(["3.10", "3.14t", "pypy3.11"])
        assert args == "-i python3.10 -i python3.14t -i pypy3.11"

    def test_build_jobs_and_ci_use_the_same_versions(
        self, pyproject: dict[str, Any]
    ) -> None:
        outputs = interpreters.outputs(pyproject)
        cpython = outputs["cpython"].split()
        assert outputs["setup-python"].splitlines() == cpython
        assert outputs["cpython-args"] == interpreters.maturin_args(cpython)
        assert outputs["musllinux"].split()[: len(cpython)] == cpython
        matrix = json.loads(outputs["test-matrix"])
        tested = {row["python-version"] for row in matrix["include"]}
        assert {cpython[0], cpython[-1]} <= tested


class TestDrift:
    def test_the_copies_agree(self, pyproject: dict[str, Any]) -> None:
        assert interpreters.drift(pyproject) == []

    def test_dropping_the_oldest_classifier_alone_fails(
        self, pyproject: dict[str, Any]
    ) -> None:
        changed = copy.deepcopy(pyproject)
        oldest = interpreters.cpython_versions(pyproject)[0]
        changed["project"]["classifiers"].remove(
            f"Programming Language :: Python :: {oldest}"
        )
        problems = interpreters.drift(changed)
        assert len(problems) == 3
        assert "requires-python" in problems[0]
