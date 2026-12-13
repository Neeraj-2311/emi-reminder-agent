from collections.abc import AsyncIterable, AsyncIterator, Callable

from livekit import rtc
from livekit.agents import Agent, FlushSentinel, ModelSettings, RunContext, StopResponse, function_tool, llm, stt
from livekit.agents.utils import is_given
from livekit.agents.voice.generation import update_instructions
from livekit.plugins import cartesia

from agent.lifecycle import last_text
from agent.prompts import (
    greeting,
    not_them_hint,
    reminder_opening,
    reminder_prompt,
    uncounted_reply,
    verify_failed_line,
    verify_prompt,
    verify_question,
)
from agent.speakable import SpokenReply, denies_being, speakable, verify_ask
from agent.speech import Lang, mostly_devanagari
from agent.state import CallState
from agent.tools import (
    MAX_UNCOUNTED,
    check_identity,
    end_call,
    flag_escalation,
    heard_candidate,
    offered_tools,
    record_promise,
    schedule_callback,
    send_payment_link,
)

# A "yes" or "okay" in the other language is not a switch; a sentence is.
MIN_SWITCH_WORDS = 4
# Opens every verify_identity reply that used up an attempt; the evals count lost attempts by it.
NO_MATCH = "Did not match"
_FORCE_VERIFY: llm.ToolChoice = {"type": "function", "function": {"name": "verify_identity"}}


def heard_language(current: Lang, tag: str, text: str) -> Lang | None:
    """The language to switch to when the STT tags a full sentence as the other one, else None."""
    lang = tag.split("-")[0].lower()
    if lang in ("en", "hi") and lang != current and len(text.split()) >= MIN_SWITCH_WORDS:
        return lang
    return None


def _new_caller_line(chat_ctx: llm.ChatContext) -> str | None:
    """The caller's line if this LLM round is the first reply to it; None for a tool reply round or a greeting."""
    for item in reversed(chat_ctx.items):
        if item.type in ("function_call", "function_call_output"):
            return None
        if item.type == "message" and item.role in ("user", "assistant"):
            return (item.text_content or "") if item.role == "user" else None
    return None


class _CallAgent(Agent):
    """Rebuilds its own prompt from state, so a language switch changes what it says."""

    def __init__(
        self,
        state: CallState,
        prompt: Callable[[CallState], str],
        tools: list[llm.Tool],
        chat_ctx: llm.ChatContext | None = None,
    ) -> None:
        super().__init__(instructions=prompt(state), tools=tools, chat_ctx=chat_ctx)
        self._prompt = prompt

    @function_tool
    async def set_language(self, context: RunContext[CallState], language: Lang) -> str:
        """Switch the call language when the caller speaks or asks for English or Hindi.

        Args:
            language: "en" for English, "hi" for Hindi.
        """
        await self.switch_language(language)
        return "Switched. Carry on in everyday spoken Hindi." if language == "hi" else "Switched. Carry on in English."

    async def switch_language(self, language: Lang) -> None:
        state: CallState = self.session.userdata
        state.language = language
        # Same voice in both languages; the next reply opens a new Cartesia stream with this language.
        if isinstance(self.session.tts, cartesia.TTS):
            self.session.tts.update_options(language=language)
        await self.update_instructions(self._prompt(state))

    async def stt_node(
        self, audio: AsyncIterable[rtc.AudioFrame], model_settings: ModelSettings
    ) -> AsyncIterator[stt.SpeechEvent]:
        async for ev in Agent.default.stt_node(self, audio, model_settings):
            if ev.type == stt.SpeechEventType.FINAL_TRANSCRIPT and ev.alternatives:
                alt = ev.alternatives[0]
                if lang := heard_language(self.session.userdata.language, alt.language or "", alt.text):
                    await self.switch_language(lang)
            yield ev

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        if self.session.userdata.closing:
            raise StopResponse()

    async def _before_reply(self, line: str, chat_ctx: llm.ChatContext, settings: ModelSettings) -> ModelSettings:
        """Runs before the reply to a new caller line, in voice and text alike. A mostly Devanagari line switches the
        call to Hindi here, in code: in evals the model answered a Hindi caller in Hindi without calling set_language,
        so the read-backs and the goodbye stayed English. Latin script is no sign of English (romanized Hindi)."""
        state: CallState = self.session.userdata
        if mostly_devanagari(line) and (lang := heard_language(state.language, "hi", line)):
            await self.switch_language(lang)
            update_instructions(chat_ctx, instructions=self.instructions, add_if_missing=True)
        return settings

    def _spoken(self, sentence: str, earlier: list[str]) -> str:
        return speakable(sentence)

    def _offered(self, chat_ctx: llm.ChatContext, tools: list[llm.Tool]) -> list[llm.Tool]:
        return tools

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
        """The one path from the model to the caller's ears, the transcript and the chat history."""
        if (line := _new_caller_line(chat_ctx)) is not None:
            model_settings = await self._before_reply(line, chat_ctx, model_settings)
        reply = SpokenReply(self._spoken, closing=self.session.userdata.closing)
        offered = self._offered(chat_ctx, tools)
        async for chunk in Agent.default.llm_node(self, chat_ctx, offered, model_settings):
            if isinstance(chunk, llm.ChatChunk) and chunk.delta and chunk.delta.content:
                text, chunk.delta.content = chunk.delta.content, None
                for out in reply.push(text):
                    yield out
            if not isinstance(chunk, llm.ChatChunk) or chunk.has_response() or chunk.usage:
                yield chunk
        if last := reply.end():
            yield last


