const input = document.getElementById('query-input');
const clearButton = document.getElementById('clear-button');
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
  return `<article class="source">
    <a class="source-title" href="${escapeHTML(safeLink(doc.url))}" target="_blank" rel="noopener noreferrer">${escapeHTML(doc.title || doc.url)} ↗</a>
    <p class="source-desc">${highlightTerms(snippet, query)}</p>
    <div class="source-meta">${meta}</div>
  </article>`;
}

function renderResults(data) {
  const docs = data.results || [];
  document.getElementById('result-count').textContent = `${data.total} ${data.total === 1 ? 'result' : 'results'}`;
  document.getElementById('source-total').textContent = docs.length ? `(${docs.length})` : '';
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
  document.getElementById('source-head').hidden = !docs.length;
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
    toast('Enter a search or math expression first.');
    input.focus();
    return;
  }
  input.value = query;
  clearButton.style.display = 'block';
  document.body.classList.add('searching');
  document.getElementById('intro').hidden = true;
  document.getElementById('results').hidden = false;
  document.getElementById('answer-card').hidden = true;
  document.getElementById('search-suggestion').hidden = true;
  document.getElementById('results-title').textContent = query;
  document.getElementById('result-count').textContent = 'Searching…';
  document.getElementById('source-head').hidden = false;
  document.getElementById('results-footer').hidden = false;
  document.getElementById('source-total').textContent = '';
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

async function runAskPrim() {
  const query = String(input.value || '').trim();
  if (!query) {
    toast('Enter a question first.');
    input.focus();
    return;
  }
  document.body.classList.add('searching');
  document.getElementById('intro').hidden = true;
  document.getElementById('results').hidden = false;
  document.getElementById('results-title').textContent = query;
  document.getElementById('result-count').textContent = 'Asking prim…';
  document.getElementById('source-list').innerHTML = '';
  document.getElementById('source-head').hidden = true;
  document.getElementById('results-footer').hidden = true;
  document.getElementById('answer-card').hidden = true;
  window.scrollTo({top: 0, behavior: 'smooth'});
  try {
    const params = new URLSearchParams({q: query});
    const response = await fetch('/api/ask?' + params);
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error || 'prim request failed.');
    document.getElementById('result-count').textContent = '1 result';
    showAnswer({answer: data.answer, answer_source: data.answer.label});
  } catch (error) {
    if (typeof window.prismStaticAsk === 'function') {
      try {
        const answer = await window.prismStaticAsk(query);
        if (answer && answer.text) {
          document.getElementById('result-count').textContent = '1 result';
          showAnswer({answer, answer_source: answer.label});
          return;
        }
      } catch (ignored) { /* fall through to the error message */ }
    }
    document.getElementById('answer-card').hidden = true;
    document.getElementById('result-count').textContent = 'prim unavailable';
    document.getElementById('source-list').innerHTML = `<div class="source-empty">${escapeHTML(error.message)}</div>`;
  }
}

document.getElementById('ask-prim-button').addEventListener('click', runAskPrim);

document.getElementById('search-form').addEventListener('submit', event => {
  event.preventDefault();
  runSearch(input.value);
});

input.addEventListener('input', () => {
  clearButton.style.display = input.value ? 'block' : 'none';
});

document.querySelector('.brand')?.addEventListener('click', event => {
  event.preventDefault();
  document.body.classList.remove('searching');
  document.getElementById('intro').hidden = false;
  document.getElementById('results').hidden = true;
  input.value = '';
  clearButton.style.display = 'none';
  window.scrollTo({top: 0, behavior: 'smooth'});
});

clearButton.addEventListener('click', () => {
  input.value = '';
  clearButton.style.display = 'none';
  input.focus();
});


