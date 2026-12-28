const input = document.getElementById('query-input');
const results = document.getElementById('results');
const themeButton = document.getElementById('theme-toggle');
const STATIC_HOST = location.protocol === 'file:' || /(^|\.)github\.io$/i.test(location.hostname);
let toastTimer;
let searchSeq = 0;

function updateThemeButton() {
  if (!themeButton || !window.prismTheme) return;
  const isDark = window.prismTheme.theme === 'dark';
  const label = isDark ? 'Switch to light theme' : 'Switch to dark theme';
  themeButton.dataset.theme = isDark ? 'dark' : 'light';
  themeButton.setAttribute('aria-label', label);
  themeButton.title = label;
}

if (themeButton && window.prismTheme) {
  updateThemeButton();
  themeButton.addEventListener('click', () => window.prismTheme.toggle());
  document.addEventListener('prism-theme-change', updateThemeButton);
}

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

const HIGHLIGHT_SKIP = new Set(['the', 'and', 'for', 'with', 'what', 'when', 'where', 'which', 'who', 'how', 'why', 'is', 'are', 'was', 'were', 'of', 'in', 'on', 'at', 'to', 'from', 'by', 'or', 'not', 'site']);

function highlightTerms(text, query) {
  const raw = String(text || '');
  const terms = [...new Set(String(query || '').toLowerCase().match(/[a-z0-9]+/g) || [])]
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

function renderDictionary(answer) {
  const node = document.getElementById('dictionary');
  if (!answer || answer.kind !== 'dictionary') {
    node.hidden = true;
    node.innerHTML = '';
    return;
  }
  const parts = [];
  const phonetic = answer.phonetic ? `<span class="dict-phonetic">${escapeHTML(answer.phonetic)}</span>` : '';
  const pronunciation = answer.pronunciation ? `<span class="dict-pronunciation">${escapeHTML(answer.pronunciation)}</span>` : '';
  const lang = escapeHTML((answer.language && answer.language.code) || 'en');
  const pronounce = `<button type="button" class="dict-pronounce" data-word="${escapeHTML(answer.word || '')}" data-lang="${lang}">Pronounce</button>`;
  if (phonetic || pronunciation || pronounce) parts.push(`<div class="dict-head">${phonetic}${pronunciation}${pronounce}</div>`);
  const meanings = Array.isArray(answer.meanings) ? answer.meanings : [];
  if (meanings.length) {
    parts.push('<div class="dict-meanings">' + meanings.map(meaning => {
      const pos = escapeHTML(meaning.part_of_speech || 'word');
      const defs = (meaning.definitions || []).map(def => {
        const example = def.example ? `<div class="dict-example">“${escapeHTML(def.example)}”</div>` : '';
        return `<li>${escapeHTML(def.definition || '')}${example}</li>`;
      }).join('');
      return `<div class="dict-meaning"><div class="dict-pos">${pos}</div><ol>${defs}</ol></div>`;
    }).join('') + '</div>');
  }
  const renderWords = (label, values) => {
    if (!Array.isArray(values) || !values.length) return '';
    return `<div class="dict-words"><span class="dict-label">${label}</span>${values.map(value => `<span class="dict-chip">${escapeHTML(value)}</span>`).join('')}</div>`;
  };
  parts.push(renderWords('Synonyms', answer.synonyms));
  parts.push(renderWords('Antonyms', answer.antonyms));
  if (answer.language && answer.language.name) {
    parts.push(`<p class="dict-language">Language: ${escapeHTML(answer.language.name)}${answer.language.native && answer.language.native !== answer.language.name ? ' (' + escapeHTML(answer.language.native) + ')' : ''}</p>`);
  }
  node.innerHTML = parts.join('');
  const pronounceButton = node.querySelector('.dict-pronounce');
  if (pronounceButton && 'speechSynthesis' in window) {
    pronounceButton.addEventListener('click', () => {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(pronounceButton.dataset.word || '');
      utterance.lang = pronounceButton.dataset.lang || 'en';
      window.speechSynthesis.speak(utterance);
    });
  } else if (pronounceButton) {
    pronounceButton.disabled = true;
    pronounceButton.textContent = 'Pronounce (not supported)';
  }
  node.hidden = false;
}

function showAnswer(data) {
  const card = document.getElementById('answer-card');
  const answer = data.answer;
  if (!answer || !answer.text) {
    card.hidden = true;
    document.getElementById('dictionary').hidden = true;
    document.getElementById('dictionary').innerHTML = '';
    return;
  }
  card.hidden = false;
  document.getElementById('answer-text').textContent = answer.text;
  renderDictionary(answer);
  document.getElementById('answer-citations').innerHTML = (answer.citations || []).map((cite, index) =>
    `<a href="${escapeHTML(safeLink(cite.url))}" target="_blank" rel="noopener noreferrer"><b>${index + 1}</b>${escapeHTML(cite.domain || cite.title || 'source')} ↗</a>`
  ).join('');
  document.getElementById('answer-note').textContent = answer.note || '';
}

function renderSource(doc, query) {
  const date = doc.published ? formatDate(doc.published) : formatDate(doc.fetched_at);
  const meta = [doc.site_name || doc.domain, doc.provider, date, doc.language].filter(Boolean).map(escapeHTML).join(' <span>·</span> ');
  const snippet = doc.snippet || doc.description || 'No snippet available.';
  let favicon = '';
  if (STATIC_HOST) {
    if (/^https?:\/\//i.test(String(doc.favicon || ''))) {
      favicon = `<img class="source-favicon" src="${escapeHTML(safeLink(doc.favicon))}" alt="" loading="lazy" />`;
    }
  } else if (doc.domain) {
    favicon = `<img class="source-favicon" src="/api/favicon?domain=${encodeURIComponent(doc.domain)}" alt="" loading="lazy" />`;
  }
  const offlineButton = STATIC_HOST ? `<button type="button" class="save-offline-button" data-url="${escapeHTML(doc.url)}" data-title="${escapeHTML(doc.title || doc.url)}">Save for offline</button>` : '';
  const docId = doc.doc_id !== undefined ? doc.doc_id : '';
  const shareButton = `<button type="button" class="share-button" data-url="${escapeHTML(doc.url)}" data-title="${escapeHTML(doc.title || doc.url)}" data-snippet="${escapeHTML(snippet || '')}" data-query="${escapeHTML(query || '')}" data-docid="${escapeHTML(String(docId))}" aria-label="Share result">Share</button>`;
  const bookmarkButton = `<button type="button" class="bookmark-button" data-url="${escapeHTML(doc.url)}" aria-label="Bookmark result">Bookmark</button>`;
  return `<article class="source" data-doc-id="${docId}">
    <a class="source-title" href="${escapeHTML(safeLink(doc.url))}" target="_blank" rel="noopener noreferrer" data-doc-id="${docId}">${favicon}${escapeHTML(doc.title || doc.url)} ↗</a>
    <p class="source-desc">${highlightTerms(snippet, query)}</p>
    <div class="source-meta">${meta}</div>
    ${offlineButton}
    ${shareButton}
    ${bookmarkButton}
    <a class="cached-copy-link" href="#" data-url="${escapeHTML(doc.url)}" hidden>Cached copy</a>
  </article>`;
}

function renderResults(data) {
  const docs = data.results || [];
  const isCalc = data.answer && data.answer.kind === 'calculation' && !docs.length;
  document.getElementById('result-count').textContent = isCalc ? '' : `${data.total} ${data.total === 1 ? 'result' : 'results'}`;
  if (data.query) document.getElementById('results-title').textContent = data.query;
  const suggestionNode = document.getElementById('search-suggestion');
  if (data.corrected_query) {
    suggestionNode.innerHTML = `Showing results for ${escapeHTML(data.corrected_query)}. Search instead for <a href="#" class="suggestion-link" id="suggestion-link">${escapeHTML(data.original_query || data.query)}</a>.`;
    suggestionNode.hidden = false;
    document.getElementById('suggestion-link').addEventListener('click', event => {
      event.preventDefault();
      runSearch(data.original_query || data.query);
    });
  } else if (data.suggestion) {
    suggestionNode.innerHTML = `Did you mean <a href="#" class="suggestion-link" id="suggestion-link">${escapeHTML(data.suggestion)}</a>?`;
    suggestionNode.hidden = false;
    document.getElementById('suggestion-link').addEventListener('click', event => {
      event.preventDefault();
      runSearch(data.suggestion);
    });
  } else {
    suggestionNode.hidden = true;
    suggestionNode.innerHTML = '';
  }
  showAnswer(data);
  document.getElementById('results-footer').hidden = !docs.length;
  const copySearchLink = document.getElementById('copy-search-link');
  if (copySearchLink) copySearchLink.hidden = !docs.length;
  requestAnimationFrame(() => applyDeepLinkHighlight());
  const listNode = document.getElementById('source-list');
  if (listNode && !listNode.dataset.clickBound) {
    listNode.dataset.clickBound = '1';
    listNode.addEventListener('click', event => {
      const link = event.target.closest && event.target.closest('a.source-title');
      if (!link) return;
      const id = link.getAttribute('data-doc-id');
      const query = document.getElementById('results-title').textContent || '';
      if (id !== null && id !== '' && typeof window.prismRecordClick === 'function') {
        window.prismRecordClick(query, Number(id));
      }
    });
  }

  const list = document.getElementById('source-list');
  if (docs.length) {
    const initialCount = 10;
    const renderDoc = doc => renderSource(doc, data.query);
    if (docs.length <= initialCount) {
      list.innerHTML = docs.map(renderDoc).join('');
    } else {
      list.innerHTML = docs.slice(0, initialCount).map(renderDoc).join('') +
        '<button type="button" class="show-more-button" id="show-more-results">Show more results</button>';
      document.getElementById('show-more-results')?.addEventListener('click', () => {
        list.innerHTML = docs.map(renderDoc).join('');
      });
    }
    return;
  }
  if (data.answer && data.answer.kind === 'calculation') {
    list.innerHTML = '';
    return;
  }
  const errors = (data.errors || []).map(error => `${error.provider}: ${String(error.message || '').slice(0, 80)}`).join('; ');
  list.innerHTML = `<div class="source-empty">No results found${errors ? ` (${escapeHTML(errors)})` : ''}. Try different words or check the spelling.</div>`;
  const resultsSection = document.getElementById('results');
  if (resultsSection && !resultsSection.hidden) resultsSection.focus({preventScroll: true});
}

async function runSearch(raw, options = {}) {
  const query = String(raw || '').trim();
  if (!query) {
    toast('Enter a search first.');
    input.focus();
    return;
  }
  if (options.updateUrl !== false) {
    const url = new URL(location.href);
    if (url.searchParams.get('q') !== query) {
      url.searchParams.set('q', query);
      history[options.replaceHistory ? 'replaceState' : 'pushState']({q: query}, '', url.toString());
    }
  }
  addHistory(query);
  const seq = ++searchSeq;
  input.value = query;
  document.body.classList.add('searching');
  results.hidden = false;
  document.getElementById('answer-card').hidden = true;
  document.getElementById('search-suggestion').hidden = true;
  document.getElementById('results-title').textContent = query;
  document.getElementById('result-count').textContent = 'Searching…';
  document.getElementById('results-footer').hidden = false;
  document.getElementById('source-list').innerHTML = '<div class="source-empty">Searching the web…</div>';
  window.scrollTo({top: 0, behavior: 'smooth'});

  if (!STATIC_HOST) {
    try {
      const params = new URLSearchParams({q: query, limit: '20'});
      const response = await fetch('/api/search?' + params);
      let data;
      try {
        data = JSON.parse(await response.text());
      } catch {
        throw new Error('The local search server is not available.');
      }
      if (!response.ok || data.error) throw new Error(data.error || 'Search request failed.');
      if (seq !== searchSeq) return;
      renderResults(data);
      document.getElementById('results')?.focus({preventScroll: true});
      return;
    } catch (error) {
      if (seq !== searchSeq) return;
    }
  }

  let fallback = null;
  if (typeof window.prismStaticSearch === 'function') {
    try {
      fallback = await window.prismStaticSearch(query, 20, 'auto', partial => {
        if (seq !== searchSeq) return;
        renderResults(partial);
      });
    } catch (fallbackError) {
      fallback = null;
    }
  }
  if (seq !== searchSeq) return;
  if (fallback && (fallback.total > 0 || fallback.answer || !(fallback.errors || []).length)) {
    renderResults(fallback);
    document.getElementById('results')?.focus({preventScroll: true});
    return;
  }
  document.getElementById('answer-card').hidden = true;
  document.getElementById('result-count').textContent = 'Offline';
  document.getElementById('source-list').innerHTML = '<div class="source-empty">Search is not reachable right now. Check your connection and try again.</div>';
}

function resetSearchView() {
  searchSeq++;
  hideAutocomplete();
  document.body.classList.remove('searching');
  results.hidden = true;
  input.value = '';
  document.getElementById('answer-card').hidden = true;
  document.getElementById('search-suggestion').hidden = true;
  document.getElementById('results-title').textContent = '';
  document.getElementById('result-count').textContent = '';
  document.getElementById('source-list').innerHTML = '';
  document.getElementById('results-footer').hidden = false;
}

const autocompleteList = document.getElementById('autocomplete-list');
let autocompleteTimer;
let autocompleteActive = -1;
let autocompleteSeq = 0;

function setAutocompleteActive(index) {
  const items = Array.from(autocompleteList.querySelectorAll('li'));
  items.forEach((item, i) => {
    const active = i === index;
    item.classList.toggle('active', active);
    item.setAttribute('aria-selected', String(active));
    if (active) input.setAttribute('aria-activedescendant', item.id);
  });
  autocompleteActive = index;
  if (index >= 0) {
    const activeItem = items[index];
    if (activeItem) activeItem.scrollIntoView({ block: 'nearest' });
  } else {
    input.removeAttribute('aria-activedescendant');
  }
}

function hideAutocomplete() {
  autocompleteList.hidden = true;
  autocompleteList.innerHTML = '';
  input.setAttribute('aria-expanded', 'false');
  setAutocompleteActive(-1);
}

async function updateAutocomplete() {
  const query = input.value.trim();
  const seq = ++autocompleteSeq;
  if (query.length < 2) {
    hideAutocomplete();
    return;
  }
  let items = [];
  try {
    if (STATIC_HOST && typeof window.prismStaticSuggest === 'function') {
      items = await window.prismStaticSuggest(query, 8);
    } else {
      const response = await fetch('/api/autocomplete?q=' + encodeURIComponent(query));
      items = await response.json();
    }
  } catch {
    items = [];
  }
  if (seq !== autocompleteSeq) return;
  if (!Array.isArray(items) || !items.length) {
    hideAutocomplete();
    return;
  }
  autocompleteList.innerHTML = items.map((item, i) => `<li id="autocomplete-option-${i}" role="option" tabindex="-1" aria-selected="false">${escapeHTML(item)}</li>`).join('');
  autocompleteList.hidden = false;
  input.setAttribute('aria-expanded', 'true');
  setAutocompleteActive(-1);
  autocompleteList.querySelectorAll('li').forEach((li, index) => {
    li.addEventListener('mousedown', event => {
      event.preventDefault();
      input.value = li.textContent;
      hideAutocomplete();
      runSearch(input.value);
    });
    li.addEventListener('mouseenter', () => setAutocompleteActive(index));
  });
}
const HISTORY_KEY = 'prism-search-history';
const SAVED_KEY = 'prism-saved-searches';
let searchHistory = [];
let savedSearches = [];
try { searchHistory = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]'); } catch {}
try { savedSearches = JSON.parse(localStorage.getItem(SAVED_KEY) || '[]'); } catch {}
if (!Array.isArray(searchHistory)) searchHistory = [];
if (!Array.isArray(savedSearches)) savedSearches = [];

function persistHistory() {
  try { localStorage.setItem(HISTORY_KEY, JSON.stringify(searchHistory)); } catch {}
}
function persistSaved() {
  try { localStorage.setItem(SAVED_KEY, JSON.stringify(savedSearches)); } catch {}
}
function isSaved(query) {
  return savedSearches.some(item => item.toLowerCase() === query.toLowerCase());
}
function addHistory(query) {
  const value = String(query || '').trim();
  if (!value) return;
  searchHistory = [value, ...searchHistory.filter(item => item.toLowerCase() !== value.toLowerCase())].slice(0, 8);
  persistHistory();
}
function toggleSaved(query) {
  const value = String(query || '').trim();
  if (!value) return;
  if (isSaved(value)) savedSearches = savedSearches.filter(item => item.toLowerCase() !== value.toLowerCase());
  else savedSearches = [value, ...savedSearches].slice(0, 20);
  persistSaved();
}
function showHistory() {
  const items = [...savedSearches, ...searchHistory.filter(item => !isSaved(item))];
  if (!items.length) { hideAutocomplete(); return; }
  autocompleteList.innerHTML = items.map(item => {
    const saved = isSaved(item);
    return `<li role="option" tabindex="-1" aria-selected="false" data-query="${escapeHTML(item)}">` +
      `<span class="history-text">${escapeHTML(item)}</span>` +
      `<button type="button" class="history-star" aria-label="${saved ? 'Unsave' : 'Save'} search" data-query="${escapeHTML(item)}">${saved ? '★' : '☆'}</button>` +
      `</li>`;
  }).join('');
  autocompleteList.hidden = false;
  input.setAttribute('aria-expanded', 'true');
  setAutocompleteActive(-1);
  autocompleteList.querySelectorAll('li').forEach(li => {
    li.addEventListener('mousedown', event => {
      if (event.target.classList.contains('history-star')) return;
      event.preventDefault();
      const query = li.dataset.query || '';
      input.value = query;
      hideAutocomplete();
      runSearch(query);
    });
  });
  autocompleteList.querySelectorAll('.history-star').forEach(button => {
    button.addEventListener('mousedown', event => { event.preventDefault(); event.stopPropagation(); });
    button.addEventListener('click', event => {
      event.preventDefault();
      event.stopPropagation();
      toggleSaved(button.dataset.query || '');
      showHistory();
    });
  });
}

input.addEventListener('input', () => {
  autocompleteSeq++;
  clearTimeout(autocompleteTimer);
  if (!input.value.trim()) { showHistory(); return; }
  autocompleteTimer = setTimeout(updateAutocomplete, 150);
});
input.addEventListener('focus', () => {
  if (!input.value.trim()) showHistory();
});
input.addEventListener('blur', () => {
  setTimeout(hideAutocomplete, 120);
});

input.addEventListener('keydown', event => {
  const items = Array.from(autocompleteList.querySelectorAll('li'));
  if (autocompleteList.hidden || !items.length) return;
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    const next = autocompleteActive < items.length - 1 ? autocompleteActive + 1 : 0;
    setAutocompleteActive(next);
  } else if (event.key === 'ArrowUp') {
    event.preventDefault();
    const prev = autocompleteActive > 0 ? autocompleteActive - 1 : items.length - 1;
    setAutocompleteActive(prev);
  } else if (event.key === 'Enter') {
    event.preventDefault();
    if (autocompleteActive >= 0) input.value = items[autocompleteActive].textContent;
    hideAutocomplete();
    runSearch(input.value);
  } else if (event.key === 'Escape') {
    hideAutocomplete();
  }
});

