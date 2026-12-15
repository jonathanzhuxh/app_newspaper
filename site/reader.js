import { accessPath } from '/private/routes.js?v=10';
import { clearSession, readSession } from '/private/session.js?v=1';
import { verifyContentKey } from '/private/vault.js?v=4';
import { loadArchive } from '/private/envelope.js?v=2';
import { readLocalVault, readPublishedVault } from '/private/vault-store.js?v=1';

const REPO_OWNER = 'jonathanzhuxh';
const REPO_NAME = 'app_newspaper';
const REPO_BRANCH = 'main';
const source = `https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${REPO_BRANCH}/`;
const SOURCES_STORAGE_KEY = 'newspaper_sources_draft_v1';

const editions = new Map([
  ['newspaper', 'index'],
]);

const KIND_LABELS = {
  rss: 'RSS / Atom',
  api: 'JSON API',
  web: '官方网页',
  x: 'X',
  ig: 'Instagram',
  fb: 'Facebook',
};

const ALLOWED_ARTICLE_TAGS = new Set([
  'article', 'header', 'footer', 'section', 'div', 'h1', 'h2', 'h3',
  'p', 'span', 'ul', 'ol', 'li', 'strong', 'em', 'br', 'a',
  'table', 'thead', 'tbody', 'tr', 'th', 'td',
]);
const SAFE_CLASS_RE = /^[a-z0-9_-]+$/i;
const SAFE_ID_RE = /^[a-z][a-z0-9_-]*$/i;

const first = document.documentElement.dataset.project;
const shell = document.getElementById('newspaper-shell');
const view = document.getElementById('project-view');
const feedback = document.getElementById('project-state');
const viewMenu = document.getElementById('project-views');
const bar = document.getElementById('project-bar');
const loading = document.getElementById('project-loading');
const refreshBtn = document.getElementById('refresh-btn');
const lockBtn = document.getElementById('lock-btn');

let active = first;
let activeView = 'general'; // 'general' | 'special' | 'sources'
let expiryTimer;
let sessionExpiry;
let controller;
let authorized = false;
let concealed = false;
let bundle = null;
let sourcesState = null; // { version, sections, sources }
let sourcesDirty = false;
let filterSection = 'all';
let filterKind = 'all';
let filterQuery = '';
let modalController = null;

function readStore(key) { try { return localStorage.getItem(key); } catch { return null; } }
function writeStore(key, value) { try { localStorage.setItem(key, value); } catch {} }
function removeStore(key) { try { localStorage.removeItem(key); } catch {} }

if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
  navigator.serviceWorker.register(new URL('../sw.js', import.meta.url).href).catch(() => {});
}

