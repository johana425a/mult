"""A model's own thoughts, kept from one step of an answer to the next (ADR 0093).

OpenAI returns them encrypted, Claude signs them, and Gemini puts a signature on
the tool call. All three go on with a thought only when it comes back together
with the result of the tool that it led to. The Host writes a conversation down
in a form that knows none of them, so after each tool the model had to guess what
it had meant: GPT-6 wrote a number into the answer that its own calculation had
just ruled out. The thoughts therefore wait here, in memory, under the ids of
their tool calls. After a restart the model goes on without them, as before.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import re

#: All thoughts together, in characters. One step takes a few thousand.
LIMIT = 16_000_000
#: A connection that turns thoughts down this often in a row does not know them.
REFUSALS = 3


def count_on(calls, messages):
    """Give each of ``calls`` an id that is new in the conversation.

    Some services count their calls from zero again in every answer. The Host
    knows a call, and what became of it, by its id: after an edit that failed it
    refused every other one as the same call with other arguments. So the
    counting goes on where the conversation is.
    """
    taken = {call.get('id') for message in messages for call in message.get('tool_calls') or []}
    for call in calls:
        while call.id in taken:
            stem, number = re.fullmatch(r'(.*?)(\d{0,9})', call.id, re.ASCII | re.DOTALL).groups()
            call.id = f'{stem}{int(number) + 1}' if number else f'{call.id}_2'
        taken.add(call.id)


class KeptThoughts:
    def __init__(self):
        self._kept: OrderedDict[tuple, tuple[dict | None, list, int]] = OrderedDict()
        self._size = 0
        self._refusals = {}

    async def ask(self, model, messages, send):
        """The response to ``messages``, sent with what ``model`` thought on the way to them.

        Claude refuses a thought when anything before it has changed since, for
        example because the Host shortened the conversation. Nothing has been
        answered then, so the same request goes out once more without thoughts.
        """
        from integration.model_failures import failure_details
        history = self._give_back(model, messages)
        response = await send(history)
        if history != messages:
            if (response.finish_reason == 'error' and failure_details(
                    RuntimeError(response.content or ''))['code'] == 'model_request_rejected'):
                response = await send(messages)
                if response.finish_reason != 'error':
                    self._forget(model)
                    self._refusals[model] = self._refusals.get(model, 0) + 1
            elif response.finish_reason != 'error':
                self._refusals.pop(model, None)
        count_on(response.tool_calls, messages)
        self._keep(model, response)
        return response

    def _keep(self, model, response):
        from deeptutor.services.llm.provider_core.openai_responses import split_tool_call_id
        from deeptutor.services.session.provider_response_state import normalize_provider_response_state
        if not response.tool_calls or self._refusals.get(model, 0) >= REFUSALS:
            return
        items = (response.provider_specific_fields or {}).get('native_output_items') or []
        thoughts = [item for item in items if item.get('type') == 'reasoning']
        asked = {split_tool_call_id(call.id)[0] for call in response.tool_calls}
        # OpenAI does not store a thought for us, so one without its content is
        # unknown to it, and it refuses a call that no result answers.
        if (not thoughts or not all(item.get('encrypted_content') for item in thoughts)
                or asked != {item.get('call_id') for item in items if item.get('type') == 'function_call'}):
            items = []
        state = normalize_provider_response_state(
            {'responses_output_items': items, 'thinking_blocks': response.thinking_blocks})
        signatures = [call.extra_content for call in response.tool_calls]
        if state is None and not any(signatures):
            return
        key = model, tuple(str(call.id) for call in response.tool_calls)
        self._drop(key)
        size = len(json.dumps([state, signatures]))
        self._kept[key] = state, signatures, size
        self._size += size
        while self._size > LIMIT:
            self._drop(next(iter(self._kept)))

    def _give_back(self, model, messages):
        """``messages`` with the thoughts of the answer that is being written.

        Earlier answers go without: their part of the conversation may have
        been shortened since.
        """
        start = max((index for index, item in enumerate(messages) if item.get('role') == 'user'), default=-1)
        result = list(messages)
        for index in range(start + 1, len(messages)):
            calls = messages[index].get('tool_calls') or []
            kept = self._kept.get((model, tuple(str(call.get('id')) for call in calls)))
            if not kept:
                continue
            state, signatures, _ = kept
            result[index] = {**messages[index], 'tool_calls': [
                {**call, 'extra_content': signature} if signature else call
                for call, signature in zip(calls, signatures)]}
            if state:
                result[index]['_provider_response_state'] = state
        return result

    def _forget(self, model):
        for key in [key for key in self._kept if key[0] == model]:
            self._drop(key)

    def _drop(self, key):
        if key in self._kept:
            self._size -= self._kept.pop(key)[2]
