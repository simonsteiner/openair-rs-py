"""Tests for scripts/interpreters.py, the one source of the Python versions."""

import copy
import importlib.util
import json
import operator
import re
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


@pytest.fixture
def lock() -> dict[str, Any]:
    pytest.importorskip("tomllib")
    result: dict[str, Any] = interpreters._uv_lock()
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
        self, pyproject: dict[str, Any], lock: dict[str, Any]
    ) -> None:
        outputs = interpreters.outputs(pyproject, lock)
        cpython = outputs["cpython"].split()
        assert outputs["setup-python"].splitlines() == cpython
        assert outputs["cpython-args"] == interpreters.maturin_args(cpython)
        assert outputs["musllinux"].split()[: len(cpython)] == cpython
        matrix = json.loads(outputs["test-matrix"])
        tested = {row["python-version"] for row in matrix["include"]}
        assert {cpython[0], cpython[-1]} <= tested

    def test_ci_tests_every_musllinux_only_interpreter(
        self, pyproject: dict[str, Any], lock: dict[str, Any]
    ) -> None:
        # each ships as a musllinux wheel and nowhere else
        extras = interpreters.musllinux_only(pyproject)
        assert extras
        matrix = json.loads(interpreters.outputs(pyproject, lock)["test-matrix"])
        rows = [row for row in matrix["include"] if row["python-version"] in extras]
        assert sorted(row["python-version"] for row in rows) == sorted(extras)
        assert {row["os"] for row in rows} == {"ubuntu-latest"}


class TestMaturin:
    COMPARE = {
        ">=": operator.ge,
        ">": operator.gt,
        "<=": operator.le,
        "<": operator.lt,
        "==": operator.eq,
    }

    def test_version_is_the_locked_one(self) -> None:
        lock = {
            "package": [
                {"name": "lefthook", "version": "2.1.6"},
                {"name": "maturin", "version": "1.15.0"},
            ]
        }
        assert interpreters.maturin_version(lock) == "v1.15.0"

    def test_maturin_missing_from_the_lock_fails(self) -> None:
        lock = {"package": [{"name": "lefthook", "version": "2.1.6"}]}
        with pytest.raises(SystemExit, match="maturin 0 times"):
            interpreters.maturin_version(lock)

    def test_maturin_locked_twice_fails(self) -> None:
        # uv splits a package by resolution marker when versions differ
        lock = {
            "package": [
                {"name": "maturin", "version": "1.15.0"},
                {"name": "maturin", "version": "1.16.0"},
            ]
        }
        with pytest.raises(SystemExit, match="maturin 2 times"):
            interpreters.maturin_version(lock)

    def test_locked_version_meets_the_build_requirement(
        self, pyproject: dict[str, Any], lock: dict[str, Any]
    ) -> None:
        # CI and the release build with the locked maturin; an sdist install
        # builds with any maturin [build-system] requires allows
        locked = interpreters._version_key(interpreters.maturin_version(lock)[1:])
        [requirement] = [
            r for r in pyproject["build-system"]["requires"] if r.startswith("maturin")
        ]
        specifiers = requirement.removeprefix("maturin").split(",")
        for specifier in specifiers:
            match = re.fullmatch(r"\s*(>=|>|<=|<|==)\s*([\d.]+)\s*", specifier)
            assert match, f"cannot check {specifier!r} in {requirement}"
            op, version = match.groups()
            assert self.COMPARE[op](locked, interpreters._version_key(version)), (
                f"uv.lock's maturin {locked} is outside {requirement}"
            )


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


class TestCheckWheels:
    """maturin only warns about a missing -i interpreter; this check fails."""

    WHEELS = [
        "openair_rs_py-0.2.1-cp310-cp310-musllinux_1_2_x86_64.whl",
        "openair_rs_py-0.2.1-cp314-cp314-musllinux_1_2_x86_64.whl",
        "openair_rs_py-0.2.1-cp314-cp314t-musllinux_1_2_x86_64.whl",
        "openair_rs_py-0.2.1-pp311-pypy311_pp73-musllinux_1_2_x86_64.whl",
    ]
    EXPECTED = ["3.10", "3.14", "3.14t", "pypy3.11"]

    @staticmethod
    def dist(tmp_path: Path, names: list[str]) -> Path:
        for name in names:
            (tmp_path / name).touch()
        return tmp_path

    def test_wheel_interpreter(self) -> None:
        names = [interpreters.wheel_interpreter(name) for name in self.WHEELS]
        assert names == self.EXPECTED
        windows = "openair_rs_py-0.2.1-cp313-cp313-win32.whl"
        assert interpreters.wheel_interpreter(windows) == "3.13"

    def test_one_wheel_each_passes(self, tmp_path: Path) -> None:
        dist = self.dist(tmp_path, [*self.WHEELS, "openair_rs_py-0.2.1.tar.gz"])
        assert interpreters.check_wheels(dist, self.EXPECTED) == []

    def test_missing_wheel_fails(self, tmp_path: Path) -> None:
        dist = self.dist(tmp_path, self.WHEELS[:-1])
        problems = interpreters.check_wheels(dist, self.EXPECTED)
        assert "missing: pypy3.11" in problems

    def test_wheel_not_asked_for_fails(self, tmp_path: Path) -> None:
        dist = self.dist(tmp_path, self.WHEELS)
        problems = interpreters.check_wheels(dist, self.EXPECTED[:2])
        assert "unexpected or repeated: 3.14t pypy3.11" in problems

    def test_command_exits_non_zero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = self.dist(tmp_path, self.WHEELS[:1])
        with pytest.raises(SystemExit) as exit_info:
            interpreters.main(["check-wheels", str(dist), "3.10", "3.11"])
        assert exit_info.value.code == 1
        assert "::error::missing: 3.11" in capsys.readouterr().out
        interpreters.main(["check-wheels", str(dist), "3.10"])