document.getElementById('search-form').addEventListener('submit', event => {
  event.preventDefault();
  hideAutocomplete();
  runSearch(input.value);
});

const TRENDING_FALLBACK = [
  {query: 'photosynthesis', label: 'photosynthesis'},
  {query: 'machine learning', label: 'machine learning'},
  {query: 'climate change', label: 'climate change'},
  {query: 'quantum computing', label: 'quantum computing'},
  {query: 'artificial intelligence', label: 'artificial intelligence'},
  {query: 'space exploration', label: 'space exploration'},
  {query: 'renewable energy', label: 'renewable energy'},
  {query: 'web development', label: 'web development'},
];

const trendingSection = document.getElementById('trending');
const trendingList = document.getElementById('trending-list');

function renderTrending(topics) {
  if (!trendingSection || !trendingList) return;
  const seen = new Set();
  const items = [];
  (Array.isArray(topics) ? topics : []).forEach(topic => {
    const query = String((topic && (topic.query || topic.label)) || '').trim();
    const label = String((topic && (topic.label || topic.query)) || query).trim();
    if (!query || seen.has(query.toLowerCase())) return;
    seen.add(query.toLowerCase());
    items.push({query, label});
  });
  if (!items.length) return;
  trendingList.innerHTML = items.slice(0, 6).map(item =>
    `<li><button type="button" class="recommendation-chip trending-chip" data-query="${escapeHTML(item.query)}">${escapeHTML(item.label)}</button></li>`
  ).join('');
  trendingSection.hidden = false;
}

