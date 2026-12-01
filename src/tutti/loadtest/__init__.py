# SPDX-License-Identifier: AGPL-3.0-or-later
"""Synthetic data and identities for the load test (#189), never for a real installation.

The load test runs a throwaway stack (``loadtest/compose.yaml``): several app instances behind a
load balancer, Dex as identity provider and Locust as load generator. This package lives in the
image so the stack can run it next to the database:

- ``identities``: deterministic test users, shared by the Dex configuration and the seed, so a
  login at Dex lands on the user the seed created;
- ``dex``: writes the Dex configuration with those users (``python -m tutti.loadtest.dex``);
- ``seed``: fills an empty database with accounts, groups, members, pieces, score sets with
  small synthetic PDFs and setlists, and writes what Locust needs (``python -m
  tutti.loadtest.seed``).

All names are invented; no real sheet music is used.
"""
