const input = document.getElementById('query-input');
const results = document.getElementById('results');
const themeButton = document.getElementById('theme-toggle');
const STATIC_HOST = location.protocol === 'file:' || /(^|\.)github\.io$/i.test(location.hostname);
let toastTimer;
let searchSeq = 0;
let renderedQuery = '';
let currentOverview = null;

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

const PRIVACY_KEY = 'prism-privacy-shield';
const privacyButton = document.getElementById('privacy-toggle');
function readPrivacyShield() {
  try { return localStorage.getItem(PRIVACY_KEY) !== '0'; } catch { return true; }
}
let privacyShield = false;
function privacyEnabled() { return privacyShield; }
window.prismPrivacyEnabled = privacyEnabled;
if (privacyShield) {
  try {
    localStorage.removeItem('prism-search-history');
    localStorage.removeItem('prism-clicks');
  } catch {}
}

function updatePrivacyButton() {
  if (!privacyButton) return;
  privacyButton.setAttribute('aria-pressed', String(privacyShield));
  privacyButton.setAttribute('aria-label', privacyShield ? 'Turn privacy shield off' : 'Turn privacy shield on');
  privacyButton.title = privacyShield
    ? 'Privacy shield on: local search only. No history, no external AI, no trackers.'
    : 'Privacy shield off: AI Overview and history are on. Click to protect your searches.';
  privacyButton.classList.toggle('is-off', !privacyShield);
}

function clearPrivateTraces() {
  try {
    localStorage.removeItem('prism-search-history');
    localStorage.removeItem('prism-clicks');
    localStorage.removeItem('prism-visits');
  } catch {}
  if (typeof window.prismResetLearnedRankings === 'function') window.prismResetLearnedRankings();
  searchHistory = [];
  const url = new URL(location.href);
  if (url.searchParams.has('q')) {
    url.searchParams.delete('q');
    history.replaceState({}, '', url.toString());
  }
}

