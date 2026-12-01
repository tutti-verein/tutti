# SPDX-License-Identifier: AGPL-3.0-or-later
"""Input help: suggesting values that already exist, such as composers, publishers or shops.

Modules announce the fields that get suggestions in ``ModuleSpec.suggest_fields``; the core offers
one route for the forms (``/g/{slug}/suggest/{field}``) and one for the app
(``/api/v1/g/{slug}/suggest/{field}``). Suggestions only help, free input stays possible.
"""
