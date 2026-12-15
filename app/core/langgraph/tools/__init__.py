"""LangGraph tools for enhanced language model capabilities.

This package contains custom tools that can be used with LangGraph to extend
the capabilities of language models. Currently includes tools for web search
and other external integrations.
"""

from langchain_core.tools.base import BaseTool

from .ask_human import ask_human
from .create_refund_ticket import create_refund_ticket
from .mysql_query import mysql_query_tool

tools: list[BaseTool] = [mysql_query_tool, create_refund_ticket, ask_human]
