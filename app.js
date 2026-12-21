const input = document.getElementById('query-input');
const clearButton = document.getElementById('clear-button');
let toastTimer;

const PAGE_SIZE = 20;
const MAX_RESULTS = 100;
const RECENTS_KEY = 'prism:recents';
const EXAMPLES = ['photosynthesis', '"machine learning"', 'python -snake', '2x + 3 = 7', 'weather in Paris', 'c++ tutorial'];

let searchSeq = 0;
let activeController = null;
let currentQuery = '';
let currentLimit = PAGE_SIZE;
let renderedUrls = new Set();
let canLoadMore = false;

const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

function safeLink(raw) {
  try {
    const url = new URL(raw);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : '#';
  } catch {
    return '#';
  }
}

function formatDate(raw) {
  if (!raw) return '';
  const date = new Date(raw);
  return Number.isNaN(date.getTime()) ? String(raw).slice(0, 30) : date.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'});
}

function formatCount(total, tookMs) {
  const base = `${total} ${total === 1 ? 'result' : 'results'}`;
  if (typeof tookMs !== 'number' || !Number.isFinite(tookMs) || tookMs <= 0) return base;
  return `${base} · ${(tookMs >= 1000 ? (tookMs / 1000).toFixed(2) + ' s' : Math.round(tookMs) + ' ms')}`;
}

function domainHue(domain) {
  let hash = 0;
  for (const ch of String(domain || '')) hash = (hash * 31 + ch.codePointAt(0)) % 360;
  return Math.abs(hash);
}

function breadcrumb(doc) {
  const domain = doc.domain || '';
  try {
    const url = new URL(doc.url);
    const segments = url.pathname.split('/').filter(Boolean).map(segment => {
      try { return decodeURIComponent(segment); } catch { return segment; }
    });
    const path = segments.slice(0, 2).join(' › ');
    return [domain, path].filter(Boolean).join(' › ') || domain;
  } catch {
    return domain;
  }
}

const HIGHLIGHT_SKIP = new Set(['the', 'and', 'for', 'with', 'what', 'when', 'where', 'which', 'who', 'how', 'why', 'is', 'are', 'was', 'were', 'of', 'in', 'on', 'at', 'to', 'from', 'by', 'or', 'not', 'site']);

function highlightTerms(text, query) {
  const raw = String(text || '');
  // Filters are not content: don't highlight "site:docs.python.org" or dates.
  const cleanedQuery = String(query || '').replace(/\b(?:site|after|before):[^\s]*/gi, ' ').replace(/^-/gm, ' ');
  const terms = [...new Set(cleanedQuery.toLowerCase().match(/[a-z0-9]+/g) || [])]
    .filter(term => term.length > 1 && !HIGHLIGHT_SKIP.has(term))
    .sort((a, b) => b.length - a.length);
  if (!terms.length) return escapeHTML(raw);
  const pattern = new RegExp('(' + terms.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi');
  return raw.split(pattern).map((part, index) => index % 2 ? `<mark>${escapeHTML(part)}</mark>` : escapeHTML(part)).join('');
}

function toast(message) {
  const node = document.getElementById('toast');
  node.textContent = message;
  node.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove('show'), 2600);
}

function showAnswer(data) {
  const card = document.getElementById('answer-card');
  const answer = data.answer;
  if (!answer || !answer.text) {
    card.hidden = true;
    return;
  }
  const isMath = answer.kind === 'calculation';
  const sourceName = data.answer_source || answer.label || 'Sources';
  card.hidden = false;
  document.getElementById('answer-kicker').textContent = isMath ? 'STEP-BY-STEP SOLUTION' : `QUICK ANSWER · ${sourceName.toUpperCase()}`;
  document.getElementById('answer-kind').textContent = isMath ? 'MATH' : (answer.kind || 'answer').toUpperCase();
  document.getElementById('answer-text').textContent = answer.text;

  const steps = answer.steps || [];
  document.getElementById('answer-steps').hidden = !steps.length;
  document.getElementById('answer-steps-list').innerHTML = steps.map(step =>
    `<li><span class="step-op">${escapeHTML(step.op)}</span><span class="step-after">→ ${escapeHTML(step.after)}</span></li>`
  ).join('');

  document.getElementById('answer-citations').innerHTML = (answer.citations || []).map((cite, index) =>
    `<a href="${escapeHTML(safeLink(cite.url))}" target="_blank" rel="noopener noreferrer"><b>${index + 1}</b>${escapeHTML(cite.domain || cite.title || 'source')} ↗</a>`
  ).join('');
  document.getElementById('answer-note').textContent = answer.note || '';
}

