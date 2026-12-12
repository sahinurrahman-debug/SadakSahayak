const pttBtn = document.getElementById("pttBtn");
const pttLabel = document.getElementById("pttLabel");
const liveTranscript = document.getElementById("liveTranscript");
const chatLog = document.getElementById("chatLog");
const statusBadge = document.getElementById("statusBadge");
const injuryBanner = document.getElementById("injuryBanner");
const progressText = document.getElementById("progressText");
const resetBtn = document.getElementById("resetBtn");
const ttsAudio = document.getElementById("ttsAudio");

let claimState = {
  policy_number: null,
  vehicle_number: null,
  date_time: null,
  location: null,
  damaged_parts: null,
  third_party_involved: null,
  anyone_hurt: null,
};

let history = [];
let isRecording = false;
let audioCtx = null;
let mediaStream = null;
let processorNode = null;
let sttSocket = null;
let currentTranscript = "";
let pcmChunks = [];

function addMessage(role, text) {
  const wrapper = document.createElement("div");
  wrapper.className = `msg ${role === "user" ? "msg-user" : "msg-agent"}`;
  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  bubble.textContent = text;
  wrapper.appendChild(bubble);
  chatLog.appendChild(wrapper);
  chatLog.scrollTop = chatLog.scrollHeight;
}

function updateClaimUI(claim, updatedFields = []) {
  claimState = { ...claimState, ...claim };
  const fields = [
    "policy_number",
    "vehicle_number",
    "date_time",
    "location",
    "damaged_parts",
    "third_party_involved",
    "anyone_hurt",
  ];

  let filledCount = 0;
  fields.forEach((field) => {
    const valEl = document.getElementById(`val-${field}`);
    const cardEl = document.querySelector(`[data-field="${field}"]`);
    const val = claimState[field];

    cardEl.classList.remove("updated");
    if (val !== null && val !== undefined && val !== "") {
      filledCount += 1;
      valEl.textContent = typeof val === "boolean" ? (val ? "Yes" : "No") : String(val);
      valEl.classList.remove("empty");
      if (updatedFields.includes(field)) {
        cardEl.classList.add("updated");
      }
    } else {
      valEl.textContent = "—";
      valEl.classList.add("empty");
    }
  });

  progressText.textContent = `${filledCount} / 7 fields`;
}

function updateStatusUI(status) {
  statusBadge.className = "badge";
  if (status === "PAUSED_FOR_INJURY") {
    statusBadge.classList.add("badge-paused");
    statusBadge.textContent = "PAUSED · CALL 112";
    injuryBanner.classList.remove("hidden");
  } else if (status === "READY_FOR_CONFIRMATION") {
    statusBadge.classList.add("badge-confirm");
    statusBadge.textContent = "READ-BACK";
    injuryBanner.classList.add("hidden");
  } else if (status === "SUBMITTED") {
    statusBadge.classList.add("badge-submitted");
    statusBadge.textContent = "SUBMITTED";
    injuryBanner.classList.add("hidden");
  } else {
    statusBadge.classList.add("badge-collecting");
    statusBadge.textContent = "COLLECTING";
    injuryBanner.classList.add("hidden");
  }
}

function downsampleTo16k(buffer, inputSampleRate) {
  if (inputSampleRate === 16000) return buffer;
  const ratio = inputSampleRate / 16000;
  const newLength = Math.round(buffer.length / ratio);
  const result = new Float32Array(newLength);
  let offsetResult = 0;
  let offsetBuffer = 0;
  while (offsetResult < result.length) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
    let accum = 0;
    let count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
      accum += buffer[i];
      count++;
    }
    result[offsetResult] = accum / (count || 1);
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return result;
}

function floatTo16BitPCM(float32Array) {
  const buffer = new ArrayBuffer(float32Array.length * 2);
  const view = new DataView(buffer);
  for (let i = 0; i < float32Array.length; i++) {
    const s = Math.max(-1, Math.min(1, float32Array[i]));
    view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return buffer;
}

async function startRecording() {
  if (isRecording) return;
  isRecording = true;
  currentTranscript = "";
  pcmChunks = [];
  pttBtn.classList.add("recording");
  pttLabel.textContent = "LISTENING...";
  liveTranscript.textContent = "Listening over roadside audio...";

  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });

    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const source = audioCtx.createMediaStreamSource(mediaStream);
    processorNode = audioCtx.createScriptProcessor(4096, 1, 1);

    const wsProto = location.protocol === "https:" ? "wss:" : "ws:";
    sttSocket = new WebSocket(`${wsProto}//${location.host}/ws/stt`);
    sttSocket.binaryType = "arraybuffer";

    sttSocket.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.transcript || data.text) {
          currentTranscript = data.transcript || data.text;
          liveTranscript.textContent = currentTranscript;
        }
      } catch {
        // Ignore non-JSON control frames
      }
    };

    processorNode.onaudioprocess = (e) => {
      if (!isRecording) return;
      const input = e.inputBuffer.getChannelData(0);
      const downsampled = downsampleTo16k(input, audioCtx.sampleRate);
      const pcm = floatTo16BitPCM(downsampled);
      pcmChunks.push(pcm);
      if (sttSocket && sttSocket.readyState === WebSocket.OPEN) {
        sttSocket.send(pcm);
      }
    };

    source.connect(processorNode);
    processorNode.connect(audioCtx.destination);
  } catch (err) {
    liveTranscript.textContent = `Mic error: ${err.message}`;
    stopRecording(false);
  }
}

