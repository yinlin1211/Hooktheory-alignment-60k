const state = {
  clips: [],
  selected: null,
  mode: "final",
  spectrum: null,
  loadToken: 0,
  animationFrame: null,
};

const clickState = {
  context: null,
  output: null,
  timer: null,
  nextIndex: 0,
  nodes: new Set(),
};

const listEl = document.getElementById("clip-list");
const searchEl = document.getElementById("search");
const audioEl = document.getElementById("audio");
const spectrogramEl = document.getElementById("spectrogram");
const timelineEl = document.getElementById("timeline");
const spectrogramCtx = spectrogramEl.getContext("2d");
const timelineCtx = timelineEl.getContext("2d");
const metronomeEl = document.getElementById("metronome");
const clickVolumeEl = document.getElementById("click-volume");

function setStatus(text, error = false) {
  const element = document.getElementById("status");
  element.textContent = text;
  element.classList.toggle("error", error);
}

function formatTime(seconds) {
  const safe = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
  const minutes = Math.floor(safe / 60);
  const remainder = (safe % 60).toFixed(2).padStart(5, "0");
  return `${minutes}:${remainder}`;
}

function currentModeData() {
  return state.selected?.modes[state.mode] || null;
}

function clipDuration(modeData = currentModeData()) {
  if (!modeData || !state.selected) return 0;
  return modeData.samples / state.selected.sample_rate;
}

function renderList() {
  const query = searchEl.value.trim().toLowerCase();
  const visible = state.clips.filter((clip) =>
    `${clip.song} ${clip.task_id} ${clip.hooktheory_id ?? ""}`
      .toLowerCase()
      .includes(query)
  );
  document.getElementById("count").textContent =
    `${visible.length} / ${state.clips.length}`;
  listEl.replaceChildren();
  if (!visible.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No matching clips.";
    listEl.appendChild(empty);
    return;
  }
  for (const clip of visible) {
    const button = document.createElement("button");
    button.className =
      "clip-button" + (state.selected === clip ? " active" : "");
    const index = document.createElement("span");
    index.className = "clip-index";
    index.textContent = String(clip.index).padStart(2, "0");
    const name = document.createElement("span");
    name.className = "clip-name";
    name.textContent = clip.song;
    const id = document.createElement("span");
    id.className = "clip-id";
    id.textContent = clip.task_id;
    button.append(index, name, id);
    button.addEventListener("click", () => selectClip(clip));
    listEl.appendChild(button);
  }
}

function contextDescription(clip) {
  const sides = [];
  if (clip.context_clamped.start) sides.push("start clamped");
  if (clip.context_clamped.end) sides.push("end clamped");
  if (!sides.length) return "full 2s context available";
  return `${sides.join(" + ")}: maximum available context used`;
}

function updateMetadata() {
  const clip = state.selected;
  const modeData = currentModeData();
  if (!clip || !modeData) return;
  document.getElementById("title").textContent = clip.song;
  document.getElementById("task-id").textContent = clip.task_id;
  document.getElementById("duration").textContent =
    `${formatTime(clipDuration(modeData))}`;
  document.getElementById("beat-count").textContent =
    String(modeData.beats.length);
  document.getElementById("bpm").textContent = clip.bpm ?? "-";
  document.getElementById("meter").textContent =
    clip.meter ? `${clip.meter}/4` : "-";
  const sourceRate = clip.source.sample_rate
    ? `${(clip.source.sample_rate / 1000).toFixed(1)} kHz`
    : "unknown rate";
  document.getElementById("source").textContent =
    `${clip.source.codec} / ${sourceRate}`;
  document.getElementById("context-note").textContent =
    state.mode === "context" ? contextDescription(clip) : "";
  const download = document.getElementById("svl-download");
  download.href = modeData.svl;
  download.download = modeData.svl.split("/").pop();
  document.querySelectorAll(".mode-button").forEach((button) => {
    button.classList.toggle("active", button.dataset.mode === state.mode);
  });
}

