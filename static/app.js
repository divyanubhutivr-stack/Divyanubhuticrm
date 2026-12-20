/* Divyanubhuti CRM – browser side: alerts, countdowns, call console. No libraries. */
(function () {
  'use strict';
  var CSRF = (document.querySelector('meta[name="csrf"]') || {}).content || '';
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var pad = function (n) { return (n < 10 ? '0' : '') + n; };

  /* ---------------- countdowns: <span data-countdown="ISO"> ---------------- */
  function humanDelta(ms) {
    var m = Math.round(Math.abs(ms) / 60000);
    if (m < 1) return 'now';
    if (m < 60) return m + ' min';
    var h = Math.floor(m / 60);
    if (h < 24) return h + ' h ' + (m % 60 ? (m % 60) + ' min' : '');
    var d = Math.round(h / 24);
    return d + ' day' + (d > 1 ? 's' : '');
  }
  function tickCountdowns() {
    $$('[data-countdown]').forEach(function (el) {
      var t = Date.parse(el.dataset.countdown);
      if (isNaN(t)) return;
      var diff = t - Date.now();
      var tag = el.querySelector('.cd') || el.appendChild(Object.assign(document.createElement('em'), { className: 'cd' }));
      tag.textContent = diff <= 0 ? ' · overdue ' + humanDelta(diff) : ' · in ' + humanDelta(diff);
      el.classList.toggle('over', diff <= 0);
    });
  }
  tickCountdowns();
  setInterval(tickCountdowns, 30000);

  /* ---------------- alerts: bell, toasts, desktop notifications ---------------- */
  var bell = $('#bell'), panel = $('#bell-panel');
  var shown = {};
  try { shown = JSON.parse(sessionStorage.getItem('crm-shown') || '{}'); } catch (e) { shown = {}; }

  function beep() {
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      var ctx = new Ctx();
      [0, 0.25].forEach(function (delay) {
        var o = ctx.createOscillator(), g = ctx.createGain();
        o.type = 'sine'; o.frequency.value = 880;
        g.gain.setValueAtTime(0.001, ctx.currentTime + delay);
        g.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + delay + 0.02);
        g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.22);
        o.connect(g); g.connect(ctx.destination);
        o.start(ctx.currentTime + delay); o.stop(ctx.currentTime + delay + 0.25);
      });
    } catch (e) { /* sound not allowed yet */ }
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function snooze(id, minutes, after) {
    var fd = new FormData(); fd.append('minutes', minutes);
    fetch('/api/alerts/' + id + '/snooze', { method: 'POST', body: fd, headers: { 'X-CSRF': CSRF, 'X-Requested-With': 'fetch' } })
      .then(function () { if (after) after(); poll(); });
  }

  function toast(it) {
    var box = $('#toasts'); if (!box) return;
    var el = document.createElement('div');
    el.className = 'toast';
    el.innerHTML = '<div class="toast-ic">🔔</div><div class="toast-body"><b>' + escapeHtml(it.type) + ': ' + escapeHtml(it.name) + '</b>' +
      '<span>' + escapeHtml(it.when) + ' · called ' + it.calls + '×' + (it.retry ? ' · ' + it.retry + ' missed' : '') + '</span>' +
      (it.note ? '<span class="tiny">' + escapeHtml(it.note) + '</span>' : '') +
      '<div class="toast-actions"><a class="btn small primary" href="' + it.url + '">Open &amp; call</a>' +
      '<button class="btn small ghost" data-snooze>Snooze 15 min</button><button class="btn small ghost" data-close>✕</button></div></div>';
    box.appendChild(el);
    el.querySelector('[data-close]').onclick = function () { el.remove(); };
    el.querySelector('[data-snooze]').onclick = function () { snooze(it.id, 15, function () { el.remove(); }); };
    setTimeout(function () { el.classList.add('fade'); }, 120000);
    setTimeout(function () { el.remove(); }, 125000);
  }

  function popToast(p) {
    var box = $('#toasts'); if (!box) return;
    var el = document.createElement('div');
    el.className = 'toast';
    el.innerHTML = '<div class="toast-ic">🔔</div><div class="toast-body"><b>' + escapeHtml(p.title) + '</b>' +
      '<span>' + escapeHtml(p.body) + '</span><div class="toast-actions"><a class="btn small primary" href="' +
      escapeHtml(p.url) + '">Open</a><button class="btn small ghost" data-close>✕</button></div></div>';
    box.appendChild(el);
    el.querySelector('[data-close]').onclick = function () { el.remove(); };
    setTimeout(function () { el.remove(); }, 60000);
    if ('Notification' in window && Notification.permission === 'granted') {
      try { var n = new Notification(p.title, { body: p.body, tag: p.key }); n.onclick = function () { window.focus(); location.href = p.url; }; } catch (e) { /* ignore */ }
    }
  }

  function notify(it) {
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    try {
      var n = new Notification('Time to call ' + it.name, {
        body: it.type + ' · ' + it.when + (it.note ? '\n' + it.note : ''), tag: 'lead-' + it.id
      });
      n.onclick = function () { window.focus(); location.href = it.url; };
    } catch (e) { /* ignore */ }
  }

  function renderPanel(data) {
    var list = $('#bell-list'); if (!list) return;
    var links = data.links || [];
    if (!data.items.length && !data.transfer && !data.unassigned && !links.length) {
      list.innerHTML = '<p class="muted small pad">Nothing needs you right now. 👍</p>'; return;
    }
    var html = '';
    links.forEach(function (x) {
      html += '<a class="bell-item ' + (x.hot ? 'hot' : '') + '" href="' + escapeHtml(x.url) + '"><b>' + escapeHtml(x.label) +
        '</b><span>' + escapeHtml(x.sub) + '</span></a>';
    });
    if (data.transfer) html += '<a class="bell-item hot" href="/transfers"><b>' + data.transfer + ' transfer(s)</b><span>need a closer</span></a>';
    if (data.unassigned) html += '<a class="bell-item" href="/leads?view=unassigned"><b>' + data.unassigned + ' lead(s)</b><span>waiting to be allotted</span></a>';
    data.items.forEach(function (it) {
      html += '<a class="bell-item ' + (it.due ? 'due' : '') + '" href="' + it.url + '"><b>' + escapeHtml(it.name) + '</b>' +
        '<span>' + escapeHtml(it.type) + ' · ' + escapeHtml(it.when) + ' · 📞 ' + it.calls + '</span></a>';
    });
    list.innerHTML = html;
  }

  function poll() {
    if (!bell) return;
    fetch('/api/alerts', { headers: { 'X-Requested-With': 'fetch' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        var count = data.due + (data.transfer || 0);
        var badge = $('#bell-count');
        badge.hidden = !count; badge.textContent = count;
        $$('[data-count="transfer"]').forEach(function (el) { el.textContent = data.transfer || ''; });
        $$('[data-count="approvals"]').forEach(function (el) { el.textContent = data.approvals || ''; });
        renderPanel(data);
        var fresh = false;
        data.items.forEach(function (it) {
          var key = it.id + '@' + it.at;
          if (it.due && !shown[key]) { shown[key] = 1; fresh = true; toast(it); notify(it); }
        });
        (data.pop || []).forEach(function (p) {
          if (shown[p.key]) return;
          shown[p.key] = 1; fresh = true; popToast(p);
        });
        if (fresh) { beep(); sessionStorage.setItem('crm-shown', JSON.stringify(shown)); }
      }).catch(function () { /* offline – try next time */ });
  }

  if (bell) {
    bell.addEventListener('click', function (e) {
      e.stopPropagation(); panel.hidden = !panel.hidden;
      bell.setAttribute('aria-expanded', panel.hidden ? 'false' : 'true');
    });
    bell.setAttribute('aria-expanded', 'false'); bell.setAttribute('aria-controls', 'bell-panel');
    document.addEventListener('click', function (e) {
      if (panel && !panel.hidden && !panel.contains(e.target)) panel.hidden = true;
    });
    var ne = $('#notif-enable');
    if (ne && 'Notification' in window && Notification.permission === 'default') {
      ne.hidden = false;
      ne.onclick = function () { Notification.requestPermission().then(function () { ne.hidden = true; }); };
    }
    poll();
    setInterval(poll, 60000);
  }

  /* ---------------- admin bulk select ---------------- */
  var checkAll = $('#check-all');
  if (checkAll) {
    var update = function () {
      var n = $$('.row-check:checked').length;
      $('#bulk-n').textContent = n + ' selected';
      $('#bulk-bar').classList.toggle('active', n > 0);
    };
    checkAll.addEventListener('change', function () {
      $$('.row-check:not(:disabled)').forEach(function (c) { c.checked = checkAll.checked; });
      update();
    });
    $$('.row-check').forEach(function (c) { c.addEventListener('change', update); });
  }

  /* ---------------- call console + outcome form ---------------- */
  var consoleBox = $('#call-console'), form = $('#call-form');
  if (!consoleBox || !form) return;

  var idle = $('.console-idle', consoleBox), live = $('.console-live', consoleBox), done = $('.console-done', consoleBox);
  var timerEl = $('[data-timer]', consoleBox), statusEl = $('[data-status]', consoleBox), trEl = $('[data-transcript]', consoleBox);
  var t0 = 0, tick = null, stream = null, rec = null, chunks = [], mime = '', audioBlob = null;
  var recog = null, wantRecog = false, segments = [], interimEl = null, recording = false;
  var mayRecord = consoleBox.dataset.record === '1';   // an admin switches recording + transcript on per person
  function clock(d) { return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()); }

  function elapsed() { return Math.round((Date.now() - t0) / 1000); }
  function mmss(s) { return pad(Math.floor(s / 60)) + ':' + pad(s % 60); }

  function pickMime() {
    if (!window.MediaRecorder) return null;
    var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
    for (var i = 0; i < types.length; i++) if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(types[i])) return types[i];
    return '';
  }

  function startSpeech() {
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { trEl.innerHTML = '<p class="muted small">Live transcript needs Chrome or Edge. Recording still works.</p>'; return; }
    recog = new SR();
    recog.lang = ($('#speech-lang') || {}).value || 'hi-IN';
    recog.continuous = true;
    recog.interimResults = true;
    trEl.innerHTML = '';
    interimEl = document.createElement('p'); interimEl.className = 'interim';
    trEl.appendChild(interimEl);
    recog.onresult = function (e) {
      var interim = '';
      for (var i = e.resultIndex; i < e.results.length; i++) {
        var text = e.results[i][0].transcript.trim();
        if (!text) continue;
        if (e.results[i].isFinal) {
          var t = elapsed();
          segments.push({ t: t, text: text });
          var p = document.createElement('p');
          p.innerHTML = '<span class="ts">' + mmss(t) + '</span> ' + escapeHtml(text);
          trEl.insertBefore(p, interimEl);
        } else { interim += text + ' '; }
      }
      interimEl.textContent = interim;
      trEl.scrollTop = trEl.scrollHeight;
    };
    recog.onerror = function (e) {
      if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
        wantRecog = false;
        trEl.insertAdjacentHTML('afterbegin', '<p class="muted small">Transcript blocked by the browser.</p>');
      }
    };
    recog.onend = function () { if (wantRecog) { try { recog.start(); } catch (e) { /* already started */ } } };
    wantRecog = true;
    try { recog.start(); } catch (e) { /* ignore */ }
  }

  function startCall() {
    segments = []; chunks = []; audioBlob = null;
    t0 = Date.now();
    idle.hidden = true; live.hidden = false; done.hidden = true; form.hidden = true;
    timerEl.textContent = '00:00';
    tick = setInterval(function () { timerEl.textContent = mmss(elapsed()); }, 500);
    recording = true;
    if (!mayRecord) {   // timer + time stamps only: no microphone, no transcript
      statusEl.textContent = 'Timer running · started ' + clock(new Date(t0));
      var st = $('[data-stamps]', consoleBox);
      if (st) st.textContent = 'Started at ' + clock(new Date(t0)) + '. Press Stop when the call ends.';
      return;
    }
    mime = pickMime();
    if (mime === null || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      statusEl.textContent = 'Timer running (this browser cannot record)';
      startSpeech();
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } })
      .then(function (s) {
        stream = s;
        try {
          rec = new MediaRecorder(stream, mime ? { mimeType: mime, audioBitsPerSecond: 32000 } : undefined);
        } catch (e) { rec = new MediaRecorder(stream); }
        rec.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
        rec.start(1000);
        statusEl.textContent = 'Recording · say “this call is recorded for quality”';
        startSpeech();
      })
      .catch(function () {
        statusEl.textContent = 'Microphone blocked — timer only (allow the mic in the address bar to record)';
        startSpeech();
      });
  }

  function stopCall() {
    if (!recording) return;
    recording = false;
    var secs = elapsed();
    clearInterval(tick);
    wantRecog = false;
    if (recog) { try { recog.stop(); } catch (e) { /* ignore */ } }
    form.elements.duration_sec.value = secs;
    $('[data-final-time]', consoleBox).textContent = mmss(secs);
    var fs = $('[data-final-stamps]', consoleBox);
    if (fs) fs.textContent = clock(new Date(t0)) + ' → ' + clock(new Date());
    live.hidden = true; done.hidden = false;
    var finish = function () {
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      if (chunks.length) {
        audioBlob = new Blob(chunks, { type: (rec && rec.mimeType) || mime || 'audio/webm' });
        $('[data-preview]', consoleBox).src = URL.createObjectURL(audioBlob);
      } else { $('[data-preview]', consoleBox).hidden = true; }
      openForm('call');
    };
    if (rec && rec.state !== 'inactive') { rec.onstop = finish; rec.stop(); } else finish();
  }

  function openForm(mode) {
    form.hidden = false;
    form.elements.mode.value = mode;
    form.classList.toggle('note-mode', mode === 'note');
    $('[data-form-title]', form).textContent = mode === 'note' ? 'Add a note / update details' : 'What happened on the call?';
    $('[data-save]', form).textContent = mode === 'note' ? 'Save note' : 'Save call';
    applyResult();
    form.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  $('[data-call-start]', consoleBox).addEventListener('click', startCall);
  $('[data-call-stop]', consoleBox).addEventListener('click', stopCall);
  $('[data-note-only]', consoleBox).addEventListener('click', function () { openForm('note'); });
  $('[data-cancel]', form).addEventListener('click', function () {
    if (audioBlob && !confirm('Discard this call recording without saving?')) return;
    form.hidden = true; idle.hidden = false; done.hidden = true; audioBlob = null; segments = [];
  });
  window.addEventListener('beforeunload', function (e) {
    if (recording || audioBlob) { e.preventDefault(); e.returnValue = ''; }
  });

  /* show / hide parts of the form depending on the choices */
  var NOT_REACHED = ['Busy', 'No answer', 'Switched off'];
  var CLOSES = ['Not interested', 'Wrong number'];
  function val(name) { var el = form.querySelector('input[name="' + name + '"]:checked'); return el ? el.value : ''; }
  function applyResult() {
    var note = form.elements.mode.value === 'note';
    var r = note ? 'Connected' : val('result');
    var reached = NOT_REACHED.indexOf(r) < 0 && CLOSES.indexOf(r) < 0;
    $$('[data-only-call]', form).forEach(function (el) { el.hidden = note; });
    $$('[data-connected]', form).forEach(function (el) { el.hidden = !reached; });
    var hint = $('[data-retry-hint]', form);
    if (NOT_REACHED.indexOf(r) >= 0) {
      var mins = { 'Busy': 60, 'No answer': 120, 'Switched off': 180 }[r];
      hint.hidden = false;
      hint.textContent = '🔁 The CRM will remind you to retry in ' + (mins / 60) + ' hour' + (mins > 60 ? 's' : '') + ' (leave the date empty), or pick your own time below.';
    } else if (CLOSES.indexOf(r) >= 0) {
      hint.hidden = false; hint.textContent = '✕ This lead will be closed. Add a short reason in the summary.';
    } else { hint.hidden = true; }
    $('[data-next]', form).hidden = CLOSES.indexOf(r) >= 0 || ['__lost'].indexOf(val('status')) >= 0;
    var st = val('status');
    $$('[data-show-for]', form).forEach(function (el) { el.hidden = !reached || el.dataset.showFor !== st; });
  }
  form.addEventListener('change', applyResult);

  /* franchise model -> price */
  var model = $('[data-deal-model]', form), price = $('[data-deal-value]', form);
  if (model && price) model.addEventListener('change', function () {
    var p = model.options[model.selectedIndex].dataset.price;
    price.value = p || '';
    if (!p) price.focus();
  });

  /* quick date buttons */
  $$('[data-quick]', form).forEach(function (b) {
    b.addEventListener('click', function () {
      var d = new Date(), date = $('#next_date'), time = $('#next_time');
      var setD = function (x) { date.value = x.getFullYear() + '-' + pad(x.getMonth() + 1) + '-' + pad(x.getDate()); };
      switch (b.dataset.quick) {
        case '2h': d.setHours(d.getHours() + 2); setD(d); time.value = pad(d.getHours()) + ':' + pad(d.getMinutes()); break;
        case 'eve': setD(d); time.value = '18:00'; break;
        case 'tom': d.setDate(d.getDate() + 1); setD(d); time.value = '11:00'; break;
        case '3d': d.setDate(d.getDate() + 3); setD(d); time.value = '11:00'; break;
        case '7d': d.setDate(d.getDate() + 7); setD(d); time.value = '11:00'; break;
        case 'clear': date.value = ''; break;
      }
    });
  });

  /* submit with the recording + transcript */
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var r = form.elements.mode.value === 'note' ? 'Connected' : val('result');
    if (NOT_REACHED.indexOf(r) < 0 && CLOSES.indexOf(r) < 0 && val('status') !== '__lost' && !$('#next_date').value &&
        form.elements.mode.value === 'call' && !confirm('No next step is set, so no alert will remind you. Save anyway?')) return;
    var fd = new FormData(form);
    fd.set('transcript', mayRecord ? JSON.stringify(segments) : '');
    if (audioBlob) {
      var ext = /mp4/.test(audioBlob.type) ? 'm4a' : /ogg/.test(audioBlob.type) ? 'ogg' : 'webm';
      fd.append('audio', audioBlob, 'call.' + ext);
    }
    var btn = $('[data-save]', form), status = $('[data-save-status]', form);
    btn.disabled = true; status.textContent = audioBlob ? 'Uploading recording…' : 'Saving…';
    fetch(form.action, { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch', 'X-CSRF': CSRF } })
      .then(function (res) { return res.json().catch(function () { return { ok: false, error: 'Server error (' + res.status + ')' }; }); })
      .then(function (data) {
        if (data.ok) { audioBlob = null; location.href = data.redirect; }
        else { btn.disabled = false; status.textContent = ''; alert(data.error || 'Could not save. Please try again.'); }
      })
      .catch(function () { btn.disabled = false; status.textContent = ''; alert('Network problem — your call is still here. Try saving again.'); });
  });
})();


