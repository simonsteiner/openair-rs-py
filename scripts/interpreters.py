"""The Python interpreters the wheels are built for and CI tests on, and maturin.

Usage:
    python scripts/interpreters.py github-output   # check, then write the lists
    python scripts/interpreters.py check           # only check the copies agree
    python scripts/interpreters.py check-wheels dist 3.10 3.14t pypy3.11

The one place to add or drop a Python version is ``pyproject.toml``:

- the CPython versions are its ``Programming Language :: Python :: 3.N``
  classifiers, which PyPI shows and which therefore have to be there anyway
- ``[tool.openair-rs-py] musllinux-only`` lists the interpreters only the
  musllinux wheels are built for (free-threaded CPython, PyPy)

``github-output`` writes what the workflows read to ``$GITHUB_OUTPUT`` (or
stdout): ``ci.yml`` exposes it as the outputs of its ``interpreters`` job and
``publish.yml`` reads them from there. Besides the interpreter lists, that is
the maturin version locked in ``uv.lock``, which every maturin-action step
pins: left to itself, the action takes the newest maturin that matches
``[build-system] requires``. Before that it runs ``check``, which
fails when a copy that cannot be derived disagrees with the classifiers:
``requires-python``, ruff's ``target-version`` and ``docs/setup.md``.

``check-wheels`` fails unless a directory holds exactly one wheel for each
interpreter named, and no other: maturin only warns when an ``-i`` interpreter
is missing and builds the rest. It runs on every build runner, so it needs
nothing newer than the oldest supported Python.
"""

import json
import os
import pathlib
import re
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLASSIFIER = re.compile(r"Programming Language :: Python :: (3\.\d+)$")

# The CI test matrix: the oldest and newest CPython on each OS, plus each
# musllinux-only interpreter on Linux.
TEST_OSES = ["ubuntu-latest", "macos-latest", "windows-latest"]
TEST_EXTRAS_OS = "ubuntu-latest"


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _toml(name: str) -> dict[str, Any]:
    import tomllib  # Python 3.11+; check-wheels must run without it

    with open(ROOT / name, "rb") as f:
        return tomllib.load(f)


def _pyproject() -> dict[str, Any]:
    return _toml("pyproject.toml")


def _uv_lock() -> dict[str, Any]:
    return _toml("uv.lock")


def cpython_versions(pyproject: dict[str, Any]) -> list[str]:
    """Return the CPython versions of the classifiers, oldest first."""
    classifiers = pyproject["project"]["classifiers"]
    versions = [m[1] for c in classifiers if (m := CLASSIFIER.match(c))]
    if not versions:
        sys.exit("pyproject.toml has no 'Programming Language :: Python :: 3.N'")
    return sorted(versions, key=_version_key)


def musllinux_only(pyproject: dict[str, Any]) -> list[str]:
    """Return the interpreters only the musllinux wheels are built for."""
    return list(pyproject["tool"]["openair-rs-py"]["musllinux-only"])


def maturin_args(interpreters: list[str]) -> str:
    """Return the ``-i`` arguments of maturin for setup-python style names."""
    names = [f"python{i}" if i[0].isdigit() else i for i in interpreters]
    return " ".join(f"-i {name}" for name in names)


def ci_matrix(cpython: list[str], extras: list[str]) -> dict[str, Any]:
    """Return the CI test matrix as a ``strategy.matrix`` value."""
    include = [
        {"os": os_name, "python-version": version}
        for os_name in TEST_OSES
        for version in dict.fromkeys([cpython[0], cpython[-1]])
    ]
    include += [{"os": TEST_EXTRAS_OS, "python-version": v} for v in extras]
    return {"include": include}