function loadImage(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error(`Could not load ${url}`));
    image.src = url;
  });
}

function sizeCanvas(canvas, context) {
  const ratio = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width * ratio));
  const height = Math.max(1, Math.round(rect.height * ratio));
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { width: rect.width, height: rect.height };
}

function finalWindowSeconds() {
  if (!state.selected || state.mode !== "context") return null;
  const window = state.selected.final_window_in_context;
  return {
    start: window.start_sample / state.selected.sample_rate,
    end: window.end_sample / state.selected.sample_rate,
  };
}

function drawWindowShade(context, width, height, duration) {
  const window = finalWindowSeconds();
  if (!window || !duration) return;
  const startX = width * window.start / duration;
  const endX = width * window.end / duration;
  context.fillStyle = "rgba(1, 4, 6, 0.63)";
  context.fillRect(0, 0, startX, height);
  context.fillRect(endX, 0, width - endX, height);
  context.strokeStyle = "rgba(255, 255, 255, 0.66)";
  context.lineWidth = 1;
  context.setLineDash([5, 5]);
  context.beginPath();
  context.moveTo(startX, 0);
  context.lineTo(startX, height);
  context.moveTo(endX, 0);
  context.lineTo(endX, height);
  context.stroke();
  context.setLineDash([]);
}

function drawBeatLines(context, beats, width, height, duration, labels = false) {
  if (!duration) return;
  for (const beat of beats) {
    const time = beat.sample / state.selected.sample_rate;
    const x = width * time / duration;
    context.strokeStyle = beat.downbeat ? "#ffad66" : "#42d6c5";
    context.lineWidth = beat.downbeat ? 3 : 1.25;
    context.globalAlpha = beat.downbeat ? 0.98 : 0.82;
    context.beginPath();
    context.moveTo(x, 0);
    context.lineTo(x, height);
    context.stroke();
    if (labels && (beat.downbeat || beats.length <= 20)) {
      context.fillStyle = beat.downbeat ? "#ffc894" : "#9af7ea";
      context.font = "10px Courier New";
      context.fillText(String(beat.position), Math.min(width - 10, x + 4), 14);
    }
  }
  context.globalAlpha = 1;
}

function drawPlayhead(context, width, height, duration) {
  if (!duration) return;
  const x = width * Math.min(duration, audioEl.currentTime || 0) / duration;
  context.strokeStyle = "#ff5e71";
  context.lineWidth = 2;
  context.beginPath();
  context.moveTo(x, 0);
  context.lineTo(x, height);
  context.stroke();
}

function drawSpectrogram() {
  const { width, height } = sizeCanvas(spectrogramEl, spectrogramCtx);
  spectrogramCtx.clearRect(0, 0, width, height);
  spectrogramCtx.fillStyle = "#05080a";
  spectrogramCtx.fillRect(0, 0, width, height);
  if (state.spectrum) {
    spectrogramCtx.drawImage(state.spectrum, 0, 0, width, height);
  } else {
    spectrogramCtx.fillStyle = "#6f808a";
    spectrogramCtx.font = "12px Courier New";
    spectrogramCtx.fillText("Loading prepared spectrogram...", 18, 28);
  }
  const modeData = currentModeData();
  const duration = clipDuration(modeData);
  if (modeData) {
    drawWindowShade(spectrogramCtx, width, height, duration);
    drawBeatLines(spectrogramCtx, modeData.beats, width, height, duration);
    drawPlayhead(spectrogramCtx, width, height, duration);
  }
}

