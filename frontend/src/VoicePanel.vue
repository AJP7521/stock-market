<script setup>
// Voice conversation about one recorded decision (Prompts 13 and 19). Two modes:
//
// Live (Prompt 19, default): two-way real-time speech with OpenAI GPT-Live over WebRTC. The browser adds the
// microphone track to an RTCPeerConnection, opens the "oai-events" data channel, gathers ICE and posts its SDP offer
// to FastAPI, which exchanges it with OpenAI using the backend key and the decision's read-only record. The browser
// applies the SDP answer and plays the model's audio track; transcript deltas arrive on the data channel and each
// finished segment is saved through FastAPI. End voice sends session.close, waits for session.closed (15 s at most),
// closes the connection and stops every microphone track.
//
// Browser speech (Prompt 13, fallback): Claude has no audio API, so speech stays in the browser: getUserMedia opens the microphone (and shows that it is
// active), the Web Speech API's SpeechRecognition turns each spoken question into text, FastAPI asks Claude with a
// read-only summary of the selected decision, and speechSynthesis reads the reply aloud. Follow-ups use the same
// session. End voice, a denied microphone or any failure stops recognition and speech, stops every microphone
// track (releasing the microphone) and ends the session.
// Note: in Chrome, SpeechRecognition sends the audio to Google's speech service.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const decisions = ref([])
const selectedId = ref(null)
const session = ref(null)            // {session_id, record, call_kind, model, ...}
const turns = ref([])                // [{role, text, meta}]
const phase = ref('idle')            // idle | starting | listening | thinking | speaking
const heard = ref('')                // interim recognition text
const error = ref('')
const micLive = ref(false)
const micReleased = ref(null)        // true after End once every track reports 'ended'
const typed = ref('')
const mode = ref('live')             // live | browser
const liveInfo = ref(null)           // /api/voice/config
const usageSeconds = ref(null)
const remoteAudio = ref(null)        // <audio> element that plays the model's voice

let stream = null
let recognition = null
let active = false
let pc = null                        // RTCPeerConnection (live mode)
let channel = null                   // "oai-events" data channel
const open = { user: null, assistant: null }   // transcript segment being spoken now, per speaker
const LATE_DELTA_MS = 1000           // a speaker's late deltas (e.g. final "?") still join their segment this long
let closedResolve = null
let liveEnded = null                 // provider close reason from session.closed

const recognitionClass = () => window.SpeechRecognition || window.webkitSpeechRecognition || null
const isSupported = () => !!recognitionClass() && 'speechSynthesis' in window && !!navigator.mediaDevices?.getUserMedia
const supported = ref(isSupported())
const selected = computed(() => decisions.value.find((d) => d.decision_id === selectedId.value) ?? null)
const utc = (iso) => (iso ? iso.replace('T', ' ').replace(/:00(\.000)?Z$/, ' UTC').replace(/Z$/, ' UTC') : '—')

async function loadDecisions() {
  let res
  try {
    res = await fetch('/api/decisions?limit=30')
  } catch {
    return                          // backend unreachable: keep the list as it is (the header shows the state)
  }
  if (!res.ok) return
  decisions.value = (await res.json()).decisions
  if (!decisions.value.some((d) => d.decision_id === selectedId.value)) selectedId.value = decisions.value[0]?.decision_id ?? null
}

