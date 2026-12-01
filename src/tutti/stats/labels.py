# SPDX-License-Identifier: AGPL-3.0-or-later
"""German names of the statistics figures, shared by the pages and the CSV export.

Figures of modules carry their name in ``ModuleSpec.stat_figures``; ``label_for`` finds both.
"""

LABELS = {
    "sets_complete": "Notensätze vollständig",
    "sets_incomplete": "Notensätze unvollständig",
    "sets_missing": "Notensätze ohne Stimmen",
    "parts": "Stimmen (Dateien)",
    "storage_bytes": "Speicher (Bytes)",
    "setlists": "Setlists",
    "members": "Mitglieder",
    "active_7": "Aktive Mitglieder (7 Tage)",
    "active_30": "Aktive Mitglieder (30 Tage)",
    "downloads": "Downloads",
    "import_jobs": "Importe",
    "import_pages": "Importseiten",
    "import_wait_seconds": "Wartezeit der Importe (Sekunden, Summe)",
    "import_run_seconds": "Dauer der Importe (Sekunden, Summe)",
    "import_parts": "Bestätigte Stimmen",
    "import_parts_unchanged": "Davon unverändert bestätigt",
    "quota_storage": "Konto: Speicher (Bytes)",
    "quota_members": "Konto: Mitglieder",
    "quota_groups": "Konto: Gruppen",
    "quota_import_pages": "Konto: Importseiten (Monat)",
}


def label_for(metric: str) -> str:
    """Returns the German name of a stored figure.

    :param metric: Stored name, of the core or of a module.
    :return: The name, or the stored name itself when nothing announces it.
    """
    if metric in LABELS:
        return LABELS[metric]
    from tutti.stats.daily import module_figures

    for _, module_label, figure in module_figures():
        if figure.key == metric:
            return f"{module_label}: {figure.label}"
    return metric