function drawTimeline() {
  const { width, height } = sizeCanvas(timelineEl, timelineCtx);
  timelineCtx.clearRect(0, 0, width, height);
  timelineCtx.fillStyle = "#0c1013";
  timelineCtx.fillRect(0, 0, width, height);
  const modeData = currentModeData();
  const duration = clipDuration(modeData);
  if (!modeData || !duration) return;

  timelineCtx.strokeStyle = "#33414a";
  timelineCtx.lineWidth = 1;
  for (let second = 0; second <= Math.ceil(duration); second += 1) {
    const x = width * second / duration;
    timelineCtx.globalAlpha = second % 5 === 0 ? 0.65 : 0.25;
    timelineCtx.beginPath();
    timelineCtx.moveTo(x, 24);
    timelineCtx.lineTo(x, height);
    timelineCtx.stroke();
    if (second % 5 === 0) {
      timelineCtx.globalAlpha = 1;
      timelineCtx.fillStyle = "#7f8d96";
      timelineCtx.font = "10px Courier New";
      timelineCtx.fillText(`${second}s`, x + 3, 15);
    }
  }
  timelineCtx.globalAlpha = 1;
  drawWindowShade(timelineCtx, width, height, duration);
  drawBeatLines(timelineCtx, modeData.beats, width, height, duration, true);
  drawPlayhead(timelineCtx, width, height, duration);
}

function nearestBeat(time) {
  const beats = currentModeData()?.beats || [];
  if (!beats.length) return null;
  return beats.reduce((nearest, beat) => {
    const beatTime = beat.sample / state.selected.sample_rate;
    const distance = Math.abs(beatTime - time);
    return !nearest || distance < nearest.distance
      ? { beat, time: beatTime, distance }
      : nearest;
  }, null);
}

function updateReadouts() {
  const duration = clipDuration();
  const current = Math.min(duration, audioEl.currentTime || 0);
  document.getElementById("visual-readout").textContent =
    `${formatTime(current)} / ${formatTime(duration)}`;
  const nearest = nearestBeat(current);
  document.getElementById("nearest-beat").textContent = nearest
    ? `Nearest: ${formatTime(nearest.time)} | bar position ${nearest.beat.position}` +
      (nearest.beat.downbeat ? " | downbeat" : "")
    : "Nearest beat: -";
}

function drawAll() {
  drawSpectrogram();
  drawTimeline();
  updateReadouts();
}

function animationLoop() {
  drawAll();
  if (!audioEl.paused && !audioEl.ended) {
    state.animationFrame = requestAnimationFrame(animationLoop);
  }
}

function stopClicks() {
  if (clickState.timer) {
    clearTimeout(clickState.timer);
    clickState.timer = null;
  }
  for (const node of clickState.nodes) {
    try {
      node.stop();
    } catch (_) {
      // The node may already have ended.
    }
  }
  clickState.nodes.clear();
}

function ensureClickContext() {
  if (clickState.context) return;
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) return;
  clickState.context = new AudioContextClass();
  clickState.output = clickState.context.createGain();
  clickState.output.connect(clickState.context.destination);
}

function firstBeatIndex(beats, time) {
  let low = 0;
  let high = beats.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    const beatTime = beats[middle].sample / state.selected.sample_rate;
    if (beatTime < time) low = middle + 1;
    else high = middle;
  }
  return low;
}

function scheduleClick(beat, when) {
  const oscillator = clickState.context.createOscillator();
  const gain = clickState.context.createGain();
  oscillator.type = beat.downbeat ? "sine" : "square";
  oscillator.frequency.setValueAtTime(beat.downbeat ? 1320 : 850, when);
  const volume = Number(clickVolumeEl.value);
  gain.gain.setValueAtTime(0.0001, when);
  gain.gain.exponentialRampToValueAtTime(
    Math.max(0.0001, volume * (beat.downbeat ? 0.5 : 0.3)),
    when + 0.004
  );
  gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.065);
  oscillator.connect(gain);
  gain.connect(clickState.output);
  clickState.nodes.add(oscillator);
  oscillator.onended = () => clickState.nodes.delete(oscillator);
  oscillator.start(when);
  oscillator.stop(when + 0.07);
}

