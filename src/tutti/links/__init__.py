# SPDX-License-Identifier: AGPL-3.0-or-later
"""Short links and QR codes for objects of any module (score sets, items), see #213 and #214.

The core owns the table ``object_links``, the routes ``/l/{code}`` and ``/api/v1/links/{code}``
and the QR codes; modules announce which objects get a link in ``ModuleSpec.link_kinds``.
"""
