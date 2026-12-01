#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Dependencies must stay compatible with the AGPL, so unknown licenses fail the build.
set -eu

# "Apache Software License" is the trove classifier of Apache 2.0 (requests, used by moto in tests)
# "GNU Lesser General Public License v3" is the trove classifier of LGPL-3.0 (pi-heif, HEIC decoder)
ALLOWED_LICENSES="MIT;BSD;Apache-2.0;Apache Software License;LGPL-3.0;GNU Lesser General Public License v3;PSF-2.0;Python Software Foundation License;Mozilla Public License 2.0;AGPL;GNU AFFERO GPL 3.0"

# Style and formatting as in CI; make format fixes most findings
uv run ruff check .
uv run ruff format --check .
# Partial match, because packages name the same license in different spellings
uv run pip-licenses --ignore-packages tutti --partial-match --allow-only="${ALLOWED_LICENSES}"
