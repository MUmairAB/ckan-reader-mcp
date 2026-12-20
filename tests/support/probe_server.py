"""A one-tool server used to pin down the SDK behaviour the project relies on.

Run as a script, it serves over stdio, so a test can start it as a subprocess.
"""

from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

INTERNAL_DETAIL = "internal detail that must not reach a client"


class Echo(BaseModel):
    """What the probe tool returns."""

    text: str = Field(description="The text that was sent, repeated.")
    length: int = Field(description="Number of characters in the returned text.")


def build_probe_server() -> MCPServer:
    """Create a server with one well-behaved tool and one that crashes."""
    server = MCPServer("probe", version="0.0.0", log_level=None)

    @server.tool(
        title="Echo text",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def echo(text: str, repeat: Annotated[int, Field(ge=1, le=3)] = 1) -> Echo:
        """Return the text, repeated, with its length."""
        if not text:
            raise ToolError("text must not be empty; pass at least one character.")
        repeated = text * repeat
        return Echo(text=repeated, length=len(repeated))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def crash() -> Echo:
        """Fail with an error the tool did not anticipate."""
        raise RuntimeError(INTERNAL_DETAIL)

    return server


if __name__ == "__main__":
    build_probe_server().run("stdio")
