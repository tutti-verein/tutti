# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loans of objects of any module (score sets, instruments, uniforms): who has what until when.

The core owns the table ``loans``, the list "Ausgeliehen", the forms and the API; modules announce
what can be lent in ``ModuleSpec.loan_kinds``.
"""
