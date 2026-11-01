"""Test FakeModel streaming support."""

import json

import httpx
import pytest


@pytest.mark.anyio
async def test_fakemodel_streams_content(fake_model):
    """FakeModel returns SSE chunks when stream=true."""
    fake_model.script = [{"content": "Hello world"}]

    async with httpx.AsyncClient() as client:
        async with client.stream(
            "POST",
            f"{fake_model.api_base}/chat/completions",
            json={"model": "fake", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        ) as response:
            chunks = []
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    chunks.append(json.loads(data))

    # Should have content chunks
    assert len(chunks) > 0
    # First chunk should have delta with content
    deltas = [c["choices"][0]["delta"] for c in chunks]
    content_parts = [d.get("content", "") for d in deltas]
    reconstructed = "".join(content_parts)
    assert "Hello world" in reconstructed


@pytest.mark.anyio
async def test_fakemodel_streams_tool_calls(fake_model):
    """FakeModel can stream tool_calls."""
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "id": "call_123",
                    "type": "function",
                    "function": {"name": "search", "arguments": '{"query": "test"}'},
                }
            ]
        }
    ]

    async with httpx.AsyncClient() as client:
        async with client.stream(
            "POST",
            f"{fake_model.api_base}/chat/completions",
            json={"model": "fake", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        ) as response:
            chunks = []
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    chunks.append(json.loads(data))

    # Should have tool_calls in delta
    assert len(chunks) > 0
    deltas = [c["choices"][0]["delta"] for c in chunks]
    tool_calls = [d.get("tool_calls") for d in deltas if "tool_calls" in d]
    assert len(tool_calls) > 0
    assert tool_calls[0][0]["function"]["name"] == "search"