if (privacyButton) {
  updatePrivacyButton();
  privacyButton.addEventListener('click', () => {
    privacyShield = !privacyShield;
    try { localStorage.setItem(PRIVACY_KEY, privacyShield ? '1' : '0'); } catch {}
    updatePrivacyButton();
    if (privacyShield) {
      clearPrivateTraces();
      hideAutocomplete();
      toast('Privacy shield on. Searches stay on this device.');
    } else {
      toast('Privacy shield off. AI answers and history are on.');
    }
  });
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
  const terms = [...new Set(String(query || '').toLowerCase().match(/[\p{L}\p{N}]+(?:\+\+|#)?/gu) || [])]
    .filter(term => term.length > 1 && !HIGHLIGHT_SKIP.has(term))
    .sort((a, b) => b.length - a.length);
  if (!terms.length) return escapeHTML(raw);
  const pattern = new RegExp(terms.map(term => '(?<![\\p{L}\\p{N}_])' + term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\p{L}\\p{N}_])').join('|'), 'giu');
  return raw.split(pattern).map((part, index) => index % 2 ? `<mark>${escapeHTML(part)}</mark>` : escapeHTML(part)).join('');
}

function toast(message) {
  const node = document.getElementById('toast');
  node.textContent = message;
  node.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove('show'), 2600);
}

function renderDictionary(answer, node = document.getElementById('dictionary')) {
  if (!node) return;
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

function renderOverviewText(raw, sources) {
  const byId = new Map((sources || []).map(source => [Number(source.id), source]));
  const escaped = escapeHTML(raw || '');
  return escaped.replace(/\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]/g, (match, digits) => {
    const ids = digits.split(',').map(item => Number(item.trim())).filter(id => byId.has(id));
    if (!ids.length) return '';
    return ids.map(id => {
      const source = byId.get(id);
      const href = safeLink(source.url);
      const title = escapeHTML(source.title || source.domain || ('Source ' + id));
      return `<a class="citation-badge" href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer" data-cite-id="${id}" title="${title}">[${id}]</a>`;
    }).join(' ');
  });
}

function renderOverviewSections(sections, sources) {
  return (Array.isArray(sections) ? sections : []).map(section => {
    if (!section || typeof section !== 'object') return '';
    if (section.type === 'bullets' && Array.isArray(section.items) && section.items.length) {
      return '<ul class="overview-bullets">' + section.items.map(item =>
        `<li>${renderOverviewText(item, sources)}</li>`).join('') + '</ul>';
    }
    if (section.type === 'table' && Array.isArray(section.headers) && section.headers.length && Array.isArray(section.rows)) {
      const head = section.headers.map(cell => `<th scope="col">${escapeHTML(cell || '')}</th>`).join('');
      const rows = section.rows.map(row => '<tr>' + (Array.isArray(row) ? row : []).map(cell =>
        `<td>${renderOverviewText(cell || '', sources)}</td>`).join('') + '</tr>').join('');
      return `<div class="overview-table-wrap"><table class="overview-table"><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>`;
    }
    return '';
  }).join('');
}

function overviewFavicon(domain) {
  if (!domain) return '';
  const src = STATIC_HOST
    ? 'https://www.google.com/s2/favicons?domain=' + encodeURIComponent(domain) + '&sz=32'
    : '/api/favicon?domain=' + encodeURIComponent(domain);
  return `<img class="overview-source-favicon" src="${escapeHTML(src)}" alt="" loading="lazy" onerror="this.hidden=true" />`;
}

function renderOverviewSources(sources) {
  return (Array.isArray(sources) ? sources : []).map((source, index) => {
    const id = Number(source.id) || index + 1;
    const href = safeLink(source.url);
    const title = source.title || source.domain || ('Source ' + id);
    const domain = source.domain || '';
    const snippet = source.snippet ? `<p class="overview-source-snippet">${escapeHTML(source.snippet)}</p>` : '';
    return `<article class="overview-source-card" role="listitem" data-source-id="${id}" id="overview-source-${id}">
      <a class="overview-source-link" href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer" title="${escapeHTML(source.url || '')}">
        <span class="overview-source-badge">[${id}]</span>${overviewFavicon(domain)}
        <span class="overview-source-text">
          <span class="overview-source-title">${escapeHTML(title)}</span>
          <span class="overview-source-domain">${escapeHTML(domain)}</span>
        </span>
      </a>${snippet}
    </article>`;
  }).join('');
}

function highlightOverviewSource(id) {
  const card = document.getElementById('overview-source-' + Number(id));
  if (!card) return;
  document.querySelectorAll('.overview-source-card.is-highlighted').forEach(node => node.classList.remove('is-highlighted'));
  card.classList.add('is-highlighted');
  card.scrollIntoView({behavior: 'smooth', block: 'nearest', inline: 'center'});
}

function resetOverviewFollowup() {
  const thread = document.getElementById('overview-thread');
  if (thread) {
    thread.innerHTML = '';
    thread.dataset.active = '0';
  }
  const form = document.getElementById('overview-followup-form');
  if (form) form.reset();
}

function appendOverviewMessage(role, content, useOverviewText) {
  const thread = document.getElementById('overview-thread');
  if (!thread) return null;
  const node = document.createElement('div');
  node.className = 'overview-message ' + role;
  if (useOverviewText) node.innerHTML = renderOverviewText(content, currentOverview ? currentOverview.sources : []);
  else node.textContent = content;
  thread.appendChild(node);
  thread.dataset.active = '1';
  return node;
}

async function submitOverviewFollowup(event) {
  event.preventDefault();
  const inputNode = document.getElementById('overview-followup-input');
  const form = document.getElementById('overview-followup-form');
  if (!inputNode || !currentOverview) return;
  const question = inputNode.value.trim();
  if (!question) {
    inputNode.focus();
    return;
  }
  inputNode.value = '';
  appendOverviewMessage('user', question, false);
  const pending = appendOverviewMessage('assistant pending', 'Thinking…', false);
  if (form) form.querySelector('button')?.setAttribute('disabled', 'disabled');
  try {
    const response = await fetch('/api/ai-overview/followup', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        query: currentOverview.query,
        question,
        summary: currentOverview.summary,
        sources: currentOverview.sources,
      }),
    });
    let data = {};
    try {
      data = JSON.parse(await response.text());
    } catch {
      data = {};
    }
    if (!response.ok || !data.ok || !data.answer || !data.answer.text) {
      throw new Error(data.error || 'Follow-up is unavailable right now.');
    }
    if (pending) {
      pending.className = 'overview-message assistant';
      pending.innerHTML = renderOverviewText(data.answer.text, data.answer.sources || data.answer.citations || currentOverview.sources);
    }
  } catch (error) {
    if (pending) {
      pending.className = 'overview-message assistant';
      pending.textContent = (error && error.message) ? error.message : 'Follow-up is unavailable right now.';
    }
  } finally {
    if (form) form.querySelector('button')?.removeAttribute('disabled');
    const thread = document.getElementById('overview-thread');
    if (thread) thread.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  }
}

