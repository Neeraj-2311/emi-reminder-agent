import {
  createLocalAudioTrack,
  DisconnectReason,
  MediaDeviceFailure,
  ParticipantKind,
  Room,
  RoomEvent,
  Track,
} from 'https://cdn.jsdelivr.net/npm/livekit-client@2.26.3/dist/livekit-client.esm.mjs';

// The agent is dispatched when the caller joins; 10 s covers a cold worker start on LiveKit Cloud.
const AGENT_JOIN_TIMEOUT_MS = 10_000;
const STICK_TO_BOTTOM_PX = 80;
const CALL_TOPIC = 'lumen.call';
const TRANSCRIPTION_TOPIC = 'lk.transcription';
const AGENT_STATE_ATTR = 'lk.agent.state';
const SEGMENT_ID_ATTR = 'lk.segment_id';
const FINAL_ATTR = 'lk.transcription_final';
const WORKER_COMMAND = 'uv run python -m agent.main dev';

const LANGUAGES = { en: 'English', hi: 'Hindi' };
const PHASES = {
  idle: 'Ready',
  connecting: 'Connecting…',
  waiting: 'Waiting for agent',
  live: 'In call',
  ended: 'Call ended',
};
const AGENT_STATES = {
  offline: 'Not on the call',
  waiting: 'Waiting to join',
  initializing: 'Getting ready',
  idle: 'Idle',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
};
const OUTCOMES = {
  will_pay_on_time: ['Will pay on time', 'good'],
  already_paid: ['Already paid', 'good'],
  promise_to_pay: ['Promise to pay', 'good'],
  hardship: ['Hardship', 'attention'],
  dispute: ['Dispute', 'attention'],
  wrong_number: ['Wrong number', 'neutral'],
  third_party: ['Third party answered', 'neutral'],
  callback_requested: ['Callback requested', 'neutral'],
  refused_or_stop: ['Refused / asked to stop', 'attention'],
  verification_failed: ['Verification failed', 'attention'],
  no_response: ['No response', 'neutral'],
};

const inr = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
const dateFormat = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
const dateTimeFormat = new Intl.DateTimeFormat('en-IN', {
  weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
});

const formatDate = (iso) => dateFormat.format(new Date(`${iso}T00:00`));
const formatDateTime = (iso) => dateTimeFormat.format(new Date(iso));
const formatDuration = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
const yesNo = (value) => (value ? 'Yes' : 'No');
const languageName = (code) => LANGUAGES[code] ?? code;
const sentenceCase = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const isOverdue = (b) => b.days_overdue > 0;

const OUTCOME_FIELDS = [
  ['verified', 'Identity verified', yesNo],
  ['promise_to_pay_date', 'Promised payment date', formatDate],
  ['callback_at', 'Callback at', formatDateTime],
  ['payment_link_sent', 'Payment link sent', yesNo],
  ['escalation_reason', 'Escalation reason', String],
  ['language_final', 'Final language', languageName],
  ['turns', 'Turns', String],
  ['duration_s', 'Duration', formatDuration],
  ['notes', 'Notes', String],
  ['call_id', 'Call ID', String],
];

const $ = (id) => document.getElementById(id);
const ui = {
  status: $('call-status'),
  statusText: $('call-status-text'),
  timer: $('call-timer'),
  select: $('borrower-select'),
  card: $('borrower-card'),
  start: $('start-btn'),
  mute: $('mute-btn'),
  end: $('end-btn'),
  notice: $('notice'),
  agentState: $('agent-state'),
  agentStateText: $('agent-state-text'),
  stages: $('stages'),
  verified: $('verified-text'),
  language: $('language-text'),
  transcript: $('transcript'),
  transcriptEmpty: $('transcript-empty'),
  outcome: $('outcome'),
  outcomeEmpty: $('outcome-empty'),
  outcomeLabel: $('outcome-label'),
  outcomeEscalate: $('outcome-escalate'),
  outcomeFields: $('outcome-fields'),
  outcomeJson: $('outcome-json'),
  audioSink: $('audio-sink'),
};

let borrowers = [];
let room = null;
let mic = null;
let phase = 'idle';
let endedBy = null;
let outcomeReceived = false;
let agentTimer = null;
let clockTimer = null;
let callStartedAt = null;
let stickToBottom = true;
const segments = new Map();

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderKv(dl, rows) {
  dl.replaceChildren(...rows.map(([label, value]) => {
    const row = el('div');
    row.append(el('dt', '', label), el('dd', '', value));
    return row;
  }));
}

