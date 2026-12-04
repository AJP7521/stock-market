# Current state: 2026-12-03

**Last prompts:** 18A · Assistant tool: action definitions (done, verified with test data) and 19 · Two-way
real-time speech through a live API (OpenAI GPT-Live over WebRTC; done and verified with mocks and a stand-in WebRTC
connection, **live check not yet run**). Neither is committed. Latest commit: `14b9ab2` (Prompts 17A–18).

## Files created or changed since `14b9ab2` (`git status`)
- 18A: `backend/assistant.py`, `backend/tests/test_assistant.py`, `prompts/18a-assistant-action-definitions.md`,
  parts of `backend/smoke.py` (check 5), `README.md`, `docs/design-pipeline.md`, `docs/verification.md`
- 19: `backend/live_voice.py` (new), `backend/voice.py`, `backend/app.py`, `frontend/src/VoicePanel.vue`,
  `backend/tests/test_live_voice.py` (new), `backend/smoke.py` (check 6), `.env.example`, `README.md`,
  `docs/design-pipeline.md`, `docs/verification.md`, `report.md`, `prompts/19-live-speech-api.md` (new), this file
- No dependency, manifest or lockfile change.

## Checks run
| Check | Result |
|---|---|
| `python3 -m unittest discover -s backend/tests -t .` | **185 tests, OK** |
| `python3 -m backend.smoke` | **PASS 122/122** (latest `smoke-20261203-190920`) |
| `npm --prefix frontend run build` | built |
| Live GPT-Live voice session (2026-12-03) | **done**: 3 sessions; paper-account answer correct; chart answer called recorded Yahoo data "test" (open); transcript splitting and an unended session fixed |
| Full SmokeTest after those fixes | **PASS 122/122** twice (`smoke-20261203-190834`, `smoke-20261203-190920`) after a fresh browser per check (headless Chrome 158 exits ~31 s after start) |

## Waiting on the student
- Review `git diff`; approve committing 18A and 19 (two commits).
- `OPENAI_API_KEY` is in `.env` (added 2026-12-03). Live session 1 in `market.sqlite` was left unended.

## Next task
Make the voice instructions state the market-data source exactly as recorded, then repeat one live voice session.
