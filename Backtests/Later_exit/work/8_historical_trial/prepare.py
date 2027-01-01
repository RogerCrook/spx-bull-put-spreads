"""Rebuild clean and Greeks with PUT_HIGH=1.50 in a separate, local directory.
No strategy runs here. Run from Masterarbeit with Python -B prepare.py.
"""
import os
import sys
import traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parents[4]
BASE = Path(os.environ["TEMP"]).resolve() / "trendband_rule11_20261221"
SOURCES = {"cobweb": ROOT / "Data/12_cobweb", "optionsdx": ROOT / "Data/11_optionsdx"}
assert ROOT not in BASE.parents and "icloud" not in str(BASE).lower() and __debug__


def builder(vendor):
    """Point the archived importer at its own scratch folder in each worker."""
    # Both original build modules get the project and temporary directory from argv.
    sys.argv = [sys.argv[0], str(ROOT), str(BASE / vendor)]
    sys.path.insert(0, str(SOURCES[vendor] / "method"))
    if vendor == "cobweb":
        import cw_build as module
    else:
        import build as module
    assert Path(module.__file__).parent == SOURCES[vendor] / "method"
    # The only changed cleaning parameter is local to this process.
    module.cleaning.PUT_HIGH = 1.50
    return module


def task(job):
    vendor, stage, month = job
    try:
        mod = builder(vendor)
        if stage == "raw":
            mod.stage1(month)
        elif stage == "greeks":
            mod.stage2(month)
        else:
            mod.month_build(month)
        return None
    except Exception as error:
        # Print code locations only. Library errors can include fragments of a quote.
        return type(error).__name__, [(Path(f.filename).name, f.lineno)
                                     for f in traceback.extract_tb(error.__traceback__)]


def process(vendor, stage, months):
    jobs = [(vendor, stage, month) for month in months]
    with ProcessPoolExecutor(max_workers=3) as pool:
        # map preserves the job order even when workers finish out of order.
        for count, failed in enumerate(pool.map(task, jobs), 1):
            if failed:
                print("Stopped", vendor, stage, count, failed, flush=True)
                raise SystemExit(1)
            if count % 12 == 0 or count == len(jobs):
                print(vendor, stage, "months", count, "of", len(jobs), flush=True)


def prepare():
    assert Path.cwd() == ROOT
    BASE.mkdir(exist_ok=False)
    for vendor in SOURCES:
        folder = BASE / vendor
        for name in ["clean", "greeks", "log", "all"]:
            (folder / name).mkdir(parents=True)
        mod = builder(vendor)
        if vendor == "cobweb":
            mod.setup_rates()
            process(vendor, "raw", mod.months)
            # The original importer excludes a repeated chain only on its later dates.
            # Concatenate the monthly logs in calendar order, then flag repeats.
            logs = [mod.pd.read_csv(folder / "log" / (m + ".csv")) for m in mod.months]
            inventory = mod.pd.concat(logs, ignore_index=True)
            assert inventory.date.tolist() == mod.cal.Date.tolist()
            first = {}
            repeats = []
            for row in inventory.itertuples(index=False):  # one named record per day
                repeats.append(first.get(row.chain, ""))
                first.setdefault(row.chain, row.date)
            inventory["repeat_of"] = repeats
            assert len(inventory) - len(first) == 19
            inventory.to_csv(folder / "inventory.csv", index=False)
            process(vendor, "greeks", mod.months)
        else:
            mod.rates()
            months = [f"{year}-{month:02d}" for year in range(2010, 2013) for month in range(1, 13)]
            process(vendor, "both", months)


if __name__ == "__main__":
    prepare()