function showNotice(tone, title, ...details) {
  ui.notice.dataset.tone = tone;
  ui.notice.replaceChildren(...(title ? [el('strong', '', title)] : []), ...details);
  ui.notice.hidden = false;
}

function clearNotice() {
  ui.notice.hidden = true;
  ui.notice.replaceChildren();
}

function setPhase(next) {
  phase = next;
  const connected = next === 'waiting' || next === 'live';
  const locked = next === 'connecting' || connected || borrowers.length === 0;
  ui.status.dataset.phase = next;
  ui.statusText.textContent = PHASES[next];
  ui.timer.hidden = callStartedAt === null;
  ui.select.disabled = locked;
  ui.start.disabled = locked;
  ui.start.textContent = next === 'ended' ? 'Start new call' : 'Start call';
  ui.end.disabled = !connected;
  ui.mute.disabled = !connected;
}

// Disabling the focused call button drops focus to <body>; hand it to the control that is now live.
function keepFocusOn(button) {
  const active = document.activeElement;
  if (active === ui.start || active === ui.end || active === document.body) button.focus();
}

function setAgentState(state) {
  ui.agentState.dataset.state = state;
  ui.agentStateText.textContent = AGENT_STATES[state] ?? sentenceCase(state);
}

function setMuted(muted) {
  ui.mute.dataset.muted = String(muted);
  ui.mute.textContent = muted ? 'Unmute mic' : 'Mute mic';
}

function selectedBorrower() {
  return borrowers.find((b) => b.id === ui.select.value);
}

function renderBorrowerCard(b) {
  const overdue = isOverdue(b);
  const head = el('div', 'card-head');
  const badge = el('span', 'badge', overdue ? `Overdue ${b.days_overdue} days` : 'Upcoming');
  badge.dataset.tone = overdue ? 'attention' : 'neutral';
  head.append(el('p', 'card-name', b.full_name), badge);

  const rows = [['Loan', sentenceCase(b.loan_type)], ['Loan ID', b.loan_id], ['EMI', inr.format(b.emi_amount)]];
  if (overdue) {
    rows.push(['Overdue amount', inr.format(b.overdue_amount)], ['Was due', formatDate(b.due_date)]);
  } else {
    rows.push(['Due date', formatDate(b.due_date)]);
  }
  rows.push(['Language', languageName(b.preferred_language)]);
  const details = el('dl', 'kv');
  renderKv(details, rows);

  const verify = el('p', 'card-verify');
  verify.append(
    el('span', 'card-verify-label', 'Verification answer (demo)'),
    `Date of birth ${formatDate(b.dob)}, or phone ending ${b.phone_last4}`,
  );
  ui.card.replaceChildren(head, details, verify);
}

function resetCallView() {
  segments.clear();
  ui.transcript.replaceChildren();
  ui.transcriptEmpty.hidden = false;
  stickToBottom = true;
  ui.outcome.hidden = true;
  ui.outcomeEmpty.hidden = false;
  outcomeReceived = false;
  markStage(null);
  ui.verified.textContent = '–';
  delete ui.verified.dataset.tone;
  ui.language.textContent = '–';
  callStartedAt = null;
  endedBy = null;
  setMuted(false);
  setAgentState('offline');
}

function markStage(stage) {
  const steps = [...ui.stages.children];
  const current = steps.findIndex((step) => step.dataset.stage === stage);
  steps.forEach((step, i) => {
    step.dataset.status = i < current ? 'done' : i === current ? 'current' : 'todo';
    if (i === current) step.setAttribute('aria-current', 'step');
    else step.removeAttribute('aria-current');
  });
}

function renderStage({ stage, verified, language }) {
  markStage(stage);
  ui.verified.textContent = verified ? 'Verified' : 'Not yet verified';
  ui.verified.dataset.tone = verified ? 'good' : 'neutral';
  ui.language.textContent = languageName(language);
}

function renderOutcome(record) {
  outcomeReceived = true;
  const [label, tone] = OUTCOMES[record.outcome] ?? [record.outcome, 'neutral'];
  ui.outcomeLabel.textContent = label;
  ui.outcomeLabel.dataset.tone = tone;
  ui.outcomeEscalate.hidden = !record.escalate_to_human;
  renderKv(ui.outcomeFields, OUTCOME_FIELDS
    .filter(([key]) => record[key] !== null && record[key] !== undefined && record[key] !== '')
    .map(([key, name, format]) => [name, format(record[key])]));
  ui.outcomeJson.textContent = JSON.stringify(record, null, 2);
  ui.outcomeEmpty.hidden = true;
  ui.outcome.hidden = false;
  ui.outcome.scrollIntoView({ block: 'nearest' });
}

