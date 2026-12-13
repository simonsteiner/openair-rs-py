# Upstream sync review

The Rust crate in `src/` is a fork of [glide-rs/openair-rs](https://github.com/glide-rs/openair-rs). This note records where the fork stands against upstream, which upstream changes to take, and which of our Rust changes to offer back. Read it before syncing with upstream or sending anything there.

Reviewed on 2026-12-13 against upstream `main` at `40171ad` (Pin dependencies, #59) and upstream's open issues and PRs on that date.

## Where we stand

- **Sync point:** upstream tag `v0.6.0` (`4c624ef`), merged in `ba85454`. `Cargo.toml` still says `0.6.0`.
- **Upstream since then:** one release, `v0.6.1` (2026-09-27), whose only code change is #55. Everything after it on `main` is CI, Renovate and dependency pinning. No change to the serde shape, the public API or the MSRV (`.clippy.toml` `msrv = "1.88.0"`, `rust-toolchain.toml` `1.90.0` on both sides).
- **Our Rust changes on top of `v0.6.0`:** padded latitude degrees, decimal altitudes, serde `Deserialize`, the `SP`/`SB`/`AT` header fix (now upstream as #55), the `python` feature and `src/python.rs`, and a split of `lib.rs` into `airspace.rs`, `parser.rs` and `writer.rs` with no change in behaviour.

## Upstream to us

| Upstream change | Have it? | Recommendation | Python dict shape |
| --- | --- | --- | --- |
| #55 `3cc8ceb`: ignore `SP`/`SB`/`AT` in header-based separation (release `v0.6.1`, `0ea1310`) | Yes. Our `e81af7f` is the same patch, sent upstream as #55; `src/parser.rs` and `tests/parser.rs` match it line for line | **Take as a merge of tag `v0.6.1`** to record the sync point. No code change | None |
| #57 `0f2b873`: trusted publishing release workflow to crates.io | No | **Skip.** We never publish to crates.io, and `release.yml` and `publish.yml` already do this for PyPI | None |
| #28, `bb765e5`, `e0b622e`, `0455d98`: Renovate replaces Dependabot, nightly rustfmt toolchain in a CI variable `RUST_NIGHTLY_VERSION`, commit `Cargo.lock` | Partly: we commit `Cargo.lock` and pin the nightly in `docs/setup.md` and CI | **Skip.** Our Dependabot covers Actions and uv; Rust gets security updates only, on purpose (`.github/dependabot.yml`) | None |
| #59 `40171ad`: pin dev-dependencies to exact versions (`criterion =0.7.0`, `insta =1.49.0`, ...) | No | **Skip.** `Cargo.lock` already pins them for our builds; exact requirements only add merge noise | None |
| Open #60 (Renovate): Rust `1.90.0` to `1.100.1`, nightly to `nightly-2026-12-12`, `criterion` 0.8, patch bumps of `log`, `serde`, `serde_json`, `env_logger` | Not merged upstream | **Wait.** Take the toolchain and nightly together with upstream once it merges, so `cargo fmt` output stays identical on both sides | None |
| Open #61 (Renovate): lock file maintenance | Not merged upstream | **Skip.** Our `Cargo.lock` is ours | None |
| Open issue #6: handling invalid airspaces (one bad airspace fails the file) | Same behaviour: `parse_airspaces()` in `src/python.rs` stops at the first error | **Watch.** If upstream lets the iterator continue after an error, a `skip_invalid` option for Python becomes possible | Would add an option, not a key |

### How to take `v0.6.1`

`git merge upstream-tags/v0.6.1` (upstream's tag, fetched into a ref outside `refs/tags/` as under "Next review", since our own release tags use the same names) conflicts only in `src/lib.rs`: upstream changed the header loop that our `lib.rs` split moved to `src/parser.rs`, and `parser.rs` already has the change. Resolve with our `src/lib.rs`. The merge also brings upstream's `v0.6.1` entry into the upstream section of `CHANGELOG.md` and sets `Cargo.toml` to `0.6.1`, as `Cargo.toml` tracks upstream; refresh `Cargo.lock` with `cargo update -p openair`. Our `### Unreleased` gets one line: Rust core synced with upstream `v0.6.1`, no change in behaviour.

## Us to upstream

Each change in `git diff 4c624ef HEAD -- src tests Cargo.toml`, sorted by what it is. None has an upstream issue or PR yet, except the one already merged.

### Already upstream

- **`SP`/`SB`/`AT` between header records** (`e81af7f`): upstream #54 and #55, merged into `v0.6.1`.

### General fixes upstream would want

#### 1. Latitude degrees padded to three digits (`2e29853`)

Upstream rejects the whole file when a producer pads latitude degrees to longitude's width. `v0.4.0` accepted it (its coordinate regex allowed `[0-9]{1,3}` for both components); the manual parser of #40 (`v0.5.0`) limited latitude to two digits. This is a regression.

```
AC R
AN PADDED LATITUDE
AL GND
AH FL100
DP 004:45:57 N 076:00:46 W
DP 004:46:57 N 076:00:46 W
DP 004:46:57 N 076:01:46 W
```

Upstream `main`: `Error: Invalid coord: "004:45:57 N 076:00:46 W"`. Ours: `PADDED LATITUDE (GND → FL100) {Polygon[3]}`.

- **Change:** `parse_coord_component()` in `src/coords.rs` allows three digits for both components; the existing range check still rejects latitudes above 90.
- **Test:** `parse_digit_count_limits` in `src/coords.rs` (padded `004` and `090` parse, `123` and four-digit degrees still fail); Python: `test_latitude_padded_to_three_digits` in `tests/python/test_openair.py`.
- **Gap:** no real-world file in `example_data/` has these lines. The two competition files that broke are not committed; an upstream issue is stronger with the producer named.
- **Recommendation: offer it.** Issue first (regression since `v0.5.0`, with the repro), then a PR of the `coords.rs` hunk and its test.

#### 2. Decimal altitudes (`27979f4`)

Upstream reads `4500.0FT AMSL` and `1371.6m` as `Altitude::Other`, so the airspace parses but its bound is unknown. Some French sources write altitudes this way. `v0.4.0` did not read them either, so this is an improvement, not a regression.

```
AC R
AN DECIMAL ALTITUDE
AL 1371.6m
AH 4500.0FT AMSL
DP 45:00:00 N 006:00:00 E
DP 45:01:00 N 006:00:00 E
DP 45:01:00 N 006:01:00 E
```

Upstream `main`: `(?(1371.6m) → ?(4500.0FT AMSL))`. Ours: `(4500 ft AMSL → 4500 ft AMSL)`.

- **Change:** `numeric_prefix_len()` and `Number` in `src/altitude.rs`. Decimals round to whole feet, decimal metres convert before rounding, whole numbers keep upstream's integer path, malformed decimals such as `4500.0.5FT` stay `Other`.
- **Test:** `parse_decimal` and `parse_malformed_decimal` in `src/altitude.rs`; Python: `test_altitudes` in `tests/python/test_openair.py`.
- **Gap:** no fixture with decimal altitudes in `example_data/`; name the source file for the upstream issue.
- **Recommendation: offer it**, after item 1, as an issue asking whether upstream wants rounding to whole feet (the `Altitude` variants are `i32` feet, so the alternative is a new variant, which would change the serde shape for everyone).

#### 3. serde `Deserialize` for the airspace types (part of `8fabade`)

Upstream derives only `Serialize`, so its JSON cannot be read back. We derive `Deserialize` on `Airspace`, `Altitude`, `Coord`, `Geometry`, `PolygonSegment`, `Arc`, `ArcSegment`, `Direction` and `ActivationTimes`, and hand-write it for `Class` and `AirspaceType` through their `parse()`, so an unknown token comes back as `Unknown` and an empty one is an error. `write_string()` and `write_file()` in Python depend on it.

Repro (Rust, `--features serde`): `serde_json::from_str::<openair::Airspace>(&serde_json::to_string(&airspace)?)` does not compile upstream.

- **Test:** `json_roundtrip_fixtures` (every `example_data/` file through JSON and back) and `deserialize_rejects_empty_class` in `tests/serde.rs`. The round trip needs `serde_json`'s `float_roundtrip` feature in `[dev-dependencies]`.
- **Recommendation: offer it, lowest priority.** A feature, not a fix; ask in an issue first whether upstream wants it. It costs upstream nothing in shape, and accepting it would shrink our diff to the `python` feature.

#### 4. Two upstream doc slips found on the way

- Upstream `README.md`'s writing example still has `name: "Example Zone".to_string()`; `name` is `Option<String>` since #48, so the example does not compile. Our copy in `docs/reference/upstream-readme.md` has `Some(...)`.
- The crate docs in `src/lib.rs` (upstream and ours) still link the dead WinPilot page that #49 replaced in the README.
- **Recommendation: offer as one small docs PR** if the owner sends anything else upstream; not worth a PR on its own.

### Python-only

- `src/python.rs`, the `python` feature, `pyo3` and `pythonize` in `Cargo.toml`, and `crate-type = ["cdylib", "rlib"]`. Stays here.

### Fork-specific

- **`lib.rs` split** (`fe86e46`): a move with no change in behaviour, made for our per-file token budget. Upstream has no such budget. Offering it would make our future merges conflict-free, but it is a layout choice for upstream's maintainers; **do not offer** unless they ask.
- **`tests/french_extensions.rs`** (`2ccb753`): checks that French `AC` tokens (`FFVL`, `ZSM`, `NOTAM`, ...) survive as `Class::Unknown`. Upstream's `France.txt` snapshot covers the same path. **Keep here.**
- **Doc path in an `altitude.rs` comment** pointing at `docs/reference/upstream-readme.md`. **Keep here**; revert it to `README` if item 2 goes upstream.

## Next review

1. `git fetch --no-tags upstream '+refs/tags/*:refs/remotes/upstream-tags/*' '+refs/heads/*:refs/remotes/upstream/*'`. Never fetch upstream's tags into `refs/tags/`: our release tags share upstream's names (`v0.2.0` here is not upstream's `v0.2.0`), and a later `git push --tags` would publish theirs as ours. `git config remote.upstream.tagOpt --no-tags` makes a plain `git fetch upstream` safe.
2. `git log --oneline <last sync>..upstream/main` and `gh pr list --repo glide-rs/openair-rs --state all`.
3. `git merge-tree --write-tree --name-only HEAD <upstream tag>` shows the conflicts before merging.
4. Update this note's review date, sync point and tables.