function renderExtraAnswer(answer, source) {
  const card = document.getElementById('answer-card-extra');
  if (!card) return;
  if (!answer || !answer.text) {
    card.hidden = true;
    delete card.dataset.kind;
    return;
  }
  const kindNode = document.getElementById('answer-extra-kind');
  const textNode = document.getElementById('answer-extra-text');
  const dictNode = document.getElementById('answer-extra-dictionary');
  const citationsNode = document.getElementById('answer-extra-citations');
  const noteNode = document.getElementById('answer-extra-note');
  card.hidden = false;
  card.dataset.kind = answer.kind || '';
  if (kindNode) {
    const label = answer.label || source || (answer.kind === 'ai' ? 'AI summary' : '');
    kindNode.textContent = label;
    kindNode.hidden = !label;
  }
  if (textNode) {
    textNode.hidden = !answer.text;
    textNode.textContent = answer.text || '';
  }
  renderDictionary(answer, dictNode);
  const citations = (Array.isArray(answer.sources) && answer.sources.length)
    ? answer.sources
    : (answer.citations || []);
  if (citationsNode) {
    citationsNode.innerHTML = citations.map((cite, index) => {
      const title = cite.title || cite.domain || 'source';
      const domain = cite.domain && cite.domain !== title
        ? ` <span class="answer-source-domain">${escapeHTML(cite.domain)}</span>`
        : '';
      return `<a href="${escapeHTML(safeLink(cite.url))}" target="_blank" rel="noopener noreferrer" title="${escapeHTML(cite.url || '')}"><b>${index + 1}</b>${escapeHTML(title)}${domain} ↗</a>`;
    }).join('');
    citationsNode.hidden = !citations.length;
  }
  if (noteNode) noteNode.textContent = answer.note || '';
}

function showAnswer(data) {
  const card = document.getElementById('answer-card');
  const answer = data.answer;
  const kindNode = document.getElementById('answer-kind');
  const summaryNode = document.getElementById('answer-summary');
  const sectionsNode = document.getElementById('answer-sections');
  const textNode = document.getElementById('answer-text');
  const legacyCitations = document.getElementById('answer-citations');
  const sourcesNode = document.getElementById('answer-sources');
  const sourcesHead = document.getElementById('answer-sources-head');
  const followup = document.getElementById('overview-followup');
  const overview = data.ai_overview && data.ai_overview.summary ? data.ai_overview : null;
  const isOverview = Boolean(overview) || Boolean(answer && answer.kind === 'ai_overview' && answer.text);
  if ((!answer || !answer.text) && !isOverview) {
    card.hidden = true;
    delete card.dataset.kind;
    currentOverview = null;
    if (kindNode) {
      kindNode.hidden = true;
      kindNode.textContent = '';
    }
    if (summaryNode) { summaryNode.hidden = true; summaryNode.innerHTML = ''; }
    if (sectionsNode) { sectionsNode.hidden = true; sectionsNode.innerHTML = ''; }
    if (sourcesNode) { sourcesNode.hidden = true; sourcesNode.innerHTML = ''; }
    if (sourcesHead) sourcesHead.hidden = true;
    if (followup) followup.hidden = true;
    document.getElementById('dictionary').hidden = true;
    document.getElementById('dictionary').innerHTML = '';
    renderExtraAnswer(null);
    return;
  }
  card.hidden = false;
  if (isOverview) {
    const view = overview || {
      query: data.query || '',
      summary: answer.summary || answer.text || '',
      sections: answer.sections || [],
      sources: answer.sources || answer.citations || [],
    };
    const sources = Array.isArray(view.sources) ? view.sources : [];
    const summary = view.summary || (answer && answer.text) || '';
    const sections = view.sections || (answer && answer.sections) || [];
    card.dataset.kind = 'ai_overview';
    if (kindNode) {
      kindNode.textContent = (answer && answer.label) || 'AI Overview';
      kindNode.hidden = false;
    }
    if (textNode) {
      textNode.hidden = true;
      textNode.textContent = '';
    }
    if (legacyCitations) {
      legacyCitations.hidden = true;
      legacyCitations.innerHTML = '';
    }
    document.getElementById('dictionary').hidden = true;
    document.getElementById('dictionary').innerHTML = '';
    if (summaryNode) {
      summaryNode.hidden = !summary;
      summaryNode.innerHTML = renderOverviewText(summary, sources);
    }
    if (sectionsNode) {
      const sectionsHtml = renderOverviewSections(sections, sources);
      sectionsNode.innerHTML = sectionsHtml;
      sectionsNode.hidden = !sectionsHtml;
    }
    if (sourcesNode) {
      const sourcesHtml = renderOverviewSources(sources);
      sourcesNode.innerHTML = sourcesHtml;
      sourcesNode.hidden = !sourcesHtml;
      if (sourcesHead) sourcesHead.hidden = !sourcesHtml;
    }
    document.getElementById('answer-note').textContent = (answer && answer.note) || view.note || '';
    currentOverview = {
      query: view.query || data.query || '',
      summary,
      sources: sources.map(source => ({
        id: source.id,
        title: source.title,
        url: source.url,
        domain: source.domain,
        snippet: source.snippet || '',
      })),
    };
    resetOverviewFollowup();
    if (followup) followup.hidden = STATIC_HOST;
    const secondary = data.secondary_answer
      || (answer && answer.kind !== 'ai_overview' ? answer : null);
    const secondarySource = data.secondary_answer_source
      || (answer && answer.kind !== 'ai_overview' ? data.answer_source : '');
    renderExtraAnswer(secondary, secondarySource);
    return;
  }
  renderExtraAnswer(null);
  currentOverview = null;
  card.dataset.kind = answer.kind || '';
  if (kindNode) {
    const label = answer.kind === 'ai' ? (answer.label || 'AI summary') : '';
    kindNode.textContent = label;
    kindNode.hidden = !label;
  }
  if (summaryNode) { summaryNode.hidden = true; summaryNode.innerHTML = ''; }
  if (sectionsNode) { sectionsNode.hidden = true; sectionsNode.innerHTML = ''; }
  if (sourcesNode) { sourcesNode.hidden = true; sourcesNode.innerHTML = ''; }
  if (sourcesHead) sourcesHead.hidden = true;
  if (followup) followup.hidden = true;
  if (textNode) {
    textNode.hidden = false;
    textNode.textContent = answer.text;
  }
  renderDictionary(answer);
  const citations = (Array.isArray(answer.sources) && answer.sources.length)
    ? answer.sources
    : (answer.citations || []);
  if (legacyCitations) {
    legacyCitations.hidden = false;
    legacyCitations.innerHTML = citations.map((cite, index) => {
      const title = cite.title || cite.domain || 'source';
      const domain = cite.domain && cite.domain !== title
        ? ` <span class="answer-source-domain">${escapeHTML(cite.domain)}</span>`
        : '';
      return `<a href="${escapeHTML(safeLink(cite.url))}" target="_blank" rel="noopener noreferrer" title="${escapeHTML(cite.url || '')}"><b>${index + 1}</b>${escapeHTML(title)}${domain} ↗</a>`;
    }).join('');
  }
  document.getElementById('answer-note').textContent = answer.note || '';
}