function transcriptLine(segmentId, speaker) {
  let line = segments.get(segmentId);
  if (!line) {
    const item = el('li', `turn turn-${speaker}`);
    const text = el('p', 'turn-text');
    item.append(el('span', 'turn-who', speaker === 'agent' ? 'Agent' : 'Borrower'), text);
    ui.transcript.append(item);
    ui.transcriptEmpty.hidden = true;
    line = { item, text };
    segments.set(segmentId, line);
  }
  line.item.classList.add('interim');
  return line;
}

// Agent turns arrive as one stream of deltas; caller turns arrive as a new stream per interim result,
// each holding the full text so far. Showing the latest stream's text per segment handles both.
async function onTranscription(reader, { identity }) {
  const attributes = reader.info.attributes ?? {};
  const speaker = identity === room.localParticipant.identity ? 'borrower' : 'agent';
  const line = transcriptLine(attributes[SEGMENT_ID_ATTR] ?? reader.info.id, speaker);
  let text = '';
  for await (const chunk of reader) {
    text += chunk;
    line.text.textContent = text;
    if (stickToBottom) ui.transcript.scrollTop = ui.transcript.scrollHeight;
  }
  const final = speaker === 'agent' || attributes[FINAL_ATTR] === 'true';
  line.item.classList.toggle('interim', !final);
}

function onCallData(payload, _participant, _kind, topic) {
  if (topic !== CALL_TOPIC) return;
  new Response(payload).json()
    .then((message) => {
      if (message.type === 'state') renderStage(message);
      else if (message.type === 'outcome') renderOutcome(message.record);
    })
    .catch((err) => console.warn(`Ignoring a malformed ${CALL_TOPIC} message`, err));
}

const isAgent = (participant) => participant.kind === ParticipantKind.AGENT;

function tickClock() {
  ui.timer.textContent = formatDuration((Date.now() - callStartedAt) / 1000);
}

function onAgentJoined(agent) {
  clearTimeout(agentTimer);
  clearNotice();
  if (callStartedAt === null) {
    callStartedAt = Date.now();
    tickClock();
    clockTimer = setInterval(tickClock, 1000);
  }
  setPhase('live');
  setAgentState(agent.attributes[AGENT_STATE_ATTR] ?? 'initializing');
}

function onAgentMissing() {
  showNotice(
    'warn',
    `No agent has joined after ${AGENT_JOIN_TIMEOUT_MS / 1000} seconds. `,
    'Check that the agent worker is running (',
    el('code', '', WORKER_COMMAND),
    '). If you just started it, end this call and start a new one.',
  );
}

function onParticipantConnected(participant) {
  if (isAgent(participant)) onAgentJoined(participant);
}

function onParticipantDisconnected(participant) {
  if (!isAgent(participant) || endedBy) return;
  endedBy = 'agent';
  room.disconnect();
}

function onAttributesChanged(changed, participant) {
  if (isAgent(participant) && AGENT_STATE_ATTR in changed) setAgentState(changed[AGENT_STATE_ATTR]);
}

function onTrackSubscribed(track) {
  if (track.kind === Track.Kind.Audio) ui.audioSink.append(track.attach());
}

function onDisconnected(reason) {
  const neverJoined = phase === 'waiting';
  room = null;
  mic?.stop();
  mic = null;
  clearTimeout(agentTimer);
  clearInterval(clockTimer);
  ui.audioSink.replaceChildren();
  segments.forEach((line) => line.item.classList.remove('interim'));
  setAgentState('offline');
  setMuted(false);
  setPhase('ended');
  keepFocusOn(ui.start);

  const by = endedBy ?? (reason === DisconnectReason.ROOM_DELETED ? 'agent' : 'lost');
  if (by === 'agent') {
    const missing = outcomeReceived ? '' : ' No outcome record arrived.';
    showNotice('info', 'The agent ended the call.', missing);
  } else if (by === 'lost') {
    showNotice('error', 'The connection dropped. ', `LiveKit reason: ${DisconnectReason[reason] ?? reason}.`);
  } else if (neverJoined) {
    showNotice('info', '', 'You ended the call before the agent joined.');
  } else {
    clearNotice();
  }
}

