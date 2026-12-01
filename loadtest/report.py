# SPDX-License-Identifier: AGPL-3.0-or-later
"""Summarises the Locust results of a load-test run as Markdown: python3 report.py <run dir>

Reads ``n<instances>_stats.csv`` of every round that loadtest/run.sh wrote and prints one table
with throughput, latencies and errors per instance count, then the slowest requests of each
round. Only the standard library, so it runs with the Python of the host.

From ``n<instances>-metrics-<i>.txt`` it counts the calls at the identity provider
(``tutti_idp_calls_total``, #377) per round and instance. The counters run from the start of a
process, and an instance keeps running into the next round (``--scale`` only adds containers), so
each round shows the difference to the previous round of the same instance. A counter below its
previous value means the container was replaced; then the value counts as it is.
"""

import csv
import re
import sys
from collections import Counter
from pathlib import Path

ROUND = re.compile(r"n(\d+)_stats\.csv")
# Requests listed per round, the slowest by 95th percentile
SLOWEST = 5
METRICS = re.compile(r"n(\d+)-metrics-(\d+)\.txt")
# One sample of the counter in the Prometheus text format; the labels are parsed separately
IDP_SAMPLE = re.compile(r"^tutti_idp_calls_total\{(?P<labels>[^}]*)\}\s+(?P<value>\S+)")
LABEL = re.compile(r'(\w+)="([^"]*)"')
# Purposes in the order of a login and an API request; unknown ones follow alphabetically
PURPOSES = ("login", "callback", "discovery", "jwks", "userinfo")
# Outcomes that mean the provider failed, as in docs/metriken-und-logs.md
FAILED = ("error", "timeout")


def read_round(path: Path) -> tuple[dict, list[dict]]:
    """Reads the statistics of one round.

    :param path: ``n<count>_stats.csv`` of Locust.
    :return: The aggregated row and the rows of single requests.
    """
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file))
    total = next(row for row in rows if row["Name"] == "Aggregated")
    return total, [row for row in rows if row["Name"] != "Aggregated"]


def failure_rate(row: dict) -> str:
    """Formats the share of failed requests.

    :param row: Row of the statistics.
    :return: Percentage with one decimal.
    """
    requests = int(row["Request Count"]) or 1
    return f"{100 * int(row['Failure Count']) / requests:.1f} %"


def read_idp_calls(path: Path) -> Counter[tuple[str, str]]:
    """Reads the calls at the identity provider from one ``/metrics`` output.

    :param path: ``n<count>-metrics-<i>.txt`` written by run.sh.
    :return: Calls by purpose and outcome, summed over the sources.
    """
    calls: Counter[tuple[str, str]] = Counter()
    for line in path.read_text().splitlines():
        if not (match := IDP_SAMPLE.match(line)):
            continue
        labels = dict(LABEL.findall(match.group("labels")))
        calls[labels.get("purpose", "?"), labels.get("outcome", "?")] += round(
            float(match.group("value"))
        )
    return calls


def since(
    current: Counter[tuple[str, str]], previous: Counter[tuple[str, str]]
) -> Counter[tuple[str, str]]:
    """Calls of one instance during a round.

    :param current: Counters at the end of the round.
    :param previous: Counters of the same instance at the end of the round before, empty if new.
    :return: The difference; all of ``current`` when a counter went back (new container).
    """
    if any(current[key] < value for key, value in previous.items()):
        return Counter(current)
    return Counter({key: value - previous[key] for key, value in current.items()})


