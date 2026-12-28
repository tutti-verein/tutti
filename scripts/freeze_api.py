# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes the committed API schema over as the state of the last release (#1207).

Run it with ``make api-freeze`` before a release, after the last change of the API is merged. It
writes ``docs/api/openapi-v1-released.json``, which ``tests/test_api_contract.py`` compares every
later schema with. While a change breaks an installed app, it lists it and writes nothing. Routes in
``PRELIMINARY`` (``tutti/api/contract.py``) are left out, they may still change.
"""

import json
import sys

from tutti.api.contract import (
    RELEASED_FILE,
    breaking_changes,
    contract_of,
    frozen_part,
    render_contract,
)
from tutti.api.schema import SCHEMA_FILE


def main() -> int:
    """Checks the schema against the last release and writes it as the new one.

    :return: Exit code, 1 when something breaks.
    """
    current = frozen_part(contract_of(json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))))
    if RELEASED_FILE.exists():
        released = json.loads(RELEASED_FILE.read_text(encoding="utf-8"))
        if broken := breaking_changes(released, current):
            print("Breaks apps that are already installed:", *broken, sep="\n- ", file=sys.stderr)
            return 1
    RELEASED_FILE.write_text(render_contract(current), encoding="utf-8")
    print(f"Wrote {RELEASED_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
