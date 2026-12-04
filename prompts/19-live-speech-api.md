# Prompt 19 · Two-way real-time speech through a live API

~~~text
check to ensure the this application has these: Decision API ... Automated trading bot ... AI-assisted interaction.
Include a chatbot grounded in the workstation's data and simulated activity, a vision-language model that receives
and interprets chart imagery, and two-way real-time speech through a live API. These capabilities are required;
students may choose whether they share a provider or model.
~~~

Audit result: the decision API, the bot, the chatbot and the vision model were present. Voice used the browser's Web
Speech API (speech → text → Claude → speech), which is not two-way real-time speech through a live API.

~~~text
Yes, plan it
~~~

~~~text
Yes, go ahead
~~~

## Plan approved by the student

- Provider: **OpenAI GPT-Live over WebRTC** (the design in Prompt 13): the browser sends its SDP offer to FastAPI;
  FastAPI calls `POST /v1/live/sessions` with the backend key and the decision's read-only record as instructions;
  the browser applies the answer and plays the model's audio track.
  Guides: https://developers.openai.com/api/docs/guides/voice-webrtc?voice-api=live and
  https://developers.openai.com/api/docs/guides/live-conversations (transcript deltas
  `session.input_transcript.delta` / `session.output_transcript.delta`, `session.started`, `session.close`,
  `session.closed` with usage and reason, `error`).
- No new dependency: the backend uses `urllib` (as the OpenAI decision provider does), the browser's own WebRTC.
- No tools and no delegation for the voice model: it answers only from the record and names missing evidence.
- Keep browser speech + Claude as a fallback mode (`VOICE_MODE`).
- Store live sessions in `voice_sessions` (`transport`, `provider_session_id`, `usage_seconds`) and transcript
  segments in `voice_turns` (status `transcript`).
- Unit tests with OpenAI mocked; SmokeTest check 6 with a stand-in WebRTC connection (labelled); a live check in
  Chrome with a real microphone: "What did the agents decide for this symbol?" and "What happened to the paper
  account?", compared with SQLite; End releases the microphone; denied microphone and a failed connection.
- The student adds `OPENAI_API_KEY` to `.env` before the live check.