/* ---------- SOP: track watched / opened items, unlock training, upload progress ---------- */
(function () {
  var CSRF = (document.querySelector('meta[name="csrf"]') || {}).content || '';
  var btn = document.getElementById('lesson-done'), msg = document.getElementById('gate-msg'), num = document.getElementById('gate-n');
  function updateGate() {
    if (!btn) return;
    var left = document.querySelectorAll('.media-card.req:not(.seen)').length;
    btn.disabled = left > 0;
    if (msg) msg.hidden = left === 0;
    if (num) num.textContent = left;
  }
  function markSeen(card) {
    if (!card || card.classList.contains('seen')) return;
    card.classList.add('seen');
    updateGate();
    fetch(card.dataset.seenUrl, { method: 'POST', headers: { 'X-CSRF': CSRF, 'X-Requested-With': 'fetch' } })
      .catch(function () { card.classList.remove('seen'); updateGate(); });
  }
  document.addEventListener('click', function (e) {
    var t = e.target.closest('[data-open], [data-mark]');
    if (t) markSeen(t.closest('.media-card'));
  });
  // videos / audio count only when ~90% has really been played (skipping ahead does not count)
  document.querySelectorAll('.media-card [data-track]').forEach(function (m) {
    var watched = 0, last = 0;
    m.addEventListener('timeupdate', function () {
      var d = m.currentTime - last;
      if (d > 0 && d < 1.5) watched += d;
      last = m.currentTime;
      if (m.duration && isFinite(m.duration) && watched >= m.duration * 0.9) markSeen(m.closest('.media-card'));
    });
    m.addEventListener('seeking', function () { last = m.currentTime; });
  });
  updateGate();

  // admin upload with a progress bar (videos can be large)
  document.querySelectorAll('form[data-upload]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      var file = form.querySelector('input[type=file]');
      if (!file || !file.files.length || !window.FormData) return;
      e.preventDefault();
      var box = form.querySelector('.up-progress'), bar = box.querySelector('.pbar span'), pct = box.querySelector('.up-pct');
      var submit = form.querySelector('button.primary');
      box.hidden = false; submit.disabled = true; submit.textContent = 'Uploading…';
      var xhr = new XMLHttpRequest();
      xhr.open('POST', form.action);
      xhr.upload.onprogress = function (ev) {
        if (!ev.lengthComputable) return;
        var p = Math.round(100 * ev.loaded / ev.total);
        bar.style.width = p + '%';
        pct.textContent = p + '% of ' + (ev.total / 1048576).toFixed(1) + ' MB' + (p === 100 ? ' — saving…' : '');
      };
      xhr.onload = function () {
        if (xhr.status >= 200 && xhr.status < 400) { window.location = xhr.responseURL || window.location.href; }
        else { document.open(); document.write(xhr.responseText); document.close(); }
      };
      xhr.onerror = function () { submit.disabled = false; submit.textContent = 'Add to SOP'; alert('Upload failed — check the internet connection and try again.'); };
      xhr.send(new FormData(form));
    });
  });
})();


