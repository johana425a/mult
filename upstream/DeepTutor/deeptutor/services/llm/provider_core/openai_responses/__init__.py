"""Shared helpers for Responses API providers."""

from .converters import (
    add_chat_settings,
    conversation_body,
    convert_messages,
    convert_tool_choice,
    convert_tools,
    convert_user_message,
    split_tool_call_id,
    without_answer_format,
)
from .parsing import (
    FINISH_REASON_MAP,
    ToolArgsDeltaHook,
    consume_sdk_stream,
    consume_sse,
    iter_sse,
    map_finish_reason,
    parse_response_output,
    provider_fields,
)

__all__ = [
    "add_chat_settings",
    "conversation_body",
    "convert_messages",
    "convert_tool_choice",
    "convert_tools",
    "convert_user_message",
    "split_tool_call_id",
    "without_answer_format",
    "iter_sse",
    "consume_sse",
    "consume_sdk_stream",
    "map_finish_reason",
    "parse_response_output",
    "provider_fields",
    "FINISH_REASON_MAP",
    "ToolArgsDeltaHook",
]
