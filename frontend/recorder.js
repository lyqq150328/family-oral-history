/* 家声 · 家族口述史 MVP —— 长辈一键录音（recorder.js）
 *
 * 采集链路（为讯飞听写准备 16kHz / 16bit / 单声道 PCM WAV）：
 *   点击按钮
 *   → navigator.mediaDevices.getUserMedia({ audio: true })   首次在用户手势内弹权限，授权由浏览器按 origin 缓存
 *   → new AudioContext({ sampleRate: 16000 })                浏览器不支持 16000Hz 时退回默认采样率，停止后手动重采样
 *   → MediaStreamAudioSourceNode → ScriptProcessorNode(4096, 1, 1)   采集 Float32 PCM（输出写 0，避免回声）
 *   → 停止后：合并 Float32 → 手动线性重采样到 16000Hz（如需要）→ Float32 转 Int16 → 封装 44 字节 WAV 头
 *   → Blob(type = 'audio/wav') 暂存在内存（window.blob / window.lastRecording）
 *   → 自动用 FormData POST /api/fragments（audio + speaker + perspective + dialect）落盘入库
 *   → 成功后「已记下」→ 自动进入第 3 步保存页（可回放），同时通知碎片列表刷新出带播放器的新记录
 * 不使用 MediaRecorder（它默认输出 WebM/Opus，不符合讯飞听写要求）。
 *
 * 家属预设（口述者 / 视角 / 方言）来源优先级：URL 参数 > localStorage > 页面默认值。
 */
