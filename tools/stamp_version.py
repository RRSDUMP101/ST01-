"""CI: gives a build its own version, 0.1.<number of the run>: written into partlist_studio/__init__.py before the program
is packed (the .spec reads it from there), and to the next steps as APP_VERSION.

    python tools/stamp_version.py 361"""

import os
import re
import sys
from pathlib import Path

FILE = Path(__file__).resolve().parents[1] / "src" / "partlist_studio" / "__init__.py"


def stamp(text: str, number: int) -> tuple[str, str]:
    major, minor = re.search(r'^__version__ = "(\d+)\.(\d+)\.\d+"', text, re.M).groups()
    version = f"{major}.{minor}.{number}"
    return re.sub(r'^__version__ = ".*"', f'__version__ = "{version}"', text, count=1, flags=re.M), version


if __name__ == "__main__":
    new, version = stamp(FILE.read_text(encoding="utf-8"), int(sys.argv[1]))
    FILE.write_bytes(new.encode("utf-8"))
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as fh:
            fh.write(f"APP_VERSION={version}\n")
    print(version)