/* ---------- shared handlers (no inline JavaScript — keeps the Content-Security-Policy strict) ---------- */
(function () {
  /* password boxes: show / hide button + Caps Lock warning */
  Array.prototype.forEach.call(document.querySelectorAll('input[type=password]'), function (inp) {
    var wrap = document.createElement('span'); wrap.className = 'pw-wrap';
    inp.parentNode.insertBefore(wrap, inp); wrap.appendChild(inp);
    var b = document.createElement('button'); b.type = 'button'; b.className = 'pw-eye';
    b.setAttribute('aria-label', 'Show password'); b.setAttribute('aria-pressed', 'false'); b.textContent = 'Show';
    b.addEventListener('click', function () {
      var show = inp.type === 'password'; inp.type = show ? 'text' : 'password';
      b.textContent = show ? 'Hide' : 'Show'; b.setAttribute('aria-pressed', show ? 'true' : 'false');
      b.setAttribute('aria-label', show ? 'Hide password' : 'Show password'); inp.focus();
    });
    wrap.appendChild(b);
    var caps = document.createElement('small'); caps.className = 'pw-caps'; caps.hidden = true; caps.setAttribute('role', 'status');
    caps.textContent = 'Caps Lock is on'; wrap.parentNode.insertBefore(caps, wrap.nextSibling);
    var chk = function (e) { if (e.getModifierState) caps.hidden = !e.getModifierState('CapsLock'); };
    inp.addEventListener('keyup', chk); inp.addEventListener('keydown', chk);
    inp.addEventListener('blur', function () { caps.hidden = true; });
  });

  /* copy-to-clipboard buttons (department links) */
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-copy]'); if (!b) return;
    var text = b.getAttribute('data-copy');
    var done = function () { var t = b.textContent; b.textContent = 'Copied ✓'; setTimeout(function () { b.textContent = t; }, 1600); };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done, function () {}); }
    else { var i = b.parentNode.querySelector('input'); if (i) { i.select(); try { document.execCommand('copy'); done(); } catch (x) {} } }
  });
  document.addEventListener('focusin', function (e) { if (e.target.matches && e.target.matches('[data-select-all]')) e.target.select(); });

  /* accessibility: menu state, current page, Escape to close */
  function syncNav() {
    var open = document.body.classList.contains('nav-open');
    Array.prototype.forEach.call(document.querySelectorAll('[data-nav-toggle]'), function (b) { b.setAttribute('aria-expanded', open ? 'true' : 'false'); });
  }
  syncNav();
  Array.prototype.forEach.call(document.querySelectorAll('.side-nav a.on, .bottom-nav a.on, .ws-switch a.on'), function (a) { a.setAttribute('aria-current', 'page'); });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (document.body.classList.contains('nav-open')) { document.body.classList.remove('nav-open'); syncNav(); }
    var bp = document.getElementById('bell-panel');
    if (bp && !bp.hidden) { bp.hidden = true; var b = document.getElementById('bell'); if (b) { b.setAttribute('aria-expanded', 'false'); b.focus(); } }
  });
  document.addEventListener('click', function (e) {
    var c = e.target.closest('button[data-confirm], a[data-confirm], input[type=submit][data-confirm]');
    if (c && !window.confirm(c.getAttribute('data-confirm'))) { e.preventDefault(); e.stopImmediatePropagation(); return; }
    if (e.target.closest('[data-print]')) { e.preventDefault(); window.print(); return; }
    if (e.target.closest('[data-nav-toggle]')) { document.body.classList.toggle('nav-open'); syncNav(); return; }
    if (e.target.closest('[data-nav-close]')) { document.body.classList.remove('nav-open'); syncNav(); }
  }, true);
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (f.matches && f.matches('form[data-confirm]') && !window.confirm(f.getAttribute('data-confirm'))) {
      e.preventDefault(); e.stopImmediatePropagation();
    }
  }, true);
  document.addEventListener('change', function (e) {
    if (e.target.matches && e.target.matches('[data-autosubmit]') && e.target.form) e.target.form.submit();
  });
})();

