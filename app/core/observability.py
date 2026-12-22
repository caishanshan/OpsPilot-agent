"""Observability module for the application."""

from langfuse import (
    Langfuse,
    get_client,
)
from langfuse.langchain import CallbackHandler

from app.core.config import settings
from app.core.logging import logger


def langfuse_init():
    """Initialize Langfuse."""
    if not settings.LANGFUSE_TRACING_ENABLED:
        logger.debug("langfuse_tracing_disabled")
        return

    langfuse = Langfuse(
        tracing_enabled=settings.LANGFUSE_TRACING_ENABLED,
        public_key=settings.LANGFUSE_PUBLIC_KEY,
        secret_key=settings.LANGFUSE_SECRET_KEY,
        host=settings.LANGFUSE_HOST,
        environment=settings.ENVIRONMENT.value,
        debug=settings.DEBUG,
    )

    try:
        if langfuse.auth_check():
            logger.debug("langfuse_auth_success")
        else:
            logger.warning("langfuse_auth_failure")
    except Exception:
        logger.exception("langfuse_auth_check_failed")


def get_langfuse_callback_handler() -> CallbackHandler:
    """Create a fresh Langfuse CallbackHandler for tracking LLM interactions."""
    return CallbackHandler(
        public_key=settings.LANGFUSE_PUBLIC_KEY or None,
        update_trace=True,
    )


def flush_langfuse() -> None:
    """Flush pending Langfuse spans to the server."""
    if settings.LANGFUSE_TRACING_ENABLED:
        get_client(public_key=settings.LANGFUSE_PUBLIC_KEY or None).flush()


langfuse_callback_handler = get_langfuse_callback_handler()
