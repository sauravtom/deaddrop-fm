(() => {
  const btn = document.getElementById('rec-btn');
  const statusEl = document.getElementById('rec-status');
  if (!btn) return;

  let recording = false;
  let mr = null;
  let chunks = [];

  btn.addEventListener('click', async () => {
    if (recording && mr) {
      mr.stop();
      recording = false;
      btn.textContent = 'Uploading to Deepgram Nova-3…';
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      statusEl.textContent = 'Microphone unavailable in this browser — use the text note form above.';
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      chunks = [];
      mr = new MediaRecorder(stream);
      mr.ondataavailable = (ev) => { if (ev.data.size) chunks.push(ev.data); };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunks, { type: 'audio/webm' });
        const fd = new FormData();
        fd.append('episode_id', btn.dataset.ep);
        fd.append('token', btn.dataset.token);
        fd.append('audio', blob, 'feedback.webm');
        const res = await fetch('/api/feedback/voice', { method: 'POST', body: fd });
        const data = await res.json();
        btn.textContent = 'Record Another Voice Note';
        if (res.ok) {
          statusEl.textContent = `Transcribed (${data.stt_engine}): "${data.transcript}" — rules applied for next episode!`;
        } else {
          statusEl.textContent = `Error: ${data.detail || 'Upload failed'}`;
        }
      };
      mr.start();
      recording = true;
      btn.textContent = 'Stop Recording & Send';
      statusEl.textContent = 'Recording… tap again when finished.';
    } catch {
      statusEl.textContent = 'Microphone permission denied — use the text note form above.';
    }
  });
})();