/* ---------- import: file drop ---------- */
(function () {
  var drop = document.getElementById('drop'), input = document.getElementById('file-input'), chosen = document.getElementById('chosen');
  if (!drop || !input) return;
  function show() { chosen.textContent = input.files.length ? '✓ ' + input.files[0].name : ''; drop.classList.toggle('has-file', !!input.files.length); }
  input.addEventListener('change', show);
  ['dragenter', 'dragover'].forEach(function (e) { drop.addEventListener(e, function (ev) { ev.preventDefault(); drop.classList.add('over'); }); });
  ['dragleave', 'drop'].forEach(function (e) { drop.addEventListener(e, function (ev) { ev.preventDefault(); drop.classList.remove('over'); }); });
  drop.addEventListener('drop', function (ev) { if (ev.dataTransfer.files.length) { input.files = ev.dataTransfer.files; show(); } });
  document.getElementById('upload-form').addEventListener('submit', function (e) {
    var b = e.target.querySelector('button'); b.disabled = true; b.textContent = 'Reading the file…';
  });
})();

/* ---------- import: review checkboxes ---------- */
(function () {
  var all = document.getElementById('pick-all'), btn = document.getElementById('import-btn'), cnt = document.getElementById('pick-count');
  if (!all || !btn) return;
  function picks() { return Array.prototype.slice.call(document.querySelectorAll('.pick:not(:disabled)')); }
  function update() {
    var n = picks().filter(function (c) { return c.checked; }).length;
    btn.textContent = 'Create list with ' + n + ' lead' + (n === 1 ? '' : 's');
    btn.disabled = n === 0;
    cnt.textContent = n + ' of ' + picks().length + ' importable rows selected';
  }
  all.addEventListener('change', function () { picks().forEach(function (c) { c.checked = all.checked; }); update(); });
  document.addEventListener('change', function (e) { if (e.target.classList.contains('pick')) update(); });
  document.getElementById('import-form').addEventListener('submit', function () { btn.disabled = true; btn.textContent = 'Creating…'; });
  update();
})();