def idp_section(run_dir: Path, counts: list[int]) -> list[str]:
    """Builds the table of calls at the identity provider per round and instance.

    :param run_dir: Directory of the run.
    :param counts: Instance counts of the rounds in the order they ran.
    :return: Markdown lines, empty when no round has the counter.
    """
    files: dict[int, dict[int, Path]] = {}
    for path in run_dir.glob("n*-metrics-*.txt"):
        if match := METRICS.fullmatch(path.name):
            files.setdefault(int(match.group(1)), {})[int(match.group(2))] = path
    rows: list[tuple[str, str, Counter[tuple[str, str]]]] = []
    last: dict[int, Counter[tuple[str, str]]] = {}
    for count in counts:
        total: Counter[tuple[str, str]] = Counter()
        for index, path in sorted(files.get(count, {}).items()):
            calls = read_idp_calls(path)
            round_calls = since(calls, last.get(index, Counter()))
            # An empty file means /metrics could not be read; keep the last known state
            if calls:
                last[index] = calls
            total += round_calls
            rows.append((f"n{count}", str(index), round_calls))
        if len(files.get(count, {})) > 1:
            rows.append((f"**n{count} gesamt**", "", total))
        # Scaling down removes the containers above the count, a later round starts them anew
        last = {index: calls for index, calls in last.items() if index <= count}
    if not any(calls for _, _, calls in rows):
        return []
    seen = {purpose for _, _, calls in rows for purpose, _ in calls}
    purposes = [p for p in PURPOSES if p in seen] + sorted(seen - set(PURPOSES))
    lines = [
        "",
        "## Aufrufe beim Anmeldeanbieter",
        "",
        "Je Runde und Instanz, alle Ergebnisse zusammen. „Fehler“ zählt `error` und `timeout`.",
        "",
        "| Runde | Instanz | " + " | ".join(f"`{p}`" for p in purposes) + " | Fehler |",
        "|---|---|" + "---:|" * (len(purposes) + 1),
    ]
    for label, index, calls in rows:
        by_purpose: Counter[str] = Counter()
        for (purpose, _), value in calls.items():
            by_purpose[purpose] += value
        failed = sum(value for (_, outcome), value in calls.items() if outcome in FAILED)
        cells = [str(by_purpose[p]) for p in purposes] + [str(failed)]
        lines.append(f"| {label} | {index} | " + " | ".join(cells) + " |")
    return lines


def run_order(rounds: list[tuple[int, Path]]) -> list[int]:
    """Puts the rounds in the order they ran.

    run.sh runs them in the order of ``--instances``, which need not be ascending; each round
    writes its statistics when it ends.

    :param rounds: Instance count and statistics file of every round.
    :return: Instance counts, the earliest round first.
    """
    return [count for count, path in sorted(rounds, key=lambda pair: pair[1].stat().st_mtime)]


def report(run_dir: Path) -> str:
    """Builds the summary of all rounds of a run.

    :param run_dir: Directory of the run.
    :return: Markdown.
    """
    rounds = sorted(
        (int(match.group(1)), path)
        for path in run_dir.glob("n*_stats.csv")
        if (match := ROUND.fullmatch(path.name))
    )
    if not rounds:
        return f"Keine Ergebnisse in {run_dir}\n"
    lines = [
        f"# Lasttest {run_dir.name}",
        "",
        "| Instanzen | Anfragen/s | Median ms | p95 ms | p99 ms | Fehler |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    details = []
    for count, path in rounds:
        total, requests = read_round(path)
        lines.append(
            f"| {count} | {float(total['Requests/s']):.1f} | {total['50%']} | {total['95%']} "
            f"| {total['99%']} | {failure_rate(total)} |"
        )
        details += ["", f"## Langsamste Anfragen mit {count} Instanz(en)", ""]
        details += ["| Anfrage | Anzahl | p95 ms | Fehler |", "|---|---:|---:|---:|"]
        slowest = sorted(requests, key=lambda row: float(row["95%"] or 0), reverse=True)
        for row in slowest[:SLOWEST]:
            details.append(
                f"| {row['Type']} {row['Name']} | {row['Request Count']} | {row['95%']} "
                f"| {failure_rate(row)} |"
            )
    idp = idp_section(run_dir, run_order(rounds))
    return "\n".join(lines + idp + details) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: report.py <run dir>")
    sys.stdout.write(report(Path(sys.argv[1])))
