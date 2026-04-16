import asyncio
import os
from typing import Optional
from loguru import logger
from fastapi import WebSocket

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService, InputParams, GeminiModalities
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.services.google.tts import GoogleTTSService
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.frames.frames import EndTaskFrame, LLMMessagesAppendFrame, OutputTransportMessageFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transcriptions.language import Language
from pipecat.processors.user_idle_processor import UserIdleProcessor
from null_mixer import NullAudioMixer
from system_prompt import SYSTEM_PROMPT
from tools import get_pipecat_tools
from handlers import (
    get_current_time,
    search_products_handler,
    get_product_details_handler,
    check_stock_handler,
    get_order_status_handler,
    get_customer_orders_handler,
    get_categories_handler,
    get_recommendations_handler,
    place_order_handler,
    process_return_handler,
    get_order_sop_response_handler,
    make_transfer_handler,
    make_end_session_handler,
)


MALE_VOICES = {
    "Achird", "Algenib", "Algieba", "Alnilam", "Charon", "Enceladus",
    "Fenrir", "Iapetus", "Orus", "Puck", "Rasalgethi", "Sadachbia",
    "Sadaltager", "Schedar", "Umbriel", "Zubenelgenubi", "Custom-Male",
}


def _format_token_details(details) -> str:
    if not details:
        return ""
    return " (" + ", ".join(f"{d.modality}: {d.token_count}" for d in details) + ")"


class GeminiSessionLoggerMixin:
    """Mixin to add session ID logging and token usage tracking."""

    async def _process_message(self, message):
        if not getattr(self, '_session_id_logged', False):
            session_id = None
            if hasattr(message, 'session_resumption_update') and message.session_resumption_update:
                session_id = message.session_resumption_update.new_handle
            elif self._session:
                 session_id = getattr(self._session, 'session_id', None) or getattr(self._session, 'id', None)

            if session_id:
                self._session_id = session_id
                logger.info(f"Session ID Established: {session_id}")
                self._session_id_logged = True

        if hasattr(message, 'usage_metadata') and message.usage_metadata:
            usage = message.usage_metadata
            fmt = _format_token_details

            logger.debug(
                f"Turn Token Usage:\n"
                f"  - Prompt: {getattr(usage, 'prompt_token_count', 0)}{fmt(getattr(usage, 'prompt_tokens_details', []))}\n"
                f"  - Cached Content: {getattr(usage, 'cached_content_token_count', 0)}{fmt(getattr(usage, 'cache_tokens_details', []))}\n"
                f"  - Response: {getattr(usage, 'response_token_count', 0)}{fmt(getattr(usage, 'response_tokens_details', []))}\n"
                f"  - Tool Use Prompt: {getattr(usage, 'tool_use_prompt_token_count', 0)}{fmt(getattr(usage, 'tool_use_prompt_tokens_details', []))}\n"
                f"  - Thoughts: {getattr(usage, 'thoughts_token_count', 0)}\n"
                f"  - Total: {getattr(usage, 'total_token_count', 0)}"
            )

        await super()._process_message(message)

    async def _handle_msg_input_transcription(self, message):
        # Base class already pushes TranscriptionFrame → RTVI client displays it.
        # Do NOT push a second OutputTransportMessageFrame (causes double transcription).
        await super()._handle_msg_input_transcription(message)

    async def _handle_msg_output_transcription(self, message):
        # Base class already pushes TranscriptionFrame → RTVI client displays it.
        # Do NOT push a second OutputTransportMessageFrame (causes double transcription).
        await super()._handle_msg_output_transcription(message)

class CustomGeminiLiveLLMService(GeminiSessionLoggerMixin, GeminiLiveLLMService): pass