async function stopRecording(shouldProcess = true) {
  if (!isRecording) return;
  isRecording = false;
  pttBtn.classList.remove("recording");

  if (processorNode) {
    processorNode.disconnect();
    processorNode = null;
  }
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
  if (audioCtx) {
    await audioCtx.close();
    audioCtx = null;
  }
  if (sttSocket) {
    try {
      sttSocket.close();
    } catch {}
    sttSocket = null;
  }

  if (!shouldProcess) {
    pttLabel.textContent = "HOLD TO SPEAK";
    return;
  }

  pttBtn.classList.add("processing");
  pttLabel.textContent = "PROCESSING...";

  try {
    let finalTranscript = currentTranscript.trim();
    if (!finalTranscript && pcmChunks.length > 0) {
      finalTranscript = await fallbackRestSTT(pcmChunks);
    }

    if (!finalTranscript) {
      liveTranscript.textContent = "Didn't catch that. Hold to speak again.";
      pttBtn.classList.remove("processing");
      pttLabel.textContent = "HOLD TO SPEAK";
      return;
    }

    liveTranscript.textContent = finalTranscript;
    addMessage("user", finalTranscript);
    history.push({ role: "user", content: finalTranscript });

    const turnRes = await fetch("/api/turn", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        transcript: finalTranscript,
        claim: claimState,
        history,
      }),
    });

    if (!turnRes.ok) {
      throw new Error(await turnRes.text());
    }

    const turnData = await turnRes.json();
    updateClaimUI(turnData.claim || {}, turnData.updated_fields || []);
    updateStatusUI(turnData.status || "COLLECTING");

    const reply = turnData.reply || "Please continue.";
    addMessage("agent", reply);
    history.push({ role: "assistant", content: reply });

    await playTimbreTTS(reply, turnData.detected_language || "en-IN");
  } catch (err) {
    liveTranscript.textContent = `Error: ${err.message}`;
  } finally {
    pttBtn.classList.remove("processing");
    pttLabel.textContent = "HOLD TO SPEAK";
  }
}

function encodeWAV(chunks, sampleRate = 16000) {
  const totalBytes = chunks.reduce((acc, c) => acc + c.byteLength, 0);
  const buffer = new ArrayBuffer(44 + totalBytes);
  const view = new DataView(buffer);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };

  writeStr(0, "RIFF");
  view.setUint32(4, 36 + totalBytes, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, totalBytes, true);

  let offset = 44;
  chunks.forEach((chunk) => {
    new Uint8Array(buffer, offset, chunk.byteLength).set(new Uint8Array(chunk));
    offset += chunk.byteLength;
  });

  return new Blob([buffer], { type: "audio/wav" });
}

async function fallbackRestSTT(chunks) {
  const wavBlob = encodeWAV(chunks, 16000);
  const form = new FormData();
  form.append("audio_file", wavBlob, "roadside.wav");
  form.append("language_code", "indic-auto");

  const res = await fetch("/api/stt", { method: "POST", body: form });
  if (!res.ok) return "";
  const data = await res.json();
  return data.transcript || data.text || "";
}

async function playTimbreTTS(text, language) {
  try {
    const res = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language }),
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    ttsAudio.src = url;
    await ttsAudio.play();
  } catch {
    // Autoplay or TTS fallback ignored silently
  }
}

pttBtn.addEventListener("pointerdown", (e) => {
  e.preventDefault();
  startRecording();
});

window.addEventListener("pointerup", () => {
  if (isRecording) stopRecording(true);
});

resetBtn.addEventListener("click", () => {
  claimState = {
    policy_number: null,
    vehicle_number: null,
    date_time: null,
    location: null,
    damaged_parts: null,
    third_party_involved: null,
    anyone_hurt: null,
  };
  history = [];
  updateClaimUI(claimState, []);
  updateStatusUI("COLLECTING");
  chatLog.innerHTML = `
    <div class="msg msg-agent">
      <div class="msg-bubble">
        Namaste! Main SadakSahayak hoon. Aapka accident claim voice se file karunga. Kya hua aur kya koi injured hai?
      </div>
    </div>`;
  liveTranscript.textContent = "Hold button to speak (any language / code-mix)...";
});
