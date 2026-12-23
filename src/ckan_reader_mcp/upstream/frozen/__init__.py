"""A portal served from a recorded snapshot instead of over the network.

`FrozenPortal` answers any request to the six actions this project reads, not
only the ones that were recorded, and imitates the recorded portal down to its
error answers. It opens no connection.
"""

from ckan_reader_mcp.upstream.frozen.actions import FrozenPortal

__all__ = ["FrozenPortal"]