async def run_agent_live(websocket: WebSocket, model: str, voice: Optional[str], language: str, customer_email: Optional[str] = None):
    gender = "male" if voice in MALE_VOICES else "female"
    logger.info(f"Starting agent with voice={voice}, gender={gender}, language={language}")

    gender_instruction = (
        f"\n\nHINDI GRAMMAR: When speaking Hindi, use {gender} grammatical forms. "
        f"NEVER mention or announce your gender to the user. "
    )
    if gender == "male":
        gender_instruction += (
            "Use masculine verb endings: -ता, -ता हूँ, -या, etc. "
            "e.g., 'मैं आपकी मदद करता हूँ', 'मैंने ढूंढा', 'मैं बताता हूँ'."
        )
    else:
        gender_instruction += (
            "Use feminine verb endings: -ती, -ती हूँ, -ई, etc. "
            "e.g., 'मैं आपकी मदद करती हूँ', 'मैंने ढूंढा', 'मैं बताती हूँ'."
        )

    base_prompt = SYSTEM_PROMPT

    # Inject customer context if known
    customer_context = ""
    if customer_email:
        from db import get_user_by_email
        try:
            user_info = await get_user_by_email(customer_email)
            if user_info:
                c_name = user_info.get("first_name", "")
                customer_context = (
                    f"\n\nCUSTOMER ON THIS CALL: {c_name} ({customer_email}). "
                    f"Greet them by name: 'Hello {c_name}! How can I help you today?' "
                    f"CRITICAL: You already have this customer's email: {customer_email}. "
                    f"NEVER ask for their email or mobile number. "
                    f"When calling place_order, pass customer_email as '{customer_email}'. "
                    f"When calling get_customer_orders, pass identifier as '{customer_email}'. "
                    f"When calling process_return, pass customer_email as '{customer_email}'."
                )
        except Exception as e:
            logger.warning(f"Failed to fetch customer info for {customer_email}: {e}")

    prompt_text = base_prompt + gender_instruction + customer_context + f"\n\nIMPORTANT: Automatically detect the customer's spoken language and respond in the same language. The customer's preferred language setting is {language}. If unsure, start in English but switch immediately once you detect their language."

    language_map = {
        "en-IN": Language.EN_IN, "en-GB": Language.EN_GB, "en-US": Language.EN_US,
        "bn-IN": Language.BN_IN, "gu-IN": Language.GU_IN, "hi-IN": Language.HI_IN,
        "kn-IN": Language.KN_IN, "ml-IN": Language.ML_IN, "mr-IN": Language.MR_IN,
        "ta-IN": Language.TA_IN, "te-IN": Language.TE_IN,
    }
    pipecat_language = language_map.get(language, Language.EN_US)

    transport = FastAPIWebsocketTransport(
        websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False,
            audio_out_sample_rate=24000,
            audio_out_10ms_chunks=3,
            audio_out_mixer=NullAudioMixer(),
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.5)),
            serializer=ProtobufFrameSerializer(),
        )
    )

    tools = get_pipecat_tools()

    use_external_tts = voice in ("Custom-Male", "Custom-Female")
    tts_service = None

    if use_external_tts:
        voice_env = "CLONE_TTS_VOICE_KEY_MALE" if voice == "Custom-Male" else "CLONE_TTS_VOICE_KEY_FEMALE"
        voice_key_path = os.getenv(voice_env)
        if voice_key_path:
            with open(voice_key_path, "r") as f: key = f.read()
            tts_service = GoogleTTSService(voice_cloning_key=key, params=GoogleTTSService.InputParams(language=Language.EN_US))

    llm_modalities = GeminiModalities.TEXT if use_external_tts else GeminiModalities.AUDIO

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY environment variable is required for AI Studio")

    llm_params = {
        "api_key": api_key,
        "model": f"models/{model}",
        "system_instruction": prompt_text,
        "tools": tools,
        "transcribe_model_audio": True,
        "http_options": {"api_version": "v1beta"},
        "params": InputParams(
            language=pipecat_language,
            modalities=llm_modalities,
            context_window_compression={"enabled": True},
        ),
    }
    if not use_external_tts and voice:
        llm_params["voice_id"] = voice

    llm = CustomGeminiLiveLLMService(**llm_params)

    llm.register_function("get_current_time", get_current_time)
    llm.register_function("search_products", search_products_handler)
    llm.register_function("get_product_details", get_product_details_handler)
    llm.register_function("check_stock", check_stock_handler)
    llm.register_function("get_order_status", get_order_status_handler)
    llm.register_function("get_customer_orders", get_customer_orders_handler)
    llm.register_function("get_categories", get_categories_handler)
    llm.register_function("get_recommendations", get_recommendations_handler)
    llm.register_function("place_order", place_order_handler)
    llm.register_function("process_return", process_return_handler)
    llm.register_function("get_order_sop_response", get_order_sop_response_handler)
    llm.register_function("request_transfer", make_transfer_handler())
    llm.register_function("end_session", make_end_session_handler(llm_service=llm))

    context_aggregator = LLMContextAggregatorPair(LLMContext())

    async def handle_user_idle(processor: UserIdleProcessor, retry_count: int) -> bool:
        logger.info(f"User idle detected, retry count: {retry_count}")
        if retry_count <= 2:
            await processor.push_frame(LLMMessagesAppendFrame(
                [{"role": "user", "content": "Tell the customer exactly: 'No input from your end.'"}], run_llm=True))
            return True
        # retry_count >= 3: final prompt then disconnect
        logger.info("User idle limit reached (3 attempts) — disconnecting")
        await processor.push_frame(LLMMessagesAppendFrame(
            [{"role": "user", "content": "Tell the customer: 'No input from your end. I am disconnecting the call now. Goodbye.'"}], run_llm=True))
        await asyncio.sleep(3.0)
        await llm.push_frame(OutputTransportMessageFrame(message={
            "label": "rtvi-ai",
            "type": "server-message",
            "data": {"type": "session-end"},
        }))
        await asyncio.sleep(0.3)
        await processor.push_frame(EndTaskFrame(), FrameDirection.UPSTREAM)
        return False

    pipeline = Pipeline([
        transport.input(),
        UserIdleProcessor(callback=handle_user_idle, timeout=8.0),
        context_aggregator.user(),
        llm,
        *([tts_service] if tts_service else []),
        transport.output(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(pipeline, params=PipelineParams(enable_metrics=True, enable_usage_metrics=True))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Pipecat Client connected")
        await task.queue_frames([
            context_aggregator.user()._get_context_frame(),
            LLMMessagesAppendFrame(
                [{"role": "user", "content": "Hello, please greet me and ask how you can help."}],
                run_llm=True,
            ),
        ])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Pipecat Client disconnected")
        await task.cancel()

    await PipelineRunner(handle_sigint=False).run(task)
