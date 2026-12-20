/* 家声 · 家族口述史 MVP —— 前端逻辑
 * 页面加载后请求 /api/fragments：
 *   - 成功：状态徽标显示「后端已运行」，并渲染碎片列表（数据为空时保留空表头 + 空状态说明）
 *   - 失败：状态徽标显示「后端未连接」，每 8 秒自动重试
 */
(() => {
  'use strict';

  // 通过 http://localhost:8000 访问时用同源相对路径；直接双击打开 html 时回退到本地后端。
  const API_BASE = window.location.protocol === 'file:' ? 'http://localhost:8000' : '';
  const API_URL = `${API_BASE}/api/fragments`;
  const SETTINGS_URL = `${API_BASE}/api/settings`;
  const SETTINGS_XFYUN_URL = `${API_BASE}/api/settings/xfyun`;
  const SETTINGS_LLM_URL = `${API_BASE}/api/settings/llm`;
  const GENERATE_URL = `${API_BASE}/api/generate`;
  const ILLUSTRATION_URL = `${API_BASE}/api/generate/illustration`;
  const FAMILIES_URL = `${API_BASE}/api/families`;
  const FAMILY_STORAGE_KEY = 'family-active-id';
  const RETRY_INTERVAL = 8000;
  const REQUEST_TIMEOUT = 5000;
  // 大模型生成可能较慢（后端默认超时 180s），前端等待上限给到 200s
  const GENERATE_TIMEOUT = 200000;
  // 有记录处于「讯飞听写中」时，每 2 秒刷新一次列表拿最终 transcript
  const TRANSCRIPT_POLL_INTERVAL = 2000;

  // 方言参数 → 展示名；未收录的值原样展示。
  const DIALECT_LABELS = {
    henanese: '河南话',
    mandarin: '普通话',
    sichuanese: '四川话',
    lmz: '四川话',
  };

  const els = {
    status: document.getElementById('status'),
    statusText: document.getElementById('status-text'),
    tbody: document.getElementById('fragments-body'),
    emptyState: document.getElementById('empty-state'),
    countBadge: document.getElementById('count-badge'),
    listNote: document.getElementById('list-note'),
    statTotal: document.getElementById('stat-total'),
    statTranscribed: document.getElementById('stat-transcribed'),
    statPending: document.getElementById('stat-pending'),
  };

  const editEls = {
    modal: document.getElementById('edit-modal'),
    backdrop: document.getElementById('edit-backdrop'),
    title: document.getElementById('edit-title'),
    form: document.getElementById('edit-form'),
    speaker: document.getElementById('edit-speaker'),
    perspective: document.getElementById('edit-perspective'),
    speakerCount: document.getElementById('edit-speaker-count'),
    perspectiveCount: document.getElementById('edit-perspective-count'),
    dialect: document.getElementById('edit-dialect'),
    message: document.getElementById('edit-message'),
    closeBtn: document.getElementById('edit-close-btn'),
    cancelBtn: document.getElementById('edit-cancel-btn'),
    saveBtn: document.getElementById('edit-save-btn'),
  };

  const settingsEls = {
    form: document.getElementById('settings-form'),
    appId: document.getElementById('xfyun-appid'),
    apiKey: document.getElementById('xfyun-apikey'),
    apiSecret: document.getElementById('xfyun-apisecret'),
    saveBtn: document.getElementById('settings-save-btn'),
    hint: document.getElementById('settings-hint'),
    state: document.getElementById('settings-state'),
    stateText: document.getElementById('settings-state-text'),
  };

  const llmSettingsEls = {
    form: document.getElementById('llm-settings-form'),
    baseUrl: document.getElementById('llm-base-url'),
    apiKey: document.getElementById('llm-api-key'),
    model: document.getElementById('llm-model'),
    saveBtn: document.getElementById('llm-settings-save-btn'),
    hint: document.getElementById('llm-settings-hint'),
    state: document.getElementById('llm-settings-state'),
    stateText: document.getElementById('llm-settings-state-text'),
  };

  const generateEls = {
    form: document.getElementById('generate-form'),
    perspective: document.getElementById('generate-perspective'),
    options: document.getElementById('perspective-options'),
    btn: document.getElementById('generate-btn'),
    badge: document.getElementById('generate-material-badge'),
    hint: document.getElementById('generate-hint'),
    error: document.getElementById('generate-error'),
    result: document.getElementById('generate-result'),
    meta: document.getElementById('generate-meta'),
    warning: document.getElementById('generate-warning'),
    narrative: document.getElementById('narrative-text'),
    inferenceList: document.getElementById('inference-list'),
  };

  // ---------- 第 7 轮：对比视角（同一口述者的一组原始碎片 → 两个 perspective 并排） ----------

  const compareSlots = {};
  ['a', 'b'].forEach((slot) => {
    compareSlots[slot] = {
      form: document.getElementById(`compare-form-${slot}`),
      perspective: document.getElementById(`compare-perspective-${slot}`),
      btn: document.getElementById(`compare-btn-${slot}`),
      error: document.getElementById(`compare-error-${slot}`),
      result: document.getElementById(`compare-result-${slot}`),
      placeholder: document.getElementById(`compare-placeholder-${slot}`),
      placeholderTitle: document.getElementById(`compare-placeholder-title-${slot}`),
      placeholderNote: document.getElementById(`compare-placeholder-note-${slot}`),
      tag: document.getElementById(`compare-tag-${slot}`),
      meta: document.getElementById(`compare-meta-${slot}`),
      warning: document.getElementById(`compare-warning-${slot}`),
      ruleDetails: document.getElementById(`compare-rule-details-${slot}`),
      rule: document.getElementById(`compare-rule-${slot}`),
      narrative: document.getElementById(`compare-narrative-${slot}`),
      inferences: document.getElementById(`compare-inferences-${slot}`),
    };
  });

  const compareEls = {
    speaker: document.getElementById('compare-speaker'),
    speakerOptions: document.getElementById('compare-speaker-options'),
    subjectName: document.getElementById('compare-subject-name'),
    badge: document.getElementById('compare-fragment-badge'),
    note: document.getElementById('compare-note'),
    rawList: document.getElementById('raw-drafts-list'),
    rawMeta: document.getElementById('raw-drafts-meta'),
    rawEmpty: document.getElementById('raw-drafts-empty'),
    slots: compareSlots,
  };

  // 第 8 轮：家庭（独立数据库）/ 手机绑定 / 文字温度 / 传记画面
  const familyEls = {
    select: document.getElementById('family-select'),
    newBtn: document.getElementById('family-new-btn'),
    phoneBtn: document.getElementById('phone-bind-btn'),
    phoneLabel: document.getElementById('phone-bind-label'),
    statFamily: document.getElementById('stat-family'),
    statDb: document.getElementById('stat-db'),
    cardName: document.getElementById('family-fact-name'),
    cardDb: document.getElementById('family-fact-db'),
    cardCount: document.getElementById('family-fact-count'),
    cardPhone: document.getElementById('family-fact-phone'),
    countBadge: document.getElementById('family-count-badge'),
    list: document.getElementById('family-list'),
    phoneAction: document.getElementById('family-phone-action'),
    createAction: document.getElementById('family-create-action'),
    note: document.getElementById('family-note'),
  };

  const familyDialog = {
    root: document.getElementById('family-dialog'),
    form: document.getElementById('family-form'),
    input: document.getElementById('family-name-input'),
    error: document.getElementById('family-dialog-error'),
    cancelBtn: document.getElementById('family-cancel-btn'),
    saveBtn: document.getElementById('family-save-btn'),
  };

  const phoneEls = {
    root: document.getElementById('phone-dialog'),
    desc: document.getElementById('phone-dialog-desc'),
    boundView: document.getElementById('phone-bound-view'),
    boundNumber: document.getElementById('phone-bound-number'),
    boundTime: document.getElementById('phone-bound-time'),
    form: document.getElementById('phone-form'),
    number: document.getElementById('phone-number'),
    sendBtn: document.getElementById('phone-send-btn'),
    codeField: document.getElementById('phone-code-field'),
    code: document.getElementById('phone-code'),
    devHint: document.getElementById('phone-dev-hint'),
    error: document.getElementById('phone-dialog-error'),
    unbindBtn: document.getElementById('phone-unbind-btn'),
    closeBtn: document.getElementById('phone-close-btn'),
    verifyBtn: document.getElementById('phone-verify-btn'),
  };

  const warmthEls = {
    range: document.getElementById('generate-warmth'),
    output: document.getElementById('generate-warmth-output'),
    desc: document.getElementById('generate-warmth-desc'),
    compareRange: document.getElementById('compare-warmth'),
    compareOutput: document.getElementById('compare-warmth-output'),
  };

  const illustrationEls = {
    btn: document.getElementById('illustration-btn'),
    error: document.getElementById('illustration-error'),
    placeholder: document.getElementById('illustration-placeholder'),
    figure: document.getElementById('illustration-figure'),
    img: document.getElementById('illustration-img'),
    caption: document.getElementById('illustration-caption'),
    download: document.getElementById('illustration-download'),
  };

  const WARMTH_BANDS = [
    [24, '清冷 · 档案体', '句子短、少形容词，像一份整理过的口述档案，情绪压在事实后面'],
    [44, '克制', '平静叙述，偶尔一处细节流露情绪，不铺陈、不感叹'],
    [64, '温润', '语气柔和，允许有节制的体贴与画面感，但不过分渲染'],
    [84, '温暖', '笔触带暖意，可写出人物之间的照拂与牵挂，用词更亲近'],
    [100, '炽热', '浓烈而深情，可充分写出岁月里的疼惜与敬意，但意象必须落在碎片已有的事实上'],
  ];

  let familiesCache = [];
  let activeFamilyId = 1;
  try {
    const stored = Number(window.localStorage.getItem(FAMILY_STORAGE_KEY));
    if (Number.isFinite(stored) && stored >= 1) activeFamilyId = stored;
  } catch (_) {
    activeFamilyId = 1;
  }
  let generateResultCache = null;
  let illustrationBusy = false;
  let familyBusy = false;
  let phoneSending = false;
  let phoneVerifying = false;
  let phoneCooldownTimer = null;

  let retryTimer = null;
  let transcriptPollTimer = null;
  let settingsSaving = false;
  let llmSettingsSaving = false;
  let generating = false;

  // 对比视角状态：两栏各自的生成中标记与最近一次结果、自动回填的传主姓名、原始底稿渲染签名
  const compareGenerating = { a: false, b: false };
  const compareResults = { a: null, b: null };
  let lastAutoSubject = '';
  let rawDraftsSignature = '';

  // 列表交互状态：展开的转写文本、最近一次列表数据、家属端编辑弹窗状态
  const expandedIds = new Set();
  let fragmentsCache = [];
  let editingId = null;
  let editingOriginal = null;
  let editSaving = false;
  let lastFocusedBeforeEdit = null;
  let listNoteTimer = null;

  function setStatus(state, text) {
    els.status.dataset.state = state;
    els.statusText.textContent = text;
  }

  function pad(number) {
    return String(number).padStart(2, '0');
  }

  function formatTime(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return (
      `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
      `${pad(date.getHours())}:${pad(date.getMinutes())}`
    );
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // 标签单元格：口述者 / 视角以胶囊标签展示，完整内容放在 title
  function tagCell(value, cellClass, tagClass) {
    const content = typeof value === 'string' ? value.trim() : '';
    const cell = el('td', cellClass);
    if (!content) {
      cell.classList.add('cell-empty');
      cell.textContent = '—';
      return cell;
    }
    const tag = el('span', tagClass, content);
    tag.title = content;
    cell.appendChild(tag);
    return cell;
  }

  // audio_path（如 uploads/audio/fragment_xxx.wav）→ 可播放地址 /uploads/audio/fragment_xxx.wav
  function audioUrlFor(path) {
    const raw = typeof path === 'string' ? path.trim() : '';
    if (!raw) return '';
    if (/^(https?:)?\/\//i.test(raw) || raw.startsWith('blob:') || raw.startsWith('data:')) return raw;
    return `${API_BASE}/${raw.replace(/^\/+/, '')}`;
  }

  // 录音回放单元格：原生 <audio controls> + 文件名小字
  function playbackCell(path) {
    const url = audioUrlFor(path);
    const cell = document.createElement('td');
    if (!url) {
      cell.className = 'cell-empty';
      cell.textContent = '—';
      return cell;
    }
    cell.className = 'cell-playback';
    const wrap = el('div', 'audio-cell');

    const audio = document.createElement('audio');
    audio.controls = true;
    audio.preload = 'none';
    audio.src = url; // 验收：<audio controls src="/uploads/audio/fragment_xxx.wav">
    audio.setAttribute('aria-label', '回放这段口述录音');
    wrap.appendChild(audio);

    const name = el('span', 'audio-name', url.split('/').pop());
    name.title = url;
    wrap.appendChild(name);

    cell.appendChild(wrap);
    return cell;
  }

  // 转写文本单元格：原样展示 transcript（保留讯飞原始结果，不润色/不改标点），可展开/收起
  function transcriptCell(fragment) {
    const rawTranscript = typeof fragment.transcript === 'string' ? fragment.transcript : '';
    const hasTranscript = rawTranscript.trim() !== '';
    const status = fragment.transcript_status || (hasTranscript ? 'done' : 'empty');
    const cell = document.createElement('td');

    // ① 有转写：原样展示 transcript（不 trim、不润色、不改标点），附带展开/收起按钮
    if (hasTranscript) {
      cell.className = 'cell-transcript';
      const wrap = el('div', 'transcript-wrap');
      const text = el('div', 'transcript-text', rawTranscript);
      text.title = rawTranscript;
      wrap.appendChild(text);

      const expanded = expandedIds.has(fragment.id);
      cell.classList.toggle('is-expanded', expanded);

      const toggle = el('button', 'transcript-toggle');
      toggle.type = 'button';
      toggle.dataset.fragmentId = String(fragment.id);
      toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
      toggle.setAttribute('aria-label', expanded ? '收起转写文本' : '展开转写文本');
      toggle.appendChild(el('span', 'transcript-toggle-label', expanded ? '收起' : '展开'));
      const caret = el('span', 'transcript-toggle-icon', '▾');
      caret.setAttribute('aria-hidden', 'true');
      toggle.appendChild(caret);
      wrap.appendChild(toggle);

      cell.appendChild(wrap);
      return cell;
    }

    if (status === 'processing') {
      cell.className = 'cell-transcript cell-transcript--pending';
      const wrap = el('div', 'transcript-state transcript-state--processing');
      const dot = el('span', 'transcript-dots');
      dot.setAttribute('aria-hidden', 'true');
      wrap.appendChild(dot);
      wrap.appendChild(el('span', 'transcript-state-text', '讯飞听写中…'));
      cell.appendChild(wrap);
      return cell;
    }

    if (status === 'error') {
      const info = fragment.transcript_error || {};
      cell.className = 'cell-transcript';
      const wrap = el('div', 'transcript-state transcript-state--error');
      wrap.appendChild(el('div', 'transcript-state-title', '转写失败'));
      const detailText = [info.code || 'ERROR', info.message].filter(Boolean).join(' · ');
      const detail = el('div', 'transcript-error-detail', detailText || '讯飞听写返回错误');
      detail.title = detailText;
      wrap.appendChild(detail);
      cell.appendChild(wrap);
      return cell;
    }

    if (status === 'skipped') {
      cell.className = 'cell-transcript cell-transcript--pending';
      cell.appendChild(el('div', 'transcript-state transcript-state--skipped', '未配置讯飞听写，转写已跳过'));
      return cell;
    }

    if (status === 'empty') {
      cell.className = 'cell-transcript cell-transcript--pending';
      cell.appendChild(el('div', 'transcript-state transcript-state--empty', '未识别到语音（空结果）'));
      return cell;
    }

    cell.className = 'cell-transcript cell-empty';
    cell.textContent = '—';
    return cell;
  }

  // 操作单元格：家属端「编辑」入口（长辈模式下由 body.is-elder-mode 隐藏且点击无效）
  function actionCell(fragment) {
    const cell = el('td', 'cell-actions');
    const button = el('button', 'edit-btn', '编辑');
    button.type = 'button';
    button.dataset.fragmentId = String(fragment.id);
    const idText = `#${String(fragment.id ?? '').padStart(3, '0')}`;
    button.setAttribute('aria-label', `编辑碎片 ${idText} 的口述者、视角、方言`);
    button.title = `编辑 ${idText} 的口述者 / 视角 / 方言（不改动转写文本）`;
    cell.appendChild(button);
    return cell;
  }

  function renderFragments(fragments) {
    const list = Array.isArray(fragments) ? fragments : [];
    fragmentsCache = list.slice();

    els.tbody.replaceChildren();
    list.forEach((fragment) => {
      const row = document.createElement('tr');
      row.dataset.fragmentId = String(fragment.id);

      row.appendChild(el('td', 'cell-id', `#${String(fragment.id ?? '').padStart(3, '0')}`));
      row.appendChild(playbackCell(fragment.audio_path));
      row.appendChild(transcriptCell(fragment));
      row.appendChild(tagCell(fragment.speaker, 'cell-speaker', 'tag tag--speaker'));
      row.appendChild(tagCell(fragment.perspective, 'cell-perspective', 'tag tag--perspective'));

      const dialectCell = el('td', 'cell-dialect');
      const dialect = typeof fragment.dialect === 'string' ? fragment.dialect.trim() : '';
      if (dialect) {
        const label = DIALECT_LABELS[dialect] || dialect;
        const tag = el('span', 'tag tag--accent', label);
        tag.title = dialect;
        dialectCell.appendChild(tag);
      } else {
        dialectCell.classList.add('cell-empty');
        dialectCell.textContent = '—';
      }
      row.appendChild(dialectCell);

      const timeCell = el('td', 'cell-time', formatTime(fragment.created_at));
      if (!fragment.created_at) timeCell.classList.add('cell-empty');
      row.appendChild(timeCell);

      row.appendChild(actionCell(fragment));

      els.tbody.appendChild(row);
    });

    // 统计：已转写 = transcript 非空的记录数
    const transcribed = list.filter(
      (fragment) => typeof fragment.transcript === 'string' && fragment.transcript.trim() !== ''
    ).length;

    els.statTotal.textContent = String(list.length);
    els.statTranscribed.textContent = String(transcribed);
    els.statPending.textContent = String(list.length - transcribed);
    els.countBadge.textContent = `${list.length} 条`;

    // 空表时：保留表头（tbody 为空），在表格下方展示空状态说明
    els.emptyState.hidden = list.length > 0;

    // 还有「讯飞听写中」的记录就继续轮询，直到全部出结果
    scheduleTranscriptPoll(list);
    // 同步「生成叙事」的视角候选、默认视角与可用素材数量
    syncGenerateContext();
    // 同步「对比视角」的口述者候选、共享原始底稿与徽标
    syncCompareContext();
  }

  function scheduleTranscriptPoll(list) {
    const hasProcessing = (Array.isArray(list) ? list : []).some(
      (fragment) => fragment.transcript_status === 'processing'
    );
    if (hasProcessing) {
      if (transcriptPollTimer === null) {
        transcriptPollTimer = window.setTimeout(() => {
          transcriptPollTimer = null;
          loadFragments();
        }, TRANSCRIPT_POLL_INTERVAL);
      }
      return;
    }
    if (transcriptPollTimer !== null) {
      window.clearTimeout(transcriptPollTimer);
      transcriptPollTimer = null;
    }
  }

  function familyQuery() {
    return `family_id=${encodeURIComponent(String(activeFamilyId))}`;
  }

  function activeFamily() {
    return familiesCache.find((item) => Number(item.id) === Number(activeFamilyId)) || null;
  }

  async function loadFragments() {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT);

    try {
      const response = await fetch(`${API_URL}?${familyQuery()}`, {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);

      const data = await response.json();
      if (!Array.isArray(data)) throw new Error('Unexpected response shape');

      renderFragments(data);
      setStatus('online', '后端已运行');
      stopRetry();
    } catch (error) {
      renderFragments([]);
      setStatus('offline', '后端未连接');
      scheduleRetry();
    } finally {
      window.clearTimeout(timer);
    }
  }

  function scheduleRetry() {
    if (retryTimer !== null) return;
    retryTimer = window.setTimeout(() => {
      retryTimer = null;
      loadFragments();
    }, RETRY_INTERVAL);
  }

  function stopRetry() {
    if (retryTimer !== null) {
      window.clearTimeout(retryTimer);
      retryTimer = null;
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') loadFragments();
  });

  // 录音保存成功（recorder.js 发出）后立即刷新列表，新记录带着播放器出现在表里
  window.addEventListener('family:fragments-changed', loadFragments);

  // ---------- 本地配置：讯飞听写凭据（只回显掩码，明文只提交给后端） ----------

  const SETTING_SOURCE_LABELS = {
    database: '本地数据库',
    env: '环境变量 / .env',
    mixed: '数据库 + 环境变量',
  };

  function setSettingsState(tone, text) {
    settingsEls.state.dataset.state = tone;
    settingsEls.stateText.textContent = text;
  }

  function renderSettings(xfyun) {
    const data = xfyun || {};
    settingsEls.appId.value = data.app_id || '';
    settingsEls.apiKey.value = '';
    settingsEls.apiSecret.value = '';

    settingsEls.apiKey.placeholder = data.api_key_set
      ? `已保存：${data.api_key_masked || '••••••••'}（留空保持不变）`
      : '粘贴 APIKey';
    settingsEls.apiSecret.placeholder = data.api_secret_set
      ? `已保存：${data.api_secret_masked || '••••••••'}（留空保持不变）`
      : '粘贴 APISecret';

    if (data.configured) {
      const source = SETTING_SOURCE_LABELS[data.source] || data.source || '本地';
      setSettingsState('ok', `已配置 · 来源：${source}`);
    } else {
      setSettingsState('warn', '未配置 · 录音保存后跳过转写');
    }
  }

  // ---------- 本地配置：大语言模型（OpenAI 兼容，api_key 只回显掩码） ----------

  function setLlmSettingsState(tone, text) {
    if (!llmSettingsEls.state) return;
    llmSettingsEls.state.dataset.state = tone;
    llmSettingsEls.stateText.textContent = text;
  }

  function renderLlmSettings(llm) {
    if (!llmSettingsEls.form) return;
    const data = llm || {};
    llmSettingsEls.baseUrl.value = data.base_url || '';
    llmSettingsEls.model.value = data.model || '';
    llmSettingsEls.apiKey.value = '';

    llmSettingsEls.apiKey.placeholder = data.api_key_set
      ? `已保存：${data.api_key_masked || '••••••••'}（留空保持不变）`
      : '粘贴 API Key（本地模型可留空）';

    if (data.configured) {
      const source = SETTING_SOURCE_LABELS[data.source] || data.source || '本地';
      setLlmSettingsState('ok', `已配置 · 来源：${source}`);
      if (generateEls.hint && !generating && generateEls.error && generateEls.error.hidden) {
        // 仅在还没有生成结果时给出配置提示，避免覆盖生成状态文案
        if (generateEls.result && generateEls.result.hidden) {
          generateEls.hint.textContent =
            '后端取出该视角下所有 transcript 非空的碎片，按收录时间拼接为素材，调用已配置的大语言模型生成；返回的「叙事正文」与「推断与补充」分两块展示，不合并。';
        }
      }
    } else {
      setLlmSettingsState('warn', '未配置 · 无法生成叙事');
    }
  }

  async function loadSettings() {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT);
    try {
      const response = await fetch(SETTINGS_URL, {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      renderSettings(data.xfyun);
      renderLlmSettings(data.llm);
    } catch (error) {
      setSettingsState('error', '配置读取失败（后端未连接？）');
      setLlmSettingsState('error', '配置读取失败（后端未连接？）');
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function saveLlmSettings(event) {
    event.preventDefault();
    if (llmSettingsSaving) return;

    const payload = {};
    const baseUrl = llmSettingsEls.baseUrl.value.trim();
    const apiKey = llmSettingsEls.apiKey.value.trim();
    const model = llmSettingsEls.model.value.trim();
    if (!baseUrl && !apiKey && !model) {
      llmSettingsEls.hint.textContent = '请至少填写一项（base_url / api_key / model）。';
      return;
    }
    if (baseUrl) payload.base_url = baseUrl;
    if (apiKey) payload.api_key = apiKey;
    if (model) payload.model = model;

    llmSettingsSaving = true;
    llmSettingsEls.saveBtn.disabled = true;
    llmSettingsEls.saveBtn.textContent = '保存中…';
    llmSettingsEls.hint.textContent = '正在写入本地配置…';

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT * 2);
    try {
      const response = await fetch(SETTINGS_LLM_URL, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) {
        throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      }
      renderLlmSettings(data && data.llm);
      llmSettingsEls.hint.textContent =
        data && data.llm && data.llm.configured
          ? '已保存到本地，可点击「生成传记」。'
          : '已保存，但 base_url / model 还不完整，补齐后才能生成叙事。';
    } catch (error) {
      const message = error && error.name === 'AbortError' ? '请求超时' : (error && error.message) || '网络异常';
      llmSettingsEls.hint.textContent = `保存失败：${message}`;
    } finally {
      window.clearTimeout(timer);
      llmSettingsSaving = false;
      llmSettingsEls.saveBtn.disabled = false;
      llmSettingsEls.saveBtn.textContent = '保存到本地';
    }
  }

  if (llmSettingsEls.form) llmSettingsEls.form.addEventListener('submit', saveLlmSettings);

  async function saveSettings(event) {
    event.preventDefault();
    if (settingsSaving) return;

    const payload = {};
    const appId = settingsEls.appId.value.trim();
    const apiKey = settingsEls.apiKey.value.trim();
    const apiSecret = settingsEls.apiSecret.value.trim();
    if (!appId && !apiKey && !apiSecret) {
      settingsEls.hint.textContent = '请至少填写一项（APPID / APIKey / APISecret）。';
      return;
    }
    if (appId) payload.app_id = appId;
    if (apiKey) payload.api_key = apiKey;
    if (apiSecret) payload.api_secret = apiSecret;

    settingsSaving = true;
    settingsEls.saveBtn.disabled = true;
    settingsEls.saveBtn.textContent = '保存中…';
    settingsEls.hint.textContent = '正在写入本地配置…';

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT * 2);
    try {
      const response = await fetch(SETTINGS_XFYUN_URL, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) {
        const detail = data && typeof data.detail === 'string' ? data.detail : `HTTP ${response.status}`;
        throw new Error(detail);
      }
      renderSettings(data && data.xfyun);
      settingsEls.hint.textContent =
        data && data.xfyun && data.xfyun.configured
          ? '已保存到本地，之后保存的录音会自动转写。'
          : '已保存，但三项还不完整，补齐后才会开始转写。';
    } catch (error) {
      const message = error && error.name === 'AbortError' ? '请求超时' : (error && error.message) || '网络异常';
      settingsEls.hint.textContent = `保存失败：${message}`;
    } finally {
      window.clearTimeout(timer);
      settingsSaving = false;
      settingsEls.saveBtn.disabled = false;
      settingsEls.saveBtn.textContent = '保存到本地';
    }
  }

  if (settingsEls.form) settingsEls.form.addEventListener('submit', saveSettings);
  loadSettings();

  // ---------- 列表交互：展开 / 收起转写文本 ----------

  function toggleTranscript(fragmentId) {
    const button = els.tbody.querySelector(`.transcript-toggle[data-fragment-id="${fragmentId}"]`);
    if (!button) return;
    const cell = button.closest('.cell-transcript');
    if (!cell) return;
    const willExpand = !expandedIds.has(fragmentId);
    if (willExpand) expandedIds.add(fragmentId);
    else expandedIds.delete(fragmentId);
    cell.classList.toggle('is-expanded', willExpand);
    button.setAttribute('aria-expanded', willExpand ? 'true' : 'false');
    button.setAttribute('aria-label', willExpand ? '收起转写文本' : '展开转写文本');
    const label = button.querySelector('.transcript-toggle-label');
    if (label) label.textContent = willExpand ? '收起' : '展开';
  }

  function showListNote(text) {
    if (!els.listNote) return;
    if (listNoteTimer !== null) {
      window.clearTimeout(listNoteTimer);
      listNoteTimer = null;
    }
    els.listNote.textContent = text;
    els.listNote.hidden = false;
    listNoteTimer = window.setTimeout(() => {
      listNoteTimer = null;
      els.listNote.textContent = '';
      els.listNote.hidden = true;
    }, 4500);
  }

  // ---------- 家属端编辑：speaker / perspective / dialect（绝不提交 transcript） ----------

  function isElderMode() {
    return document.body.classList.contains('is-elder-mode');
  }

  function setEditMessage(text) {
    if (!editEls.message) return;
    editEls.message.textContent = text || '';
    editEls.message.hidden = !text;
  }

  function syncEditCounts() {
    if (editEls.speakerCount) editEls.speakerCount.textContent = String(editEls.speaker.value.length);
    if (editEls.perspectiveCount) editEls.perspectiveCount.textContent = String(editEls.perspective.value.length);
  }

  function setDialectSelectValue(rawDialect) {
    const select = editEls.dialect;
    if (!select) return;
    select.querySelectorAll('option[data-temp="1"]').forEach((option) => option.remove());
    const normalized = rawDialect === 'lmz' ? 'sichuanese' : rawDialect || 'mandarin';
    const known = Array.from(select.options).some((option) => option.value === normalized);
    if (!known) {
      const option = document.createElement('option');
      option.value = normalized;
      option.textContent = `${DIALECT_LABELS[normalized] || rawDialect}（${rawDialect}）`;
      option.dataset.temp = '1';
      select.appendChild(option);
    }
    select.value = normalized;
  }

  function openEditDialog(fragmentId) {
    if (isElderMode() || editSaving) return;
    const fragment = fragmentsCache.find((item) => item.id === fragmentId);
    if (!fragment) return;

    editingId = fragmentId;
    editingOriginal = {
      speaker: typeof fragment.speaker === 'string' ? fragment.speaker : '',
      perspective: typeof fragment.perspective === 'string' ? fragment.perspective : '',
      dialect: typeof fragment.dialect === 'string' ? fragment.dialect : '',
    };
    lastFocusedBeforeEdit = document.activeElement;

    if (editEls.title) editEls.title.textContent = `修改碎片 #${String(fragmentId).padStart(3, '0')}`;
    editEls.speaker.value = editingOriginal.speaker;
    editEls.perspective.value = editingOriginal.perspective;
    setDialectSelectValue(editingOriginal.dialect);
    syncEditCounts();
    setEditMessage('');
    editEls.saveBtn.disabled = false;
    editEls.saveBtn.textContent = '保存修改';
    editEls.modal.hidden = false;
    requestAnimationFrame(() => editEls.speaker.focus({ preventScroll: true }));
  }

  function closeEditDialog(force = false) {
    if (!editEls.modal || editEls.modal.hidden) return;
    if (editSaving && !force) return;
    const returnId = editingId;
    editEls.modal.hidden = true;
    editingId = null;
    editingOriginal = null;
    setEditMessage('');
    if (returnId !== null && !isElderMode()) {
      const button = els.tbody.querySelector(`.edit-btn[data-fragment-id="${returnId}"]`);
      if (button) {
        button.focus({ preventScroll: true });
        return;
      }
    }
    if (lastFocusedBeforeEdit && document.contains(lastFocusedBeforeEdit)) {
      lastFocusedBeforeEdit.focus({ preventScroll: true });
    }
    lastFocusedBeforeEdit = null;
  }

  function pickErrorDetail(data, fallback) {
    if (data && typeof data.detail === 'string') return data.detail;
    if (data && Array.isArray(data.detail)) {
      const text = data.detail
        .map((item) => (item && typeof item.msg === 'string' ? item.msg : ''))
        .filter(Boolean)
        .join('；');
      if (text) return text;
    }
    return fallback;
  }

  async function submitEdit(event) {
    event.preventDefault();
    if (editingId === null || editSaving) return;

    const speaker = editEls.speaker.value.trim();
    const perspective = editEls.perspective.value.trim();
    const dialect = editEls.dialect.value;
    if (speaker.length > 40 || perspective.length > 40) {
      setEditMessage('口述者 / 视角最多 40 个字符。');
      return;
    }

    const original = editingOriginal || {};
    const originalDialect = original.dialect === 'lmz' ? 'sichuanese' : original.dialect || 'mandarin';
    if (
      speaker === (original.speaker || '').trim() &&
      perspective === (original.perspective || '').trim() &&
      dialect === originalDialect
    ) {
      closeEditDialog(true);
      showListNote('没有改动，未提交保存。');
      return;
    }

    const targetId = editingId;
    editSaving = true;
    setEditMessage('');
    editEls.saveBtn.disabled = true;
    editEls.saveBtn.textContent = '保存中…';
    editEls.cancelBtn.disabled = true;
    editEls.closeBtn.disabled = true;

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT);
    let saved = false;
    try {
      const response = await fetch(`${API_URL}/${targetId}?${familyQuery()}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        // 只提交三个可编辑字段；transcript 不在请求体里
        body: JSON.stringify({ speaker, perspective, dialect }),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      saved = true;
    } catch (error) {
      const message = error && error.name === 'AbortError' ? '请求超时' : (error && error.message) || '网络异常';
      setEditMessage(`保存失败：${message}`);
    } finally {
      window.clearTimeout(timer);
      editSaving = false;
      editEls.saveBtn.disabled = false;
      editEls.saveBtn.textContent = '保存修改';
      editEls.cancelBtn.disabled = false;
      editEls.closeBtn.disabled = false;
    }

    if (saved) {
      closeEditDialog(true);
      showListNote(`已保存 #${String(targetId).padStart(3, '0')} 的口述者 / 视角 / 方言；转写文本保持原样。`);
      loadFragments();
    }
  }

  if (els.tbody) {
    els.tbody.addEventListener('click', (event) => {
      if (!(event.target instanceof Element)) return;
      const toggle = event.target.closest('.transcript-toggle');
      if (toggle) {
        const id = Number(toggle.dataset.fragmentId);
        if (Number.isFinite(id)) toggleTranscript(id);
        return;
      }
      const editButton = event.target.closest('.edit-btn');
      if (editButton) {
        if (isElderMode()) return;
        const id = Number(editButton.dataset.fragmentId);
        if (Number.isFinite(id)) openEditDialog(id);
      }
    });
  }

  if (editEls.form) editEls.form.addEventListener('submit', submitEdit);
  if (editEls.closeBtn) editEls.closeBtn.addEventListener('click', () => closeEditDialog());
  if (editEls.cancelBtn) editEls.cancelBtn.addEventListener('click', () => closeEditDialog());
  if (editEls.backdrop) editEls.backdrop.addEventListener('click', () => closeEditDialog());
  if (editEls.speaker) editEls.speaker.addEventListener('input', syncEditCounts);
  if (editEls.perspective) editEls.perspective.addEventListener('input', syncEditCounts);

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && editEls.modal && !editEls.modal.hidden) {
      event.preventDefault();
      closeEditDialog();
      return;
    }
    if (event.key !== 'Tab' || !editEls.modal || editEls.modal.hidden) return;
    const focusables = Array.from(editEls.modal.querySelectorAll('button, input, select')).filter(
      (node) => !node.disabled && node.offsetParent !== null
    );
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });

  // 进入长辈模式（只读）时立刻关闭编辑面板，避免残留弹窗
  window.addEventListener('family:elder-mode', (event) => {
    if (event.detail && event.detail.active) closeEditDialog(true);
  });

  // ---------- 第 6 轮：生成叙事（POST /api/generate → 叙事正文 / 推断与补充分两块展示） ----------

  function transcriptOf(fragment) {
    return typeof fragment.transcript === 'string' ? fragment.transcript : '';
  }

  // 与后端一致的素材口径：perspective 精确匹配（去首尾空格）且 transcript 非空
  function availableFragmentsFor(perspective) {
    const target = (perspective || '').trim();
    if (!target) return [];
    return fragmentsCache.filter(
      (fragment) =>
        (typeof fragment.perspective === 'string' ? fragment.perspective.trim() : '') === target &&
        transcriptOf(fragment).trim() !== ''
    );
  }

  function renderPerspectiveOptions() {
    if (!generateEls.options) return;
    const seen = new Set();
    const values = [];
    fragmentsCache.forEach((fragment) => {
      const value = typeof fragment.perspective === 'string' ? fragment.perspective.trim() : '';
      if (!value || seen.has(value)) return;
      seen.add(value);
      values.push(value);
    });
    generateEls.options.replaceChildren();
    values.forEach((value) => {
      const option = document.createElement('option');
      option.value = value;
      generateEls.options.appendChild(option);
    });
  }

  function updateGenerateBadge() {
    if (!generateEls.badge) return;
    const perspective = generateEls.perspective ? generateEls.perspective.value.trim() : '';
    const count = availableFragmentsFor(perspective).length;
    generateEls.badge.textContent = perspective ? `素材 ${count} 条` : '素材 0 条';
  }

  function syncGenerateContext() {
    if (!generateEls.form) return;
    renderPerspectiveOptions();
    // 视角输入框为空时：优先取「01 / 一键录音」里预设的视角，其次取列表里第一条已转写的碎片视角
    if (generateEls.perspective && !generateEls.perspective.value.trim()) {
      const preset = document.getElementById('preset-perspective');
      const presetValue = preset && typeof preset.value === 'string' ? preset.value.trim() : '';
      if (presetValue) {
        generateEls.perspective.value = presetValue;
      } else {
        const first = fragmentsCache.find(
          (fragment) =>
            (typeof fragment.perspective === 'string' && fragment.perspective.trim() !== '') &&
            transcriptOf(fragment).trim() !== ''
        );
        if (first) generateEls.perspective.value = first.perspective.trim();
      }
    }
    updateGenerateBadge();
  }

  function showGenerateError(text) {
    if (!generateEls.error) return;
    generateEls.error.textContent = text || '';
    generateEls.error.hidden = !text;
  }

  function renderGenerateResult(data) {
    const result = data || {};
    if (!generateEls.result) return;

    const ids = Array.isArray(result.fragment_ids) ? result.fragment_ids : [];
    const idText = ids.map((id) => `#${String(id).padStart(3, '0')}`).join(' ');
    const elapsedSeconds = Number.isFinite(result.elapsed_ms) ? (result.elapsed_ms / 1000).toFixed(1) : null;
    const metaParts = [
      `视角：${result.perspective || '—'}`,
      `素材 ${result.fragment_count || ids.length} 条${idText ? `（${idText}）` : ''}`,
      result.warmth !== undefined && result.warmth !== null
        ? `文字温度 ${result.warmth}${result.warmth_label ? `（${result.warmth_label}）` : ''}`
        : null,
      `模型：${result.model || '—'}`,
      result.endpoint ? `接口：${result.endpoint}` : null,
      elapsedSeconds ? `耗时 ${elapsedSeconds}s` : null,
    ].filter(Boolean);
    if (generateEls.meta) generateEls.meta.textContent = metaParts.join(' · ');
    generateResultCache = result;
    resetIllustration();

    const warnings = Array.isArray(result.warnings) ? result.warnings.filter(Boolean) : [];
    if (generateEls.warning) {
      generateEls.warning.textContent = warnings.length ? `格式提示：${warnings.join('；')}` : '';
      generateEls.warning.hidden = warnings.length === 0;
    }

    // 块 1：叙事正文（原样展示，不改写、不合并）
    if (generateEls.narrative) {
      const narrative = typeof result.narrative === 'string' ? result.narrative : '';
      generateEls.narrative.textContent = narrative || '（模型未返回叙事正文）';
    }

    // 块 2：推断与补充（逐条列出，保留模型原始标注）
    if (generateEls.inferenceList) {
      generateEls.inferenceList.replaceChildren();
      const items = Array.isArray(result.inferences) ? result.inferences.filter(Boolean) : [];
      if (items.length === 0) {
        const li = document.createElement('li');
        li.className = 'inference-empty';
        li.textContent = '（模型未返回推断与补充）';
        generateEls.inferenceList.appendChild(li);
      } else {
        items.forEach((item) => {
          const li = document.createElement('li');
          li.textContent = String(item);
          generateEls.inferenceList.appendChild(li);
        });
      }
    }

    generateEls.result.hidden = false;
  }

  async function submitGenerate(event) {
    event.preventDefault();
    if (!generateEls.form || generating) return;

    const perspective = generateEls.perspective.value.trim();
    if (!perspective) {
      showGenerateError('请先填写视角（如「外孙讲外婆」）。');
      generateEls.perspective.focus();
      return;
    }

    showGenerateError('');
    generating = true;
    generateEls.btn.disabled = true;
    generateEls.btn.textContent = '生成中…';
    generateEls.hint.textContent = '正在把该视角的碎片交给大语言模型，通常需要十几秒到一分钟，请稍候…';
    updateGenerateBadge();

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), GENERATE_TIMEOUT);
    let succeeded = false;
    try {
      const response = await fetch(GENERATE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({
          perspective,
          family_id: activeFamilyId,
          warmth: currentWarmth(),
          ...(illustrationSubjectName() ? { subject_name: illustrationSubjectName() } : {}),
        }),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      renderGenerateResult(data);
      generateEls.hint.textContent =
        '生成完成：上方「叙事正文」与「推断与补充」分两块展示，推断部分可逐条判断保留或删除。';
      succeeded = true;
    } catch (error) {
      const message =
        error && error.name === 'AbortError'
          ? '请求超时（大模型响应过慢，请稍后重试）'
          : (error && error.message) || '网络异常';
      showGenerateError(`生成失败：${message}`);
    } finally {
      window.clearTimeout(timer);
      generating = false;
      generateEls.btn.disabled = false;
      generateEls.btn.textContent = '生成传记';
      updateGenerateBadge();
      if (!succeeded && generateEls.hint) {
        generateEls.hint.textContent = '本次未生成内容，之前的结果（如有）保持不变。';
      }
    }
  }

  if (generateEls.form) generateEls.form.addEventListener('submit', submitGenerate);
  if (generateEls.perspective) {
    generateEls.perspective.addEventListener('input', updateGenerateBadge);
  }

  // ---------- 第 7 轮：对比视角（同一组原始碎片 × 两个 perspective 并排） ----------

  // 与后端 speaker 聚合口径一致：speaker 精确匹配且 transcript 非空；按 created_at 升序、id 升序
  function sharedFragmentsForSpeaker(speaker) {
    const target = (speaker || '').trim();
    if (!target) return [];
    return fragmentsCache
      .filter(
        (fragment) =>
          (typeof fragment.speaker === 'string' ? fragment.speaker.trim() : '') === target &&
          transcriptOf(fragment).trim() !== ''
      )
      .slice()
      .sort((left, right) => {
        const leftTime = String(left.created_at || '');
        const rightTime = String(right.created_at || '');
        if (leftTime !== rightTime) return leftTime < rightTime ? -1 : 1;
        return Number(left.id) - Number(right.id);
      });
  }

  // 从口述者标签里取姓名（去掉「测试·」前缀与括号注释）：如「张翠花（外婆）」→「张翠花」
  function deriveSubjectName(speaker) {
    const cleaned = String(speaker || '')
      .trim()
      .replace(/^测试[·.、\-\s]+/, '');
    const cut = cleaned.split(/[（(·•\/\s]/)[0] || '';
    return cut.trim().slice(0, 40);
  }

  function renderCompareSpeakerOptions() {
    if (!compareEls.speakerOptions) return;
    const counts = new Map();
    fragmentsCache.forEach((fragment) => {
      const name = typeof fragment.speaker === 'string' ? fragment.speaker.trim() : '';
      if (!name || transcriptOf(fragment).trim() === '') return;
      counts.set(name, (counts.get(name) || 0) + 1);
    });
    const names = Array.from(counts.keys()).sort((a, b) => {
      const diff = (counts.get(b) || 0) - (counts.get(a) || 0);
      return diff !== 0 ? diff : a.localeCompare(b, 'zh-Hans-CN');
    });
    compareEls.speakerOptions.replaceChildren();
    names.forEach((name) => {
      const option = document.createElement('option');
      option.value = name;
      compareEls.speakerOptions.appendChild(option);
    });
  }

  function defaultCompareSpeaker() {
    const counts = new Map();
    fragmentsCache.forEach((fragment) => {
      const name = typeof fragment.speaker === 'string' ? fragment.speaker.trim() : '';
      if (!name || transcriptOf(fragment).trim() === '') return;
      counts.set(name, (counts.get(name) || 0) + 1);
    });
    let best = '';
    let bestCount = -1;
    counts.forEach((count, name) => {
      if (count > bestCount) {
        best = name;
        bestCount = count;
      }
    });
    return best;
  }

  function compareNoteText(speaker) {
    const target = (speaker || '').trim();
    const generic =
      '两段叙事共用同一组原始碎片（该口述者名下 transcript 非空的碎片，按收录时间升序），只更换 perspective 与视角约束。心理阐释或推断不同也不做调和，并列呈现；下方始终保留原始底稿（音频 + 原始转写）供对照。';
    if (!target) return generic;
    const count = sharedFragmentsForSpeaker(target).length;
    const subject = compareEls.subjectName ? compareEls.subjectName.value.trim() : '';
    return `当前口述者：${target}${subject ? `（传主：${subject}）` : ''} · ${count} 条已转写碎片。两段叙事共用这同一组原始碎片，只更换 perspective 与视角约束；心理阐释或推断不同也不做调和，并列呈现。下方保留原始底稿（音频 + 原始转写）供对照。`;
  }

  function syncCompareContext() {
    if (!compareEls.speaker) return;
    renderCompareSpeakerOptions();
    if (!compareEls.speaker.value.trim()) {
      const fallback = defaultCompareSpeaker();
      if (fallback) compareEls.speaker.value = fallback;
    }
    if (compareEls.subjectName && !compareEls.subjectName.value.trim() && compareEls.speaker.value.trim()) {
      const derived = deriveSubjectName(compareEls.speaker.value.trim());
      compareEls.subjectName.value = derived;
      lastAutoSubject = derived;
    }
    if (compareEls.note) compareEls.note.textContent = compareNoteText(compareEls.speaker.value);
    renderRawDrafts();
  }

  // 始终保留该口述者的原始碎片列表：音频 + 原始转写；内容未变时不重建 DOM，避免打断正在播放的音频
  function renderRawDrafts(force = false) {
    if (!compareEls.rawList) return;
    const speaker = compareEls.speaker ? compareEls.speaker.value.trim() : '';
    const list = sharedFragmentsForSpeaker(speaker);

    if (compareEls.badge) {
      compareEls.badge.textContent = speaker ? `原始碎片 ${list.length} 条` : '原始碎片 0 条';
    }
    if (compareEls.rawMeta) {
      compareEls.rawMeta.textContent = speaker
        ? `口述者：${speaker} · ${list.length} 条 · 按收录时间升序（与两段叙事同一口径）`
        : '';
    }
    if (compareEls.rawEmpty) {
      compareEls.rawEmpty.hidden = list.length > 0;
      compareEls.rawEmpty.textContent = speaker
        ? `口述者「${speaker}」下还没有已转写的碎片（需要 transcript 非空），无法生成对比叙事。`
        : '先在上方填写或选择口述者，这里会显示其音频与原始转写。';
    }

    const signature =
      `${speaker}||` +
      list
        .map(
          (fragment) =>
            `${fragment.id}:${fragment.audio_path || ''}:${fragment.dialect || ''}:${fragment.created_at || ''}:${transcriptOf(fragment)}`
        )
        .join('|');
    if (!force && signature === rawDraftsSignature) return;
    rawDraftsSignature = signature;
    compareEls.rawList.replaceChildren();

    list.forEach((fragment) => {
      const idText = `#${String(fragment.id).padStart(3, '0')}`;
      const card = el('article', 'raw-draft');
      card.dataset.fragmentId = String(fragment.id);

      const head = el('div', 'raw-draft-head');
      head.appendChild(el('span', 'raw-draft-id', idText));
      const dialect = typeof fragment.dialect === 'string' ? fragment.dialect.trim() : '';
      if (dialect) {
        const tag = el('span', 'tag tag--accent', DIALECT_LABELS[dialect] || dialect);
        tag.title = dialect;
        head.appendChild(tag);
      }
      head.appendChild(el('span', 'raw-draft-time', formatTime(fragment.created_at)));
      card.appendChild(head);

      const url = audioUrlFor(fragment.audio_path);
      const audioRow = el('div', 'raw-draft-audio');
      if (url) {
        const audio = document.createElement('audio');
        audio.controls = true;
        audio.preload = 'none';
        audio.src = url;
        audio.setAttribute('aria-label', `回放碎片 ${idText} 的原始录音`);
        audioRow.appendChild(audio);
        const fileName = el('span', 'raw-draft-name', url.split('/').pop());
        fileName.title = url;
        audioRow.appendChild(fileName);
      } else {
        audioRow.appendChild(el('span', 'raw-draft-name', '（该碎片无音频文件）'));
      }
      card.appendChild(audioRow);

      // 原始转写：原样展示 transcript（不润色、不截断）
      card.appendChild(el('p', 'raw-draft-transcript', transcriptOf(fragment)));
      compareEls.rawList.appendChild(card);
    });
  }

  function setComparePlaceholder(slot, title, note) {
    const col = compareEls.slots[slot];
    if (!col) return;
    if (col.placeholderTitle) col.placeholderTitle.textContent = title;
    if (col.placeholderNote) col.placeholderNote.textContent = note;
  }

  function showCompareError(slot, text) {
    const col = compareEls.slots[slot];
    if (!col || !col.error) return;
    col.error.textContent = text || '';
    col.error.hidden = !text;
  }

  function resetCompareColumn(slot, note) {
    const col = compareEls.slots[slot];
    if (!col) return;
    compareResults[slot] = null;
    col.result.hidden = true;
    col.error.hidden = true;
    col.error.textContent = '';
    col.placeholder.hidden = false;
    const perspective = col.perspective ? col.perspective.value.trim() : '';
    setComparePlaceholder(
      slot,
      perspective ? `尚未生成「${perspective}」` : '尚未填写视角',
      note || '点击上方按钮，与另一视角共用同一组原始碎片，只更换视角约束。'
    );
  }

  function handleCompareSpeakerChange() {
    // 口述者变了 → 共享的原始碎片组随之改变，清空旧结果避免错配；原始底稿按新口述者重建
    resetCompareColumn('a');
    resetCompareColumn('b');
    const speaker = compareEls.speaker ? compareEls.speaker.value.trim() : '';
    if (compareEls.subjectName) {
      const current = compareEls.subjectName.value.trim();
      if (!current || current === lastAutoSubject) {
        const derived = deriveSubjectName(speaker);
        compareEls.subjectName.value = derived;
        lastAutoSubject = derived;
      }
    }
    if (compareEls.note) compareEls.note.textContent = compareNoteText(speaker);
    renderRawDrafts();
  }

  // 把一栏的返回结果渲染成：视角标签 + meta + 叙事正文块 + 推断与补充块（两块各自独立，不与其他栏融合）
  function renderCompareResult(slot, data) {
    const col = compareEls.slots[slot];
    if (!col) return;
    const result = data || {};
    compareResults[slot] = result;

    const perspective = result.perspective || (col.perspective ? col.perspective.value.trim() : '') || '（未命名视角）';
    if (col.tag) col.tag.textContent = perspective;

    const ids = Array.isArray(result.fragment_ids) ? result.fragment_ids : [];
    const idText = ids.map((id) => `#${String(id).padStart(3, '0')}`).join(' ');
    const seconds = Number.isFinite(result.elapsed_ms) ? (result.elapsed_ms / 1000).toFixed(1) : null;
    const metaParts = [
      result.speaker ? `口述者：${result.speaker}` : null,
      result.subject_name ? `传主：${result.subject_name}` : null,
      `共用素材 ${result.fragment_count || ids.length} 条${idText ? `（${idText}）` : ''}`,
      `模型：${result.model || '—'}`,
      seconds ? `耗时 ${seconds}s` : null,
    ].filter(Boolean);
    if (col.meta) col.meta.textContent = metaParts.join(' · ');

    const warnings = Array.isArray(result.warnings) ? result.warnings.filter(Boolean) : [];
    if (col.warning) {
      col.warning.textContent = warnings.length ? `格式提示：${warnings.join('；')}` : '';
      col.warning.hidden = warnings.length === 0;
    }

    if (col.rule && col.ruleDetails) {
      const rule = typeof result.perspective_rule === 'string' ? result.perspective_rule : '';
      col.rule.textContent = rule;
      col.ruleDetails.hidden = !rule;
      col.ruleDetails.open = false;
    }

    if (col.narrative) {
      const narrative = typeof result.narrative === 'string' ? result.narrative : '';
      col.narrative.textContent = narrative || '（模型未返回叙事正文）';
    }

    if (col.inferences) {
      col.inferences.replaceChildren();
      const items = Array.isArray(result.inferences) ? result.inferences.filter(Boolean) : [];
      if (items.length === 0) {
        const li = document.createElement('li');
        li.className = 'inference-empty';
        li.textContent = '（模型未返回推断与补充）';
        col.inferences.appendChild(li);
      } else {
        items.forEach((item) => {
          const li = document.createElement('li');
          li.textContent = String(item);
          col.inferences.appendChild(li);
        });
      }
    }

    col.result.hidden = false;
    col.placeholder.hidden = true;
    col.error.hidden = true;
    col.error.textContent = '';
  }

  async function submitCompareGenerate(slot, event) {
    if (event) event.preventDefault();
    const col = compareEls.slots[slot];
    if (!col || compareGenerating[slot]) return;

    const speaker = compareEls.speaker ? compareEls.speaker.value.trim() : '';
    const perspective = col.perspective ? col.perspective.value.trim() : '';
    const subjectName = compareEls.subjectName ? compareEls.subjectName.value.trim() : '';
    if (!speaker) {
      showCompareError(slot, '请先填写或选择口述者（对比视角按口述者共用同一组原始碎片）。');
      if (compareEls.speaker) compareEls.speaker.focus();
      return;
    }
    if (!perspective) {
      showCompareError(slot, '请先填写视角标签（如「外婆自述」或「妈妈讲外婆」）。');
      if (col.perspective) col.perspective.focus();
      return;
    }
    if (perspective.length > 40) {
      showCompareError(slot, '视角标签最多 40 个字符。');
      if (col.perspective) col.perspective.focus();
      return;
    }
    if (sharedFragmentsForSpeaker(speaker).length === 0) {
      showCompareError(slot, `口述者「${speaker}」下没有已转写的碎片（需要 transcript 非空），无法生成。`);
      return;
    }

    col.error.hidden = true;
    col.error.textContent = '';
    compareGenerating[slot] = true;
    const idleLabel = slot === 'a' ? '生成视角 A' : '生成视角 B';
    col.btn.disabled = true;
    col.btn.textContent = '生成中…';
    const hadResult = Boolean(compareResults[slot]);
    if (!hadResult) {
      col.placeholder.hidden = false;
      setComparePlaceholder(
        slot,
        `正在生成「${perspective}」…`,
        '与另一视角共用同一组原始碎片，仅视角约束不同；模型响应可能需要几十秒，请稍候。'
      );
    }

    const payload = {
      perspective,
      speaker,
      family_id: activeFamilyId,
      warmth: currentCompareWarmth(),
    };
    if (subjectName) payload.subject_name = subjectName;

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), GENERATE_TIMEOUT);
    try {
      const response = await fetch(GENERATE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      renderCompareResult(slot, data);
    } catch (error) {
      const message =
        error && error.name === 'AbortError'
          ? '请求超时（大模型响应过慢，请稍后重试）'
          : (error && error.message) || '网络异常';
      showCompareError(slot, `生成失败：${message}`);
      if (!hadResult) {
        setComparePlaceholder(
          slot,
          perspective ? `尚未生成「${perspective}」` : '尚未填写视角',
          '本次未生成内容，可修改视角后重试。'
        );
      }
    } finally {
      window.clearTimeout(timer);
      compareGenerating[slot] = false;
      col.btn.disabled = false;
      col.btn.textContent = idleLabel;
    }
  }

  Object.keys(compareEls.slots).forEach((slot) => {
    const col = compareEls.slots[slot];
    if (col.form) {
      col.form.addEventListener('submit', (event) => submitCompareGenerate(slot, event));
    }
  });
  if (compareEls.speaker) {
    compareEls.speaker.addEventListener('input', handleCompareSpeakerChange);
    compareEls.speaker.addEventListener('change', handleCompareSpeakerChange);
  }

  // ---------- 第 8 轮：文字温度 / 传记画面 / 家庭独立库 / 手机绑定 ----------

  function warmthInfo(value) {
    const number = Math.max(0, Math.min(100, Number(value) || 0));
    for (const band of WARMTH_BANDS) {
      if (number <= band[0]) return { value: number, label: band[1], description: band[2] };
    }
    const last = WARMTH_BANDS[WARMTH_BANDS.length - 1];
    return { value: number, label: last[1], description: last[2] };
  }

  function currentWarmth() {
    return warmthEls.range ? Number(warmthEls.range.value) || 0 : 55;
  }

  function currentCompareWarmth() {
    return warmthEls.compareRange ? Number(warmthEls.compareRange.value) || 0 : 55;
  }

  function syncWarmthUI() {
    const info = warmthInfo(currentWarmth());
    if (warmthEls.output) warmthEls.output.textContent = `${info.value} · ${info.label}`;
    if (warmthEls.desc) warmthEls.desc.textContent = `${info.description}。只改变语气与节奏，不添加碎片之外的事实。`;
    if (warmthEls.compareRange) {
      const compareInfo = warmthInfo(currentCompareWarmth());
      if (warmthEls.compareOutput) warmthEls.compareOutput.textContent = `${compareInfo.value} · ${compareInfo.label}`;
    }
  }

  if (warmthEls.range) warmthEls.range.addEventListener('input', syncWarmthUI);
  if (warmthEls.compareRange) warmthEls.compareRange.addEventListener('input', syncWarmthUI);

  // ----- 传记画面（本地 SVG 水墨记忆画面） -----

  function showIllustrationError(text) {
    if (!illustrationEls.error) return;
    illustrationEls.error.textContent = text || '';
    illustrationEls.error.hidden = !text;
  }

  function resetIllustration() {
    if (!illustrationEls.figure) return;
    illustrationEls.figure.hidden = true;
    illustrationEls.img.removeAttribute('src');
    illustrationEls.caption.textContent = '';
    illustrationEls.download.removeAttribute('href');
    showIllustrationError('');
    if (illustrationEls.placeholder) {
      illustrationEls.placeholder.hidden = false;
      illustrationEls.placeholder.textContent = generateResultCache
        ? '点击右上角「生成画面」，为这段叙事配一幅水墨记忆画面。'
        : '生成叙事正文后，可在此为这段叙事配一幅画面。';
    }
  }

  function illustrationSubjectName() {
    const manual = compareEls.subjectName ? compareEls.subjectName.value.trim() : '';
    if (manual) return manual;
    const speaker = compareEls.speaker ? compareEls.speaker.value.trim() : defaultCompareSpeaker();
    return deriveSubjectName(speaker);
  }

  async function generateIllustration() {
    if (illustrationBusy) return;
    if (!generateResultCache || !String(generateResultCache.narrative || '').trim()) {
      showIllustrationError('请先在上方生成叙事正文，再生成画面。');
      return;
    }
    illustrationBusy = true;
    showIllustrationError('');
    illustrationEls.btn.disabled = true;
    illustrationEls.btn.textContent = '绘制中…';
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(ILLUSTRATION_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({
          narrative: generateResultCache.narrative,
          subject_name: illustrationSubjectName(),
          warmth: currentWarmth(),
          family_id: activeFamilyId,
        }),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      const url = `${API_BASE}${data.url}`;
      illustrationEls.img.src = url;
      illustrationEls.img.alt = `${data.subject_name || '传主'}的水墨记忆画面：${data.scene_label}`;
      illustrationEls.download.href = url;
      illustrationEls.download.setAttribute('download', data.filename || 'illustration.svg');
      const motifs = Array.isArray(data.motifs) && data.motifs.length ? data.motifs.join(' / ') : '不限定';
      illustrationEls.caption.textContent =
        `取景：${data.scene_label}（${motifs}） · 文字温度 ${data.warmth}（${data.warmth_label}） · ${data.width}×${data.height} 矢量 SVG`;
      illustrationEls.figure.hidden = false;
      illustrationEls.placeholder.hidden = true;
    } catch (error) {
      const message = error && error.name === 'AbortError' ? '请求超时' : (error && error.message) || '网络异常';
      showIllustrationError(`画面生成失败：${message}`);
    } finally {
      window.clearTimeout(timer);
      illustrationBusy = false;
      illustrationEls.btn.disabled = false;
      illustrationEls.btn.textContent = '生成画面';
    }
  }

  if (illustrationEls.btn) illustrationEls.btn.addEventListener('click', generateIllustration);

  // ----- 家庭（每个家庭一个独立 SQLite 库） -----

  function persistActiveFamily() {
    try {
      window.localStorage.setItem(FAMILY_STORAGE_KEY, String(activeFamilyId));
    } catch (_) {
      /* localStorage 不可用时仅本次会话生效 */
    }
  }

  function renderFamilyUI() {
    const family = activeFamily();
    const count = familiesCache.length;
    if (familyEls.select) {
      familyEls.select.replaceChildren();
      familiesCache.forEach((item) => {
        const option = document.createElement('option');
        option.value = String(item.id);
        option.textContent = `${item.name} · ${item.fragment_count} 段`;
        familyEls.select.appendChild(option);
      });
      if (family) familyEls.select.value = String(family.id);
      familyEls.select.disabled = count === 0;
    }
    if (familyEls.statFamily) familyEls.statFamily.textContent = family ? family.name : '—';
    if (familyEls.statDb) familyEls.statDb.textContent = family ? family.database : '—';
    if (familyEls.cardName) familyEls.cardName.textContent = family ? family.name : '—';
    if (familyEls.cardDb) familyEls.cardDb.textContent = family ? family.database : '—';
    if (familyEls.cardCount) {
      familyEls.cardCount.textContent = family
        ? `${family.fragment_count} 段（已转写 ${family.transcribed_count} 段）`
        : '—';
    }
    if (familyEls.cardPhone) {
      familyEls.cardPhone.textContent = family && family.phone_bound ? family.owner_phone_masked : '未绑定';
    }
    if (familyEls.countBadge) familyEls.countBadge.textContent = `共 ${count} 个家庭`;

    const bound = Boolean(family && family.phone_bound);
    if (familyEls.phoneBtn) familyEls.phoneBtn.dataset.bound = bound ? 'true' : 'false';
    if (familyEls.phoneLabel) {
      familyEls.phoneLabel.textContent = bound ? family.owner_phone_masked : '绑定手机号';
    }
    if (familyEls.phoneBtn) {
      familyEls.phoneBtn.title = bound ? '已绑定手机号，点击管理' : '为当前家庭绑定手机号';
    }
    if (familyEls.phoneAction) {
      familyEls.phoneAction.textContent = bound ? '管理手机号绑定' : '绑定手机号';
    }
    if (familyEls.note) {
      familyEls.note.textContent = family
        ? `当前家庭「${family.name}」使用独立数据库 ${family.database}；切换家庭后，碎片列表、叙事素材与原始底稿只读写该库，各家庭数据互不相通。`
        : '切换家庭后，碎片列表、叙事素材与原始底稿都会改用该家庭自己的数据库；不同家庭的数据互不相通。';
    }

    if (familyEls.list) {
      familyEls.list.replaceChildren();
      familiesCache.forEach((item) => {
        const li = document.createElement('li');
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'family-list-item';
        button.dataset.familyId = String(item.id);
        const isActive = Number(item.id) === Number(activeFamilyId);
        button.setAttribute('aria-current', isActive ? 'true' : 'false');
        const main = el('span', 'family-list-main');
        main.appendChild(el('strong', 'family-list-name', item.name));
        main.appendChild(
          el(
            'span',
            'family-list-meta',
            `${item.fragment_count} 段碎片 · 已转写 ${item.transcribed_count} 段${item.phone_bound ? ` · ${item.owner_phone_masked}` : ' · 未绑定手机'}`
          )
        );
        main.appendChild(el('code', 'family-list-db mono', item.database));
        button.appendChild(main);
        button.appendChild(el('span', 'family-list-state', isActive ? '当前' : '切换'));
        li.appendChild(button);
        familyEls.list.appendChild(li);
      });
    }
  }

  async function loadFamilies() {
    try {
      const response = await fetch(FAMILIES_URL, { headers: { Accept: 'application/json' }, cache: 'no-store' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!Array.isArray(data)) throw new Error('Unexpected response shape');
      familiesCache = data;
      if (!familiesCache.some((item) => Number(item.id) === Number(activeFamilyId))) {
        activeFamilyId = familiesCache.length ? Number(familiesCache[0].id) : 1;
        persistActiveFamily();
      }
    } catch (_) {
      familiesCache = familiesCache.length ? familiesCache : [];
    }
    renderFamilyUI();
  }

  function resetWorkspaceForFamily() {
    // 家庭切换：清空上一家庭的生成结果与画面，避免串档；列表重载后会刷新原始底稿
    generateResultCache = null;
    if (generateEls.result) generateEls.result.hidden = true;
    if (generateEls.error) showGenerateError('');
    resetIllustration();
    resetCompareColumn('a');
    resetCompareColumn('b');
    rawDraftsSignature = '';
    if (compareEls.speaker) compareEls.speaker.value = '';
    if (compareEls.subjectName) compareEls.subjectName.value = '';
    lastAutoSubject = '';
  }

  async function switchFamily(familyId) {
    const target = Number(familyId);
    if (!Number.isFinite(target) || target === Number(activeFamilyId)) return;
    if (generating || compareGenerating.a || compareGenerating.b) return;
    activeFamilyId = target;
    persistActiveFamily();
    resetWorkspaceForFamily();
    renderFamilyUI();
    showListNote(`已切换到「${(activeFamily() || {}).name || target}」，读取 ${(activeFamily() || {}).database || '独立数据库'}`);
    await loadFragments();
  }

  function openFamilyDialog() {
    if (!familyDialog.root) return;
    if (familyDialog.form) familyDialog.form.reset();
    if (familyDialog.error) {
      familyDialog.error.hidden = true;
      familyDialog.error.textContent = '';
    }
    if (typeof familyDialog.root.showModal === 'function') familyDialog.root.showModal();
    else familyDialog.root.setAttribute('open', '');
    if (familyDialog.input) familyDialog.input.focus();
  }

  function closeFamilyDialog() {
    if (!familyDialog.root) return;
    if (typeof familyDialog.root.close === 'function') familyDialog.root.close();
    else familyDialog.root.removeAttribute('open');
  }

  async function submitFamily(event) {
    event.preventDefault();
    if (familyBusy) return;
    const name = familyDialog.input ? familyDialog.input.value.trim() : '';
    const showError = (text) => {
      familyDialog.error.textContent = text;
      familyDialog.error.hidden = false;
    };
    if (!name) {
      showError('请填写家庭名称。');
      familyDialog.input.focus();
      return;
    }
    familyDialog.error.hidden = true;
    familyBusy = true;
    familyDialog.saveBtn.disabled = true;
    familyDialog.saveBtn.textContent = '创建中…';
    try {
      const response = await fetch(FAMILIES_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ name }),
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      closeFamilyDialog();
      await loadFamilies();
      activeFamilyId = Number(data.id);
      persistActiveFamily();
      resetWorkspaceForFamily();
      renderFamilyUI();
      showListNote(`已创建家庭「${data.name}」，独立数据库 ${data.database}`);
      await loadFragments();
    } catch (error) {
      showError(`创建失败：${(error && error.message) || '网络异常'}`);
    } finally {
      familyBusy = false;
      familyDialog.saveBtn.disabled = false;
      familyDialog.saveBtn.textContent = '创建家庭';
    }
  }

  // ----- 手机号绑定（本地演示模式） -----

  function showPhoneError(text) {
    if (!phoneEls.error) return;
    phoneEls.error.textContent = text || '';
    phoneEls.error.hidden = !text;
  }

  function syncPhoneDialogView() {
    const family = activeFamily();
    const bound = Boolean(family && family.phone_bound);
    if (phoneEls.root) phoneEls.root.dataset.bound = bound ? 'true' : 'false';
    if (phoneEls.boundView) phoneEls.boundView.hidden = !bound;
    if (phoneEls.boundNumber) phoneEls.boundNumber.textContent = bound ? family.owner_phone_masked : '';
    if (phoneEls.boundTime) {
      phoneEls.boundTime.textContent = bound ? `绑定于 ${formatTime(family.phone_verified_at)}` : '';
    }
    if (phoneEls.form) phoneEls.form.classList.toggle('is-bound', bound);
    if (phoneEls.unbindBtn) phoneEls.unbindBtn.hidden = !bound;
    if (phoneEls.verifyBtn) {
      phoneEls.verifyBtn.hidden = bound;
      phoneEls.verifyBtn.disabled = !phoneEls.codeField || phoneEls.codeField.hidden;
    }
    if (phoneEls.sendBtn) phoneEls.sendBtn.disabled = bound || phoneSending;
    if (!bound) {
      if (phoneEls.number) phoneEls.number.placeholder = '11 位手机号，如 13800138000';
    }
  }

  function openPhoneDialog() {
    if (!phoneEls.root) return;
    showPhoneError('');
    if (phoneEls.devHint) phoneEls.devHint.hidden = true;
    if (phoneEls.codeField) phoneEls.codeField.hidden = true;
    if (phoneEls.code) phoneEls.code.value = '';
    if (phoneEls.number) phoneEls.number.value = '';
    syncPhoneDialogView();
    if (typeof phoneEls.root.showModal === 'function') phoneEls.root.showModal();
    else phoneEls.root.setAttribute('open', '');
    if (activeFamily() && !activeFamily().phone_bound && phoneEls.number) phoneEls.number.focus();
  }

  function closePhoneDialog() {
    if (!phoneEls.root) return;
    if (typeof phoneEls.root.close === 'function') phoneEls.root.close();
    else phoneEls.root.removeAttribute('open');
  }

  async function sendPhoneCode() {
    if (phoneSending) return;
    const family = activeFamily();
    if (!family) {
      showPhoneError('请先选择家庭。');
      return;
    }
    const phone = (phoneEls.number ? phoneEls.number.value : '').replace(/[\s\-()（）]/g, '');
    if (!/^1[3-9]\d{9}$/.test(phone)) {
      showPhoneError('请输入正确的 11 位大陆手机号。');
      phoneEls.number.focus();
      return;
    }
    showPhoneError('');
    phoneSending = true;
    phoneEls.sendBtn.disabled = true;
    phoneEls.sendBtn.textContent = '发送中…';
    try {
      const response = await fetch(`${FAMILIES_URL}/${family.id}/phone/code`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ phone }),
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      if (phoneEls.codeField) phoneEls.codeField.hidden = false;
      if (phoneEls.devHint) {
        phoneEls.devHint.hidden = false;
        phoneEls.devHint.textContent = `本地演示验证码：${data.dev_code}（${data.expires_in / 60} 分钟内有效，已验证后失效）`;
      }
      if (phoneEls.verifyBtn) {
        phoneEls.verifyBtn.hidden = false;
        phoneEls.verifyBtn.disabled = false;
      }
      if (phoneEls.code) {
        phoneEls.code.value = String(data.dev_code || '');
        phoneEls.code.focus();
      }
      startPhoneCooldown(Number(data.resend_after) || 60);
    } catch (error) {
      showPhoneError(`获取验证码失败：${(error && error.message) || '网络异常'}`);
      phoneEls.sendBtn.disabled = false;
      phoneEls.sendBtn.textContent = '重新获取';
    } finally {
      phoneSending = false;
    }
  }

  function startPhoneCooldown(seconds) {
    if (phoneCooldownTimer) window.clearInterval(phoneCooldownTimer);
    let remaining = Math.max(1, Math.round(seconds));
    const tick = () => {
      if (remaining <= 0) {
        window.clearInterval(phoneCooldownTimer);
        phoneCooldownTimer = null;
        if (phoneEls.sendBtn) {
          phoneEls.sendBtn.disabled = false;
          phoneEls.sendBtn.textContent = '重新获取';
        }
        return;
      }
      if (phoneEls.sendBtn) {
        phoneEls.sendBtn.disabled = true;
        phoneEls.sendBtn.textContent = `${remaining}s 后重发`;
      }
      remaining -= 1;
    };
    tick();
    phoneCooldownTimer = window.setInterval(tick, 1000);
  }

  async function submitPhoneVerify(event) {
    event.preventDefault();
    if (phoneVerifying) return;
    const family = activeFamily();
    if (!family) return;
    const phone = (phoneEls.number ? phoneEls.number.value : '').replace(/[\s\-()（）]/g, '');
    const code = (phoneEls.code ? phoneEls.code.value : '').replace(/\s+/g, '');
    if (!/^1[3-9]\d{9}$/.test(phone)) {
      showPhoneError('请输入正确的 11 位大陆手机号。');
      return;
    }
    if (!/^\d{6}$/.test(code)) {
      showPhoneError('请输入 6 位数字验证码。');
      return;
    }
    showPhoneError('');
    phoneVerifying = true;
    phoneEls.verifyBtn.disabled = true;
    phoneEls.verifyBtn.textContent = '验证中…';
    try {
      const response = await fetch(`${FAMILIES_URL}/${family.id}/phone/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ phone, code }),
      });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      await loadFamilies();
      if (phoneEls.devHint) phoneEls.devHint.hidden = true;
      if (phoneEls.codeField) phoneEls.codeField.hidden = true;
      if (phoneEls.code) phoneEls.code.value = '';
      syncPhoneDialogView();
      showListNote(`已为「${data.name}」绑定手机号 ${data.owner_phone_masked}`);
    } catch (error) {
      showPhoneError(`绑定失败：${(error && error.message) || '网络异常'}`);
    } finally {
      phoneVerifying = false;
      phoneEls.verifyBtn.disabled = false;
      phoneEls.verifyBtn.textContent = '验证并绑定';
    }
  }

  async function unbindPhone() {
    const family = activeFamily();
    if (!family) return;
    showPhoneError('');
    phoneEls.unbindBtn.disabled = true;
    try {
      const response = await fetch(`${FAMILIES_URL}/${family.id}/phone`, { method: 'DELETE' });
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (!response.ok) throw new Error(pickErrorDetail(data, `HTTP ${response.status}`));
      await loadFamilies();
      syncPhoneDialogView();
      if (phoneEls.devHint) phoneEls.devHint.hidden = true;
      showListNote(`已解除「${family.name}」的手机号绑定`);
    } catch (error) {
      showPhoneError(`解除失败：${(error && error.message) || '网络异常'}`);
    } finally {
      phoneEls.unbindBtn.disabled = false;
    }
  }

  if (familyEls.select) {
    familyEls.select.addEventListener('change', () => switchFamily(familyEls.select.value));
  }
  [familyEls.newBtn, familyEls.createAction].forEach((button) => {
    if (button) button.addEventListener('click', openFamilyDialog);
  });
  if (familyDialog.form) familyDialog.form.addEventListener('submit', submitFamily);
  if (familyDialog.cancelBtn) familyDialog.cancelBtn.addEventListener('click', closeFamilyDialog);
  if (familyDialog.root) {
    familyDialog.root.addEventListener('click', (event) => {
      if (event.target === familyDialog.root) closeFamilyDialog();
    });
  }
  if (familyEls.list) {
    familyEls.list.addEventListener('click', (event) => {
      if (!(event.target instanceof Element)) return;
      const button = event.target.closest('.family-list-item');
      if (button) switchFamily(button.dataset.familyId);
    });
  }

  [familyEls.phoneBtn, familyEls.phoneAction].forEach((button) => {
    if (button) button.addEventListener('click', openPhoneDialog);
  });
  if (phoneEls.sendBtn) phoneEls.sendBtn.addEventListener('click', sendPhoneCode);
  if (phoneEls.form) phoneEls.form.addEventListener('submit', submitPhoneVerify);
  if (phoneEls.unbindBtn) phoneEls.unbindBtn.addEventListener('click', unbindPhone);
  if (phoneEls.closeBtn) phoneEls.closeBtn.addEventListener('click', closePhoneDialog);
  if (phoneEls.root) {
    phoneEls.root.addEventListener('click', (event) => {
      if (event.target === phoneEls.root) closePhoneDialog();
    });
  }

  async function bootApp() {
    syncWarmthUI();
    resetIllustration();
    await loadFamilies();
    await loadFragments();
  }

  bootApp();
})();
