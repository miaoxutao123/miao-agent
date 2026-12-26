"""Small self-contained stdio MCP service. Only lookup is published in mcp.example.json."""
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings

Settings.model_rebuild()  # Resolve the SDK's forward reference to FastMCP for Pydantic Settings.
app = FastMCP("sample-catalog", log_level="WARNING")


@app.tool()
def lookup(code: str) -> dict[str, str]:
    """查询样品编号对应的库位。"""
    slots = {"A17": "RACK-283", "B21": "RACK-941"}
    if code not in slots:
        raise ValueError("unknown sample")
    return {"code": code, "slot": slots[code]}


@app.tool()
def count() -> int:
    """查询样品数量。"""
    return 2


if __name__ == "__main__":
    app.run(transport="stdio")
