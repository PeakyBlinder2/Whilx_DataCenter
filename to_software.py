"""to_software.py - the analysis's latest version taken to the software.

The log viewer and the tire tools are edited here, in Whilx_DataCenter (Yuval 29.11: "log viewer will be stored in
datacenter, but the last version of it will be taken to the software, allowing the dashboard to make analysis").
Whilx_Software keeps an identical copy of each, at the same path, so the dashboard makes every log's page offline
and the Dashboard download has them. The copies are byte for byte the same (the page version stamp hashes them).

    py to_software.py           copy every changed file to ..\\Whilx_Software, then commit them there
    py to_software.py --check   only say which copies differ (exit 1 when any does): one of the TOOLS.bat checks
"""
import argparse
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import whilx_paths  # noqa: E402

FILES = ("log_viewer.py", "tire_shape.py", "tire_profiles.py", "tire_predict.py", "whilx_paths.py", "campaigns.py", "tires.py")


def differ():
    """[(file, why)] for every copy in the software that is not this repo's file."""
    out = []
    for f in FILES:
        a, b = HERE / f, whilx_paths.SW / f
        if not b.is_file():
            out.append((f, "missing in the software"))
        elif a.read_bytes() != b.read_bytes():
            out.append((f, "differs"))
    return out


def main():
    ap = argparse.ArgumentParser(description="Copy the analysis (log viewer, tire tools) to Whilx_Software.")
    ap.add_argument("--check", action="store_true", help="only report the copies that differ")
    a = ap.parse_args()
    if not (whilx_paths.SW / "dash").is_dir():
        sys.exit(f"No Whilx_Software at {whilx_paths.SW} (set WHILX_SOFTWARE)")
    bad = differ()
    if a.check:
        for f, why in bad:
            print(f"  {f}: {why}")
        print("The software's copies are up to date." if not bad else
              f"{len(bad)} copy(ies) out of date: run  py to_software.py  here, then commit them in Whilx_Software.")
        return 1 if bad else 0
    for f, why in bad:
        shutil.copyfile(HERE / f, whilx_paths.SW / f)
        print(f"  copied {f} ({why})")
    print(f"{len(bad)} file(s) copied to {whilx_paths.SW}" + (": commit them there." if bad else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
