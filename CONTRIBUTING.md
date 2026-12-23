# Contributing

## Useful reports

Please attach `vinospeak-doctor --json` to bug reports.

## Development setup

Tests do not require OpenVINO or an NPU:

```bash
uv sync --locked --only-group dev
.venv/bin/python -m pytest
```

To install the full runtime and run synthesis locally:

```bash
uv sync
uv run vinospeak "Hello." --device CPU --output hello.wav
```

## Before pushing

```bash
uv run poe check    # ruff, ruff format --check, mypy, pytest
```

If you changed `gui/`, also run this in that directory:

```bash
cargo fmt --check && cargo clippy --locked --all-targets -- -D warnings && cargo test --locked
```

## Guidelines

- **Scope:** Keep each PR to one concern.
- **Hardware-free tests:** Unit tests mock the pipeline, `openvino`, and `ovfetch` subprocess calls so they run without hardware. For hardware-only changes, note what you ran on a real device in the PR.
- **Comments:** Prefer extracting, naming, or pinning a rule with a test pair before adding a comment ([docs/comment-style.md](docs/comment-style.md)). `tests/test_doc_links.py` and `gui/tests/doc_links.rs` verify test citations in CI. Longer design notes go in [docs/architecture.md](docs/architecture.md).
- **Commits:** Use Conventional Commits (`feat:`, `fix:`, `docs:`, etc.); `CHANGELOG.md` is generated with `git cliff`.

## LLM contributions

LLM contributions are welcome. Please follow these practices:

- **Keep changes small and specific.** One tightly scoped change per PR. Don't lump in multiple fixes unless they depend on each other.
- **Own all your code.** Be ready to explain it, take feedback and make changes.
- **Write simply.** PR descriptions and commit messages should be short and easy to understand. Technical details belong in self-documenting code.
- **Say when you're unsure.** Open a draft PR, and an issue that references it if you want to discuss the approach. Proofs of concept are welcome, but don't expect a quick merge.
- **Ask before introducing anything new.** New standards, architectures, languages and libraries need the maintainer's approval first. Open an issue to discuss them.
- **Refactor safely.** Smaller refactors are welcome if they make the code cleaner and better structured (SOLID principles). Add tests that cover the current behaviour first.
- **Always state your testing hardware and setup:** CPU/NPU/GPU, distro, desktop, and the voice and language you used. If you couldn't test something, say so.

## Releasing

```bash
git cliff -c cliff.toml --unreleased --tag vX.Y.Z --prepend CHANGELOG.md   # review, then commit
uv run bump-my-version bump minor                                          # bumps version, commits, and tags
git push --follow-tags
```

Pushing the tag runs `release.yml`, which verifies the tag against `pyproject.toml`,
publishes to PyPI via Trusted Publishing, and creates the GitHub Release from
`CHANGELOG.md`. Commit the changelog section before bumping so the tag includes
it, and use `--prepend` to keep older entries intact.

## Updating pins and OpenVINO

- Run `python scripts/update_pins.py [REVISION]` to update `vino_speak/model_pins.json` and review the hash diff before committing (see [SECURITY.md](SECURITY.md)).
- `pyproject.toml` pins exact `openvino` and `openvino-genai` versions shared with vinoPop and vinoWhisper so apps sharing an NPU stay in sync. Update all three together and check `vinospeak-doctor` on an NPU machine.
- `.github/workflows/openvino-watch.yml` checks PyPI weekly and opens an issue when a newer `openvino` is released.