async function post(url, body) {
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`)
  return data
}

async function loadConfig() {
  try {
    const res = await fetch('/api/voice/config')
    if (!res.ok) return
    liveInfo.value = await res.json()
    mode.value = liveInfo.value.default_mode
  } catch { /* backend unreachable: keep the default */ }
}

const liveSupported = () => typeof window.RTCPeerConnection === 'function' && !!navigator.mediaDevices?.getUserMedia

function start() {
  return mode.value === 'live' ? startLive() : startBrowser()
}

// ------------------------------------------------------------------ live mode (WebRTC, Prompt 19)

async function startLive() {
  error.value = ''
  turns.value = []
  micReleased.value = null
  usageSeconds.value = null
  session.value = null
  liveEnded = null
  open.user = null
  open.assistant = null
  if (!liveSupported()) {
    error.value = 'This browser has no WebRTC or microphone support. Use Google Chrome on localhost.'
    return
  }
  phase.value = 'starting'
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    micLive.value = stream.getAudioTracks().some((t) => t.readyState === 'live')
  } catch (e) {
    await stop(`microphone unavailable: ${e.name}`)
    error.value = e.name === 'NotAllowedError'
      ? 'Microphone access was denied. Allow the microphone for this page and press Start voice again.'
      : `Could not open the microphone: ${e.name} ${e.message}`
    return
  }
  active = true
  try {
    pc = new RTCPeerConnection()
    stream.getAudioTracks().forEach((t) => pc.addTrack(t, stream))
    pc.ontrack = (event) => { if (remoteAudio.value) remoteAudio.value.srcObject = event.streams[0] }
    pc.onconnectionstatechange = () => {
      if (active && ['failed', 'disconnected'].includes(pc?.connectionState)) {
        error.value = `The live connection was lost (${pc.connectionState}); the session was ended.`
        stop(`connection ${pc.connectionState}`)
      }
    }
    channel = pc.createDataChannel('oai-events')
    channel.onmessage = (event) => onLiveEvent(event.data)
    await pc.setLocalDescription(await pc.createOffer())
    await iceGathered(pc, 10000)
    if (!active) return
    phase.value = 'connecting'
    const res = await fetch('/api/voice/live-sessions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision_id: selectedId.value, sdp: pc.localDescription.sdp }),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const detail = typeof data.detail === 'string' ? data.detail : data.detail?.message ?? `HTTP ${res.status}`
      if (data.detail?.session_id) session.value = { session_id: data.detail.session_id, ended: true }
      throw new Error(detail)
    }
    session.value = data
    if (!active) {                    // End voice was pressed while OpenAI was answering: end this session too
      await post(`/api/voice/sessions/${data.session_id}/end`, { reason: 'ended before the connection opened' })
        .catch(() => {})
      session.value.ended = true
      return
    }
    await pc.setRemoteDescription({ type: 'answer', sdp: data.sdp })
  } catch (e) {
    await stop('live connection failed')
    error.value = `Could not start the live voice session: ${e.message}`
  }
}

function iceGathered(conn, timeoutMs) {
  if (conn.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => { if (conn.iceGatheringState === 'complete') { clearTimeout(timer); resolve() } }
    const timer = setTimeout(resolve, timeoutMs)       // send what was gathered so far
    conn.addEventListener('icegatheringstatechange', done)
  })
}

function onLiveEvent(raw) {
  let event
  try { event = JSON.parse(raw) } catch { return }
  switch (event.type) {
    case 'session.started':
      if (active) phase.value = 'live'
      break
    case 'session.input_transcript.delta':
      addDelta('user', event.delta)
      break
    case 'session.output_transcript.delta':
      addDelta('assistant', event.delta)
      break
    case 'session.usage.updated':
      usageSeconds.value = event.usage?.seconds ?? usageSeconds.value
      break
    case 'session.closed':
      usageSeconds.value = event.usage?.seconds ?? usageSeconds.value
      liveEnded = event.reason ?? 'closed'
      if (closedResolve) closedResolve()
      else if (active) stop(`closed by the provider: ${liveEnded}`)
      break
    case 'error':
      error.value = `Live API error: ${event.error?.message ?? event.error?.code ?? 'unknown'}`
      break
  }
}

/** Transcript deltas have no turn ID and the two speakers' deltas can interleave (the student's final "?" may arrive
 *  after the reply has started). Each speaker has its own open segment; it is finished LATE_DELTA_MS after the
 *  other speaker starts, so late deltas still join it, or on End voice. */
function addDelta(role, delta) {
  if (!delta) return
  let seg = open[role]
  if (!seg) {
    turns.value.push({ role, text: '', meta: role === 'assistant' ? liveMeta() : 'transcript' })
    seg = open[role] = { role, text: '', entry: turns.value[turns.value.length - 1], timer: null }
  }
  seg.text += delta
  seg.entry.text = seg.text
  const otherRole = role === 'user' ? 'assistant' : 'user'
  const other = open[otherRole]
  if (other && !other.timer) other.timer = setTimeout(() => finishSegment(otherRole), LATE_DELTA_MS)
}

function finishSegment(role) {
  const s = open[role]
  open[role] = null
  if (!s) return
  clearTimeout(s.timer)
  if (!s.text.trim() || !session.value?.session_id) return
  post(`/api/voice/sessions/${session.value.session_id}/transcript`, { role: s.role, text: s.text })
    .catch(() => {})            // the transcript on screen stays; the audio conversation is unaffected
}

function flushSegment() {
  finishSegment('user')
  finishSegment('assistant')
}

const liveMeta = () => `${liveInfo.value?.live_call_kind === 'mock' ? 'MOCK test double' : 'live'} · ${session.value?.model ?? liveInfo.value?.live_model}`

async function closeLive() {
  flushSegment()
  if (channel?.readyState === 'open' && !liveEnded) {
    phase.value = 'closing'
    const closed = new Promise((resolve) => { closedResolve = resolve })
    try { channel.send(JSON.stringify({ type: 'session.close' })) } catch { /* closing anyway */ }
    await Promise.race([closed, new Promise((r) => setTimeout(r, 15000))])
    closedResolve = null
  }
  try { channel?.close() } catch { /* ignore */ }
  try { pc?.close() } catch { /* ignore */ }
  channel = null
  pc = null
  if (remoteAudio.value) remoteAudio.value.srcObject = null
}

// ------------------------------------------------------------------ browser speech mode (Prompt 13)

async function startBrowser() {
  error.value = ''
  turns.value = []
  micReleased.value = null
  supported.value = isSupported()
  if (!supported.value) {
    error.value = 'This browser has no speech recognition or speech synthesis. Use Google Chrome on localhost.'
    return
  }
  phase.value = 'starting'
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    micLive.value = stream.getAudioTracks().some((t) => t.readyState === 'live')
  } catch (e) {
    await stop(`microphone unavailable: ${e.name}`)
    error.value = e.name === 'NotAllowedError'
      ? 'Microphone access was denied. Allow the microphone for this page and press Start voice again.'
      : `Could not open the microphone: ${e.name} ${e.message}`
    return
  }
  try {
    session.value = await post('/api/voice/sessions', { decision_id: selectedId.value })
  } catch (e) {
    await stop('connection failed')
    error.value = `Could not start the voice session (backend unreachable or rejected): ${e.message}`
    return
  }
  active = true
  const Recognition = recognitionClass()
  recognition = new Recognition()
  recognition.lang = 'en-US'
  recognition.interimResults = true
  recognition.continuous = false
  recognition.onresult = (event) => {
    const result = event.results[event.results.length - 1]
    heard.value = result[0].transcript
    if (result.isFinal) ask(result[0].transcript)
  }
  recognition.onerror = (event) => {
    if (['not-allowed', 'service-not-allowed', 'audio-capture', 'network'].includes(event.error)) {
      stop(`speech recognition error: ${event.error}`)
      error.value = event.error === 'network'
        ? 'The speech recognition service could not be reached; the session was ended.'
        : `Speech recognition stopped (${event.error}); the session was ended.`
    }
  }
  recognition.onend = () => { if (active && phase.value === 'listening') listen() }
  listen()
}

function listen() {
  if (!active) return
  heard.value = ''
  phase.value = 'listening'
  try { recognition.start() } catch { /* already started */ }
}

async function ask(text) {
  if (!active || !text.trim()) return
  phase.value = 'thinking'
  try { recognition.stop() } catch { /* not running */ }
  turns.value.push({ role: 'user', text })
  let reply
  try {
    reply = await post(`/api/voice/sessions/${session.value.session_id}/turns`, { text })
  } catch (e) {
    await stop('connection failed')
    error.value = `The question could not be sent; the session was ended: ${e.message}`
    return
  }
  if (!active) return
  const meta = `${reply.call_kind === 'mock' ? 'MOCK test double' : 'live'} · ${reply.model} · ${reply.latency_ms} ms`
  const spoken = reply.status === 'ok' ? reply.reply : `Sorry, no answer was available (${reply.status}).`
  turns.value.push({ role: 'assistant', text: spoken, meta })
  speak(spoken)
}

function speak(text) {
  phase.value = 'speaking'
  const u = new SpeechSynthesisUtterance(text)
  u.lang = 'en-US'
  u.onend = () => { if (active) listen() }
  u.onerror = () => { if (active) listen() }
  window.speechSynthesis.speak(u)
}

function askTyped() {
  const text = typed.value
  typed.value = ''
  ask(text)
}

/** End voice, denied microphone or failure: stop everything and release the microphone. */
async function stop(reason = 'ended by the student') {
  active = false
  if (pc || channel) await closeLive()
  try { recognition?.abort() } catch { /* ignore */ }
  recognition = null
  if ('speechSynthesis' in window) window.speechSynthesis.cancel()
  if (stream) {
    stream.getTracks().forEach((t) => t.stop())
    micReleased.value = stream.getTracks().every((t) => t.readyState === 'ended')
    stream = null
  }
  micLive.value = false
  phase.value = 'idle'
  heard.value = ''
  if (session.value && !session.value.ended) {
    session.value.ended = true
    const body = { reason: liveEnded && reason === 'ended by the student' ? `${reason} (provider: ${liveEnded})` : reason }
    if (usageSeconds.value != null) body.usage_seconds = usageSeconds.value
    await post(`/api/voice/sessions/${session.value.session_id}/end`, body).catch(() => {})
  }
}

onMounted(() => { loadDecisions(); loadConfig() })
onBeforeUnmount(() => stop('page closed'))
</script>

<template>
  <section class="voice card" data-testid="voice">
    <h2>Talk about a decision (voice)</h2>
    <div class="controls">
      <label>Decision
        <select v-model="selectedId" :disabled="phase !== 'idle'" data-testid="voice-decision">
          <option v-for="d in decisions" :key="d.decision_id" :value="d.decision_id">
            #{{ d.decision_id }} · {{ d.symbol }} {{ utc(d.candle) }} · {{ d.proposal ?? 'no proposal' }}
            · {{ d.verdict ?? 'no review' }} · {{ d.outcome }}
          </option>
        </select>
      </label>
      <button type="button" :disabled="phase !== 'idle'" @click="loadDecisions">Refresh</button>
      <label>Mode
        <select v-model="mode" :disabled="phase !== 'idle'" data-testid="voice-mode">
          <option value="live">Live speech (OpenAI GPT-Live, WebRTC)</option>
          <option value="browser">Browser speech + Claude (fallback)</option>
        </select>
      </label>
      <button type="button" :disabled="phase !== 'idle' || !selectedId" data-testid="voice-start" @click="start">Start voice</button>
      <button type="button" :disabled="phase === 'idle'" data-testid="voice-end" @click="stop()">End voice</button>
      <strong v-if="micLive" class="mic" data-testid="voice-mic">● Microphone active</strong>
      <span v-else class="hint" data-testid="voice-mic-off">Microphone off<template v-if="micReleased"> (released)</template></span>
      <span class="hint" data-testid="voice-phase">{{ phase }}</span>
    </div>
    <p v-if="selected" class="hint" data-testid="voice-selected">
      Selected: decision #{{ selected.decision_id }} · {{ selected.symbol }} · candle {{ utc(selected.candle) }} ·
      crossover {{ selected.crossover }} · analyst {{ selected.proposal ?? 'none' }} · reviewer
      {{ selected.verdict ?? 'none' }} · eligible {{ selected.eligible ? 'yes' : 'no' }} · outcome {{ selected.outcome }}
    </p>
    <p v-if="mode === 'live'" class="hint" data-testid="voice-live-info">Your voice streams in real time to OpenAI
      ({{ liveInfo?.live_model ?? 'GPT-Live' }}<template v-if="liveInfo?.live_call_kind === 'mock'">, <strong>MOCK test
      double: no audio</strong></template>) and its spoken reply streams back. The model only reads this decision's
      record; the API key stays in the backend.
      <template v-if="liveInfo && !liveInfo.live_key_configured"><br /><span class="warn">OPENAI_API_KEY is not set in
      the backend .env.</span></template>
      <template v-if="usageSeconds != null"> Voice time so far: {{ usageSeconds }} s.</template></p>
    <p v-else class="hint">Speech recognition and speech output run in the browser (Chrome sends the audio to Google's
      speech service); the answers come from Claude, which only reads this decision's record.</p>
    <audio ref="remoteAudio" autoplay data-testid="voice-remote-audio"></audio>
    <p v-if="mode === 'browser' && !supported" class="warn" data-testid="voice-unsupported">This browser has no speech recognition; use
      Google Chrome.</p>
    <p v-if="error" class="bad" data-testid="voice-error">{{ error }}</p>
    <p v-if="heard && phase === 'listening'" class="hint" data-testid="voice-heard">Hearing: “{{ heard }}”</p>

    <ol v-if="turns.length" class="turns" data-testid="voice-turns">
      <li v-for="(t, i) in turns" :key="i" :class="t.role">
        <strong>{{ t.role === 'user' ? 'You' : 'Assistant' }}:</strong> {{ t.text }}
        <span v-if="t.meta" class="hint">({{ t.meta }})</span>
      </li>
    </ol>
    <form v-if="mode === 'browser' && phase !== 'idle' && phase !== 'starting'" class="controls" @submit.prevent="askTyped">
      <input v-model="typed" size="50" placeholder="…or type a question" data-testid="voice-typed" />
      <button type="submit">Ask</button>
    </form>
    <details v-if="session">
      <summary>Read-only record given to the model (session #{{ session.session_id }})</summary>
      <pre data-testid="voice-record">{{ session.summary_text }}</pre>
    </details>
  </section>
</template>

<style scoped>
.controls { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; margin: 0.25rem 0; }
.hint { font-size: 0.8rem; color: #666; }
.mic { color: #c62828; }
.turns { font-size: 0.9rem; }
.turns li { margin: 0.3rem 0; }
pre { font-size: 0.75rem; white-space: pre-wrap; background: #f6f7f8; padding: 0.6rem; border-radius: 8px; }
.bad { color: #c62828; }
.warn { color: #b26b00; }
</style>
