"""Allow `python -m ckan_reader_mcp`."""

import sys

from ckan_reader_mcp.cli import main

if __name__ == "__main__":
    sys.exit(main())
