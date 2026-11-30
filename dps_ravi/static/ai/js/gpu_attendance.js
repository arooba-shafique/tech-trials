/* GPU AI attendance page: enrollment + batch class-photo recognition via the Django GPU proxy. */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = { classId: null, roster: [], photos: [], last: null, enrollFor: null, enrollShots: [],
               accum: {}, marked: {}, marking: {} };

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]; }); }
  function csrf() { return getCookie('csrftoken') || (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value || ''; }
  function postForm(url, fd) {
    return fetch(url, { method: 'POST', headers: { 'X-CSRFToken': csrf() }, body: fd })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || j.ok === false) throw new Error(j.error || ('HTTP ' + r.status)); return j; }); });
  }

  // ───────── server status ─────────
  function checkServer() {
    aiGet('/api/ai/gpu/health/').then(function (j) {
      var s = j.server, gpu = s.providers && s.providers[0] === 'CUDAExecutionProvider';
      $('g-dot').style.background = gpu ? '#16a34a' : '#d97706';
      $('g-server').innerHTML = '<b>GPU server online</b> — ' + esc(s.gpu || 'CPU only') + ' · ' +
        esc(s.models.yolo) + ' + ' + esc(s.models.scrfd) + ' · ' + esc(s.models.recognition);
    }).catch(function (e) {
      $('g-dot').style.background = '#e11d48';
      $('g-server').textContent = e.message;
    });
  }

  // ───────── class / roster ─────────
  function loadClass() {
    state.classId = $('g-class').value || null;
    resetMarks();
    var subj = $('g-subject');
    subj.innerHTML = '<option value="">— Select class first —</option>';
    subj.disabled = true;
    if (!state.classId) { renderRoster(); updateRun(); return; }
    aiGet('/api/ai/gpu/class/' + state.classId + '/').then(function (j) {
      state.roster = j.students;
      subj.innerHTML = '<option value="">— Select subject —</option>' + j.subjects.map(function (s) {
        return '<option value="' + s.id + '">' + esc(s.name) + '</option>';
      }).join('');
      subj.disabled = false;
      renderRoster();
      updateRun();
    }).catch(function (e) { aiToast(e.message, true); });
  }

  function renderRoster() {
    var tb = $('g-roster');
    if (!state.classId) { tb.innerHTML = '<tr><td colspan="6" style="color:var(--t3)">Choose a class.</td></tr>'; return; }
    tb.innerHTML = state.roster.map(function (s) {
      var av = s.photo ? '<img class="g-av" src="' + esc(s.photo) + '">' : '<div class="g-av"></div>';
      var badge = s.enrolled ? '<span class="badge badge-green">' + s.enrolled + ' vectors</span>' : '<span class="badge badge-amber">not enrolled</span>';
      return '<tr><td>' + av + '</td><td>' + esc(s.roll) + '</td><td><b>' + esc(s.name) + '</b></td><td id="g-st-' + s.id + '">' + badge + '</td>' +
        '<td style="white-space:nowrap">' +
        '<button class="btn btn-gold btn-xs" data-act="profile" data-id="' + s.id + '"' + (s.photo ? '' : ' disabled') + '>⚡ Profile photo</button> ' +
        '<button class="btn btn-blue btn-xs" data-act="upload" data-id="' + s.id + '">🖼️ Upload</button> ' +
        '<button class="btn btn-ghost btn-xs" data-act="camera" data-id="' + s.id + '">📸 Camera</button></td>' +
        '<td><button class="btn btn-rose btn-xs" data-act="clear" data-id="' + s.id + '"' + (s.enrolled ? '' : ' disabled') + '>Clear</button></td></tr>';
    }).join('') || '<tr><td colspan="6">No students in this class.</td></tr>';
  }

  function student(id) { return state.roster.find(function (s) { return String(s.id) === String(id); }); }

  function enroll(id, files, opts) {
    var fd = new FormData();
    fd.append('student_id', id);
    (files || []).forEach(function (f, i) { fd.append('images', f, f.name || ('shot' + i + '.jpg')); });
    if (opts && opts.profile) fd.append('use_profile', '1');
    if (opts && opts.source) fd.append('source', opts.source);
    var cell = $('g-st-' + id);
    if (cell) cell.innerHTML = '<span class="badge badge-blue">⏳ enrolling…</span>';
    return postForm('/api/ai/gpu/enroll/', fd).then(function (j) {
      var s = student(id);
      if (s) s.enrolled = j.total;
      var msg = 'Enrolled ' + (s ? s.name : id) + ' (+' + j.created + ')';
      if (j.warnings.length || j.problems.length) msg += ' — ' + j.warnings.concat(j.problems).join('; ');
      aiToast(msg, j.problems.length > 0);
      renderRoster();
      return j;
    }).catch(function (e) { renderRoster(); aiToast(e.message, true); throw e; });
  }

  function enrollAll() {
    var list = state.roster.filter(function (s) { return s.photo; });
    if (!list.length) { aiToast('No students with profile photos', true); return; }
    var btn = $('g-enroll-all'); btn.disabled = true;
    var ok = 0, fail = 0;
    list.reduce(function (p, s) {
      return p.then(function () { return enroll(s.id, [], { profile: true }).then(function () { ok++; }, function () { fail++; }); });
    }, Promise.resolve()).then(function () {
      btn.disabled = false;
      aiToast('Profile-photo enrollment: ' + ok + ' ok, ' + fail + ' failed', fail > 0);
    });
  }

  // ───────── camera helpers ─────────
  var streams = {};
  function openCam(videoId, boxId) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { aiToast('Camera not available in this browser', true); return Promise.reject(); }
    return navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false })
      .then(function (st) { streams[videoId] = st; $(videoId).srcObject = st; $(boxId).style.display = 'flex'; })
      .catch(function (e) { aiToast('Camera: ' + e.message, true); throw e; });
  }
  function closeCam(videoId, boxId) {
    if (streams[videoId]) streams[videoId].getTracks().forEach(function (t) { t.stop(); });
    streams[videoId] = null;
    $(boxId).style.display = 'none';
  }
  function snap(videoId) {
    var v = $(videoId), c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d').drawImage(v, 0, 0);
    return new Promise(function (res) { c.toBlob(function (b) { res(new File([b], 'capture-' + Date.now() + '.jpg', { type: 'image/jpeg' })); }, 'image/jpeg', 0.95); });
  }

  // ───────── enrollment camera ─────────
  function renderEnrollThumbs() {
    $('g-enroll-n').textContent = state.enrollShots.length;
    $('g-enroll-save').disabled = !state.enrollShots.length;
    $('g-enroll-thumbs').innerHTML = state.enrollShots.map(function (f, i) {
      return '<div class="g-thumb"><img src="' + URL.createObjectURL(f) + '"><button data-i="' + i + '">✕</button></div>';
    }).join('');
  }

  // ───────── class photos ─────────
  function addPhotos(files) {
    Array.prototype.forEach.call(files, function (f) { if (state.photos.length < 12) state.photos.push(f); });
    renderThumbs();
  }
  function renderThumbs() {
    $('g-thumbs').innerHTML = state.photos.map(function (f, i) {
      return '<div class="g-thumb"><img src="' + URL.createObjectURL(f) + '"><button data-i="' + i + '">✕</button></div>';
    }).join('');
    updateRun();
  }
  function updateRun() { $('g-run').disabled = !(state.classId && state.photos.length); }

  // shared by Live and Snap: save students as Present right away (one request for the batch)
  function markPresent(ids) {
    ids = ids.filter(function (id) { return !state.marked[id] && !state.marking[id]; });
    if (!ids.length || !$('g-live-auto').checked) return Promise.resolve([]);
    if (!$('g-subject').value) { aiToast('Choose a subject to auto-mark attendance', true); return Promise.resolve([]); }
    var statuses = {};
    ids.forEach(function (id) { statuses[id] = 'present'; state.marking[id] = true; });
    return aiPost('/api/ai/attendance/save/', {
      class_id: state.classId, subject_id: $('g-subject').value, date: $('g-date').value,
      statuses: statuses, meta: { partial: true, recognized: ids.length }
    }).then(function () {
      ids.forEach(function (id) { state.marked[id] = true; });
      aiToast('✅ Present marked: ' + ids.map(function (id) { var st = student(id); return st ? st.name : id; }).join(', '));
      return ids;
    }).catch(function (e) { aiToast('Auto-save failed: ' + e.message, true); return []; })
      .then(function (r) { ids.forEach(function (id) { delete state.marking[id]; }); return r; });
  }

  function resetMarks() {
    state.accum = {}; state.marked = {}; state.marking = {}; state.reviewShown = false;
    if ($('g-review')) $('g-review').style.display = 'none';
  }

  // recognize the given photos (a fresh snap, new uploads, or all photos) and add to the result
  function run(files) {
    files = files || state.photos;
    if (!state.classId || !files.length) return;
    var fd = new FormData();
    fd.append('class_id', state.classId);
    fd.append('tiles', $('g-tiles').checked ? '1' : '0');
    fd.append('mode', $('g-mode').value);
    fd.append('spoof', $('g-spoof').checked ? '1' : '0');
    fd.append('threshold', $('g-thr').value);
    files.forEach(function (f) { fd.append('images', f, f.name); });
    $('g-run').disabled = true;
    $('g-progress').style.display = 'block';
    var t0 = performance.now();
    return postForm('/api/ai/gpu/recognize/', fd).then(function (j) {
      Object.keys(j.present).forEach(function (id) {
        var p = j.present[id], prev = state.accum[id];
        if (!prev || p.sim > prev.sim) state.accum[id] = { sim: p.sim, confident: p.confident || !!(prev && prev.confident), image: state.photos.indexOf(files[p.image]) };
        else if (p.confident) prev.confident = true;
      });
      state.last = { present: state.accum, summary: j.summary };
      renderResults(j, Math.round(performance.now() - t0), files);
      Object.keys(j.present).forEach(reviewMark);
      var confident = Object.keys(j.present).filter(function (id) { return j.present[id].confident; });
      return markPresent(confident).then(function (done) { done.forEach(reviewMark); });
    }).catch(function (e) { aiToast(e.message, true); })
      .then(function () { $('g-progress').style.display = 'none'; updateRun(); });
  }

  function renderResults(j, roundtrip, files) {
    var s = j.summary;
    var html = '<div class="g-stats">' +
      '<div class="g-stat"><b>' + s.faces + '</b>faces detected</div>' +
      '<div class="g-stat"><b>' + s.recognized + '</b>recognized in this ' + (s.images > 1 ? 'batch' : 'photo') + '</div>' +
      '<div class="g-stat"><b>' + Object.keys(state.accum).length + ' / ' + s.students + '</b>present so far</div>' +
      '<div class="g-stat"><b>' + s.unknown + '</b>unknown faces</div>' +
      '<div class="g-stat"><b>' + s.gpu_ms + ' ms</b>GPU time (' + s.images + ' photos)</div>' +
      '<div class="g-stat"><b>' + roundtrip + ' ms</b>total round-trip</div></div>';
    html += j.results.map(function (r, i) { return '<div class="g-result"><canvas id="g-cv-' + i + '"></canvas></div>'; }).join('');
    $('g-results').innerHTML = html;
    j.results.forEach(function (r, i) { drawResult(i, r, files[i]); });
  }

  function drawResult(i, r, file) {
    var img = new Image();
    img.onload = function () {
      var cv = $('g-cv-' + i), ctx = cv.getContext('2d');
      cv.width = img.naturalWidth; cv.height = img.naturalHeight;
      ctx.drawImage(img, 0, 0);
      var sx = img.naturalWidth / r.width, sy = img.naturalHeight / r.height;
      var lw = Math.max(2, Math.round(img.naturalWidth / 500));
      var fs = Math.max(13, Math.round(img.naturalWidth / 70));
      ctx.font = '600 ' + fs + 'px DM Sans, sans-serif';
      r.faces.forEach(function (f) {
        var b = f.box, x = b[0] * sx, y = b[1] * sy, w = (b[2] - b[0]) * sx, h = (b[3] - b[1]) * sy;
        var m = f.match, spoof = !!f.spoof;
        var color = spoof ? '#e11d48' : (m ? (m.confident ? '#16a34a' : '#d97706') : '#e11d48');
        ctx.lineWidth = lw; ctx.strokeStyle = color; ctx.strokeRect(x, y, w, h);
        var label = m ? (m.name + ' ' + Math.round(m.sim * 100) + '%') : ('unknown ' + Math.round(f.score * 100) + '%');
        if (spoof) label = '⛔ SPOOF — phone/photo' + (m ? ' (' + m.name + ')' : '');
        var tw = ctx.measureText(label).width + 10;
        ctx.fillStyle = color; ctx.fillRect(x, Math.max(0, y - fs - 8), tw, fs + 8);
        ctx.fillStyle = '#fff'; ctx.fillText(label, x + 5, Math.max(fs, y - 6));
      });
    };
    img.src = URL.createObjectURL(file);
  }

  function aiBadge(s, p) {
    if (!p) return s.enrolled ? '<span class="badge badge-rose">Not seen</span>' : '<span class="badge badge-amber">Not enrolled</span>';
    var where = p.frames != null ? (p.frames + ' live frames') : ('photo ' + (p.image + 1));
    if (state.marked[s.id]) where += ' · 💾 saved';
    return '<span class="badge ' + (p.confident ? 'badge-green' : 'badge-amber') + '">' + (p.confident ? 'Recognized ' : 'Check — ') +
      Math.round(p.sim * 100) + '% (' + where + ')</span>';
  }

  function renderReview(j) {
    $('g-review').style.display = 'block';
    $('g-review-body').innerHTML = state.roster.map(function (s) {
      var p = j.present[String(s.id)];
      var status = p ? 'present' : 'absent';
      var seg = ['present', 'absent', 'leave'].map(function (v) {
        return '<label><input type="radio" name="g-s-' + s.id + '" value="' + v + '"' + (v === status ? ' checked' : '') + '><span>' + v[0].toUpperCase() + v.slice(1) + '</span></label>';
      }).join('');
      return '<tr id="g-row-' + s.id + '"><td>' + esc(s.roll) + '</td><td><b>' + esc(s.name) + '</b></td><td id="g-ai-' + s.id + '">' + aiBadge(s, p) +
        '</td><td><div class="g-seg">' + seg + '</div></td></tr>';
    }).join('');
    state.reviewShown = true;
    updateSum();
  }

  // update one student's row in place (keeps any manual changes in other rows)
  function reviewMark(id) {
    if (!state.reviewShown) { renderReview({ present: state.accum }); return; }
    var st = student(id), cell = $('g-ai-' + id), row = $('g-row-' + id);
    if (!st || !cell) return;
    var wasPresent = !!row.dataset.marked;
    cell.innerHTML = aiBadge(st, state.accum[id]);
    if (!wasPresent && state.accum[id]) {
      var r = document.querySelector('input[name="g-s-' + id + '"][value="present"]');
      if (r) r.checked = true;
      row.dataset.marked = '1';
      row.style.transition = 'background .6s';
      row.style.background = 'rgba(22,163,74,.18)';
      setTimeout(function () { row.style.background = ''; }, 1500);
    }
    updateSum();
  }

  function statuses() {
    var out = {};
    state.roster.forEach(function (s) {
      var r = document.querySelector('input[name="g-s-' + s.id + '"]:checked');
      if (r) out[s.id] = r.value;
    });
    return out;
  }
  function updateSum() {
    var st = statuses(), c = { present: 0, absent: 0, leave: 0 };
    Object.keys(st).forEach(function (k) { c[st[k]]++; });
    $('g-review-sum').textContent = c.present + ' present · ' + c.absent + ' absent · ' + c.leave + ' leave';
  }
  function setAll(v) {
    state.roster.forEach(function (s) { var r = document.querySelector('input[name="g-s-' + s.id + '"][value="' + v + '"]'); if (r) r.checked = true; });
    updateSum();
  }
  function save() {
    var subj = $('g-subject').value;
    if (!subj) { aiToast('Choose a subject first', true); return; }
    var s = state.last ? state.last.summary : {};
    $('g-save').disabled = true;
    aiPost('/api/ai/attendance/save/', {
      class_id: state.classId, subject_id: subj, date: $('g-date').value, statuses: statuses(),
      meta: { recognized: s.recognized || 0, unrecognized: s.unknown || 0, spoof_blocked: 0 }
    }).then(function (j) { aiToast('Saved attendance for ' + j.saved + ' students'); })
      .catch(function (e) { aiToast(e.message, true); })
      .then(function () { $('g-save').disabled = false; });
  }

  // ───────── live camera attendance ─────────
  // Two frames are in flight at once; boxes are drawn every animation frame and glide toward the
  // newest detection (with a little velocity prediction), so tracking looks smooth between results.
  var LIVE_WORKERS = 2;
  var live = { on: false, seen: {}, frames: 0, t0: 0, seq: 0, shown: 0, tracks: [], nextId: 1, raf: 0 };

  var grabCanvas = null;
  function liveGrab() {
    var v = $('g-live-video');
    var maxW = $('g-live-quality').value === 'fast' ? 1280 : 1920;
    var s = Math.min(1, maxW / v.videoWidth);
    var c = grabCanvas || (grabCanvas = document.createElement('canvas'));
    var w = Math.round(v.videoWidth * s), h = Math.round(v.videoHeight * s);
    if (c.width !== w) c.width = w;
    if (c.height !== h) c.height = h;
    c.getContext('2d').drawImage(v, 0, 0, w, h);
    // toBlob snapshots the canvas synchronously, so reusing one canvas for overlapping grabs is safe
    return new Promise(function (res, rej) {
      c.toBlob(function (b) { b ? res({ blob: b, w: w, h: h }) : rej(new Error('Could not encode frame')); }, 'image/jpeg', 0.85);
    });
  }

  // ───────── face tracks: real-time boxes from the browser tracker, names from the GPU server ─────────
  function toDets(faces, W, H, getBox, getKps) {
    return faces.map(function (f) {
      var b = getBox(f), k = getKps(f);
      return { x1: b[0] / W, y1: b[1] / H, x2: b[2] / W, y2: b[3] / H,
               kps: k && k.length === 5 ? k.map(function (p) { return [p[0] / W, p[1] / H]; }) : null, f: f };
    });
  }

  function nearestTrack(d, used) {
    var best = null, bestD = 1e9;
    live.tracks.forEach(function (t) {
      if (used && used[t.id]) return;
      var dx = (d.x1 + d.x2) / 2 - (t.tx1 + t.tx2) / 2, dy = (d.y1 + d.y2) / 2 - (t.ty1 + t.ty2) / 2;
      var dist = Math.sqrt(dx * dx + dy * dy), lim = Math.max(t.tx2 - t.tx1, d.x2 - d.x1, 0.04) * 1.2;
      if (dist < lim && dist < bestD) { bestD = dist; best = t; }
    });
    return best;
  }

  function moveTrack(t, d, now) {
    var dt = Math.max(16, now - t.seen);
    t.vx = (((d.x1 + d.x2) / 2) - ((t.tx1 + t.tx2) / 2)) / dt;
    t.vy = (((d.y1 + d.y2) / 2) - ((t.ty1 + t.ty2) / 2)) / dt;
    t.tx1 = d.x1; t.ty1 = d.y1; t.tx2 = d.x2; t.ty2 = d.y2; t.seen = now; t.misses = 0;
    if (d.kps) { t.tkps = d.kps; if (!t.kps) t.kps = d.kps.map(function (p) { return p.slice(); }); }
  }

  function newTrack(d, now) {
    var t = { id: live.nextId++, x1: d.x1, y1: d.y1, x2: d.x2, y2: d.y2, tx1: d.x1, ty1: d.y1, tx2: d.x2, ty2: d.y2,
              vx: 0, vy: 0, seen: now, misses: 0, name: null, confident: false, named: 0, spoof: false,
              tkps: d.kps, kps: d.kps ? d.kps.map(function (p) { return p.slice(); }) : null, born: now, local: 0 };
    live.tracks.push(t);
    return t;
  }

  function setIdentity(t, f, now) {
    t.spoof = !!f.spoof;
    if (f.match) { t.name = f.match.name; t.confident = f.match.confident; t.named = now; }
    else if (now - (t.named || 0) > 2000) { t.name = null; }
    t.gpuSeen = now;
  }

  function pruneTracks(now) {
    live.tracks = live.tracks.filter(function (t) {
      var fresh = now - t.seen < (fastActive() ? 450 : 1500);
      return fresh && t.misses < (fastActive() ? 12 : 3);
    });
  }

  // GPU / browser-engine results: identity for every face; position only for faces the fast tracker does not see
  function liveUpdateTracks(res) {
    var now = performance.now();
    var dets = toDets(res.faces, res.width, res.height,
      function (f) { return f.box; }, function (f) { return f.kps; });
    var used = {};
    dets.forEach(function (d) {
      var t = nearestTrack(d, used);
      if (t) {
        used[t.id] = true;
        if (!fastActive() || now - (t.local || 0) > 300) moveTrack(t, d, now);  // tracker lost it: GPU box keeps it alive
      } else {
        t = newTrack(d, now);
        used[t.id] = true;
      }
      setIdentity(t, d.f, now);
    });
    if (!fastActive()) {
      live.tracks.forEach(function (t) { if (!used[t.id]) t.misses++; });
    }
    pruneTracks(now);
  }

  // ───────── real-time tracker: YuNet in the browser on every frame it can (RTX engine) ─────────
  var fastTrk = { sess: null, loading: null, canvas: null, last: 0, frames: 0, t0: 0, ms: 0 };
  function fastActive() { return liveEngine() === 'gpu' && !!fastTrk.sess && performance.now() - fastTrk.last < 500; }

  function fastStart() {
    if (typeof YuNet === 'undefined' || typeof AIModels === 'undefined') return;
    if (!fastTrk.loading) {
      fastTrk.loading = AIModels.loadYunet().then(function (s) { fastTrk.sess = s; })
        .catch(function (e) { console.warn('fast tracker unavailable', e); fastTrk.loading = null; });
    }
    fastTrk.frames = 0; fastTrk.t0 = performance.now();
    fastTrk.loading && fastTrk.loading.then(fastLoop);
  }

  function fastLoop() {
    if (!live.on) return;
    var v = $('g-live-video');
    if (liveEngine() !== 'gpu' || !fastTrk.sess || !v.videoWidth) { setTimeout(fastLoop, 150); return; }
    var s = Math.min(1, 640 / Math.max(v.videoWidth, v.videoHeight));
    var c = fastTrk.canvas || (fastTrk.canvas = document.createElement('canvas'));
    var cw = Math.round(v.videoWidth * s), ch = Math.round(v.videoHeight * s);
    if (c.width !== cw) c.width = cw;
    if (c.height !== ch) c.height = ch;
    c.getContext('2d').drawImage(v, 0, 0, cw, ch);
    var t0 = performance.now();
    YuNet.detect(fastTrk.sess, c, cw, ch, { score: 0.55 }).then(function (faces) {
      if (!live.on) return;
      var now = performance.now();
      fastTrk.ms = now - t0;
      fastTrk.last = now;
      fastTrk.frames++;
      var dets = toDets(faces, cw, ch,
        function (f) { return [f.x, f.y, f.x + f.w, f.y + f.h]; }, function (f) { return f.kps; });
      var used = {};
      dets.forEach(function (d) {
        var t = nearestTrack(d, used);
        if (!t) t = newTrack(d, now);
        used[t.id] = true;
        moveTrack(t, d, now);
        t.local = now;
      });
      // faces the tracker lost: keep them only while the GPU still sees them
      live.tracks.forEach(function (t) {
        if (!used[t.id] && now - (t.gpuSeen || 0) > 600) t.misses++;
      });
      pruneTracks(now);
    }).catch(function () {}).then(function () { if (live.on) setTimeout(fastLoop, 0); });
  }

  function rgba(hex, a) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + a + ')';
  }

  // Face-shaped point cloud in face coordinates: u across (-1..1), v down (-1 forehead .. 1 chin).
  var FACE_DOTS = (function () {
    var pts = [], rings = [0.18, 0.34, 0.5, 0.66, 0.82, 1.0];
    pts.push([0, 0]);
    rings.forEach(function (r, ri) {
      var n = Math.round(8 + r * 22);
      for (var i = 0; i < n; i++) {
        var a = (i / n) * Math.PI * 2 + ri * 0.35;
        var u = Math.cos(a) * r, v = Math.sin(a) * r;
        if (v > 0) u *= 1 - 0.28 * v * r;          // narrower towards the chin
        pts.push([u, v * 1.08]);
      }
    });
    return pts;
  })();

  // RTX engine: animated dot-mesh face scan (no shadowBlur — it is the slowest canvas op)
  function drawFaceHud(ctx, t, x, y, w, h, color, now) {
    var phase = ((now + t.id * 411) % 1100) / 1100;             // scan wave 0..1, ~0.9 s per sweep
    var age = Math.min(1, (now - (t.born || 0)) / 400);          // lock-on when a face appears
    var grow = 1 + (1 - age) * (1 - age) * 0.4;
    var cx = x + w / 2, cy = y + h / 2;
    var bw = w * grow, bh = h * grow, bx = cx - bw / 2, by = cy - bh / 2;
    var L = Math.max(10, Math.min(bw, bh) * 0.22);

    // corner brackets with a cheap glow (wide faint stroke under a sharp one)
    ctx.lineCap = 'round';
    function brackets() {
      ctx.beginPath();
      ctx.moveTo(bx, by + L); ctx.lineTo(bx, by); ctx.lineTo(bx + L, by);
      ctx.moveTo(bx + bw - L, by); ctx.lineTo(bx + bw, by); ctx.lineTo(bx + bw, by + L);
      ctx.moveTo(bx + bw, by + bh - L); ctx.lineTo(bx + bw, by + bh); ctx.lineTo(bx + bw - L, by + bh);
      ctx.moveTo(bx + L, by + bh); ctx.lineTo(bx, by + bh); ctx.lineTo(bx, by + bh - L);
      ctx.stroke();
    }
    ctx.strokeStyle = rgba(color, 0.25); ctx.lineWidth = 8; brackets();
    ctx.strokeStyle = color; ctx.lineWidth = 2.5; brackets();

    // face frame from landmarks (eyes/mouth) when available: follows head tilt and size
    var fcx = cx, fcy = cy + h * 0.02, sx = w * 0.44, sy = h * 0.5, ang = 0;
    if (t.kps) {
      var P = t.kps.map(function (p) { return [p[0] * t._W, p[1] * t._H]; });
      var ex = (P[0][0] + P[1][0]) / 2, ey = (P[0][1] + P[1][1]) / 2;
      var mx = (P[3][0] + P[4][0]) / 2, my = (P[3][1] + P[4][1]) / 2;
      ang = Math.atan2(P[1][1] - P[0][1], P[1][0] - P[0][0]);
      var eyeDist = Math.hypot(P[1][0] - P[0][0], P[1][1] - P[0][1]);
      var em = Math.hypot(mx - ex, my - ey);
      // face ~2.6x the eye-to-mouth distance tall and ~2x the eye distance wide, centred near the nose
      fcx = (ex + mx) / 2; fcy = (ey + my) / 2 - em * 0.08;
      sx = Math.max(eyeDist * 1.05, w * 0.3); sy = Math.max(em * 1.3, h * 0.36);
    }
    var ca = Math.cos(ang), sa = Math.sin(ang);
    var r = Math.max(1.3, Math.min(w, h) / 70);
    var wave = phase * 2.6 - 1.3;                                // wave position in v (-1.3 .. 1.3)

    for (var i = 0; i < FACE_DOTS.length; i++) {
      var u = FACE_DOTS[i][0], v = FACE_DOTS[i][1];
      var d = v - wave;
      var lit = Math.exp(-d * d / 0.03);                          // bright band where the wave passes
      var tw = 0.5 + 0.5 * Math.sin(now / 240 + i * 1.7);          // gentle twinkle
      var a = (0.18 + 0.22 * tw + 0.6 * lit) * age;
      var px = fcx + (u * sx) * ca - (v * sy) * sa;
      var py = fcy + (u * sx) * sa + (v * sy) * ca;
      ctx.fillStyle = lit > 0.35 ? rgba('#ffffff', Math.min(1, a + 0.1)) : rgba(color, a);
      ctx.beginPath(); ctx.arc(px, py, r * (1 + 0.6 * lit), 0, 6.283); ctx.fill();
    }

    // the 5 real landmarks: bright dots with a soft halo
    if (t.kps) {
      var pulse = 0.5 + 0.5 * Math.sin(now / 200 + t.id);
      t.kps.forEach(function (p, idx) {
        var lx = p[0] * t._W, ly = p[1] * t._H;
        ctx.fillStyle = rgba(color, 0.25 + 0.2 * pulse);
        ctx.beginPath(); ctx.arc(lx, ly, r * 3.2, 0, 6.283); ctx.fill();
        ctx.fillStyle = idx === 2 ? '#ffffff' : color;
        ctx.beginPath(); ctx.arc(lx, ly, r * 1.6, 0, 6.283); ctx.fill();
      });
    }
  }

  function liveAnimate(ts) {
    if (!live.on) return;
    var cv = $('g-live-overlay'), v = $('g-live-video');
    // size the overlay to the video as displayed (the video may load/resize after the canvas)
    var W = v.clientWidth, H = v.clientHeight, dpr = window.devicePixelRatio || 1;
    if (!W || !H) { live.raf = requestAnimationFrame(liveAnimate); return; }
    cv.style.width = W + 'px'; cv.style.height = H + 'px';
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    }
    var ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    var now = performance.now();
    // time-based easing: same smoothness at 30, 60 or 144 Hz (~63% of the gap closed every 70 ms)
    var dt = Math.min(100, now - (live.lastDraw || now));
    live.lastDraw = now;
    var k = 1 - Math.exp(-dt / 70);
    var fs = Math.min(18, Math.max(12, Math.round(W / 50)));
    ctx.font = '700 ' + fs + 'px DM Sans, sans-serif';
    var hud = liveEngine() === 'gpu';
    live.tracks.forEach(function (t) {
      // predict forward a little (results arrive with some latency) and ease toward the target
      var tracked = now - (t.local || 0) < 300;
      var lead = Math.min(tracked ? 40 : 200, now - t.seen);
      var px = t.vx * lead, py = t.vy * lead;
      var kk = tracked ? 1 - Math.exp(-dt / 28) : k;
      t.x1 += (t.tx1 + px - t.x1) * kk; t.y1 += (t.ty1 + py - t.y1) * kk;
      t.x2 += (t.tx2 + px - t.x2) * kk; t.y2 += (t.ty2 + py - t.y2) * kk;
      if (t.kps && t.tkps) {
        for (var j = 0; j < 5; j++) {
          t.kps[j][0] += (t.tkps[j][0] + px - t.kps[j][0]) * kk;
          t.kps[j][1] += (t.tkps[j][1] + py - t.kps[j][1]) * kk;
        }
      }
      t._W = W; t._H = H;
      var x = t.x1 * W, y = t.y1 * H, w = (t.x2 - t.x1) * W, h = (t.y2 - t.y1) * H;
      var color = t.spoof ? '#b91c1c' : (t.name ? (t.confident ? '#16a34a' : '#d97706') : '#e11d48');
      ctx.globalAlpha = t.misses ? 0.5 : 1;
      if (hud) {
        drawFaceHud(ctx, t, x, y, w, h, color, now);
      } else {
        ctx.lineWidth = 3; ctx.strokeStyle = color; ctx.strokeRect(x, y, w, h);
      }
      var label = t.spoof ? '⛔ SPOOF — phone/photo' : (t.name ? (hud ? '✓ ' : '') + t.name : (hud ? 'Scanning…' : 'unknown'));
      var tw = ctx.measureText(label).width + 12;
      var ly = Math.max(0, y - fs - 10);
      ctx.fillStyle = color;
      if (hud && ctx.roundRect) { ctx.beginPath(); ctx.roundRect(x, ly, tw, fs + 8, 6); ctx.fill(); }
      else ctx.fillRect(x, ly, tw, fs + 8);
      ctx.fillStyle = '#fff'; ctx.fillText(label, x + 6, ly + fs + 2);
    });
    ctx.globalAlpha = 1;
    live.raf = requestAnimationFrame(liveAnimate);
  }

  // phone/photo attacks flicker between "real" and "spoof"; a real face is almost never flagged
  function liveSuspicious(s) { return s.spoof > 0 && s.spoof / (s.spoof + s.frames) > 0.2; }

  function liveRenderList() {
    var need = Math.max(1, +$('g-live-votes').value || 2);
    var ids = Object.keys(live.seen).sort(function (a, b) { return live.seen[b].frames - live.seen[a].frames; });
    var present = ids.filter(function (id) { return live.seen[id].frames >= need && !liveSuspicious(live.seen[id]); });
    $('g-live-present').textContent = present.length + ' / ' + state.roster.length;
    $('g-live-list').innerHTML = ids.map(function (id) {
      var s = live.seen[id], sus = liveSuspicious(s), ok = s.frames >= need && !sus, st = student(id);
      if (sus) {
        return '<div style="display:flex;justify-content:space-between;padding:6px 8px;border-radius:8px;margin-bottom:4px;background:rgba(225,29,72,.12)"><span><b>' +
          esc(st ? st.name : id) + '</b></span><span style="color:#e11d48;font-weight:700">⛔ suspicious (' + s.spoof + ' spoof frames)</span></div>';
      }
      return '<div style="display:flex;justify-content:space-between;padding:6px 8px;border-radius:8px;margin-bottom:4px;background:' +
        (ok ? 'rgba(22,163,74,.1)' : 'rgba(217,119,6,.1)') + '"><span><b>' + esc(st ? st.name : id) + '</b></span><span style="color:var(--t3)">' +
        (live.saved[id] ? '💾 saved · ' : (ok ? '✓ ' : '… ')) + s.frames + 'f · ' + Math.round(s.sim * 100) + '%</span></div>';
    }).join('') || '<div style="color:var(--t3)">Waiting for faces…</div>';
  }

  // ───────── engine: previous in-browser pipeline (YuNet + MobileFaceNet on CPU/wasm) ─────────
  var browserEng = { classId: null, promise: null, frame: null };

  function browserInit() {
    if (browserEng.promise && browserEng.classId === state.classId) return browserEng.promise;
    if (typeof AIPipeline === 'undefined') return Promise.reject(new Error('Browser engine scripts not loaded'));
    browserEng.classId = state.classId;
    $('g-live-info').textContent = '⏳ Loading browser models (previous setup)…';
    browserEng.promise = Promise.all([
      aiGet('/api/ai/class/' + state.classId + '/'),
      aiGet('/api/ai/embeddings/' + state.classId + '/')
    ]).then(function (r) {
      return AIPipeline.init({ embeddings: r[1], roster: r[0] });
    }).then(function (info) {
      if (!info.gallerySize) throw new Error('No browser-model enrollments for this class — enroll on the old "Face Enrollment" page');
      return info;
    });
    browserEng.promise.catch(function () { browserEng.promise = null; });
    return browserEng.promise;
  }

  // run one frame through the previous pipeline and return it in the GPU server's result shape
  function browserFrame() {
    var v = $('g-live-video'), w = v.videoWidth, h = v.videoHeight;
    var c = browserEng.frame || (browserEng.frame = document.createElement('canvas'));
    if (c.width !== w) c.width = w;
    if (c.height !== h) c.height = h;
    var ctx = c.getContext('2d');
    ctx.drawImage(v, 0, 0);
    var img = ctx.getImageData(0, 0, w, h);
    var t0 = performance.now();
    return AIPipeline.processFrame(c, { data: img.data, w: w, h: h }, w, h).then(function (result) {
      var spoofOn = $('g-spoof').checked;
      var faces = (result ? result.live : []).map(function (l) {
        var b = l.box, st = l.studentId != null ? student(l.studentId) : null;
        return {
          box: [b.x, b.y, b.x + b.w, b.y + b.h],
          held: !!l.held,
          p_real: l.spoofP,
          spoof: spoofOn && l.spoofP != null && l.spoofP < AIModels.CFG.SPOOF_REAL_THRESHOLD,
          match: l.studentId != null ? { student_id: String(l.studentId), name: st ? st.name : (l.name || ''),
                                         sim: Math.max(0, l.cos), confident: true } : null
        };
      });
      return { results: [{ width: w, height: h, faces: faces }], summary: { gpu_ms: Math.round(performance.now() - t0) } };
    });
  }

  // ───────── engine: GPU server ─────────
  // Frames go over one WebSocket as binary (4-byte seq + JPEG): no multipart upload, no base64, no new HTTP
  // request per frame. If the socket is unavailable (server without Channels, network drop) frames go over HTTP
  // until the socket reconnects, so live attendance never stops.
  function liveSettings() {
    var accurate = $('g-live-quality').value === 'accurate';
    return { class_id: +state.classId, mode: accurate ? 'balanced' : 'live', tiles: accurate,
             spoof: $('g-spoof').checked, threshold: +$('g-thr').value || 0.36 };
  }

  function httpFrame(fr, cfg) {
    var fd = new FormData();
    fd.append('class_id', cfg.class_id);
    fd.append('mode', cfg.mode);
    fd.append('tiles', cfg.tiles ? '1' : '0');
    fd.append('spoof', cfg.spoof ? '1' : '0');
    fd.append('threshold', cfg.threshold);
    fd.append('images', fr.blob, 'frame.jpg');
    return postForm('/api/ai/gpu/recognize/', fd);
  }

  var WS_FRAME_TIMEOUT = 8000;
  var gws = { sock: null, ready: null, cfgKey: '', cfgMsg: '', seq: 0, pending: {}, retryAt: 0, opened: false,
              transport: 'http', resolveReady: null, rejectReady: null };

  function wsFailAll(err) {
    var p = gws.pending; gws.pending = {};
    Object.keys(p).forEach(function (k) { clearTimeout(p[k].timer); p[k].reject(err); });
  }

  function wsClose(reason) {
    var sock = gws.sock, rej = gws.rejectReady, err = new Error(reason || 'WebSocket closed');
    gws.sock = null; gws.ready = null; gws.cfgKey = ''; gws.resolveReady = gws.rejectReady = null;
    if (sock) { sock.onopen = sock.onclose = sock.onmessage = sock.onerror = null; try { sock.close(1000); } catch (e) {} }
    if (rej) rej(err);
    wsFailAll(err);
  }

  // a promise that resolves once the socket is open and configured with these settings (null = use HTTP)
  function wsReady(cfg) {
    if (typeof WebSocket === 'undefined' || performance.now() < gws.retryAt) return null;
    var key = JSON.stringify(cfg);
    if (gws.sock && gws.cfgKey === key && gws.ready) return gws.ready;
    if (!gws.sock) {
      var sock = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/ai/gpu/live/');
      sock.binaryType = 'arraybuffer';
      gws.sock = sock; gws.opened = false;
      sock.onopen = function () { gws.opened = true; if (gws.sock === sock && gws.cfgMsg) sock.send(gws.cfgMsg); };
      sock.onmessage = function (ev) { wsMessage(sock, ev.data); };
      sock.onclose = function () {
        if (gws.sock !== sock) return;
        // never opened = this server has no WebSocket support (or a proxy blocks it): use HTTP for a while
        gws.retryAt = performance.now() + (gws.opened ? 2000 : 30000);
        wsClose('WebSocket closed');
      };
    }
    var prevReject = gws.rejectReady;
    gws.cfgKey = key;
    gws.cfgMsg = JSON.stringify(Object.assign({ type: 'config' }, cfg));
    gws.ready = new Promise(function (res, rej) { gws.resolveReady = res; gws.rejectReady = rej; });
    gws.ready.catch(function () {});
    if (prevReject) prevReject(new Error('settings changed'));
    if (gws.sock.readyState === 1) gws.sock.send(gws.cfgMsg);
    return gws.ready;
  }

  function wsMessage(sock, data) {
    if (gws.sock !== sock || typeof data !== 'string') return;
    var m; try { m = JSON.parse(data); } catch (e) { return; }
    if (m.type === 'ready') {
      if (gws.resolveReady) { gws.resolveReady(); gws.resolveReady = gws.rejectReady = null; }
      return;
    }
    var p = m.seq != null ? gws.pending[m.seq] : null;
    if (m.type === 'result') {
      if (p) { delete gws.pending[m.seq]; clearTimeout(p.timer); p.resolve(m); }
      return;
    }
    if (m.type === 'error') {
      if (p) { delete gws.pending[m.seq]; clearTimeout(p.timer); p.reject(new Error(m.error)); }
      if (m.fatal) {
        gws.retryAt = performance.now() + 3000;
        wsClose(m.error);
      } else if (m.seq == null && gws.rejectReady) {  // config refused (no enrollments, no access): keep the socket
        var r = gws.rejectReady; gws.cfgKey = ''; gws.ready = null; gws.resolveReady = gws.rejectReady = null;
        var e = new Error(m.error); e.config = true; r(e);
      }
    }
  }

  function wsFrame(fr, ready) {
    return ready.then(function () {
      var sock = gws.sock;
      if (!sock || sock.readyState !== 1) throw new Error('WebSocket not open');
      var seq = gws.seq = (gws.seq + 1) >>> 0;
      var head = new Uint8Array(4);
      new DataView(head.buffer).setUint32(0, seq);
      return new Promise(function (res, rej) {
        var timer = setTimeout(function () {
          delete gws.pending[seq];
          rej(new Error('GPU frame timed out'));
          if (gws.sock === sock) wsClose('frame timeout');  // replaced by a fresh socket on the next frame
        }, WS_FRAME_TIMEOUT);
        gws.pending[seq] = { resolve: res, reject: rej, timer: timer };
        sock.send(new Blob([head, fr.blob]));
      });
    });
  }

  function gpuFrame() {
    var cfg = liveSettings();
    return liveGrab().then(function (fr) {
      var ready = wsReady(cfg);
      if (!ready) { gws.transport = 'http'; return httpFrame(fr, cfg); }
      return wsFrame(fr, ready).then(function (j) { gws.transport = 'ws'; return j; }, function (e) {
        if (e.config) throw e;  // a real problem (no enrollments / no access): show it
        // transport problem (socket dropped, settings switched mid-frame): this frame goes over HTTP instead
        gws.transport = 'http';
        return httpFrame(fr, cfg);
      });
    });
  }

  function liveEngine() { return $('g-live-engine').value; }

  function liveWorker(idx) {
    idx = idx || 0;
    if (!live.on) return;
    var v = $('g-live-video');
    if (!v.videoWidth) { setTimeout(function () { liveWorker(idx); }, 100); return; }
    var engine = liveEngine();
    // the browser engine runs one frame at a time; extra workers wait until the GPU engine is chosen again
    if (engine === 'browser' && idx > 0) { setTimeout(function () { liveWorker(idx); }, 300); return; }
    var mySeq = ++live.seq;
    var job = engine === 'browser' ? browserInit().then(browserFrame) : gpuFrame();
    job.then(function (j) {
      if (!live.on) return;
      live.frames++;
      var res = j.results[0];
      res.faces.forEach(function (f) {
        if (f.held) return;  // browser engine: box kept from an earlier frame, no new evidence
        var m = f.match;
        if (f.spoof) {
          live.spoofs++;
          if (m) { var sp = live.seen[m.student_id] || (live.seen[m.student_id] = { frames: 0, sim: 0, spoof: 0 }); sp.spoof++; }
          return;
        }
        if (!m || !m.confident) return;
        var s = live.seen[m.student_id] || (live.seen[m.student_id] = { frames: 0, sim: 0, spoof: 0 });
        s.frames++;
        s.sim = Math.max(s.sim, m.sim);
        var need = Math.max(1, +$('g-live-votes').value || 2);
        if (s.frames >= need && !liveSuspicious(s)) {
          var prev = state.accum[m.student_id];
          state.accum[m.student_id] = { sim: Math.max(s.sim, prev ? prev.sim : 0), confident: true, frames: s.frames };
          reviewMark(m.student_id);
          if (!live.saved[m.student_id] && !live.queued[m.student_id] && $('g-live-auto').checked) {
            live.queued[m.student_id] = true;
          }
        }
      });
      if (mySeq > live.shown) {  // ignore results that arrive out of order for the boxes
        live.shown = mySeq;
        liveUpdateTracks(res);
        $('g-live-inframe').textContent = res.faces.length;
      }
      var secs = (performance.now() - live.t0) / 1000;
      $('g-live-fps').textContent = (live.frames / secs).toFixed(1);
      var trk = engine === 'gpu' && fastTrk.frames ? ' · ⚡ tracking ' + (fastTrk.frames / ((performance.now() - fastTrk.t0) / 1000)).toFixed(0) + ' fps' : '';
      $('g-live-info').textContent = (engine === 'browser' ? '💻 Browser engine · ' : '🚀 GPU engine (' + (gws.transport === 'ws' ? 'WebSocket' : 'HTTP') + ') · ') +
        live.frames + ' frames · ' + j.summary.gpu_ms + ' ms/frame' + trk +
        (live.spoofs ? ' · ⛔ ' + live.spoofs + ' spoof detections blocked' : '');
      liveRenderList();
    }).catch(function (e) {
      $('g-live-info').textContent = '⚠ ' + e.message;
      if (engine === 'browser') {  // fall back to the GPU engine instead of stalling
        $('g-live-engine').value = 'gpu';
        aiToast('Browser engine: ' + e.message + ' — switched back to GPU', true);
      }
      return new Promise(function (r) { setTimeout(r, 1000); });
    }).then(function () { if (live.on) setTimeout(function () { liveWorker(idx); }, 0); });
  }

  function liveFlush() {
    var ids = Object.keys(live.queued);
    if (!ids.length) return Promise.resolve();
    ids.forEach(function (id) { delete live.queued[id]; });
    return markPresent(ids).then(function (done) {
      done.forEach(function (id) { live.saved[id] = true; reviewMark(id); });
      liveRenderList();
    });
  }

  function liveStart() {
    if (!state.classId) { aiToast('Choose a class first', true); return; }
    if ($('g-live-auto').checked && !$('g-subject').value) { aiToast('Choose a subject first — attendance is saved for that subject', true); return; }
    gws.retryAt = 0;  // try the WebSocket again on every start
    live = { on: true, seen: {}, frames: 0, t0: performance.now(), seq: 0, shown: 0, tracks: [], nextId: 1, raf: 0,
             queued: {}, saved: {}, timer: 0, spoofs: 0 };
    Object.keys(state.marked).forEach(function (id) { live.saved[id] = true; });
    live.timer = setInterval(liveFlush, 800);
    openCam('g-live-video', 'g-live').then(function () {
      $('g-live-start').style.display = 'none';
      $('g-live-stop').style.display = '';
      if (!state.reviewShown) renderReview({ present: state.accum });
      $('g-review').style.display = 'block';
      liveRenderList();
      live.t0 = performance.now();
      for (var i = 0; i < LIVE_WORKERS; i++) (function (k) { setTimeout(function () { liveWorker(k); }, k * 60); })(i);
      live.raf = requestAnimationFrame(liveAnimate);
      fastStart();
    }).catch(function () { live.on = false; });
  }

  function liveStop() {
    live.on = false;
    wsClose('live stopped');
    clearInterval(live.timer);
    liveFlush();
    cancelAnimationFrame(live.raf);
    closeCam('g-live-video', 'g-live');
    var cv = $('g-live-overlay');
    cv.getContext('2d').clearRect(0, 0, cv.width, cv.height);
    $('g-live-start').style.display = '';
    $('g-live-stop').style.display = 'none';
    var need = Math.max(1, +$('g-live-votes').value || 2), present = {}, recognized = 0;
    Object.keys(live.seen).forEach(function (id) {
      var s = live.seen[id];
      if (s.frames >= need && !liveSuspicious(s)) { present[id] = { sim: s.sim, confident: true, frames: s.frames }; recognized++; }
    });
    Object.keys(present).forEach(function (id) { state.accum[id] = present[id]; });
    Object.keys(live.saved).forEach(function (id) { state.marked[id] = true; });
    state.last = { present: state.accum, summary: { recognized: recognized, unknown: 0 } };
    Object.keys(present).forEach(reviewMark);
    var savedN = Object.keys(live.saved).length;
    if (savedN) $('g-review-sum').textContent += ' — ' + savedN + ' already saved as present; press Save to also mark the absent ones';
    $('g-review').scrollIntoView({ behavior: 'smooth' });
  }

  // ───────── wiring ─────────
  document.addEventListener('DOMContentLoaded', function () {
    checkServer();
    $('g-class').addEventListener('change', loadClass);
    document.querySelectorAll('.g-tab').forEach(function (t) {
      t.addEventListener('click', function () {
        document.querySelectorAll('.g-tab').forEach(function (x) { x.classList.toggle('on', x === t); });
        var enrollTab = t.dataset.tab === 'enroll';
        $('g-enroll-card').style.display = enrollTab ? 'block' : 'none';
        $('g-attend-card').style.display = enrollTab ? 'none' : 'block';
        $('g-review').style.display = (!enrollTab && state.reviewShown) ? 'block' : 'none';
      });
    });

    $('g-roster').addEventListener('click', function (e) {
      var b = e.target.closest('button[data-act]');
      if (!b) return;
      var id = b.dataset.id, act = b.dataset.act;
      if (act === 'profile') enroll(id, [], { profile: true }).catch(function () {});
      if (act === 'upload') { state.enrollFor = id; $('g-enroll-file').value = ''; $('g-enroll-file').click(); }
      if (act === 'clear') {
        aiPost('/api/ai/gpu/enroll/' + id + '/delete/', {}).then(function () { student(id).enrolled = 0; renderRoster(); })
          .catch(function (er) { aiToast(er.message, true); });
      }
      if (act === 'camera') {
        state.enrollFor = id; state.enrollShots = []; renderEnrollThumbs();
        $('g-enroll-who').textContent = 'Capturing: ' + student(id).name;
        openCam('g-enroll-video', 'g-enroll-cam').catch(function () {});
      }
    });
    $('g-enroll-file').addEventListener('change', function () {
      if (this.files.length && state.enrollFor) enroll(state.enrollFor, Array.prototype.slice.call(this.files), { source: 'photo' }).catch(function () {});
    });
    $('g-enroll-all').addEventListener('click', enrollAll);
    $('g-enroll-snap').addEventListener('click', function () { snap('g-enroll-video').then(function (f) { state.enrollShots.push(f); renderEnrollThumbs(); }); });
    $('g-enroll-thumbs').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) { state.enrollShots.splice(+b.dataset.i, 1); renderEnrollThumbs(); } });
    $('g-enroll-save').addEventListener('click', function () {
      enroll(state.enrollFor, state.enrollShots, { source: 'capture' }).then(function () { state.enrollShots = []; renderEnrollThumbs(); }).catch(function () {});
    });
    $('g-enroll-close').addEventListener('click', function () { closeCam('g-enroll-video', 'g-enroll-cam'); });

    $('g-files').addEventListener('change', function () {
      if (!state.classId) { aiToast('Choose a class first', true); this.value = ''; return; }
      var fresh = Array.prototype.slice.call(this.files, 0, Math.max(0, 12 - state.photos.length));
      this.value = '';
      addPhotos(fresh);
      run(fresh);
    });
    $('g-clear').addEventListener('click', function () { state.photos = []; renderThumbs(); $('g-results').innerHTML = ''; });
    document.querySelectorAll('.g-opt').forEach(function (o) {
      o.addEventListener('click', function () {
        document.querySelectorAll('.g-opt').forEach(function (x) { x.classList.toggle('on', x === o); });
        var isLive = o.dataset.opt === 'live';
        if (!isLive && live.on) liveStop();
        if (isLive) closeCam('g-video', 'g-cam');
        $('g-panel-live').style.display = isLive ? 'block' : 'none';
        $('g-panel-snap').style.display = isLive ? 'none' : 'block';
      });
    });
    ['g-subject', 'g-date'].forEach(function (id) { $(id).addEventListener('change', resetMarks); });
    $('g-thumbs').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) { state.photos.splice(+b.dataset.i, 1); renderThumbs(); } });
    $('g-cam-btn').addEventListener('click', function () { openCam('g-video', 'g-cam').catch(function () {}); });
    $('g-cam-close').addEventListener('click', function () { closeCam('g-video', 'g-cam'); });
    $('g-snap').addEventListener('click', function () {
      if (!state.classId) { aiToast('Choose a class first', true); return; }
      snap('g-video').then(function (f) {
        if (state.photos.length >= 12) state.photos.shift();
        addPhotos([f]);
        run([f]);
      });
    });
    $('g-run').addEventListener('click', function () { run(state.photos); });
    $('g-live-engine').addEventListener('change', function () {
      var b = this.value === 'browser';
      $('g-live-quality').disabled = b;
      aiToast(b ? '💻 Switched to Browser engine (previous setup)' : '🚀 Switched to GPU engine (RTX)');
      if (b && live.on) browserInit().catch(function () {});
    });
    $('g-spoof').addEventListener('change', function () {
      $('g-spoof-state').textContent = this.checked ? 'ON' : 'OFF';
      aiToast(this.checked ? '🛡 Anti-spoof ON — phone / photo faces are blocked'
                           : '⚠ Anti-spoof OFF — faces on a phone or photo will be marked present', !this.checked);
    });
    $('g-live-start').addEventListener('click', liveStart);
    $('g-live-stop').addEventListener('click', liveStop);
    $('g-review-body').addEventListener('change', updateSum);
    $('g-all-p').addEventListener('click', function () { setAll('present'); });
    $('g-all-a').addEventListener('click', function () { setAll('absent'); });
    $('g-save').addEventListener('click', save);
  });
})();
