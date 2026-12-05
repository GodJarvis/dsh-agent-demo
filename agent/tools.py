"""提供给 Harness 的通用 MCP 工具，可在这里添加业务工具。"""

from datetime import datetime
from decimal import Decimal
from operator import add, mul, sub, truediv
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mcp.server.fastmcp import FastMCP

server = FastMCP("general")


@server.tool()
def current_time(timezone: str = "Asia/Shanghai") -> str:
    """Return the current date and time in an IANA time zone, including UTC offset."""
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("请提供有效的 IANA 时区，例如 Asia/Shanghai 或 UTC") from exc
    return datetime.now(zone).isoformat(timespec="seconds")


@server.tool()
def calculate(
    operation: Literal["add", "subtract", "multiply", "divide"], left: str, right: str
) -> str:
    """Calculate one decimal arithmetic operation. Supply both numbers as strings."""
    if max(len(left), len(right)) > 64:
        raise ValueError("每个操作数最多 64 个字符")
    a, b = Decimal(left), Decimal(right)
    if not (a.is_finite() and b.is_finite()):
        raise ValueError("请输入有限数值")
    operations = {"add": add, "subtract": sub, "multiply": mul, "divide": truediv}
    return str(operations[operation](a, b))


if __name__ == "__main__":
    server.run(transport="stdio")