(() => {
  'use strict';

  const TARGET_SAMPLE_RATE = 16000;
  const SCRIPT_BUFFER_SIZE = 4096;
  const DONE_HOLD_MS = 1500; // 「已记下」最短停留时长，随后进入第 3 步保存页
  const STORAGE_KEY = 'family-recorder-preset';
  const API_BASE = window.location.protocol === 'file:' ? 'http://localhost:8000' : '';

  const DIALECT_LABELS = {
    mandarin: '普通话',
    henanese: '河南话',
    sichuanese: '四川话',
  };

  // ---------- DOM ----------
  const els = {
    speakerInput: document.getElementById('preset-speaker'),
    perspectiveInput: document.getElementById('preset-perspective'),
    dialectInputs: Array.from(document.querySelectorAll('input[name="elder-dialect"]')),
    enterBtn: document.getElementById('enter-elder-btn'),

    elderScreen: document.getElementById('elder-screen'),
    elderDialectLabel: document.getElementById('elder-dialect-label'),
    recordBtn: document.getElementById('record-btn'),
    recordBtnText: document.getElementById('record-btn-text'),
    readout: document.getElementById('record-readout'),
    timer: document.getElementById('record-timer'),
    volumeFill: document.getElementById('volume-fill'),
    error: document.getElementById('elder-error'),
    retrySaveBtn: document.getElementById('retry-save-btn'),
    liveRegion: document.getElementById('elder-live'),

    saveScreen: document.getElementById('save-screen'),
    saveId: document.getElementById('save-id'),
    saveDialect: document.getElementById('save-dialect'),
    saveSpeaker: document.getElementById('save-speaker'),
    savePerspective: document.getElementById('save-perspective'),
    saveDuration: document.getElementById('save-duration'),
    saveSize: document.getElementById('save-size'),
    saveAudio: document.getElementById('save-audio'),
    saveAudioName: document.getElementById('save-audio-name'),
    saveAgainBtn: document.getElementById('save-again-btn'),
    saveExitBtn: document.getElementById('save-exit-btn'),
  };

  // ---------- 状态 ----------
  // closed | idle | requesting | recording | done | save
  let state = 'closed';
  let activePreset = {
    speaker: '',
    perspective: '',
    dialect: { code: 'mandarin', label: '普通话' },
  };
  let enteredFromUrl = false;
  let sessionId = 0;
  let uploadSeq = 0;

  // 录音链路资源
  let stream = null;
  let audioContext = null;
  let sourceNode = null;
  let processorNode = null;
  let analyserNode = null;
  let analyserBuf = null;
  let chunks = [];
  let capturedFrames = 0;
  let capturing = false;
  let contextSampleRate = TARGET_SAMPLE_RATE;
  let needsResample = false;
  let recordStartedAt = 0;

  // 计时 / 音量条
  let meterRaf = null;
  let meterLevel = 0;
  let lastShownSecond = -1;

  // 最近一次录音结果（保存成功后附加 .record = 后端返回的完整记录）
  let lastRecording = null;
  let doneTimer = null;

  // ---------- 小工具 ----------
  const pad2 = (value) => String(value).padStart(2, '0');

  function formatClock(totalSeconds) {
    const safe = Math.max(0, Math.floor(totalSeconds));
    return `${pad2(Math.floor(safe / 60))}:${pad2(safe % 60)}`;
  }

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return '—';
    if (bytes < 1024) return `${bytes} B`;
    return `${(bytes / 1024).toFixed(1)} KB`;
  }

  function fileStamp(date) {
    return (
      `${date.getFullYear()}${pad2(date.getMonth() + 1)}${pad2(date.getDate())}_` +
      `${pad2(date.getHours())}${pad2(date.getMinutes())}${pad2(date.getSeconds())}`
    );
  }

  function announce(text) {
    if (!els.liveRegion) return;
    els.liveRegion.textContent = text;
  }

  function showError(message) {
    els.error.textContent = message;
    els.error.hidden = false;
  }

  function clearError() {
    els.error.textContent = '';
    els.error.hidden = true;
  }

  function describeMicError(error) {
    if (!window.isSecureContext) {
      return '当前页面不是安全上下文，无法使用麦克风。请通过 http://localhost:8000 打开本页。';
    }
    const code = error && error.message ? error.message : '';
    if (code === 'MIC_UNSUPPORTED') {
      return '当前页面无法使用麦克风，请用新版 Chrome / Edge 打开 http://localhost:8000。';
    }
    if (code === 'AUDIO_CONTEXT_UNSUPPORTED') {
      return '当前浏览器不支持音频采集，请换用新版 Chrome / Edge。';
    }
    const name = error && error.name ? error.name : '';
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      return '没有拿到麦克风权限。请在浏览器地址栏允许麦克风后，再点一次按钮。';
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      return '没有找到麦克风设备，请检查设备是否连接好。';
    }
    if (name === 'NotReadableError' || name === 'TrackStartError') {
      return '麦克风正被其他程序占用，关掉占用它的程序后再试一次。';
    }
    if (name === 'OverconstrainedError') {
      return '麦克风设备不满足录音要求，请换一个输入设备再试。';
    }
    return '录音没有启动成功，请再点一次按钮重试。';
  }

  // ---------- 音频编码：Float32 → Int16 → WAV ----------

  // 合并 ScriptProcessorNode 回调里拷贝出来的分块，得到完整连续的 Float32 PCM
  function mergeChunks(parts, totalFrames) {
    const total = totalFrames || parts.reduce((sum, part) => sum + part.length, 0);
    const merged = new Float32Array(total);
    let offset = 0;
    for (const part of parts) {
      merged.set(part, offset);
      offset += part.length;
    }
    return merged;
  }

  // 手动线性插值重采样：仅当 AudioContext 实际采样率不是 16000Hz 时使用
  function resampleLinear(input, fromRate, toRate) {
    if (!input.length || fromRate === toRate) return input;
    const ratio = fromRate / toRate;
    const outLength = Math.max(1, Math.floor(input.length / ratio));
    const output = new Float32Array(outLength);
    for (let i = 0; i < outLength; i += 1) {
      const position = i * ratio;
      const left = Math.floor(position);
      const right = Math.min(left + 1, input.length - 1);
      const fraction = position - left;
      output[i] = input[left] * (1 - fraction) + input[right] * fraction;
    }
    return output;
  }

  // Float32（-1..1）→ 16bit 有符号整数 PCM
  function floatTo16BitPCM(input) {
    const output = new Int16Array(input.length);
    for (let i = 0; i < input.length; i += 1) {
      const sample = Math.max(-1, Math.min(1, input[i]));
      output[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    }
    return output;
  }

  // 封装 44 字节 RIFF/WAVE 头 + PCM 数据，Blob.type 固定为 audio/wav
  function encodeWav(int16Samples, sampleRate) {
    const bytesPerSample = 2;
    const channels = 1;
    const dataSize = int16Samples.length * bytesPerSample;
    const buffer = new ArrayBuffer(44 + dataSize);
    const view = new DataView(buffer);

    const writeAscii = (offset, text) => {
      for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
    };

    writeAscii(0, 'RIFF');
    view.setUint32(4, 36 + dataSize, true); // 文件总长度 - 8
    writeAscii(8, 'WAVE');
    writeAscii(12, 'fmt ');
    view.setUint32(16, 16, true); // fmt 块长度
    view.setUint16(20, 1, true); // 编码格式：1 = PCM
    view.setUint16(22, channels, true); // 单声道
    view.setUint32(24, sampleRate, true); // 采样率 16000
    view.setUint32(28, sampleRate * channels * bytesPerSample, true); // 字节率
    view.setUint16(32, channels * bytesPerSample, true); // 块对齐
    view.setUint16(34, 16, true); // 位深 16bit
    writeAscii(36, 'data');
    view.setUint32(40, dataSize, true);

    let offset = 44;
    for (let i = 0; i < int16Samples.length; i += 1, offset += bytesPerSample) {
      view.setInt16(offset, int16Samples[i], true); // 小端序
    }

    return new Blob([buffer], { type: 'audio/wav' });
  }

  // ---------- 麦克风与 AudioContext ----------

  async function ensureStream() {
    if (stream && stream.getAudioTracks().some((track) => track.readyState === 'live')) {
      return stream;
    }
    // 按要求使用 { audio: true }：首次在用户点击事件内调用会弹出麦克风授权；
    // 授权后由浏览器按 origin 缓存，之后再调用不会再弹窗。
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    return stream;
  }

  function createRecordingContext() {
    const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextCtor) throw new Error('AUDIO_CONTEXT_UNSUPPORTED');

    try {
      const ctx = new AudioContextCtor({ sampleRate: TARGET_SAMPLE_RATE });
      return { ctx, needsResample: ctx.sampleRate !== TARGET_SAMPLE_RATE };
    } catch (error) {
      // 浏览器不支持指定采样率：退回默认采样率创建，停止后手动重采样到 16000Hz
      const ctx = new AudioContextCtor();
      return { ctx, needsResample: ctx.sampleRate !== TARGET_SAMPLE_RATE };
    }
  }

  function releaseStream() {
    if (!stream) return;
    stream.getTracks().forEach((track) => {
      try {
        track.stop();
      } catch (_) {
        /* 忽略停止失败 */
      }
    });
    stream = null;
  }

  // 断开并释放采集链路（不抛错，可重复调用）
  function releaseAudioGraph() {
    stopMeterLoop();
    if (processorNode) processorNode.onaudioprocess = null;
    try {
      if (sourceNode) sourceNode.disconnect();
    } catch (_) {
      /* 已断开 */
    }
    try {
      if (processorNode) processorNode.disconnect();
    } catch (_) {
      /* 已断开 */
    }
    try {
      if (analyserNode) analyserNode.disconnect();
    } catch (_) {
      /* 已断开 */
    }
    sourceNode = null;
    processorNode = null;
    analyserNode = null;
    analyserBuf = null;

    if (audioContext) {
      const ctx = audioContext;
      audioContext = null;
      if (ctx.state !== 'closed') ctx.close().catch(() => {});
    }
    releaseStream();
  }

  // ---------- 计时与实时音量条 ----------

  function stopMeterLoop() {
    if (meterRaf !== null) {
      cancelAnimationFrame(meterRaf);
      meterRaf = null;
    }
  }

  function startMeterLoop() {
    stopMeterLoop();
    const tick = () => {
      if (state !== 'recording') {
        meterRaf = null;
        return;
      }

      // 计时 mm:ss
      const elapsedMs = performance.now() - recordStartedAt;
      const seconds = Math.floor(elapsedMs / 1000);
      if (seconds !== lastShownSecond) {
        lastShownSecond = seconds;
        els.timer.textContent = formatClock(seconds);
      }

      // 实时音量：AnalyserNode 时域数据 → RMS → dB → 0..1
      if (analyserNode && analyserBuf) {
        analyserNode.getFloatTimeDomainData(analyserBuf);
        let sum = 0;
        for (let i = 0; i < analyserBuf.length; i += 1) {
          sum += analyserBuf[i] * analyserBuf[i];
        }
        const rms = Math.sqrt(sum / analyserBuf.length);
        const db = 20 * Math.log10(rms || 1e-8); // 约 -60dB ~ 0dB
        const level = Math.max(0, Math.min(1, (db + 55) / 55));
        // 上升快、回落慢，读数不抖
        meterLevel = Math.max(level, meterLevel * 0.86);
        els.volumeFill.style.transform = `scaleX(${meterLevel.toFixed(3)})`;
      }

      meterRaf = requestAnimationFrame(tick);
    };
    meterRaf = requestAnimationFrame(tick);
  }

  // ---------- 保存：FormData → POST /api/fragments ----------

  async function uploadFragment(recording) {
    const form = new FormData();
    form.append('audio', recording.blob, `fragment_${fileStamp(new Date())}.wav`);
    form.append('speaker', recording.speaker);
    form.append('perspective', recording.perspective);
    form.append('dialect', recording.dialect.code);
    // 第 8 轮：录音写入当前家庭自己的数据库（与 app.js 共用 localStorage 键）
    let familyId = 1;
    try {
      const stored = Number(window.localStorage.getItem('family-active-id'));
      if (Number.isFinite(stored) && stored >= 1) familyId = stored;
    } catch (_) {
      familyId = 1;
    }
    form.append('family_id', String(familyId));

    const response = await fetch(`${API_BASE}/api/fragments`, {
      method: 'POST',
      body: form,
      headers: { Accept: 'application/json' },
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch (_) {
      payload = null;
    }
    if (!response.ok) {
      const detail =
        payload && typeof payload.detail === 'string' ? payload.detail : `HTTP ${response.status}`;
      throw new Error(detail);
    }
    if (!payload || typeof payload.id !== 'number') {
      throw new Error('服务端返回格式异常');
    }
    return payload;
  }

  // 上传 lastRecording.blob，成功后（且「已记下」停留够 minHoldMs）进入第 3 步保存页
  function saveLastRecording(uploadId, minHoldMs) {
    const recording = lastRecording;
    if (!recording) return;
    const startedAt = performance.now();
    els.retrySaveBtn.hidden = true;

    uploadFragment(recording)
      .then((record) => {
        recording.record = record;
        if (typeof window !== 'undefined') window.lastSavedFragment = record;
        // 不管用户是否已退出覆盖层，都通知列表刷新（数据已真实入库）
        window.dispatchEvent(new CustomEvent('family:fragments-changed'));
        if (uploadId !== uploadSeq) return;

        console.log('[家声] 已保存到档案：', record);
        const remain = Math.max(0, minHoldMs - (performance.now() - startedAt));
        clearTimeout(doneTimer);
        doneTimer = window.setTimeout(() => {
          doneTimer = null;
          if (uploadId !== uploadSeq || state !== 'done') return;
          openSaveStep();
        }, remain);
      })
      .catch((error) => {
        if (uploadId !== uploadSeq) return;
        console.warn('[家声] 保存失败：', error);
        if (state !== 'done') return;
        showError(`这段话已录好，但保存失败：${(error && error.message) || '网络异常'}。请点「重试保存」。`);
        els.retrySaveBtn.hidden = false;
        announce('保存失败，请重试保存');
      });
  }

  // ---------- 界面状态 ----------

  function setState(next) {
    state = next;
    els.recordBtn.dataset.state = next;
    els.recordBtn.disabled = next === 'requesting' || next === 'done';
    els.recordBtn.setAttribute('aria-pressed', next === 'recording' ? 'true' : 'false');
    els.recordBtn.setAttribute('aria-label', next === 'recording' ? '停止录音' : '开始录音');
    // 计时与音量条只在录音中显示
    els.readout.hidden = next !== 'recording';
  }

  function resetElderIdle() {
    clearTimeout(doneTimer);
    doneTimer = null;
    clearError();
    els.retrySaveBtn.hidden = true;
    meterLevel = 0;
    lastShownSecond = 0;
    els.timer.textContent = '00:00';
    els.volumeFill.style.transform = 'scaleX(0)';
    els.recordBtnText.textContent = '开始';
    setState('idle');
  }

  function persistPreset(preset) {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          speaker: preset.speaker,
          perspective: preset.perspective,
          dialect: preset.dialect.code,
        })
      );
    } catch (_) {
      /* 隐私模式等场景下 localStorage 不可用，忽略即可 */
    }
  }

  function readStoredPreset() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (_) {
      return null;
    }
  }

  function currentFormPreset() {
    const checked = els.dialectInputs.find((input) => input.checked) || els.dialectInputs[0];
    return {
      speaker: els.speakerInput.value.trim(),
      perspective: els.perspectiveInput.value.trim(),
      dialect: { code: checked.value, label: checked.dataset.label },
    };
  }

  // 长辈模式 URL：?elder=1&speaker=...&perspective=...&dialect=xxx
  function buildElderUrl(preset) {
    const params = new URLSearchParams();
    params.set('elder', '1');
    if (preset.speaker) params.set('speaker', preset.speaker);
    if (preset.perspective) params.set('perspective', preset.perspective);
    params.set('dialect', preset.dialect.code);
    return `${window.location.pathname}?${params.toString()}`;
  }

  function openElderMode(dialect, fromUrl = false) {
    const preset = currentFormPreset();
    preset.dialect = { code: dialect.code, label: dialect.label };
    activePreset = preset;
    persistPreset(preset);

    els.elderDialectLabel.textContent = dialect.label;
    els.saveScreen.hidden = true;
    els.elderScreen.hidden = false;
    document.body.classList.add('is-locked', 'is-elder-mode');
    // 通知档案列表进入只读态（隐藏「编辑」入口；长辈端不能改口述者/视角/方言）
    window.dispatchEvent(new CustomEvent('family:elder-mode', { detail: { active: true } }));
    resetElderIdle();

    enteredFromUrl = fromUrl;
    const url = buildElderUrl(preset);
    if (fromUrl) {
      history.replaceState({ view: 'elder' }, '', url);
    } else {
      history.pushState({ view: 'elder' }, '', url);
    }

    console.log(
      `[家声] 进入长辈模式 · 方言：${dialect.label}（${dialect.code}） · 口述者：${preset.speaker || '（未填）'} · 视角：${preset.perspective || '（未填）'}`
    );
    requestAnimationFrame(() => els.recordBtn.focus({ preventScroll: true }));
  }

  function openSaveStep() {
    const record = lastRecording && lastRecording.record;
    if (!record) return;
    state = 'save';

    els.saveId.textContent = `#${String(record.id).padStart(3, '0')}`;
    els.saveDialect.textContent = DIALECT_LABELS[record.dialect] || lastRecording.dialect.label || record.dialect || '—';
    els.saveSpeaker.textContent = record.speaker || '—';
    els.saveSpeaker.title = record.speaker || '';
    els.savePerspective.textContent = record.perspective || '—';
    els.savePerspective.title = record.perspective || '';
    els.saveDuration.textContent = formatClock(Math.round(lastRecording.durationMs / 1000));
    els.saveSize.textContent = formatBytes(lastRecording.size);

    const audioUrl = `/${String(record.audio_path || '').replace(/^\/+/, '')}`;
    els.saveAudio.src = audioUrl;
    els.saveAudioName.textContent = audioUrl.split('/').pop();
    els.saveAudioName.title = audioUrl;

    els.elderScreen.hidden = true;
    els.saveScreen.hidden = false;
    document.body.classList.add('is-locked');
    requestAnimationFrame(() => els.saveAgainBtn.focus({ preventScroll: true }));
  }

  // 关闭长辈模式 / 保存页，回到档案主页面
  function closeOverlays(fromPopstate) {
    sessionId += 1; // 让仍在等待权限/启动的异步流程失效
    uploadSeq += 1; // 让仍在途的上传回调不再切界面
    capturing = false;
    clearTimeout(doneTimer);
    doneTimer = null;
    stopMeterLoop();
    releaseAudioGraph();
    chunks = [];
    capturedFrames = 0;

    els.retrySaveBtn.hidden = true;
    els.saveAudio.pause();
    els.saveAudio.removeAttribute('src');
    els.saveAudio.load();

    els.elderScreen.hidden = true;
    els.saveScreen.hidden = true;
    document.body.classList.remove('is-locked', 'is-elder-mode');
    window.dispatchEvent(new CustomEvent('family:elder-mode', { detail: { active: false } }));
    state = 'closed';

    if (!fromPopstate && history.state && history.state.view === 'elder') {
      if (enteredFromUrl) {
        // 直接带参数进入的长辈模式：清掉地址栏参数回到主页面
        history.replaceState(null, '', window.location.pathname);
      } else {
        history.back(); // 触发 popstate 后再走一次幂等清理
      }
    }
  }

  // ---------- 录音：开始 / 停止 ----------

  async function startRecording() {
    if (state !== 'idle') return;
    const session = ++sessionId;

    clearError();
    els.retrySaveBtn.hidden = true;
    setState('requesting'); // 权限弹窗 / 准备期间禁用按钮，防止连点
    els.recordBtnText.textContent = '准备中';

    try {
      if (!window.isSecureContext) throw new Error('INSECURE_CONTEXT');
      if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
        throw new Error('MIC_UNSUPPORTED');
      }

      // ① 获取麦克风流（首次在点击事件内请求权限）
      const mediaStream = await ensureStream();
      if (session !== sessionId || state !== 'requesting') {
        releaseAudioGraph();
        return;
      }

      // ② 创建 16kHz AudioContext（不支持则回退并在停止后重采样）
      const created = createRecordingContext();
      const ctx = created.ctx;
      audioContext = ctx;
      contextSampleRate = ctx.sampleRate;
      needsResample = created.needsResample;
      if (ctx.state === 'suspended') await ctx.resume();
      if (session !== sessionId || state !== 'requesting') {
        releaseAudioGraph();
        return;
      }

      // ③ 采集节点：ScriptProcessorNode(4096, 单声道输入, 单声道输出)
      sourceNode = ctx.createMediaStreamSource(mediaStream);
      processorNode = ctx.createScriptProcessor(SCRIPT_BUFFER_SIZE, 1, 1);
      chunks = [];
      capturedFrames = 0;
      processorNode.onaudioprocess = (event) => {
        if (!capturing) return;
        const input = event.inputBuffer.getChannelData(0); // 单声道 Float32 PCM
        const output = event.outputBuffer.getChannelData(0);
        output.fill(0); // 输出静音，避免把麦克风声音回放出来
        chunks.push(new Float32Array(input)); // 拷贝一份，避免底层缓冲复用
        capturedFrames += input.length;
      };

      // 实时音量条用 AnalyserNode 读取（PCM 采集仍由 ScriptProcessorNode 完成）
      analyserNode = ctx.createAnalyser();
      analyserNode.fftSize = 256;
      analyserNode.smoothingTimeConstant = 0.7;
      analyserBuf = new Float32Array(analyserNode.fftSize);

      sourceNode.connect(analyserNode);
      sourceNode.connect(processorNode);
      processorNode.connect(ctx.destination); // Chrome 需要连到 destination 才会触发 onaudioprocess

      capturing = true;
      meterLevel = 0;
      lastShownSecond = 0;
      els.timer.textContent = '00:00';
      els.volumeFill.style.transform = 'scaleX(0)';
      recordStartedAt = performance.now();

      setState('recording'); // 按钮变红 + 显示计时与音量条
      els.recordBtnText.textContent = '停止';
      startMeterLoop();
      announce('开始录音');
      console.log(
        `[家声] 开始录音 · AudioContext 采样率 ${ctx.sampleRate}Hz` +
          (needsResample ? '（将在停止后重采样到 16000Hz）' : '（原生 16kHz）')
      );
    } catch (error) {
      releaseAudioGraph();
      capturing = false;
      resetElderIdle();
      showError(describeMicError(error));
      requestAnimationFrame(() => els.recordBtn.focus({ preventScroll: true }));
    }
  }

  function stopRecording() {
    if (state !== 'recording') return;

    const elapsedMs = performance.now() - recordStartedAt;
    const sourceRate = contextSampleRate;
    const shouldResample = needsResample || sourceRate !== TARGET_SAMPLE_RATE;

    capturing = false;
    stopMeterLoop();
    releaseAudioGraph(); // 断开节点、关闭 AudioContext、释放麦克风

    const merged = mergeChunks(chunks, capturedFrames);
    chunks = [];
    capturedFrames = 0;

    if (merged.length === 0) {
      resetElderIdle();
      showError('没有录到声音，请再点一次按钮重试。');
      return;
    }

    // ④ Float32 PCM → （必要时）重采样到 16kHz → Int16 → WAV Blob
    const pcm16k = shouldResample ? resampleLinear(merged, sourceRate, TARGET_SAMPLE_RATE) : merged;
    const int16 = floatTo16BitPCM(pcm16k);
    const blob = encodeWav(int16, TARGET_SAMPLE_RATE);

    lastRecording = {
      blob,
      size: blob.size,
      type: blob.type,
      sampleRate: TARGET_SAMPLE_RATE,
      channels: 1,
      bitsPerSample: 16,
      frames: int16.length,
      durationMs: elapsedMs,
      speaker: activePreset.speaker,
      perspective: activePreset.perspective,
      dialect: { ...activePreset.dialect },
      createdAt: new Date().toISOString(),
      record: null,
    };

    // 挂到全局：控制台验收 console.log(blob.size, blob.type)
    window.blob = blob;
    window.lastRecording = lastRecording;

    console.log('[家声] 录音停止，WAV Blob 已生成');
    console.log(blob.size, blob.type); // 验收：非零字节数 + audio/wav

    // ⑤ 不要求文字确认：先显示「已记下」，同时自动 FormData 上传保存
    setState('done');
    els.recordBtnText.textContent = '已记下';
    announce('已记下，正在保存');
    saveLastRecording(++uploadSeq, DONE_HOLD_MS);
  }

  // ---------- 事件绑定 ----------

  // 上一级页面（家属预设）：填好口述者 / 视角 / 方言后进入长辈模式
  els.enterBtn.addEventListener('click', () => {
    const preset = currentFormPreset();
    openElderMode(preset.dialect);
  });

  // 家属预设输入框：回车等同点击「进入长辈模式」；修改即写入 localStorage 缓存
  [els.speakerInput, els.perspectiveInput].forEach((input) => {
    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      els.enterBtn.click();
    });
  });

  // 长辈模式：点一下开始，再点一下停止
  els.recordBtn.addEventListener('click', () => {
    if (state === 'idle') startRecording();
    else if (state === 'recording') stopRecording();
  });

  // 保存失败后手动重试（复用内存里的 lastRecording.blob）
  els.retrySaveBtn.addEventListener('click', () => {
    if (state !== 'done' || !lastRecording) return;
    clearError();
    saveLastRecording(++uploadSeq, 0);
  });

  // 第 3 步：再录一段（沿用同一预设，回到长辈模式待机）
  els.saveAgainBtn.addEventListener('click', () => {
    els.saveAudio.pause();
    els.saveAudio.removeAttribute('src');
    els.saveAudio.load();
    els.saveScreen.hidden = true;
    els.elderScreen.hidden = false;
    resetElderIdle();
    requestAnimationFrame(() => els.recordBtn.focus({ preventScroll: true }));
  });

  // 第 3 步：返回档案（列表已刷新，新记录带着播放器在表里）
  els.saveExitBtn.addEventListener('click', () => closeOverlays(false));

  // 浏览器返回键：退出长辈模式 / 保存页
  window.addEventListener('popstate', () => {
    if (!els.elderScreen.hidden || !els.saveScreen.hidden) closeOverlays(true);
  });

  // Esc：退出长辈模式（录音中或上传中按 Esc 会离开；已录内容若已上传仍会保留在档案里）
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (els.elderScreen.hidden && els.saveScreen.hidden) return;
    event.preventDefault();
    closeOverlays(false);
  });

  // 离开页面时兜底释放麦克风
  window.addEventListener('pagehide', () => releaseAudioGraph());

  // ---------- 初始化：URL 参数 > localStorage > 默认值 ----------
  function initFromContext() {
    const params = new URLSearchParams(window.location.search);
    const stored = readStoredPreset() || {};

    const speaker = params.get('speaker') || stored.speaker || '';
    const perspective = params.get('perspective') || stored.perspective || '';
    const dialectCode = params.get('dialect') || stored.dialect || 'mandarin';

    els.speakerInput.value = String(speaker).slice(0, 40);
    els.perspectiveInput.value = String(perspective).slice(0, 40);

    const matched = els.dialectInputs.find((input) => input.value === dialectCode);
    if (matched) matched.checked = true;

    // 带 ?elder=1 打开时直接进入长辈模式（例如从其他设备/页面的链接跳转过来）
    if (params.get('elder') === '1') {
      const checked = matched || els.dialectInputs[0];
      openElderMode(
        { code: checked.value, label: checked.dataset.label || DIALECT_LABELS[checked.value] || checked.value },
        true
      );
    }
  }

  initFromContext();
})();
