#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Lint of the whole repository, as in CI: lock file, Python style, shell scripts, licenses.
# Dependencies must stay compatible with the AGPL, so unknown licenses fail the build.
set -eu

# "Apache Software License" is the trove classifier of Apache 2.0 (requests, used by moto in tests)
# "GNU Lesser General Public License v3" is the trove classifier of LGPL-3.0 (pi-heif, HEIC decoder)
ALLOWED_LICENSES="MIT;BSD;Apache-2.0;Apache Software License;LGPL-3.0;GNU Lesser General Public License v3;PSF-2.0;Python Software Foundation License;Mozilla Public License 2.0;AGPL;GNU AFFERO GPL 3.0"

# "uv sync --frozen" and the image build take uv.lock as it is, so only this check notices that it no
# longer fits pyproject.toml; "uv lock" brings it up to date
uv lock --check
# Style and formatting as in CI; make format fixes most findings
uv run ruff check .
uv run ruff format --check .
# Shell scripts from the level "warning" on, "info" mostly names intended constructs. When the
# program is missing only a local run goes on, CI (it sets CI=true) must have it
if command -v shellcheck > /dev/null; then
  find . \( -name .venv -o -name .git -o -name .data -o -name node_modules \) -prune \
    -o -name '*.sh' -exec shellcheck --severity=warning {} +
elif [ "${CI:-}" = true ]; then
  echo "shellcheck is missing, the CI job has to install it" >&2
  exit 1
else
  echo "shellcheck is not installed, shell scripts are not checked" >&2
fi
# Partial match, because packages name the same license in different spellings
uv run pip-licenses --ignore-packages tutti --partial-match --allow-only="${ALLOWED_LICENSES}"