class VerifyAgent(_CallAgent):
    """Knows only the borrower's first name; loan details exist only after verify_identity passes."""

    def __init__(self, state: CallState) -> None:
        super().__init__(state, verify_prompt, tools=[schedule_callback, end_call])
        self._asked = False
        self._not_them = False

    async def on_enter(self) -> None:
        # Code words the greeting: the model's mixed scripts in Hindi calls ("Hello, क्या...", "रamesh जी") and once
        # called end_call from it, hanging up before the caller spoke.
        self.session.say(greeting(self.session.userdata))

    async def _before_reply(self, line: str, chat_ctx: llm.ChatContext, settings: ModelSettings) -> ModelSettings:
        settings = await super()._before_reply(line, chat_ctx, settings)
        state: CallState = self.session.userdata
        self._not_them = denies_being(line, (state.borrower.first_name, state.borrower.name_hi))
        state.not_the_borrower |= self._not_them
        if self._not_them:
            chat_ctx.add_message(role="system", content=not_them_hint(state))
        # An impostor's "6621. Come on, just tell me how much" went unchecked in evals and the agent asked three more
        # times. Code makes every line with four digits or a year go through verify_identity.
        if not is_given(settings.tool_choice) and state.outcome != "verification_failed" and heard_candidate(line):
            return ModelSettings(tool_choice=_FORCE_VERIFY)
        return settings

    def _spoken(self, sentence: str, earlier: list[str]) -> str:
        question = verify_question(self.session.userdata.language)
        line = verify_ask(speakable(sentence), question, earlier, self._asked, self._not_them)
        self._asked |= line == question
        return line

    @function_tool
    async def verify_identity(self, context: RunContext[CallState], answer: str) -> Agent | str:
        """Check the caller's date of birth or the last four digits of their registered mobile number.

        Args:
            answer: Date of birth as YYYY-MM-DD, or the four digits as numerals.
        """
        state = context.userdata
        if state.verified:
            # Parallel calls (the DOB and the phone digits at once) would hand off twice; LiveKit then drops both.
            return "Already verified."
        if state.outcome == "verification_failed":
            return "No attempts left. Do not share anything; close politely with end_call."
        verdict = check_identity(state, answer, heard=last_text(context.session, "user") or "")
        if verdict == "match":
            return ReminderAgent(state, chat_ctx=self.chat_ctx)
        if verdict == "unsaid":
            tried_digits = answer.strip().isdigit() and len(answer.strip()) <= 4
            return uncounted_reply(state.uncounted == MAX_UNCOUNTED, tried_digits, state.language)
        if state.outcome == "verification_failed":
            # Code closes: in evals the model kept asking after the second miss and ended as refused_or_stop.
            state.closing = True
            context.session.say(verify_failed_line(state.language), allow_interruptions=False)
            return f"{NO_MATCH} again; verification failed. The call is closed; say nothing."
        return f"{NO_MATCH}. Ask once more, for either their date of birth or the last four digits."


class ReminderAgent(_CallAgent):
    def __init__(self, state: CallState, chat_ctx: llm.ChatContext) -> None:
        tools = [send_payment_link, record_promise, flag_escalation, schedule_callback, end_call]
        super().__init__(state, reminder_prompt, tools=tools, chat_ctx=chat_ctx)

    def _offered(self, chat_ctx: llm.ChatContext, tools: list[llm.Tool]) -> list[llm.Tool]:
        return offered_tools(tools, (m.text_content or "" for m in chat_ctx.messages() if m.role == "user"))

    async def on_enter(self) -> None:
        # Code speaks the opening: the amount and date stay exact, and the caller is spared a second LLM round
        # on top of the one that called verify_identity.
        self.session.say(reminder_opening(self.session.userdata))
