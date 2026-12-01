# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quotas: counters and limits per account.

The counters always run (storage, members, groups, import pages, vision pages) because the
statistics need them. The limits of the quota profiles apply only with ``QUOTAS_ENABLED``. The
core asks one question, "what may this account do?" (``Entitlements``) and knows no
plans. See ``entitlements`` for the answer, ``usage`` for counting and checking, and
``reconcile`` for the nightly comparison with the files and tables.
"""
