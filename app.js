const input = document.getElementById('query-input');
const results = document.getElementById('results');
let toastTimer;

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

function showAnswer(data) {
  const card = document.getElementById('answer-card');
  const answer = data.answer;
  if (!answer || !answer.text) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  document.getElementById('answer-text').textContent = answer.text;
  document.getElementById('answer-citations').innerHTML = (answer.citations || []).map((cite, index) =>
    `<a href="${escapeHTML(safeLink(cite.url))}" target="_blank" rel="noopener noreferrer"><b>${index + 1}</b>${escapeHTML(cite.domain || cite.title || 'source')} ↗</a>`
  ).join('');
  document.getElementById('answer-note').textContent = answer.note || '';
}

function renderSource(doc, query) {
  const date = doc.published ? formatDate(doc.published) : formatDate(doc.fetched_at);
  const meta = [doc.domain, doc.provider, date].filter(Boolean).map(escapeHTML).join(' <span>·</span> ');
  const snippet = doc.snippet || doc.description || 'No snippet available.';
  return `<article class="source">
    <a class="source-title" href="${escapeHTML(safeLink(doc.url))}" target="_blank" rel="noopener noreferrer">${escapeHTML(doc.title || doc.url)} ↗</a>
    <p class="source-desc">${highlightTerms(snippet, query)}</p>
    <div class="source-meta">${meta}</div>
  </article>`;
}

function renderResults(data) {
  const docs = data.results || [];
  const isCalc = data.answer && data.answer.kind === 'calculation' && !docs.length;
  document.getElementById('result-count').textContent = isCalc ? '' : `${data.total} ${data.total === 1 ? 'result' : 'results'}`;
  if (data.query) document.getElementById('results-title').textContent = data.query;
  const suggestionNode = document.getElementById('search-suggestion');
  if (data.suggestion) {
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

  const list = document.getElementById('source-list');
  if (docs.length) {
    list.innerHTML = docs.map(doc => renderSource(doc, data.query)).join('');
    return;
  }
  if (data.answer && data.answer.kind === 'calculation') {
    list.innerHTML = '';
    return;
  }
  const errors = (data.errors || []).map(error => `${error.provider}: ${String(error.message || '').slice(0, 80)}`).join('; ');
  list.innerHTML = `<div class="source-empty">No results found${errors ? ` (${escapeHTML(errors)})` : ''}. Try different words or check the spelling.</div>`;
}

async function runSearch(raw) {
  const query = String(raw || '').trim();
  if (!query) {
    toast('Enter a search first.');
    input.focus();
    return;
  }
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
    renderResults(data);
  } catch (error) {
    let fallback = null;
    if (typeof window.prismStaticSearch === 'function') {
      try {
        fallback = await window.prismStaticSearch(query, 20);
      } catch (fallbackError) {
        fallback = null;
      }
    }
    if (fallback && (fallback.total > 0 || fallback.answer || !(fallback.errors || []).length)) {
      renderResults(fallback);
      return;
    }
    document.getElementById('answer-card').hidden = true;
    document.getElementById('result-count').textContent = 'Offline';
    document.getElementById('source-list').innerHTML = '<div class="source-empty">Search is not reachable right now. Check your connection and try again.</div>';
  }
}

document.getElementById('search-form').addEventListener('submit', event => {
  event.preventDefault();
  runSearch(input.value);
});

document.querySelector('.brand')?.addEventListener('click', () => {
  document.body.classList.remove('searching');
  results.hidden = true;
  input.value = '';
  input.focus();
});
