"""Run the tool server over stdio so any MCP-compatible client can use it: python -m civic_agent.mcp_server

This exposes only the citizen-role tool surface of a fresh in-memory database; it is a demonstration entry point.
"""
from .db import Database
from .retrieval import KnowledgeBase
from .tools import build_server

if __name__ == "__main__":
    build_server(Database(), KnowledgeBase(), "stdio").serve()
