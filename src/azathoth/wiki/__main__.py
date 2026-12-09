"""Write the published schemas of the wiki's judge and weigher (ADR 0168).

`python -m azathoth.wiki docs/schemas` writes them into `docs/schemas`.
"""

import sys
from pathlib import Path

from azathoth.wiki.contracts import write_schemas


def main(
    arguments: list[str],
) -> int:
    """Write the schemas into the directory named, `docs/schemas` by default."""

    for written in write_schemas(Path(arguments[0] if arguments else "docs/schemas")):
        print(written)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
