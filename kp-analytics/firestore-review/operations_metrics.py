"""Measure local artifacts and estimate hypothetical operation/retention costs."""
import argparse
from decimal import Decimal
import gzip
import json
from pathlib import Path


def measure_assets(root):
    sources = [*root.glob("*.html"), *root.glob("*.css"), *root.glob("*.mjs")]
    sources = [file for file in sources if not file.name.endswith(".test.mjs")]
    blobs = [file.read_bytes() for file in sources]
    images = list((root / "assets").glob("*.png"))
    return {
        "static_source_bytes": sum(map(len, blobs)),
        "static_source_gzip_bytes": sum(len(gzip.compress(blob, mtime=0)) for blob in blobs),
        "png_bytes": sum(file.stat().st_size for file in images),
        "banner_bytes": (root / "assets" / "banner.png").stat().st_size,
    }


def estimate(usage, rates):
    groups = {
        "reads": (Decimal(usage["reads"]) / 100_000, Decimal(rates["per_100k_reads"])),
        "writes": (Decimal(usage["writes"]) / 100_000, Decimal(rates["per_100k_writes"])),
        "storage": (Decimal(usage["stored_bytes"]) / 2**30, Decimal(rates["per_gib_month"])),
        "egress": (Decimal(usage["egress_bytes"]) / 2**30, Decimal(rates["per_gib_egress"])),
    }
    if any(not value.is_finite() or value < 0 for group in groups.values() for value in group):
        raise ValueError("negative or nonfinite rate/usage")
    amounts = {name: units * price for name, (units, price) in groups.items()}
    return {"parts": {name: format(amount, ".6f") for name, amount in amounts.items()},
            "total": format(sum(amounts.values()), ".6f")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usage", type=Path)
    parser.add_argument("--rates", type=Path)
    cli = parser.parse_args()
    if (cli.usage is None) != (cli.rates is None):
        parser.error("--usage and --rates must be supplied together")
    report = {"local_assets": measure_assets(Path(__file__).resolve().parent.parent)}
    if cli.usage:
        usage = json.loads(cli.usage.read_text(), parse_float=Decimal)
        rates = json.loads(cli.rates.read_text(), parse_float=Decimal)
        report["estimate"] = estimate(usage, rates)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