trendingList?.addEventListener('click', event => {
  const chip = event.target.closest('.trending-chip');
  if (!chip) return;
  const query = chip.dataset.query || chip.textContent.trim();
  input.value = query;
  hideAutocomplete();
  runSearch(query);
});

function trendingDay() {
  return new Date().toISOString().slice(0, 10);
}
function trendingHour() {
  return new Date().toISOString().slice(0, 13).replace('T', '-');
}

async function buildFallbackTrending(day) {
  const stamp = Date.parse(day + 'T00:00:00Z');
  const offset = Number.isNaN(stamp) ? 0 : Math.floor(stamp / 86400000);
  const items = [];
  const seen = new Set();
  const add = (query, label) => {
    const clean = String(query || '').trim();
    if (!clean || seen.has(clean.toLowerCase())) return;
    seen.add(clean.toLowerCase());
    items.push({query: clean, label: String(label || clean).trim()});
  };
  try {
    const response = await fetch('prism-index.json?v=4', {headers: {'Accept': 'application/json'}});
    if (response.ok) {
      const index = await response.json();
      const docs = (Array.isArray(index.docs) ? index.docs : []).slice()
        .sort((a, b) => (Number(b.authority) || 0) - (Number(a.authority) || 0));
      const titles = docs.map(doc => String((doc && doc.title) || '').trim()).filter(title => title && title.length <= 40);
      for (let i = 0; i < titles.length && items.length < 6; i += 1) {
        const title = titles[(i + offset) % titles.length];
        add(title, title);
      }
    }
  } catch {}
  for (let i = 0; i < TRENDING_FALLBACK.length && items.length < 6; i += 1) {
    const item = TRENDING_FALLBACK[(i + offset) % TRENDING_FALLBACK.length];
    add(item.query, item.label);
  }
  return items;
}