function renderSource(doc, query) {
  const date = doc.published ? formatDate(doc.published) : formatDate(doc.fetched_at);
  const meta = [doc.domain, doc.provider, date].filter(Boolean).map(escapeHTML).join(' <span>·</span> ');
  const snippet = doc.snippet || doc.description || 'No snippet available.';
  const letter = (String(doc.domain || '?').replace(/^www\./, '').match(/[a-z0-9]/i) || ['?'])[0].toUpperCase();
  const hue = domainHue(doc.domain);
  return `<article class="source">
    <div class="source-top">
      <span class="source-favicon" style="--avatar-h:${hue}" aria-hidden="true">${escapeHTML(letter)}</span>
      <div>
        <a class="source-title" href="${escapeHTML(safeLink(doc.url))}" target="_blank" rel="noopener noreferrer">${escapeHTML(doc.title || doc.url)} ↗</a>
        <div class="source-url">${escapeHTML(breadcrumb(doc))}</div>
      </div>
    </div>
    <p class="source-desc">${highlightTerms(snippet, query)}</p>
    <div class="source-meta">${meta}</div>
  </article>`;
}

function skeletonHTML() {
  return '<div class="skeleton-source" aria-hidden="true"><div class="sk sk-title"></div><div class="sk sk-line"></div><div class="sk sk-line short"></div></div>'.repeat(3);
}

function updateShowMore(data, fetchedCount) {
  canLoadMore = fetchedCount >= currentLimit && currentLimit < MAX_RESULTS;
  document.getElementById('show-more-button').hidden = !canLoadMore;
}

function renderResults(data, options = {}) {
  const append = Boolean(options.append);
  const docs = data.results || [];
  if (!append) {
    renderedUrls = new Set(docs.map(doc => doc.url));
    document.getElementById('result-count').textContent = formatCount(data.total, data.took_ms);
    if (data.query) document.getElementById('results-title').textContent = data.query;
    const suggestionNode = document.getElementById('search-suggestion');
    if (data.suggestion) {
      suggestionNode.innerHTML = `Did you mean <button type="button" class="suggestion-link" id="suggestion-link">${escapeHTML(data.suggestion)}</button>?`;
      suggestionNode.hidden = false;
      document.getElementById('suggestion-link').addEventListener('click', () => runSearch(data.suggestion));
    } else {
      suggestionNode.hidden = true;
      suggestionNode.innerHTML = '';
    }
    showAnswer(data);
    document.getElementById('copy-link-button').hidden = false;
  } else {
    const fresh = docs.filter(doc => !renderedUrls.has(doc.url));
    fresh.forEach(doc => renderedUrls.add(doc.url));
    docs._fresh = fresh;
    document.getElementById('result-count').textContent = formatCount(data.total, data.took_ms);
  }
  document.getElementById('source-total').textContent = renderedUrls.size ? `(${renderedUrls.size})` : '';
  document.getElementById('source-head').hidden = !renderedUrls.size && !(data.answer && data.answer.kind === 'calculation');
  document.getElementById('results-footer').hidden = !renderedUrls.size;

  const list = document.getElementById('source-list');
  if (append) {
    list.insertAdjacentHTML('beforeend', (docs._fresh || []).map(doc => renderSource(doc, data.query)).join(''));
    updateShowMore(data, docs.length);
    return;
  }
  if (docs.length) {
    list.innerHTML = docs.map(doc => renderSource(doc, data.query)).join('');
    updateShowMore(data, docs.length);
    return;
  }
  document.getElementById('show-more-button').hidden = true;
  if (data.answer && data.answer.kind === 'calculation') {
    list.innerHTML = '';
    return;
  }
  const errors = (data.errors || []).map(error => `${error.provider}: ${String(error.message || '').slice(0, 80)}`).join('; ');
  list.innerHTML = `<div class="source-empty">No results found${errors ? ` (${escapeHTML(errors)})` : ''}. Try fewer or different words, check the spelling, or use <code>site:</code> and <code>after:</code> filters.</div>`;
}

function setUrlQuery(query, push) {
  const url = new URL(window.location.href);
  if (query) url.searchParams.set('q', query); else url.searchParams.delete('q');
  const next = url.pathname + url.search;
  if (next === window.location.pathname + window.location.search) return;
  if (push) window.history.pushState({}, '', next);
  else window.history.replaceState({}, '', next);
}

function beginSearchUI(query) {
  document.body.classList.add('searching');
  document.getElementById('intro').hidden = true;
  document.getElementById('results').hidden = false;
  document.getElementById('answer-card').hidden = true;
  document.getElementById('search-suggestion').hidden = true;
  document.getElementById('results-title').textContent = query;
  document.getElementById('result-count').textContent = 'Searching…';
  document.getElementById('copy-link-button').hidden = true;
  document.getElementById('show-more-button').hidden = true;
  document.getElementById('source-head').hidden = false;
  document.getElementById('results-footer').hidden = false;
  document.getElementById('source-total').textContent = '';
  document.getElementById('source-list').innerHTML = skeletonHTML();
  window.scrollTo({top: 0, behavior: 'smooth'});
}