/* ---------- field meetings: GPS check-in + reschedule fields ---------- */
(function () {
  var box = document.getElementById('checkin'), btn = document.getElementById('checkin-btn'), msg = document.getElementById('checkin-msg');
  var CSRF = (document.querySelector('meta[name="csrf"]') || {}).content || '';
  if (box && btn) {
    btn.addEventListener('click', function () {
      if (!navigator.geolocation) { msg.textContent = 'This phone/browser cannot share location.'; return; }
      btn.disabled = true; msg.textContent = 'Getting your location…';
      navigator.geolocation.getCurrentPosition(function (pos) {
        var fd = new FormData();
        fd.append('action', 'checkin'); fd.append('lat', pos.coords.latitude); fd.append('lng', pos.coords.longitude); fd.append('acc', pos.coords.accuracy || 0);
        fetch(box.dataset.url, { method: 'POST', body: fd, headers: { 'X-CSRF': CSRF, 'X-Requested-With': 'fetch' } })
          .then(function (r) { return r.json(); })
          .then(function (d) {
            btn.disabled = false;
            if (d.ok) { box.classList.add('done'); msg.textContent = '✓ Checked in at ' + d.at + ' (±' + Math.round(pos.coords.accuracy || 0) + ' m)'; btn.textContent = 'Check in again'; }
            else msg.textContent = d.error || 'Could not save.';
          }).catch(function () { btn.disabled = false; msg.textContent = 'Network problem — try again.'; });
      }, function (err) {
        btn.disabled = false;
        msg.textContent = err.code === 1 ? 'Location permission was refused. Allow location for this site in the browser settings.' : 'Could not get the location. Go outdoors / turn on GPS and try again.';
      }, { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
    });
  }
  var form = document.getElementById('outcome'), res = document.getElementById('resched');
  if (form && res) {
    var sync = function () {
      var v = (form.querySelector('input[name=status]:checked') || {}).value;
      res.hidden = v !== 'rescheduled';
    };
    form.addEventListener('change', sync); sync();
  }
})();

/* ---------------- Operations forms ---------------- */
(function () {
  'use strict';
  // daily sales: live "Divya Anubhuti share" preview
  document.querySelectorAll('[data-share-calc]').forEach(function (inp) {
    var out = inp.form && inp.form.querySelector('[data-share-out]');
    var pct = parseFloat(inp.dataset.shareCalc) || 0;
    if (!out) return;
    var base = out.textContent;
    inp.addEventListener('input', function () {
      var v = parseFloat((inp.value || '').replace(/[,₹\s]/g, ''));
      if (isNaN(v)) { out.textContent = base; return; }
      var share = Math.round(v * pct) / 100;
      out.textContent = 'Divya Anubhuti share (' + pct + '%): ₹' + share.toLocaleString('en-IN') + ' · you keep ₹' + (v - share).toLocaleString('en-IN');
    });
  });
  // stock movement: show only the "from"/"to" pickers this kind needs
  var sf = document.querySelector('[data-stock-form]');
  if (sf) {
    var syncStock = function () {
      var k = sf.querySelector('input[name=kind]:checked');
      if (!k) return;
      var from = sf.querySelector('[data-loc=from]'), to = sf.querySelector('[data-loc=to]');
      from.hidden = !!k.dataset.from; to.hidden = !!k.dataset.to;
    };
    sf.addEventListener('change', syncStock); syncStock();
  }
  // add person: station for staff, states for supervisors
  var picks = document.querySelectorAll('[data-role-pick]');
  if (picks.length) {
    var syncRole = function () {
      var r = (document.querySelector('[data-role-pick]:checked') || {}).value;
      document.querySelectorAll('[data-for-role]').forEach(function (el) {
        el.hidden = el.dataset.forRole !== r;
        var sel = el.querySelector('select'); if (sel) sel.required = !el.hidden;
      });
    };
    picks.forEach(function (p) { p.addEventListener('change', syncRole); }); syncRole();
  }
  // station form: default share follows the station type (only for a new station)
  document.querySelectorAll('select[data-share-default]').forEach(function (sel) {
    var share = sel.form && sel.form.querySelector('input[name=share_pct]');
    if (!share || sel.form.querySelector('input[name=action][value=edit]')) return;
    sel.addEventListener('change', function () {
      var o = sel.options[sel.selectedIndex]; if (o && o.dataset.share) share.value = o.dataset.share;
    });
  });
})();

/* ---------------- Guided tours: spotlight + arrow + note ---------------- */
(function () {
  'use strict';
  var body = document.body;
  var key = body.dataset.tourKey;
  var helpBtn = document.getElementById('tour-help');
  var CSRF = (document.querySelector('meta[name="csrf"]') || {}).content || '';
  var steps = [], idx = 0, layer, hole, ring, card, arrow, active = false, tourKey = null;

  function visible(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    var cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none') return false;
    if (r.right <= 0 || r.left >= window.innerWidth) return false;   // e.g. the closed phone drawer
    return !el.closest('[hidden]');
  }
  function findExact(sel) {
    if (!sel) return null;
    var list;
    try { list = document.querySelectorAll(sel); } catch (e) { return null; }
    for (var i = 0; i < list.length; i++) if (visible(list[i])) return list[i];
    return null;
  }
  // a menu item hidden in the closed phone drawer: point at the Menu button instead
  function viaMenu(sel) {
    if (!sel || sel.indexOf('.side-nav') < 0 || findExact(sel)) return false;
    try { if (!document.querySelector(sel)) return false; } catch (e) { return false; }
    return true;
  }
  function find(sel) {
    var el = findExact(sel);
    if (!el && viaMenu(sel)) el = findExact('.bottom-nav [data-nav-toggle]') || findExact('.topbar .menu-btn');
    return el;
  }
  function esc(s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

  function build() {
    layer = document.createElement('div'); layer.className = 'tour-layer';
    hole = document.createElement('div'); hole.className = 'tour-hole';
    ring = document.createElement('div'); ring.className = 'tour-ring';
    arrow = document.createElement('div'); arrow.className = 'tour-arrow';
    arrow.innerHTML = '<svg viewBox="0 0 60 60" width="56" height="56" aria-hidden="true"><path d="M8 52 C 14 28, 28 14, 50 10" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-dasharray="7 6"/><path d="M38 4 L52 10 L42 22" fill="none" stroke="currentColor" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    card = document.createElement('div'); card.className = 'tour-card'; card.setAttribute('role', 'dialog'); card.setAttribute('aria-live', 'polite');
    layer.appendChild(hole); layer.appendChild(ring); layer.appendChild(arrow); layer.appendChild(card);
    document.body.appendChild(layer);
    layer.addEventListener('click', function (e) {
      var a = e.target.closest('[data-tour-act]');
      if (a) { e.preventDefault(); act(a.dataset.tourAct); }
    });
  }

  function act(a) {
    if (a === 'next') go(idx + 1);
    else if (a === 'back') go(idx - 1, -1);
    else if (a === 'skip' || a === 'done') end(true);
  }

  function go(i, dir) {
    dir = dir || 1;
    // skip steps whose target isn't on this screen (e.g. sidebar on a phone)
    while (i >= 0 && i < steps.length && steps[i].t && !find(steps[i].t)) i += dir;
    if (i >= steps.length) { end(true); return; }
    if (i < 0) i = 0;
    idx = i;
    var s = steps[i], el = find(s.t);
    var last = !steps.slice(i + 1).some(function (x) { return !x.t || find(x.t); });
    var first = !steps.slice(0, i).some(function (x) { return !x.t || find(x.t); });
    var shown = steps.filter(function (x) { return !x.t || find(x.t); });
    var n = shown.indexOf(s) + 1;
    card.innerHTML = '<div class="tour-count">' + n + ' / ' + shown.length + '</div>' +
      '<h3>' + esc(s.title) + '</h3><p>' + esc(s.text) + '</p>' +
      (viaMenu(s.t) ? '<p class="tour-menu-hint">☰ Tap <b>Menu</b> to find this.</p>' : '') +
      '<div class="tour-dots">' + shown.map(function (x, k) { return '<i class="' + (k === n - 1 ? 'on' : '') + '"></i>'; }).join('') + '</div>' +
      '<div class="tour-btns">' + (last ? '' : '<button class="link small" data-tour-act="skip">Skip guide</button>') +
      '<span class="grow"></span>' + (first ? '' : '<button class="btn small" data-tour-act="back">← Back</button>') +
      '<button class="btn small primary" data-tour-act="' + (last ? 'done' : 'next') + '">' + (last ? 'Got it ✓' : 'Next →') + '</button></div>';
    if (el) {
      ensureVisible(el);
      layer.classList.remove('centre');
      requestAnimationFrame(function () { place(el); });
    } else {
      layer.classList.add('centre');
      hole.style.cssText = ''; ring.style.cssText = ''; arrow.style.display = 'none';
      card.style.cssText = '';
    }
    var btn = card.querySelector('.btn.primary'); if (btn) btn.focus({ preventScroll: true });
  }

  function ensureVisible(el) {
    // things in the fixed sidebar / top bar / bottom bar are always on screen: never scroll for them
    if (el.closest('.sidebar, .topbar, .bottom-nav')) return;
    var r = el.getBoundingClientRect(), vh = window.innerHeight;
    if (r.top >= 70 && r.bottom <= vh - 20) return;
    var y = window.pageYOffset + r.top - Math.max(80, (vh - Math.min(r.height, vh * .6)) / 2);
    window.scrollTo(0, Math.max(0, y));
  }

  function place(el) {
    var r = el.getBoundingClientRect(), pad = 6;
    var x = r.left - pad, y = r.top - pad, w = r.width + pad * 2, h = r.height + pad * 2;
    hole.style.cssText = 'left:' + x + 'px;top:' + y + 'px;width:' + w + 'px;height:' + h + 'px';
    ring.style.cssText = hole.style.cssText;
    var vw = window.innerWidth, vh = window.innerHeight;
    var cw = Math.min(360, vw - 24);
    card.style.width = cw + 'px';
    var ch = card.offsetHeight;
    var gap = 64, left, top, side;
    if (r.right + gap + cw < vw && h < vh * .7) { side = 'right'; left = r.right + gap; top = Math.max(12, Math.min(vh - ch - 12, r.top + r.height / 2 - ch / 2)); }
    else if (r.bottom + gap + ch < vh) { side = 'below'; top = r.bottom + gap; left = Math.max(12, Math.min(vw - cw - 12, r.left + r.width / 2 - cw / 2)); }
    else if (r.top - gap - ch > 0) { side = 'above'; top = r.top - gap - ch; left = Math.max(12, Math.min(vw - cw - 12, r.left + r.width / 2 - cw / 2)); }
    else if (r.left - gap - cw > 0) { side = 'left'; left = r.left - gap - cw; top = Math.max(12, Math.min(vh - ch - 12, r.top + r.height / 2 - ch / 2)); }
    else { side = 'over'; left = (vw - cw) / 2; top = vh - ch - 12; }
    card.style.left = left + 'px'; card.style.top = top + 'px';
    // the hand-drawn arrow sits between the note and the highlighted thing, pointing at it
    arrow.style.display = side === 'over' ? 'none' : 'block';
    var ax, ay, rot;
    if (side === 'right') { ax = r.right + 4; ay = r.top + r.height / 2 - 28; rot = 'rotate(-135deg)'; }
    else if (side === 'left') { ax = r.left - 60; ay = r.top + r.height / 2 - 28; rot = 'rotate(45deg)'; }
    else if (side === 'below') { ax = Math.min(vw - 60, Math.max(4, r.left + r.width / 2 - 28)); ay = r.bottom + 4; rot = 'rotate(-45deg)'; }
    else { ax = Math.min(vw - 60, Math.max(4, r.left + r.width / 2 - 28)); ay = r.top - 60; rot = 'rotate(135deg)'; }
    arrow.style.left = ax + 'px'; arrow.style.top = ay + 'px'; arrow.style.transform = rot;
  }

  function start(k, data) {
    if (!data || !data.steps || !data.steps.length) return;
    steps = data.steps; tourKey = k; active = true;
    if (!layer) build();
    // a phone's sidebar is a drawer: close it so the page is visible
    var sb = document.getElementById('sidebar'); if (sb) sb.classList.remove('open'); body.classList.remove('nav-open');
    layer.hidden = false; body.classList.add('touring');
    go(0);
  }
  function end(save) {
    if (!active) return;
    active = false; layer.hidden = true; body.classList.remove('touring');
    if (save && tourKey) {
      fetch('/api/tour/' + encodeURIComponent(tourKey) + '/done', { method: 'POST', headers: { 'X-CSRF': CSRF, 'X-Requested-With': 'fetch' } });
    }
  }
  function load(k) {
    fetch('/api/tour/' + encodeURIComponent(k), { headers: { 'X-Requested-With': 'fetch' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.ok) start(k, d); });
  }

  document.addEventListener('keydown', function (e) {
    if (!active) return;
    if (e.key === 'Escape') end(true);
    else if (e.key === 'ArrowRight' || e.key === 'Enter') { e.preventDefault(); act(idx >= steps.length - 1 ? 'done' : 'next'); }
    else if (e.key === 'ArrowLeft') act('back');
  });
  var reflow = function () { if (active) { var el = find(steps[idx].t); if (el) place(el); } };
  window.addEventListener('resize', reflow);
  window.addEventListener('scroll', reflow, true);

  if (helpBtn) helpBtn.addEventListener('click', function () {
    if (key) load(key); else location.href = '/help';
  });
  if (key) {
    var forced = /[?&]tour=1\b/.test(location.search);
    // don't cover a "session expired" or error message the person must read first
    if (forced || (body.dataset.tourAuto === '1' && !document.querySelector('.flash.error'))) {
      setTimeout(function () { load(key); }, 450);
    }
  }
})();

/* ---- phones: every data table can fold into one card per row ---- */
(function () {
  document.querySelectorAll('table.tbl').forEach(function (tbl) {
    if (tbl.classList.contains('no-cards')) return;
    var heads = Array.prototype.map.call(tbl.querySelectorAll('thead th'), function (th) { return th.textContent.replace(/\s+/g, ' ').trim(); });
    if (heads.length < 3) return;
    tbl.classList.add('tbl-cards');
    tbl.querySelectorAll('tbody tr').forEach(function (tr) {
      var col = 0, main = false;
      Array.prototype.forEach.call(tr.children, function (td) {
        var span = parseInt(td.getAttribute('colspan') || '1', 10);
        if (span > 1) { td.classList.add('td-wide'); col += span; return; }
        var label = heads[col] || ''; col += 1;
        var onlyCheck = td.querySelector('input[type=checkbox]') && !td.textContent.trim() && td.children.length === 1;
        if (onlyCheck) { td.classList.add('td-check'); return; }
        if (!main && label) { td.classList.add('td-main'); main = true; return; }
        td.setAttribute('data-label', label);
      });
    });
  });
})();

/* ---- show a block only when a form field has a value: data-show-if="field=value1|value2" ---- */
(function () {
  var blocks = document.querySelectorAll('[data-show-if]');
  if (!blocks.length) return;
  function refresh() {
    blocks.forEach(function (b) {
      var spec = b.getAttribute('data-show-if').split('='), form = b.closest('form') || document;
      var want = spec[1].split('|'), val = '';
      var fields = form.querySelectorAll('[name="' + spec[0] + '"]');
      fields.forEach(function (f) { if ((f.type === 'radio' || f.type === 'checkbox') ? f.checked : true) val = f.value; });
      var on = want.indexOf(val) >= 0;
      b.hidden = !on;
      b.querySelectorAll('[data-required-if-shown]').forEach(function (x) { x.required = on; });
      if (b.matches('select,input,textarea')) b.disabled = !on;
      b.querySelectorAll('input,select,textarea').forEach(function (x) { x.disabled = !on; });   // hidden fields are not sent
    });
  }
  document.addEventListener('change', refresh);
  refresh();
})();

/* ---------- Google Sheet check page: tick all per tab, live count on the Add button ---------- */
(function () {
  var form = document.getElementById('sheet-form');
  if (!form) return;
  var btn = form.querySelector('[data-pick-total]');
  function update() {
    if (!btn) return;
    var off = form.querySelectorAll('.pick:not(:checked)').length;
    var n = parseInt(btn.getAttribute('data-pick-total'), 10) - off;
    btn.textContent = btn.getAttribute('data-pick-label').replace('#', n);
  }
  form.addEventListener('change', function (e) {
    var t = e.target;
    if (t.hasAttribute && t.hasAttribute('data-pick-all')) {
      var sec = t.closest('section');
      sec.querySelectorAll('.pick').forEach(function (c) { c.checked = t.checked; });
    }
    if (t.classList && (t.classList.contains('pick') || t.hasAttribute('data-pick-all'))) update();
  });
  update();
})();
