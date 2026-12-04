"""Two-way real-time speech through a live API (Prompt 19): OpenAI GPT-Live over WebRTC.

The browser opens the microphone, creates an RTCPeerConnection with the microphone track and a data channel named
"oai-events", and sends its SDP offer to FastAPI. FastAPI (this module) builds the session configuration from the
same READ-ONLY decision summary the browser-speech mode uses (voice.record) and exchanges the offer with OpenAI:

    POST {OPENAI_BASE_URL}/live/sessions       (Authorization: Bearer OPENAI_API_KEY, JSON)
    {"session": {"model": ..., "instructions": INSTRUCTIONS + LIVE_RULES + summary},
     "transport": {"type": "webrtc", "sdp": <browser offer>}}
    -> 201 {"session": {"id": ...}, "transport": {"type": "webrtc", "sdp": <answer>}}

Only the SDP answer and the opaque session ID go back to the browser; the API key never leaves the backend. Audio
then flows directly between the browser and OpenAI in both directions. No delegation and no tools are configured:
the model can only speak from the record in its instructions.

Provider guide: https://developers.openai.com/api/docs/guides/voice-webrtc?voice-api=live
Session events:  https://developers.openai.com/api/docs/guides/live-conversations

DECISIONS_PROVIDER=test (or VOICE_PROVIDER=test) uses TestDoubleLive: a labelled test double that returns a fake SDP
answer without any network call (call_kind 'mock'). It cannot carry audio; the SmokeTest pairs it with a stand-in
RTCPeerConnection in the test browser.
"""

import json
import os
import urllib.error
import urllib.request

LIVE_DEFAULT_MODEL = "gpt-live-1.1"     # the model in the provider's WebRTC guide example

LIVE_RULES = (
    "This is a real-time spoken conversation. Keep each answer short and wait for the student's next question. "
    "You have no tools, no delegation and no web access: answer directly from the RECORD.\n"
)


class LiveVoiceError(RuntimeError):
    """The live session could not be created (no key, HTTP error, timeout, bad reply)."""


class OpenAILive:
    name, call_kind = "openai-live", "live"

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout_s: float | None = None,
                 base_url: str | None = None, voice: str | None = None):
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self.model = model or os.environ.get("LIVE_VOICE_MODEL") or LIVE_DEFAULT_MODEL
        self.timeout_s = timeout_s if timeout_s is not None else float(os.environ.get("LIVE_VOICE_TIMEOUT_S", "20"))
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.voice = voice if voice is not None else os.environ.get("LIVE_VOICE_VOICE", "")

    def session_config(self, instructions: str) -> dict:
        session = {"model": self.model, "instructions": instructions}
        if self.voice:                      # otherwise the provider's default voice
            session["audio"] = {"output": {"voice": self.voice}}
        return session

    def create(self, offer_sdp: str, instructions: str) -> dict:
        """Exchange the browser's SDP offer for OpenAI's answer. Returns {provider_session_id, sdp}."""
        if not self.api_key:
            raise LiveVoiceError("OPENAI_API_KEY is not set in the backend environment")
        body = {"session": self.session_config(instructions), "transport": {"type": "webrtc", "sdp": offer_sdp}}
        req = urllib.request.Request(
            f"{self.base_url}/live/sessions", data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = (json.loads(exc.read().decode() or "{}").get("error") or {}).get("message", "")
            except Exception:
                pass
            raise LiveVoiceError(f"OpenAI HTTP {exc.code}: {detail}"[:300]) from None
        except (urllib.error.URLError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise LiveVoiceError(f"OpenAI unreachable or timed out: {reason}"[:300]) from None
        except json.JSONDecodeError:
            raise LiveVoiceError("OpenAI returned a reply that is not JSON") from None
        answer = (data.get("transport") or {}).get("sdp")
        session_id = (data.get("session") or {}).get("id")
        if not answer or not session_id:
            raise LiveVoiceError("OpenAI reply has no SDP answer or session ID")
        return {"provider_session_id": str(session_id), "sdp": answer}


class TestDoubleLive:
    """LIVE VOICE TEST DOUBLE: returns a labelled fake SDP answer; no network call and no audio."""

    name, call_kind, model = "test-double-live", "mock", "test-double-live"

    def __init__(self):
        self.received = []

    def create(self, offer_sdp: str, instructions: str) -> dict:
        self.received.append({"sdp": offer_sdp, "instructions": instructions})
        n = len(self.received)
        return {"provider_session_id": f"test-live-{n}",
                "sdp": "v=0\r\ns=TEST DOUBLE ANSWER (no audio)\r\n"}


def make_live_provider():
    if "test" in (os.environ.get("DECISIONS_PROVIDER", "").strip().lower(),
                  os.environ.get("VOICE_PROVIDER", "").strip().lower()):
        return TestDoubleLive()
    return OpenAILive()


def default_mode() -> str:
    """VOICE_MODE=live (default) or browser: which mode the panel selects first."""
    mode = os.environ.get("VOICE_MODE", "live").strip().lower()
    return mode if mode in ("live", "browser") else "live"


def config() -> dict:
    """What the panel shows about the live provider; never the key itself."""
    p = make_live_provider()
    return {"default_mode": default_mode(), "live_provider": p.name, "live_model": p.model,
            "live_call_kind": p.call_kind,
            "live_key_configured": p.call_kind == "mock" or bool(getattr(p, "api_key", ""))}