function scheduleClicks() {
  clickState.timer = null;
  const beats = currentModeData()?.beats || [];
  if (!metronomeEl.checked || audioEl.paused || !beats.length) return;
  const now = audioEl.currentTime;
  const horizon = now + 0.14;
  const contextNow = clickState.context.currentTime;
  while (clickState.nextIndex < beats.length) {
    const beat = beats[clickState.nextIndex];
    const time = beat.sample / state.selected.sample_rate;
    if (time > horizon) break;
    if (time >= now - 0.02) {
      scheduleClick(beat, contextNow + Math.max(0, time - now));
    }
    clickState.nextIndex += 1;
  }
  clickState.timer = setTimeout(scheduleClicks, 40);
}

async function startClicks() {
  stopClicks();
  if (!metronomeEl.checked || audioEl.paused) return;
  ensureClickContext();
  if (!clickState.context) return;
  if (clickState.context.state === "suspended") {
    await clickState.context.resume();
  }
  const beats = currentModeData()?.beats || [];
  clickState.nextIndex = firstBeatIndex(
    beats,
    Math.max(0, audioEl.currentTime - 0.02)
  );
  scheduleClicks();
}

function seekFromCanvas(event, canvas) {
  const rect = canvas.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  audioEl.currentTime = ratio * clipDuration();
  drawAll();
  startClicks();
}

async function loadMode() {
  const token = ++state.loadToken;
  const modeData = currentModeData();
  if (!modeData) return;
  stopClicks();
  audioEl.pause();
  state.spectrum = null;
  audioEl.src = modeData.audio;
  audioEl.load();
  updateMetadata();
  drawAll();
  setStatus("LOADING");
  try {
    state.spectrum = await loadImage(modeData.spectrum);
    if (token !== state.loadToken) return;
    setStatus(state.mode === "final" ? "FINAL CROP" : "2S CONTEXT");
    drawAll();
  } catch (error) {
    if (token !== state.loadToken) return;
    setStatus("LOAD ERROR", true);
    console.error(error);
    drawAll();
  }
}

function selectClip(clip) {
  state.selected = clip;
  renderList();
  loadMode();
}

function setMode(mode) {
  if (!state.selected || mode === state.mode) return;
  state.mode = mode;
  loadMode();
}

document.querySelectorAll(".mode-button").forEach((button) => {
  button.addEventListener("click", () => setMode(button.dataset.mode));
});

searchEl.addEventListener("input", renderList);
spectrogramEl.addEventListener("click", (event) =>
  seekFromCanvas(event, spectrogramEl)
);
timelineEl.addEventListener("click", (event) =>
  seekFromCanvas(event, timelineEl)
);
metronomeEl.addEventListener("change", startClicks);
clickVolumeEl.addEventListener("input", startClicks);
audioEl.addEventListener("play", () => {
  if (state.animationFrame) cancelAnimationFrame(state.animationFrame);
  animationLoop();
  startClicks();
});
audioEl.addEventListener("pause", () => {
  stopClicks();
  drawAll();
});
audioEl.addEventListener("ended", () => {
  stopClicks();
  drawAll();
});
audioEl.addEventListener("seeked", () => {
  drawAll();
  startClicks();
});
audioEl.addEventListener("timeupdate", updateReadouts);
window.addEventListener("resize", drawAll);

async function initialize() {
  try {
    let payload = window.EMBEDDED_CLIPS;
    if (!payload) {
      const response = await fetch("data/clips.json");
      if (!response.ok) {
        throw new Error(`Metadata request failed (${response.status})`);
      }
      payload = await response.json();
    }
    if (!Array.isArray(payload.clips) || payload.clips.length !== 10) {
      throw new Error("Expected exactly 10 clips");
    }
    state.clips = payload.clips;
    renderList();
    selectClip(state.clips[0]);
  } catch (error) {
    setStatus("DATA ERROR", true);
    document.getElementById("title").textContent = error.message;
    console.error(error);
  }
}

initialize();
