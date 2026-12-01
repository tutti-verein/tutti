# SPDX-License-Identifier: AGPL-3.0-or-later
"""Statistics for people: stock, use, imports and quotas per group and account.

Figures live in ``usage_daily`` (one row per account, group, day and figure). Counting figures
(downloads, import work) are added up through ``bump`` as things happen, snapshot figures (stock,
members, activity, quota history) are written by a nightly run (``snapshot``). The pages and the
API read only this table, never the big tables live. Privacy: only counters are kept, never who
downloaded what. The one personal figure is ``memberships.last_seen_on``, the last day a member
used the group (to the day, set at most once a day, never output, deleted with the membership).
The snapshot runs once a day with the quota reconciliation, at the time the app started.
"""
