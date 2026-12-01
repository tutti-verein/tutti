# SPDX-License-Identifier: AGPL-3.0-or-later
"""Printable labels with QR code (#215): layouts for A4 sheets and label printers, PDF rendering.

The core draws the labels, modules fill them: a module turns its objects into ``Label`` values
(short link, number, name, further lines) and hands them to ``render_labels``.
"""
