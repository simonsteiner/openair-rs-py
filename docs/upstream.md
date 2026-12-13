# Upstream sync review

The Rust crate in `src/` is a fork of [glide-rs/openair-rs](https://github.com/glide-rs/openair-rs). This note records where the fork stands against upstream, which upstream changes to take, and which of our Rust changes to offer back. Read it before syncing with upstream or sending anything there.

Reviewed on 2026-12-13 against upstream `main` at `40171ad` (Pin dependencies, #59) and upstream's open issues and PRs on that date. Open #30 (clippy lint config) and #58 (Renovate's dependency dashboard) were read and need nothing from us.

## Where we stand

- **Sync point:** upstream tag `v0.6.1` (`0ea1310`), merged in `a4962e9`; before that `v0.6.0` (`4c624ef`), merged in `ba85454`. `Cargo.toml` says `0.6.1`.
- **Upstream since then:** one release, `v0.6.1` (2026-09-27), whose only code change is #55. Everything after it on `main` is CI, Renovate and dependency pinning. No change to the serde shape, the public API or the MSRV (`.clippy.toml` `msrv = "1.88.0"`, `rust-toolchain.toml` `1.90.0` on both sides).
- **Our Rust changes on top of `v0.6.0`:** padded latitude degrees, decimal altitudes, serde `Deserialize`, the `SP`/`SB`/`AT` header fix (now upstream as #55), the `python` feature and `src/python.rs`, and a split of `lib.rs` into `airspace.rs`, `parser.rs` and `writer.rs` with no change in behaviour.

## Upstream to us

| Upstream change | Have it? | Recommendation | Python dict shape |
| --- | --- | --- | --- |
| #55 `3cc8ceb`: ignore `SP`/`SB`/`AT` in header-based separation (release `v0.6.1`, `0ea1310`) | Yes. Our `e81af7f` is the same patch, sent upstream as #55; `src/parser.rs` and `tests/parser.rs` match it line for line | **Taken:** tag `v0.6.1` merged in `a4962e9` to record the sync point. No code change | None |
| #57 `0f2b873`: trusted publishing release workflow to crates.io | No | **Skip.** We never publish to crates.io, and `release.yml` and `publish.yml` already do this for PyPI | None |
| #28, `bb765e5`, `e0b622e`, `0455d98`: Renovate replaces Dependabot, nightly rustfmt toolchain in a CI variable `RUST_NIGHTLY_VERSION`, commit `Cargo.lock` | Partly: we commit `Cargo.lock` and pin the nightly in `docs/setup.md` and CI | **Skip.** Our Dependabot covers Actions and uv; Rust gets security updates only, on purpose (`.github/dependabot.yml`) | None |
| #59 `40171ad`: pin dev-dependencies to exact versions (`criterion =0.7.0`, `insta =1.49.0`, ...) | No | **Skip.** `Cargo.lock` already pins them for our builds; exact requirements only add merge noise | None |
| Open #60 (Renovate): Rust `1.90.0` to `1.100.1`, a newer rustfmt nightly, `criterion` 0.8, patch bumps of `log`, `serde`, `serde_json`, `env_logger` | Not merged upstream | **Wait.** Take the toolchain and nightly together with upstream once it merges, so `cargo fmt` output stays identical on both sides | None |
| Open #61 (Renovate): lock file maintenance | Not merged upstream | **Skip.** Our `Cargo.lock` is ours | None |
| Open issue #6: return invalid airspaces, marked as such, instead of dropping or failing on them | Not done here either: `parse_airspaces()` in `src/python.rs` stops at the first error | **Watch.** If upstream returns invalid airspaces with a marker, take it with the next sync | The marker would be a new key in the dict, so `types.py` and `openair.pyi` change too |

### How `v0.6.1` was taken

`git merge upstream-tags/v0.6.1` (upstream's tag, fetched into a ref outside `refs/tags/` as under "Next review", since our own release tags use the same names) conflicts only in `src/lib.rs`: upstream changed the header loop that our `lib.rs` split moved to `src/parser.rs`, and `parser.rs` already has the change. Resolve with our `src/lib.rs`. The merge also brings upstream's `v0.6.1` entry into the upstream section of `CHANGELOG.md` and sets `Cargo.toml` to `0.6.1`, as `Cargo.toml` tracks upstream; refresh `Cargo.lock` with `cargo update -p openair`. Our `### Unreleased` gets one line: Rust core synced with upstream `v0.6.1`, no change in behaviour.

## Us to upstream

Each change in `git diff 4c624ef HEAD -- src tests Cargo.toml`, sorted by what it is. None has an upstream issue or PR yet, except the one already merged.

### What upstream asks of contributors

- **No contributing guide and no policy on AI-written code.** The repo has no `CONTRIBUTING.md`, no issue or PR templates, and the `glide-rs` organisation has no `.github` repo. `MAINTENANCE.md` only says that non-trivial changes get a second maintainer's review, with a merge after one to two weeks without one.
- **Two maintainers review in their own time.** Every PR we send costs them a review; a Copilot review bot runs on PRs, but a maintainer approves and merges.
- **What has worked:** issues that name a real file that fails. #47 (an airspace without `AN` in the German DAeC file) and our #54 (the competition file `pao2025.txt`) were fixed within ten days and the same day. Our #55 was a small patch with a failing test, merged the same day ("seems reasonable. thanks :)").
- **What cost them:** our #56 was opened against upstream by mistake and closed with an apology. Anything else we send should be something the owner has read, can explain, and would have sent without an agent. It should say plainly if an agent wrote the patch.

So the bar for each item below: a real, public file that fails or loses data upstream, and a patch small enough to review in a minute. Our code being agent-written is not itself a problem for a two-line fix; it is for a 60-line feature nobody asked for.

### Already upstream

- **`SP`/`SB`/`AT` between header records** (`e81af7f`): upstream #54 and #55, merged into `v0.6.1`.

### Candidates, and why none is ready to send

#### 1. Latitude degrees padded to three digits (`2e29853`): hold until a public file shows it

Upstream rejects the whole file when a producer pads latitude degrees to longitude's width. `v0.4.0` accepted it (its coordinate regex allowed `[0-9]{1,3}` for both components); the manual parser of #40 (`v0.5.0`) limited latitude to two digits.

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

- **Against it:** the OpenAir v2 spec (Naviter) says `DD:MM:SS` for latitude and `DDD:MM:SS` for longitude, so upstream's two-digit limit follows the spec, and padded latitude is malformed input. Upstream's crate docs say the parser is lenient "based on real life data", so the case for it is a real file, and the two competition files that broke for us are not public or committed here.
- **For it:** the change is three lines in `parse_coord_component()` (`src/coords.rs`), the range check still rejects latitudes above 90, and it costs one test (`parse_digit_count_limits`).
- **Recommendation: do not send now.** If a public file with padded latitudes turns up, open an issue with it and the repro, as #54 did, and offer the three-line patch. Until then it stays in the fork.

#### 2. Decimal altitudes (`27979f4`): keep in the fork

Upstream reads `4500.0FT AMSL` and `1371.6m` as `Altitude::Other`: the airspace still parses, only its bound is unknown. `v0.4.0` did not read them either.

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

- **Against it:** the v2 spec's altitude examples are whole numbers (`300ft`, `1500m`) and it defines no decimal form; none of the five files in `example_data/`, French ones included, has a decimal altitude; nothing fails; and the change is 60 lines plus a design choice (round to whole feet, or a new `Altitude` variant that changes the serde shape for every user).
- **Recommendation: do not send.** Keep `parse_decimal` and `parse_malformed_decimal` here. Reconsider only if upstream users report it.

#### 3. serde `Deserialize` for the airspace types (part of `8fabade`): keep in the fork

Upstream derives only `Serialize`. We derive `Deserialize` on the airspace types and hand-write it for `Class` and `AirspaceType`, because Python's `write_string()` and `write_file()` take dicts. Tested by `json_roundtrip_fixtures` and `deserialize_rejects_empty_class` in `tests/serde.rs`.

- **Recommendation: do not send.** Nobody upstream has asked for it, and it adds two hand-written `Deserialize` implementations for them to maintain. It is the price of our Python writer, not a gap in theirs.

#### 4. Two upstream doc slips: the only thing worth sending, and only by hand

- Upstream `README.md`'s writing example has `name: "Example Zone".to_string()`; `name` is `Option<String>` since #48, so a reader who copies it gets a type error. The fix is `Some("Example Zone".to_string())`, as in our `docs/reference/upstream-readme.md`.
- The crate docs in `src/lib.rs` (upstream and ours) still link the dead WinPilot page; #49 replaced the same link in the README with the Naviter spec.
- **Recommendation: optional.** A two-line docs PR that the owner can write and check by eye in a minute, no agent needed. Skip it if even that feels like noise; nothing breaks for upstream's users at runtime.

### Python-only

- `src/python.rs`, the `python` feature, `pyo3` and `pythonize` in `Cargo.toml`, and `crate-type = ["cdylib", "rlib"]`. Stays here.

### Fork-specific

- **`lib.rs` split** (`fe86e46`): a move with no change in behaviour, made for our per-file token budget. Upstream has no such budget. Offering it would make our future merges conflict-free, but it is a layout choice for upstream's maintainers; **do not offer** unless they ask.
- **`tests/french_extensions.rs`** (`2ccb753`): checks that French `AC` tokens (`FFVL`, `ZSM`, `NOTAM`, ...) survive as `Class::Unknown`. Upstream's `France.txt` snapshot covers the same path. **Keep here.**
- **Doc path in an `altitude.rs` comment** pointing at `docs/reference/upstream-readme.md`. **Keep here.**

## Next review

1. `git fetch --no-tags upstream '+refs/tags/*:refs/remotes/upstream-tags/*' '+refs/heads/*:refs/remotes/upstream/*'`. Never fetch upstream's tags into `refs/tags/`: our release tags share upstream's names (`v0.2.0` here is not upstream's `v0.2.0`), and a later `git push --tags` would publish theirs as ours. `git config remote.upstream.tagOpt --no-tags` makes a plain `git fetch upstream` safe.
2. `git log --oneline <last sync>..upstream/main` and `gh pr list --repo glide-rs/openair-rs --state all`.
3. `git merge-tree --write-tree --name-only HEAD <upstream tag>` shows the conflicts before merging.
4. Update this note's review date, sync point and tables.