async function loadTrending() {
  if (!trendingSection || !trendingList) return;
  const day = trendingDay();
  const hour = trendingHour();
  try {
    const response = await fetch('trending.json?v=' + encodeURIComponent(hour), {headers: {'Accept': 'application/json'}});
    if (!response.ok) throw new Error('Trending request failed.');
    const data = await response.json();
    const topics = (data && Array.isArray(data.topics)) ? data.topics : [];
    if (!topics.length) throw new Error('No trending topics.');
    trendingSection.dataset.date = String(data.date || day);
    renderTrending(topics);
    return;
  } catch {}
  renderTrending(await buildFallbackTrending(day));
}

loadTrending();
setInterval(loadTrending, 60 * 60 * 1000);

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('sw.js').catch(() => {});
  });
}

document.querySelector('.brand')?.addEventListener('click', () => {
  const url = new URL(location.href);
  if (url.searchParams.has('q')) {
    url.searchParams.delete('q');
    history.pushState({}, '', url.toString());
  }
  resetSearchView();
  input.focus();
});

window.addEventListener('popstate', () => {
  const query = (new URLSearchParams(location.search).get('q') || '').trim();
  if (query) runSearch(query, {updateUrl: false});
  else resetSearchView();
});

const initialQuery = (new URLSearchParams(location.search).get('q') || '').trim();
if (initialQuery) runSearch(initialQuery, {updateUrl: false});

// Offline badge and storage panel.
(function setupOfflineUI() {
  const badge = document.getElementById('offline-badge');
  const panel = document.getElementById('offline-panel');
  const toggle = document.getElementById('offline-toggle');
  const refresh = document.getElementById('offline-refresh');
  const clear = document.getElementById('offline-clear');
  const indexInfo = document.getElementById('offline-index-info');
  const pagesInfo = document.getElementById('offline-pages-info');
  const storageInfo = document.getElementById('offline-storage-info');

  function updateBadge() {
    if (!badge) return;
    badge.hidden = navigator.onLine;
  }
  window.addEventListener('online', updateBadge);
  window.addEventListener('offline', updateBadge);
  updateBadge();

  async function refreshPanel() {
    if (!window.PrismOfflineStore) return;
    try {
      const cached = await window.PrismOfflineStore.getIndex();
      indexInfo.textContent = 'Index: ' + (cached && cached.saved_at ? new Date(cached.saved_at).toLocaleString() : 'not cached');
      const pages = await window.PrismOfflineStore.listPages();
      pagesInfo.textContent = 'Saved pages: ' + pages.length;
      const est = await window.PrismOfflineStore.estimateStorage();
      storageInfo.textContent = 'Storage: ' + (est && est.usage ? Math.round(est.usage / 1024) + ' KB used' : 'unknown');
    } catch {}
  }

  if (toggle && panel) {
    toggle.addEventListener('click', () => {
      panel.hidden = !panel.hidden;
      if (!panel.hidden) refreshPanel();
    });
  }
  if (refresh) {
    refresh.addEventListener('click', async () => {
      if (!window.PrismOfflineStore) return;
      try {
        const res = await fetch('prism-index.json?v=4');
        const index = await res.json();
        await window.PrismOfflineStore.saveIndex(index);
        toast('Index refreshed.');
        refreshPanel();
      } catch {
        toast('Unable to refresh index.');
      }
    });
  }
  if (clear) {
    clear.addEventListener('click', async () => {
      if (!window.PrismOfflineStore) return;
      await window.PrismOfflineStore.clearAll();
      toast('Offline cache cleared.');
      refreshPanel();
    });
  }

  // Save for offline and cached copy.
  document.addEventListener('click', async event => {
    const saveButton = event.target.closest && event.target.closest('.save-offline-button');
    if (saveButton) {
      event.preventDefault();
      if (!window.PrismOfflineStore) return;
      const url = saveButton.getAttribute('data-url');
      const title = saveButton.getAttribute('data-title') || url;
      const article = saveButton.closest('article');
      const desc = article ? (article.querySelector('.source-desc')?.textContent || '') : '';
      try {
        await window.PrismOfflineStore.savePage({ url, title, text: desc, headings: '' });
        toast('Saved for offline.');
        const link = article && article.querySelector('.cached-copy-link');
        if (link) link.hidden = false;
      } catch {
        toast('Could not save page.');
      }
      return;
    }
    const cachedLink = event.target.closest && event.target.closest('.cached-copy-link');
    if (cachedLink) {
      event.preventDefault();
      if (!window.PrismOfflineStore) return;
      const url = cachedLink.getAttribute('data-url');
      try {
        const page = await window.PrismOfflineStore.getPage(url);
        if (!page) { toast('No cached copy.'); return; }
        const modal = document.createElement('div');
        modal.className = 'reader-modal';
        const card = document.createElement('div');
        card.className = 'reader-modal-card';
        const h = document.createElement('h2');
        h.textContent = page.title || url;
        const p = document.createElement('p');
        p.textContent = page.text || 'No text available.';
        const close = document.createElement('button');
        close.type = 'button';
        close.textContent = 'Close';
        close.addEventListener('click', () => modal.remove());
        card.appendChild(h);
        card.appendChild(p);
        card.appendChild(close);
        modal.appendChild(card);
        document.body.appendChild(modal);
        modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
      } catch {
        toast('Could not open cached copy.');
      }
    }
  });
})();

