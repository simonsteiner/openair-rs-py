# Development setup

## Prerequisites

1. **Rust toolchain** from [rustup.rs](https://rustup.rs/). `rust-toolchain.toml`
   pins the version; rustup installs it on first use.
2. **Python 3.10+**
3. **uv** from [docs.astral.sh/uv](https://docs.astral.sh/uv/)
4. **Node.js** (for `npx cspell` in the git hooks)
5. **Nightly rustfmt** for the formatting hook and CI check:

   ```bash
   rustup toolchain install nightly-2025-10-18 --component rustfmt
   ```

   `.rustfmt.toml` uses unstable import-grouping options that stable rustfmt
   ignores.

## Build

```bash
# Create .venv, install the dev dependencies and build the package into it
uv sync
```

`uv sync` and `uv run` rebuild the extension when `Cargo.toml`, `Cargo.lock` or
any `src/**/*.rs` changes, so `uv run pytest` always tests the current Rust code.

To build by hand:

```bash
# Development build with debug symbols, installed into .venv
uv run maturin develop

# Release build for distribution (creates a wheel in target/wheels/)
uv run maturin build --release
```

`[tool.maturin]` in `pyproject.toml` already enables the `python` feature.

## Test

```bash
uv run pytest                      # Python tests (tests/python/)
cargo test --features serde        # Rust tests, including the serde snapshots
cargo run --example parse_file example_data/Switzerland.txt
uv run python python/example.py    # Python usage example
```

Rust tests use [insta](https://insta.rs/) snapshots in `tests/snapshots/`.
Test fixtures live in `example_data/`; see its `README.md` for their sources.

## Git hooks

Git hooks are managed by [lefthook](https://github.com/evilmartians/lefthook)
(config in `lefthook.yml`). Install them once per clone:

```bash
uv run lefthook install
```

On commit, the hooks run against the staged files:

- **Python**: `ruff check --fix`, `ruff format`, `mypy --explicit-package-bases`
- **Rust**: `cargo +nightly-2025-10-18 fmt`, then
  `cargo clippy --features python --all-targets -- -D warnings` on the whole crate
- **Spelling**: `cspell` (project words go in `cspell-dictionary.txt`)
- **File size and dashes**: the `file-tokens` and `dashes` jobs (their scripts
  come from the [simonsteiner/skills](https://github.com/simonsteiner/skills)
  lefthook remote) block any file over 5,000 tokens (bytes / 4) and reject em
  and en dashes in staged files. Files nobody writes by hand, such as the
  OpenAir files in `example_data/`, are marked `linguist-generated` in
  `.gitattributes` and skipped.

On push, `cargo test --features serde` and `uv run pytest` run.

Run the hooks by hand with `uv run lefthook run pre-commit` (add `--all-files`
to check the whole repo). To skip them for one commit in an emergency, use
`LEFTHOOK=0 git commit …`.

## CI

`.github/workflows/ci.yml` runs on every pull request and push to `main`:
`cargo check --all-features`, `cargo test` with and without `serde`, clippy with
`--all-features`, the pinned-nightly rustfmt check, ruff and mypy, and pytest
against wheels built on Linux, macOS and Windows for the oldest and newest
supported CPython, and on Linux for the interpreters only the musllinux wheels
are built for (free-threaded CPython and PyPy).

## Python versions

`pyproject.toml` is the one place that says which Pythons are supported: the
`Programming Language :: Python :: 3.N` classifiers list the CPython versions,
and `[tool.openair-rs-py] musllinux-only` the interpreters only the musllinux
wheels are built for. `scripts/interpreters.py` turns them into the lists the
workflows use: the CI test matrix, and the maturin `-i` arguments and
`setup-python` versions of every build job in `publish.yml`.

To support a new Python, add its classifier. To drop the oldest, remove its
classifier and raise `requires-python`, ruff's `target-version` and the
prerequisite at the top of this page with it: CI's `Interpreters` job fails
while those disagree with the classifiers. Print the lists with
`python3 scripts/interpreters.py github-output`.

## maturin version

CI and the release build with the maturin `uv.lock` pins, the one
`uv run maturin` uses: `scripts/interpreters.py` reads it from the lock, and
every maturin-action step passes it as `maturin-version`. Without that, the
action takes the newest release that matches `[build-system] requires`. To
move to a new maturin, update the lock (`uv lock --upgrade-package maturin`,
or merge Dependabot's update); a test fails if the locked version falls
outside `[build-system] requires`. maturin-action still installs `cffi` and,
on Linux, `patchelf` with pip, unpinned; the action has no setting for that.

## Troubleshooting

- **rustfmt reformats imports differently from CI**: you ran stable `cargo fmt`.
  Use `cargo +nightly-2025-10-18 fmt`.
- **Python tests don't see a Rust change**: run them through `uv run` (which
  rebuilds), or rebuild with `uv run maturin develop`.