function esc(str) {
  return String(str ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

async function verify(key) {
  const local = readLocalVault();
  if (local && await verifyContentKey(local.vault, key)) return true;
  const published = await readPublishedVault();
  return Boolean(published && await verifyContentKey(published, key));
}

function fail(message) {
  loading.hidden = true;
  feedback.textContent = message;
}

function conceal() {
  clearTimeout(expiryTimer);
  controller?.abort();
  modalController?.abort();
  modalController = null;
  document.getElementById('sm-modal-backdrop')?.remove();
  authorized = false;
  concealed = true;
  bar.hidden = true;
  if (shell) shell.hidden = true;
  loading.hidden = false;
  feedback.textContent = '';
  view.replaceChildren();
  bundle = null;
  sourcesState = null;
  sourcesDirty = false;
}

function lock() {
  clearSession();
  conceal();
  location.replace(accessPath(active));
}

function markView(v) {
  if (!viewMenu) return;
  for (const btn of viewMenu.querySelectorAll('[data-view]')) {
    if (btn.dataset.view === v) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  }
}

function safeHref(rawHref) {
  const href = String(rawHref ?? '').trim();
  if (!href) return '';
  if (href.startsWith('#')) {
    const slug = href.slice(1);
    return SAFE_ID_RE.test(slug) ? `#np-${slug}` : '';
  }
  try {
    const url = new URL(href);
    if (!['https:', 'http:'].includes(url.protocol)) return '';
    if (url.username || url.password) return '';
    return url.toString();
  } catch {
    return '';
  }
}

function sanitizeNode(srcNode) {
  if (srcNode.nodeType === Node.TEXT_NODE) {
    return document.createTextNode(srcNode.nodeValue ?? '');
  }
  if (srcNode.nodeType !== Node.ELEMENT_NODE) return null;

  const rawTag = srcNode.tagName.toLowerCase();
  if (!ALLOWED_ARTICLE_TAGS.has(rawTag)) return null;

  const outTag = rawTag === 'h1' ? 'h2' : rawTag;
  const el = document.createElement(outTag);

  if (srcNode.hasAttribute('class')) {
    const classes = String(srcNode.getAttribute('class') || '')
      .split(/\s+/)
      .filter(tok => SAFE_CLASS_RE.test(tok));
    if (classes.length) el.className = classes.join(' ');
  }

  const rawId = srcNode.getAttribute('id');
  if (rawId && SAFE_ID_RE.test(rawId)) {
    el.id = `np-${rawId}`;
  }

  const partAttr = srcNode.getAttribute('data-part');
  if (partAttr === 'general' || partAttr === 'special') {
    el.setAttribute('data-part', partAttr);
  }

  const ariaLabel = srcNode.getAttribute('aria-label');
  if (ariaLabel && ariaLabel.trim()) {
    el.setAttribute('aria-label', ariaLabel.trim().slice(0, 120));
  }

  if (outTag === 'a') {
    const cleanUrl = safeHref(srcNode.getAttribute('href'));
    if (cleanUrl) {
      el.setAttribute('href', cleanUrl);
      if (!cleanUrl.startsWith('#')) {
        el.target = '_blank';
        el.rel = 'noopener noreferrer';
      }
    }
  }

  for (const child of srcNode.childNodes) {
    const cloned = sanitizeNode(child);
    if (cloned) el.appendChild(cloned);
  }
  return el;
}

function renderEdition(route, partView) {
  const key = editions.get(route) || 'index';
  const html = bundle?.[key] ?? bundle?.index;
  if (typeof html !== 'string') throw new Error('Private Newspaper source unavailable');
  const doc = new DOMParser().parseFromString(html, 'text/html');

  const hasGeneral = Boolean(doc.querySelector('[data-part="general"]'));
  const hasSpecial = Boolean(doc.querySelector('[data-part="special"]'));
  if (hasGeneral && hasSpecial) {
    if (partView === 'general') {
      doc.querySelector('[data-part="special"]')?.remove();
    } else if (partView === 'special') {
      doc.querySelector('[data-part="general"]')?.remove();
    }
  }

  const articleSrc = doc.querySelector('article.sheet') || doc.body;
  const sanitized = articleSrc ? sanitizeNode(articleSrc) : null;
  if (!sanitized) throw new Error('Private Newspaper content empty');
  if (!sanitized.classList.contains('sheet')) {
    const wrapper = document.createElement('article');
    wrapper.className = 'sheet';
    wrapper.appendChild(sanitized);
    return { node: wrapper };
  }
  return { node: sanitized };
}

/* ==================== 消息源管理 ==================== */

async function loadRemoteSources(signal) {
  const res = await fetch(`${source}sources.json?t=${Date.now()}`, { cache: 'no-store', credentials: 'omit', signal });
  if (res.ok) return await res.json();
  return { version: 1, sections: [], sources: [] };
}

async function ensureSourcesLoaded(forceRemote = false, signal) {
  if (!forceRemote && sourcesState) return sourcesState;
  if (!forceRemote) {
    try {
      const saved = readStore(SOURCES_STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && Array.isArray(parsed.sources)) {
          sourcesState = parsed;
          sourcesDirty = true;
          return sourcesState;
        }
      }
    } catch { /* ignore broken localStorage */ }
  }
  sourcesState = await loadRemoteSources(signal);
  sourcesDirty = false;
  return sourcesState;
}

function persistLocalSources() {
  sourcesDirty = true;
  writeStore(SOURCES_STORAGE_KEY, JSON.stringify(sourcesState));
}

function downloadSourcesJson() {
  const blob = new Blob([JSON.stringify(sourcesState, null, 2) + '\n'], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'sources.json';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function openSourceModal(existing = null, defaultSection = '') {
  modalController?.abort();
  modalController = new AbortController();
  document.getElementById('sm-modal-backdrop')?.remove();
  const sections = sourcesState?.sections || [];
  const isEdit = Boolean(existing);
  const secOptions = sections.map(s => {
    const partLabel = s.part === 'general' ? '常规' : '专题';
    const selected = (existing?.section || defaultSection || sections[0]?.id) === s.id ? 'selected' : '';
    return `<option value="${esc(s.id)}" ${selected}>[${partLabel}] ${esc(s.title)}</option>`;
  }).join('');

  const kindOptions = Object.entries(KIND_LABELS).map(([k, label]) => {
    const selected = (existing?.kind || 'rss') === k ? 'selected' : '';
    return `<option value="${esc(k)}" ${selected}>${esc(label)}</option>`;
  }).join('');

  const backdrop = document.createElement('div');
  backdrop.id = 'sm-modal-backdrop';
  backdrop.className = 'sm-modal-backdrop';
  backdrop.innerHTML = `
    <div class="sm-modal" role="dialog" aria-modal="true" aria-labelledby="sm-modal-title">
      <div class="sm-modal-head">
        <h3 id="sm-modal-title">${isEdit ? '编辑消息源' : '新增消息源'}</h3>
        <button type="button" class="sm-icon-btn" data-close aria-label="关闭">✕</button>
      </div>
      <div class="sm-form">
        <label>所属板块
          <select id="sm-f-section">${secOptions}</select>
        </label>
        <div class="sm-form-row">
          <label>名称
            <input id="sm-f-name" type="text" placeholder="如：CNA 新加坡 RSS" value="${esc(existing?.name || '')}" required>
          </label>
          <label>类型
            <select id="sm-f-kind">${kindOptions}</select>
          </label>
        </div>
        <label>链接 URL
          <input id="sm-f-url" type="url" placeholder="https://..." value="${esc(existing?.url || '')}" required>
        </label>
        <div class="sm-form-row">
          <label>备用链接（可选）
            <input id="sm-f-fallback" type="url" placeholder="RSS 失败回退地址或跨平台链接" value="${esc(existing?.fallback_url || '')}">
          </label>
          <label>抓取条数上限（RSS/API）
            <input id="sm-f-limit" type="number" min="0" max="30" value="${esc(existing?.limit ?? 5)}">
          </label>
        </div>
        <div class="sm-form-row">
          <label>包含关键词（可选，逗号分隔，命中其一即保留）
            <input id="sm-f-include" type="text" placeholder="如：google, gemini, apple" value="${esc((existing?.filter_keywords || []).join(', '))}">
          </label>
          <label>排除关键词（可选，逗号分隔，命中其一即丢弃）
            <input id="sm-f-exclude" type="text" placeholder="如：israel, gaza, まとめ" value="${esc((existing?.exclude_keywords || []).join(', '))}">
          </label>
        </div>
        <label>备注说明（可选）
          <input id="sm-f-note" type="text" placeholder="用途或筛选规则" value="${esc(existing?.note || '')}">
        </label>
        <label class="sm-check-row">
          <input id="sm-f-enabled" type="checkbox" ${existing?.enabled !== false ? 'checked' : ''}>
          <span>启用该消息源</span>
        </label>
        <p id="sm-f-err" class="sm-status err" hidden></p>
      </div>
      <div class="sm-modal-foot">
        <button type="button" class="sm-btn" data-close>取消</button>
        <button type="button" class="sm-btn primary" id="sm-f-save">保存</button>
      </div>
    </div>
  `;

  function closeModal() {
    modalController?.abort();
    modalController = null;
    backdrop.remove();
  }

  backdrop.addEventListener('click', e => {
    if (e.target === backdrop || e.target.closest('[data-close]')) closeModal();
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') closeModal();
  }, { signal: modalController.signal });

  backdrop.querySelector('#sm-f-save').addEventListener('click', () => {
    const section = backdrop.querySelector('#sm-f-section').value;
    const name = backdrop.querySelector('#sm-f-name').value.trim();
    const kind = backdrop.querySelector('#sm-f-kind').value;
    const url = backdrop.querySelector('#sm-f-url').value.trim();
    const fallback_url = backdrop.querySelector('#sm-f-fallback').value.trim();
    const limit = Math.max(0, parseInt(backdrop.querySelector('#sm-f-limit').value || '0', 10) || 0);
    const parseKw = sel => backdrop.querySelector(sel).value.split(/[,，]+/).map(x => x.trim()).filter(Boolean);
    const filter_keywords = parseKw('#sm-f-include');
    const exclude_keywords = parseKw('#sm-f-exclude');
    const note = backdrop.querySelector('#sm-f-note').value.trim();
    const enabled = backdrop.querySelector('#sm-f-enabled').checked;
    const errEl = backdrop.querySelector('#sm-f-err');

    if (!name || !url) {
      errEl.textContent = '请填写名称和链接 URL。';
      errEl.hidden = false;
      return;
    }
    try {
      const parsed = new URL(url);
      if (!['https:', 'http:'].includes(parsed.protocol)) throw new Error('protocol');
    } catch {
      errEl.textContent = '请输入有效的 http/https 链接。';
      errEl.hidden = false;
      return;
    }

    const patch = { section, name, kind, url, fallback_url, limit, note, enabled };
    if (isEdit) {
      Object.assign(existing, patch);
      if (filter_keywords.length) existing.filter_keywords = filter_keywords;
      else delete existing.filter_keywords;
      if (exclude_keywords.length) existing.exclude_keywords = exclude_keywords;
      else delete existing.exclude_keywords;
    } else {
      const slug = `${kind}_${section}_${Date.now().toString(36)}`;
      if (filter_keywords.length) patch.filter_keywords = filter_keywords;
      if (exclude_keywords.length) patch.exclude_keywords = exclude_keywords;
      sourcesState.sources.push({ id: slug, ...patch });
    }
    persistLocalSources();
    closeModal();
    renderSourcesManager(controller?.signal);
  });

  document.body.appendChild(backdrop);
  backdrop.querySelector('#sm-f-name').focus();
}

async function renderSourcesManager(signal) {
  await ensureSourcesLoaded(false, signal);
  if (signal?.aborted || concealed || !authorized) return;

  loading.hidden = true;
  bar.hidden = false;
  if (shell) shell.hidden = false;
  feedback.textContent = '';

  const sections = sourcesState.sections || [];
  const allSources = sourcesState.sources || [];
  const enabledCount = allSources.filter(s => s.enabled !== false).length;

  const wrapper = document.createElement('div');
  wrapper.className = 'sm-wrap';

  const secOptions = [
    `<option value="all" ${filterSection === 'all' ? 'selected' : ''}>全部板块（${sections.length}）</option>`,
    `<option value="part:general" ${filterSection === 'part:general' ? 'selected' : ''}>第一部分：常规新闻</option>`,
    `<option value="part:special" ${filterSection === 'part:special' ? 'selected' : ''}>第二部分：专题新闻</option>`,
    ...sections.map(s => `<option value="${esc(s.id)}" ${filterSection === s.id ? 'selected' : ''}>${esc(s.title)}</option>`),
  ].join('');

  const kindOptions = [
    `<option value="all" ${filterKind === 'all' ? 'selected' : ''}>全部类型</option>`,
    ...Object.entries(KIND_LABELS).map(([k, label]) => `<option value="${esc(k)}" ${filterKind === k ? 'selected' : ''}>${esc(label)}</option>`),
  ].join('');

  wrapper.innerHTML = `
    <div class="sm-sheet">
      <div class="sm-header">
        <div>
          <h2 class="sm-title">消息源管理</h2>
          <p class="sm-sub">共 ${allSources.length} 个固定数据源（已启用 ${enabledCount} 个）· 直接读取仓库根目录明文 <code>sources.json</code>，修改后导出替换或直接在 GitHub 编辑即可生效。</p>
        </div>
        <div class="sm-actions">
          <button type="button" class="sm-btn primary" id="sm-add-btn">+ 新增消息源</button>
          <button type="button" class="sm-btn" id="sm-export-btn">导出 sources.json</button>
          <a class="sm-btn ghost" href="https://github.com/jonathanzhuxh/app_newspaper/edit/main/sources.json" target="_blank" rel="noopener noreferrer">在 GitHub 编辑</a>
          ${sourcesDirty ? '<button type="button" class="sm-btn danger-ghost" id="sm-reset-btn">放弃本地修改</button>' : ''}
        </div>
      </div>

      <p id="sm-status" class="sm-status">${sourcesDirty ? '检测到未保存回仓库的本地修改：请点击「导出 sources.json」覆盖提交到仓库。' : ''}</p>

      <div class="sm-filters">
        <select id="sm-filter-sec" aria-label="按板块筛选">${secOptions}</select>
        <select id="sm-filter-kind" aria-label="按类型筛选">${kindOptions}</select>
        <input id="sm-filter-q" type="search" placeholder="搜索名称、URL 或备注…" value="${esc(filterQuery)}">
      </div>

      <div id="sm-groups" class="sm-groups"></div>
    </div>
  `;

  const groupsEl = wrapper.querySelector('#sm-groups');

  function renderSourceGroups() {
    const q = filterQuery.trim().toLowerCase();
    const fragment = document.createDocumentFragment();

    for (const sec of sections) {
      if (filterSection === 'part:general' && sec.part !== 'general') continue;
      if (filterSection === 'part:special' && sec.part !== 'special') continue;
      if (filterSection !== 'all' && !filterSection.startsWith('part:') && filterSection !== sec.id) continue;

      const items = allSources.filter(src => {
        if (src.section !== sec.id) return false;
        if (filterKind !== 'all' && src.kind !== filterKind) return false;
        if (q) {
          const hay = `${src.name} ${src.url} ${src.note || ''} ${src.id}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (q && items.length === 0) continue;

      const card = document.createElement('section');
      card.className = 'sm-group';
      const partBadge = sec.part === 'general' ? '<span class="sm-part general">常规</span>' : '<span class="sm-part special">专题</span>';
      const secExBadge = Array.isArray(sec.exclude_keywords) && sec.exclude_keywords.length
        ? `<span class="sm-badge mute" title="${esc(sec.exclude_keywords.join(', '))}">板块黑名单 ${sec.exclude_keywords.length}</span>`
        : '';
      card.innerHTML = `
        <div class="sm-group-head">
          <div class="sm-group-title-wrap">
            ${partBadge}
            <h3>${esc(sec.title)}</h3>
            <span class="sm-group-sub">${esc(sec.subtitle || '')}</span>
            ${secExBadge}
          </div>
          <button type="button" class="sm-mini-btn" data-add-sec="${esc(sec.id)}">+ 添加到本栏</button>
        </div>
        <div class="sm-list"></div>
      `;
      const listEl = card.querySelector('.sm-list');

      if (items.length === 0) {
        listEl.innerHTML = '<div class="sm-empty">当前筛选条件下无消息源。</div>';
      } else {
        for (const src of items) {
          const row = document.createElement('div');
          row.className = `sm-row ${src.enabled === false ? 'disabled' : ''}`;
          const kindLabel = KIND_LABELS[src.kind] || src.kind;
          const limitTag = (src.kind === 'rss' || src.kind === 'api') && src.limit ? `<span class="sm-badge mute">Top ${Number(src.limit) || 0}</span>` : '';
          const incTag = Array.isArray(src.filter_keywords) && src.filter_keywords.length
            ? `<span class="sm-badge mute" title="${esc(src.filter_keywords.join(', '))}">白名单 ${src.filter_keywords.length}</span>`
            : '';
          const excTag = Array.isArray(src.exclude_keywords) && src.exclude_keywords.length
            ? `<span class="sm-badge mute" title="${esc(src.exclude_keywords.join(', '))}">黑名单 ${src.exclude_keywords.length}</span>`
            : '';
          const safeUrl = safeHref(src.url);
          const titleHtml = safeUrl
            ? `<a href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer" class="sm-name">${esc(src.name)}</a>`
            : `<span class="sm-name">${esc(src.name)}</span>`;
          row.innerHTML = `
            <label class="sm-toggle" title="启用/停用">
              <input type="checkbox" data-toggle="${esc(src.id)}" ${src.enabled !== false ? 'checked' : ''}>
            </label>
            <div class="sm-row-main">
              <div class="sm-row-top">
                ${titleHtml}
                <span class="sm-badge kind-${esc(src.kind)}">${esc(kindLabel)}</span>
                ${limitTag}${incTag}${excTag}
              </div>
              <div class="sm-row-meta">
                <span class="sm-url">${esc(src.url)}</span>
                ${src.note ? `<span class="sm-note">· ${esc(src.note)}</span>` : ''}
              </div>
            </div>
            <div class="sm-row-ops">
              <button type="button" class="sm-mini-btn" data-edit="${esc(src.id)}">编辑</button>
              <button type="button" class="sm-mini-btn danger" data-del="${esc(src.id)}">删除</button>
            </div>
          `;
          listEl.appendChild(row);
        }
      }
      fragment.appendChild(card);
    }

    groupsEl.replaceChildren(fragment);
  }

  renderSourceGroups();

  wrapper.querySelector('#sm-add-btn').addEventListener('click', () => openSourceModal(null, filterSection.startsWith('part:') || filterSection === 'all' ? '' : filterSection));
  wrapper.querySelector('#sm-export-btn').addEventListener('click', downloadSourcesJson);

  wrapper.querySelector('#sm-reset-btn')?.addEventListener('click', async () => {
    if (!confirm('确定放弃所有未同步的本地修改，重新载入仓库中的 sources.json？')) return;
    removeStore(SOURCES_STORAGE_KEY);
    try {
      await ensureSourcesLoaded(true, controller?.signal);
      if (concealed || !authorized) return;
      renderSourcesManager(controller?.signal);
    } catch {
      if (concealed) return;
      const statusEl = wrapper.querySelector('#sm-status');
      if (statusEl) {
        statusEl.textContent = '无法重新载入仓库中的 sources.json，请稍后重试。';
        statusEl.className = 'sm-status err';
      }
    }
  });

  wrapper.querySelector('#sm-filter-sec').addEventListener('change', e => {
    filterSection = e.target.value;
    renderSourceGroups();
  });
  wrapper.querySelector('#sm-filter-kind').addEventListener('change', e => {
    filterKind = e.target.value;
    renderSourceGroups();
  });
  wrapper.querySelector('#sm-filter-q').addEventListener('input', e => {
    filterQuery = e.target.value;
    renderSourceGroups();
  });

  groupsEl.addEventListener('click', e => {
    const addSec = e.target.closest('[data-add-sec]')?.dataset.addSec;
    if (addSec) { openSourceModal(null, addSec); return; }

    const editId = e.target.closest('[data-edit]')?.dataset.edit;
    if (editId) {
      const target = sourcesState.sources.find(s => s.id === editId);
      if (target) openSourceModal(target);
      return;
    }

    const delId = e.target.closest('[data-del]')?.dataset.del;
    if (delId) {
      const target = sourcesState.sources.find(s => s.id === delId);
      if (target && confirm(`确定删除消息源「${target.name}」？`)) {
        sourcesState.sources = sourcesState.sources.filter(s => s.id !== delId);
        persistLocalSources();
        renderSourcesManager(controller?.signal);
      }
    }
  });

  groupsEl.addEventListener('change', e => {
    const toggleId = e.target.dataset?.toggle;
    if (!toggleId) return;
    const target = sourcesState.sources.find(s => s.id === toggleId);
    if (target) {
      target.enabled = e.target.checked;
      persistLocalSources();
      renderSourcesManager(controller?.signal);
    }
  });

  view.replaceChildren(wrapper);
}

/* ==================== 主视图切换 ==================== */

async function show(route) {
  controller?.abort();
  const { signal } = controller = new AbortController();
  active = route;
  markView(activeView);
  feedback.textContent = '';
  window.scrollTo(0, 0);

  if (window.innerWidth <= 820) {
    viewMenu?.querySelector('[aria-current="page"]')?.scrollIntoView({
      inline: 'center', block: 'nearest', behavior: 'smooth',
    });
  }

  if (activeView === 'sources') {
    try {
      await renderSourcesManager(signal);
    } catch {
      if (!signal.aborted && !concealed) fail('暂时无法读取消息源配置，请稍后刷新。');
    }
    return;
  }

  try {
    const { node } = renderEdition(route, activeView);
    if (signal.aborted || !authorized) return;
    if (sessionExpiry <= Date.now()) { lock(); return; }
    view.replaceChildren(node);
    loading.hidden = true;
    bar.hidden = false;
    if (shell) shell.hidden = false;
  } catch {
    if (!signal.aborted) fail('暂时无法读取报纸，请稍后刷新。');
  }
}

refreshBtn?.addEventListener('click', () => location.reload());
lockBtn.addEventListener('click', lock);

viewMenu?.addEventListener('click', event => {
  const btn = event.target.closest('button[data-view]');
  if (!btn || !authorized) return;
  const nextView = btn.dataset.view;
  if (!['general', 'special', 'sources'].includes(nextView) || nextView === activeView) return;
  activeView = nextView;
  show(active);
});

window.addEventListener('pagehide', conceal);
window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload();
});

async function start() {
  if (!editions.has(first)) {
    fail('无法识别页面路由，请从私人领域重新打开。');
    return;
  }
  let session;
  try {
    session = await readSession();
    if (concealed) return;
    if (!session || !await verify(session.rawKey) || session.expires <= Date.now()) {
      if (!concealed) lock();
      return;
    }
    if (concealed) return;
    controller?.abort();
    controller = new AbortController();
    const opened = await loadArchive(session.rawKey, 'newspaper', source, { signal: controller.signal });
    if (concealed) return;
    if (opened.status !== 'ready') {
      fail(opened.status === 'missing-key'
        ? '尚未配置报纸加密密钥（请在私人领域「Profile」生成 newspaper-key.json）。'
        : '加密报纸尚未发布。');
      return;
    }
    bundle = JSON.parse(opened.text);
  } catch {
    if (!concealed) fail('暂时无法验证私人档案，请刷新后重试。');
    return;
  } finally {
    session?.rawKey.fill(0);
  }

  if (concealed) return;
  if (session.expires <= Date.now()) { lock(); return; }
  authorized = true;
  sessionExpiry = session.expires;
  expiryTimer = setTimeout(lock, Math.max(0, sessionExpiry - Date.now()));
  const url = new URL(location.href);
  url.searchParams.delete('entry');
  history.replaceState({ route: first }, '', url);
  show(first);
}
start();