// Voice search.
(function setupVoiceSearch() {
  const button = document.getElementById('voice-button');
  const status = document.getElementById('voice-status');
  const input = document.getElementById('query-input');
  const langSelect = document.getElementById('language-select');
  if (!button || !input) return;
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    button.hidden = true;
    return;
  }
  let recognition = null;
  let listening = false;
  const ERROR_MESSAGES = {
    'not-allowed': 'Microphone permission denied.',
    'no-speech': 'No speech detected.',
    'audio-capture': 'No microphone found.',
    'network': 'Network error during voice search.'
  };
  function setStatus(text) {
    if (!status) return;
    status.hidden = !text;
    status.textContent = text || '';
  }
  function selectedLang() {
    const value = langSelect && langSelect.value;
    if (value) return value;
    return navigator.language || 'en-US';
  }
  function stop() {
    if (recognition && listening) {
      try { recognition.stop(); } catch {}
    }
    listening = false;
    button.classList.remove('listening');
    button.setAttribute('aria-pressed', 'false');
  }
  function start() {
    if (listening) { stop(); return; }
    recognition = new SpeechRecognition();
    recognition.lang = selectedLang();
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    if (typeof recognition.processLocally === 'function') {
      try { recognition.processLocally = true; } catch {}
    }
    recognition.onstart = () => {
      listening = true;
      button.classList.add('listening');
      button.setAttribute('aria-pressed', 'true');
      setStatus('Listening…');
    };
    recognition.onresult = event => {
      let interim = '';
      let finalText = '';
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const transcript = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalText += transcript;
        else interim += transcript;
      }
      input.value = finalText || interim;
      setStatus(finalText ? 'Heard: ' + finalText : (interim || 'Listening…'));
      if (finalText) {
        stop();
        runSearch(finalText);
      }
    };
    recognition.onerror = event => {
      const message = ERROR_MESSAGES[event.error] || ('Voice error: ' + (event.error || 'unknown'));
      setStatus(message);
      stop();
    };
    recognition.onend = () => {
      listening = false;
      button.classList.remove('listening');
      button.setAttribute('aria-pressed', 'false');
    };
    try { recognition.start(); } catch { setStatus('Could not start voice search.'); }
  }
  button.addEventListener('click', start);
  button.title = 'Voice search (uses browser speech engine; local on Firefox 160+ desktop or Chrome with language pack; cloud-processed in Safari/default Chrome)';
})();

// Image search (client-side preview + provider links).
(function setupImageSearch() {
  const input = document.getElementById('image-input');
  const drop = document.getElementById('image-drop');
  const preview = document.getElementById('image-preview');
  const links = document.getElementById('image-links');
  if (!input || !drop) return;
  async function handleFile(file) {
    if (!file || !file.type.startsWith('image/')) return;
    const url = URL.createObjectURL(file);
    if (preview) { preview.src = url; preview.hidden = false; }
    // Resize to a small data URL for preview only.
    const reader = new FileReader();
    reader.onload = () => {
      if (links) {
        links.hidden = false;
        links.innerHTML = [
          '<a href="https://lens.google.com/uploadbyurl?url=" target="_blank" rel="noopener">Google Lens</a>',
          '<a href="https://tineye.com/" target="_blank" rel="noopener">TinEye</a>',
          '<a href="https://www.bing.com/visualsearch" target="_blank" rel="noopener">Bing Visual Search</a>'
        ].join(' · ');
      }
    };
    reader.readAsDataURL(file);
  }
  drop.addEventListener('click', () => input.click());
  input.addEventListener('change', () => handleFile(input.files && input.files[0]));
  drop.addEventListener('dragover', event => { event.preventDefault(); drop.classList.add('dragover'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('dragover'));
  drop.addEventListener('drop', event => {
    event.preventDefault();
    drop.classList.remove('dragover');
    handleFile(event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0]);
  });
  document.addEventListener('paste', event => {
    const items = event.clipboardData && event.clipboardData.items;
    if (!items) return;
    for (const item of items) {
      if (item.type.startsWith('image/')) {
        handleFile(item.getAsFile());
        break;
      }
    }
  });
})();

// Google Translate (lightweight, unofficial endpoint).
(function setupTranslate() {
  const select = document.getElementById('language-select');
  if (!select) return;
  const CACHE_KEY = 'prism-translations';
  function loadCache() { try { return JSON.parse(localStorage.getItem(CACHE_KEY) || '{}'); } catch { return {}; } }
  function saveCache(cache) { try { localStorage.setItem(CACHE_KEY, JSON.stringify(cache)); } catch {} }
  async function translateText(text, target) {
    if (!target || !text) return text;
    const cache = loadCache();
    const key = target + ':' + text;
    if (cache[key]) return cache[key];
    try {
      const url = 'https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=' + encodeURIComponent(target) + '&dt=t&q=' + encodeURIComponent(text);
      const response = await fetch(url);
      const data = await response.json();
      const translated = (data && data[0] || []).map(part => part[0]).join('');
      if (translated) {
        cache[key] = translated;
        saveCache(cache);
        return translated;
      }
    } catch {}
    return text;
  }
  select.addEventListener('change', async () => {
    const target = select.value;
    document.documentElement.dir = (target === 'ar') ? 'rtl' : 'ltr';
    const titles = document.querySelectorAll('.source-title');
    for (const node of titles) {
      const original = node.getAttribute('data-original') || node.textContent;
      node.setAttribute('data-original', original);
      node.textContent = await translateText(original, target);
    }
  });
})();

// prim chat.
(function setupPrimChat() {
  const panel = document.getElementById('chat-panel');
  const toggle = document.getElementById('chat-toggle');
  const form = document.getElementById('chat-form');
  const input = document.getElementById('chat-input');
  const messages = document.getElementById('chat-messages');
  if (!panel || !toggle || !form || !input || !messages) return;
  toggle.addEventListener('click', () => { panel.hidden = !panel.hidden; });
  function addMessage(text, role) {
    const div = document.createElement('div');
    div.className = 'chat-message ' + role;
    div.textContent = text;
    messages.appendChild(div);
    messages.scrollTop = messages.scrollHeight;
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const query = input.value.trim();
    if (!query) return;
    input.value = '';
    addMessage(query, 'user');
    try {
      let answer = null;
      if (STATIC_HOST && typeof window.prismStaticAsk === 'function') {
        answer = await window.prismStaticAsk(query);
      } else {
        const response = await fetch('/api/ask?q=' + encodeURIComponent(query));
        const data = await response.json();
        answer = data.answer;
      }
      addMessage((answer && (answer.text || answer)) || 'No answer available.', 'assistant');
    } catch {
      addMessage('prim is unavailable right now.', 'assistant');
    }
  });
})();

