"""Prompt 19: two-way real-time speech through OpenAI GPT-Live (WebRTC), backend side.

MOCKED: the OpenAI endpoint is replaced by a fake urlopen (no network, no key, no audio). TEST DATA from
test_automation (TESTAUTO, disposable paper-test account). The browser's WebRTC connection is checked in the
SmokeTest (stand-in) and live in Chrome (docs/verification.md).

    python3 -m unittest backend.tests.test_live_voice -v
"""

import io
import json
import sqlite3
import unittest
import urllib.error
from unittest import mock

from backend import live_voice, voice
from backend.tests import test_automation as ta

OFFER = "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=browser offer\r\n"
KEY = "sk-test-not-a-real-key"


class FakeResponse:
    def __init__(self, body: dict):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code: int, message: str):
    return urllib.error.HTTPError("https://api.openai.com/v1/live/sessions", code, "err", {},
                                  io.BytesIO(json.dumps({"error": {"message": message}}).encode()))


class OpenAILiveRequestTests(unittest.TestCase):
    def test_request_carries_offer_model_and_record_and_returns_answer(self):
        seen = {}

        def fake(req, timeout):
            seen.update(url=req.full_url, method=req.get_method(), headers=dict(req.header_items()),
                        body=json.loads(req.data), timeout=timeout)
            return FakeResponse({"session": {"id": "live_123"}, "transport": {"type": "webrtc", "sdp": "ANSWER"}})

        p = live_voice.OpenAILive(api_key=KEY, model="gpt-live-1.1", timeout_s=7, base_url="https://api.openai.com/v1",
                                  voice="")
        with mock.patch("urllib.request.urlopen", fake):
            out = p.create(OFFER, "INSTRUCTIONS with RECORD")
        self.assertEqual(out, {"provider_session_id": "live_123", "sdp": "ANSWER"})
        self.assertEqual((seen["url"], seen["method"], seen["timeout"]),
                         ("https://api.openai.com/v1/live/sessions", "POST", 7))
        self.assertEqual(seen["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertEqual(seen["body"], {"session": {"model": "gpt-live-1.1", "instructions": "INSTRUCTIONS with RECORD"},
                                        "transport": {"type": "webrtc", "sdp": OFFER}})
        self.assertNotIn("delegation", seen["body"]["session"])          # no tools, no delegation

    def test_optional_voice(self):
        p = live_voice.OpenAILive(api_key=KEY, voice="cinder")
        self.assertEqual(p.session_config("x")["audio"], {"output": {"voice": "cinder"}})

    def test_failures_raise_without_the_key(self):
        p = live_voice.OpenAILive(api_key=KEY)
        cases = [
            (mock.Mock(side_effect=http_error(401, "Incorrect API key")), "OpenAI HTTP 401: Incorrect API key"),
            (mock.Mock(side_effect=urllib.error.URLError(TimeoutError("timed out"))), "unreachable or timed out"),
            (mock.Mock(return_value=FakeResponse({"session": {}})), "no SDP answer"),
        ]
        for fake, expected in cases:
            with mock.patch("urllib.request.urlopen", fake), self.assertRaises(live_voice.LiveVoiceError) as ctx:
                p.create(OFFER, "x")
            self.assertIn(expected, str(ctx.exception))
            self.assertNotIn(KEY, str(ctx.exception))

    def test_missing_key(self):
        with self.assertRaises(live_voice.LiveVoiceError) as ctx:
            live_voice.OpenAILive(api_key="").create(OFFER, "x")
        self.assertIn("OPENAI_API_KEY is not set", str(ctx.exception))

    def test_provider_choice_and_config_never_show_the_key(self):
        with mock.patch.dict("os.environ", {"DECISIONS_PROVIDER": "test"}):
            self.assertIsInstance(live_voice.make_live_provider(), live_voice.TestDoubleLive)
            self.assertEqual(live_voice.config()["live_call_kind"], "mock")
        with mock.patch.dict("os.environ", {"DECISIONS_PROVIDER": "claude", "VOICE_PROVIDER": "",
                                            "OPENAI_API_KEY": KEY, "VOICE_MODE": "browser"}):
            cfg = live_voice.config()
            self.assertEqual((cfg["default_mode"], cfg["live_model"], cfg["live_key_configured"]),
                             ("browser", live_voice.LIVE_DEFAULT_MODEL, True))
            self.assertNotIn(KEY, json.dumps(cfg))


