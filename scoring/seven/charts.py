"""Render headless charts from reproducible CSV statistics (requires matplotlib)."""
import argparse
import csv
from pathlib import Path

from scoring.seven.metrics import GROUPS, TICKETS


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def render(directory):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    matplotlib.rcParams["svg.hashsalt"] = "kr-seven-v1"
    matplotlib.rcParams["svg.fonttype"] = "none"
    bands = read(directory / "bands.csv")
    tickets = read(directory / "tickets.csv")
    definitions = [
        ("distribution", "Scored races", "scored", bands),
        ("hit_rate", "Hit rate (%)", "hit_pct", tickets),
        ("return_rate", "Return rate (%)", "return_pct", tickets),
    ]
    for name, title, field, rows in definitions:
        figure, axes = plt.subplots(5, 2, sharex=True, figsize=(11, 11), layout="constrained")
        figure.suptitle(title)
        for axis, group in zip(axes.flat, GROUPS, strict=True):
            view = [row for row in rows if row["group"] == group]
            axis.set_title(group, fontsize=9)
            axis.set_xlim(-0.5,19.5)
            axis.set_xticks(range(0,20,2), range(0,100,10))
            axis.grid(axis="y", alpha=0.2)
            if name == "distribution":
                axis.bar([int(row["band"]) for row in view], [int(row[field]) for row in view])
            else:
                if not any(row[field] != "" for row in view):
                    axis.text(0.5,0.5,"No settled samples",ha="center",va="center",transform=axis.transAxes)
                for ticket in TICKETS:
                    observed = [row for row in view if row["ticket"] == ticket and row[field] != ""]
                    if observed:
                        axis.plot([int(row["band"]) for row in observed],
                                  [float(row[field]) for row in observed], marker="o", label=ticket)
                if axis.lines:
                    axis.legend(fontsize=7)
        figure.supxlabel("Normalized score band lower bound")
        target = directory / (name + ".svg")
        figure.savefig(target, metadata={"Date": None})
        target.write_text("\n".join(line.rstrip() for line in target.read_text().splitlines()) + "\n",
                          encoding="utf-8")
        plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    render(parser.parse_args().output)
