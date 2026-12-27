"""Explaining one command of a tutorial: a single model call, no tools and no chat.

An instructor generates explanations while writing (they review the text and it
is saved with the step); a student with the tutor asks for one where the step
has none. Nothing is stored here: the caller keeps the text. A question about a
command is not this: it goes to the tutor as a chat (``runner``).
"""

from __future__ import annotations

import asyncio

from config import Settings
from services.agent.llm import Message, ProviderError, make_provider
from services.agent.prompts import EXPLAIN, command_text

TIMEOUT_S = 120


async def explain_command(
    settings: Settings, command: str, before: list[str], *, tutor: bool
) -> str:
    """Markdown: what the command does, then a line per option."""
    provider = make_provider(settings, tutor=tutor)
    try:
        turn = await asyncio.wait_for(
            provider.complete(
                system=EXPLAIN,
                history=[Message("user", {"text": command_text(command, before)})],
                tools=[],
                on_event=lambda _kind, _text: None,
            ),
            timeout=TIMEOUT_S,
        )
    except TimeoutError as exc:
        raise ProviderError("The model took too long to answer; try again") from exc
    if turn.stop_reason == "refusal":
        raise ProviderError(turn.refusal or "The model declined to explain this command")
    text = turn.text.strip()
    if not text or turn.stop_reason == "max_tokens":
        raise ProviderError("The model gave no complete explanation; try again")
    return text
