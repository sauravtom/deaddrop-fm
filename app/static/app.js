(() => {
  const state = {
    data: null,
    activeEpisodeId: null,
    speedIdx: 0,
    speeds: [1, 1.25, 1.5, 2],
    votedSegments: {},
    selectedTopics: new Set(['hacker-news-daily']),
    customInputs: [],
    enabledConnectors: new Set(['github', 'box', 'pinecone', 'deepgram', 'llm', 'youtube']),
    onbStep: 1,
    forceOnboarding: false,
    recording: false,
    mediaRecorder: null,
    audioChunks: [],
    resumeTimeAfterInterrupt: null,
    vuCtx: null,
    vuAnalyser: null,
    vuSourceAttached: false,
  };

  const CONNECTOR_LABELS = {
    github: { title: 'GitHub', group: 'source', desc: 'Pull releases, commits & issues from starred or watched repos' },
    box: { title: 'Box Docs & Archive', group: 'source', desc: 'Pull PDFs/memos from /DeadDrop/Inbox and archive finished MP3s' },
    youtube: { title: 'YouTube Playlist', group: 'output', desc: 'Automatically create a YouTube playlist & upload every episode MP4' },
    deepgram: { title: 'Deepgram Voices & Mic', group: 'engine', desc: 'Optional Aura-2 TTS & Nova-3 STT (free neural voices active otherwise)' },
    llm: { title: 'LLM Scriptwriter', group: 'engine', desc: 'Optional Claude / Anthropic / OpenRouter for custom banter & Q&A' },
    pinecone: { title: 'Pinecone Memory', group: 'engine', desc: 'Optional vector memory for multi-day storylines & deduplication' },
    workos: { title: 'WorkOS AuthKit', group: 'auth', desc: 'Optional account sign-in (infrastructure only, not a news connector)' },
  };

  const $ = (id) => document.getElementById(id);

  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function toast(msg, ms = 2800) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add('hidden'), ms);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      const txt = await res.text();
      throw new Error(txt || `HTTP ${res.status}`);
    }
    return res.json();
  }

  async function copyText(text, msg) {
    try {
      await navigator.clipboard.writeText(text);
      toast(msg || 'Copied to clipboard');
    } catch {
      toast(text, 4000);
    }
  }

  async function loadBootstrap(selectEpId = null) {
    const data = await api('/api/bootstrap');
    state.data = data;

    if (data.user?.selected_topics?.length) {
      state.selectedTopics = new Set(data.user.selected_topics);
    }
    if (data.user?.enabled_connectors?.length) {
      state.enabledConnectors = new Set(data.user.enabled_connectors);
    }

    const params = new URLSearchParams(window.location.search);
    const queryEp = selectEpId || params.get('ep');
    if (queryEp && data.episodes.some((e) => e.id === queryEp)) {
      state.activeEpisodeId = queryEp;
    } else if (!state.activeEpisodeId || !data.episodes.some((e) => e.id === state.activeEpisodeId)) {
      state.activeEpisodeId = data.episodes[0]?.id || null;
    }

    const showOnboarding = state.forceOnboarding || !data.user || !data.user.onboarding_done;
    renderHeader(showOnboarding);

    if (showOnboarding) {
      $('onboarding-root').classList.remove('hidden');
      $('studio-root').classList.add('hidden');
      if (data.user && state.onbStep === 1 && !state.forceOnboarding) {
        goToStep(2);
      } else {
        goToStep(state.onbStep);
      }
      renderOnboarding();
    } else {
      $('onboarding-root').classList.add('hidden');
      $('studio-root').classList.remove('hidden');
      renderOnAir();
      renderBeats();
      renderBrain();
    }
  }

  function renderHeader(inOnboarding) {
    const audit = state.data.connectors?.audit || {};
    $('zero-key-pill').textContent = `${audit.raw_api_keys_in_env ?? 0} keys in env`;
    $('station-sub').textContent = audit.mock_mode
      ? 'DEMO MODE · SIMULATED CONNECTORS'
      : 'LIVE · SPRITES 2.0 GATEWAY';

    $('studio-tabs').classList.toggle('hidden', inOnboarding);
    $('btn-produce').classList.toggle('hidden', inOnboarding);
    $('btn-open-onboarding').classList.toggle('hidden', inOnboarding);

    const user = state.data.user;
    if (user) {
      $('user-chip').textContent = user.name;
      $('user-chip').classList.remove('hidden');
      $('btn-logout').classList.remove('hidden');
    } else {
      $('user-chip').classList.add('hidden');
      $('btn-logout').classList.add('hidden');
    }
  }

  /* ----------------------------------------------------------------
     ONBOARDING WIZARD
     ---------------------------------------------------------------- */
  function goToStep(step) {
    state.onbStep = step;
    for (let i = 1; i <= 4; i++) {
      $(`onb-step-${i}`).classList.toggle('hidden', i !== step);
      const ind = $(`step-ind-${i}`);
      ind.classList.toggle('active', i === step);
      ind.classList.toggle('done', i < step);
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function renderOnboarding() {
    // Sample audio player
    const sample = state.data.sample_episode;
    if (sample) {
      $('sample-title').textContent = sample.title;
      $('sample-cover').src = sample.cover_url || '/assets/cover_base.jpg';
      $('sample-dur').textContent = fmtTime(sample.duration_sec);
      const a = $('sample-audio-el');
      if (a.getAttribute('data-src') !== sample.audio_url) {
        a.src = sample.audio_url;
        a.setAttribute('data-src', sample.audio_url);
      }
    }

    // Account badge
    const workosConn = (state.data.connectors?.connectors || []).find((c) => c.provider === 'workos');
    if (workosConn?.mode === 'gateway') {
      $('workos-mode-badge').textContent = 'WorkOS AuthKit · Live SSO';
      $('workos-note').textContent = 'Redirects through Fly.io WorkOS SSO with zero secrets on disk.';
    } else {
      $('workos-mode-badge').textContent = 'Listener Account · Ready';
    }

    // Step 2: Apple News style topic tiles (Hacker News Daily on by default)
    const topics = state.data.catalog || [];
    $('topic-grid').innerHTML = topics
      .map((t) => {
        const sel = state.selectedTopics.has(t.id);
        const defBadge = t.default ? ' <span class="mode-badge mode-gateway" style="margin-left:4px;font-size:10px;">default</span>' : '';
        return `
          <button type="button" class="topic-tile ${sel ? 'selected' : ''}" data-topic="${esc(t.id)}" style="background:${sel ? t.accent : '#ffffff'}">
            <div>
              <div class="tile-swatch" style="background:${esc(t.swatch)}"></div>
              <div class="tile-title">${esc(t.title)}${defBadge}</div>
            </div>
            <div class="tile-sub">${esc(t.subtitle)}</div>
            <span class="tile-check" aria-hidden="true">✓</span>
          </button>
        `;
      })
      .join('');

    $('topic-grid').querySelectorAll('.topic-tile').forEach((tile) => {
      tile.addEventListener('click', () => {
        const id = tile.dataset.topic;
        if (state.selectedTopics.has(id)) state.selectedTopics.delete(id);
        else state.selectedTopics.add(id);
        renderOnboarding();
      });
    });

    const total = state.selectedTopics.size + state.customInputs.length;
    $('topic-count-label').textContent = `${total} selected`;

    $('custom-chips').innerHTML = state.customInputs
      .map(
        (txt, idx) =>
          `<span class="custom-chip">${esc(txt)} <button type="button" data-rm-custom="${idx}" aria-label="Remove">×</button></span>`
      )
      .join('');
    $('custom-chips').querySelectorAll('[data-rm-custom]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.customInputs.splice(Number(btn.dataset.rmCustom), 1);
        renderOnboarding();
      });
    });

    // Step 3: Input & Output Connectors (WorkOS intentionally excluded — auth infra, not a news connector)
    const connMap = {};
    (state.data.connectors?.connectors || []).forEach((c) => { connMap[c.provider] = c; });

    const renderToggleRow = (provider) => {
      const c = connMap[provider] || { provider, mode: 'unconfigured', ping: {} };
      const meta = CONNECTOR_LABELS[provider] || { title: provider, desc: c.ping?.detail || '' };
      const isFallbackOk = c.mode === 'unconfigured' && c.ping?.mode === 'fallback_tts';
      const badgeCls =
        c.mode === 'gateway' || isFallbackOk ? 'mode-gateway' : c.mode === 'mock' ? 'mode-mock' : 'mode-unconfigured';
      const badgeTxt = c.mode === 'gateway' ? 'live' : isFallbackOk ? 'neural ready' : c.mode === 'mock' ? 'demo' : 'optional';
      const checked = state.enabledConnectors.has(provider) ? 'checked' : '';
      return `
        <div class="conn-toggle-row">
          <div class="conn-toggle-meta">
            <div class="conn-toggle-title">${esc(meta.title)} <span class="mode-badge ${badgeCls}">${badgeTxt}</span></div>
            <div class="tiny muted">${esc(meta.desc)}</div>
          </div>
          <label class="switch" aria-label="Toggle ${esc(meta.title)}">
            <input type="checkbox" data-conn-toggle="${esc(provider)}" ${checked}>
            <span class="slider"></span>
          </label>
        </div>
      `;
    };

    const builtinRow = (title, desc) => `
      <div class="conn-toggle-row">
        <div class="conn-toggle-meta">
          <div class="conn-toggle-title">${esc(title)} <span class="mode-badge mode-gateway">built-in · on</span></div>
          <div class="tiny muted">${esc(desc)}</div>
        </div>
        <span class="mono tiny status-good">Active</span>
      </div>
    `;

    $('onb-connectors-list').innerHTML = `
      <div class="conn-group-title">Source Connectors · Pull News From</div>
      ${builtinRow('Hacker News Front Page', 'Top stories, article excerpts & top community comments (zero API key)')}
      ${renderToggleRow('github')}
      ${renderToggleRow('box')}
      <div class="conn-group-title" style="margin-top:16px;">Output Connectors · Publish Podcast To</div>
      ${builtinRow('Podcast RSS Feed', 'Auto-generated feed for Apple Podcasts, Pocket Casts, Overcast & Spotify for Creators')}
      ${renderToggleRow('youtube')}
      <details class="studio-engines-details">
        <summary class="mono tiny muted">Advanced: Studio Engines (Voice, AI &amp; Memory)</summary>
        <div style="margin-top:8px;">
          ${renderToggleRow('deepgram')}
          ${renderToggleRow('llm')}
          ${renderToggleRow('pinecone')}
        </div>
      </details>
    `;

    $('onb-connectors-list').querySelectorAll('[data-conn-toggle]').forEach((inp) => {
      inp.addEventListener('change', () => {
        const p = inp.dataset.connToggle;
        if (inp.checked) state.enabledConnectors.add(p);
        else state.enabledConnectors.delete(p);
      });
    });
  }

  function setupSamplePlayer() {
    const a = $('sample-audio-el');
    const play = $('sample-play-btn');
    const scrub = $('sample-scrub');

    play.addEventListener('click', () => {
      if (a.paused) {
        a.play().catch((e) => toast(`Playback error: ${e.message}`));
        play.textContent = '❚❚';
      } else {
        a.pause();
        play.textContent = '▶';
      }
    });
    a.addEventListener('loadedmetadata', () => {
      $('sample-dur').textContent = fmtTime(a.duration);
    });
    a.addEventListener('timeupdate', () => {
      const dur = a.duration || 1;
      scrub.value = (a.currentTime / dur) * 100;
      $('sample-cur').textContent = fmtTime(a.currentTime);
    });
    a.addEventListener('ended', () => { play.textContent = '▶'; });
    scrub.addEventListener('input', () => {
      const dur = a.duration || 1;
      a.currentTime = (parseFloat(scrub.value) / 100) * dur;
    });
  }

  function setupOnboardingHandlers() {
    $('workos-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = $('onb-name').value.trim();
      const email = $('onb-email').value.trim();
      const btn = $('btn-workos-submit');
      btn.disabled = true;
      try {
        const start = await api('/api/auth/workos/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email }),
        });
        if (start.mode === 'workos_live' && start.authorize_url) {
          window.location.href = start.authorize_url;
          return;
        }
        await api('/api/auth/demo', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, email }),
        });
        state.forceOnboarding = true;
        goToStep(2);
        await loadBootstrap();
        toast(`Signed in as ${name}`);
      } catch (err) {
        toast(`Sign-in failed: ${err.message}`);
      } finally {
        btn.disabled = false;
      }
    });

    $('btn-add-custom').addEventListener('click', () => {
      const inp = $('custom-topic-input');
      const v = inp.value.trim();
      if (!v) return;
      state.customInputs.push(v);
      inp.value = '';
      renderOnboarding();
    });
    $('custom-topic-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        $('btn-add-custom').click();
      }
    });

    $('btn-back-1').addEventListener('click', () => goToStep(1));
    $('btn-to-step-3').addEventListener('click', () => goToStep(3));
    $('btn-back-2').addEventListener('click', () => goToStep(2));

    $('btn-create-podcast').addEventListener('click', async () => {
      const btn = $('btn-create-podcast');
      btn.disabled = true;
      goToStep(4);
      $('launch-progress').classList.remove('hidden');
      $('launch-done').classList.add('hidden');
      const consoleEl = $('onb-run-console');
      consoleEl.innerHTML = '';

      try {
        const res = await api('/api/onboarding/complete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            selected_topics: Array.from(state.selectedTopics),
            custom_inputs: state.customInputs,
            enabled_connectors: Array.from(state.enabledConnectors),
            show_name: $('onb-show-name').value.trim() || 'DeadDrop FM',
            target_minutes: $('onb-length').value,
          }),
        });

        const es = new EventSource(`/api/runs/${encodeURIComponent(res.run_id)}/stream`);
        es.onmessage = async (ev) => {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'log') {
            const line = document.createElement('div');
            line.innerHTML = `<span class="log-stage">[${esc(msg.stage)}]</span> ${esc(msg.message)}`;
            consoleEl.appendChild(line);
            consoleEl.scrollTop = consoleEl.scrollHeight;
          } else if (msg.type === 'status') {
            es.close();
            btn.disabled = false;
            if (msg.status === 'done') {
              $('launch-progress').classList.add('hidden');
              $('launch-done').classList.remove('hidden');
              $('reveal-rss-url').value = msg.rss_url || res.rss_url;
              $('reveal-pl-url').value = msg.playlist_url || res.playlist_url;
              $('reveal-pl-open').href = msg.playlist_url || res.playlist_url;
              $('reveal-pl-label').textContent =
                msg.playlist_mode === 'youtube_live'
                  ? 'Live YouTube Playlist URL'
                  : 'Video Playlist URL (Local Preview)';
              const tok = encodeURIComponent(state.data?.feed_token || '');
              $('reveal-video').src = `/episodes/${encodeURIComponent(msg.episode_id)}/video.mp4?token=${tok}`;
              if ($('launch-proof-line') && msg.engines) {
                $('launch-proof-line').textContent = `✓ Audio: ${msg.engines.tts} · Script: ${msg.engines.llm} · 0 keys in env`;
              }
              state.activeEpisodeId = msg.episode_id;
              toast('Episode 1 is live!');
            } else {
              const errLine = document.createElement('div');
              errLine.className = 'log-error';
              errLine.textContent = `Error: ${msg.error}`;
              consoleEl.appendChild(errLine);
            }
          }
        };
        es.onerror = () => {
          es.close();
          btn.disabled = false;
        };
      } catch (err) {
        btn.disabled = false;
        toast(`Could not create podcast: ${err.message}`);
      }
    });

    $('btn-copy-reveal-rss').addEventListener('click', () =>
      copyText($('reveal-rss-url').value, 'RSS feed URL copied!')
    );
    $('btn-copy-reveal-pl').addEventListener('click', () =>
      copyText($('reveal-pl-url').value, 'Playlist URL copied!')
    );
    $('btn-enter-studio').addEventListener('click', async () => {
      state.forceOnboarding = false;
      await loadBootstrap(state.activeEpisodeId);
    });

    $('btn-open-onboarding').addEventListener('click', () => {
      state.forceOnboarding = true;
      state.onbStep = 2;
      renderHeader(true);
      $('onboarding-root').classList.remove('hidden');
      $('studio-root').classList.add('hidden');
      goToStep(2);
      renderOnboarding();
    });

    $('btn-logout').addEventListener('click', async () => {
      await api('/api/auth/logout', { method: 'POST' });
      state.forceOnboarding = true;
      state.onbStep = 1;
      await loadBootstrap();
    });
  }

  /* ----------------------------------------------------------------
     MAIN STUDIO VIEWS
     ---------------------------------------------------------------- */
  function activeEpisode() {
    return (state.data?.episodes || []).find((e) => e.id === state.activeEpisodeId) || null;
  }

  function renderOnAir() {
    const eps = state.data.episodes || [];
    const picker = $('episode-picker');
    picker.innerHTML = eps
      .map(
        (ep) =>
          `<button type="button" class="ep-pill ${ep.id === state.activeEpisodeId ? 'active' : ''}" data-ep="${esc(ep.id)}">${esc(ep.title)}</button>`
      )
      .join('');
    picker.querySelectorAll('.ep-pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeEpisodeId = btn.dataset.ep;
        renderOnAir();
        renderBrain();
      });
    });

    const ep = activeEpisode();
    if (!ep) return;

    const tok = encodeURIComponent(state.data.feed_token || '');
    const audioEl = $('audio-el');
    const targetSrc = `/episodes/${encodeURIComponent(ep.id)}/audio.mp3?token=${tok}`;
    if (audioEl.getAttribute('data-ep') !== ep.id) {
      audioEl.src = targetSrc;
      audioEl.setAttribute('data-ep', ep.id);
      $('btn-play').textContent = '▶';
      $('time-cur').textContent = '00:00';
      $('time-dur').textContent = fmtTime(ep.duration_sec);
      $('scrub-range').value = 0;
    }
    $('episode-cover').src = ep.cover_path
      ? `/episodes/${encodeURIComponent(ep.id)}/cover.png?token=${tok}`
      : '/assets/cover_base.jpg';
    $('link-download-mp3').href = targetSrc;
    $('link-download-mp4').href = `/episodes/${encodeURIComponent(ep.id)}/video.mp4?token=${tok}`;
    $('link-download-mp4').classList.toggle('hidden', !ep.video_path);
    $('link-open-playlist').href = state.data.playlist?.url || '#';

    $('ep-title').textContent = ep.title;
    const hosts = (ep.hosts || ['Maya', 'Devon']).join(' & ');
    $('ep-meta').innerHTML = `
      <span>${esc(hosts)}</span>
      <span>${fmtTime(ep.duration_sec)}</span>
      <span>${ep.segments.length} segments</span>
      <span>${ep.box_audio_file_id ? 'Box: archived' : 'Box: pending'}</span>
      <span>${ep.feedback_count || 0} feedback</span>
    `;

    const adapt = $('adapt-banner');
    if (ep.adaptation_note) {
      adapt.innerHTML = `<strong>Adapted from your feedback:</strong> ${esc(ep.adaptation_note)}`;
      adapt.classList.remove('hidden');
    } else {
      adapt.classList.add('hidden');
    }

    const list = $('segment-list');
    list.innerHTML = ep.segments
      .map((seg) => {
        const voted = state.votedSegments[seg.id];
        const ts = fmtTime((seg.start_ms || 0) / 1000);
        const tags = (seg.topic_tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
        const storyBadge = seg.storyline_key
          ? `<span class="tag tag-storyline">thread: ${esc(seg.storyline_key)}</span>`
          : '';
        const srcLink = seg.source_urls?.[0]
          ? `<a class="tiny mono" href="${esc(seg.source_urls[0])}" target="_blank" rel="noopener">source ↗</a>`
          : '';
        const turnsHtml = (seg.transcript || [])
          .map(
            (t) =>
              `<div class="turn" data-start="${t.start_ms}" data-end="${t.end_ms}">
                <span class="${t.slot === 'b' ? 'speaker-b' : 'speaker-a'}">${esc(t.speaker)}</span>
                <span>${esc(t.text)}</span>
              </div>`
          )
          .join('');
        return `
          <article class="segment-card" data-seg-id="${esc(seg.id)}" data-start="${seg.start_ms}" data-end="${seg.end_ms}">
            <div class="seg-top">
              <button type="button" class="seg-title-btn" data-seek="${(seg.start_ms || 0) / 1000}">
                <span class="seg-ts">[${ts}]</span>${esc(seg.headline)}
              </button>
              <div class="seg-actions">
                <button type="button" class="vote-btn ${voted === 1 ? 'voted-up' : ''}" data-vote="1" data-seg="${esc(seg.id)}">More</button>
                <button type="button" class="vote-btn ${voted === -1 ? 'voted-down' : ''}" data-vote="-1" data-seg="${esc(seg.id)}">Less</button>
              </div>
            </div>
            <div class="tag-row">${storyBadge}${tags}${srcLink}</div>
            <div class="turns">${turnsHtml}</div>
          </article>
        `;
      })
      .join('');

    list.querySelectorAll('[data-seek]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const audio = $('audio-el');
        audio.currentTime = parseFloat(btn.dataset.seek) || 0;
        audio.play().catch(() => {});
        ensureVuAnalyser();
        $('btn-play').textContent = '❚❚';
      });
    });

    list.querySelectorAll('.vote-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const segId = btn.dataset.seg;
        const vote = parseInt(btn.dataset.vote, 10);
        try {
          const fb = await api('/api/feedback', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ episode_id: ep.id, segment_id: segId, vote, source: 'studio_ui' }),
          });
          state.votedSegments[segId] = vote;
          const rules = fb.derived_rules || {};
          toast(
            vote > 0
              ? `Dialed up: ${(rules.boost || []).join(', ') || 'topic'}`
              : `Dialed down: ${(rules.mute || []).join(', ') || 'topic'}`
          );
          await loadBootstrap(ep.id);
        } catch (err) {
          toast(`Vote failed: ${err.message}`);
        }
      });
    });
  }

  function renderBeats() {
    $('beats-list').innerHTML = (state.data.beats || [])
      .map((b) => {
        const cfgStr = Object.entries(b.config || {})
          .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : v}`)
          .join(' · ');
        return `
          <div class="beat-row">
            <div class="beat-info">
              <div class="beat-name">${esc(b.name)} <span class="tag">${esc(b.kind)}</span></div>
              <div class="beat-sub">${esc(cfgStr)} · prio ${b.priority} · ${esc(b.last_status || 'not polled yet')}</div>
            </div>
            <button type="button" class="btn btn-ghost btn-sm" data-del-beat="${esc(b.id)}">Remove</button>
          </div>
        `;
      })
      .join('');

    $('beats-list').querySelectorAll('[data-del-beat]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await api(`/api/beats/${encodeURIComponent(btn.dataset.delBeat)}`, { method: 'DELETE' });
        toast('Beat removed');
        loadBootstrap();
      });
    });

    const s = state.data.settings || {};
    $('set-show-name').value = s.show_name || '';
    $('set-minutes').value = s.target_minutes || '4';
    $('set-cron').value = s.cron_schedule || '0 1 * * *';
    $('set-tone').value = s.host_tone || '';
    $('set-host-a').value = s.host_a_name || 'Maya';
    $('set-host-b').value = s.host_b_name || 'Devon';

    $('recent-logs').innerHTML = (state.data.brain?.recent_logs || [])
      .map(
        (l) =>
          `<div><span class="log-stage">[${esc(l.stage)}]</span> <span class="${l.level === 'warn' ? 'log-warn' : l.level === 'error' ? 'log-error' : ''}">${esc(l.message)}</span></div>`
      )
      .join('');
  }

  function renderBrain() {
    const conn = state.data.connectors || {};
    const audit = conn.audit || {};
    $('secret-count').textContent = audit.raw_api_keys_in_env ?? 0;
    $('runtime-mode-line').textContent = audit.running_on_sprite
      ? 'Running inside Fly.io Sprite (connector gateway active)'
      : 'Local demo mode (simulated connectors)';

    $('connectors-list').innerHTML = (conn.connectors || [])
      .map((c) => {
        const cls = c.mode === 'gateway' ? 'mode-gateway' : c.mode === 'mock' ? 'mode-mock' : 'mode-unconfigured';
        return `
          <div class="conn-row">
            <div class="mono" style="font-weight:500;">${esc(c.provider)}</div>
            <div><span class="mode-badge ${cls}">${esc(c.mode)}</span></div>
            <div>
              <div>${esc(c.ping?.detail || '')}</div>
              <div class="tiny mono muted">${esc((c.allowed_paths || []).slice(0, 3).join(' · '))}</div>
            </div>
          </div>
        `;
      })
      .join('');

    $('rss-url-input').value = state.data.rss_url || '';
    $('playlist-url-input').value = state.data.playlist?.url || '';
    $('btn-open-pl-2').href = state.data.playlist?.url || '#';

    const ep = activeEpisode();
    const mp4El = $('mp4-preview');
    if (ep && ep.video_path) {
      const tok = encodeURIComponent(state.data.feed_token || '');
      mp4El.src = `/episodes/${encodeURIComponent(ep.id)}/video.mp4?token=${tok}`;
      mp4El.classList.remove('hidden');
      $('yt-status').textContent = ep.youtube_video_id ? `Published: ${ep.youtube_video_id}` : 'MP4 ready';
    } else {
      mp4El.classList.add('hidden');
    }

    const weights = state.data.brain?.topic_weights || [];
    $('weights-list').innerHTML = weights.length
      ? weights
          .map((w) => {
            const pct = Math.min(100, Math.round((Math.abs(w.weight) / 2) * 100));
            const pos = w.weight >= 0;
            return `
              <div class="weight-row">
                <span class="mono tiny">${esc(w.topic)}</span>
                <div class="weight-track"><div class="weight-fill ${pos ? 'pos' : 'neg'}" style="width:${pct}%"></div></div>
                <span class="mono tiny ${pos ? 'status-good' : 'status-bad'}" style="text-align:right;">${pos ? '+' : ''}${Number(w.weight).toFixed(2)}</span>
              </div>
            `;
          })
          .join('')
      : '<p class="muted tiny">No topic votes recorded yet.</p>';

    const stories = state.data.brain?.storylines || [];
    $('storylines-list').innerHTML = stories.length
      ? stories
          .map(
            (s) =>
              `<div class="beat-row"><div class="beat-info"><div class="beat-name">${esc(s.title)} <span class="tag tag-storyline">${s.episode_ids.length} ep</span></div><div class="beat-sub">${esc(s.summary)}</div></div></div>`
          )
          .join('')
      : '<p class="muted tiny">Storylines emerge across multiple episodes.</p>';

    const fb = state.data.brain?.recent_feedback || [];
    $('feedback-list').innerHTML = fb.length
      ? fb
          .map((f) => {
            const st = f.applied_in_episode_id
              ? `<span class="mode-badge mode-gateway">applied in ${esc(f.applied_in_episode_id)}</span>`
              : `<span class="mode-badge mode-mock">pending next run</span>`;
            const vTxt = f.vote === 1 ? '▲' : f.vote === -1 ? '▼' : '•';
            return `<div class="beat-row"><div class="beat-info"><div class="beat-name">${vTxt} ${esc(f.note_text || `Segment vote (${f.source})`)}</div><div class="beat-sub">${esc(f.source)} · ${st}</div></div></div>`;
          })
          .join('')
      : '<p class="muted tiny">No listener feedback yet.</p>';
  }

  function setupAudio() {
    const audio = $('audio-el');
    const playBtn = $('btn-play');
    const scrub = $('scrub-range');
    playBtn.addEventListener('click', () => {
      if (audio.paused) {
        ensureVuAnalyser();
        audio.play().catch((e) => toast(`Playback error: ${e.message}`));
        playBtn.textContent = '❚❚';
      } else {
        audio.pause();
        playBtn.textContent = '▶';
      }
    });
    audio.addEventListener('loadedmetadata', () => { $('time-dur').textContent = fmtTime(audio.duration); });
    audio.addEventListener('timeupdate', () => {
      const dur = audio.duration || activeEpisode()?.duration_sec || 1;
      scrub.value = (audio.currentTime / dur) * 100;
      $('time-cur').textContent = fmtTime(audio.currentTime);
      const ms = audio.currentTime * 1000;
      document.querySelectorAll('.segment-card').forEach((card) => {
        card.classList.toggle('is-playing', ms >= Number(card.dataset.start) && ms <= Number(card.dataset.end));
      });
      document.querySelectorAll('.turn').forEach((t) => {
        t.classList.toggle('active-turn', ms >= Number(t.dataset.start) && ms <= Number(t.dataset.end));
      });
    });
    audio.addEventListener('ended', () => { playBtn.textContent = '▶'; });
    scrub.addEventListener('input', () => {
      const dur = audio.duration || activeEpisode()?.duration_sec || 1;
      audio.currentTime = (parseFloat(scrub.value) / 100) * dur;
    });
    $('btn-speed').addEventListener('click', () => {
      state.speedIdx = (state.speedIdx + 1) % state.speeds.length;
      const spd = state.speeds[state.speedIdx];
      audio.playbackRate = spd;
      $('btn-speed').textContent = `${spd}x`;
    });
  }

  function ensureVuAnalyser() {
    if (state.vuSourceAttached) return;
    try {
      const audio = $('audio-el');
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const src = ctx.createMediaElementSource(audio);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 64;
      src.connect(analyser);
      analyser.connect(ctx.destination);
      state.vuCtx = ctx;
      state.vuAnalyser = analyser;
      state.vuSourceAttached = true;
    } catch {}
  }

  function startVuLoop() {
    const canvas = $('vu-canvas');
    const ctx = canvas.getContext('2d');
    const bars = 28;
    const bins = new Uint8Array(32);
    let tick = 0;
    function draw() {
      tick += 0.08;
      const w = canvas.width;
      const h = canvas.height;
      ctx.clearRect(0, 0, w, h);
      const playing = !$('audio-el').paused;
      if (state.vuAnalyser && playing) state.vuAnalyser.getByteFrequencyData(bins);
      const gap = 4;
      const bw = (w - gap * (bars - 1)) / bars;
      for (let i = 0; i < bars; i++) {
        let level = state.vuAnalyser && playing
          ? Math.max(0.1, (bins[i % bins.length] || 0) / 255)
          : playing
          ? 0.25 + 0.55 * Math.abs(Math.sin(tick * 1.4 + i * 0.45))
          : 0.1 + 0.04 * Math.sin(tick * 0.5 + i * 0.4);
        const bh = Math.max(3, Math.round(level * (h - 6)));
        ctx.fillStyle = level > 0.65 ? '#d6334a' : level > 0.3 ? '#e07a88' : '#c8c4bc';
        ctx.fillRect(i * (bw + gap), h - bh - 3, bw, bh);
      }
      requestAnimationFrame(draw);
    }
    draw();
  }

  async function sendInterrupt({ text = '', audioBlob = null }) {
    const ep = activeEpisode();
    if (!ep) return;
    const mainAudio = $('audio-el');
    state.resumeTimeAfterInterrupt = mainAudio.currentTime;
    const wasPlaying = !mainAudio.paused;
    mainAudio.pause();
    $('btn-play').textContent = '▶';
    const fd = new FormData();
    fd.append('episode_id', ep.id);
    fd.append('timestamp_ms', String(Math.round((state.resumeTimeAfterInterrupt || 0) * 1000)));
    if (text) fd.append('question_text', text);
    if (audioBlob) fd.append('audio', audioBlob, 'caller.webm');
    $('interrupt-reply').classList.remove('hidden');
    $('interrupt-q-line').textContent = 'Connecting caller to Line 1…';
    $('interrupt-a-text').textContent = '';
    try {
      const res = await fetch('/api/interrupt', { method: 'POST', body: fd });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      $('interrupt-q-line').textContent = `You asked: "${data.question}"`;
      $('interrupt-a-text').textContent = `${data.speaker}: ${data.answer_text}`;
      const ra = $('interrupt-audio');
      ra.src = data.audio_url;
      ra.onended = () => {
        if (wasPlaying && state.resumeTimeAfterInterrupt != null) {
          mainAudio.currentTime = state.resumeTimeAfterInterrupt;
          mainAudio.play().catch(() => {});
          $('btn-play').textContent = '❚❚';
        }
      };
      ra.play().catch(() => {});
      toast(`${data.speaker} answered & saved your follow-up topic`);
    } catch (err) {
      $('interrupt-q-line').textContent = `Interrupt error: ${err.message}`;
    }
  }

  function setupInterrupt() {
    $('interrupt-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const inp = $('interrupt-text');
      const v = inp.value.trim();
      if (!v) return;
      inp.value = '';
      await sendInterrupt({ text: v });
    });
    $('btn-mic-interrupt').addEventListener('click', async () => {
      const btn = $('btn-mic-interrupt');
      if (state.recording && state.mediaRecorder) {
        state.mediaRecorder.stop();
        btn.textContent = 'Tap Mic';
        state.recording = false;
        return;
      }
      if (!navigator.mediaDevices?.getUserMedia) {
        toast('Mic unavailable; type your question below.');
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        state.audioChunks = [];
        const mr = new MediaRecorder(stream);
        mr.ondataavailable = (ev) => { if (ev.data.size) state.audioChunks.push(ev.data); };
        mr.onstop = () => {
          stream.getTracks().forEach((t) => t.stop());
          sendInterrupt({ audioBlob: new Blob(state.audioChunks, { type: 'audio/webm' }) });
        };
        mr.start();
        state.mediaRecorder = mr;
        state.recording = true;
        btn.textContent = 'Stop & Send';
      } catch {
        toast('Mic permission denied; type your question below.');
      }
    });
  }

  async function startProduce() {
    const btn = $('btn-produce');
    btn.disabled = true;
    const drawer = $('run-drawer');
    const consoleEl = $('drawer-console');
    drawer.classList.remove('hidden');
    consoleEl.innerHTML = '';
    $('drawer-title').textContent = 'PRODUCING NEXT EPISODE…';
    try {
      const { run_id } = await api('/api/produce?render_video=true', { method: 'POST' });
      const es = new EventSource(`/api/runs/${encodeURIComponent(run_id)}/stream`);
      es.onmessage = async (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'log') {
          const line = document.createElement('div');
          line.innerHTML = `<span class="log-stage">[${esc(msg.stage)}]</span> ${esc(msg.message)}`;
          consoleEl.appendChild(line);
          consoleEl.scrollTop = consoleEl.scrollHeight;
        } else if (msg.type === 'status') {
          es.close();
          btn.disabled = false;
          if (msg.status === 'done') {
            $('drawer-title').textContent = `EPISODE READY · ${msg.episode_id}`;
            toast('New episode published to RSS & Playlist!');
            await loadBootstrap(msg.episode_id);
          } else {
            $('drawer-title').textContent = 'PRODUCTION FAILED';
            toast(`Failed: ${msg.error}`);
          }
        }
      };
      es.onerror = () => { es.close(); btn.disabled = false; };
    } catch (err) {
      btn.disabled = false;
      toast(`Could not start run: ${err.message}`);
    }
  }

  function setupTabsAndForms() {
    document.querySelectorAll('.tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.tab-btn').forEach((b) => {
          b.classList.remove('active');
          b.setAttribute('aria-selected', 'false');
        });
        btn.classList.add('active');
        btn.setAttribute('aria-selected', 'true');
        document.querySelectorAll('.view-panel').forEach((p) => {
          if (p.closest('#studio-root')) p.classList.add('hidden');
        });
        $(`view-${btn.dataset.view}`).classList.remove('hidden');
      });
    });

    const copyRss = () => copyText(state.data?.rss_url || '', 'RSS URL copied!');
    $('btn-copy-rss').addEventListener('click', copyRss);
    $('btn-copy-rss-2').addEventListener('click', copyRss);
    $('btn-produce').addEventListener('click', startProduce);
    $('btn-close-drawer').addEventListener('click', () => $('run-drawer').classList.add('hidden'));

    $('beat-kind').addEventListener('change', () => {
      const k = $('beat-kind').value;
      const lbl = $('beat-value-label');
      const inp = $('beat-value');
      if (k === 'rss') { lbl.textContent = 'RSS / Atom Feed URL'; inp.placeholder = 'https://hnrss.org/frontpage?count=12'; }
      else if (k === 'hackernews') { lbl.textContent = 'Min Score (top comments included)'; inp.placeholder = '40'; }
      else if (k === 'bluesky') { lbl.textContent = 'Handles or keywords (use @handle or keyword)'; inp.placeholder = '@simonwillison.net, AI agents'; }
      else if (k === 'mastodon') { lbl.textContent = 'Hashtag (on mastodon.social)'; inp.placeholder = 'rustlang'; }
      else if (k === 'google_news') { lbl.textContent = 'Search Query'; inp.placeholder = 'Fly.io OR Firecracker microVM'; }
      else if (k === 'gdelt') { lbl.textContent = 'Global News Query'; inp.placeholder = 'cybersecurity vulnerability'; }
      else if (k === 'reddit') { lbl.textContent = 'Subreddit (without r/)'; inp.placeholder = 'LocalLLaMA'; }
      else if (k === 'topic_query') { lbl.textContent = 'Keywords (comma-separated)'; inp.placeholder = 'sqlite, firecracker, local-first'; }
      else if (k === 'box_inbox') { lbl.textContent = 'Box Folder Path'; inp.placeholder = '/DeadDrop/Inbox'; }
      else if (k === 'github_starred') { lbl.textContent = 'Max Starred Repos'; inp.placeholder = '8'; }
      else { lbl.textContent = 'Repos (comma-separated owner/repo)'; inp.placeholder = 'superfly/sprites-docs, sqlite/sqlite'; }
    });

    $('add-beat-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const kind = $('beat-kind').value;
      const name = $('beat-name').value.trim();
      const raw = $('beat-value').value.trim();
      const priority = parseFloat($('beat-priority').value) || 1.0;
      let config = {};
      if (kind === 'rss') config = { url: raw };
      else if (kind === 'hackernews') config = { min_score: parseInt(raw, 10) || 40, limit: 5, top_comments: 3 };
      else if (kind === 'bluesky') {
        const parts = raw.split(',').map((s) => s.trim()).filter(Boolean);
        config = {
          handles: parts.filter((p) => p.startsWith('@') || (p.includes('.') && !p.includes(' '))),
          keywords: parts.filter((p) => !p.startsWith('@') && !(p.includes('.') && !p.includes(' '))),
          limit: 5,
        };
      }
      else if (kind === 'mastodon') config = { instance: 'mastodon.social', hashtag: raw.replace(/^#/, ''), limit: 5 };
      else if (kind === 'google_news') config = { query: raw, limit: 5 };
      else if (kind === 'gdelt') config = { query: raw, limit: 4 };
      else if (kind === 'reddit') config = { subreddit: raw.replace(/^r\//, ''), limit: 4, top_comments: 2 };
      else if (kind === 'topic_query') config = { keywords: raw.split(',').map((s) => s.trim()).filter(Boolean) };
      else if (kind === 'box_inbox') config = { folder_name: raw || '/DeadDrop/Inbox' };
      else if (kind === 'github_starred') config = { limit: parseInt(raw, 10) || 8 };
      else config = { repos: raw.split(',').map((s) => s.trim()).filter(Boolean) };
      await api('/api/beats', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, name, config, priority, enabled: true }),
      });
      $('beat-name').value = '';
      $('beat-value').value = '';
      toast(`Added beat "${name}"`);
      loadBootstrap();
    });

    $('settings-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      await api('/api/settings', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          show_name: $('set-show-name').value.trim(),
          target_minutes: $('set-minutes').value.trim(),
          cron_schedule: $('set-cron').value.trim(),
          host_tone: $('set-tone').value.trim(),
          host_a_name: $('set-host-a').value.trim(),
          host_b_name: $('set-host-b').value.trim(),
        }),
      });
      toast('Station settings saved');
      loadBootstrap();
    });

    $('btn-publish-yt').addEventListener('click', async () => {
      const ep = activeEpisode();
      if (!ep) return;
      try {
        const res = await api(`/api/episodes/${encodeURIComponent(ep.id)}/publish-youtube`, { method: 'POST' });
        $('yt-status').textContent = res.uploaded ? `Uploaded: ${res.video_id}` : res.reason;
        toast(res.uploaded ? 'Published to YouTube playlist!' : res.reason, 4000);
      } catch (err) {
        toast(`YouTube publish failed: ${err.message}`);
      }
    });
  }

  setupSamplePlayer();
  setupOnboardingHandlers();
  setupAudio();
  setupInterrupt();
  setupTabsAndForms();
  startVuLoop();
  loadBootstrap().catch((err) => toast(`Load error: ${err.message}`));
})();