const answerCardNode = document.getElementById('answer-card');
if (answerCardNode) {
  answerCardNode.addEventListener('click', event => {
    const badge = event.target.closest && event.target.closest('.citation-badge');
    if (badge) highlightOverviewSource(badge.dataset.citeId);
  });
}
document.getElementById('overview-followup-form')?.addEventListener('submit', submitOverviewFollowup);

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
  const docId = doc.doc_id !== undefined ? doc.doc_id : '';
  const shareButton = `<button type="button" class="share-button" data-url="${escapeHTML(doc.url)}" data-title="${escapeHTML(doc.title || doc.url)}" data-snippet="${escapeHTML(snippet || '')}" data-query="${escapeHTML(query || '')}" data-docid="${escapeHTML(String(docId))}" aria-label="Share result">Share</button>`;
  return `<article class="source" data-doc-id="${docId}">
    <a class="source-title" href="${escapeHTML(safeLink(doc.url))}" target="_blank" rel="noopener noreferrer" data-doc-id="${docId}">${favicon}${escapeHTML(doc.title || doc.url)} ↗</a>
    <p class="source-desc">${highlightTerms(snippet, query)}</p>
    <div class="source-meta">${meta}</div>
    ${shareButton}
  </article>`;
}

function renderResults(data) {
  const docs = data.results || [];
  if (data.query) renderedQuery = data.query;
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
  requestAnimationFrame(() => applyDeepLinkHighlight());
  const listNode = document.getElementById('source-list');
  if (listNode && !listNode.dataset.clickBound) {
    listNode.dataset.clickBound = '1';
    listNode.addEventListener('click', event => {
      const link = event.target.closest && event.target.closest('a.source-title');
      if (!link) return;
      const id = link.getAttribute('data-doc-id');
      const query = renderedQuery;
      if (!privacyEnabled() && id !== null && id !== '' && typeof window.prismRecordClick === 'function') {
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
  const hasAiOverview = Boolean(data.ai_overview && data.ai_overview.summary) ||
    (data.answer && data.answer.kind === 'ai_overview' && data.answer.text);
  if (hasAiOverview) {
    list.innerHTML = '';
    return;
  }
  const errors = (data.errors || []).map(error => `${error.provider}: ${String(error.message || '').slice(0, 80)}`).join('; ');
  const query = data.query ? escapeHTML(data.query) : '';
  const emptyMessage = query ? `No exact results found for '${query}'.` : 'No exact results found.';
  list.innerHTML = `<div class="source-empty">${emptyMessage}${errors ? ` (${escapeHTML(errors)})` : ''} Try different words or check the spelling.</div>`;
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
  if (privacyEnabled()) {
    const url = new URL(location.href);
    if (url.searchParams.has('q')) {
      url.searchParams.delete('q');
      history.replaceState({}, '', url.toString());
    }
  } else if (options.updateUrl !== false) {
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
  if (!options.keepImage) {
    const imageLinks = document.getElementById('image-links');
    if (imageLinks) { imageLinks.hidden = true; imageLinks.textContent = ''; }
    const imagePreview = document.getElementById('image-preview');
    if (imagePreview) { imagePreview.hidden = true; imagePreview.removeAttribute('src'); }
  }
  document.getElementById('answer-card').hidden = true;
  document.getElementById('search-suggestion').hidden = true;
  renderedQuery = query;
  document.getElementById('source-list').innerHTML = '<div class="source-empty">Searching the web…</div>';
  window.scrollTo({top: 0, behavior: 'smooth'});

  if (!STATIC_HOST) {
    try {
      const params = new URLSearchParams({q: query, limit: '20'});
      if (privacyEnabled()) params.set('private', '1');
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
  renderedQuery = '';
  document.getElementById('source-list').innerHTML = '';
  const resetImageLinks = document.getElementById('image-links');
  if (resetImageLinks) { resetImageLinks.hidden = true; resetImageLinks.textContent = ''; }
  const resetImagePreview = document.getElementById('image-preview');
  if (resetImagePreview) { resetImagePreview.hidden = true; resetImagePreview.removeAttribute('src'); }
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
let searchHistory = [];
if (!privacyEnabled()) {
  try { searchHistory = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]'); } catch {}
}
if (!Array.isArray(searchHistory)) searchHistory = [];

function persistHistory() {
  try { localStorage.setItem(HISTORY_KEY, JSON.stringify(searchHistory)); } catch {}
}
function addHistory(query) {
  if (privacyEnabled()) return;
  const value = String(query || '').trim();
  if (!value) return;
  searchHistory = [value, ...searchHistory.filter(item => item.toLowerCase() !== value.toLowerCase())].slice(0, 8);
  persistHistory();
}
function showHistory() {
  if (!searchHistory.length) { hideAutocomplete(); return; }
  autocompleteList.innerHTML = searchHistory.map(item =>
    `<li role="option" tabindex="-1" aria-selected="false" data-query="${escapeHTML(item)}">` +
      `<span class="history-text">${escapeHTML(item)}</span>` +
    `</li>`
  ).join('');
  autocompleteList.hidden = false;
  input.setAttribute('aria-expanded', 'true');
  setAutocompleteActive(-1);
  autocompleteList.querySelectorAll('li').forEach(li => {
    li.addEventListener('mousedown', event => {
      event.preventDefault();
      const query = li.dataset.query || '';
      input.value = query;
      hideAutocomplete();
      runSearch(query);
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
  clearTimeout(autocompleteTimer);
  hideAutocomplete();
  if (document.activeElement === input) input.blur();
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
    const response = await fetch('prism-index.json?v=5', {headers: {'Accept': 'application/json'}});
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

const TRENDING_API_URL = 'https://prism-dict.arefin-nabil-988.workers.dev/api/trending';
const TRENDING_LIMIT = 6;

async function hasPrismResults(query) {
  if (typeof window.prismStaticHasResults === 'function') {
    try {
      return await window.prismStaticHasResults(query);
    } catch {
      return false;
    }
  }
  if (typeof window.prismStaticSearch !== 'function') return true;
  try {
    const result = await window.prismStaticSearch(query, 1);
    return !!(result && Array.isArray(result.results) && result.results.length);
  } catch {
    return false;
  }
}

async function filterTrendingByIndex(topics, limit) {
  const matched = [];
  const seen = new Set();
  for (const topic of (Array.isArray(topics) ? topics : [])) {
    const query = String((topic && (topic.query || topic.label)) || '').trim();
    const key = query.toLowerCase();
    if (!query || seen.has(key)) continue;
    seen.add(key);
    if (!(await hasPrismResults(query))) continue;
    matched.push(topic);
    if (matched.length >= limit) break;
  }
  return matched;
}

async function loadTrending() {
  if (!trendingSection || !trendingList) return;
  const day = trendingDay();
  const hour = trendingHour();
  const sources = [TRENDING_API_URL, 'trending.json?v=' + encodeURIComponent(hour)];
  let fallback = null;
  for (const source of sources) {
    try {
      const response = await fetch(source, {headers: {'Accept': 'application/json'}});
      if (!response.ok) throw new Error('Trending request failed.');
      const data = await response.json();
      const topics = await filterTrendingByIndex(data && data.topics, TRENDING_LIMIT);
      if (!topics.length) throw new Error('No matching trending topics.');
      const seen = new Set(topics.map(topic => String((topic.query || topic.label) || '').trim().toLowerCase()));
      if (topics.length < TRENDING_LIMIT) {
        fallback = fallback || await buildFallbackTrending(day);
        for (const item of fallback) {
          const key = String(item.query || '').trim().toLowerCase();
          if (!key || seen.has(key)) continue;
          seen.add(key);
          topics.push(item);
          if (topics.length >= TRENDING_LIMIT) break;
        }
      }
      trendingSection.dataset.date = String(data.date || day);
      renderTrending(topics);
      return;
    } catch {}
  }
  renderTrending(fallback || await buildFallbackTrending(day));
}

loadTrending();
setInterval(loadTrending, 60 * 60 * 1000);

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('sw.js?v=104').catch(() => {});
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

// Voice search.
(function setupVoiceSearch() {
  const button = document.getElementById('voice-button');
  const status = document.getElementById('voice-status');
  const input = document.getElementById('query-input');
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
      setStatus('');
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
      setStatus('');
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

// Image search (Gemini description + web search, with provider links as fallback).
(function setupImageSearch() {
  const fileInput = document.getElementById('image-input');
  const button = document.getElementById('image-button');
  const searchBox = document.querySelector('.search-box');
  const preview = document.getElementById('image-preview');
  const links = document.getElementById('image-links');
  const IMAGE_AI_URL = 'https://prism-dict.arefin-nabil-988.workers.dev/api/image';
  if (!fileInput) return;

  function loadImage(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('bad image')); };
      img.src = url;
    });
  }

  async function toDataUrl(file) {
    const img = await loadImage(file);
    const width = img.naturalWidth || 1;
    const height = img.naturalHeight || 1;
    const scale = Math.min(1, 640 / Math.max(width, height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.82);
  }

  function renderProviderLinks() {
    if (!links) return;
    links.textContent = '';
    const wrap = document.createElement('div');
    wrap.className = 'image-provider-links';
    const providers = [
      ['https://lens.google.com/', 'Google Lens'],
      ['https://tineye.com/', 'TinEye'],
      ['https://www.bing.com/visualsearch', 'Bing Visual Search']
    ];
    providers.forEach(([href, label]) => {
      const anchor = document.createElement('a');
      anchor.className = 'image-provider-chip';
      anchor.href = href;
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
      anchor.textContent = label;
      wrap.appendChild(anchor);
    });
    links.appendChild(wrap);
  }

  function safeHttpUrl(value) {
    try {
      const url = new URL(String(value || ''));
      return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : '';
    } catch {
      return '';
    }
  }

  function renderImageResults(items) {
    if (!links || !Array.isArray(items) || !items.length) return;
    const grid = document.createElement('div');
    grid.className = 'image-results';
    items.forEach(item => {
      if (!item) return;
      const imageUrl = safeHttpUrl(item.thumbnail || item.image);
      if (!imageUrl) return;
      const pageUrl = safeHttpUrl(item.url || item.image);
      const card = document.createElement(pageUrl ? 'a' : 'div');
      card.className = 'image-result';
      if (pageUrl) {
        card.href = pageUrl;
        card.target = '_blank';
        card.rel = 'noopener noreferrer';
      }
      const media = document.createElement('div');
      media.className = 'image-result-media';
      const img = document.createElement('img');
      img.src = imageUrl;
      img.alt = String(item.title || 'Image result');
      img.loading = 'lazy';
      img.decoding = 'async';
      img.addEventListener('error', () => {
        card.remove();
        if (!grid.children.length) grid.remove();
      });
      media.appendChild(img);
      const overlay = document.createElement('div');
      overlay.className = 'image-result-overlay';
      const source = document.createElement('span');
      source.className = 'image-result-source';
      source.textContent = String(item.source || '').trim() || hostnameOf(pageUrl || imageUrl) || 'Image';
      overlay.appendChild(source);
      if (item.resolution) {
        const res = document.createElement('span');
        res.className = 'image-result-resolution';
        res.textContent = String(item.resolution);
        overlay.appendChild(res);
      }
      media.appendChild(overlay);
      const body = document.createElement('div');
      body.className = 'image-result-body';
      const title = document.createElement('span');
      title.className = 'image-result-title';
      title.textContent = String(item.title || item.source || 'Image');
      body.appendChild(title);
      card.appendChild(media);
      card.appendChild(body);
      grid.appendChild(card);
    });
    if (grid.children.length) links.appendChild(grid);
  }

  function hostnameOf(value) {
    try { return new URL(value).hostname.replace(/^www\./, ''); } catch { return ''; }
  }

  function renderImageAnswer(answer) {
    if (!links) return;
    links.textContent = '';
    const description = document.createElement('p');
    description.className = 'image-description';
    description.textContent = answer.text || '';
    links.appendChild(description);
    const tags = Array.isArray(answer.tags) ? answer.tags : [];
    if (tags.length) {
      const tagWrap = document.createElement('div');
      tagWrap.className = 'image-tags';
      tags.forEach(tag => {
        const chip = document.createElement('span');
        chip.className = 'image-tag';
        chip.textContent = String(tag);
        tagWrap.appendChild(chip);
      });
      links.appendChild(tagWrap);
    }
    const query = String(answer.query || '').trim();
    if (query) {
      const searchBtn = document.createElement('button');
      searchBtn.type = 'button';
      searchBtn.className = 'image-query-button';
      searchBtn.textContent = 'Search the web for \u201c' + query + '\u201d';
      searchBtn.addEventListener('click', () => {
        input.value = query;
        runSearch(query);
      });
      links.appendChild(searchBtn);
    }
    renderImageResults(answer.images);
    if (query) {
      input.value = query;
      runSearch(query, { keepImage: true });
    } else if (!Array.isArray(answer.images) || !answer.images.length) {
      renderProviderLinks();
    }
  }

  async function handleFile(file) {
    if (fileInput) fileInput.value = '';
    if (!file || !file.type.startsWith('image/')) return;
    if (privacyEnabled()) {
      if (links) {
        links.hidden = false;
        links.textContent = 'Privacy shield is on. Turn it off to search by image.';
      }
      return;
    }
    let dataUrl;
    try { dataUrl = await toDataUrl(file); } catch { return; }
    if (preview) { preview.src = dataUrl; preview.hidden = false; }
    if (links) { links.hidden = false; links.textContent = 'Searching image…'; }
    try {
      const endpoint = STATIC_HOST ? IMAGE_AI_URL : '/api/image-search';
      const response = await fetch(endpoint, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({image: dataUrl})
      });
      if (!response.ok) throw new Error('image search failed');
      const data = await response.json();
      if (!data || !data.answer || !data.answer.text) throw new Error('no answer');
      renderImageAnswer(data.answer);
    } catch {
      renderProviderLinks();
    }
  }
  if (button) button.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => handleFile(fileInput.files && fileInput.files[0]));
  if (searchBox) {
    searchBox.addEventListener('dragover', event => { event.preventDefault(); searchBox.classList.add('dragover'); });
    searchBox.addEventListener('dragleave', () => searchBox.classList.remove('dragover'));
    searchBox.addEventListener('drop', event => {
      event.preventDefault();
      searchBox.classList.remove('dragover');
      handleFile(event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0]);
    });
  }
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

// prim chat (with speech recognition input and speech synthesis output).
(function setupPrimChat() {
  const panel = document.getElementById('chat-panel');
  const toggle = document.getElementById('chat-toggle');
  const form = document.getElementById('chat-form');
  const input = document.getElementById('chat-input');
  const messages = document.getElementById('chat-messages');
  const micButton = document.getElementById('chat-mic');
  const closeButton = document.getElementById('chat-close');
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const canSpeak = 'speechSynthesis' in window && typeof window.SpeechSynthesisUtterance === 'function';
  if (!panel || !toggle || !form || !input || !messages) return;
  let recognition = null;
  let listening = false;

  function stopSpeaking() {
    if (!canSpeak) return;
    try { window.speechSynthesis.cancel(); } catch {}
    messages.querySelectorAll('.chat-listen').forEach(btn => {
      btn.setAttribute('aria-pressed', 'false');
      btn.textContent = 'Listen';
    });
  }

  function speak(text, button) {
    if (!canSpeak) return;
    stopSpeaking();
    const utterance = new window.SpeechSynthesisUtterance(text);
    utterance.lang = navigator.language || 'en-US';
    const reset = () => {
      if (button) { button.setAttribute('aria-pressed', 'false'); button.textContent = 'Listen'; }
    };
    utterance.onend = reset;
    utterance.onerror = reset;
    if (button) { button.setAttribute('aria-pressed', 'true'); button.textContent = 'Stop'; }
    try { window.speechSynthesis.speak(utterance); } catch { reset(); }
  }

  function stopListening() {
    if (recognition && listening) { try { recognition.stop(); } catch {} }
    listening = false;
    if (micButton) {
      micButton.setAttribute('aria-pressed', 'false');
      micButton.classList.remove('listening');
    }
  }

  function closePanelActions() {
    stopListening();
    stopSpeaking();
  }

  function closePanel() {
    panel.hidden = true;
    closePanelActions();
  }

  toggle.addEventListener('click', () => {
    if (panel.hidden) {
      panel.hidden = false;
      input.focus();
    } else {
      closePanel();
    }
  });
  if (closeButton) closeButton.addEventListener('click', closePanel);

  function showTyping() {
    const typing = document.createElement('div');
    typing.className = 'chat-typing';
    typing.setAttribute('aria-label', 'prim is thinking');
    for (let i = 0; i < 3; i += 1) typing.appendChild(document.createElement('span'));
    messages.appendChild(typing);
    messages.scrollTop = messages.scrollHeight;
    return typing;
  }

  function addMessage(text, role) {
    const div = document.createElement('div');
    div.className = 'chat-message ' + role;
    const body = document.createElement('span');
    body.className = 'chat-message-text';
    body.textContent = text;
    div.appendChild(body);
    if (role === 'assistant' && canSpeak) {
      const listenBtn = document.createElement('button');
      listenBtn.type = 'button';
      listenBtn.className = 'chat-listen';
      listenBtn.textContent = 'Listen';
      listenBtn.setAttribute('aria-label', 'Listen to answer');
      listenBtn.setAttribute('aria-pressed', 'false');
      listenBtn.addEventListener('click', () => {
        if (listenBtn.getAttribute('aria-pressed') === 'true') { stopSpeaking(); return; }
        speak(text, listenBtn);
      });
      div.appendChild(listenBtn);
    }
    messages.appendChild(div);
    messages.scrollTop = messages.scrollHeight;
  }

  if (micButton) {
    if (!SpeechRecognition) {
      micButton.hidden = true;
    } else {
      micButton.addEventListener('click', () => {
        if (listening) { stopListening(); return; }
        stopSpeaking();
        recognition = new SpeechRecognition();
        recognition.lang = navigator.language || 'en-US';
        recognition.continuous = false;
        recognition.interimResults = true;
        recognition.maxAlternatives = 1;
        recognition.onstart = () => {
          listening = true;
          micButton.setAttribute('aria-pressed', 'true');
          micButton.classList.add('listening');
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
          if (finalText) {
            stopListening();
            if (typeof form.requestSubmit === 'function') form.requestSubmit();
            else form.dispatchEvent(new Event('submit', {cancelable: true, bubbles: true}));
          }
        };
        recognition.onerror = () => stopListening();
        recognition.onend = () => {
          listening = false;
          micButton.setAttribute('aria-pressed', 'false');
          micButton.classList.remove('listening');
        };
        try { recognition.start(); } catch { stopListening(); }
      });
    }
  }

  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (typeof form.requestSubmit === 'function') form.requestSubmit();
      else form.dispatchEvent(new Event('submit', {cancelable: true, bubbles: true}));
    }
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const query = input.value.trim();
    if (!query) return;
    if (privacyEnabled()) {
      input.value = '';
      addMessage('Privacy shield is on. Turn it off to use prim.', 'assistant');
      return;
    }
    stopSpeaking();
    input.value = '';
    addMessage(query, 'user');
    const typing = showTyping();
    try {
      let answer = null;
      if (STATIC_HOST) {
        let docs = [];
        if (typeof window.prismStaticSearch === 'function') {
          const result = await window.prismStaticSearch(query, 8);
          docs = (result && (result.results || result.docs)) || [];
        }
        const context = docs.slice(0, 6).map(doc => ({
          title: String(doc.title || doc.url || ''),
          url: String(doc.url || ''),
          domain: String(doc.domain || ''),
          text: ((doc.snippet || doc.description || '') + ' ' + (doc.text || '')).trim().slice(0, 700)
        })).filter(item => /^https?:\/\//i.test(item.url));
        const primUrl = 'https://prism-dict.arefin-nabil-988.workers.dev/api/prim';
        let response = await fetch(primUrl, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({q: query, context})
        });
        if (response.status === 405) {
          response = await fetch(primUrl + '?q=' + encodeURIComponent(query), {method: 'GET'});
        }
        const data = await response.json().catch(() => null);
        if (!response.ok || !data || !data.answer) throw new Error((data && data.error) || 'prim is unavailable right now.');
        answer = data.answer;
      } else {
        const response = await fetch('/api/ask?q=' + encodeURIComponent(query));
        const data = await response.json().catch(() => null);
        if (!response.ok || !data || !data.answer) throw new Error((data && data.error) || 'prim is unavailable right now.');
        answer = data.answer;
      }
      typing.remove();
      addMessage((answer && answer.text) || 'No answer available.', 'assistant');
    } catch (error) {
      typing.remove();
      addMessage((error && error.message) || 'prim is unavailable right now.', 'assistant');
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
  if (!privacyEnabled()) {
    try {
      const visits = Number(localStorage.getItem('prism-visits') || 0) + 1;
      localStorage.setItem('prism-visits', String(visits));
      if (visits >= 2) markEngaged();
    } catch {}
  }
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
  window.prismAnalyticsEnabled = function () { return !!config && !privacyEnabled() && !optedOut(); };
  window.prismTrack = function (event, key, latencyMs) {
    if (!config || privacyEnabled() || optedOut()) return;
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

// Hide broken favicons without inline handlers (CSP-safe).
(function setupFaviconErrorHandling() {
  document.addEventListener('error', event => {
    const target = event.target;
    if (target && target.classList && target.classList.contains('source-favicon')) {
      target.style.display = 'none';
    }
  }, true);
})();
