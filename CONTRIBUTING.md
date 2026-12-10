# Contributing

Thank you for improving Citadelle.

Contributions are accepted under the [Contributor Assignment Agreement](CLA.md), which must be
signed before a pull request can be merged. Until you have signed it, the `cla` check of your
pull request fails and explains how: you sign once, by commenting on the pull request with this
exact sentence:

> I have read the Citadelle Contributor Assignment Agreement and I hereby sign it.

The `cla` check of the pull request then turns green, for this pull request and all your next
ones.

## Ground rules

- Keep code, comments, documentation, commit messages and pull requests in English.
- Target Debian 13 only.
- Keep Docker rootless and each service under its own dedicated account, with the least
  privileges it needs.
- Never commit secrets, personal data or values of a real instance: `citadelle.yml`,
  `citadelle.secrets.yml` and `build/` are ignored on purpose.
- Pin every component in `src/citadelle/versions.yml`; floating versions are rejected.
- Keep the installer idempotent and safe to rerun on an existing instance.
- Add tests for behavior changes and security boundaries.

## Checks

Create the environment with the development dependencies:

```sh
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Run before opening a pull request:

```sh
.venv/bin/python -m ruff check .
.venv/bin/python -m unittest discover -s tests -v
```

Changes to the generated scripts must also be tested by installing a generated bundle on a
disposable Debian 13 virtual machine, never on a real server. Cover a new installation and the
update of an existing instance.

## Releasing

Work happens on `develop`. A pull request from `develop` to `master` gathers the changes of the
next release; `master` accepts no other push. Every pull request merged into `master` publishes a
release, and the release workflow commits nothing: it tags the merge commit.

- **Version**: computed from the last tag. Label the pull request `major` or `minor` to choose
  the bump; without a label, it is a patch.
- **Release notes**: the pull request description, written for the people who install and run
  Citadelle, following the pull request template. Empty sections and the comments of the
  template are left out.
