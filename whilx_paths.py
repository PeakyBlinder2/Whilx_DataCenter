"""whilx_paths.py - where the two Whilx repos are, from whichever of them this file runs in.

    Whilx_DataCenter  the data and the tools on it: logs store, performance maps, tire shapes, the analysis
                      (log_viewer and the tire tools are edited here), the online Data Center (cloud/)
    Whilx_Software    the dashboard (dash/), firmware, tools/Algo; it keeps a copy of the analysis
                      (to_software.py) so every log still gets its page offline

The two sit side by side in Software/ (beside LOGS/). WHILX_SOFTWARE / WHILX_DC point elsewhere when needed.
This file is one of the copies: the same text in both repos.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _repo(env, name, mark):
    if (HERE / mark).exists():
        return HERE
    return Path(os.environ.get(env) or HERE.parent / name).resolve()


SW = _repo("WHILX_SOFTWARE", "Whilx_Software", "dash")    # the software: dash/, tools/Algo, firmware
DC = _repo("WHILX_DC", "Whilx_DataCenter", "cloud")       # the Data Center: its data and tools
CACHE = SW / "dash" / "dc_cache"                          # what the software pulled from the online Data Center (dc_pull)


def have_dc():
    """The Data Center repo is on this computer (here, or beside the software)."""
    return (DC / "tools" / "DataCenter").is_dir()


def data_dir(x):
    """The Data Center's tools/<x> (Perf, TireShape): in the Data Center repo when it is on this computer, else
    the software's pulled copy (dash/dc_cache/<x>)."""
    return DC / "tools" / x if have_dc() else CACHE / x


def software_path():
    """The software's dash/ and tools/Algo on the import path (the analysis imports from both)."""
    for p in (SW / "dash", SW / "tools" / "Algo"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
