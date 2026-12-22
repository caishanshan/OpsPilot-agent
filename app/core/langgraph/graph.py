"""This file contains the LangGraph Agent/workflow and interactions with the LLM."""

import asyncio
import json
from typing import (
    Any,
    AsyncGenerator,
    Optional,
)
from urllib.parse import quote_plus

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    ToolMessage,
    convert_to_openai_messages,
)
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import (
    END,
    StateGraph,
)
from langchain_core.runnables.config import RunnableConfig
from langgraph.graph.state import (
    Command,
    CompiledStateGraph,
)
from langgraph.types import (
    RetryPolicy,
    StateSnapshot,
)
from psycopg import (
    AsyncConnection,
    sql,
)
from psycopg.rows import (
    DictRow,
    dict_row,
)
from psycopg_pool import AsyncConnectionPool

from app.core.config import settings
from app.core.langgraph.tools import tools
from app.core.logging import logger
from app.core.metrics import llm_inference_duration_seconds
from app.core.observability import (
    flush_langfuse,
    get_langfuse_callback_handler,
)
from app.core.prompts import load_system_prompt
from app.schemas import (
    GraphState,
    Message,
)
from app.services.llm import llm_service
from app.services.memory import memory_service
from app.utils import (
    dump_messages,
    extract_text_content,
    prepare_messages,
    process_llm_response,
)
from app.utils.tasks import create_background_task

PostgresConnPool = AsyncConnectionPool[AsyncConnection[DictRow]]


