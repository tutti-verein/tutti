# SPDX-License-Identifier: AGPL-3.0-or-later
"""Refusals of the API of the module "Noten" that name a field of the request (#1271).

The services name the field where they raise. Here is what only the route knows: where in the
request a list stands whose lines a service has looked at. A value the route checks itself is
refused with ``refused_field`` of ``tutti.api.errors``.
"""

from tutti.modules.noten.setlists.recordings import RecordingError


def at_recordings(error: RecordingError, path: str = "recordings") -> RecordingError:
    """Names the place of a refused recording in the request.

    :param error: The error; the form of the page uses its ``form_field`` instead.
    :param path: Field with the list, empty when the body is the list itself.
    :return: The same error with a field like ``recordings.2.url`` or ``2.url``; for the whole list
        ``recordings``, without a field when the body is the list, as that has no name.
    """
    place = [] if error.line is None else [str(error.line), error.field or ""]
    error.field = ".".join(part for part in (path, *place) if part) or None
    return error
