"""Pass-through audio mixer that enables continuous audio streaming.

When an audio_out_mixer is set on the transport, pipecat uses the `with_mixer`
code path which fills gaps with silence frames instead of blocking on the audio
queue.  This prevents audible drops/pops when the LLM pauses (thinking, tool
calls, latency spikes) because the browser's MediaStream buffer never drains.

NullAudioMixer passes audio through unchanged — it exists solely to activate
the `with_mixer` code path without altering the audio.
"""

from pipecat.audio.mixers.base_audio_mixer import BaseAudioMixer
from pipecat.frames.frames import MixerControlFrame


class NullAudioMixer(BaseAudioMixer):
    """A no-op mixer that passes audio through unchanged."""

    async def start(self, sample_rate: int):
        pass

    async def stop(self):
        pass

    async def process_frame(self, frame: MixerControlFrame):
        pass

    async def mix(self, audio: bytes) -> bytes:
        return audio
