#!/usr/bin/env python3
"""Plot the date-pair network of NISAR GUNW products from their file names."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

DESCRIPTION = (
    "Plot the network of the NISAR GUNW products in GUNW_DIR: acquisition dates on a time axis, one arc per pair "
    "(arc height grows with the time span). Dates of GSLCs in --gslc-dir that no pair links to the first date are red. "
    "Reads file names only."
)
EXAMPLES = """Examples:
  plot_gunw_network.py
  plot_gunw_network.py $SCRATCHDIR/OsborneRoadSlideSouthNisarD143/interferograms
  plot_gunw_network.py interferograms --gslc-dir data --output pic/gunw_network.png
"""
GUNW_GLOB = "NISAR_L2_*_GUNW_*.h5"


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("gunw_dir", metavar="GUNW_DIR", type=Path, nargs="?", default=Path("interferograms"), help="directory with the GUNW HDF5s (default: %(default)s)")
    parser.add_argument("--gslc-dir", type=Path, default=None, help="directory with the GSLC HDF5s (default: GUNW_DIR/../data)")
    parser.add_argument("--output", type=Path, default=Path("gunw_network.png"), help="output PNG (default: %(default)s)")
    parser.add_argument("--dpi", type=int, default=150, help="figure DPI (default: %(default)s)")
    return parser


def to_date(text: str) -> datetime:
    return datetime.strptime(text, "%Y%m%d")


def connected_groups(dates: list[str], pairs: list[tuple[str, str]]) -> int:
    """Number of groups of dates that the pairs connect (a date without pairs is a group)."""
    parent = {date: date for date in dates}

    def root(date: str) -> str:
        while parent[date] != date:
            date = parent[date]
        return date

    for first, second in pairs:
        parent[root(first)] = root(second)
    return len({root(date) for date in dates})


def plot_network(pairs: list[tuple[str, str]], dates: list[str], unlinked: list[str], output: Path, dpi: int) -> None:
    """Arc diagram of the pairs over the dates."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    import numpy as np

    fig, ax = plt.subplots(figsize=(max(8.0, 0.3 * len(dates)), 4.0))
    spans = [(to_date(second) - to_date(first)).days for first, second in pairs]
    shortest = min(spans)
    for (first, second), span in zip(pairs, spans):
        x0, x1 = mdates.date2num(to_date(first)), mdates.date2num(to_date(second))
        t = np.linspace(0.0, np.pi, 50)
        x = (x0 + x1) / 2 - (x1 - x0) / 2 * np.cos(t)
        color = "tab:blue" if span == shortest else "tab:orange"
        ax.plot(x, span * np.sin(t), color=color, lw=1.2)
    linked = [date for date in dates if date not in unlinked]
    ax.plot([to_date(date) for date in linked], [0] * len(linked), "o", color="k", ms=4, label=f"{len(linked)} linked dates")
    if unlinked:
        ax.plot([to_date(date) for date in unlinked], [0] * len(unlinked), "o", color="red", ms=6, label=f"{len(unlinked)} unlinked dates")
    ax.plot([], [], color="tab:blue", label=f"{spans.count(shortest)} pairs of {shortest} days")
    if len(spans) > spans.count(shortest):
        ax.plot([], [], color="tab:orange", label=f"{len(spans) - spans.count(shortest)} longer pair{'' if len(spans) - spans.count(shortest) == 1 else 's'}")
    groups = connected_groups(dates, pairs)
    loops = len(pairs) - len(dates) + groups
    ax.set_title(f"{len(pairs)} GUNW pairs, {len(dates)} dates, {groups} connected group{'' if groups == 1 else 's'}, {loops} independent loop{'' if loops == 1 else 's'}")
    ax.set_ylabel("pair span (days)")
    ax.set_ylim(bottom=-0.08 * max(spans))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.legend(loc="upper left", fontsize=8)
    ax.grid(axis="x", alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi)
    plt.close(fig)


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    from minsar.utils import nisar_gslc
    from minsar.utils.nisar_download import gunw_pair_dates, missing_gunw_links

    gunws = sorted(inps.gunw_dir.glob(GUNW_GLOB))
    if not gunws:
        print(f"Error: no {GUNW_GLOB} in {inps.gunw_dir}", file=sys.stderr)
        return 1
    pairs = sorted({gunw_pair_dates(path.name) for path in gunws})
    gslc_dir = inps.gslc_dir or inps.gunw_dir.resolve().parent / "data"
    gslc_dates = sorted({nisar_gslc.gslc_date(path) for path in nisar_gslc.gslc_files(gslc_dir)})
    dates = sorted(set(gslc_dates) | {date for pair in pairs for date in pair})
    unlinked = missing_gunw_links(dates, pairs)
    plot_network(pairs, dates, unlinked, inps.output, inps.dpi)
    print(f"GUNW pairs: {len(pairs)}, dates: {len(dates)}" + (f" (GSLCs: {len(gslc_dates)})" if gslc_dates else ""))
    if unlinked:
        print(f"Unlinked dates: {' '.join(unlinked)}")
    print(inps.output.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
