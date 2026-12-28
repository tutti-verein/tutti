# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of the books of another program (#1377): earlier fiscal years with their entries.

``reading`` turns the workbook into rows, ``planning`` compares it with the books of the club and
says what would be written, ``writing`` writes that in one transaction. ``routes`` and ``api`` are
the two ways to it. It is all or nothing: half a year of entries would be wrong books.
"""