async function fetchSearch(query, limit, signal) {
  const params = new URLSearchParams({q: query, limit: String(limit)});
  const response = await fetch('/api/search?' + params, {signal});
  let data;
  try {
    data = JSON.parse(await response.text());
  } catch {
    throw new Error('The local search server is not available.');
  }
  if (!response.ok || data.error) throw new Error(data.error || 'Search request failed.');
  return data;
}

async function staticFallback(query, limit) {
  if (typeof window.prismStaticSearch !== 'function') return null;
  try {
    return await window.prismStaticSearch(query, limit);
  } catch {
    return null;
  }
}

async function runSearch(raw, options = {}) {
  const push = options.push !== false;
  const query = String(raw || '').trim();
  if (!query) {
    toast('Enter a search or math expression first.');
    input.focus();
    return;
  }
  const mySeq = ++searchSeq;
  if (activeController) activeController.abort();
  activeController = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const signal = activeController ? activeController.signal : undefined;

  input.value = query;
  clearButton.style.display = 'block';
  currentQuery = query;
  currentLimit = options.limit || PAGE_SIZE;
  setUrlQuery(query, push);
  if (!options.append) beginSearchUI(query);

  try {
    let data = null;
    try {
      data = await fetchSearch(query, currentLimit, signal);
    } catch (error) {
      if (error && error.name === 'AbortError') return;
      data = await staticFallback(query, currentLimit);
      if (!data || (data.total === 0 && !data.answer && (data.errors || []).length)) {
        throw error;
      }
    }
    if (mySeq !== searchSeq) return;
    renderResults(data, {append: Boolean(options.append)});
    if (!options.append) {
      rememberSearch(query);
      document.getElementById('results-title').focus({preventScroll: true});
    }
  } catch (error) {
    if (mySeq !== searchSeq || (error && error.name === 'AbortError')) return;
    if (options.append) {
      toast('Could not load more results. Try again.');
      document.getElementById('show-more-button').hidden = false;
      document.getElementById('show-more-button').disabled = false;
      return;
    }
    document.getElementById('answer-card').hidden = true;
    document.getElementById('result-count').textContent = 'Offline';
    document.getElementById('source-list').innerHTML = '<div class="source-empty">Search is not reachable right now. Check your connection and try again.</div>';
  }
}

async function loadMore() {
  if (!currentQuery || currentLimit >= MAX_RESULTS) return;
  const button = document.getElementById('show-more-button');
  button.disabled = true;
  button.textContent = 'Loading…';
  const nextLimit = Math.min(currentLimit + PAGE_SIZE, MAX_RESULTS);
  await runSearch(currentQuery, {append: true, limit: nextLimit, push: false});
  button.disabled = false;
  button.textContent = 'Show more results';
}

async function runAskPrim() {
  const query = String(input.value || '').trim();
  if (!query) {
    toast('Enter a question first.');
    input.focus();
    return;
  }
  const mySeq = ++searchSeq;
  if (activeController) activeController.abort();
  activeController = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const signal = activeController ? activeController.signal : undefined;
  currentQuery = query;
  currentLimit = PAGE_SIZE;
  setUrlQuery(query, true);
  document.body.classList.add('searching');
  document.getElementById('intro').hidden = true;
  document.getElementById('results').hidden = false;
  document.getElementById('results-title').textContent = query;
  document.getElementById('result-count').textContent = 'Asking prim…';
  document.getElementById('copy-link-button').hidden = true;
  document.getElementById('show-more-button').hidden = true;
  document.getElementById('source-list').innerHTML = skeletonHTML();
  document.getElementById('source-head').hidden = true;
  document.getElementById('results-footer').hidden = true;
  document.getElementById('answer-card').hidden = true;
  window.scrollTo({top: 0, behavior: 'smooth'});
  try {
    const params = new URLSearchParams({q: query});
    const response = await fetch('/api/ask?' + params, {signal});
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error || 'prim request failed.');
    if (mySeq !== searchSeq) return;
    document.getElementById('result-count').textContent = '1 result';
    showAnswer({answer: data.answer, answer_source: data.answer.label});
    rememberSearch(query);
  } catch (error) {
    if (mySeq !== searchSeq || (error && error.name === 'AbortError')) return;
    if (typeof window.prismStaticAsk === 'function') {
      try {
        const answer = await window.prismStaticAsk(query);
        if (mySeq !== searchSeq) return;
        if (answer && answer.text) {
          document.getElementById('result-count').textContent = '1 result';
          showAnswer({answer, answer_source: answer.label});
          rememberSearch(query);
          return;
        }
      } catch (ignored) { /* fall through to the error message */ }
    }
    document.getElementById('answer-card').hidden = true;
    document.getElementById('result-count').textContent = 'prim unavailable';
    document.getElementById('source-list').innerHTML = `<div class="source-empty">${escapeHTML(error.message)}</div>`;
  }
}

