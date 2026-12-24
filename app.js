const input = document.getElementById('query-input');
const form = document.getElementById('search-form');
const results = document.getElementById('results');
const sourceList = document.getElementById('source-list');
const suggestionBox = document.getElementById('suggestions');
const themeButton = document.getElementById('theme-toggle');

let toastTimer;
let currentRequest = null;
let countdownTimer = null;
let suggestionTimer = null;
let suggestions = [];
let selectedSuggestion = -1;
let suggestionToken = 0;

const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

function safeLink(raw) {
  try {
    const url = new URL(raw);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : '#';
  } catch {
    return '#';
  }
}

function domainOf(raw) {
  try {
    return new URL(raw).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

function formatUrl(raw) {
  try {
    const url = new URL(raw);
    const path = (url.pathname + url.search).replace(/\/$/, '');
    return (url.hostname.replace(/^www\./, '') + path) || url.hostname;
  } catch {
    return String(raw || '');
  }
}

function formatDate(raw) {
  if (!raw) return '';
  const date = new Date(raw);
  return Number.isNaN(date.getTime())
    ? String(raw).slice(0, 30)
    : date.toLocaleDateString(undefined, {year: 'numeric', month: 'long', day: 'numeric'});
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

/* ---------- Theme ---------- */

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  if (themeButton) {
    const label = theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
    themeButton.setAttribute('aria-label', label);
    themeButton.setAttribute('title', label);
  }
}

function initTheme() {
  let stored = null;
  try { stored = localStorage.getItem('prism-theme'); } catch { stored = null; }
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  applyTheme(stored === 'dark' || stored === 'light' ? stored : (prefersDark ? 'dark' : 'light'));
}

themeButton?.addEventListener('click', () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  try { localStorage.setItem('prism-theme', next); } catch { /* storage can be blocked */ }
});

/* ---------- Instant answers (run in the browser) ---------- */

const UNIT_TABLE = (() => {
  const table = {};
  const add = (category, factor, names, symbol) => {
    for (const name of names) table[name] = {category, factor, symbol};
    if (symbol && !table[symbol.toLowerCase()]) table[symbol.toLowerCase()] = {category, factor, symbol};
  };
  // length, base meter
  add('length', 1, ['meter', 'meters', 'metre', 'metres'], 'm');
  add('length', 1000, ['kilometer', 'kilometers', 'kilometre', 'kilometres'], 'km');
  add('length', 0.01, ['centimeter', 'centimeters', 'centimetre', 'centimetres'], 'cm');
  add('length', 0.001, ['millimeter', 'millimeters', 'millimetre', 'millimetres'], 'mm');
  add('length', 1609.344, ['mile', 'miles'], 'mi');
  add('length', 0.9144, ['yard', 'yards'], 'yd');
  add('length', 0.3048, ['foot', 'feet'], 'ft');
  add('length', 0.0254, ['inch', 'inches'], 'in');
  add('length', 1852, ['nautical mile', 'nautical miles'], 'nmi');
  // mass, base kilogram
  add('mass', 1, ['kilogram', 'kilograms', 'kgs'], 'kg');
  add('mass', 0.001, ['gram', 'grams'], 'g');
  add('mass', 1e-6, ['milligram', 'milligrams'], 'mg');
  add('mass', 0.45359237, ['pound', 'pounds', 'lbs', 'lb'], 'lb');
  add('mass', 0.028349523125, ['ounce', 'ounces'], 'oz');
  add('mass', 1000, ['tonne', 'tonnes', 'metric ton', 'metric tons'], 't');
  // volume, base liter
  add('volume', 1, ['liter', 'liters', 'litre', 'litres'], 'L');
  add('volume', 0.001, ['milliliter', 'milliliters', 'millilitre', 'millilitres'], 'mL');
  add('volume', 3.785411784, ['gallon', 'gallons'], 'gal');
  add('volume', 0.946352946, ['quart', 'quarts'], 'qt');
  add('volume', 0.473176473, ['pint', 'pints'], 'pt');
  add('volume', 0.2365882365, ['cup', 'cups'], 'cup');
  add('volume', 0.01478676478125, ['tablespoon', 'tablespoons'], 'tbsp');
  add('volume', 0.00492892159375, ['teaspoon', 'teaspoons'], 'tsp');
  add('volume', 0.0295735295625, ['fluid ounce', 'fluid ounces', 'fl oz', 'floz'], 'fl oz');
  // time, base second
  add('time', 1, ['second', 'seconds', 'sec', 'secs'], 's');
  add('time', 0.001, ['millisecond', 'milliseconds'], 'ms');
  add('time', 60, ['minute', 'minutes', 'mins'], 'min');
  add('time', 3600, ['hour', 'hours', 'hr', 'hrs'], 'h');
  add('time', 86400, ['day', 'days'], 'days');
  add('time', 604800, ['week', 'weeks'], 'weeks');
  add('time', 31557600, ['year', 'years'], 'years');
  // speed, base meter per second
  add('speed', 1, ['meter per second', 'meters per second'], 'm/s');
  add('speed', 1 / 3.6, ['kilometer per hour', 'kilometers per hour', 'kilometre per hour', 'kilometres per hour', 'kph', 'kmh'], 'km/h');
  add('speed', 0.44704, ['mile per hour', 'miles per hour'], 'mph');
  add('speed', 0.514444, ['knot', 'knots'], 'kn');
  // data, base byte (1024 steps)
  add('data', 1, ['byte', 'bytes'], 'B');
  add('data', 1024, ['kilobyte', 'kilobytes'], 'KB');
  add('data', 1024 ** 2, ['megabyte', 'megabytes'], 'MB');
  add('data', 1024 ** 3, ['gigabyte', 'gigabytes'], 'GB');
  add('data', 1024 ** 4, ['terabyte', 'terabytes'], 'TB');
  // temperature
  for (const name of ['c', 'celsius', 'centigrade']) table[name] = {category: 'temperature', id: 'c', symbol: '°C'};
  for (const name of ['f', 'fahrenheit']) table[name] = {category: 'temperature', id: 'f', symbol: '°F'};
  for (const name of ['k', 'kelvin']) table[name] = {category: 'temperature', id: 'k', symbol: 'K'};
  return table;
})();

function lookupUnit(raw) {
  const text = String(raw || '').toLowerCase().replace(/[.?!]+$/g, '')
    .replace(/\bdegrees?\b/g, ' ').replace(/°/g, ' ').replace(/\s+/g, ' ').trim();
  return UNIT_TABLE[text] || null;
}

function formatUnitNumber(value) {
  if (!Number.isFinite(value)) return null;
  const abs = Math.abs(value);
  if (abs !== 0 && (abs >= 1e12 || abs < 1e-6)) {
    return value.toExponential(6).replace(/\.?0+e/, 'e');
  }
  return String(Number(value.toPrecision(9)));
}

function convertTemperature(value, fromId, toId) {
  if (fromId === toId) return value;
  let celsius = value;
  if (fromId === 'f') celsius = (value - 32) * 5 / 9;
  else if (fromId === 'k') celsius = value - 273.15;
  if (toId === 'c') return celsius;
  if (toId === 'f') return celsius * 9 / 5 + 32;
  return celsius + 273.15;
}

function unitAnswer(query) {
  const text = String(query || '').trim().toLowerCase().replace(/\?+$/g, '');
  const number = '(-?\\d+(?:\\.\\d+)?)';
  const unit = '([a-z°/][a-z0-9°/ ]*?)';
  const toSep = '(?:to|in|into|as|->|→)';
  let value, fromRaw, toRaw;
  let match = new RegExp('^(?:convert\\s+)?' + number + '\\s*' + unit + '\\s+' + toSep + '\\s+' + unit + '$').exec(text);
  if (match) {
    value = parseFloat(match[1]); fromRaw = match[2]; toRaw = match[3];
  } else if ((match = new RegExp('^how many\\s+' + unit + '\\s+(?:are\\s+)?in\\s+' + number + '\\s*' + unit + '$').exec(text))) {
    fromRaw = match[3]; value = parseFloat(match[2]); toRaw = match[1];
  } else if ((match = new RegExp('^what(?:\'s| is)\\s+' + number + '\\s*' + unit + '\\s+(?:in|to)\\s+' + unit + '$').exec(text))) {
    value = parseFloat(match[1]); fromRaw = match[2]; toRaw = match[3];
  } else {
    return null;
  }
  const from = lookupUnit(fromRaw);
  const to = lookupUnit(toRaw);
  if (!from || !to || from.category !== to.category) return null;
  let result;
  if (from.category === 'temperature') {
    result = convertTemperature(value, from.id, to.id);
  } else {
    result = value * from.factor / to.factor;
  }
  const shown = formatUnitNumber(result);
  const start = formatUnitNumber(value);
  if (shown === null || start === null) return null;
  return {
    kind: 'unit', label: 'Unit conversion',
    text: `${start} ${from.symbol} = ${shown} ${to.symbol}.`,
    citations: [], note: 'Converted in your browser.', steps: []
  };
}

function formatCountdown(totalSeconds) {
  const seconds = Math.max(0, Math.round(totalSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  if (hours) return `${hours}:${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`;
  return `${minutes}:${String(rest).padStart(2, '0')}`;
}

function timerAnswer(query) {
  const text = String(query || '').trim().toLowerCase().replace(/[?.!]+$/g, '');
  let match = /^(?:set\s+)?(?:a\s+)?timer\s+(?:for\s+)?(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)$/.exec(text);
  if (!match) match = /^(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\s+timer$/.exec(text);
  if (!match) return null;
  const amount = parseFloat(match[1]);
  const unit = match[2];
  const factor = unit.startsWith('h') ? 3600 : (unit.startsWith('m') ? 60 : 1);
  const seconds = Math.round(amount * factor);
  if (!(seconds > 0) || seconds > 86400) return null;
  return {
    kind: 'timer', label: 'Timer', seconds,
    text: 'Time left: ' + formatCountdown(seconds),
    citations: [], note: 'The timer runs in your browser.', steps: []
  };
}

function dateAnswer(query) {
  const text = String(query || '').trim().toLowerCase().replace(/[?!.]+$/g, '').replace(/\s+/g, ' ');
  const wantsTime = /^(?:what(?:'s| is)(?: the)? time(?: now| is it)?|what time is it(?: now)?|(?:the )?current time|time now)$/.test(text);
  const wantsDate = /^(?:what(?:'s| is)(?: the)? (?:date|day)(?: today| now| is it)?|what(?:'s| is) today'?s date|what day is (?:it|today)(?: today)?|today'?s date|(?:the )?current date|date today)$/.test(text);
  if (!wantsTime && !wantsDate) return null;
  const now = new Date();
  if (wantsTime) {
    return {
      kind: 'clock', label: 'Local time',
      text: `The local time is ${now.toLocaleTimeString(undefined, {hour: 'numeric', minute: '2-digit'})}.`,
      citations: [], note: 'Read from your device clock.', steps: []
    };
  }
  return {
    kind: 'date', label: 'Today',
    text: `Today is ${now.toLocaleDateString(undefined, {weekday: 'long', year: 'numeric', month: 'long', day: 'numeric'})}.`,
    citations: [], note: 'Read from your device clock.', steps: []
  };
}

function stopCountdown() {
  if (countdownTimer) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function startCountdown(seconds) {
  stopCountdown();
  let remaining = seconds;
  const textNode = document.getElementById('answer-text');
  textNode.textContent = 'Time left: ' + formatCountdown(remaining);
  countdownTimer = setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) {
      stopCountdown();
      textNode.textContent = 'Time is up.';
      return;
    }
    textNode.textContent = 'Time left: ' + formatCountdown(remaining);
  }, 1000);
}

/* ---------- Rendering ---------- */

function showAnswer(answer) {
  const card = document.getElementById('answer-card');
  if (!answer || !answer.text) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  document.getElementById('answer-label').textContent = answer.label || '';
  document.getElementById('answer-text').textContent = answer.text;
  const steps = Array.isArray(answer.steps) ? answer.steps : [];
  const stepsBox = document.getElementById('answer-steps');
  if (steps.length) {
    stepsBox.hidden = false;
    document.getElementById('answer-steps-list').innerHTML = steps.map(step =>
      `<li><span class="step-op">${escapeHTML(step.op || '')}</span><span class="step-after">${escapeHTML(step.after || '')}</span></li>`
    ).join('');
  } else {
    stepsBox.hidden = true;
    document.getElementById('answer-steps-list').innerHTML = '';
  }
  document.getElementById('answer-citations').innerHTML = (answer.citations || []).map((cite, index) =>
    `<a href="${escapeHTML(safeLink(cite.url))}" target="_blank" rel="noopener noreferrer"><b>${index + 1}</b>${escapeHTML(cite.domain || cite.title || 'source')} ↗</a>`
  ).join('');
  document.getElementById('answer-note').textContent = answer.note || '';
}

function renderSkeletons() {
  sourceList.innerHTML = Array.from({length: 5}, () => `
    <div class="result-card skeleton-card" aria-hidden="true">
      <div class="skeleton-row">
        <span class="skeleton skeleton-badge"></span>
        <span class="skeleton-lines"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-line tiny"></span></span>
      </div>
      <span class="skeleton skeleton-line title"></span>
      <span class="skeleton skeleton-line full"></span>
      <span class="skeleton skeleton-line wide"></span>
      <span class="skeleton skeleton-line medium"></span>
    </div>`).join('');
}

function renderSource(doc, query) {
  const url = safeLink(doc.url);
  const domain = doc.domain || domainOf(doc.url);
  const site = doc.site_name || domain || 'source';
  const title = doc.title || doc.url;
  const date = formatDate(doc.published || doc.fetched_at);
  const snippet = doc.snippet || doc.description || 'No snippet available.';
  const favicon = url !== '#' && domain
    ? `<img class="favicon-img" src="/api/favicon?domain=${encodeURIComponent(domain)}" alt="" loading="lazy" decoding="async" />`
    : '';
  return `<article class="result-card">
    <div class="result-head">
      <a class="result-link" href="${escapeHTML(url)}" target="_blank" rel="noopener noreferrer">
        <span class="result-site">
          <span class="favicon-badge" aria-hidden="true">
            <svg class="favicon-globe" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false"><circle cx="12" cy="12" r="10"></circle><path d="M2 12h20"></path><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"></path></svg>
            ${favicon}
          </span>
          <span class="result-site-text">
            <span class="site-name">${escapeHTML(site)}</span>
            <span class="site-url">${escapeHTML(formatUrl(doc.url))}</span>
          </span>
        </span>
        <h3 class="result-title">${escapeHTML(title)}</h3>
      </a>
      <button type="button" class="copy-button" data-copy-url="${escapeHTML(url)}" aria-label="Copy link" title="Copy link">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path></svg>
      </button>
    </div>
    <p class="result-snippet">${date ? `<span class="result-date">${escapeHTML(date)} — </span>` : ''}${highlightTerms(snippet, query)}</p>
  </article>`;
}

function renderResults(data) {
  const docs = data.results || [];
  const answer = data.answer || null;
  const answerOnly = answer && !docs.length && ['calculation', 'unit', 'timer', 'date', 'clock'].includes(answer.kind);
  stopCountdown();
  const summary = document.getElementById('result-summary');
  if (docs.length) {
    const took = typeof data.took_ms === 'number' && data.took_ms > 0 ? ` · ${Math.max(1, Math.round(data.took_ms))} ms` : '';
    summary.textContent = `About ${data.total} ${data.total === 1 ? 'result' : 'results'}${took}`;
  } else {
    summary.textContent = '';
  }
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
  showAnswer(answer);
  if (answer && answer.kind === 'timer' && answer.seconds) startCountdown(answer.seconds);
  document.getElementById('results-footer').hidden = !docs.length;

  if (docs.length) {
    sourceList.innerHTML = docs.map(doc => renderSource(doc, data.query)).join('');
    return;
  }
  if (answerOnly) {
    sourceList.innerHTML = '';
    return;
  }
  const errors = (data.errors || []).map(error => `${error.provider}: ${String(error.message || '').slice(0, 80)}`).join('; ');
  sourceList.innerHTML = `<div class="empty-state">No results found${errors ? ` (${escapeHTML(errors)})` : ''}. Try different words or check the spelling.</div>`;
}

/* ---------- Search ---------- */

async function runSearch(raw, options = {}) {
  const query = String(raw || '').trim();
  if (!query) {
    toast('Enter a search first.');
    input.focus();
    return;
  }
  if (currentRequest) {
    currentRequest.abort?.();
    currentRequest = null;
  }
  stopCountdown();
  hideSuggestions();
  input.value = query;
  document.body.classList.remove('home');
  document.body.classList.add('searching');
  results.hidden = false;
  document.getElementById('answer-card').hidden = true;
  document.getElementById('search-suggestion').hidden = true;
  document.getElementById('result-summary').textContent = '';
  document.getElementById('results-footer').hidden = true;
  renderSkeletons();
  if (!options.fromUrl) {
    try { history.replaceState(null, '', '?q=' + encodeURIComponent(query)); } catch { /* file URL */ }
  }
  window.scrollTo({top: 0, behavior: 'smooth'});

  const localAnswer = timerAnswer(query) || dateAnswer(query) || unitAnswer(query);
  if (localAnswer) {
    renderResults({query, total: 0, results: [], answer: localAnswer, suggestion: null, errors: [], took_ms: 0});
    return;
  }

  const controller = new AbortController();
  currentRequest = controller;
  try {
    const params = new URLSearchParams({q: query, limit: '20'});
    const response = await fetch('/api/search?' + params, {signal: controller.signal});
    let data;
    try {
      data = JSON.parse(await response.text());
    } catch {
      throw new Error('The local search server is not available.');
    }
    if (!response.ok || data.error) throw new Error(data.error || 'Search request failed.');
    if (controller.signal.aborted) return;
    renderResults(data);
  } catch (error) {
    if (error && error.name === 'AbortError') return;
    let fallback = null;
    if (typeof window.prismStaticSearch === 'function') {
      try {
        fallback = await window.prismStaticSearch(query, 20);
      } catch {
        fallback = null;
      }
    }
    if (controller.signal.aborted) return;
    if (fallback && (fallback.total > 0 || fallback.answer || !(fallback.errors || []).length)) {
      renderResults(fallback);
      return;
    }
    document.getElementById('answer-card').hidden = true;
    document.getElementById('result-summary').textContent = '';
    document.getElementById('results-footer').hidden = true;
    sourceList.innerHTML = '<div class="empty-state">Search is not reachable right now. Check your connection and try again.</div>';
  } finally {
    if (currentRequest === controller) currentRequest = null;
  }
}

function goHome() {
  if (currentRequest) {
    currentRequest.abort?.();
    currentRequest = null;
  }
  stopCountdown();
  document.body.classList.remove('searching');
  document.body.classList.add('home');
  results.hidden = true;
  document.getElementById('answer-card').hidden = true;
  sourceList.innerHTML = '';
  input.value = '';
  hideSuggestions();
  try { history.replaceState(null, '', window.location.pathname); } catch { /* file URL */ }
  input.focus();
}

/* ---------- Suggestions ---------- */

function hideSuggestions() {
  suggestionToken += 1;
  clearTimeout(suggestionTimer);
  suggestions = [];
  selectedSuggestion = -1;
  if (suggestionBox) {
    suggestionBox.hidden = true;
    suggestionBox.innerHTML = '';
  }
  form?.classList.remove('is-open');
  input?.setAttribute('aria-expanded', 'false');
}

function highlightSuggestion(index) {
  selectedSuggestion = index;
  suggestionBox.querySelectorAll('.suggestion-item').forEach((button, position) => {
    const active = position === index;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
  });
}

function renderSuggestions(items) {
  suggestions = items.slice(0, 8);
  selectedSuggestion = -1;
  if (!suggestions.length) {
    hideSuggestions();
    return;
  }
  suggestionBox.innerHTML = suggestions.map((item, index) =>
    `<li role="option" aria-selected="false"><button type="button" class="suggestion-item" data-index="${index}"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="8"></circle><path d="m21 21-4.3-4.3"></path></svg><span>${escapeHTML(item)}</span></button></li>`
  ).join('');
  suggestionBox.hidden = false;
  form.classList.add('is-open');
  input.setAttribute('aria-expanded', 'true');
}

async function fetchSuggestions(value) {
  const query = value.trim();
  const token = suggestionToken;
  if (query.length < 2) {
    hideSuggestions();
    return;
  }
  let items = [];
  try {
    const response = await fetch('/api/autocomplete?q=' + encodeURIComponent(query));
    if (response.ok) items = await response.json();
  } catch {
    items = [];
  }
  if ((!Array.isArray(items) || !items.length) && typeof window.prismStaticSuggest === 'function') {
    try {
      items = await window.prismStaticSuggest(query, 8);
    } catch {
      items = [];
    }
  }
  if (token !== suggestionToken || input.value.trim() !== query) return;
  renderSuggestions(Array.isArray(items) ? items : []);
}

/* ---------- Events ---------- */

form.addEventListener('submit', event => {
  event.preventDefault();
  runSearch(input.value);
});

input.addEventListener('input', () => {
  clearTimeout(suggestionTimer);
  if (document.body.classList.contains('searching') || input.value.trim().length < 2) {
    hideSuggestions();
    return;
  }
  const value = input.value;
  suggestionTimer = setTimeout(() => fetchSuggestions(value), 140);
});

input.addEventListener('keydown', event => {
  if (suggestionBox.hidden || !suggestions.length) {
    if (event.key === 'Escape') hideSuggestions();
    return;
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    highlightSuggestion((selectedSuggestion + 1) % suggestions.length);
  } else if (event.key === 'ArrowUp') {
    event.preventDefault();
    highlightSuggestion(selectedSuggestion <= 0 ? suggestions.length - 1 : selectedSuggestion - 1);
  } else if (event.key === 'Enter') {
    if (selectedSuggestion >= 0) {
      event.preventDefault();
      runSearch(suggestions[selectedSuggestion]);
    }
  } else if (event.key === 'Escape') {
    hideSuggestions();
  }
});

input.addEventListener('blur', () => {
  setTimeout(hideSuggestions, 120);
});

suggestionBox.addEventListener('mousedown', event => event.preventDefault());
suggestionBox.addEventListener('click', event => {
  const button = event.target.closest('.suggestion-item');
  if (!button) return;
  const index = Number(button.dataset.index);
  if (Number.isInteger(index) && suggestions[index]) runSearch(suggestions[index]);
});

sourceList.addEventListener('load', event => {
  const target = event.target;
  if (target instanceof HTMLImageElement && target.classList.contains('favicon-img')) target.classList.add('is-loaded');
}, true);

sourceList.addEventListener('error', event => {
  const target = event.target;
  if (target instanceof HTMLImageElement && target.classList.contains('favicon-img')) target.remove();
}, true);

sourceList.addEventListener('click', async event => {
  const button = event.target.closest('.copy-button');
  if (!button) return;
  const url = button.dataset.copyUrl || '';
  try {
    await navigator.clipboard.writeText(url);
    toast('The link has been copied to your clipboard.');
  } catch {
    try {
      const helper = document.createElement('textarea');
      helper.value = url;
      helper.setAttribute('readonly', '');
      helper.className = 'copy-helper';
      document.body.appendChild(helper);
      helper.select();
      document.execCommand('copy');
      helper.remove();
      toast('The link has been copied to your clipboard.');
    } catch {
      toast('Could not copy the link.');
    }
  }
});

document.getElementById('brand-home')?.addEventListener('click', goHome);

initTheme();
const initialQuery = new URLSearchParams(window.location.search).get('q');
if (initialQuery && initialQuery.trim()) {
  runSearch(initialQuery, {fromUrl: true});
} else {
  input.focus();
}