class LiveSessionTests(ta.AutomationTests):
    # Reuse the automation fixture but not its tests.
    def _decision(self):
        self.start()
        return self.run_candle()["decision"]["decision_id"]

    def counts(self):
        return [self.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("paper_orders", "paper_fills", "decisions", "pnl_history")]

    def test_live_session_record_transcripts_and_end(self):
        did = self._decision()
        before = self.counts()
        provider = live_voice.TestDoubleLive()
        s = voice.start_live_session(self.conn, did, OFFER, provider)
        self.assertEqual((s["transport"], s["provider_session_id"], s["call_kind"], s["sdp"][:3]),
                         ("webrtc_live", "test-live-1", "mock", "v=0"))
        sent = provider.received[0]
        self.assertEqual(sent["sdp"], OFFER)
        self.assertIn("RECORD\n" + s["summary_text"], sent["instructions"])     # the read-only record, unchanged
        self.assertIn("no tools, no delegation", sent["instructions"])
        self.assertIn("name the evidence that would be needed", sent["instructions"])
        voice.add_transcript(self.conn, s["session_id"], "user", "What did the agents decide for this symbol?")
        voice.add_transcript(self.conn, s["session_id"], "assistant", "The analyst proposed buy.")
        with self.assertRaises(voice.VoiceError):                  # live turns are not sent through Claude
            voice.ask(self.conn, s["session_id"], "typed?", voice.TestDoubleVoice())
        ended = voice.end_session(self.conn, s["session_id"], "ended by the student", usage_seconds=42.5)
        self.assertEqual([(t["role"], t["status"]) for t in ended["turns"]],
                         [("user", "transcript"), ("assistant", "transcript")])
        self.assertEqual((ended["usage_seconds"], ended["end_reason"]), (42.5, "ended by the student"))
        self.assertEqual(self.counts(), before)                    # read-only: no order, fill or decision added

    def test_failed_connection_ends_the_session_with_the_reason(self):
        did = self._decision()

        class Failing:
            name, call_kind, model = "openai-live", "live", "gpt-live-1.1"

            def create(self, sdp, instructions):
                raise live_voice.LiveVoiceError("OpenAI HTTP 401: Incorrect API key")

        with self.assertRaises(live_voice.LiveVoiceError) as ctx:
            voice.start_live_session(self.conn, did, OFFER, Failing())
        s = voice.get_session(self.conn, ctx.exception.session_id)
        self.assertTrue(s["ended_at"])
        self.assertIn("live connection failed: OpenAI HTTP 401", s["end_reason"])
        self.assertIsNone(s["provider_session_id"])

    def test_transcript_rules(self):
        did = self._decision()
        browser = voice.start_session(self.conn, did, voice.TestDoubleVoice())
        with self.assertRaises(voice.VoiceError):
            voice.add_transcript(self.conn, browser["session_id"], "user", "hello")
        live = voice.start_live_session(self.conn, did, OFFER, live_voice.TestDoubleLive())
        for role, text in (("system", "x"), ("user", "   ")):
            with self.assertRaises(voice.VoiceError):
                voice.add_transcript(self.conn, live["session_id"], role, text)
        with self.assertRaises(voice.VoiceError):
            voice.start_live_session(self.conn, did, "  ", live_voice.TestDoubleLive())


class SchemaMigrationTests(unittest.TestCase):
    def test_old_voice_sessions_table_gets_the_new_columns(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE voice_sessions (id INTEGER PRIMARY KEY, decision_id INTEGER NOT NULL, provider "
                     "TEXT NOT NULL, model TEXT NOT NULL, call_kind TEXT NOT NULL, summary_text TEXT NOT NULL, "
                     "created_ms INTEGER NOT NULL, ended_ms INTEGER, end_reason TEXT)")
        conn.execute("INSERT INTO voice_sessions VALUES (1, 1, 'anthropic', 'm', 'live', 's', 0, NULL, NULL)")
        voice.ensure_schema(conn)
        voice.ensure_schema(conn)                                  # idempotent
        row = conn.execute("SELECT transport, provider_session_id, usage_seconds FROM voice_sessions").fetchone()
        self.assertEqual(row, ("browser_speech", None, None))


if __name__ == "__main__":
    unittest.main()