class LangGraphAgent:
    """Manages the LangGraph Agent/workflow and interactions with the LLM.

    This class handles the creation and management of the LangGraph workflow,
    including LLM interactions, database connections, and response processing.
    """

    def __init__(self):
        """Initialize the LangGraph Agent with necessary components."""
        # Use the LLM service with tools bound
        self.llm_service = llm_service
        self.llm_service.bind_tools(tools)
        self.tools_by_name = {tool.name: tool for tool in tools}
        self._connection_pool: Optional[PostgresConnPool] = None
        self._graph: Optional[CompiledStateGraph] = None
        logger.info(
            "langgraph_agent_initialized",
            model=settings.DEFAULT_LLM_MODEL,
            environment=settings.ENVIRONMENT.value,
        )

    async def _get_connection_pool(self) -> PostgresConnPool:
        """Get a PostgreSQL connection pool using environment-specific settings.

        Returns:
            AsyncConnectionPool: The open connection pool.

        Raises:
            Exception: If the pool cannot be created, in every environment.
        """
        if self._connection_pool is None:
            try:
                # Configure pool size based on environment
                max_size = settings.POSTGRES_POOL_SIZE

                connection_url = (
                    "postgresql://"
                    f"{quote_plus(settings.POSTGRES_USER)}:{quote_plus(settings.POSTGRES_PASSWORD)}"
                    f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{settings.POSTGRES_DB}"
                )

                self._connection_pool = AsyncConnectionPool(
                    connection_url,
                    open=False,
                    max_size=max_size,
                    kwargs={
                        "autocommit": True,
                        "connect_timeout": 5,
                        "prepare_threshold": None,
                        "row_factory": dict_row,
                    },
                )
                await self._connection_pool.open()
                logger.info("connection_pool_created", max_size=max_size, environment=settings.ENVIRONMENT.value)
            except Exception as e:
                logger.exception(
                    "connection_pool_creation_failed", error=str(e), environment=settings.ENVIRONMENT.value
                )
                # Never degrade silently: the checkpointer is the only store for
                # conversation history and HITL resume state. Serving without it
                # loses data rather than surfacing an outage.
                raise e
        return self._connection_pool

    async def _chat(self, state: GraphState, config: RunnableConfig) -> Command:
        """Process the chat state and generate a response.

        Args:
            state (GraphState): The current state of the conversation.
            config (RunnableConfig): The runnable configuration for this invocation.

        Returns:
            Command: Command object with updated state and next node to execute.
        """
        # Get the current LLM instance for metrics
        current_llm = self.llm_service.get_llm()
        model_name = (
            current_llm.model_name
            if current_llm and hasattr(current_llm, "model_name")
            else settings.DEFAULT_LLM_MODEL
        )

        username = config.get("metadata", {}).get("username")
        thread_id = config.get("configurable", {}).get("thread_id")
        SYSTEM_PROMPT = load_system_prompt(username=username, long_term_memory=state.long_term_memory)

        # Prepare messages with system prompt
        messages = prepare_messages(state.messages, SYSTEM_PROMPT)

        try:
            # Use LLM service with automatic retries and circular fallback
            with llm_inference_duration_seconds.labels(model=model_name).time():
                response_message = await self.llm_service.call(dump_messages(messages))

            # Process response to handle structured content blocks
            response_message = process_llm_response(response_message)

            logger.info(
                "llm_response_generated",
                session_id=thread_id,
                model=model_name,
                environment=settings.ENVIRONMENT.value,
            )

            # Determine next node based on whether there are tool calls
            if isinstance(response_message, AIMessage) and response_message.tool_calls:
                goto = "tool_call"
            else:
                goto = END

            return Command(update={"messages": [response_message]}, goto=goto)
        except Exception as e:
            logger.error(
                "llm_call_failed_all_models",
                session_id=thread_id,
                error=str(e),
                environment=settings.ENVIRONMENT.value,
            )
            raise Exception(f"failed to get llm response after trying all models: {str(e)}")

    # Define our tool node
    async def _tool_call(self, state: GraphState) -> Command:
        """Process tool calls with SQL self-correction tracking and output compression.

        Args:
            state: The current agent state containing messages and tool calls.

        Returns:
            Command: Command object with updated messages, retry state, and routing back to chat.
        """
        tool_calls = state.messages[-1].tool_calls
        max_tool_chars = 12000

        async def _execute_tool(tool_call: dict) -> ToolMessage:
            tool_result = await self.tools_by_name[tool_call["name"]].ainvoke(tool_call["args"])
            content = str(tool_result)
            # Context compression: truncate oversized SQL outputs to prevent token bloat
            if len(content) > max_tool_chars:
                content = content[:max_tool_chars] + "\n...[结果过长已截断压缩，请在 SQL 中补充筛选条件或更小的 LIMIT]"
            return ToolMessage(
                content=content,
                name=tool_call["name"],
                tool_call_id=tool_call["id"],
            )

        # Execute tool calls concurrently when multiple are requested
        if len(tool_calls) == 1:
            outputs = [await _execute_tool(tool_calls[0])]
        else:
            outputs = list(await asyncio.gather(*[_execute_tool(tc) for tc in tool_calls]))

        # Track consecutive SQL errors for Self-Correction circuit breaking
        sql_retry_count = state.sql_retry_count
        last_sql_error = state.last_sql_error
        for msg in outputs:
            if msg.name == "mysql_query_tool":
                text = str(msg.content)
                if text.startswith("[SQL_ERROR]"):
                    sql_retry_count += 1
                    last_sql_error = text
                    if sql_retry_count > 2:
                        msg.content = (
                            f"{text}\n\n[CIRCUIT_BREAKER] SQL 连续自修正重试已超过 2 次仍失败，"
                            "请立即停止调用 mysql_query_tool，向用户如实说明查询失败原因。"
                        )
                elif not text.startswith("[SECURITY_BLOCKED]"):
                    sql_retry_count = 0
                    last_sql_error = ""

        return Command(
            update={
                "messages": outputs,
                "sql_retry_count": sql_retry_count,
                "last_sql_error": last_sql_error,
            },
            goto="chat",
        )

    async def create_graph(self) -> CompiledStateGraph:
        """Create and configure the LangGraph workflow.

        Returns:
            CompiledStateGraph: The configured LangGraph instance, always with a checkpointer.

        Raises:
            Exception: If the graph cannot be built, in every environment.
        """
        if self._graph is None:
            try:
                graph_builder = StateGraph(GraphState)
                graph_builder.add_node("chat", self._chat, destinations=("tool_call", END))
                graph_builder.add_node(
                    "tool_call",
                    self._tool_call,
                    destinations=("chat",),
                    retry_policy=RetryPolicy(max_attempts=3),
                )
                graph_builder.set_entry_point("chat")
                graph_builder.set_finish_point("chat")

                # Raises if the pool cannot be created — no checkpointer, no service.
                connection_pool = await self._get_connection_pool()
                checkpointer = AsyncPostgresSaver(connection_pool)
                await checkpointer.setup()

                self._graph = graph_builder.compile(
                    checkpointer=checkpointer, name=f"{settings.PROJECT_NAME} Agent ({settings.ENVIRONMENT.value})"
                )

                logger.info(
                    "graph_created",
                    graph_name=f"{settings.PROJECT_NAME} Agent",
                    environment=settings.ENVIRONMENT.value,
                    has_checkpointer=checkpointer is not None,
                )
            except Exception as e:
                logger.exception("graph_creation_failed", error=str(e), environment=settings.ENVIRONMENT.value)
                raise e

        return self._graph

    async def _get_graph(self) -> CompiledStateGraph:
        """Return the compiled graph, creating it on first access.

        Raises:
            Exception: Propagated from ``create_graph()`` when initialisation
                fails. Callers can rely on the return being non-``None``.
        """
        if self._graph is None:
            self._graph = await self.create_graph()
        return self._graph

    async def get_response(
        self,
        messages: list[Message],
        session_id: str,
        user_id: Optional[str] = None,
        username: Optional[str] = None,
    ) -> list[Message]:
        """Get a response from the LLM.

        Args:
            messages (list[Message]): The messages to send to the LLM.
            session_id (str): The session ID for the conversation.
            user_id (Optional[str]): The user ID for the conversation.
            username (Optional[str]): The display name of the user.

        Returns:
            list[Message]: The response from the LLM.
        """
        graph = await self._get_graph()
        callbacks: list[BaseCallbackHandler] = (
            [get_langfuse_callback_handler()] if settings.LANGFUSE_TRACING_ENABLED else []
        )
        config: RunnableConfig = {
            "configurable": {"thread_id": session_id},
            "callbacks": callbacks,
            "metadata": {
                "user_id": user_id,
                "username": username,
                "session_id": session_id,
                "environment": settings.ENVIRONMENT.value,
                "debug": settings.DEBUG,
            },
        }

        try:
            # Run state check and memory search concurrently to save 200-500ms
            state, relevant_memory = await asyncio.gather(
                graph.aget_state(config),
                memory_service.search(user_id, messages[-1].content),
            )

            if state.next:
                logger.info("resuming_interrupted_graph", session_id=session_id, next_nodes=state.next)
                response = await graph.ainvoke(
                    Command(resume=messages[-1].content),
                    config=config,
                )
            else:
                relevant_memory = relevant_memory or "No relevant memory found."
                response = await graph.ainvoke(
                    input={"messages": dump_messages(messages), "long_term_memory": relevant_memory},
                    config=config,
                )

            # Check if the graph was interrupted during this invocation
            state = await graph.aget_state(config)
            if state.next:
                interrupt_value = state.tasks[0].interrupts[0].value if state.tasks else "Waiting for input."
                display_text = (
                    interrupt_value.get("message", str(interrupt_value))
                    if isinstance(interrupt_value, dict)
                    else str(interrupt_value)
                )
                logger.info("graph_interrupted", session_id=session_id, interrupt_value=display_text)
                return [Message(role="assistant", content=display_text)]

            create_background_task(memory_service.add(user_id, response["messages"]))
            create_background_task(asyncio.to_thread(flush_langfuse))
            return self.__process_messages(response["messages"])
        except GraphInterrupt:
            state = await graph.aget_state(config)
            interrupt_value = state.tasks[0].interrupts[0].value if state.tasks else "Waiting for input."
            display_text = (
                interrupt_value.get("message", str(interrupt_value))
                if isinstance(interrupt_value, dict)
                else str(interrupt_value)
            )
            logger.info("graph_interrupted", session_id=session_id, interrupt_value=display_text)
            return [Message(role="assistant", content=display_text)]
        except Exception as e:
            logger.exception("get_response_failed", error=str(e), session_id=session_id)
            raise

    async def resume_interrupted(
        self,
        resume_payload: dict,
        session_id: str,
        user_id: Optional[str] = None,
        username: Optional[str] = None,
    ) -> list[Message]:
        """Resume an interrupted Human-in-the-loop graph with structured approval payload."""
        graph = await self._get_graph()
        callbacks: list[BaseCallbackHandler] = (
            [get_langfuse_callback_handler()] if settings.LANGFUSE_TRACING_ENABLED else []
        )
        config: RunnableConfig = {
            "configurable": {"thread_id": session_id},
            "callbacks": callbacks,
            "metadata": {
                "user_id": user_id,
                "username": username,
                "session_id": session_id,
                "environment": settings.ENVIRONMENT.value,
                "debug": settings.DEBUG,
            },
        }
        state = await graph.aget_state(config)
        if not state.next:
            raise ValueError("当前会话没有待审批的挂起任务。")

        response = await graph.ainvoke(Command(resume=resume_payload), config=config)
        create_background_task(memory_service.add(user_id, response["messages"]))
        await asyncio.to_thread(flush_langfuse)
        return self.__process_messages(response["messages"])

    async def get_stream_response(
        self,
        messages: list[Message],
        session_id: str,
        user_id: Optional[str] = None,
        username: Optional[str] = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Get structured streaming events (steps, tool calls, tokens, HITL) from the LangGraph workflow."""
        callbacks: list[BaseCallbackHandler] = (
            [get_langfuse_callback_handler()] if settings.LANGFUSE_TRACING_ENABLED else []
        )
        config: RunnableConfig = {
            "configurable": {"thread_id": session_id},
            "callbacks": callbacks,
            "metadata": {
                "user_id": user_id,
                "username": username,
                "session_id": session_id,
                "environment": settings.ENVIRONMENT.value,
                "debug": settings.DEBUG,
            },
        }
        graph = await self._get_graph()

        try:
            yield {"event_type": "step", "step": 1, "content": "正在理解需求并规划执行路径..."}

            state, relevant_memory = await asyncio.gather(
                graph.aget_state(config),
                memory_service.search(user_id, messages[-1].content),
            )

            if state.next:
                logger.info("resuming_interrupted_graph_stream", session_id=session_id, next_nodes=state.next)
                graph_input = Command(resume=messages[-1].content)
            else:
                relevant_memory = relevant_memory or "No relevant memory found."
                graph_input = {"messages": dump_messages(messages), "long_term_memory": relevant_memory}

            async for mode, chunk in graph.astream(
                graph_input,
                config,
                stream_mode=["messages", "updates"],
            ):
                if mode == "messages":
                    token, _ = chunk
                    if not isinstance(token, (AIMessage, AIMessageChunk)):
                        continue
                    # Skip intermediate tool-calling prelude chunks to keep final answer clean
                    if getattr(token, "tool_calls", None) or getattr(token, "tool_call_chunks", None):
                        continue
                    text = extract_text_content(token.content)
                    if text:
                        yield {"event_type": "token", "step": 3, "content": text}
                elif mode == "updates" and isinstance(chunk, dict):
                    if "chat" in chunk and chunk["chat"]:
                        chat_msgs = chunk["chat"].get("messages", [])
                        if chat_msgs and isinstance(chat_msgs[-1], AIMessage) and chat_msgs[-1].tool_calls:
                            for tc in chat_msgs[-1].tool_calls:
                                tool_name = tc.get("name", "unknown")
                                yield {
                                    "event_type": "tool_call",
                                    "step": 2,
                                    "content": f"正在调用工具 `{tool_name}`...",
                                    "tool_info": {"name": tool_name, "args": tc.get("args", {})},
                                }
                    elif "tool_call" in chunk and chunk["tool_call"]:
                        tool_msgs = chunk["tool_call"].get("messages", [])
                        for tm in tool_msgs:
                            if not isinstance(tm, ToolMessage):
                                continue
                            raw_text = str(tm.content)
                            info: dict[str, Any] = {"name": tm.name}
                            if raw_text.startswith("{"):
                                try:
                                    parsed = json.loads(raw_text)
                                    if isinstance(parsed, dict):
                                        info.update(parsed)
                                except json.JSONDecodeError:
                                    info["raw"] = raw_text[:400]
                            else:
                                info["raw"] = raw_text[:400]
                            yield {
                                "event_type": "tool_result",
                                "step": 2,
                                "content": f"工具 `{tm.name}` 执行完成",
                                "tool_info": info,
                            }

            # After streaming completes, check for interrupt or update memory
            state = await graph.aget_state(config)
            if state.next:
                interrupt_value = state.tasks[0].interrupts[0].value if state.tasks else "Waiting for input."
                display_text = (
                    interrupt_value.get("message", str(interrupt_value))
                    if isinstance(interrupt_value, dict)
                    else str(interrupt_value)
                )
                logger.info("graph_interrupted_stream", session_id=session_id, interrupt_value=display_text)
                yield {
                    "event_type": "approval_required",
                    "step": 3,
                    "content": display_text,
                    "approval": interrupt_value if isinstance(interrupt_value, dict) else {"message": display_text},
                }
            elif state.values and "messages" in state.values:
                create_background_task(memory_service.add(user_id, state.values["messages"]))
            await asyncio.to_thread(flush_langfuse)
        except GraphInterrupt:
            state = await graph.aget_state(config)
            interrupt_value = state.tasks[0].interrupts[0].value if state.tasks else "Waiting for input."
            display_text = (
                interrupt_value.get("message", str(interrupt_value))
                if isinstance(interrupt_value, dict)
                else str(interrupt_value)
            )
            logger.info("graph_interrupted_stream", session_id=session_id, interrupt_value=display_text)
            yield {
                "event_type": "approval_required",
                "step": 3,
                "content": display_text,
                "approval": interrupt_value if isinstance(interrupt_value, dict) else {"message": display_text},
            }
        except Exception as stream_error:
            logger.exception("stream_processing_failed", error=str(stream_error), session_id=session_id)
            raise stream_error

    async def get_chat_history(self, session_id: str) -> list[Message]:
        """Get the chat history for a given thread ID.

        Args:
            session_id (str): The session ID for the conversation.

        Returns:
            list[Message]: The chat history.
        """
        graph = await self._get_graph()

        config: RunnableConfig = {"configurable": {"thread_id": session_id}}
        state: StateSnapshot = await graph.aget_state(config=config)
        return self.__process_messages(state.values["messages"]) if state.values else []

    def __process_messages(self, messages: list[BaseMessage]) -> list[Message]:
        openai_style_messages = convert_to_openai_messages(messages)
        # keep just assistant and user messages
        return [
            Message(role=message["role"], content=str(message["content"]))
            for message in openai_style_messages
            if message["role"] in ["assistant", "user"] and message["content"]
        ]

    async def clear_chat_history(self, session_id: str) -> None:
        """Clear all chat history for a given thread ID.

        Args:
            session_id: The ID of the session to clear history for.

        Raises:
            Exception: If there's an error clearing the chat history.
        """
        try:
            # Make sure the pool is initialized in the current event loop
            conn_pool = await self._get_connection_pool()
            if conn_pool is None:
                raise RuntimeError("connection pool unavailable; cannot clear chat history")

            # Batch all DELETEs in a single pipeline round-trip
            async with conn_pool.connection() as conn:
                async with conn.pipeline():
                    for table in settings.CHECKPOINT_TABLES:
                        await conn.execute(
                            sql.SQL("DELETE FROM {} WHERE thread_id = %s").format(sql.Identifier(table)),
                            (session_id,),
                        )
                logger.info(
                    "checkpoint_tables_cleared_for_session",
                    tables=settings.CHECKPOINT_TABLES,
                    session_id=session_id,
                )

        except Exception as e:
            logger.error(
                "clear_chat_history_operation_failed",
                session_id=session_id,
                error=str(e),
            )
            raise