function createRoom() {
  const r = new Room();
  const ifCurrent = (handler) => (...args) => (r === room ? handler(...args) : undefined);
  r.on(RoomEvent.ParticipantConnected, ifCurrent(onParticipantConnected))
    .on(RoomEvent.ParticipantDisconnected, ifCurrent(onParticipantDisconnected))
    .on(RoomEvent.ParticipantAttributesChanged, ifCurrent(onAttributesChanged))
    .on(RoomEvent.TrackSubscribed, ifCurrent(onTrackSubscribed))
    .on(RoomEvent.DataReceived, ifCurrent(onCallData))
    .on(RoomEvent.Disconnected, ifCurrent(onDisconnected));
  r.registerTextStreamHandler(TRANSCRIPTION_TOPIC, ifCurrent(onTranscription));
  return r;
}

function micError(err) {
  switch (MediaDeviceFailure.getFailure(err)) {
    case MediaDeviceFailure.PermissionDenied:
      return ['Microphone access is blocked. ',
        'Allow the microphone for this page (the icon in the address bar), then start the call again.'];
    case MediaDeviceFailure.NotFound:
      return ['No microphone found. ', 'Connect a microphone and try again.'];
    case MediaDeviceFailure.DeviceInUse:
      return ['The microphone is in use by another app. ', 'Close it and try again.'];
    default:
      return ['Could not open the microphone. ', String(err?.message ?? err)];
  }
}

async function requestCall(borrowerId) {
  let res;
  try {
    res = await fetch('/api/call', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ borrower_id: borrowerId }),
    });
  } catch {
    throw new Error('The token server is not reachable. Is web.server running?');
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : `Token server answered ${res.status}.`);
  return body;
}

function abortStart(title, detail) {
  mic?.stop();
  mic = null;
  setPhase('idle');
  keepFocusOn(ui.start);
  showNotice('error', title, detail);
}

async function startCall() {
  const borrower = selectedBorrower();
  clearNotice();
  resetCallView();
  setPhase('connecting');

  try {
    mic = await createLocalAudioTrack({ echoCancellation: true, noiseSuppression: true, autoGainControl: true });
  } catch (err) {
    abortStart(...micError(err));
    return;
  }

  let session;
  try {
    session = await requestCall(borrower.id);
  } catch (err) {
    abortStart('Could not get a call token. ', err.message);
    return;
  }

  room = createRoom();
  try {
    await room.connect(session.url, session.token);
    await room.localParticipant.publishTrack(mic);
  } catch (err) {
    const failed = room;
    room = null;
    await failed.disconnect();
    abortStart('Could not connect to LiveKit. ', err.message);
    return;
  }

  room.startAudio();
  setPhase('waiting');
  setAgentState('waiting');
  keepFocusOn(ui.end);
  const agent = [...room.remoteParticipants.values()].find(isAgent);
  if (agent) onAgentJoined(agent);
  else agentTimer = setTimeout(onAgentMissing, AGENT_JOIN_TIMEOUT_MS);
}

function endCall() {
  endedBy ??= 'you';
  room?.disconnect();
}

async function toggleMute() {
  const muted = !mic.isMuted;
  await (muted ? mic.mute() : mic.unmute());
  setMuted(muted);
}

async function loadBorrowers() {
  try {
    const res = await fetch('/api/borrowers');
    if (!res.ok) throw new Error(`The server answered ${res.status}.`);
    borrowers = await res.json();
  } catch (err) {
    ui.select.replaceChildren(new Option('Borrowers unavailable'));
    showNotice('error', 'Could not load borrowers. ', err.message);
    return;
  }
  ui.select.replaceChildren(...borrowers.map((b) => new Option(
    `${b.full_name} · ${sentenceCase(b.loan_type)} · ${isOverdue(b) ? 'Overdue' : 'Upcoming'}`,
    b.id,
  )));
  renderBorrowerCard(borrowers[0]);
  setPhase('idle');
}

ui.select.addEventListener('change', () => renderBorrowerCard(selectedBorrower()));
ui.start.addEventListener('click', startCall);
ui.end.addEventListener('click', endCall);
ui.mute.addEventListener('click', toggleMute);
ui.transcript.addEventListener('scroll', () => {
  const { scrollHeight, scrollTop, clientHeight } = ui.transcript;
  stickToBottom = scrollHeight - scrollTop - clientHeight < STICK_TO_BOTTOM_PX;
});
window.addEventListener('pagehide', () => room?.disconnect());

loadBorrowers();
