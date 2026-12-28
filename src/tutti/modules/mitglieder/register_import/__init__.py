# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of members from lists of another program, e.g. Commusic (#722).

Other programs often have no export of everything, only lists: active members, supporters, areas,
functions. ``reading`` turns the rows of all files into facts, ``merging`` finds out which rows are
the same person, ``service`` compares them with the card index and writes, ``matches`` remembers
the choices for the next import, ``photos`` takes a ZIP of portraits.

Whoever can get at everything the other program knows brings the past in a second step:
``history_reading`` reads a workbook with a fixed format, ``history`` compares and writes it
(#1376).
"""