def drift(pyproject: dict[str, Any]) -> list[str]:
    """Return how the copies of the oldest version disagree with the classifiers."""
    oldest = cpython_versions(pyproject)[0]
    problems = []
    requires = pyproject["project"]["requires-python"]
    if requires != f">={oldest}":
        problems.append(f"requires-python is {requires!r}, expected '>={oldest}'")
    target = pyproject["tool"]["ruff"]["target-version"]
    if target != "py" + oldest.replace(".", ""):
        problems.append(f"ruff target-version is {target!r}, oldest is {oldest}")
    setup = (ROOT / "docs" / "setup.md").read_text(encoding="utf-8")
    if f"**Python {oldest}+**" not in setup:
        problems.append(f"docs/setup.md does not ask for **Python {oldest}+**")
    return problems


def maturin_version(lock: dict[str, Any]) -> str:
    """Return the maturin version ``uv.lock`` pins, as maturin-action takes it."""
    versions = [p["version"] for p in lock["package"] if p["name"] == "maturin"]
    if len(versions) != 1:
        sys.exit(f"uv.lock pins maturin {len(versions)} times, not once")
    return f"v{versions[0]}"


def outputs(pyproject: dict[str, Any], lock: dict[str, Any]) -> dict[str, str]:
    """Return what the workflows read, by output name."""
    cpython = cpython_versions(pyproject)
    musllinux = cpython + musllinux_only(pyproject)
    return {
        "maturin": maturin_version(lock),
        "cpython": " ".join(cpython),
        "cpython-args": maturin_args(cpython),
        "musllinux": " ".join(musllinux),
        "musllinux-args": maturin_args(musllinux),
        "setup-python": "\n".join(cpython),
        "test-matrix": json.dumps(ci_matrix(cpython, musllinux_only(pyproject))),
    }


def wheel_interpreter(filename: str) -> str:
    """Return the setup-python style name of the interpreter a wheel is for.

    ``cp310-cp310`` is ``3.10``, ``cp314-cp314t`` is ``3.14t`` and
    ``pp311-pypy311_pp73`` is ``pypy3.11``.
    """
    python_tag, abi_tag = filename.removesuffix(".whl").split("-")[-3:-1]
    digits = python_tag[2:]
    version = f"{digits[0]}.{digits[1:]}"
    if python_tag.startswith("pp"):
        return f"pypy{version}"
    if python_tag.startswith("cp"):
        return version + ("t" if abi_tag.endswith("t") else "")
    return filename


def check_wheels(directory: pathlib.Path, expected: list[str]) -> list[str]:
    """Return how the wheels in a directory differ from one per interpreter."""
    found = sorted(wheel_interpreter(p.name) for p in directory.glob("*.whl"))
    if found == sorted(expected):
        return []
    missing = sorted(set(expected) - set(found))
    extra = [i for i in sorted(set(found)) if found.count(i) > expected.count(i)]
    return [
        f"expected one wheel each for {' '.join(expected)}",
        f"found {len(found)}: {' '.join(found) or 'none'}",
        *([f"missing: {' '.join(missing)}"] if missing else []),
        *([f"unexpected or repeated: {' '.join(extra)}"] if extra else []),
    ]


def _fail(problems: list[str]) -> None:
    for problem in problems:
        print(f"::error::{problem}")
    sys.exit(1)


def _check_wheels_command(args: list[str]) -> None:
    directory, expected = pathlib.Path(args[0]), args[1:]
    if problems := check_wheels(directory, expected):
        _fail(problems)
    print(f"{directory}: one wheel each for {' '.join(expected)}")


def _checked_pyproject() -> dict[str, Any]:
    pyproject = _pyproject()
    if problems := drift(pyproject):
        _fail(problems)
    return pyproject


def _github_output_command() -> None:
    text = "".join(
        f"{key}<<EOF\n{value}\nEOF\n"
        for key, value in outputs(_checked_pyproject(), _uv_lock()).items()
    )
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text, end="")


def main(argv: list[str]) -> None:
    """Run one command."""
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    if command == "check-wheels" and len(args) >= 2:
        _check_wheels_command(args)
    elif command == "check" and not args:
        _checked_pyproject()
    elif command == "github-output" and not args:
        _github_output_command()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
