# Releasing

Releases go to PyPI from GitHub with **trusted publishing**: PyPI trusts this repository's `release` workflow, so no
token is stored anywhere. Publishing a new version needs no password.

## One-time setup (about five minutes, in a browser)

1. **PyPI.** Sign in at pypi.org, open the `bookofcode` project, then **Manage → Publishing → Add a new publisher → GitHub**:
   - Owner: `Grandozzy`
   - Repository name: `codeBook`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
2. **GitHub.** In the repository go to **Settings → Environments → New environment**, name it `pypi`. Turn on
   **Required reviewers** and add yourself, so each release waits for your approval before anything is uploaded.

## Each release

1. Change `version` in `pyproject.toml` and `src/bookofcode/__init__.py`, and add a section to `CHANGELOG.md`.
2. Commit and push to `main`. Wait for CI to go green.
3. Tag and push the tag (the tag must be `v` plus the exact version):
   ```
   git tag v0.1.7
   git push origin v0.1.7
   ```
4. Open the **Actions** tab, approve the `publish` job when it waits for you. It runs the tests, builds once, checks the
   tag matches the version, and uploads exactly that build.
5. Check https://pypi.org/project/bookofcode/ and install it in a clean environment.

A version number on PyPI can never be reused, so a mistake means releasing the next number. If the workflow fails
before `publish`, nothing was uploaded and you can fix and re-tag (delete the tag first: `git tag -d v0.1.7 && git push origin :refs/tags/v0.1.7`).
