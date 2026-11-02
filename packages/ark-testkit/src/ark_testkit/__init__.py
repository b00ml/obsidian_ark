"""Shared test fixtures for the extension packages (ark-bili, ark-article).

`StdioExtension` runs an extension as a subprocess and calls its tools over MCP stdio.
`FakeUpstream` is the fake HTTP server the extension's upstream root points at.
"""

from ark_testkit.stdio import StdioExtension
from ark_testkit.upstream import FakeUpstream, Request, Response

__all__ = ["FakeUpstream", "Request", "Response", "StdioExtension"]