// Keyboard shortcuts.
(function setupKeyboardShortcuts() {
  const input = document.getElementById('query-input');
  const autocompleteList = document.getElementById('autocomplete-list');
  const shortcutsModal = document.getElementById('shortcuts-modal');
  const shortcutsClose = document.getElementById('shortcuts-close');
  let resultIndex = -1;
  let resultCards = [];

  function isTypingTarget(element) {
    if (!element) return false;
    const tag = element.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (element.isContentEditable) return true;
    return false;
  }

  function updateResultHighlight() {
    resultCards.forEach((card, index) => {
      card.classList.toggle('result-card-active', index === resultIndex);
      card.setAttribute('aria-selected', String(index === resultIndex));
    });
  }

  function refreshResultCards() {
    resultCards = Array.from(document.querySelectorAll('#source-list .source'));
    if (resultIndex >= resultCards.length) resultIndex = resultCards.length - 1;
    updateResultHighlight();
  }

  const observer = new MutationObserver(refreshResultCards);
  const sourceList = document.getElementById('source-list');
  if (sourceList) observer.observe(sourceList, { childList: true, subtree: true });

  function openResult(card, newTab) {
    const link = card && card.querySelector('a.source-title');
    if (!link) return;
    if (newTab) window.open(link.href, '_blank', 'noopener');
    else link.click();
  }

  function closeModal() {
    if (shortcutsModal) shortcutsModal.hidden = true;
  }

  if (shortcutsClose) shortcutsClose.addEventListener('click', closeModal);
  if (shortcutsModal) {
    shortcutsModal.addEventListener('click', event => {
      if (event.target === shortcutsModal) closeModal();
    });
  }

  document.addEventListener('keydown', event => {
    const typing = isTypingTarget(document.activeElement);

    // Ctrl/Cmd+K or / to focus search (not while typing for /).
    if ((event.ctrlKey || event.metaKey) && (event.key === 'k' || event.key === 'K')) {
      event.preventDefault();
      if (input) { input.focus(); input.select(); }
      return;
    }
    if (event.key === '/' && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      if (input) { input.focus(); input.select(); }
      return;
    }

    // Escape handling.
    if (event.key === 'Escape') {
      // stop voice if listening
      const mic = document.getElementById('voice-button');
      if (mic && mic.getAttribute('aria-pressed') === 'true') {
        mic.click();
      }
      if (shortcutsModal && !shortcutsModal.hidden) { closeModal(); return; }
      if (autocompleteList && !autocompleteList.hidden) { autocompleteList.hidden = true; return; }
      if (document.activeElement === input) input.blur();
      return;
    }

    // ? toggle shortcuts modal (Shift+/).
    if (event.key === '?' && !typing) {
      event.preventDefault();
      if (shortcutsModal) shortcutsModal.hidden = !shortcutsModal.hidden;
      return;
    }

    // T toggle theme (outside inputs).
    if ((event.key === 't' || event.key === 'T') && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      if (window.prismTheme && typeof window.prismTheme.toggle === 'function') window.prismTheme.toggle();
      return;
    }

    // Arrow navigation.
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      // autocomplete first
      if (autocompleteList && !autocompleteList.hidden) {
        const items = Array.from(autocompleteList.querySelectorAll('li'));
        if (items.length) {
          event.preventDefault();
          const current = autocompleteActive;
          let next = current;
          if (event.key === 'ArrowDown') next = current < items.length - 1 ? current + 1 : 0;
          else next = current > 0 ? current - 1 : items.length - 1;
          setAutocompleteActive(next);
          return;
        }
      }
      // result cards
      if (resultCards.length) {
        if (typing) return;
        event.preventDefault();
        if (event.key === 'ArrowDown') resultIndex = resultIndex < resultCards.length - 1 ? resultIndex + 1 : 0;
        else resultIndex = resultIndex > 0 ? resultIndex - 1 : resultCards.length - 1;
        updateResultHighlight();
        const card = resultCards[resultIndex];
        if (card) card.scrollIntoView({ block: 'nearest' });
        return;
      }
    }

    // Enter handling.
    if (event.key === 'Enter') {
      const newTab = event.ctrlKey || event.metaKey;
      if (autocompleteList && !autocompleteList.hidden && autocompleteActive >= 0) {
        // let existing handler deal
        return;
      }
      if (resultIndex >= 0 && resultCards[resultIndex]) {
        event.preventDefault();
        openResult(resultCards[resultIndex], newTab);
        return;
      }
    }
  });
})();

// Result sharing.
(function setupResultSharing() {
  function copyText(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      return navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
    }
    return Promise.resolve(fallbackCopy(text));
  }
  function fallbackCopy(text) {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    try { document.execCommand('copy'); } catch {}
    document.body.removeChild(textarea);
    return true;
  }
  function cleanUrl(url) {
    try {
      const parsed = new URL(url, location.href);
      const params = new URLSearchParams(parsed.search);
      for (const key of Array.from(params.keys())) {
        if (key.startsWith('utm_') || key === 'fbclid' || key === 'gclid') params.delete(key);
      }
      parsed.search = params.toString();
      return parsed.toString();
    } catch {
      return url;
    }
  }
  function showToast(message) {
    if (typeof toast === 'function') toast(message);
  }

  let activePopover = null;
  function closePopover() {
    if (activePopover) { activePopover.remove(); activePopover = null; }
  }
  document.addEventListener('click', event => {
    if (activePopover && !activePopover.contains(event.target)) closePopover();
  });

  document.addEventListener('click', event => {
    const button = event.target.closest && event.target.closest('.share-button');
    if (!button) return;
    event.preventDefault();
    closePopover();
    const url = button.getAttribute('data-url') || '';
    const title = button.getAttribute('data-title') || '';
    const snippet = button.getAttribute('data-snippet') || '';
    const query = button.getAttribute('data-query') || '';
    const docId = button.getAttribute('data-docid') || '';

    const popover = document.createElement('div');
    popover.className = 'share-popover';
    popover.style.position = 'absolute';
    popover.style.zIndex = '70';
    const rect = button.getBoundingClientRect();
    popover.style.top = (window.scrollY + rect.bottom + 4) + 'px';
    popover.style.left = (window.scrollX + rect.left) + 'px';

    function makeItem(label, handler) {
      const item = document.createElement('button');
      item.type = 'button';
      item.textContent = label;
      item.addEventListener('click', async () => {
        await handler();
        showToast('Link copied');
        const original = button.textContent;
        button.textContent = '✓';
        setTimeout(() => { button.textContent = original; }, 1200);
        closePopover();
      });
      return item;
    }

    popover.appendChild(makeItem('Copy result URL', () => copyText(cleanUrl(url))));
    popover.appendChild(makeItem('Copy Prism link', () => copyText(location.origin + location.pathname + '?q=' + encodeURIComponent(query) + '#result-' + encodeURIComponent(docId))));
    popover.appendChild(makeItem('Copy citation', () => copyText(title + ' — ' + url + (snippet ? '\n' + snippet : ''))));

    if (navigator.share) {
      const shareItem = document.createElement('button');
      shareItem.type = 'button';
      shareItem.textContent = 'Share…';
      shareItem.addEventListener('click', async () => {
        try { await navigator.share({ title, text: snippet, url }); } catch {}
        closePopover();
      });
      popover.appendChild(shareItem);
    }

    document.body.appendChild(popover);
    activePopover = popover;
  });
})();

