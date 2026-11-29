window.AIModels = (function () {
  'use strict';
  var BASE = '/static/ai/models/';
  var CFG = {
    MATCH_THRESHOLD: 0.50,
    SPOOF_REAL_THRESHOLD: 0.5,
    MIN_FACE_SIDE: 90,          // enrollment quality gate
    MIN_RECOGNIZE_SIDE: 48,     // live session: smallest face worth embedding
    TRACK_MIN_VOTES: 2,        // a face is only counted after 2 matching frames
    TRACK_HOLD: 10,            // frames a track stays on screen after a miss
    YUNET_SCORE: 0.5,           // enrollment / photo detection
    YUNET_SESSION_SCORE: 0.35,  // live session: distant faces score lower
    // Tiled fallback: when the full-frame pass finds fewer faces than this,
    // run a 2x2 overlapping tile pass (at most every TILE_EVERY frames).
    TILE_MIN_FACES: 6,
    TILE_EVERY: 2,
    YUNET_NMS: 0.3,
    YUNET_SIZE: 640,
    TRACK_THRESH: 0.3,
    TRACK_DET_THRESH: 0.3,      // allow a low-scoring distant face to start a track
    MATCH_THRESH: 0.8,
    TRACK_BUFFER: 30
  };

  if (typeof ort !== 'undefined') {
    ort.env.wasm.wasmPaths = '/static/ai/js/';
    ort.env.wasm.numThreads = 1;
    // Inference in a worker: avoids a main-thread wasm futex spin (renderer
    // freeze after heavy mixed session use) and keeps the UI thread free.
    ort.env.wasm.proxy = true;
  }

  var cache = {};

  function load(file) {
    if (cache[file]) return cache[file];
    cache[file] = fetch(BASE + file)
      .then(function (r) {
        if (!r.ok) throw new Error('Failed to fetch ' + file + ' (HTTP ' + r.status + ')');
        return r.arrayBuffer();
      })
      .then(function (buf) {
        return ort.InferenceSession.create(buf, {
          executionProviders: ['wasm'],
          graphOptimizationLevel: 'all'
        });
      })
      .catch(function (e) { delete cache[file]; throw e; });
    return cache[file];
  }

  return {
    CFG: CFG,
    loadYunet: function () { return load('yunet_2023mar.onnx'); },
    loadArcface: function () { return load('arcface_mbf.onnx'); },
    loadSpoof: function () { return load('minifasnet_v2.onnx'); }
  };
})();
