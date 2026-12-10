# Contributing

Please attach `vinospeak-doctor --json` to bug reports.

## Setup

Tests do not require OpenVINO or an NPU:

```bash
uv sync --locked --only-group dev
.venv/bin/python -m pytest --cov
```

To install the full runtime and run synthesis locally:

```bash
uv sync
uv run vinospeak "Hello." --device CPU --output hello.wav
```

## Checks and conventions

```bash
uv run poe check    # ruff, ruff format --check, mypy, pytest
```

- Unit tests mock the pipeline, `openvino`, and `ovfetch` subprocess calls so they run without hardware. For hardware-only changes, note what you ran on a real device in the PR.
- Prefer extracting, naming, or pinning a rule with a test pair before adding a comment ([docs/comment-style.md](docs/comment-style.md)). `tests/test_doc_links.py` and `gui/tests/doc_links.rs` verify test citations in CI. Longer design notes go in [docs/architecture.md](docs/architecture.md).
- Use conventional commit prefixes (`feat:`, `fix:`, `docs:`, ...) for `git cliff`.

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