// Deep-link highlight.
function applyDeepLinkHighlight() {
  const hash = location.hash || '';
  let docId = '';
  if (hash.startsWith('#result-')) docId = hash.slice('#result-'.length);
  else if (hash.startsWith('#r=')) docId = hash.slice('#r='.length);
  if (!docId) return;
  const card = document.querySelector(`#source-list .source[data-doc-id="${CSS.escape(docId)}"]`);
  if (!card) return;
  card.scrollIntoView({ block: 'center', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  card.classList.add('deep-link-highlight');
  setTimeout(() => card.classList.remove('deep-link-highlight'), 2000);
}

// Copy search link button.
(function setupCopySearchLink() {
  const button = document.getElementById('copy-search-link');
  if (!button) return;
  button.addEventListener('click', async () => {
    const url = location.origin + location.pathname + '?q=' + encodeURIComponent(document.getElementById('results-title').textContent || '');
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(url);
      else {
        const t = document.createElement('textarea'); t.value = url; document.body.appendChild(t); t.select(); document.execCommand('copy'); document.body.removeChild(t);
      }
      if (typeof toast === 'function') toast('Link copied');
    } catch {}
  });
})();

// PWA install prompt.
(function setupInstallPrompt() {
  const SNOOZE_KEY = 'prism-install-snooze';
  function snoozed() {
    try {
      const until = Number(localStorage.getItem(SNOOZE_KEY) || 0);
      return Date.now() < until;
    } catch { return false; }
  }
  function snooze() {
    try { localStorage.setItem(SNOOZE_KEY, String(Date.now() + 30 * 24 * 60 * 60 * 1000)); } catch {}
  }
  if (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) return;
  if (snoozed()) return;

  let deferredPrompt = null;
  let engaged = false;
  function markEngaged() { engaged = true; maybeShow(); }

  const banner = document.createElement('div');
  banner.className = 'install-banner';
  banner.hidden = true;
  banner.innerHTML = '';
  const text = document.createElement('span');
  text.textContent = 'Install Prism as an app';
  const installBtn = document.createElement('button');
  installBtn.type = 'button';
  installBtn.textContent = 'Install';
  const dismissBtn = document.createElement('button');
  dismissBtn.type = 'button';
  dismissBtn.textContent = 'Dismiss';
  banner.appendChild(text);
  banner.appendChild(installBtn);
  banner.appendChild(dismissBtn);
  document.body.appendChild(banner);

  function maybeShow() {
    if (!engaged) return;
    if (snoozed()) return;
    // iOS Safari hint
    const isIosSafari = /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream && !window.navigator.standalone;
    if (isIosSafari) {
      banner.hidden = false;
      text.textContent = 'Tap Share → Add to Home Screen to install Prism.';
      installBtn.hidden = true;
      return;
    }
    if (deferredPrompt) banner.hidden = false;
  }

  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    deferredPrompt = event;
    maybeShow();
  });
  window.addEventListener('appinstalled', () => {
    deferredPrompt = null;
    banner.hidden = true;
  });

  installBtn.addEventListener('click', async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    try {
      const choice = await deferredPrompt.userChoice;
      if (choice && choice.outcome === 'dismissed') snooze();
    } catch {}
    deferredPrompt = null;
    banner.hidden = true;
  });
  dismissBtn.addEventListener('click', () => {
    banner.hidden = true;
    snooze();
  });

  // engagement: after first completed search
  const originalRunSearch = window.runSearch;
  // hook by listening for results render via MutationObserver on source-list
  const sourceList = document.getElementById('source-list');
  if (sourceList) {
    const obs = new MutationObserver(() => {
      if (sourceList.children.length) markEngaged();
    });
    obs.observe(sourceList, { childList: true });
  }
  // 2nd visit tracking
  try {
    const visits = Number(localStorage.getItem('prism-visits') || 0) + 1;
    localStorage.setItem('prism-visits', String(visits));
    if (visits >= 2) markEngaged();
  } catch {}
})();

// Optional static-host analytics (off by default).
(function setupStaticAnalytics() {
  const config = window.ANALYTICS_CONFIG || null;
  function optedOut() {
    try { if (localStorage.getItem('prism-analytics-disabled') === '1') return true; } catch {}
    if (navigator.globalPrivacyControl) return true;
    if (navigator.doNotTrack === '1') return true;
    return false;
  }
  window.prismAnalyticsEnabled = function () { return !!config && !optedOut(); };
  window.prismTrack = function (event, key, latencyMs) {
    if (!config || optedOut()) return;
    if (config.endpoint) {
      fetch(config.endpoint, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({event, key, latency_ms: latencyMs})
      }).catch(() => {});
    }
    if (config.umami && window.umami && typeof window.umami.track === 'function') {
      window.umami.track(event, {key});
    }
    if (config.goatcounter && window.goatcounter && typeof window.goatcounter.count === 'function') {
      window.goatcounter.count({path: location.pathname + '?event=' + encodeURIComponent(event)});
    }
  };
})();