/* ---------- Recents (stored locally, never sent anywhere) ---------- */

function loadRecents() {
  try {
    const parsed = JSON.parse(localStorage.getItem(RECENTS_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter(item => typeof item === 'string').slice(0, 8) : [];
  } catch {
    return [];
  }
}

function renderRecents() {
  const wrap = document.getElementById('recent-wrap');
  const box = document.getElementById('recent-chips');
  const recents = loadRecents();
  wrap.hidden = !recents.length;
  box.innerHTML = recents.map(item =>
    `<button type="button" class="chip" data-query="${escapeHTML(item)}">${escapeHTML(item)}</button>`).join(' ');
}

function rememberSearch(query) {
  try {
    const recents = [query, ...loadRecents().filter(item => item !== query)].slice(0, 8);
    localStorage.setItem(RECENTS_KEY, JSON.stringify(recents));
  } catch { /* storage unavailable: recents are optional */ }
  renderRecents();
}

function renderExamples() {
  const box = document.getElementById('example-chips');
  box.innerHTML = EXAMPLES.map(item =>
    `<button type="button" class="chip" data-query="${escapeHTML(item)}">${escapeHTML(item)}</button>`).join('');
}

/* ---------- Engine status pill ---------- */

async function loadStatus() {
  const pill = document.getElementById('engine-status');
  const text = document.getElementById('engine-status-text');
  try {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), 3000) : null;
    let response;
    try {
      response = await fetch('/api/status', {signal: controller ? controller.signal : undefined});
    } finally {
      if (timer) clearTimeout(timer);
    }
    if (!response.ok) throw new Error('no status');
    const data = await response.json();
    const count = data && data.index && data.index.doc_count;
    text.textContent = count ? `Index · ${Number(count).toLocaleString()} pages` : 'Prism Index';
  } catch {
    text.textContent = 'Static index';
  }
  pill.hidden = false;
}

/* ---------- Wiring ---------- */

document.getElementById('ask-prim-button').addEventListener('click', runAskPrim);

document.getElementById('search-form').addEventListener('submit', event => {
  event.preventDefault();
  runSearch(input.value);
});

document.getElementById('show-more-button').addEventListener('click', loadMore);

document.getElementById('copy-link-button').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(window.location.href);
    toast('Link copied to clipboard.');
  } catch {
    toast('Copy this page URL from the address bar.');
  }
});

document.addEventListener('click', event => {
  const chip = event.target.closest('[data-query]');
  if (chip) runSearch(chip.getAttribute('data-query'));
});

document.getElementById('recents-clear').addEventListener('click', () => {
  try { localStorage.removeItem(RECENTS_KEY); } catch { /* ignore */ }
  renderRecents();
});

input.addEventListener('input', () => {
  clearButton.style.display = input.value ? 'block' : 'none';
});

input.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    if (input.value) {
      input.value = '';
      clearButton.style.display = 'none';
    } else {
      input.blur();
    }
  }
});

document.addEventListener('keydown', event => {
  const target = event.target;
  const typing = target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable);
  if ((event.key === '/' && !typing && !event.metaKey && !event.ctrlKey && !event.altKey) ||
      ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k')) {
    event.preventDefault();
    input.focus();
    input.select();
  }
});

function goHome(push = true) {
  searchSeq += 1;
  if (activeController) activeController.abort();
  document.body.classList.remove('searching');
  document.getElementById('intro').hidden = false;
  document.getElementById('results').hidden = true;
  input.value = '';
  clearButton.style.display = 'none';
  setUrlQuery('', push);
  window.scrollTo({top: 0, behavior: 'smooth'});
}

document.querySelector('.brand')?.addEventListener('click', event => {
  event.preventDefault();
  goHome(true);
  input.focus();
});

clearButton.addEventListener('click', () => {
  input.value = '';
  clearButton.style.display = 'none';
  input.focus();
});

window.addEventListener('popstate', () => {
  const query = new URLSearchParams(window.location.search).get('q') || '';
  if (query) runSearch(query, {push: false});
  else goHome(false);
});

renderExamples();
renderRecents();
loadStatus();

const initialQuery = new URLSearchParams(window.location.search).get('q');
if (initialQuery) {
  runSearch(initialQuery, {push: false});
} else if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) {
  input.focus();
}