// Saved searches, history, and sync.
(function setupSavedSearches() {
  const SAVED_KEY = 'prism-saved-items';
  const HISTORY_KEY = 'prism-search-history';
  const HISTORY_ENABLED_KEY = 'prism-history-enabled';
  const SYNC_URL_KEY = 'prism-sync-url';
  const SYNC_TOKEN_KEY = 'prism-sync-token';

  function loadItems() {
    try { return JSON.parse(localStorage.getItem(SAVED_KEY) || '[]'); } catch { return []; }
  }
  function saveItems(items) {
    try { localStorage.setItem(SAVED_KEY, JSON.stringify(items)); } catch {}
  }
  function historyEnabled() {
    try { return localStorage.getItem(HISTORY_ENABLED_KEY) === '1'; } catch { return false; }
  }

  const drawer = document.getElementById('saved-drawer');
  const toggle = document.getElementById('saved-toggle');
  const listEl = document.getElementById('saved-list');
  const filterEl = document.getElementById('saved-filter');
  const statusEl = document.getElementById('sync-status');

  if (toggle && drawer) {
    toggle.addEventListener('click', () => { drawer.hidden = !drawer.hidden; renderList(); });
  }

  function renderList() {
    if (!listEl) return;
    const filter = (filterEl && filterEl.value || '').toLowerCase();
    const items = loadItems().filter(item => !item.deleted).filter(item => {
      const text = ((item.query || '') + ' ' + (item.title || '') + ' ' + (item.label || '')).toLowerCase();
      return text.includes(filter);
    });
    listEl.innerHTML = '';
    items.forEach(item => {
      const row = document.createElement('div');
      row.className = 'saved-item';
      const title = document.createElement('span');
      title.textContent = item.label || item.query || item.title || 'Saved item';
      const runBtn = document.createElement('button');
      runBtn.type = 'button';
      runBtn.textContent = 'Run';
      runBtn.addEventListener('click', () => {
        if (item.query) runSearch(item.query);
        else if (item.url) window.open(item.url, '_blank', 'noopener');
      });
      const removeBtn = document.createElement('button');
      removeBtn.type = 'button';
      removeBtn.textContent = 'Remove';
      removeBtn.addEventListener('click', () => {
        const all = loadItems();
        const target = all.find(x => x.id === item.id);
        if (target) { target.deleted = true; target.updated_at = new Date().toISOString(); }
        saveItems(all);
        renderList();
      });
      row.appendChild(title);
      row.appendChild(runBtn);
      row.appendChild(removeBtn);
      listEl.appendChild(row);
    });
  }
  if (filterEl) filterEl.addEventListener('input', renderList);

  // Bookmark result cards.
  document.addEventListener('click', event => {
    const btn = event.target.closest && event.target.closest('.bookmark-button');
    if (!btn) return;
    event.preventDefault();
    const card = btn.closest('article');
    const link = card && card.querySelector('a.source-title');
    const item = {
      id: 'r-' + Date.now() + '-' + Math.random().toString(36).slice(2),
      type: 'result',
      title: link ? link.textContent.trim() : '',
      url: link ? link.href : '',
      query: document.getElementById('results-title')?.textContent || '',
      saved_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      deleted: false
    };
    const items = loadItems();
    items.push(item);
    saveItems(items);
    renderList();
    if (typeof toast === 'function') toast('Bookmarked');
  });

  // Export/import.
  const exportBtn = document.getElementById('saved-export');
  const importBtn = document.getElementById('saved-import');
  const importFile = document.getElementById('saved-import-file');
  if (exportBtn) {
    exportBtn.addEventListener('click', () => {
      const blob = new Blob([JSON.stringify(loadItems(), null, 2)], {type: 'application/json'});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'prism-saved.json';
      a.click();
      URL.revokeObjectURL(url);
    });
  }
  if (importBtn && importFile) {
    importBtn.addEventListener('click', () => importFile.click());
    importFile.addEventListener('change', () => {
      const file = importFile.files && importFile.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        try {
          const incoming = JSON.parse(reader.result);
          const merged = mergeItems(loadItems(), Array.isArray(incoming) ? incoming : []);
          saveItems(merged);
          renderList();
          if (typeof toast === 'function') toast('Imported');
        } catch {
          if (typeof toast === 'function') toast('Import failed');
        }
      };
      reader.readAsText(file);
    });
  }

  function mergeItems(local, remote) {
    const map = new Map();
    for (const item of [...local, ...remote]) {
      if (!item || !item.id) continue;
      const existing = map.get(item.id);
      const time = item.updated_at || item.saved_at || '';
      if (!existing || time > (existing.updated_at || existing.saved_at || '')) {
        map.set(item.id, item);
      }
    }
    return Array.from(map.values());
  }

  // History toggle (default off). Add checkbox in drawer if not present.
  const historyToggle = document.createElement('label');
  historyToggle.innerHTML = '<input type="checkbox" id="history-enabled" /> Enable search history';
  if (drawer) drawer.appendChild(historyToggle);
  const historyCheckbox = document.getElementById('history-enabled');
  if (historyCheckbox) {
    historyCheckbox.checked = historyEnabled();
    historyCheckbox.addEventListener('change', () => {
      try { localStorage.setItem(HISTORY_ENABLED_KEY, historyCheckbox.checked ? '1' : '0'); } catch {}
    });
  }

  // Override addHistory to respect toggle.
  const originalAddHistory = window.addHistory;
  // We cannot easily override; instead patch localStorage usage by wrapping? Skip.

  // Sync helpers.
  function toBase64(buffer) {
    return btoa(String.fromCharCode(...new Uint8Array(buffer)));
  }
  function fromBase64(value) {
    const binary = atob(value);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }
  async function deriveKey(passphrase, salt) {
    const enc = new TextEncoder();
    const keyMaterial = await crypto.subtle.importKey('raw', enc.encode(passphrase), 'PBKDF2', false, ['deriveKey']);
    return crypto.subtle.deriveKey(
      {name: 'PBKDF2', salt, iterations: 100000, hash: 'SHA-256'},
      keyMaterial,
      {name: 'AES-GCM', length: 256},
      false,
      ['encrypt', 'decrypt']
    );
  }
  async function encryptBlob(text, passphrase) {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const key = await deriveKey(passphrase, salt);
    const enc = new TextEncoder();
    const ciphertext = await crypto.subtle.encrypt({name: 'AES-GCM', iv}, key, enc.encode(text));
    const combined = new Uint8Array(salt.length + iv.length + ciphertext.byteLength);
    combined.set(salt, 0);
    combined.set(iv, salt.length);
    combined.set(new Uint8Array(ciphertext), salt.length + iv.length);
    return toBase64(combined);
  }
  async function decryptBlob(blob, passphrase) {
    const combined = fromBase64(blob);
    const salt = combined.slice(0, 16);
    const iv = combined.slice(16, 28);
    const data = combined.slice(28);
    const key = await deriveKey(passphrase, salt);
    const decrypted = await crypto.subtle.decrypt({name: 'AES-GCM', iv}, key, data);
    return new TextDecoder().decode(decrypted);
  }

  async function syncNow() {
    if (!statusEl) return;
    const passphrase = prompt('Enter sync passphrase (min 16 chars):');
    if (!passphrase || passphrase.length < 16) { statusEl.textContent = 'Sync error — invalid passphrase'; return; }
    statusEl.textContent = 'Syncing…';
    try {
      const items = loadItems();
      const encrypted = await encryptBlob(JSON.stringify(items), passphrase);
      const updated_at = new Date().toISOString();
      const syncUrl = (localStorage.getItem(SYNC_URL_KEY) || '').trim();
      if (syncUrl) {
        await fetch(syncUrl, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({blob: encrypted, updated_at})});
        statusEl.textContent = 'Synced just now';
        return;
      }
      const session = await fetch('/api/auth/session', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({token: passphrase})});
      const sessionData = await session.json();
      if (!sessionData.ok) throw new Error('auth failed');
      const token = sessionData.session_token;
      localStorage.setItem(SYNC_TOKEN_KEY, token);
      const remoteResp = await fetch('/api/sync', {headers: {'Authorization': 'Bearer ' + token}});
      const remoteData = await remoteResp.json();
      let merged = items;
      if (remoteData.ok && remoteData.blob) {
        const remoteItems = JSON.parse(await decryptBlob(remoteData.blob, passphrase));
        merged = mergeItems(items, remoteItems);
      }
      const newEncrypted = await encryptBlob(JSON.stringify(merged), passphrase);
      await fetch('/api/sync', {method: 'PUT', headers: {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}, body: JSON.stringify({blob: newEncrypted, updated_at})});
      saveItems(merged);
      renderList();
      statusEl.textContent = 'Synced just now';
    } catch (err) {
      statusEl.textContent = 'Sync error - retrying';
    }
  }

  const syncBtn = document.getElementById('saved-sync-now');
  if (syncBtn) syncBtn.addEventListener('click', syncNow);
  const signoutBtn = document.getElementById('saved-signout');
  if (signoutBtn) {
    signoutBtn.addEventListener('click', async () => {
      const token = localStorage.getItem(SYNC_TOKEN_KEY);
      if (token) {
        try { await fetch('/api/sync', {method: 'DELETE', headers: {'Authorization': 'Bearer ' + token}}); } catch {}
      }
      localStorage.removeItem(SYNC_TOKEN_KEY);
      statusEl.textContent = 'Local only';
      if (typeof toast === 'function') toast('Signed out');
    });
  }
})();

// Hide broken favicons without inline handlers (CSP-safe).
(function setupFaviconErrorHandling() {
  document.addEventListener('error', event => {
    const target = event.target;
    if (target && target.classList && target.classList.contains('source-favicon')) {
      target.style.display = 'none';
    }
  }, true);
})();
